import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Navigate, Outlet, useRouterState } from '@tanstack/react-router'
import { createContext, use } from 'react'
import { useTranslation } from 'react-i18next'
import { api, setCsrf } from '../../api/client'
import { errorCode } from '../../api/errors'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { browserSession } from './session'
import { StepUpProvider } from './step-up'

type Viewer = {
  profile: components['schemas']['AccountProfile']
  mfa: components['schemas']['MfaMethodsReply']
}
const viewerContext = createContext<Viewer | null>(null)

export function useViewer(): Viewer {
  const viewer = use(viewerContext)
  if (viewer === null) throw new Error('Authenticated workspace missing')
  return viewer
}

export const viewerKey = (id: string) => ['viewer', id] as const

function profileOptions(userId: string) {
  return queryOptions({
    queryKey: [...viewerKey(userId), 'profile'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/me', { signal })),
    staleTime: 30_000,
    retry: false,
  })
}

function mfaOptions(userId: string) {
  return queryOptions({
    queryKey: [...viewerKey(userId), 'mfa'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/me/mfa', { signal })),
    staleTime: 30_000,
    retry: false,
  })
}

export function useClearSession() {
  const query = useQueryClient()
  return async () => {
    await query.cancelQueries({ queryKey: browserSession.queryKey })
    await query.cancelQueries({ queryKey: ['viewer'] })
    setCsrf(null)
    query.setQueryData(browserSession.queryKey, null)
    query.removeQueries({ queryKey: ['viewer'] })
  }
}

export function ViewerOutlet() {
  const session = useQuery(browserSession)
  if (session.data === null || session.data?.pending) return <Navigate to="/login" replace />
  if (session.data === undefined) return <QueryStatus {...session} />
  return <Workspace key={session.data.id} userId={session.data.id} />
}

function Workspace({ userId }: { userId: string }) {
  const { t } = useTranslation()
  const profile = useQuery(profileOptions(userId))
  const mfa = useQuery(mfaOptions(userId))
  const path = useRouterState({ select: ({ location }) => location.pathname })
  const query = useQueryClient()
  const clearSession = useClearSession()
  const logout = useAction()

  if (errorCode(profile.error) === 'unauthenticated' || errorCode(mfa.error) === 'unauthenticated') {
    return <button type="button" className={styles.button} onClick={() => { void clearSession() }}>{t('auth.login')}</button>
  }
  if (profile.data === undefined || mfa.data === undefined) {
    return <><QueryStatus {...profile} /><QueryStatus {...mfa} /></>
  }
  if (mfa.data.setup_required && path !== '/settings/security') {
    return <Navigate to="/settings/security" replace />
  }

  return (
    <viewerContext.Provider value={{ profile: profile.data, mfa: mfa.data }}>
      <StepUpProvider>
        <div className={styles.page}>
          <div className={styles.row}>
            <nav className={styles.actions} aria-label={t('workspace.navigation')}>
              {!mfa.data.setup_required && <Link to="/devices">{t('devices.title')}</Link>}
              <Link to="/settings/security">{t('security.title')}</Link>
              {profile.data.is_admin && !mfa.data.setup_required && <Link to="/admin">{t('admin.title')}</Link>}
            </nav>
            <div className={styles.actions}>
              <span className={styles.meta}>{profile.data.username}</span>
              <button className={styles.button} type="button" disabled={logout.busy} onClick={() => {
                void logout.action(async () => {
                  await query.cancelQueries({ queryKey: browserSession.queryKey })
                  requireOk(await api.POST('/v1/auth/logout'))
                  await clearSession()
                })
              }}>{t('auth.logout')}</button>
            </div>
          </div>
          <ActionError error={logout.error} />
          <Outlet />
        </div>
      </StepUpProvider>
    </viewerContext.Provider>
  )
}
