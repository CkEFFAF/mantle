import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { ArrowUpRight, Folder, House, LogOut, Plus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useStore } from 'zustand'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { Incoming } from '../continuity/incoming'
import type { Handoff } from '../continuity/incoming'
import { useMobile } from '../../ui/mobile'
import { MobileMenu } from '../workbench/mobile-menu'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useSignOut, useViewer } from '../auth/viewer'
import { BotAvatar, SearchTrigger, WorkbenchNav } from '../workbench/layout'
import { AutomationBadge, useAutomationCounts } from '../workbench/avatar'
import { botsQuery, conversationList, projectOptions, tasksQuery } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import { Strip, Toolbar } from './controls'
import { layoutsQuery, workspaceStore } from './data'
import type { Saved } from './data'
import { Grid } from './grid'
import { allowed as panelAllowed, inContext, Panel, PanelIcon, Unavailable, useLabel, usePanelAccess, usePanelChanges } from './panels'
import type { Context } from './panels'
import { firstGroup, isTree, preset, tabs } from './tree'
import styles from './layouts.module.css'

type Project = { id: string; title?: string | null }
type Directory = { ctx: Context; bots: Bot[]; projects: Project[] }
const projectName = (project: Project) => project.title || project.id.split(':').at(-1) || project.id

function Account() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const logout = useAction()
  const signOut = useSignOut()
  return <footer className={styles.account}>
    <Link to="/settings/security">{profile.username}</Link>
    {profile.is_admin && <Link to="/admin">{t('admin.title')}</Link>}
    <button aria-label={t('auth.logout')} disabled={logout.busy} onClick={() => void logout.action(signOut)}>
      <LogOut size={15} />
    </button>
    <ActionError error={logout.error} />
  </footer>
}

function Sidebar({ ctx, bots, projects }: Directory) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const features = useQuery(workspaceFeatures)
  const counts = useAutomationCounts(profile.user_id, !!features.data?.approvals)
  const running = useQuery({ ...tasksQuery(profile.user_id, { status: 'running', limit: 100 }), refetchInterval: 30_000 })
  const busy = new Set(running.data?.map((task) => task.bot_id))
  return <aside className={styles.sidebar} aria-label={t('layouts.context')}>
    <div className={styles.directory}>
      <Link className={styles.context} data-current={!ctx.scope} to="/workspace" search={{}}>
        <House size={16} />{t('layouts.personal')}
      </Link>
      <h2>{t('layouts.projects')}</h2>
      {projects.map((project) => {
        const members = bots.filter((bot) => bot.projects.includes(project.id))
        return <Link key={project.id} className={styles.context} data-current={ctx.scope === project.id}
          to="/workspace" search={{ scope: project.id }}>
          <Folder size={16} /><strong>{projectName(project)}</strong>
          {members.length > 0 && <div className={styles.members}>{members.map((bot) =>
            <span key={bot.id}><BotAvatar bot={bot} busy={busy.has(bot.id)} />{bot.name}</span>)}</div>}
        </Link>
      })}
      {!projects.length && <p>{t('layouts.noProjects')}</p>}
      <h2>{t('m2.bots')} <Link to="/bots/new" aria-label={t('m2.newBot')}><Plus size={15} /></Link></h2>
      {bots.map((bot) => <Link className={styles.context} key={bot.id} data-current={ctx.scope === bot.scope_id}
        to="/workspace" search={{ scope: bot.scope_id }}>
        <BotAvatar bot={bot} busy={busy.has(bot.id)} /><strong>{bot.name}</strong>
        <AutomationBadge counts={counts.get(bot.id)} />{bot.status !== 'active' && <small>{t('m2.botSettings.' + bot.status)}</small>}
      </Link>)}
      {!bots.length && <p>{t('m2.noBots')}</p>}
    </div>
    <Account />
  </aside>
}

function MobileContexts({ ctx, bots, projects }: Directory) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  return <div className={styles.mobileTools}>
    <select className={styles.mobile} value={ctx.scope ?? ''} aria-label={t('layouts.context')}
      onChange={(event) => void navigate({ to: '/workspace', search: { scope: event.target.value || undefined } })}>
      <option value="">{t('layouts.personal')}</option>
      {projects.map((project) => <option key={project.id} value={project.id}>{projectName(project)}</option>)}
      {bots.map((bot) => <option key={bot.id} value={bot.scope_id}>{bot.name}</option>)}
    </select>
    <SearchTrigger /><MobileMenu />
  </div>
}

function Solo({ ctx, id }: { ctx: Context; id: string }) {
  const { t } = useTranslation()
  const { resolved, waiting } = usePanelAccess(ctx, [id])
  usePanelChanges(ctx.scope)
  const label = useLabel(resolved)
  if (waiting) return waiting
  if (!panelAllowed(resolved, id)) return <Unavailable />
  return <div className={styles.solo}>
    <header className={styles.slim}>
      <PanelIcon id={id} /><h1>{label(id)}</h1><span>{ctx.name}</span><SearchTrigger />
      <Link to="/workspace" search={{ scope: ctx.scope, open: id }}>{t('layouts.return')}<ArrowUpRight size={16} /></Link>
    </header>
    <Panel ctx={resolved} id={id} />
  </div>
}

type Resume = { handoff?: Handoff; layout?: string }

function Desktop({ ctx, layouts, open, mobile, handoff, layout }: Resume & { ctx: Context; layouts: Saved[]; open?: string; mobile: boolean }) {
  const { profile } = useViewer()
  const [fallback] = useState(() => preset(ctx.scope ? ctx.bots.map((bot) => bot.role) : [],
    ctx.chats[0] ? 'chat:' + ctx.chats[0].id : undefined, ctx.memory))
  const [store] = useState(() => {
    const workspace = workspaceStore('mantle:layout:' + profile.user_id + ':' + (ctx.scope ?? 'home'),
      fallback, layouts, mobile || !!handoff)
    const tree = handoff?.packet.layout?.tree
    if (isTree(tree)) workspace.setState({ tree, saved: undefined, focus: firstGroup(tree).active })
    if (layout) workspace.getState().load(layouts.find((item) => item.id === layout))
    return workspace
  })
  const tree = useStore(store, (state) => state.tree)
  const [palette, showPalette] = useState(false)
  const navigate = useNavigate()
  const { resolved, waiting } = usePanelAccess(ctx, open ? [...tabs(tree), open] : tabs(tree))
  usePanelChanges(ctx.scope, store.getState().open)
  const allowed = !!open && panelAllowed(resolved, open)
  useEffect(() => {
    if (!open || !allowed) return
    store.getState().open(open)
    void navigate({ to: '/workspace', search: { scope: ctx.scope }, replace: true })
  }, [allowed, ctx.scope, navigate, open, store])
  if (open && waiting) return waiting
  if (open && !allowed) return <Unavailable />
  return <div className={styles.desktop}>
    {handoff && <Incoming handoff={handoff} />}
    <Toolbar ctx={resolved} store={store} layouts={layouts} fallback={fallback}
      mobile={mobile} palette={palette} showPalette={showPalette} />
    <Grid store={store} ctx={resolved} mobile={mobile} add={() => showPalette(true)} />
    {!mobile && <Strip store={store} ctx={resolved} />}
  </div>
}

function Board({ directory, open, handoff, layout }: Resume & { directory: Directory; open?: string }) {
  const { profile } = useViewer()
  const { ctx } = directory
  const query = useQuery(layoutsQuery(profile.user_id, ctx.scope))
  const mobile = useMobile()
  return <div className={styles.shell}>
    <WorkbenchNav />
    {mobile ? <MobileContexts {...directory} /> : <Sidebar {...directory} />}
    {query.data && query.isFetchedAfterMount && !query.isError
      ? layout && !query.data.some((row) => row.id === layout) ? <Unavailable />
        : <Desktop key={mobile ? 'mobile' : 'desktop'} ctx={ctx} layouts={query.data} open={open} mobile={mobile} handoff={handoff} layout={layout} />
      : <QueryStatus {...query} />}
  </div>
}

function DirectoryPage({ scope, panel, open, handoff, layout }: Resume & { scope?: string; panel?: string; open?: string }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const features = useQuery(workspaceFeatures)
  const projects = useQuery(projectOptions(user))
  const bots = useQuery(botsQuery(user))
  const conversations = useQuery(conversationList(user))
  if (!projects.data || !bots.data || !conversations.data || projects.isError || bots.isError || conversations.isError) {
    return <div className={styles.center}>
      <QueryStatus {...projects} /><QueryStatus {...bots} /><QueryStatus {...conversations} />
    </div>
  }
  const project = projects.data.find((item) => item.id === scope)
  const bot = bots.data.find((item) => item.scope_id === scope)
  if (scope && !project && !bot) return <Unavailable />
  const ctx: Context = {
    scope, bot, memory: !!features.data?.memory,
    name: project ? projectName(project) : bot?.name ?? t('layouts.personal'),
    bots: bot ? [bot] : scope ? bots.data.filter((item) => item.projects.includes(scope)) : bots.data,
    chats: conversations.data.filter((chat) => inContext(chat, scope, bot)),
  }
  if (panel) return <Solo key={scope ?? ''} ctx={ctx} id={panel} />
  return <Board key={JSON.stringify([scope, handoff?.id, layout])} handoff={handoff} layout={layout} directory={{ ctx, bots: bots.data, projects: projects.data }} open={open} />
}

export function WorkspacePage() {
  const search = useSearch({ from: '/workspace/m2/workspace' })
  const user = useViewer().profile.user_id
  const packet = useQuery({
    queryKey: ['viewer', user, 'handoff', search.handoff], enabled: !!search.handoff, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/handoffs/{handoff_id}', {
      params: { path: { handoff_id: search.handoff ?? '' } }, signal,
    })),
  })
  if (search.handoff) {
    if (!packet.data || !packet.isFetchedAfterMount || packet.isError) return <div className={styles.center}>
      <QueryStatus {...packet} /><Link to="/workspace" search={{}}>Mantle</Link>
    </div>
    const layout = packet.data.packet.layout
    if (layout && !isTree(layout.tree)) return <Unavailable />
    return <DirectoryPage scope={layout?.scope_id ?? undefined} handoff={packet.data} />
  }
  return <DirectoryPage scope={search.scope} open={search.open} layout={search.layout} />
}

export function DeviceFilesPage() {
  const { deviceId } = useParams({ from: '/workspace/m2/files/$deviceId' })
  const { scope } = useSearch({ from: '/workspace/m2/files/$deviceId' })
  return <DirectoryPage panel={'files:' + deviceId} scope={scope} />
}

export function LibraryPage() {
  const { scope } = useSearch({ from: '/workspace/m2/library' })
  return <DirectoryPage panel="library" scope={scope} />
}

export function StandalonePage() {
  const { panel } = useParams({ from: '/workspace/m2/p/$panel' })
  const { scope } = useSearch({ from: '/workspace/m2/p/$panel' })
  return <DirectoryPage panel={panel} scope={scope} />
}
