import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, ArrowUp, AtSign, BookOpen, FileText, FolderPlus, Highlighter, Languages, LibraryBig, PanelLeft, Plus, Quote, Star, Upload } from 'lucide-react'
import { lazy, Suspense, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { PanelProps } from '../../panels/contract'
import { useMobile } from '../../ui/mobile'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { projectOptions } from '../workbench/queries'
import { useDesk } from './desk'
import { ProjectDialog } from './project'
import Planner from './planner'
import { useItems } from './items'
import { Courses } from '../learning/courses'
import { ResearchPanel } from './research'
import { Queue, Routines, Shelf, TodoList } from './studio-views'
import { InboxCaptures } from './inbox'
import ui from './studio.module.css'
import s from './desk.module.css'
import pane from './work-panels.module.css'

const PDF = lazy(() => import('../viewers/pdf'))
const Conversation = lazy(() => import('../conversations/page').then(module => ({ default: module.ConversationView })))

function Paper({ panel, library }: Pick<PanelProps, 'panel'> & { library: () => void }) {
  const { t } = useTranslation()
  const mobile = useMobile()
  const { paper, setPaper, note, setNote, quote, active, page, setPage, speak } = useDesk()
  const zh = panel.locale.startsWith('zh')
  const picker = useRef<HTMLInputElement>(null)
  const [key, retry] = useState(0)
  const [added, mark] = useState(false)
  const notes = useItems('org.mantle.research.reading', panel.scope.kind === 'project' ? panel.scope.id : undefined, !!paper)
  const [history, view] = useState(false)
  const [notesOpen, setNotesOpen] = useState(true)
  const notesId = useId()
  const marks = notes.rows.filter(r => r.body.file === paper?.name && r.body.size === paper?.size)
  const title = zh ? '阅读重点' : 'Reading notes'
  function sendExcerpt(translation = false) {
    if (!paper) return
    const citation = '《' + paper.name + '》 · p.' + page
    quote([translation && (zh ? '请翻译以下段落' : 'Translate the following'), citation, note.trim()].filter(Boolean).join('\n'))
    mark(true)
    if (mobile) panel.openPanel('documents')
    else speak()
  }
  return <div className={[s.paper, pane.pane, pane.paper].join(' ')}>
    <header className={pane.toolbar}>
      <strong className={pane.paperTitle} title={paper?.name}>{paper?.name ?? (zh ? '当前论文' : 'Current paper')}</strong>
      <input type="file" hidden ref={picker} accept=".pdf,application/pdf" onChange={event => {
        const next = event.target.files?.[0]
        if (!next) return
        setPaper(next)
        setPage(1)
        setNote('')
        mark(false)
        retry(value => value + 1)
        event.target.value = ''
      }} />
      <button onClick={library}><LibraryBig />{zh ? '资料库' : 'Library'}</button>
      {paper && <button onClick={() => picker.current?.click()}><Upload />{zh ? '更换 PDF' : 'Open PDF'}</button>}
      {paper && <button aria-pressed={notesOpen} aria-controls={notesId} onClick={() => setNotesOpen(open => !open)}>
        <PanelLeft size={15} />{zh ? '阅读侧栏' : 'Reading sidebar'}
      </button>}
    </header>
    {/* Prototype reader actions: sidebar, translate, highlight, reading notes. Disabled until a paper is open. */}
    <nav className={pane.readerBar} aria-label={zh ? '阅读工具' : 'Reading tools'}>
      <button disabled={!paper} aria-pressed={!!paper && notesOpen} onClick={() => setNotesOpen(open => !open)}><PanelLeft size={14} />{zh ? '侧栏' : 'Sidebar'}</button>
      <button disabled={!paper || !note.trim()} onClick={() => sendExcerpt(true)}><Languages size={14} />{zh ? '翻译' : 'Translate'}</button>
      <button disabled={!paper || !note.trim() || notes.action.busy} onClick={() => paper && void notes.save({
        title: paper.name.slice(0, 120) + ' · p.' + page, file: paper.name, size: paper.size, page, text: note.trim(),
      }, undefined, () => view(true))}><Highlighter size={14} />{zh ? '重点高亮' : 'Highlight'}</button>
      <button disabled={!paper} aria-pressed={history} onClick={() => { setNotesOpen(true); view(value => !value) }}><Star size={14} />{zh ? '阅读重点' : 'Highlights'}{paper ? ' ' + marks.length : ''}</button>
    </nav>
    {paper ? <div className={pane.paperGrid} data-notes={notesOpen}>
      <div className={pane.reader}>
        <Suspense fallback={<p role="status">{t('viewer.loading')}</p>}>
          <PDF key={key} file={paper} start={page} onPage={next => { setPage(next); mark(false) }} reload={() => retry(value => value + 1)} />
        </Suspense>
      </div>
      <section className={pane.paperNotes} id={notesId} hidden={!notesOpen}>
        <strong>{title}</strong>
        <textarea rows={2} value={note} maxLength={1800} onChange={e => { setNote(e.target.value); mark(false) }}
          aria-label={title} placeholder={zh ? '记下要点或粘贴原文，引用时附上页码' : 'Add notes or an excerpt to quote with the page number'} />
        <div className={pane.actions}>
          <button onClick={() => sendExcerpt()}><Quote size={15} />{zh ? '引用到对话' : 'Quote in chat'}</button>
          <button onClick={() => sendExcerpt(true)} disabled={!note.trim()}>{zh ? '翻译摘录' : 'Translate excerpt'}</button>
          <button disabled={!note.trim() || notes.action.busy} onClick={() => void notes.save({
            title: paper.name.slice(0, 120) + ' · p.' + page, file: paper.name, size: paper.size, page, text: note.trim(),
          }, undefined, () => view(true))}>{zh ? '保存重点' : 'Save highlight'}</button>
          <button aria-pressed={history} onClick={() => view(value => !value)}>{zh ? '批注' : 'Notes'} · {marks.length}</button>
        </div>
        <ActionError error={notes.action.error}/>
        {added && <small role="status">{active ? zh ? '已放入群聊草稿' : 'Added to draft' : zh ? '请先选择群聊' : 'Select a chat'}</small>}
        {history && <div className={pane.noteList}>
          <QueryStatus {...notes.query} />
          {notes.query.isSuccess && !marks.length && <p>{zh ? '这篇论文还没有批注' : 'This paper has no saved notes yet'}</p>}
          {marks.map(row => <button className={shared.button} key={row.id} onClick={() => {
            const nextPage = Number(row.body.page) || 1
            if (nextPage !== page) {
              setPage(nextPage)
              retry(value => value + 1)
            }
            setNote(String(row.body.text))
            mark(false)
            view(false)
          }}>p.{String(row.body.page)} · {String(row.body.text)}</button>)}
          {notes.query.hasNextPage && <button className={shared.button} disabled={notes.query.isFetchingNextPage}
            onClick={() => void notes.query.fetchNextPage()}>{zh ? '加载更多' : 'Load more'}</button>}
        </div>}
      </section>
    </div> : <div className={s.empty}>
      <div className={s.book}><BookOpen /></div>
      <strong>{zh ? '打开一篇论文' : 'Open a paper'}</strong>
      <p>{zh ? '本地阅读 PDF，记录重点，按页引用到群聊草稿。' : 'Read locally, take notes and quote a page in a draft.'}</p>
      <button className={shared.primary} onClick={() => picker.current?.click()}><Upload size={15} />{zh ? '选择本地 PDF' : 'Choose a PDF'}</button>
    </div>}
  </div>
}

function Projects() {
  const { moveReading, paper, pending, setPending } = useDesk()
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const projects = useQuery(projectOptions(useViewer().profile.user_id))
  const [creating, create] = useState(false)
  return <div className={s.empty}>
    <strong>{zh ? '在项目中开始协作' : 'Choose a project to collaborate'}</strong>
    <p>{zh ? '群聊和共享记忆仅使用所选项目的范围。' : 'Chat and shared memory belong to the selected project.'}</p>
    <div className={s.chips}>
      {projects.data?.map(p => <Link key={p.id} onClick={event => {
        if (!event.ctrlKey && !event.metaKey && !event.shiftKey) moveReading(p.id)
      }} to="/workspace" search={{ scope: p.id, space: 'research' }}>{p.title ?? p.id}</Link>)}
      <button onClick={() => create(true)}><FolderPlus />{zh ? '新建科研项目' : 'New research project'}</button>
    </div>
    {pending && <div className={s.pending}><span>{pending}</span>
      <button onClick={() => setPending('')}>{zh ? '清除引用' : 'Clear quote'}</button></div>}
    {paper && <small>{zh ? '选择项目后继续阅读，已有阅读进度的项目会恢复原论文。' : 'Continue reading or resume the project’s current paper.'}</small>}
    {creating && <ProjectDialog research onCreate={moveReading} close={() => create(false)} />}
  </div>
}

export function Group({ workspace }: Pick<PanelProps, 'workspace'>) {
  const { active, chats, pending, select, created, setPending } = useDesk()
  const { openTool } = useWorkbench()
  const { t } = useTranslation()
  const zh = useTranslation().i18n.language.startsWith('zh')
  const [message, type] = useState('')
  const { changeDraft } = useWorkbench()
  const prompts = workspace.space === 'daily' ? zh ? ['明天怎么安排','这周进度写成周报','帮我整理材料'] : ['Tomorrow','Weekly report']
    : workspace.space === 'learning' ? zh ? ['用我懂的讲一遍','出 3 道诊断题','给孤立点补联系'] : ['Explain','Quiz me']
      : zh ? ['总结这一节','这段做成复习卡','和基线对比'] : ['Summarize','Make cards','Compare']
  const [missing, warn] = useState(false)
  const state = useAction()
  const id = useId()
  const project = workspace.scope
  if (!project && workspace.space === 'research') return <Projects />
  const title = project ? workspace.name + (zh ? ' 群聊' : ' chat') : workspace.name + (zh ? '群聊' : ' chat')
  if (active) return <>
    {pending && <div className={s.pending}><span>{pending}</span>
      <button onClick={() => select(active.id)}>{zh ? '放入群聊草稿' : 'Add to draft'}</button>
      <button onClick={() => setPending('')}>{zh ? '清除引用' : 'Clear quote'}</button></div>}
    <Conversation key={active.id} id={active.id} docked />
  </>
  // Prototype: the dock is always a conversation. With no group chat yet, the composer starts one with the
  // workspace bots; the first message lands as a draft in the new chat so it is still confirmed before sending.
  return <div className={s.compose} data-room={workspace.studio || undefined} data-starter="">
    {pending && <div className={s.pending}><span>{pending}</span>
      <button onClick={() => setPending('')}>{zh ? '清除引用' : 'Clear quote'}</button></div>}
    {chats.length > 0 && <div className={s.chips}>
      {chats.map(c => <button key={c.id} onClick={() => select(c.id)}>{c.title || t('m2.unnamed')}</button>)}
    </div>}
    <form className={s.starter} onSubmit={event => {
      event.preventDefault()
      const values = new FormData(event.currentTarget)
      const bot_ids = values.getAll(id).map(String).filter(key => workspace.bots.some(b => b.id === key))
      if (!bot_ids.length) { warn(true); return }
      void state.action(async () => {
        const chat = responseData(await api.POST('/v1/conversations', { body: {
          bot_ids, kind: project ? 'project' : 'direct', scope_id: project ?? null, title,
        } }))
        created(chat)
        if (message.trim()) changeDraft(chat.id, old => ({ ...old, text: [old.text, message].filter(Boolean).join('\n'), key: undefined }))
      })
    }}>
      <div className={s.empty}>
        {workspace.bots.length ? <>
          <div className={s.faces}>{workspace.bots.slice(0, 5).map(bot => <BotAvatar key={bot.id} bot={bot} />)}</div>
          <p>{zh ? `和 ${workspace.bots.map(b => b.name).join('、')} 一起聊。发出第一句话就会建好群聊。`
            : `Talk with ${workspace.bots.map(b => b.name).join(', ')}. Your first message starts the group chat.`}</p>
          <details className={s.who}>
            <summary>{zh ? '成员' : 'Members'} · {workspace.bots.length}</summary>
            <div className={s.chips}>
              {workspace.bots.map(bot => <label key={bot.id}>
                <input type="checkbox" name={id} value={bot.id} onChange={() => warn(false)} defaultChecked />
                <BotAvatar bot={bot} />{bot.name}</label>)}
            </div>
          </details>
        </> : <>
          <p>{zh ? '这个工作面还没有 Bot。先建一个，再开始群聊。' : 'Add a bot to this workspace to start chatting.'}</p>
          <button className={shared.button} type="button" onClick={() => openTool({ view: 'create', scope: project })}>
            <Plus size={15} />{zh ? '创建 Bot' : 'Create bot'}</button>
        </>}
      </div>
      <div className={s.startChat}>
        <div>{prompts.map(text => <button key={text} type="button" onClick={() => type(text)}>{text}</button>)}</div>
        <section>
          <textarea value={message} onChange={e => type(e.target.value)} placeholder={zh ? '@ 某个 Bot，或直接发言' : 'Message the group…'} maxLength={8000}
            aria-label={zh ? '给群聊的消息' : 'Message'}
            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit() } }} />
          <footer><AtSign size={15}/><small>{zh ? 'Enter 发送 · 首条消息会先放进新群聊的草稿' : 'Enter to send · the first message opens as a draft'}</small>
            <button disabled={state.busy || !workspace.bots.length} type="submit" aria-label={zh ? '发送' : 'Send'}><ArrowUp size={17}/></button>
          </footer>
        </section>
      </div>
      {missing && <small role="alert">{zh ? '至少选择一位 Bot' : 'Choose at least one bot'}</small>}
      <ActionError error={state.error} />
    </form>
  </div>
}

export default function SurfaceView({ workspace, panel, id, children }: PanelProps & { id: string; children: ReactNode }) {
  const { t } = useTranslation()
  const zh = panel.locale.startsWith('zh')
  const { active, chats, select, notes, setNotes, inbox, setInbox } = useDesk()
  const [base, setBase] = useState(false)
  const chat = id === 'documents'
  function original(value: boolean) { if (chat) setNotes(value); else setBase(value) }
  if (chat ? notes : base) return <>
    <div className={s.bar}><button onClick={() => original(false)}><ArrowLeft />{zh ? '返回工作面' : 'Back to workspace'}</button></div>
    {children}
  </>
  if (workspace.studio) {
    if (workspace.space === 'learning' && id === 'library') return <Shelf library={() => original(true)} />
    if (workspace.space === 'learning' && (id === 'tasks' || id === 'documents')) return <div className={ui.sheet}>
      <Courses exam={id === 'documents'} />
      <button onClick={() => original(true)}>{t(id === 'tasks' ? 'm2.tasks' : 'panels.documents')}</button>
    </div>
    if (workspace.space === 'research') {
      if (['experiments','overview','usage','memory','devices'].includes(id))
        return <ResearchPanel id={id} scope={workspace.scope} original={() => original(true)} />
      if (id !== 'tasks' && id !== 'library') return <>{children}</>
      if (id === 'tasks') return <Queue scope={workspace.scope} original={() => original(true)} />
    }
    if (workspace.space === 'daily') {
      if (id === 'library') return <>{children}</>
      if (id === 'files' || id === 'documents') return <TodoList goals={chat} original={() => original(true)} />
      if (id === 'tasks') return <div className={s.team}>
        <div className={s.bar}>
          <button aria-pressed={inbox} onClick={() => setInbox(true)}>{zh ? '收件箱' : 'Inbox'}</button>
          <button aria-pressed={!inbox} onClick={() => setInbox(false)}>{zh ? '日程' : 'Agenda'}</button>
        </div>
        {inbox ? <InboxCaptures members={workspace.bots} />
          : <Planner calendar={false} original={() => original(true)} />}
      </div>
      if (id === 'overview') return <Routines original={() => original(true)} />
    }
  }
  if (id === 'library') return <Paper panel={panel} library={() => original(true)} />
  if (!chat) return <Planner studio={workspace.studio} calendar={id === 'records'} original={() => original(true)} />
  return <div className={s.team}>
    <div className={s.bar}>
      {active ? <select value={active.id} aria-label={t('m2.conversations')} onChange={e => select(e.target.value)}>
        {chats.map(c => <option key={c.id} value={c.id}>{c.title || t('m2.unnamed')}</option>)}
        <option value="">{zh ? '新建群聊' : 'New group chat'}</option>
      </select> : <strong>{workspace.name}</strong>}
      <button onClick={() => original(true)}><FileText />{zh ? '笔记' : 'Notes'}</button>
    </div>
    <Group workspace={workspace} />
  </div>
}
