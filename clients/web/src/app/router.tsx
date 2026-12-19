import { useQuery } from '@tanstack/react-query'
import { Link, Navigate, Outlet, createRootRoute, createRoute, createRouter, lazyRouteComponent } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { useMobile } from '../ui/mobile'
import { Brand } from '../ui/brand'
import { loginDestination, workspaceFeatures } from '../features/auth/features'
import { authConfig, browserSession } from '../features/auth/session'
import { invitationAfterLogin } from '../features/devices/invite-navigation'
import styles from './shell.module.css'

function Shell() {
  return (
    <div className={styles.root}>
      <header className={styles.bar}>
        <Link className={styles.brand} to="/"><Brand /></Link>
      </header>
      <main className={styles.main}><Outlet /></main>
    </div>
  )
}

function Home() {
  const mobile = useMobile()
  const { t } = useTranslation()
  const config = useQuery(authConfig)
  const current = useQuery(browserSession)
  const features = useQuery({ ...workspaceFeatures, enabled: current.data != null && !current.data.pending })
  if (config.isError || current.isError) return <div className={styles.status}>
    <p role="alert">{t('errors.service_unavailable')}</p>
    <button onClick={() => { void config.refetch(); void current.refetch() }}>{t('retry')}</button>
  </div>
  if (config.data?.bootstrap_required) return <Navigate to="/setup" replace />
  if (current.data?.pending) return <Navigate to="/login" replace />
  if (current.data) {
    if (invitationAfterLogin()) return <Navigate to="/devices/share" replace />
    if (features.data?.layouts && !mobile) return <Navigate to="/workspace" replace />
    if (features.data?.workspace) return <HomeWorkspace />
    if (features.data) return <Navigate to="/devices" replace />
    return <div>
      {features.isError ? <p role="status">{t('errors.service_unavailable')}</p> : <Splash />}
      {features.isError && <button onClick={() => { void features.refetch() }}>{t('retry')}</button>}
    </div>
  }

  if (current.isPending || config.isPending) return <Splash />
  return <Navigate to="/login" replace />
}

// Boot splash: the Mantle mark breathes while the session loads (instead of a bare status line).
function Splash() {
  const { t } = useTranslation()
  return <div className={styles.splash} role="status">
    <span className={styles.mark} aria-hidden="true">M</span>
    <span>{t('loading')}</span>
  </div>
}

function focusSearch(search: Record<string, unknown>): { focus?: string } {
  return typeof search.focus === 'string' && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(search.focus)
    ? { focus: search.focus.toLowerCase() } : {}
}

function workspaceSearch(search: Record<string, unknown>): { space?: 'research' | 'daily' | 'learning' | 'home'; tool?: 'git' | 'import' | 'review'; view?: 'example' | 'live' | 'create' | 'welcome'; scope?: string; open?: string; layout?: string; handoff?: string } {
  const text = (key: string) => search[key] === undefined ? undefined
    : typeof search[key] === 'string' && search[key].length <= 1024 && search[key].length ? search[key] : 'invalid'
  return { view: search.view === 'example' || search.view === 'live' || search.view === 'create' || search.view === 'welcome' ? search.view : undefined,
    space: search.space === 'research' || search.space === 'daily' || search.space === 'learning' || search.space === 'home' ? search.space : undefined,
    tool: search.tool === 'git' || search.tool === 'import' || search.tool === 'review' ? search.tool : undefined, scope: text('scope'), open: text('open'), layout: text('layout'), handoff: text('handoff') }
}

const root = createRootRoute({ component: Shell })
const authPages = () => import('../features/auth/pages')
const workspace = createRoute({
  getParentRoute: () => root,
  id: 'workspace',
  component: lazyRouteComponent(() => import('../features/auth/viewer'), 'ViewerOutlet'),
})
const workbench = createRoute({
  getParentRoute: () => workspace,
  id: 'm2',
  component: lazyRouteComponent(() => import('../features/workbench/layout'), 'WorkbenchLayout'),
})
const HomeWorkspace = lazyRouteComponent(() => import('../features/workbench/home'), 'HomeWorkspace')
const routeTree = root.addChildren([
  workspace.addChildren([
    workbench.addChildren([
      createRoute({ getParentRoute: () => workbench, path: '/', component: Home }),
      createRoute({
        getParentRoute: () => workbench, path: '/workspace',
        validateSearch: workspaceSearch,
        component: lazyRouteComponent(() => import('../features/layouts/page'), 'WorkspacePage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/files/$deviceId', validateSearch: workspaceSearch,
        component: lazyRouteComponent(() => import('../features/layouts/page'), 'DeviceFilesPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/d/$documentId',
        component: lazyRouteComponent(() => import('../features/documents/page'), 'DocumentPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/library', validateSearch: (query) => ({ ...workspaceSearch(query), ...focusSearch(query) }),
        component: lazyRouteComponent(() => import('../features/layouts/page'), 'LibraryPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/p/$panel', validateSearch: workspaceSearch,
        component: lazyRouteComponent(() => import('../features/layouts/page'), 'StandalonePage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/c/$conversationId', validateSearch: focusSearch,
        component: lazyRouteComponent(() => import('../features/conversations/page'), 'ConversationPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/templates',
        component: lazyRouteComponent(() => import('../features/continuity/page'), 'TemplatesPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/actions',
        component: lazyRouteComponent(() => import('../features/actions/page'), 'ActionHistoryPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/approvals', validateSearch: focusSearch,
        component: lazyRouteComponent(() => import('../features/inbox/approvals'), 'ApprovalsPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/inbox',
        validateSearch: (query: Record<string, unknown>): { tab?: 'channels' | 'connectors' } =>
          query.tab === 'channels' || query.tab === 'connectors' ? { tab: query.tab } : {},
        component: lazyRouteComponent(() => import('../features/inbox/page'), 'InboxRoute'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/automations',
        validateSearch: (search: Record<string, unknown>): { bot?: string } =>
          typeof search.bot === 'string' ? { bot: search.bot } : {},
        component: lazyRouteComponent(() => import('../features/panels/page'), 'AutomationsPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/automations/workflows',
        component: lazyRouteComponent(() => import('../features/panels/workflows'), 'WorkflowsPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/automations/workflows/$workflowId', validateSearch: focusSearch,
        component: lazyRouteComponent(() => import('../features/panels/workflows'), 'WorkflowPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/automations/triggers/$triggerId',
        component: lazyRouteComponent(() => import('../features/panels/page'), 'TriggerPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/tasks', validateSearch: focusSearch,
        component: lazyRouteComponent(() => import('../features/tasks/page'), 'TasksPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/bots/new',
        component: lazyRouteComponent(() => import('../features/bots/pages'), 'CreateBotPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/bots/$botId/settings',
        component: lazyRouteComponent(() => import('../features/bots/pages'), 'BotSettingsPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/settings/providers',
        component: lazyRouteComponent(() => import('../features/providers/page'), 'ProvidersPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/settings/models',
        component: lazyRouteComponent(() => import('../features/providers/models'), 'ModelsPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/experiments',
        component: lazyRouteComponent(() => import('../features/experiments/page'), 'ExperimentsPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/experiments/$experimentId',
        component: lazyRouteComponent(() => import('../features/experiments/detail'), 'ExperimentPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/experiments/compare/$ids',
        component: lazyRouteComponent(() => import('../features/experiments/compare'), 'ComparePage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/imports',
        component: lazyRouteComponent(() => import('../features/imports/page'), 'ImportHome'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/imports/$jobId',
        component: lazyRouteComponent(() => import('../features/imports/page'), 'ImportDetail'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/memory/review',
        component: () => <Navigate to="/memory" search={{ view: 'review' }} replace />,
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/memory',
        validateSearch: (search): { view?: 'weekly' | 'review' | 'evaluation' | 'shared' | 'maintenance' | 'audit' | 'settings'; focus?: string } =>
          search.view === 'weekly' || search.view === 'review' || search.view === 'evaluation' ||
            search.view === 'shared' || search.view === 'maintenance' || search.view === 'audit' ||
            search.view === 'settings' ? { view: search.view } : focusSearch(search),
        component: lazyRouteComponent(() => import('../features/manage/hub'), 'MemoryPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/usage',
        component: lazyRouteComponent(() => import('../features/usage/page'), 'UsagePage'),
      }),
    ]),
    createRoute({ getParentRoute: () => workspace, path: '/settings/security',
      component: lazyRouteComponent(() => import('../features/account/security'), 'SecurityPage') }),
    createRoute({ getParentRoute: () => workspace, path: '/network',
      validateSearch: (search: Record<string, unknown>): { via?: string } => typeof search.via === 'string' ? { via: search.via } : {},
      component: lazyRouteComponent(() => import('../features/devices/network'), 'NetworkPage') }),
    createRoute({ getParentRoute: () => workspace, path: '/devices',
      component: lazyRouteComponent(() => import('../features/devices/pages'), 'DeviceListPage') }),
    createRoute({ getParentRoute: () => workspace, path: '/devices/$deviceId',
      component: lazyRouteComponent(() => import('../features/devices/pages'), 'DeviceDetailPage') }),
    createRoute({ getParentRoute: () => workspace, path: '/admin',
      component: lazyRouteComponent(() => import('../features/admin/pages'), 'AdminPage') }),
  ]),
  createRoute({ getParentRoute: () => root, path: '/setup', component: lazyRouteComponent(authPages, 'SetupPage') }),
  createRoute({ getParentRoute: () => root, path: '/signup', component: lazyRouteComponent(authPages, 'SignupPage') }),
  createRoute({
    getParentRoute: () => root, path: '/login', component: lazyRouteComponent(authPages, 'LoginPage'),
    validateSearch: (query): { next?: ReturnType<typeof loginDestination> } => ({ next: loginDestination(query.next) }),
  }),
  createRoute({ getParentRoute: () => root, path: '/verify-email', component: lazyRouteComponent(authPages, 'VerifyPage') }),
  createRoute({ getParentRoute: () => root, path: '/verify', component: lazyRouteComponent(authPages, 'VerifyPage') }),
  createRoute({ getParentRoute: () => root, path: '/password-reset', component: lazyRouteComponent(authPages, 'ResetPage') }),
  createRoute({ getParentRoute: () => root, path: '/reset', component: lazyRouteComponent(authPages, 'ResetPage') }),
  createRoute({ getParentRoute: () => root, path: '/devices/enroll',
    component: lazyRouteComponent(() => import('../features/devices/enrollment'), 'EnrollmentLinkPage') }),
  createRoute({ getParentRoute: () => root, path: '/devices/share',
    component: lazyRouteComponent(() => import('../features/devices/sharing'), 'AcceptSharePage') }),
])
export const router = createRouter({ routeTree })

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
