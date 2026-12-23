import { hashKey, useQuery } from '@tanstack/react-query'
import { Link, lazyRouteComponent, useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { ArrowUpRight, CalendarDays, Check, GraduationCap, PanelLeft, Microscope, PanelsTopLeft, Pencil, Plus } from 'lucide-react'
import { useEffect, useLayoutEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useStore } from 'zustand'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { Incoming } from '../continuity/incoming'
import type { Handoff } from '../continuity/incoming'
import { useMobile, useNarrow } from '../../ui/mobile'
import { MobileMenu } from '../workbench/mobile-menu'
import { LearnNav, DayNav } from '../surfaces/navigation'
import { StudyCourses } from '../learning/panels'
import { Desk, useOptionalDesk } from '../surfaces/desk'

import { useDefaults } from '../surfaces/items'
import { NewWorkspace } from '../surfaces/new-workspace'
import { lastSurface, rememberLive, rememberSurface, surfaceKind } from '../surfaces/preference'
import { finishWelcome, needsWelcome, starterLayout, starterSpace } from '../surfaces/choices'
import { Welcome } from '../surfaces/welcome'
import { ProjectDialog } from '../surfaces/project'
import surfaceStyles from '../surfaces/surfaces.module.css'
import { QueryStatus } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { Activity } from './navigation'
import { CompactSide, ConversationSide, Members, Spaces, Tools } from '../surfaces/studio'
import { studioLayout } from '../surfaces/presets'
import { Assistant, SearchTrigger, useWorkbench } from '../workbench/layout'
import { botsQuery, conversationList, projectOptions } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import { WorkspaceFrame } from './controls'
import { useWorkspaceDisplay, WindowedWorkspaceBar, WorkspaceFullscreenButton } from './display'
import { layoutsQuery, workspaceStore } from './data'
import type { Saved, Workspace } from './data'
import { Grid } from './grid'
import { allowed as panelAllowed, inContext, Panel, PanelIcon, Unavailable, useLabel, usePanelAccess, usePanelChanges } from './panels'
import type { Context } from './panels'
import { firstGroup, isTree, minimumWidth, preset, tabs } from './tree'
import styles from './layouts.module.css'

type Project = { id: string; title?: string | null }
export type Directory = { ctx: Context; bots: Bot[]; projects: Project[] }
const Examples = import.meta.env.DEV ? lazyRouteComponent(() => import('../surfaces/example'), 'Examples') : null
const projectName = (project: Project) => project.title || project.id.split(':').at(-1) || project.id

function ViewIndex({ ctx, store }: { ctx: Context; store: Workspace }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { tree, focus, open } = useStore(store)
  const label = useLabel(ctx)
  if (!tree || ctx.space === 'learning') return null
  return <details className={styles.viewIndex}>
    <summary>{zh ? '已打开' : 'Open views'}<small>{tabs(tree).length}</small></summary>
    {tabs(tree).map(id => <button key={id} title={label(id)} data-current={focus === id}
      onClick={() => open(id)} aria-label={(zh ? '定位到 ' : 'Go to ') + label(id)}>
      <PanelIcon id={id} ctx={ctx} /><span>{label(id)}</span>
    </button>)}
  </details>
}

function Sidebar({ ctx, bots, projects, store, active, toggle }: Directory & { store?: Workspace; active?: string; toggle?: () => void }) {
  const { i18n, t } = useTranslation()

  const desk = useOptionalDesk()
  const zh = i18n.language.startsWith('zh')
  const [creating, create] = useState(false)
  const user = useViewer().profile.user_id
  const layouts = useQuery({ ...layoutsQuery(user), refetchOnMount: false })
  const pinned = (layouts.data ?? []).flatMap(item => {
    const space = surfaceKind(user, item.id)
    return space ? [{ item, space }] : []
  })
  const [dialog, setDialog] = useState<Project | 'new'>()
  const research = ctx.space === 'research'
  const daily = ctx.space === 'daily'
  const learning = ctx.space === 'learning'
  return <aside id="workspace-sidebar" className={styles.sidebar} aria-label={t('layouts.context')}>
    <div className={styles.directory}>
      <div className={surfaceStyles.heading}>
        {zh ? '工作面' : 'Workspaces'}<small>{pinned.length + 3}</small>
        <button type="button" onClick={() => create(true)} title={zh ? '新建工作面' : 'Create workspace'}
          aria-label={zh ? '新建工作面' : 'Create workspace'}><Plus size={15} /></button>
        <button type="button" onClick={toggle} aria-expanded aria-controls="workspace-sidebar"
          aria-label={zh ? '收起左栏' : t('start.collapse')}><PanelLeft size={16}/></button>
      </div>
      <Spaces ctx={ctx} named={active} />
      {pinned.map(({ item, space }) => {
        const Icon = space === 'learning' ? GraduationCap : space === 'research' ? Microscope : space === 'daily' ? CalendarDays : PanelsTopLeft
        return <div className={surfaceStyles.tile} key={item.id} data-active={active === item.id}>
          <Link to="/workspace" search={{ space, layout: item.id }}>
            <strong><Icon size={16} />{item.name}{active === item.id && <Check size={15} />}</strong>
          </Link>
        </div>
      })}
      {creating && <NewWorkspace initial={learning ? 'learning' : daily ? 'daily' : 'research'} close={() => create(false)} />}
      {learning && ctx.studio && <LearnNav />}
      {learning && <StudyCourses />}
      {store && daily && ctx.studio && <DayNav store={store}/>}
      {store && ctx.studio && <Members ctx={ctx} />}
      {store && !ctx.studio && <>
        <Activity bots={ctx.bots} ctx={ctx} />
      </>}
      {/* Prototype: projects switch from the research heading; layouts live in the header menu. Only the overview keeps this list. */}
      {!ctx.studio && <details className={styles.projects} open={!!projects.length || undefined}>
        <summary>{zh ? '项目与布局' : 'Projects and layouts'}</summary>
        {store && <ViewIndex ctx={ctx} store={store} />}
      <div className={surfaceStyles.heading}>
        {t('m2.project')}
        <button onClick={() => setDialog('new')}><Plus size={14} />{zh ? '新建项目' : 'Create project'}</button>
      </div>
      {projects.map(project => <div className={surfaceStyles.tile} key={project.id} data-active={ctx.scope === project.id}>
        <Link to="/workspace" onClick={event => {
          if (research && !event.ctrlKey && !event.metaKey && !event.shiftKey) desk?.moveReading(project.id)
        }} aria-label={projectName(project) + ' · ' + t('m2.project')} search={{ scope: project.id, space: research ? 'research' : 'home' }}>
          <strong><Microscope size={17} />{projectName(project)}{ctx.scope === project.id && <Check size={15} />}</strong>
          <small>{zh ? '项目' : 'Project'} · {bots.filter(bot => bot.projects.includes(project.id)).length} Bot</small>
        </Link>
        <button type="button" title={zh ? '项目改名' : 'Rename project'}
          aria-label={(zh ? '项目改名 ' : 'Rename project ') + projectName(project)} onClick={() => setDialog(project)}>
          <Pencil size={13} />
        </button>
      </div>)}
      <Link className={surfaceStyles.row} to="/workspace" search={{ view: 'live', space: 'home' }}>
        <PanelsTopLeft size={15} />{zh ? '总览与布局' : t('layouts.personal')}</Link>
      </details>}
    </div>
    <Tools ctx={ctx} />
    {dialog && <ProjectDialog research={research} onCreate={research ? desk?.moveReading : undefined}
      project={dialog === 'new' ? undefined : dialog} close={() => setDialog(undefined)} />}
  </aside>
}

function MobileContexts({ ctx, bots, projects }: Directory) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const navigate = useNavigate()
  return <div className={styles.mobileTools}>
    <span className={styles.appMark} role="img" aria-label="Mantle">M</span>
    <select className={styles.mobile} value={ctx.scope ?? ctx.space ?? 'home'} aria-label={t('layouts.context')}
      onChange={(event) => {
        const id = event.target.value
        void navigate({ to: '/workspace', search: id === 'research' || id === 'daily' || id === 'learning' || id === 'home' ? { space: id }
          : { scope: id, space: ctx.space === 'research' && projects.some(p => p.id === id) ? 'research' : undefined } })
      }}>
      <option value="research">{zh ? '科研' : 'Research'}</option>
      <option value="daily">{zh ? '个人日常' : 'Daily'}</option>
      <option value="learning">{zh ? '学习' : 'Learning'}</option>
      <option value="home">{t('layouts.personal')}</option>
      {projects.map((project) => <option key={project.id} value={project.id}>{projectName(project)}</option>)}
      {bots.map((bot) => <option key={bot.id} value={bot.scope_id}>{bot.name}</option>)}
    </select>
    <WorkspaceFullscreenButton />
    <MobileMenu shortcuts />
  </div>
}

function Solo({ ctx, id }: { ctx: Context; id: string }) {
  const { t } = useTranslation()
  const mobile = useMobile()
  ctx = { ...ctx, studio: !!ctx.space && ctx.space !== 'home' && !mobile }
  const { resolved, waiting } = usePanelAccess(ctx, [id])
  usePanelChanges(ctx.scope)
  const label = useLabel(resolved)
  if (waiting) return waiting
  if (!panelAllowed(resolved, id)) return <Unavailable />
  const content = <div className={styles.solo}>
    <header className={styles.slim}>
      <PanelIcon id={id} ctx={ctx} /><h1>{label(id)}</h1><span>{ctx.name}</span><SearchTrigger />
      <Link to="/workspace" search={{ scope: ctx.scope, space: ctx.space, open: id }}>{t('layouts.return')}<ArrowUpRight size={16} /></Link>
    </header>
    <Desk workspace={resolved}><Panel ctx={resolved} id={id} /></Desk>
  </div>
  return ctx.space === 'learning' ? <Learning>{content}</Learning> : content
}

type Space = Context['space']

type Resume = { handoff?: Handoff; layout?: string }

function Desktop({ ctx, layouts, open, mobile, preferred, handoff, layout, sidebar, rail }: Resume & {
  ctx: Context; layouts: Saved[]; open?: string; preferred?: number; mobile: boolean; sidebar?: Directory; rail: SidebarState
}) {
  const { profile } = useViewer()
  const named = layout && surfaceKind(profile.user_id, layout) && !ctx.scope ? layouts.find(item => item.id === layout) : undefined
  const kind = ctx.space === 'home' ? undefined : ctx.space
  ctx = { ...ctx, studio: !!kind && !mobile }
  const [fallback] = useState(() => kind ? mobile ? starterLayout(kind) : studioLayout(kind, ctx.memory, profile.user_id, preferred) : preset(ctx.scope ? ctx.bots.map((bot) => bot.role) : [],
    ctx.chats[0] ? 'chat:' + ctx.chats[0].id : undefined, ctx.memory))
  const [store] = useState(() => {
    const key = 'mantle:layout:' + profile.user_id + ':' + (ctx.scope ?? 'home') + (kind ? ':' + kind : '') + (named ? ':' + named.id : '')
    // Each work surface resumes its own split tree. Never overwrite the user's global layout.
    const choices = kind ? layouts.map(item => item.is_default && starterSpace(item.tree) !== kind
      ? { ...item, is_default: false } : item) : layouts
    const workspace = workspaceStore(key, fallback, choices, mobile || !!handoff, named, !!kind && !mobile)
    const tree = handoff?.packet.layout?.tree
    if (isTree(tree)) workspace.setState({ tree, saved: undefined, focus: firstGroup(tree).active })
    if (layout && !named) workspace.getState().load(layouts.find((item) => item.id === layout))
    if (mobile && kind === 'daily' && tabs(workspace.getState().tree).includes('tasks')) workspace.setState({ focus: 'tasks' })
    const state = workspace.getState()
    if (!mobile && kind && !tree && state.saved &&
      hashKey([state.saved.tree]) === hashKey([starterLayout(kind)])) {
      if (kind === 'learning' && !named && state.saved.is_default &&
        hashKey([state.tree]) === hashKey([state.saved.tree])) {
        // Learning onboarding opens the shelf.
        workspace.setState({ tree: fallback, focus: firstGroup(fallback).active,
          saved: { ...state.saved, tree: fallback } })
      } else if (kind !== 'learning' && hashKey([state.tree]) === hashKey([fallback])) {
        // Older Web builds cached the projected default under the saved layout ID.
        // Local preset selections have no saved ID.
        workspace.getState().load(state.saved)
      }
    }
    return workspace
  })
  const tree = useStore(store, (state) => state.tree)
  const focus = useStore(store, state => state.focus)
  const { recent } = useWorkbench()
  const caption = useLabel(ctx)(focus || 'overview')
  useEffect(() => {
    recent.panel = focus ? caption : ctx.name
    recent.scope = ctx.scope
    recent.space = ctx.space
    return () => { delete recent.panel; delete recent.scope; delete recent.space }
  }, [recent, caption, ctx.name, ctx.scope, ctx.space, focus])
  const [palette, setPalette] = useState(false)
  const [anchor, selectAnchor] = useState<string>()
  const focused = useStore(store, state => !mobile && !!state.maximized)
  function showPalette(show: boolean, target?: string) {
    selectAnchor(target)
    setPalette(show)
  }
  const navigate = useNavigate()
  const { resolved, waiting } = usePanelAccess(ctx, open ? [...tabs(tree), open] : tabs(tree))
  usePanelChanges(ctx.scope, store.getState().open)
  const allowed = !!open && panelAllowed(resolved, open)
  useEffect(() => {
    if (!open || !allowed) return
    store.getState().open(open)
    void navigate({ to: '/workspace', search: { scope: ctx.scope, space: ctx.space, layout: named?.id }, replace: true })
  }, [allowed, ctx.scope, ctx.space, named?.id, navigate, open, store])
  const content = <Desk workspace={resolved} wide={!!tree && minimumWidth(tree) >= 1092}>
    {!mobile && !sidebar && <CompactSide {...rail} ctx={resolved} />}
    {sidebar && <Sidebar {...sidebar} toggle={rail.toggle} ctx={resolved} store={store} active={named?.id} />}
    {open && waiting ? waiting : open && !allowed ? <Unavailable /> : <div className={styles.desktop}>
      {handoff && <Incoming handoff={handoff} />}
      <WorkspaceFrame named={named?.id} ctx={resolved} store={store} layouts={layouts} fallback={fallback}
        mobile={mobile} anchor={anchor} palette={palette} showPalette={showPalette}>
        <Grid store={store} ctx={resolved} mobile={mobile} add={id => showPalette(true, id)} />
      </WorkspaceFrame>
    </div>}
    {!mobile && kind && <ConversationSide ctx={resolved} />}
    <Assistant docked={!!kind && !mobile} minimal={focused} scope={ctx.scope} />
  </Desk>
  return kind === 'learning' ? <Learning store={store}>{content}</Learning> : content
}

export type SidebarState = { collapsed: boolean; toggle: () => void }

function Board({ directory, open, handoff, layout: selected, resumeLayout, welcome, empty }: Resume & {
  resumeLayout?: boolean
  directory: Directory; empty: boolean; open?: string; welcome?: 'first' | 'return'
}) {
  const { profile } = useViewer()
  const { i18n } = useTranslation()
  const query = useQuery(layoutsQuery(profile.user_id, directory.ctx.scope))
  const layout = resumeLayout && !query.data?.some(item => item.id === selected) ? undefined : selected
  const saved = query.data?.find(row => layout ? row.id === layout : row.is_default)
  const space = directory.ctx.space ?? (!handoff && !open && !directory.ctx.scope
    ? starterSpace(saved?.tree) ?? (!query.data?.length && empty ? 'daily' : undefined) : undefined)
  const ctx = surfaceContext(directory.ctx, space, profile.user_id, i18n.language.startsWith('zh'))
  const active = layout && surfaceKind(profile.user_id, layout) && saved && !ctx.scope ? saved : undefined
  if (active) ctx.name = active.name
  const display = useWorkspaceDisplay(ctx.name)
  const key = 'mantle:workspace-sidebar:' + profile.user_id
  const narrow = useNarrow(960)
  const [hidden, setHidden] = useState(() => {
    try { return localStorage.getItem(key) === 'hidden' } catch { return false }
  })
  const [peek, setPeek] = useState(false)
  if (!narrow && peek) setPeek(false)
  const collapsed = narrow ? !peek : hidden
  const toggle = () => {
    if (narrow) { setPeek(!peek); return }
    setHidden(!hidden)
    try { localStorage.setItem(key, collapsed ? 'shown' : 'hidden') } catch { /* Session only. */ }
  }
  const mobile = useMobile()
  const prefs = useDefaults(mobile ? undefined : space)
  const pending = welcome && (!query.isFetchedAfterMount || !query.data || query.isError)
  const choosing = welcome === 'return' || (welcome === 'first' && needsWelcome(profile.user_id, true, query.data ?? []))
  useEffect(() => {
    if (pending || choosing || !query.isFetchedAfterMount || query.isError || handoff || open) return
    if (mobile) rememberLive(profile.user_id)
    if (directory.ctx.space || directory.ctx.scope) {
      rememberSurface(profile.user_id, ctx.space, ctx.scope, active?.id)
      finishWelcome(profile.user_id)
    }
  }, [mobile, profile.user_id, pending, choosing, query.isFetchedAfterMount, query.isError, handoff, open,
    directory.ctx.space, directory.ctx.scope, ctx.space, ctx.scope, active?.id])
  if (pending) return <div className={styles.center}><QueryStatus {...query} /></div>
  if (choosing && query.data) return <Welcome saved={query.data} returning={welcome === 'return'} />
  if (prefs.waiting) return <div className={styles.center}><QueryStatus {...prefs.query} /></div>
  const sidebar = !mobile && !collapsed ? { ...directory, ctx } : undefined
  return <div className={styles.shell} data-studio={!mobile || undefined} data-collapsed={!mobile && collapsed || undefined}
    data-workspace-display={display.fullscreen ? 'fullscreen' : display.windowed ? 'windowed' : display.app ? 'app' : 'browser'}
    data-workspace-app={display.app || undefined}>
    {display.windowed && !display.fullscreen && <WindowedWorkspaceBar />}
    {mobile && <MobileContexts {...directory} ctx={ctx} />}
    {query.data && query.isFetchedAfterMount && !query.isError
      ? layout && !query.data.some((row) => row.id === layout) ? <>{sidebar && <Sidebar {...sidebar} />}<Unavailable /></>
        : <Desktop preferred={prefs.layout} key={String(mobile) + ':' + space} ctx={ctx} layouts={query.data} open={open}
          sidebar={sidebar} rail={{ collapsed, toggle }} mobile={mobile} handoff={handoff} layout={layout} />
      : <>{sidebar && <Sidebar {...sidebar} />}<QueryStatus {...query} /></>}
  </div>
}

function surfaceContext(ctx: Context, space: Space, user: string, zh: boolean): Context {
  if (space === 'learning' && !ctx.scope) return { ...ctx, space, name: zh ? '学习' : 'Learning' }
  if (space === 'daily' && !ctx.scope) return { ...ctx, space, name: zh ? '个人日常' : 'Daily',
    bots: ctx.bots.filter(bot => !bot.projects.length),
    chats: ctx.chats.filter(chat => chat.scope_id === 'user:' + user && chat.kind === 'direct'
      && chat.bot_ids.every(id => ctx.bots.some(bot => bot.id === id && !bot.projects.length))) }
  if (space === 'research' && !ctx.bot) return { ...ctx, space,
    ...(!ctx.scope && { name: zh ? '科研' : 'Research', bots: [], chats: [] }) }
  return { ...ctx, space: space === 'home' ? 'home' : undefined }
}

function DirectoryPage({ scope: requestedScope, panel, open, handoff, layout: requestedLayout, view, space: requestedSpace }: Resume & {
  space?: Space;
  scope?: string; panel?: string; open?: string; view?: 'live' | 'example' | 'create' | 'welcome'
}) {
  const navigate = useNavigate()
  const { t, i18n } = useTranslation()
  const user = useViewer().profile.user_id
  const features = useQuery(workspaceFeatures)
  useEffect(() => { if (view === 'live') { rememberLive(user); finishWelcome(user) } }, [user, view])
  const projects = useQuery(projectOptions(user))
  const bots = useQuery(botsQuery(user))
  const conversations = useQuery(conversationList(user))
  // A completed historical import contains archived conversations only. Do
  // not send a returning owner back through onboarding for an empty account.
  const checkArchive = !!features.data?.memory && !requestedSpace && !requestedScope && !panel && !open && !view &&
    projects.data?.length === 0 && bots.data?.length === 0 && conversations.data?.length === 0
  const hasHistory = useQuery({
    queryKey: [...conversationList(user).queryKey, 'has-history'], enabled: checkArchive, retry: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/conversations', {
      signal, params: { query: { archived: true, limit: 1 } },
    })).some(row => !!row.archived_at),
  })
  if (checkArchive && hasHistory.isLoading) return <div className={styles.center}><QueryStatus {...hasHistory} /></div>
  if (!projects.data || !bots.data || !conversations.data || projects.isError || bots.isError || conversations.isError) {
    return <div className={styles.center}>
      <QueryStatus {...projects} /><QueryStatus {...bots} /><QueryStatus {...conversations} />
    </div>
  }
  const resume = !requestedScope && !requestedSpace && !panel && !open && !requestedLayout && !handoff && (!view || view === 'live')
    ? lastSurface(user, projects.data) : {}
  const layout = requestedLayout ?? resume.layout
  const scope = requestedScope ?? resume.scope
  const space = requestedSpace ?? resume.space ?? (scope && !panel && !open && !layout && projects.data.some(p => p.id === scope) ? 'research' : undefined)
  const empty = !projects.data.length && !bots.data.length && !conversations.data.length && !hasHistory.data
  const home = !scope && !panel && !open && !layout && !handoff
  if (Examples && home && view === 'example') return <Examples />
  const welcome = home && view === 'welcome' ? 'return' : home && empty && !view && !space ? 'first' : undefined
  const project = projects.data.find((item) => item.id === scope)
  const bot = bots.data.find((item) => item.scope_id === scope)
  if (scope && !project && !bot) return <Unavailable />
  const ctx: Context = {
    scope, bot, space, memory: !!features.data?.memory,
    name: project ? projectName(project) : bot?.name ?? t('layouts.personal'),
    bots: bot ? [bot] : scope ? bots.data.filter((item) => item.projects.includes(scope)) : bots.data,
    chats: conversations.data.filter((chat) => inContext(chat, scope, bot)),
  }
  if (panel) return <Solo key={scope ?? ''} ctx={surfaceContext(ctx, space, user, i18n.language.startsWith('zh'))} id={panel} />
  return <>
    <Board resumeLayout={!!resume.layout && !requestedLayout} empty={empty && view !== 'live'} welcome={welcome} key={JSON.stringify([scope, handoff?.id, layout, space])} handoff={handoff} layout={layout} directory={{ ctx, bots: bots.data, projects: projects.data }} open={open} />
    {view === 'create' && <ProjectDialog research={space === 'research'} close={() => {
      if (new URLSearchParams(window.location.search).get('view') === 'create') {
        void navigate({ to: '/workspace', search: { scope, space, view: 'live' }, replace: true })
      }
    }} />}
  </>
}

const Learning = lazyRouteComponent(() => import('../learning/page'))
const GitView = lazyRouteComponent(() => import('../git/page'))

function WorkspaceBoard() {
  const search = useSearch({ from: '/workspace/m2/workspace' })
  const user = useViewer().profile.user_id
  const packet = useQuery({
    queryKey: ['viewer', user, 'handoff', search.handoff], enabled: !!search.handoff, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/handoffs/{handoff_id}', {
      params: { path: { handoff_id: search.handoff ?? '' } }, signal,
    })),
  })
  if (search.tool === 'git' && !search.handoff) return <GitView />
  if (search.handoff) {
    if (!packet.data || !packet.isFetchedAfterMount || packet.isError) return <div className={styles.center}>
      <QueryStatus {...packet} /><Link to="/workspace" search={{}}>Mantle</Link>
    </div>
    const layout = packet.data.packet.layout
    if (layout && !isTree(layout.tree)) return <Unavailable />
    return <DirectoryPage scope={layout?.scope_id ?? undefined} handoff={packet.data} />
  }
  return <DirectoryPage space={search.space} scope={search.scope} open={search.open} layout={search.layout} view={search.view} />
}

// The reverse proxy serves Studio separately. A bare Web deployment can also
// return its own SPA fallback with status 200 for /studio/.
async function hasStudio() {
  try {
    const response = await fetch('/studio/', {
      mode: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(3000),
    })
    if (!response.ok || !response.headers.get('content-type')?.toLowerCase().startsWith('text/html')) return false
    return /<script\b[^>]*\bsrc=["']\/studio\/boot\.js(?:\?[^"']*)?["']/i.test(await response.text())
  } catch {
    return false
  }
}

export function WorkspacePage() {
  const search = useSearch({ from: '/workspace/m2/workspace' })
  const studio = useQuery({
    queryKey: ['studio-entry'], queryFn: hasStudio, enabled: !search.handoff,
    staleTime: 60_000, refetchOnWindowFocus: false, networkMode: 'always',
  })
  const redirect = !search.handoff && studio.data === true
  useLayoutEffect(() => { if (redirect) window.location.replace('/studio/') }, [redirect])
  return search.handoff || studio.data === false ? <WorkspaceBoard /> : null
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
  const { scope, space } = useSearch({ from: '/workspace/m2/p/$panel' })
  return <DirectoryPage panel={panel} space={space} scope={scope} />
}
