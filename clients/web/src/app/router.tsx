import { useQuery } from '@tanstack/react-query'
import { Link, Outlet, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { api } from '../api/client'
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
  const health = useQuery({
    queryKey: ['health'],
    queryFn: async () => {
      const response = await api.GET('/v1/health')
      if (!response.data) throw new Error('Gateway is unavailable')
      return response.data
    },
    retry: false,
  })
  return (
    <div>
      <p className={styles.status} role="status">
        {health.isPending ? t('loading') : health.isError ? t('errors.service_unavailable') : t('ready')}
      </p>
      {health.isError && <button onClick={() => { void health.refetch() }}>{t('retry')}</button>}
    </div>
  )
}

const root = createRootRoute({ component: Shell })
const routeTree = root.addChildren([
  createRoute({ getParentRoute: () => root, path: '/', component: Home }),
])
export const router = createRouter({ routeTree })

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
