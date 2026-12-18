import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Outlet, useNavigate, useRouterState } from '@tanstack/react-router'
import { Activity, Blocks, BookOpen, Cable, ChartNoAxesColumn, FlaskConical, History, PanelsTopLeft, LayoutGrid, Laptop, LogOut, Plus, Search, Settings2, ShieldCheck, Workflow } from 'lucide-react'
import { createContext, lazy, Suspense, use, useCallback, useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useStore } from 'zustand'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useInboxActivity } from '../inbox/activity'
import { workspaceFeatures } from '../auth/features'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useOptionalViewer, useSignOut, useViewer } from '../auth/viewer'
import { botsQuery, conversationList, projectOptions } from './queries'
import type { Bot, Conversation } from './queries'
import { TransferFeed } from '../devices/transfer-feed'
import { useWorkbenchEvents } from './realtime'
import type { Connection } from '../../realtime/socket'
import { createNoteDrafts } from '../../panels/drafts'
import { createPanelEvents } from '../../panels/events'
import type { PanelEvents } from '../../panels/events'
import { useMobile } from '../../ui/mobile'
import type { ChatDraft } from '../auth/viewer'
import { InboxLink } from './mobile-tabs'
import { MobileMenu } from './mobile-menu'
import Palette from './palette'
import { AutomationBadge, BotAvatar, useAutomationCounts } from './avatar'
import { PinnedResources } from '../assistant/resources'
import type { AutomationCounts } from './avatar'
import styles from './workbench.module.css'

const Xiaomo = lazy(() => import('../assistant/xiaomo'))

export type { ChatDraft } from '../auth/viewer'
export { BotAvatar } from './avatar'
type WorkspaceState = {
  connection: Connection
  presence: ReturnType<typeof useWorkbenchEvents>['presence']
  typing: (id: string, cursor: number) => void
  panelEvents: PanelEvents
  watchBot: (id: string) => () => void
  watchChat: (id: string) => () => void
  noteDrafts: ReturnType<typeof createNoteDrafts>
  drafts: Record<string, ChatDraft>
  changeDraft: (id: string, update: (draft: ChatDraft) => ChatDraft) => void
  search: () => void
  openNew: (botId?: string, project?: string, prompt?: string) => void
}
const workspaceContext = createContext<WorkspaceState | null>(null)
const emptyDraft: ChatDraft = { text: '' }

export function useWorkbench() {
  const state = use(workspaceContext)
  if (!state) throw new Error('Missing Mantle workspace')
  return state
}

export function SearchTrigger() {
  const { search } = useWorkbench()
  const { t } = useTranslation()
  return <button type="button" className={styles.searchTrigger} onClick={search} aria-haspopup="dialog"
    aria-label={t('commands.title')} aria-keyshortcuts="Control+k Meta+k" title={t('commands.title') + ' · Ctrl / ⌘ K'}>
    <Search size={18} /><span>{t('commands.button')}</span>
  </button>
}

export function WorkbenchNav() {
  const { profile } = useViewer()
  const mobile = useMobile()
  const features = useQuery(workspaceFeatures)
  const { t } = useTranslation()
  if (mobile && features.data?.layouts) return null
  return <nav className={styles.rail} aria-label={t('workspace.navigation')}>
    <Link to="/" aria-label="Mantle" className={styles.logo}>M</Link>
    {features.data?.layouts && <SearchTrigger />}
    {features.data?.layouts ? <Link to="/workspace"><LayoutGrid />{t('layouts.workspace')}</Link>
      : <Link to="/" activeOptions={{ exact: true }}><LayoutGrid />{t('m2.overview')}</Link>}
    {features.data?.layouts && <InboxLink user={profile.user_id} />}
    {features.data?.approvals && !features.data.layouts && <Link to="/approvals"><ShieldCheck />{t('inbox.approvals')}</Link>}
    {features.data?.layouts && <Link to="/templates"><PanelsTopLeft />{t('continuity.nav')}</Link>}
    {features.data?.layouts && <Link to="/actions"><History />{t('actions.nav')}</Link>}
    <Link to="/tasks"><Activity />{t('m2.tasks')}</Link>
    {features.data?.approvals && <Link to="/automations"><Workflow />{t('auto.nav')}</Link>}
    <Link to="/experiments"><FlaskConical />{t('experiments.nav')}</Link>
    {features.data?.memory && <Link to="/memory"><BookOpen />{t('memory.nav')}</Link>}
    <Link to="/usage"><ChartNoAxesColumn />{t('m2.usage')}</Link>
    <Link to="/settings/providers" className={styles.desktopNav}><Cable />{t('m2.providers')}</Link>
    <Link to="/settings/models" className={styles.desktopNav}><Blocks />{t('m2.models')}</Link>
    <Link to="/devices" className={styles.desktopNav}><Laptop />{t('m2.device')}</Link>
    <Link to="/settings/security" className={styles.settingsLink}><Settings2 />{t('m2.settings')}</Link>
  </nav>
}

function SidebarBot({ bot, chats, counts }: { bot: Bot; chats: Conversation[]; counts?: AutomationCounts }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { openNew } = useWorkbench()

  function open() {
    const chat = chats.find((entry) => !entry.archived_at && entry.kind === 'direct'
      && entry.bot_ids.length === 1 && entry.bot_ids[0] === bot.id)
    if (chat) void navigate({ to: '/c/$conversationId', params: { conversationId: chat.id } })
    else openNew(bot.id)
  }

  return <li>
    <div className={styles.botRow}>
      <button type="button" className={styles.botOpen} onClick={open}>
        <BotAvatar bot={bot} />
        <span><strong>{bot.name}</strong><small>{t(`m2.botSettings.${bot.status}`)}</small></span>
        <AutomationBadge counts={counts} />
      </button>
      <Link to="/bots/$botId/settings" params={{ botId: bot.id }} className={styles.iconButton}
        aria-label={`${t('m2.botSettings.edit')} · ${bot.name}`}><Settings2 size={16} /></Link>
    </div>
  </li>
}

function WorkspaceSidebar() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { openNew } = useWorkbench()
  const bots = useQuery(botsQuery(profile.user_id))
  const conversations = useQuery(conversationList(profile.user_id))
  const features = useQuery(workspaceFeatures)
  const counts = useAutomationCounts(profile.user_id, !!features.data?.approvals)
  return <aside className={styles.sidebar} aria-label={t('m2.conversations')}>
    <div className={styles.sideTitle}>
      <h2>{t('m2.conversations')}</h2>
      <button type="button" className={styles.iconButton} aria-label={t('m2.newConversation')} onClick={() => openNew()}><Plus size={17} /></button>
    </div>
    <QueryStatus {...conversations} />
    {conversations.data && (
      <ul className={styles.sideList}>
        {conversations.data.map((chat) => <li key={chat.id}>
          <Link to="/c/$conversationId" params={{ conversationId: chat.id }}>
            <BotAvatar bot={bots.data?.find((bot) => bot.id === chat.bot_ids[0])} />
            <span>{chat.title || t('m2.unnamed')}</span>
          </Link>
        </li>)}
        {conversations.data.length === 0 && <li className={styles.empty}>{t('m2.noConversations')}</li>}
      </ul>
    )}
    <div className={styles.sideTitle}>
      <h2>{t('m2.bots')}</h2>
      <Link to="/bots/new" className={styles.iconButton} aria-label={t('m2.newBot')}><Plus size={17} /></Link>
    </div>
    <QueryStatus {...bots} />
    {bots.data && <ul className={styles.sideList}>
      {bots.data.map((bot) => <SidebarBot key={bot.id} bot={bot} chats={conversations.data ?? []} counts={counts.get(bot.id)} />)}
      {bots.data.length === 0 && <li className={styles.empty}>{t('m2.noBots')}</li>}
    </ul>}
  </aside>
}

type NewChat = { initialBot?: string; project?: string; prompt?: string }

function NewConversationDialog({ initialBot, project, prompt, onClose }: NewChat & { onClose: () => void }) {
  const { changeDraft } = useWorkbench()
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const navigate = useNavigate()
  const state = useAction()
  const bots = useQuery(botsQuery(profile.user_id))
  const projects = useQuery(projectOptions(profile.user_id))

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const title = String(form.get('title') ?? '').trim()
    const project = String(form.get('project') ?? '')
    const bot_ids = form.getAll('bot').map(String)
    void state.action(async () => {
      const chat = responseData(await api.POST('/v1/conversations', {
        body: { title: title || null, kind: project ? 'project' : 'direct', scope_id: project || null, bot_ids },
      }))
      const text = String(form.get('prompt') ?? '').trim()
      if (text) changeDraft(chat.id, () => ({ text }))
      void query.invalidateQueries({ queryKey: conversationList(profile.user_id).queryKey })
      onClose()
      await navigate({ to: '/c/$conversationId', params: { conversationId: chat.id } })
    })
  }

  return <Dialog.Root open onOpenChange={(value) => { if (!value && !state.busy) onClose() }}>
    <Dialog.Portal><Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={`${shared.dialog} ${shared.section}`}>
        <Dialog.Title>{t('m2.newConversation')}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{t('m2.selectBot')}</Dialog.Description>
        <form className={shared.form} onSubmit={submit}>
          <Input label={t('m2.optionalTitle')} name="title" maxLength={200} />
          {prompt && <label className={shared.field}>{t('panels.draft')}
            <textarea name="prompt" rows={3} maxLength={4000} defaultValue={prompt} />
          </label>}
          <QueryStatus {...projects} />
          {projects.data && projects.data.length > 0 && <label className={shared.field}>{t('m2.project')}
            <select name="project" defaultValue={project}><option value="">{t('m2.noProject')}</option>
              {projects.data.map((project) => <option key={project.id} value={project.id}>{project.title ?? project.id}</option>)}
            </select>
          </label>}
          <fieldset className={styles.participants}><legend>{t('m2.participant')}</legend>
            <QueryStatus {...bots} />
            {bots.data?.map((bot) => <label key={bot.id}><input type="checkbox" name="bot" value={bot.id}
              defaultChecked={initialBot === bot.id} />{bot.name}</label>)}
            {bots.data?.length === 0 && <p>{t('m2.noBots')}</p>}
          </fieldset>
          <ActionError error={state.error} />
          <div className={shared.actions}>
            <button className={shared.primary} disabled={state.busy || bots.isPending}>{t('m2.create')}</button>
            <Dialog.Close type="button" className={shared.button} disabled={state.busy}>{t('m2.cancel')}</Dialog.Close>
          </div>
        </form>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

function Workbench({ children }: { children: ReactNode }) {
  const { t } = useTranslation()
  const { profile, chatDrafts } = useViewer()
  const path = useRouterState({ select: ({ location }) => location.pathname })
  const selected = /^\/c\/([^/]+)\/?$/.exec(path)?.[1] ?? null
  const drafts = useStore(chatDrafts)
  const discardDraft = useCallback((id: string) => chatDrafts.setState((current) => {
    const { [id]: discarded, ...remaining } = current
    return discarded ? remaining : current
  }, true), [chatDrafts])
  const [watchedBots, setWatchedBots] = useState<string[]>([])
  const watchBot = useCallback((id: string) => {
    setWatchedBots((ids) => [...ids, id])
    return () => setWatchedBots((ids) => ids.filter((_, index) => index !== ids.indexOf(id)))
  }, [])
  const [watched, setWatched] = useState<string[]>([])
  const watchChat = useCallback((id: string) => {
    setWatched((ids) => [...ids, id])
    return () => setWatched((ids) => ids.filter((_, index) => index !== ids.indexOf(id)))
  }, [])
  const [noteDrafts] = useState(createNoteDrafts)
  const [panelEvents] = useState(() => createPanelEvents(profile.user_id))
  const panels = /^\/(?:(?:workspace|library)\/?$|(?:files|p|d)\/)/.test(path)
  const [newChat, setNewChat] = useState<NewChat | null>(null)
  const [searching, setSearching] = useState(false)
  const features = useQuery(workspaceFeatures)
  const enabled = !!features.data?.layouts
  useInboxActivity(enabled && !!features.data?.approvals, profile.user_id, profile.time_zone)
  const mobile = useMobile() && enabled
  const { connection, presence, typing, transferFeed } = useWorkbenchEvents(profile.user_id, watched, discardDraft, panelEvents.publish, enabled, watchedBots)
  useEffect(() => {
    if (!enabled) return
    function open(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k' || event.shiftKey
        || event.altKey || event.isComposing || event.repeat || event.defaultPrevented) return
      if (!searching && document.querySelector('[role="dialog"], [role="alertdialog"]')) return
      event.preventDefault()
      setSearching((current) => !current)
    }
    window.addEventListener('keydown', open)
    return () => window.removeEventListener('keydown', open)
  }, [enabled, searching])
  useEffect(() => { setSearching(false) }, [path])
  const signOut = useSignOut()
  const logout = useAction()

  const changeDraft = useCallback((id: string, update: (draft: ChatDraft) => ChatDraft) => {
    chatDrafts.setState((current) => ({ [id]: update(current[id] ?? emptyDraft) }))
  }, [chatDrafts])

  const label = selected ? 'conversations' : path === '/tasks' ? 'tasks' : path === '/usage' ? 'usage'
    : path.includes('/providers') ? 'providers' : path.includes('/models') ? 'models'
      : path.startsWith('/bots') ? 'bots' : 'overview'

  return <TransferFeed.Provider value={transferFeed}><workspaceContext.Provider value={{ connection, presence, typing, panelEvents, noteDrafts, watchChat, watchBot, drafts, changeDraft, search: () => setSearching(true), openNew: (initialBot, project, prompt) => setNewChat({ initialBot, project, prompt }) }}>
    {panels ? <div data-mantle-workspace>{children}</div> : <div className={styles.workspace} data-mobile={mobile || undefined} data-mantle-workspace data-home={path === '/' || undefined}>
      <WorkbenchNav />
      {(!mobile || path === '/') && <WorkspaceSidebar />}
      <div className={styles.body}>
        <header className={styles.topbar}>
          <div className={styles.titleGroup}>
            {mobile && path === '/' ? <span className={styles.brand}>Mantle</span>
              : <strong>{path.startsWith('/automations') ? t('auto.title') : path.startsWith('/templates') ? t('continuity.title') : path.startsWith('/actions') ? t('actions.title') : path.startsWith('/approvals') ? t('inbox.approvals') : path.startsWith('/inbox') ? t('inbox.title') : path.startsWith('/imports') ? t('imports.title') : /^\/memory\/?$/.test(path) ? t('memory.nav') : t(`m2.${label}`)}</strong>}
            <span className={styles.connection} data-state={connection} role="status">{t(`m2.connection.${connection}`)}</span>
          </div>
          {mobile ? <div className={styles.mobileTools}><SearchTrigger /><MobileMenu /></div>
            : <div className={styles.topActions}>
              <PinnedResources />
              <button type="button" className={shared.primary} onClick={() => setNewChat({})}>
                <Plus size={16} />{t('m2.newConversation')}
              </button>
              <Link to="/settings/security" className={styles.profile}>{profile.username}</Link>
              {profile.is_admin && <Link to="/admin" className={styles.profile}>{t('admin.title')}</Link>}
              <button type="button" className={styles.iconButton} aria-label={t('auth.logout')} disabled={logout.busy}
                onClick={() => { void logout.action(signOut) }}><LogOut size={17} /></button>
            </div>}
        </header>
        <ActionError error={logout.error} />
        {children}
      </div>
    </div>}
    {enabled && searching && <Palette close={() => setSearching(false)} newChat={() => setNewChat({})} memory={!!features.data?.memory} />}
    {newChat && <NewConversationDialog {...newChat} onClose={() => setNewChat(null)} />}
    {enabled && !mobile && <Suspense fallback={null}><Xiaomo /></Suspense>}
  </workspaceContext.Provider></TransferFeed.Provider>
}

export function WorkbenchLayout() {
  const viewer = useOptionalViewer()
  return viewer ? <Workbench key={viewer.profile.user_id}><Outlet /></Workbench> : <Outlet />
}
