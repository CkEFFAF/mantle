import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, SecretNotice, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { authConfig } from '../auth/session'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { PageTitle } from '../workbench/page-title'

type Policy = components['schemas']['RegistrationPolicy']
type Status = components['schemas']['UserStatus']
type User = components['schemas']['ManagedUser']
type UserAction = 'approve' | 'suspend' | 'reactivate' | 'reset-mfa' | 'password-reset' | 'reset-link' | 'delete'

const modes = ['open', 'invite', 'closed'] as const
const requirements = ['none', 'admins', 'all'] as const
const statuses = ['pending_approval', 'pending_verification', 'active', 'suspended', 'deleted'] as const

export function AdminPage() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  if (!profile.is_admin) return (
    <>
      <PageTitle>{t('admin.title')}</PageTitle>
      <ActionError error={t('admin.denied')} />
      <Link to="/devices">{t('devices.title')}</Link>
    </>
  )
  return (
    <>
      <PageTitle>{t('admin.title')}</PageTitle>
      <div className={styles.columns}><Settings /><Health /></div>
      <RegistrationInvites />
      <Users />
    </>
  )
}

function Settings() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const policy = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'admin', 'settings'],
    queryFn: async ({ signal }) => responseData(await api.GET('/admin/v1/settings', { signal })),
    refetchOnWindowFocus: false,
    retry: false,
  })
  return <Section title={t('admin.settings')}>
    <QueryStatus {...policy} />
    {policy.data && <SettingsForm key={policy.data.settings_version} policy={policy.data} refresh={async () => { await policy.refetch() }} />}
  </Section>
}

function SettingsForm({ policy, refresh }: { policy: Policy; refresh: () => Promise<void> }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const confirm = useStepUp()
  const { action, busy, error, setError } = useAction()
  return (
    <form className={styles.form} onSubmit={(event) => {
      event.preventDefault()
      const form = new FormData(event.currentTarget)
      const registration_mode = form.get('registration_mode') as Policy['registration_mode']
      const mfa_required = form.get('mfa_required') as Policy['mfa_required']
      void action(async () => {
        await confirm(async (headers) => requireOk(await api.PATCH('/admin/v1/settings', {
          headers, body: { if_version: policy.settings_version, registration_mode, mfa_required },
        })))
        await refresh()
        await query.invalidateQueries({ queryKey: authConfig.queryKey })
        await query.invalidateQueries({ queryKey: [...viewerKey(profile.user_id), 'mfa'] })
      })
    }}>
      <label>{t('admin.registration')}<select name="registration_mode" defaultValue={policy.registration_mode}>
        {modes.map((mode) => <option key={mode} value={mode}>{t('admin.modes.' + mode)}</option>)}
      </select></label>
      <label>{t('admin.mfaPolicy')}<select name="mfa_required" defaultValue={policy.mfa_required}>
        {requirements.map((requirement) => <option key={requirement} value={requirement}>{t('admin.requirements.' + requirement)}</option>)}
      </select></label>
      <ActionError error={error} />
      <div className={styles.actions}>
        <button className={styles.primary} disabled={busy}>{t('workspace.save')}</button>
        <button type="button" className={styles.button} disabled={busy} onClick={() => { setError(null); void refresh() }}>{t('admin.refresh')}</button>
      </div>
    </form>
  )
}

function Health() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const health = useQuery({
    queryKey: ['admin-health'],
    queryFn: async ({ signal }) => {
      const [gateway, readiness] = await Promise.all([
        api.GET('/v1/health', { signal }), api.GET('/v1/ready', { signal }),
      ])
      const blocked = readiness.error?.error.details.dependencies
      return {
        gateway: gateway.response.ok,
        ready: readiness.response.ok,
        blocked: Array.isArray(blocked) ? blocked.filter((item): item is string => typeof item === 'string') : [],
      }
    },
    retry: false,
    refetchInterval: 15_000,
  })
  const jobs = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'admin', 'jobs'],
    queryFn: async ({ signal }) => responseData(await api.GET('/admin/v1/jobs/health', { signal })),
    retry: false,
    refetchInterval: 15_000,
  })
  return (
    <Section title={t('admin.health')}>
      <QueryStatus {...health} />
      {health.data && <ul className={styles.list}>
        <li className={styles.row}><span>{t('admin.gateway')}</span>
          <span className={health.data.gateway ? styles.status : styles.error}>{t(health.data.gateway ? 'admin.available' : 'admin.unavailable')}</span></li>
        <li className={styles.row}><span>{t('admin.dependencies')}</span>
          <span className={health.data.ready ? styles.status : styles.error}>{t(health.data.ready ? 'admin.available' : 'admin.unavailable')}</span></li>
        {health.data.blocked.map((name) => <li className={styles.meta} key={name}>{t('admin.checks.' + name, { defaultValue: name })}</li>)}
      </ul>}
      <h3>{t('admin.jobQueue')}</h3>
      <QueryStatus {...jobs} />
      {jobs.data && <ul className={styles.list}>
        <li className={styles.row}><span>{t('admin.queuedJobs')}</span><strong>{jobs.data.queued}</strong></li>
        <li className={styles.row}><span>{t('admin.runningJobs')}</span><strong>{jobs.data.running}</strong></li>
        <li className={styles.row}><span>{t('admin.deadJobs')}</span>
          <strong className={jobs.data.dead_letters ? styles.error : undefined}>{jobs.data.dead_letters}</strong></li>
      </ul>}
      <div className={styles.actions}>
        <button className={styles.button} disabled={health.isFetching || jobs.isFetching}
          onClick={() => { void Promise.all([health.refetch(), jobs.refetch()]) }}>{t('admin.refresh')}</button>
      </div>
    </Section>
  )
}

function RegistrationInvites() {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const confirm = useStepUp()
  const { action, busy, error, setError } = useAction()
  const [secret, setSecret] = useState<string | null>(null)
  const invites = useInfiniteQuery({
    queryKey: [...viewerKey(profile.user_id), 'admin', 'invites'],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/admin/v1/invites', { signal, params: { query: { cursor: pageParam } } })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    retry: false,
  })
  return (
    <Section title={t('admin.invites')}>
      <form className={styles.form} onSubmit={(event) => {
        event.preventDefault()
        const hours = Number(new FormData(event.currentTarget).get('hours'))
        const expires_at = new Date(Date.now() + hours * 3_600_000).toISOString()
        void action(async () => {
          const result = await confirm(async (headers) => responseData(await api.POST('/admin/v1/invites', { headers, body: { expires_at } })))
          setSecret(result.code)
          if (result.code === null) setError(t('security.secretUnavailable'))
          await invites.refetch()
        })
      }}>
        <Input name="hours" label={t('admin.inviteHours')} type="number" defaultValue={24} min={1} required />
        <div className={styles.actions}><button className={styles.primary} disabled={busy}>{t('admin.createInvite')}</button></div>
      </form>
      <ActionError error={error} />
      {secret && <SecretNotice values={[secret]} onDismiss={() => setSecret(null)} />}
      <QueryStatus {...invites} />
      {invites.data?.pages[0]?.items.length === 0 && <p className={styles.meta}>{t('admin.noInvites')}</p>}
      <ul className={styles.list}>
        {invites.data?.pages.flatMap((page) => page.items).map((row) => {
          const status = row.used_at ? 'used' : row.revoked_at ? 'revoked' : Date.parse(row.expires_at) <= Date.now() ? 'expired' : 'active'
          return <li key={row.id} className={styles.row}>
            <div><strong>{t('admin.inviteState.' + status)}</strong>
              <p className={styles.meta}>{t('workspace.expires', { time: formatTime(row.expires_at, i18n.language) })}</p></div>
            {status === 'active' && <button type="button" className={styles.danger} disabled={busy} onClick={() => {
              void action(async () => {
                await confirm(async (headers) => requireOk(await api.DELETE('/admin/v1/invites/{invite_id}', {
                  headers, params: { path: { invite_id: row.id } },
                })))
                setSecret(null)
                await invites.refetch()
              })
            }}>{t('security.revoke')}</button>}
          </li>
        })}
      </ul>
      {invites.hasNextPage && <div className={styles.actions}>
        <button className={styles.button} disabled={invites.isFetchingNextPage} onClick={() => { void invites.fetchNextPage() }}>{t('workspace.more')}</button>
      </div>}
    </Section>
  )
}

function Users() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const config = useQuery(authConfig)
  const confirm = useStepUp()
  const { action, busy, error } = useAction()
  const [status, setStatus] = useState<Status | ''>('')
  const key = [...viewerKey(profile.user_id), 'admin', 'users']
  const users = useInfiniteQuery({
    queryKey: [...key, status],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/admin/v1/users', {
      signal, params: { query: { cursor: pageParam, status: status || undefined } },
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    retry: false,
  })
  const refresh = () => query.invalidateQueries({ queryKey: key })
  return (
    <Section title={t('admin.users')}>
      <details>
        <summary>{t('admin.addUser')}</summary>
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          const element = event.currentTarget
          const form = new FormData(element)
          void action(async () => {
            await confirm(async (headers) => requireOk(await api.POST('/admin/v1/users', {
              headers, body: { username: String(form.get('username')).trim(), email: String(form.get('email')).trim(), password: String(form.get('password')) },
            })))
            element.reset()
            await refresh()
          })
        }}>
          <Input name="username" label={t('auth.username')} minLength={3} maxLength={32} required />
          <Input name="email" label={t('auth.email')} type="email" required />
          <Input name="password" label={t('admin.initialPassword')} type="password" autoComplete="new-password" required />
          <p className={styles.meta}>{t('auth.passwordHint')}</p>
          <ActionError error={error} />
          <div className={styles.actions}><button className={styles.primary} disabled={busy}>{t('admin.addUser')}</button></div>
        </form>
      </details>
      <label className={styles.field}>{t('admin.filter')}<select value={status} onChange={(event) => setStatus(event.target.value as Status | '')}>
        <option value="">{t('admin.allUsers')}</option>
        {statuses.map((item) => <option key={item} value={item}>{t('admin.userState.' + item)}</option>)}
      </select></label>
      <QueryStatus {...users} />
      {users.data?.pages[0]?.items.length === 0 && <p className={styles.meta}>{t('admin.noUsers')}</p>}
      <ul className={styles.list}>
        {users.data?.pages.flatMap((page) => page.items).map((user) => (
          <UserRow key={user.id} user={user} mail={config.data?.mail_enabled} onUpdated={refresh} />
        ))}
      </ul>
      {users.hasNextPage && <div className={styles.actions}>
        <button className={styles.button} disabled={users.isFetchingNextPage} onClick={() => { void users.fetchNextPage() }}>{t('workspace.more')}</button>
      </div>}
    </Section>
  )
}

function UserRow({ user, mail, onUpdated }: { user: User; mail: boolean | undefined; onUpdated: () => Promise<void> }) {
  const { t } = useTranslation()
  const confirm = useStepUp()
  const { action, busy, error, setError } = useAction()
  const [link, setLink] = useState<string | null>(null)
  const [sent, setSent] = useState(false)
  const actions: UserAction[] = []
  if (!user.is_admin && user.status !== 'deleted') {
    if (user.status === 'pending_approval') actions.push('approve')
    if (user.status === 'suspended') actions.push('reactivate')
    if (user.status === 'active') {
      actions.push('suspend')
      if (user.mfa_enabled) actions.push('reset-mfa')
      if (mail !== undefined) actions.push(mail ? 'password-reset' : 'reset-link')
    }
    actions.push('delete')
  }

  function change(kind: UserAction) {
    void action(async () => {
      const params = { path: { user_id: user.id } }
      setLink(null)
      setSent(false)
      await confirm(async (headers) => {
        if (kind === 'reset-link') {
          const result = responseData(await api.POST('/admin/v1/users/{user_id}/reset-link', { headers, params }))
          setLink(result.link ? new URL(result.link, window.location.origin).href : null)
          if (result.link === null) setError(t('security.secretUnavailable'))
        } else if (kind === 'delete') {
          requireOk(await api.DELETE('/admin/v1/users/{user_id}', { headers, params }))
        } else {
          const path = '/admin/v1/users/{user_id}/' + kind as '/admin/v1/users/{user_id}/approve'
            | '/admin/v1/users/{user_id}/suspend' | '/admin/v1/users/{user_id}/reactivate'
            | '/admin/v1/users/{user_id}/reset-mfa' | '/admin/v1/users/{user_id}/password-reset'
          requireOk(await api.POST(path, { headers, params }))
          if (kind === 'password-reset') setSent(true)
        }
      }, ['delete', 'reset-mfa', 'suspend'].includes(kind))
      await onUpdated()
    })
  }

  return (
    <li>
      <div className={styles.row}>
        <div>
          <strong>{user.username}</strong> · {t('admin.userState.' + user.status)}
          {user.is_admin && <span> · {t('admin.role')}</span>}
          <p className={styles.meta}>{user.email}</p>
        </div>
        <div className={styles.actions}>
          {actions.map((kind) => <button key={kind} type="button" className={kind === 'delete' ? styles.danger : styles.button}
            disabled={busy} onClick={() => change(kind)}>{t('admin.userAction.' + kind)}</button>)}
        </div>
      </div>
      <ActionError error={error} />
      {link && <SecretNotice values={[link]} onDismiss={() => setLink(null)} />}
      {sent && <p role="status" className={styles.status}>{t('admin.resetSent')}</p>}
    </li>
  )
}
