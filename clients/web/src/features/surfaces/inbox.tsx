import { useQueryClient } from '@tanstack/react-query'
import { Bell, Brain, CalendarDays, CheckSquare, NotebookPen, SlidersHorizontal, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { useNoticeFeed } from '../inbox/page'
import { panelKey } from '../../panels/api'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { m2Key } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import s from './inbox.module.css'

type Notice = components['schemas']['Notice']
type Target = 'todo' | 'event' | 'note' | 'memory'

// Prototype 收件箱: everything bots capture lands here first; you choose where it goes. Until the capture
// API (m34 D-02) exists the items are inbox notices, and "放进去" writes a real to-do, dated item, note or memory.
export function InboxCaptures({ members }: { members: Bot[] }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const { settings } = useWorkbench()
  const feed = useNoticeFeed(user, 'inbox')
  const rows = [...new Map(feed.data?.pages.flatMap(p => p.items.map(row => [row.id, row] as const))).values()]
    .filter(row => !row.read_at)
  const guess = (row: Notice): Target => row.kind === 'memory.question' ? 'memory'
    : row.kind === 'digest.ready' || row.kind === 'workflow.notice' ? 'note' : 'todo'
  const kinds: [Target, string, typeof CheckSquare][] = [
    ['todo', zh ? '待办' : 'To-do', CheckSquare], ['event', zh ? '日程' : 'Agenda', CalendarDays],
    ['note', zh ? '笔记' : 'Note', NotebookPen], ['memory', zh ? '记忆' : 'Memory', Brain],
  ]
  const [only, filter] = useState<Target>()
  const counts = Object.fromEntries(kinds.map(([key]) => [key, rows.filter(row => guess(row) === key).length]))
  const shown = only ? rows.filter(row => guess(row) === only) : rows
  return <div className={s.inbox}>
    <header>
      <strong>{zh ? '收件箱' : 'Inbox'}</strong>
      <p>{zh ? 'Bot 从聊天、邮件、文件、各工作面里捕获的东西都先到这里。你确认放到哪里，Bot 会学你的习惯，以后少问。'
        : 'Whatever bots capture lands here first. You decide where it goes.'}</p>
      <button className={s.rules} onClick={() => settings.open({ view: 'automation', space: 'daily' })}><SlidersHorizontal size={14} />{zh ? '捕获规则' : 'Capture rules'}</button>
    </header>
    <div className={s.kinds}>{kinds.map(([key, label, Icon]) => <button key={key} aria-pressed={only === key}
      onClick={() => filter(only === key ? undefined : key)}><Icon size={13} />{label} {counts[key]}</button>)}</div>
    <QueryStatus {...feed} />
    {feed.isSuccess && !shown.length && <p className={s.empty}><Bell size={18} />{zh ? '收件箱是空的。Bot 捕获到东西会先放到这里。' : 'Nothing captured yet.'}</p>}
    {shown.map(row => <Capture key={row.id} row={row} kinds={kinds} initial={guess(row)}
      bot={members.find(bot => bot.id === row.source.bot_id)} />)}
  </div>
}

function Capture({ row, bot, kinds, initial }: { row: Notice; bot?: Bot; initial: Target; kinds: [Target, string, typeof CheckSquare][] }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const cache = useQueryClient()
  const state = useAction()
  const [target, choose] = useState<Target>(initial)
  const [key] = useState(() => uuidv7())
  const Icon = kinds.find(([k]) => k === target)?.[2] ?? CheckSquare
  const scope = 'user:' + user
  async function read() {
    requireOk(await api.POST('/v1/notifications/read', { body: { ids: [row.id] } }))
    await cache.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
  }
  function accept() {
    void state.action(async () => {
      const text = row.title + (row.body ? ' — ' + row.body : '')
      const headers = { 'Idempotency-Key': key }
      if (target === 'memory') responseData(await api.POST('/v1/memory', { headers, body: { scope, content: text.slice(0, 4000), kind: 'fact', importance: 0.5 } }))
      else if (target === 'note') responseData(await api.POST('/v1/records', { headers, body: { type: 'note', scope, body: { text } } }))
      else {
        const due = target === 'event' ? new Date(Date.now() + 86_400_000) : null
        if (due) due.setHours(9, 0, 0, 0)
        responseData(await api.POST('/v1/records', { headers, body: { type: 'todo', scope,
          body: { text: row.title, tags: due ? ['calendar-reminder'] : [], due: due?.toISOString() ?? null } } }))
      }
      await cache.invalidateQueries({ queryKey: panelKey(user, scope) })
      await read()
    })
  }
  return <article className={s.card}>
    <div className={s.head}><i><Icon size={15} /></i>
      <div><b>{row.title}</b>{row.body && <q>{row.body}</q>}
        <small>{bot ? <BotAvatar bot={bot} /> : null}{bot?.name ?? 'Mantle'} · {new Date(row.created_at).toLocaleString(zh ? 'zh-CN' : 'en', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</small>
      </div>
    </div>
    <div className={s.act}>
      <select value={target} aria-label={zh ? '放到哪里' : 'Destination'} onChange={e => choose(e.target.value as Target)}>
        {kinds.map(([k, label]) => <option key={k} value={k}>{(zh ? '放到：' : 'To: ') + label}</option>)}
      </select>
      <button className={s.primary} disabled={state.busy} onClick={accept}>{zh ? '放进去' : 'File it'}</button>
      <button className={s.dismiss} disabled={state.busy} aria-label={zh ? '忽略' : 'Dismiss'} title={zh ? '忽略' : 'Dismiss'}
        onClick={() => void state.action(read)}><X size={15} /></button>
    </div>
    <ActionError error={state.error} />
  </article>
}
