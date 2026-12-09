import { queryOptions, useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Navigate, Outlet, useRouterState } from '@tanstack/react-router'
import { createContext, use } from 'react'
import { useTranslation } from 'react-i18next'
import { api, setCsrf } from '../../api/client'
import { errorCode } from '../../api/errors'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { MantleMark } from '../../ui/mantle-mark'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { deviceListOptions, listedDeviceStatus } from '../devices/device-list'
import { browserSession, viewerKey } from './session'
import { StepUpProvider } from './step-up'
import layout from './viewer.module.css'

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

export { viewerKey } from './session'

const icons = {
  devices: 'M4 5h16v11H4zm5 15h6m-3-4v4',
  security: 'M12 22s7-3 7-9V6l-7-4-7 4v7c0 6 7 9 7 9Zm-3-10 2 2 4-4',
  admin: 'M4 7h16M4 12h16M4 17h16m-9-12v4m6 1v4m-7 1v4',
} as const

function WorkspaceIcon({ kind }: { kind: keyof typeof icons }) {
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={icons[kind]} />
  </svg>
}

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
  const showDevices = profile.data !== undefined && mfa.data?.setup_required === false
  const devices = useInfiniteQuery({ ...deviceListOptions(userId), enabled: showDevices })

  if (errorCode(profile.error) === 'unauthenticated' || errorCode(mfa.error) === 'unauthenticated') {
    return <button type="button" className={styles.button} onClick={() => { void clearSession() }}>{t('auth.login')}</button>
  }
  if (profile.data === undefined || mfa.data === undefined) {
    return <><QueryStatus {...profile} /><QueryStatus {...mfa} /></>
  }
  if (mfa.data.setup_required && path !== '/settings/security') {
    return <Navigate to="/settings/security" replace />
  }

  const pageTitle = t(path.startsWith('/admin') ? 'admin.title'
    : path.startsWith('/settings') ? 'security.title' : 'devices.title')
  const deviceRows = devices.data?.pages.flatMap((page) => page.items) ?? []
  const recentDevices = deviceRows.slice(0, 8)
  const showGettingStarted = path === '/devices' && devices.isSuccess && showDevices

  return (
    <viewerContext.Provider value={{ profile: profile.data, mfa: mfa.data }}>
      <StepUpProvider>
        <div className={layout.desk}>
          <nav className={layout.rail} aria-label={t('workspace.navigation')}>
            <Link className={layout.brand} to="/" aria-label="Mantle"><MantleMark /></Link>
            {showDevices && (
              <Link className={layout.shortcut} to="/devices" aria-label={t('devices.title')}>
                <WorkspaceIcon kind="devices" />
                <span>{t('devices.title')}</span>
              </Link>
            )}
          </nav>
          <aside className={layout.context} aria-label={t('workspace.context')}>
            {showDevices && (
              <>
                <h2>{t('workspace.contextDevices')}</h2>
                <ul className={layout.contextList}>
                  {recentDevices.map((device) => {
                    const status = listedDeviceStatus(device)
                    return (
                      <li key={device.id}>
                        <Link className={layout.contextLink} to="/devices/$deviceId"
                          params={{ deviceId: device.id }} activeOptions={{ exact: true }}>
                          <span className={layout.contextIcon}><WorkspaceIcon kind="devices" /></span>
                          <span className={layout.contextName}>
                            <strong>{device.name}</strong>
                            <small className={layout.deviceState} data-status={status}>
                              {t('devices.status.' + status)}
                            </small>
                          </span>
                        </Link>
                      </li>
                    )
                  })}
                </ul>
              </>
            )}
          </aside>
          <div className={layout.board}>
            <header className={layout.toolbar}>
              <span className={layout.workspaceTitle}>{t('workspace.navigation')}</span>
              <div className={layout.account}>
                <span className={layout.avatar} aria-hidden="true">{profile.data.username.slice(0, 1).toUpperCase()}</span>
                <span className={layout.username}>{profile.data.username}</span>
                <button className={styles.button} type="button" disabled={logout.busy} onClick={() => {
                  void logout.action(async () => {
                    await query.cancelQueries({ queryKey: browserSession.queryKey })
                    requireOk(await api.POST('/v1/auth/logout'))
                    await clearSession()
                  })
                }}>{t('auth.logout')}</button>
              </div>
            </header>
            <div className={layout.surface}>
              <ActionError error={logout.error} />
              <div className={showGettingStarted ? layout.overview : layout.singlePanel}>
                {showGettingStarted && (
                  <GettingStarted username={profile.data.username}
                    deviceReady={deviceRows.some((device) => listedDeviceStatus(device) !== 'revoked')}
                    mfaReady={mfa.data.totp_enabled || mfa.data.passkeys.length > 0} />
                )}
                <main className={layout.panel}>
                  <div className={layout.tabs}><span>{pageTitle}</span></div>
                  <div className={`${layout.panelBody} ${styles.page}`}><Outlet /></div>
                </main>
              </div>
            </div>
          </div>
          <nav className={`${layout.rail} ${layout.tools}`} aria-label={t('workspace.tools')}>
            <Link className={layout.shortcut} to="/settings/security" aria-label={t('security.title')}>
              <WorkspaceIcon kind="security" />
              <span>{t('workspace.accountShortcut')}</span>
            </Link>
            {profile.data.is_admin && showDevices && (
              <Link className={layout.shortcut} to="/admin" title={t('admin.title')}>
                <WorkspaceIcon kind="admin" />
                <span>{t('workspace.adminShortcut')}</span>
              </Link>
            )}
          </nav>
        </div>
      </StepUpProvider>
    </viewerContext.Provider>
  )
}

function GettingStarted({ username, deviceReady, mfaReady }: {
  username: string
  deviceReady: boolean
  mfaReady: boolean
}) {
  const { t } = useTranslation()
  const steps = [
    { name: t('workspace.accountCreated'), done: true },
    { name: t('workspace.connectDevice'), done: deviceReady },
    { name: t('workspace.protectAccount'), done: mfaReady, configure: !mfaReady },
  ]
  const completed = steps.filter((step) => step.done).length
  return (
    <section className={`${layout.panel} ${layout.start}`} aria-labelledby="getting-started">
      <div className={layout.tabs}><span id="getting-started">{t('workspace.gettingStarted')}</span></div>
      <div className={layout.panelBody}>
        <div className={layout.startHeading}>
          <h2>{t('workspace.welcome', { username })}</h2>
          <span>{completed}/{steps.length}</span>
        </div>
        <progress className={layout.progress} value={completed} max={steps.length}
          aria-labelledby="getting-started" />
        <ul className={layout.steps}>
          {steps.map((step) => (
            <li key={step.name}>
              <span className={layout.stepState} data-complete={step.done}>
                {t(step.done ? 'workspace.completed' : 'workspace.pending')}
              </span>
              <strong>{step.name}</strong>
              {step.configure && (
                <Link to="/settings/security">{t('workspace.configureMfa')}</Link>
              )}
            </li>
          ))}
        </ul>
      </div>
    </section>
  )
}
