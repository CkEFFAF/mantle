import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Navigate, Outlet, useRouterState } from '@tanstack/react-router'
import { createContext, use, useEffect, useState } from 'react'
import { createStore } from 'zustand/vanilla'
import type { StoreApi } from 'zustand/vanilla'
import { preparePwa } from '../../app/pwa'
import { Appearance } from '../../ui/theme'
import { useMobile } from '../../ui/mobile'
import { MobileTabs } from '../workbench/mobile-tabs'
import { useTranslation } from 'react-i18next'
import { api, setCsrf } from '../../api/client'
import { errorCode } from '../../api/errors'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { isWorkbenchPath, loginDestination, workspaceFeatures } from './features'
import { browserSession } from './session'
import { StepUpProvider } from './step-up'

export type ChatDraft = { text: string; replyTo?: string; key?: string }

type Viewer = {
  chatDrafts: StoreApi<Record<string, ChatDraft>>
  profile: components['schemas']['AccountProfile']
  mfa: components['schemas']['MfaMethodsReply']
}
const viewerContext = createContext<Viewer | null>(null)

export function useViewer(): Viewer {
  const viewer = use(viewerContext)
  if (viewer === null) throw new Error('Authenticated workspace missing')
  return viewer
}

export function useOptionalViewer() {
  return use(viewerContext)
}

export const viewerKey = (id: string) => ['viewer', id] as const

class AccountChanged extends Error {}

function profileOptions(userId: string) {
  return queryOptions({
    queryKey: [...viewerKey(userId), 'profile'],
    queryFn: async ({ signal }) => {
      const data = responseData(await api.GET('/v1/me', { signal }))
      if (data.user_id !== userId) throw new AccountChanged()
      return data
    },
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
  const path = useRouterState({ select: ({ location }) => location.pathname })
  const next = useRouterState({ select: ({ location: { pathname, search } }) => {
    if (pathname === '/workspace') return search.view === 'welcome' ? 'welcome' : loginDestination(search.space)
    if (pathname === '/inbox') return loginDestination(search.tab)
    if (pathname === '/login') return loginDestination(search.next)
  } })
  const immersive = isWorkbenchPath(path)
  const mobile = useMobile()
  const features = useQuery({ ...workspaceFeatures, enabled: (immersive || mobile) && session.data != null && !session.data.pending })
  const layouts = !!features.data?.workspace && !!features.data.layouts
  useEffect(() => { if (layouts && session.data && !session.data.pending) preparePwa() }, [layouts, session.data])
  if (path === '/' && (session.data == null || session.data.pending || features.data?.workspace !== true)) {
    return <Outlet />
  }
  if (session.data === null || session.data?.pending) {
    return <Navigate to="/login" search={next ? { next } : {}} replace />
  }
  if (session.data === undefined) return <QueryStatus {...session} />
  if (immersive && features.data === undefined) return <QueryStatus {...features} />
  if (immersive && !features.data?.workspace) return <Navigate to="/" replace />
  if (/^\/approvals\/?$/.test(path) && !features.data?.approvals) return <Navigate to="/" replace />
  if (/^\/(?:(?:workspace|library|inbox|actions|templates)\/?$|(?:files|p|d)\/)/.test(path) && !features.data?.layouts) return <Navigate to="/" replace />
  if (/^\/(?:memory(?:\/review)?|imports(?:\/[^/]+)?)\/?$/.test(path) && !features.data?.memory) return <Navigate to="/" replace />
  return <Workspace key={session.data.id} userId={session.data.id} immersive={immersive} mobile={mobile && layouts} path={path} />
}

export function useSignOut() {
  const query = useQueryClient()
  const clearSession = useClearSession()
  return async () => {
    await query.cancelQueries({ queryKey: browserSession.queryKey })
    requireOk(await api.POST('/v1/auth/logout'))
    await clearSession()
  }
}

function Workspace({ userId, immersive, mobile, path }: { userId: string; immersive: boolean; mobile: boolean; path: string }) {
  // Devices are outside the workbench. Keep the same in-memory store for this
  // viewer so late send receipts can still clear the matching draft.
  const [chatDrafts] = useState(() => createStore<Record<string, ChatDraft>>(() => ({})))
  const { t } = useTranslation()
  const query = useQueryClient()
  const [changed, setChanged] = useState(false)
  const profile = useQuery({ ...profileOptions(userId), enabled: !changed })
  const mfa = useQuery({ ...mfaOptions(userId), enabled: !changed })
  const clearSession = useClearSession()
  const signOut = useSignOut()
  const logout = useAction()

  // A second tab may have replaced the session while this one was hidden.
  // Stop rendering old drafts and notifications before reading the new session.
  const mismatch = profile.error instanceof AccountChanged
  useEffect(() => {
    if (changed || !mismatch) return
    setChanged(true)
    setCsrf(null)
    chatDrafts.setState({}, true)
    query.removeQueries({ queryKey: ['viewer'] })
    void query.invalidateQueries({ queryKey: browserSession.queryKey })
  }, [changed, mismatch, query, chatDrafts])
  if (changed || mismatch) {
    return <button className={styles.button} onClick={() => window.location.reload()}>{t('workspace.reload')}</button>
  }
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
    <viewerContext.Provider value={{ profile: profile.data, mfa: mfa.data, chatDrafts }}>
      <StepUpProvider>
        {immersive ? <Outlet /> : <div className={styles.page}>
          <div className={styles.row}>
            <nav className={styles.accountNav} aria-label={t(mobile ? 'm2.account' : 'workspace.navigation')}>
              {!mobile && !mfa.data.setup_required && <Link to="/">{t('start.back')}</Link>}
              {!mobile && !mfa.data.setup_required && <Link to="/devices">{t('devices.title')}</Link>}
              <Link to="/settings/security">{t('security.title')}</Link>
              {profile.data.is_admin && !mfa.data.setup_required && <Link to="/admin">{t('admin.title')}</Link>}
            </nav>
            <div className={styles.actions}>
              <Appearance />
              <span className={styles.meta}>{profile.data.username}</span>
              <button className={styles.button} type="button" disabled={logout.busy} onClick={() => {
                void logout.action(signOut)
              }}>{t('auth.logout')}</button>
            </div>
          </div>
          <ActionError error={logout.error} />
          <Outlet />
        </div>}
        {mobile && !mfa.data.setup_required && <MobileTabs user={userId} />}
      </StepUpProvider>
    </viewerContext.Provider>
  )
}
