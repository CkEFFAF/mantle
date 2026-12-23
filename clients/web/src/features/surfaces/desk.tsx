import { useQueryClient } from '@tanstack/react-query'
import { BookOpen, CalendarDays, ChartLine, Code, Flag, Medal, NotebookPen, ScrollText, WandSparkles, FileText, FolderOpen, Library, ListChecks, MessagesSquare, Repeat, Target } from 'lucide-react'
import { createContext, use, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import type { WorkspaceData } from '../../panels/contract'
import { useNarrow } from '../../ui/mobile'
import { useDefaults } from './items'
import { studyPanel } from '../learning/panels'
import { useViewer } from '../auth/viewer'
import { useWorkbench } from '../workbench/layout'
import { conversationList } from '../workbench/queries'
import type { Conversation } from '../workbench/queries'

export function variant(ctx: WorkspaceData, id: string, zh: boolean) {
  if (!ctx.space || ctx.space === 'home') return
  if (ctx.studio) {
    if (ctx.space === 'learning') {
      if (id === 'library') return { icon: Library, name: zh ? '学习收纳' : 'Study shelf' }
      if (id === 'documents') return { icon: Medal, name: zh ? '考核中心' : 'Tests' }
      if (id === 'tasks') return { icon: WandSparkles, name: zh ? '生成工坊' : 'Studio' }
      if (id === 'overview') return { icon: BookOpen, name: zh ? '学习内容' : 'Reading' }
    }
    if (ctx.space === 'research') {
      if (id === 'experiments') return { icon: ListChecks, name: zh ? '实验记录' : 'Experiments' }
      if (id === 'files') return { icon: Code, name: zh ? '代码' : 'Code' }
      if (id === 'records') return { icon: Library, name: zh ? '研究库' : 'Research library' }
      if (id === 'overview') return { icon: NotebookPen, name: zh ? '论文草稿' : 'Paper draft' }
      if (id === 'devices') return { icon: ChartLine, name: zh ? '实验看板' : 'Dashboard' }
      if (id === 'memory') return { icon: Flag, name: zh ? '基线登记' : 'Baselines' }
      if (id === 'usage') return { icon: ScrollText, name: zh ? '周报' : 'Weekly report' }
      if (id === 'tasks') return { icon: ListChecks, name: zh ? '实验队列' : 'Run queue' }
      if (id === 'documents') return { icon: FileText, name: zh ? '阅读笔记' : 'Reading notes' }
    }
    if (ctx.space === 'daily') {
      if (id === 'tasks') return { icon: ListChecks, name: zh ? '收件箱' : 'Inbox' }
      if (id === 'records') return { icon: CalendarDays, name: zh ? '日历' : 'Calendar' }
      if (id === 'documents') return { icon: Target, name: zh ? '目标' : 'Goals' }
      if (id === 'files') return { icon: ListChecks, name: zh ? '待办' : 'To-dos' }
      if (id === 'library') return { icon: FolderOpen, name: zh ? '集合' : 'Collections' }
      if (id === 'overview') return { icon: Repeat, name: zh ? '例程' : 'Routines' }
    }
  }
  if (ctx.space === 'learning') return studyPanel(id, zh)
  if (id === 'documents') return { icon: MessagesSquare, name: zh ? ctx.space === 'daily' ? '日常群聊' : '项目群聊' : 'Group chat' }
  if (ctx.space === 'research' && id === 'library') return { icon: BookOpen, name: zh ? '论文阅读' : 'Papers' }
  if (ctx.space === 'daily' && id === 'records') return { icon: CalendarDays, name: zh ? '周历' : 'Week' }
  if (ctx.space === 'daily' && id === 'tasks') return { icon: ListChecks, name: zh ? '日程' : 'Agenda' }
}

export type Reading = { paper?: File; note: string; page: number; pending: string }

function useDeskState(workspace: WorkspaceData, wide: boolean) {
  const user = useViewer().profile.user_id
  const client = useQueryClient()
  const { changeDraft, readings } = useWorkbench()
  const key = user + ':' + (workspace.scope ?? '')
  const [initial] = useState(() => workspace.space === 'research' ? readings.get(key) : undefined)
  const [inbox, setInbox] = useState(!!workspace.studio && workspace.space === 'daily')
  const [date, setDate] = useState(() => new Date())
  const [paper, setPaper] = useState<File | undefined>(initial?.paper)
  const [note, setNote] = useState(initial?.note ?? '')
  const [page, setPage] = useState(initial?.page ?? 1)
  const [pending, setPending] = useState(initial?.pending ?? '')
  // File handles and text stay in this signed-in workbench, never in layout storage.
  useEffect(() => {
    if (workspace.space !== 'research') return
    if (paper || pending) readings.set(key, { paper, note, page, pending })
    else readings.delete(key)
  }, [workspace.space, key, readings, paper, note, page, pending])
  function moveReading(scope: string) {
    const target = user + ':' + scope
    if (workspace.space !== 'research' || workspace.scope || !(paper || pending)) return
    const previous = readings.get(target)
    const reading = previous?.paper ? previous : { paper, note, page }
    readings.set(target, { ...reading, pending: [previous?.pending, pending].filter(Boolean).join('\n') })
    if (previous?.paper && paper) readings.set(key, { paper, note, page, pending: '' })
    else readings.delete(key)
  }
  const narrow = useNarrow(wide ? 1743 : 1269)
  const [docked, setDocked] = useState(() => {
    try { return localStorage.getItem('mantle:assistant:' + user) !== 'closed' }
    catch { return true }
  })
  const [drawer, setDrawer] = useState(false)
  if (!narrow && drawer) setDrawer(false)
  const open = narrow ? drawer : docked
  const prefs = useDefaults(workspace.studio ? workspace.space : undefined)
  const [speaker, setSpeaker] = useState<string | undefined>(() => workspace.bots.find(bot => bot.id === prefs.speaker)?.id)
  const [section, switchSection] = useState<'chat' | 'pending' | 'tasks'>('chat')
  function expand(show: boolean) {
    if (narrow) { setDrawer(show); return }
    setDocked(show)
    try { localStorage.setItem('mantle:assistant:' + user, show ? 'open' : 'closed') } catch { /* Session only */ }
  }
  function speak(id?: string) {
    setSpeaker(id)
    switchSection('chat')
    expand(true)
  }
  const [notes, setNotes] = useState(false)
  const chats = workspace.chats.filter(item => !item.archived_at && (workspace.scope
    ? item.kind === 'project' && item.scope_id === workspace.scope
    : (workspace.space === 'daily' || workspace.space === 'learning') && item.scope_id === 'user:' + user && item.kind === 'direct'
      && item.bot_ids.every(id => workspace.bots.some(b => b.id === id))))
  const [current, choose] = useState(() => chats.find(item => item.bot_ids.length > 1 || /群聊|group chat/i.test(item.title ?? ''))?.id)
  const active = chats.find(c => c.id === current)
  function append(id: string, text: string) {
    changeDraft(id, old => ({ ...old, text: [old.text, text].filter(Boolean).join('\n'), key: undefined }))
  }
  function quote(text: string) {
    setNotes(false)
    if (active) append(active.id, text)
    else setPending(old => [old, text].filter(Boolean).join('\n'))
  }
  function select(id: string) {
    choose(id)
    if (pending && id) {
      append(id, pending)
      setPending('')
    }
  }
  function created(chat: Conversation) {
    client.setQueryData(conversationList(user).queryKey, old => [chat, ...(old ?? []).filter(c => c.id !== chat.id)])
    select(chat.id)
  }
  return { inbox, setInbox, speaker, open, narrow, expand, speak, section, switchSection, date, moveReading, setDate, paper, setPaper, note, setNote, page, setPage, pending, setPending,
    active, chats, quote, select, created, notes, setNotes }
}

const context = createContext<ReturnType<typeof useDeskState> | null>(null)
export function Desk({ workspace, children, wide = false }: { workspace: WorkspaceData; children: ReactNode; wide?: boolean }) {
  const value = useDeskState(workspace, wide)
  return <context.Provider value={value}>{children}</context.Provider>
}
export function useOptionalDesk() { return use(context) }
export function useDesk() {
  const desk = use(context)
  if (!desk) throw new Error('Missing desk')
  return desk
}
