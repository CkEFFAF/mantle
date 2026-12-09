import { useQuery } from '@tanstack/react-query'
import { Link, Navigate, Outlet, createRootRoute, createRoute, createRouter, lazyRouteComponent } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { api } from '../api/client'
import { authConfig, browserSession } from '../features/auth/session'
import { invitationAfterLogin } from '../features/devices/invite-navigation'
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
  const { t } = useTranslation()
  const config = useQuery(authConfig)
  const current = useQuery(browserSession)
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
  if (current.data) return <Navigate to={invitationAfterLogin() ? '/devices/share' : '/devices'} replace />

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

const root = createRootRoute({ component: Shell })
const authPages = () => import('../features/auth/pages')
const workspace = createRoute({
  getParentRoute: () => root,
  id: 'workspace',
  component: lazyRouteComponent(() => import('../features/auth/viewer'), 'ViewerOutlet'),
})
const routeTree = root.addChildren([
  workspace.addChildren([
    createRoute({ getParentRoute: () => workspace, path: '/settings/security',
      component: lazyRouteComponent(() => import('../features/account/security'), 'SecurityPage') }),
    createRoute({ getParentRoute: () => workspace, path: '/devices',
      component: lazyRouteComponent(() => import('../features/devices/pages'), 'DeviceListPage') }),
    createRoute({ getParentRoute: () => workspace, path: '/devices/$deviceId',
      component: lazyRouteComponent(() => import('../features/devices/pages'), 'DeviceDetailPage') }),
    createRoute({ getParentRoute: () => workspace, path: '/admin',
      component: lazyRouteComponent(() => import('../features/admin/pages'), 'AdminPage') }),
  ]),
  createRoute({ getParentRoute: () => root, path: '/', component: Home }),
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
