import { useQuery } from '@tanstack/react-query'
import { Link, Navigate, Outlet, createRootRoute, createRoute, createRouter, lazyRouteComponent } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { api } from '../api/client'
import { workspaceFeatures } from '../features/auth/features'
import { authConfig, browserSession } from '../features/auth/session'
import { invitationAfterLogin } from '../features/devices/invite-navigation'
import { useMobile } from '../ui/mobile'
import styles from './shell.module.css'

function Shell() {
  return (
    <div className={styles.root}>
      <header className={styles.bar}>
        <Link className={styles.brand} to="/">Mantle</Link>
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
  const health = useQuery({
    queryKey: ['health'],
    queryFn: async () => {
      const response = await api.GET('/v1/health')
      if (!response.data) throw new Error('Gateway is unavailable')
      return response.data
    },
    retry: false,
  })
  if (config.data?.bootstrap_required) return <Navigate to="/setup" replace />
  if (current.data?.pending) return <Navigate to="/login" replace />
  if (current.data) {
    if (invitationAfterLogin()) return <Navigate to="/devices/share" replace />
    if (features.data?.layouts && !mobile) return <Navigate to="/workspace" replace />
    if (features.data?.workspace) return <HomeWorkspace />
    if (features.data) return <Navigate to="/devices" replace />
    return <div>
      <p role="status">{features.isError ? t('errors.service_unavailable') : t('loading')}</p>
      {features.isError && <button onClick={() => { void features.refetch() }}>{t('retry')}</button>}
    </div>
  }

  return (
    <div>
      <p className={styles.status} role="status">
        {health.isPending ? t('loading') : health.isError ? t('errors.service_unavailable') : t('ready')}
      </p>
      {health.isError && <button onClick={() => { void health.refetch() }}>{t('retry')}</button>}
      <Link to="/login">{t('auth.login')}</Link>
    </div>
  )
}

function focusSearch(search: Record<string, unknown>): { focus?: string } {
  return typeof search.focus === 'string' && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(search.focus)
    ? { focus: search.focus.toLowerCase() } : {}
}

function workspaceSearch(search: Record<string, unknown>): { scope?: string; open?: string; layout?: string; handoff?: string } {
  const text = (key: string) => search[key] === undefined ? undefined
    : typeof search[key] === 'string' && search[key].length <= 1024 && search[key].length ? search[key] : 'invalid'
  return { scope: text('scope'), open: text('open'), layout: text('layout'), handoff: text('handoff') }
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
        getParentRoute: () => workbench, path: '/workspace', validateSearch: workspaceSearch,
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
        getParentRoute: () => workbench, path: '/inbox/channels',
        component: lazyRouteComponent(() => import('../features/inbox/channels'), 'ChannelsPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/inbox',
        component: lazyRouteComponent(() => import('../features/inbox/page'), 'InboxPage'),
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
        validateSearch: (search): { view?: 'weekly' | 'review' | 'evaluation'; focus?: string } =>
          search.view === 'weekly' || search.view === 'review' || search.view === 'evaluation' ? { view: search.view } : focusSearch(search),
        component: lazyRouteComponent(() => import('../features/memory/page'), 'MemoryPage'),
      }),
      createRoute({
        getParentRoute: () => workbench, path: '/usage',
        component: lazyRouteComponent(() => import('../features/usage/page'), 'UsagePage'),
      }),
      // Account pages: inside the workbench when the instance has one (see ViewerOutlet).
      createRoute({ getParentRoute: () => workbench, path: '/settings/security',
        component: lazyRouteComponent(() => import('../features/account/security'), 'SecurityPage') }),
      createRoute({ getParentRoute: () => workbench, path: '/network',
        validateSearch: (search: Record<string, unknown>): { via?: string } => typeof search.via === 'string' ? { via: search.via } : {},
        component: lazyRouteComponent(() => import('../features/devices/network'), 'NetworkPage') }),
      createRoute({ getParentRoute: () => workbench, path: '/devices',
        component: lazyRouteComponent(() => import('../features/devices/pages'), 'DeviceListPage') }),
      createRoute({ getParentRoute: () => workbench, path: '/devices/$deviceId',
        component: lazyRouteComponent(() => import('../features/devices/pages'), 'DeviceDetailPage') }),
      createRoute({ getParentRoute: () => workbench, path: '/admin',
        component: lazyRouteComponent(() => import('../features/admin/pages'), 'AdminPage') }),
    ]),
  ]),
  createRoute({ getParentRoute: () => root, path: '/setup', component: lazyRouteComponent(authPages, 'SetupPage') }),
  createRoute({ getParentRoute: () => root, path: '/signup', component: lazyRouteComponent(authPages, 'SignupPage') }),
  createRoute({ getParentRoute: () => root, path: '/login', component: lazyRouteComponent(authPages, 'LoginPage') }),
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
