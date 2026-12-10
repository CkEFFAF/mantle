import * as Dialog from '@radix-ui/react-dialog'
import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Outlet, useNavigate, useRouterState } from '@tanstack/react-router'
import { Activity, Blocks, Bot as BotIcon, Cable, ChartNoAxesColumn, FlaskConical, LayoutGrid, Laptop, LogOut, Plus, Settings2 } from 'lucide-react'
import { createContext, use, useCallback, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useOptionalViewer, useSignOut, useViewer } from '../auth/viewer'
import { botsQuery, conversationList, m2Key } from './queries'
import type { Bot, Conversation } from './queries'
import { useWorkbenchEvents } from './realtime'
import type { Connection } from '../../realtime/socket'
import styles from './workbench.module.css'

export type ChatDraft = { text: string; replyTo?: string; key?: string }
type WorkspaceState = {
  connection: Connection
  drafts: Record<string, ChatDraft>
  changeDraft: (id: string, update: (draft: ChatDraft) => ChatDraft) => void
  openNew: (botId?: string) => void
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

function WorkbenchNav() {
  const { t } = useTranslation()
  return <nav className={styles.rail} aria-label={t('workspace.navigation')}>
    <Link to="/" aria-label="Mantle" className={styles.logo}>M</Link>
    <Link to="/" activeOptions={{ exact: true }}><LayoutGrid />{t('m2.overview')}</Link>
    <Link to="/tasks"><Activity />{t('m2.tasks')}</Link>
    <Link to="/experiments"><FlaskConical />{t('experiments.nav')}</Link>
    <Link to="/usage"><ChartNoAxesColumn />{t('m2.usage')}</Link>
    <Link to="/settings/providers" className={styles.desktopNav}><Cable />{t('m2.providers')}</Link>
    <Link to="/settings/models" className={styles.desktopNav}><Blocks />{t('m2.models')}</Link>
    <Link to="/devices" className={styles.desktopNav}><Laptop />{t('m2.device')}</Link>
    <Link to="/settings/security" className={styles.settingsLink}><Settings2 />{t('m2.settings')}</Link>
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

function projectOptions(user: string) {
  return queryOptions({
    queryKey: [...m2Key(user), 'projects'],
    queryFn: async ({ signal }) => {
      const all: components['schemas']['ScopeReply'][] = []
      let cursor: string | undefined
      do {
        const page: components['schemas']['ScopePage'] = responseData(await api.GET('/v1/scopes', {
          signal, params: { query: { parent: `user:${user}`, cursor, limit: 100 } },
        }))
        all.push(...page.items.filter((scope) => scope.kind === 'project' && scope.status === 'active'))
        cursor = page.next_cursor ?? undefined
      } while (cursor)
      return all
    },
  })
}

function NewConversationDialog({ initialBot, onClose }: { initialBot?: string; onClose: () => void }) {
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
          <QueryStatus {...projects} />
          {projects.data && projects.data.length > 0 && <label className={shared.field}>{t('m2.project')}
            <select name="project"><option value="">{t('m2.noProject')}</option>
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
  const { profile } = useViewer()
  const path = useRouterState({ select: ({ location }) => location.pathname })
  const selected = /^\/c\/([^/]+)\/?$/.exec(path)?.[1] ?? null
  const [drafts, setDrafts] = useState<Record<string, ChatDraft>>({})
  const discardDraft = useCallback((id: string) => setDrafts((current) => {
    const { [id]: discarded, ...remaining } = current
    return discarded ? remaining : current
  }), [])
  const connection = useWorkbenchEvents(profile.user_id, selected, discardDraft)
  const [newChat, setNewChat] = useState<{ initialBot?: string } | null>(null)
  const signOut = useSignOut()
  const logout = useAction()

  function changeDraft(id: string, update: (draft: ChatDraft) => ChatDraft) {
    setDrafts((current) => ({ ...current, [id]: update(current[id] ?? emptyDraft) }))
  }

  const label = selected ? 'conversations' : path === '/tasks' ? 'tasks' : path === '/usage' ? 'usage'
    : path.includes('/providers') ? 'providers' : path.includes('/models') ? 'models'
      : path.startsWith('/bots') ? 'bots' : 'overview'

  return <workspaceContext.Provider value={{ connection, drafts, changeDraft, openNew: (initialBot) => setNewChat({ initialBot }) }}>
    <div className={styles.workspace} data-mantle-workspace data-home={path === '/' || undefined}>
      <WorkbenchNav />
      <WorkspaceSidebar />
      <div className={styles.body}>
        <header className={styles.topbar}>
          <div className={styles.titleGroup}>
            <strong>{t(`m2.${label}`)}</strong>
            <span className={styles.connection} data-state={connection} role="status">{t(`m2.connection.${connection}`)}</span>
          </div>
          <div className={styles.topActions}>
            <button type="button" className={shared.primary} onClick={() => setNewChat({})}>
              <Plus size={16} />{t('m2.newConversation')}
            </button>
            <Link to="/settings/security" className={styles.profile}>{profile.username}</Link>
            {profile.is_admin && <Link to="/admin" className={styles.profile}>{t('admin.title')}</Link>}
            <button type="button" className={styles.iconButton} aria-label={t('auth.logout')} disabled={logout.busy}
              onClick={() => { void logout.action(signOut) }}><LogOut size={17} /></button>
          </div>
        </header>
        <ActionError error={logout.error} />
        {children}
      </div>
    </div>
    {newChat && <NewConversationDialog initialBot={newChat.initialBot} onClose={() => setNewChat(null)} />}
  </workspaceContext.Provider>
}

export function WorkbenchLayout() {
  return useOptionalViewer() ? <Workbench><Outlet /></Workbench> : <Outlet />
}
