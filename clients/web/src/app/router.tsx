import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Navigate, Outlet, createRootRoute, createRoute, createRouter, lazyRouteComponent, useNavigate } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { api, setCsrf } from '../api/client'
import { authConfig, browserSession } from '../features/auth/session'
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
  const query = useQueryClient()
  const navigate = useNavigate()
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

  async function logout() {
    await query.cancelQueries({ queryKey: browserSession.queryKey })
    const response = await api.POST('/v1/auth/logout')
    if (!response.response.ok) return
    setCsrf(null)
    query.setQueryData(browserSession.queryKey, null)
    await navigate({ to: '/login' })
  }

  return (
    <div>
      <p className={styles.status} role="status">
        {health.isPending ? t('loading') : health.isError ? t('errors.service_unavailable') : t('ready')}
      </p>
      {health.isError && <button onClick={() => { void health.refetch() }}>{t('retry')}</button>}
      {current.data && !current.data.pending ? (
        <button type="button" onClick={() => { void logout() }}>{t('auth.logout')}</button>
      ) : <Link to="/login">{t('auth.login')}</Link>}
    </div>
  )
}

const root = createRootRoute({ component: Shell })
const authPages = () => import('../features/auth/pages')
const routeTree = root.addChildren([
  createRoute({ getParentRoute: () => root, path: '/', component: Home }),
  createRoute({ getParentRoute: () => root, path: '/setup', component: lazyRouteComponent(authPages, 'SetupPage') }),
  createRoute({ getParentRoute: () => root, path: '/signup', component: lazyRouteComponent(authPages, 'SignupPage') }),
  createRoute({ getParentRoute: () => root, path: '/login', component: lazyRouteComponent(authPages, 'LoginPage') }),
  createRoute({ getParentRoute: () => root, path: '/verify-email', component: lazyRouteComponent(authPages, 'VerifyPage') }),
  createRoute({ getParentRoute: () => root, path: '/verify', component: lazyRouteComponent(authPages, 'VerifyPage') }),
  createRoute({ getParentRoute: () => root, path: '/password-reset', component: lazyRouteComponent(authPages, 'ResetPage') }),
  createRoute({ getParentRoute: () => root, path: '/reset', component: lazyRouteComponent(authPages, 'ResetPage') }),
])
export const router = createRouter({ routeTree })

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
