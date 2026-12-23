import { useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, ArrowUpRight, GripVertical, Mic, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { panelKey } from '../../panels/api'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { useWorkbench } from '../workbench/layout'
import { useShortcuts } from './shortcuts'
import { reorder } from './state'
import type { Shortcut } from './state'
import styles from './quick.module.css'

type Actions = { enabled: boolean; run: (key: Shortcut) => void }

export function Shortcuts({ enabled, run }: Actions) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { companion: { update, prefs } } = useWorkbench()
  const { order, labels } = useShortcuts(enabled)
  const [editing, edit] = useState(false)
  const dragged = useRef<Shortcut | undefined>(undefined)
  const hints = zh ? {
    ask: '选择 Bot 对话', focus: (prefs.focusMinutes ?? 25) + ' 分钟 · 免打扰', approvals: '查看待办', notifications: '收件箱',
    task: '安排给 Bot', note: '保存到工作面', inspect: '框选屏幕区域', agent: '设备上的 Agent', import: '添加到学习', review: '打开知识网', bot: '从一句话开始',
  } : {
    ask: 'Talk to a bot', focus: (prefs.focusMinutes ?? 25) + ' min · quiet', approvals: 'Waiting for you', notifications: 'Open inbox',
    task: 'Assign to bot', note: 'Save a note', inspect: 'Select an area', agent: 'Device agent', import: 'Study materials', review: 'Knowledge map', bot: 'Set up a bot',
  }
  function move(key: Shortcut, to: number) {
    const next = reorder(order, key, to)
    if (!enabled) next.push('approvals')
    update({ order: next })
  }
  return <>
    <div className={styles.grid} data-editing={editing || undefined}>
      {order.map((key, i) => {
        const { icon: Icon, label } = labels[key]
        return <div key={key} draggable data-shortcut={key} data-pinned={i < 4 || undefined}
          onDragStart={event => {
            dragged.current = key
            event.dataTransfer.setData('application/x-mantle-shortcut', key)
            event.dataTransfer.effectAllowed = 'move'
          }} onDragEnd={() => { dragged.current = undefined }}
          onDragOver={event => { if (dragged.current) event.preventDefault() }}
          onDrop={event => {
            if (dragged.current) { event.preventDefault(); move(dragged.current, i) }
            dragged.current = undefined
          }}>
          <button className={styles.tile} onClick={() => run(key)} disabled={editing}>
            {editing ? <GripVertical size={14} /> : <Icon size={15} />}<strong>{label}</strong>
            {!editing && <small>{hints[key]}</small>}
          </button>
          {editing && <>
            <button aria-label={(zh ? '上移 ' : 'Move up ') + label} disabled={!i} onClick={() => move(key, i - 1)}><ArrowUp size={15} /></button>
            <button aria-label={(zh ? '下移 ' : 'Move down ') + label} disabled={i === order.length - 1} onClick={() => move(key, i + 1)}><ArrowDown size={15} /></button>
          </>}
        </div>
      })}
    </div>
    <div className={styles.subhead}><small>{zh ? '拖动排序，前 4 项显示为气泡' : 'Drag to set the four bubbles'}</small>
      <button className={styles.text} onClick={() => edit(!editing)}>
        {editing ? zh ? '完成' : 'Done' : zh ? '编辑快捷' : 'Edit order'}
      </button>
    </div>
  </>
}

type Dictation = {
  lang: string
  onresult: (event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void
  onerror: (event: { error: string }) => void
  onend: () => void
  start: () => void
  abort: () => void
}
type Recognizer = new () => Dictation

function Voice({ append }: { append: (text: string) => void }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [active, record] = useState(false)
  const [failed, warn] = useState(false)
  const current = useRef<Dictation | undefined>(undefined)
  const browser = window as Window & { SpeechRecognition?: Recognizer; webkitSpeechRecognition?: Recognizer }
  const Speech = browser.SpeechRecognition ?? browser.webkitSpeechRecognition
  useEffect(() => () => {
    const session = current.current
    current.current = undefined
    session?.abort()
  }, [])
  if (!Speech) return null
  const label = active ? zh ? '取消听写' : 'Cancel dictation' : zh ? '语音输入' : 'Dictate'
  return <>
    {failed && <small role="status">{zh ? '听写不可用，请检查麦克风权限或键入文字。' : 'Dictation unavailable. Check microphone access or type.'}</small>}
    <button type="button" title={label} aria-label={label} aria-pressed={active} onClick={() => {
      warn(false)
      if (current.current) { current.current.abort(); return }
      if (!window.confirm(zh ? '浏览器可能将语音发给其识别服务。开始听写到草稿？'
        : 'Your browser may send audio to its speech service. Dictate into this draft?')) return
      try {
        const session = new Speech()
        session.lang = zh ? 'zh-CN' : i18n.language
        session.onresult = event => {
          const text = event.results[0]?.[0]?.transcript
          if (session === current.current && text) append(text)
        }
        session.onerror = event => {
          if (session === current.current && event.error !== 'aborted') warn(true)
        }
        session.onend = () => {
          if (session === current.current) { current.current = undefined; record(false) }
        }
        current.current = session
        record(true)
        session.start()
      } catch {
        current.current = undefined
        record(false)
        warn(true)
      }
    }}>{active ? <Square size={15} /> : <Mic size={16} />}</button>
  </>
}

export function Ask({ enabled, run, ask }: Actions & { ask: (text: string) => void }) {
  const [value, change] = useState('')
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { order, labels } = useShortcuts(enabled)
  const prompt = zh ? '问助手，或输入 / 命令' : 'Ask or type / for commands'
  const term = value.trim()
  const matches = term.startsWith('/') ? order.filter(key => (labels[key].label + key).toLowerCase().includes(term.slice(1).trim().toLowerCase())) : []
  return <form className={styles.ask} onSubmit={event => {
    event.preventDefault()
    if (matches[0]) run(matches[0])
    else if (!term.startsWith('/')) ask(term)
  }}>
    {term.startsWith('/') && <div>{matches.length ? matches.map(key =>
      <button type="button" key={key} onClick={() => run(key)}>{labels[key].label}</button>)
      : <small>{zh ? '未找到命令' : 'No matching commands'}</small>}</div>}
    <section><input value={value} onChange={e => change(e.target.value)} aria-label={prompt} placeholder={prompt} />
      {term ? <button aria-label={zh ? '继续' : 'Continue'}><ArrowUpRight size={16} /></button>
        : <Voice append={text => change(current => current + text)} />}</section>
  </form>
}

export function Note({ scope, done }: { scope?: string; done: () => void }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const target = scope ?? 'user:' + user
  const cache = useQueryClient()
  const [text, edit] = useState('')
  const request = useRef<{ key: string; text: string } | undefined>(undefined)
  const save = useAction()
  return <form className={styles.stack} onSubmit={event => {
    event.preventDefault()
    if (!text.trim()) return
    void save.action(async () => {
      if (request.current?.text !== text) request.current = { key: uuidv7(), text }
      responseData(await api.POST('/v1/records', {
        headers: { 'Idempotency-Key': request.current.key }, body: { type: 'note', scope: target, body: { text: text.trim() } },
      }))
      void cache.invalidateQueries({ queryKey: panelKey(user, target) })
      done()
    })
  }}>
    <small>{scope ? zh ? '保存到当前项目，项目成员可见' : 'Visible to project members' : zh ? '保存到个人笔记' : 'Save as a private note'}</small>
    <textarea data-search="" aria-label={zh ? '笔记内容' : 'Note text'} value={text} rows={5} onChange={e => edit(e.target.value)} />
    <ActionError error={save.error} />
    <button className={styles.primary} disabled={save.busy || !text.trim()}>{zh ? '保存笔记' : 'Save note'}</button>
  </form>
}
