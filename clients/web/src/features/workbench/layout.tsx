import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Outlet, useNavigate, useRouterState } from '@tanstack/react-router'
import { Activity, BookOpen, Bot as BotIcon, FlaskConical, History, PanelsTopLeft, LayoutGrid, LogOut, Plus, Search, Settings2, ShieldCheck, Workflow } from 'lucide-react'
import { createContext, use, useCallback, useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useStore } from 'zustand'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useInboxActivity } from '../inbox/activity'
import { isAccountPath, isSettingsPath, workspaceFeatures } from '../auth/features'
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
import { titledContext } from './page-title'
import { SettingsNavigation } from './settings-nav'
import styles from './workbench.module.css'

export type { ChatDraft } from '../auth/viewer'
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

export function BotAvatar({ bot, large = false }: { bot?: Bot; large?: boolean }) {
  const color = bot?.avatar_color
  return <span className={styles.avatar} data-large={large || undefined} aria-hidden="true"
    style={color && /^#[0-9a-f]{6}$/i.test(color) ? { backgroundColor: color } : undefined}>
    <BotIcon size={large ? 23 : 15} strokeWidth={2.2} />
  </span>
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
  const path = useRouterState({ select: ({ location }) => location.pathname })
  const { t } = useTranslation()
  if (mobile && features.data?.layouts) return null
  // Daily work stays here; providers, models, usage, devices, security and admin share Settings.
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
    <Link to="/settings/security" className={styles.settingsLink}
      data-current={isSettingsPath(path) || undefined}><Settings2 />{t('m2.settings')}</Link>
  </nav>
}

function SidebarBot({ bot, chats }: { bot: Bot; chats: Conversation[] }) {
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
      {bots.data.map((bot) => <SidebarBot key={bot.id} bot={bot} chats={conversations.data ?? []} />)}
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

  const title = t(pageTitle(path))
  const settings = isSettingsPath(path)
  const sidebar = path === '/' || selected !== null

  return <TransferFeed.Provider value={transferFeed}><workspaceContext.Provider value={{ connection, presence, typing, panelEvents, noteDrafts, watchChat, watchBot, drafts, changeDraft, search: () => setSearching(true), openNew: (initialBot, project, prompt) => setNewChat({ initialBot, project, prompt }) }}>
    {panels ? <div data-mantle-workspace>{children}</div> : <div className={styles.workspace} data-mobile={mobile || undefined} data-mantle-workspace data-home={path === '/' || undefined} data-sidebar={sidebar || undefined}>
      <WorkbenchNav />
      {sidebar && (!mobile || path === '/') && <WorkspaceSidebar />}
      <div className={styles.body}>
        <header className={styles.topbar}>
          <div className={styles.titleGroup}>
            {mobile && path === '/' ? <span className={styles.brand}>Mantle</span>
              : <h1 className={styles.pageTitle}>{title}</h1>}
            <span className={styles.connection} data-state={connection} role="status">{t(`m2.connection.${connection}`)}</span>
          </div>
          {mobile ? <div className={styles.mobileTools}><SearchTrigger /><MobileMenu /></div>
            : <div className={styles.topActions}>
              <button type="button" className={shared.primary} onClick={() => setNewChat({})}>
                <Plus size={16} />{t('m2.newConversation')}
              </button>
              <Link to="/settings/security" className={styles.profile}>{profile.username}</Link>
              <button type="button" className={styles.iconButton} aria-label={t('auth.logout')} disabled={logout.busy}
                onClick={() => { void logout.action(signOut) }}><LogOut size={17} /></button>
            </div>}
        </header>
        <ActionError error={logout.error} />
        {settings && <SettingsNavigation path={path} />}
        <titledContext.Provider value={!(mobile && path === '/')}>
          {/* Account pages were written for a page of their own; give them its spacing and wrapping. */}
          {isAccountPath(path) ? <div className={`${shared.page} ${styles.page}`}>{children}</div> : children}
        </titledContext.Provider>
      </div>
    </div>}
    {enabled && searching && <Palette close={() => setSearching(false)} newChat={() => setNewChat({})} memory={!!features.data?.memory} />}
    {newChat && <NewConversationDialog {...newChat} onClose={() => setNewChat(null)} />}
  </workspaceContext.Provider></TransferFeed.Provider>
}

export function WorkbenchLayout() {
  const viewer = useOptionalViewer()
  const features = useQuery({ ...workspaceFeatures, enabled: viewer !== null })
  // Account pages render on their own until the instance has a workbench and the account
  // has the second factor it needs.
  const ready = viewer !== null && !viewer.mfa.setup_required && features.data?.workspace === true
  return ready ? <Workbench key={viewer.profile.user_id}><Outlet /></Workbench> : <Outlet />
}

/** The top bar's title for a page: one place, so no page repeats or mislabels it. */
function pageTitle(path: string): string {
  const titles: [RegExp, string][] = [
    [/^\/c\//, 'm2.conversations'],
    [/^\/tasks/, 'm2.tasks'],
    [/^\/experiments/, 'experiments.title'],
    [/^\/memory/, 'memory.title'],
    [/^\/imports/, 'imports.title'],
    [/^\/automations/, 'auto.title'],
    [/^\/templates/, 'continuity.title'],
    [/^\/actions/, 'actions.title'],
    [/^\/approvals/, 'inbox.approvals'],
    [/^\/inbox\/channels/, 'channels.title'],
    [/^\/inbox/, 'inbox.title'],
    [/^\/bots/, 'm2.bots'],
    [/^\/settings\/security/, 'security.title'],
    [/^\/settings\/providers/, 'm2.providers'],
    [/^\/settings\/models/, 'm2.models'],
    [/^\/usage/, 'm2.usage'],
    [/^\/network/, 'devices.network.title'],
    [/^\/devices/, 'devices.title'],
    [/^\/admin/, 'admin.title'],
  ]
  return titles.find(([pattern]) => pattern.test(path))?.[1] ?? 'm2.overview'
}
