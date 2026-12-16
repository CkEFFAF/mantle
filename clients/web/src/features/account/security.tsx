import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api, setCsrf } from '../../api/client'
import { errorCode } from '../../api/errors'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, SecretNotice, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { enrollPasskey, passkeyEnrollmentSupported } from '../auth/passkey'
import { authConfig } from '../auth/session'
import { useStepUp } from '../auth/step-up'
import { useClearSession, useViewer, viewerKey } from '../auth/viewer'
import { PageTitle } from '../workbench/page-title'

export function SecurityPage() {
  const { t } = useTranslation()
  const { mfa } = useViewer()
  return (
    <>
      <PageTitle>{t('security.title')}</PageTitle>
      {mfa.setup_required && <p role="status">{t('security.setupRequired')}</p>}
      <Factors />
      {!mfa.setup_required && (
        <>
          <div className={styles.columns}><Password /><Email /></div>
          <Sessions />
          <PersonalTokens />
        </>
      )}
    </>
  )
}

function Password() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const confirm = useStepUp()
  const { action, busy, error } = useAction()
  const [done, setDone] = useState(false)
  return (
    <Section title={t('security.password')}>
      <form className={styles.form} onSubmit={(event) => {
        event.preventDefault()
        const element = event.currentTarget
        const values = new FormData(element)
        setDone(false)
        void action(async () => {
          await confirm(async (headers) => requireOk(await api.POST('/v1/me/password', {
            headers, body: { current: String(values.get('current')), new: String(values.get('next')) },
          })))
          element.reset()
          setDone(true)
          await query.invalidateQueries({ queryKey: [...viewerKey(profile.user_id), 'sessions'] })
        })
      }}>
        <Input name="current" label={t('security.currentPassword')} type="password" required autoComplete="current-password" />
        <Input name="next" label={t('security.newPassword')} type="password" required autoComplete="new-password" />
        <p className={styles.meta}>{t('auth.passwordHint')}</p>
        <ActionError error={error} />
        {done && <p className={styles.status} role="status">{t('auth.passwordReset')}</p>}
        <div className={styles.actions}><button className={styles.primary} disabled={busy}>{t('workspace.save')}</button></div>
      </form>
    </Section>
  )
}

function Email() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const config = useQuery(authConfig)
  const confirm = useStepUp()
  const { action, busy, error } = useAction()
  const [sent, setSent] = useState(false)
  return (
    <Section title={t('auth.email')}>
      <p className={styles.meta}>{profile.email} · {t(profile.email_verified_at ? 'security.emailVerified' : 'security.emailPending')}</p>
      {config.data?.mail_enabled && (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          const element = event.currentTarget
          const email = String(new FormData(element).get('email')).trim()
          setSent(false)
          void action(async () => {
            await confirm(async (headers) => requireOk(await api.POST('/v1/me/email', { headers, body: { email } })))
            element.reset()
            setSent(true)
          })
        }}>
          <Input name="email" label={t('security.newEmail')} required type="email" autoComplete="email" />
          <ActionError error={error} />
          {sent && <p className={styles.status} role="status">{t('security.emailSent')}</p>}
          <div className={styles.actions}><button className={styles.primary} disabled={busy}>{t('security.sendVerification')}</button></div>
        </form>
      )}
      {config.data?.mail_enabled === false && <p className={styles.meta}>{t('security.mailDisabled')}</p>}
      <QueryStatus {...config} />
    </Section>
  )
}

function Factors() {
  const { t, i18n } = useTranslation()
  const { profile, mfa } = useViewer()
  const config = useQuery(authConfig)
  const query = useQueryClient()
  const confirm = useStepUp()
  const { action, busy, error, setError } = useAction()
  const [seed, setSeed] = useState<string | null>(null)
  const [codes, setCodes] = useState<string[] | null>(null)
  const refresh = () => query.invalidateQueries({ queryKey: viewerKey(profile.user_id) })
  const canEnrollPasskey = config.data?.mfa_methods.includes('passkey') === true && passkeyEnrollmentSupported()
  return (
    <Section title={t('security.factors')}>
      <ActionError error={error} />
      {codes && <SecretNotice values={codes} onDismiss={() => setCodes(null)} />}
      <div className={styles.row}>
        <span>{t('security.authenticator')} · {t(mfa.totp_enabled ? 'security.enabled' : 'security.disabled')}</span>
        {mfa.totp_enabled ? (
          <button type="button" className={styles.danger} disabled={busy} onClick={() => {
            void action(async () => {
              await confirm(async (headers) => requireOk(await api.DELETE('/v1/me/totp', { headers })), true)
              setCodes(null)
              await refresh()
            })
          }}>{t('security.disableAuthenticator')}</button>
        ) : seed === null && (
          <button type="button" className={styles.primary} disabled={busy} onClick={() => {
            void action(async () => {
              const result = await confirm(async (headers) => responseData(await api.POST('/v1/me/totp', { headers })), true)
              setCodes(null)
              setSeed(result.secret)
            })
          }}>{t('security.addAuthenticator')}</button>
        )}
      </div>
      {seed !== null && (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          const code = String(new FormData(event.currentTarget).get('code'))
          void action(async () => {
            const reply = await api.POST('/v1/me/totp/confirm', { body: { code } })
            const reason = errorCode(reply.error)
            if (reason === 'step_up_required' || reason === 'not_found') {
              setSeed(null)
              setError(t('security.authenticatorExpired'))
              return
            }
            const result = responseData(reply)
            setCsrf(result.csrf_token)
            setSeed(null)
            setCodes(result.recovery_codes)
            await refresh()
          })
        }}>
          <div className={styles.secret}><p>{t('security.manualSeed')}</p><code>{seed}</code></div>
          <Input name="code" label={t('auth.totp')} inputMode="numeric" pattern="[0-9]{6}" autoComplete="one-time-code" required />
          <div className={styles.actions}>
            <button className={styles.primary} disabled={busy}>{t('auth.confirm')}</button>
            <button type="button" className={styles.button} disabled={busy} onClick={() => setSeed(null)}>{t('workspace.cancel')}</button>
          </div>
        </form>
      )}
      <ul className={styles.list}>
        {mfa.passkeys.map((key) => (
          <li className={styles.row} key={key.id}>
            <div><strong>{key.label ?? t('security.passkey')}</strong>
              <p className={styles.meta}>{t('workspace.created', { time: formatTime(key.created_at, i18n.language) })}</p></div>
            <button type="button" className={styles.danger} disabled={busy || seed !== null} onClick={() => {
              void action(async () => {
                await confirm(async (headers) => requireOk(await api.DELETE('/v1/me/passkeys/{passkey_id}', {
                  headers, params: { path: { passkey_id: key.id } },
                })), true)
                setCodes(null)
                await refresh()
              })
            }}>{t('workspace.remove')}</button>
          </li>
        ))}
      </ul>
      {canEnrollPasskey && (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          const element = event.currentTarget
          const label = String(new FormData(element).get('label')).trim()
          void action(async () => {
            const result = await confirm((headers) => enrollPasskey(label, headers))
            setCsrf(result.csrf_token)
            setCodes(result.recovery_codes ?? null)
            element.reset()
            await refresh()
          })
        }}>
          <Input name="label" label={t('security.passkeyName')} maxLength={100} />
          <div className={styles.actions}><button className={styles.button} disabled={busy || seed !== null}>{t('security.addPasskey')}</button></div>
        </form>
      )}
      {profile.mfa_enabled && (
        <div className={styles.actions}>
          <button type="button" className={styles.button} disabled={busy || seed !== null} onClick={() => {
            void action(async () => {
              const result = await confirm(async (headers) => responseData(await api.POST('/v1/me/recovery-codes', { headers })), true)
              setCodes(result.recovery_codes)
            })
          }}>{t('security.regenerate')}</button>
        </div>
      )}
    </Section>
  )
}

function Sessions() {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const sessionKey = [...viewerKey(profile.user_id), 'sessions']
  const sessions = useQuery({
    queryKey: sessionKey,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/me/sessions', { signal })),
  })
  const confirm = useStepUp()
  const clearSession = useClearSession()
  const { action, busy, error } = useAction()
  return (
    <Section title={t('security.sessions')}>
      <QueryStatus {...sessions} />
      <ActionError error={error} />
      <ul className={styles.list}>
        {sessions.data?.map((record) => (
          <li className={styles.row} key={record.id}>
            <div><strong>{record.current ? t('security.currentSession') : record.user_agent ?? t('security.browser')}</strong>
              <p className={styles.meta}>{t('security.lastSeen', { time: formatTime(record.last_seen_at, i18n.language) })}
                {record.client_ip_prefix && ' · ' + record.client_ip_prefix}</p></div>
            <button type="button" className={styles.button} disabled={busy} onClick={() => {
              void action(async () => {
                requireOk(await api.DELETE('/v1/me/sessions/{session_id}', { params: { path: { session_id: record.id } } }))
                if (record.current) await clearSession()
                else await sessions.refetch()
              })
            }}>{t('security.revoke')}</button>
          </li>
        ))}
      </ul>
      <div className={styles.actions}>
        <button type="button" className={styles.danger} disabled={busy} onClick={() => {
          void action(async () => {
            await confirm(async (headers) => requireOk(await api.DELETE('/v1/me/sessions', { headers })), true)
            await clearSession()
          })
        }}>{t('security.revokeAll')}</button>
      </div>
    </Section>
  )
}

const tokenOperations = ['account.read', 'devices.read', 'events.read', 'experiments.read', 'experiments.write']

function PersonalTokens() {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const features = useQuery(workspaceFeatures)
  const operations = features.data?.layouts ? [...tokenOperations, 'notifications.read'] : tokenOperations
  const tokens = useInfiniteQuery({
    queryKey: [...viewerKey(profile.user_id), 'tokens'],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/tokens', {
      params: { query: { cursor: pageParam } }, signal,
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
  const confirm = useStepUp()
  const { action, busy, error, setError } = useAction()
  const [secret, setSecret] = useState<string | null>(null)
  const pendingToken = useRef<{ form: string; expiresAt: string; key: string } | null>(null)
  return (
    <Section title={t('security.tokens')}>
      <QueryStatus {...tokens} />
      <ActionError error={error} />
      {secret !== null && <SecretNotice values={[secret]} onDismiss={() => setSecret(null)} />}
      <form className={styles.form} onSubmit={(event) => {
        event.preventDefault()
        const element = event.currentTarget
        const data = new FormData(element)
        const ops = data.getAll('operation').map(String)
        if (ops.length === 0) {
          setError(t('security.selectOperation'))
          return
        }
        const name = String(data.get('name')).trim()
        const days = Number(data.get('days'))
        const form = JSON.stringify([name, days, ops])
        void action(async () => {
          const existing = pendingToken.current
          const intent = existing?.form === form ? existing : {
            form, key: uuidv7(), expiresAt: new Date(Date.now() + days * 86_400_000).toISOString(),
          }
          pendingToken.current = intent
          const result = await confirm(async (headers) => {
            const reply = await api.POST('/v1/tokens', {
              headers,
              body: { name, expires_at: intent.expiresAt, grants: [{ scope_pattern: 'user:' + profile.user_id, ops, confirm: 'never' }] },
            })
            if (reply.response.status < 500 && errorCode(reply.error) !== 'idempotency_in_progress') {
              pendingToken.current = null
            }
            return responseData(reply)
          }, true, intent.key)
          setSecret(result.token)
          if (result.token === null) setError(t('security.secretUnavailable'))
          element.reset()
          await tokens.refetch()
        })
      }}>
        <div className={styles.columns}>
          <Input name="name" label={t('security.tokenName')} maxLength={100} required />
          <Input name="days" label={t('security.tokenDays')} type="number" defaultValue={30} min={1} max={365} required />
        </div>
        <fieldset>
          <legend>{t('security.tokenPermissions')}</legend>
          <div className={styles.actions}>
            {operations.map((operation) => (
              <label key={operation} className={styles.checkbox}><input type="checkbox" name="operation" value={operation}
                defaultChecked={operation === 'account.read'} />{t('security.permissions.' + operation.replace('.', '_'))}</label>
            ))}
          </div>
        </fieldset>
        <div className={styles.actions}><button className={styles.primary} disabled={busy}>{t('security.createToken')}</button></div>
      </form>
      <ul className={styles.list}>
        {tokens.data?.pages.flatMap((page) => page.items).map((token) => (
          <li className={styles.row} key={token.id}>
            <div><strong>{token.name}</strong><p className={styles.meta}><code>{token.prefix}</code> · {
              token.revoked_at === null ? t('workspace.expires', { time: formatTime(token.expires_at, i18n.language) }) : t('security.revoked')
            }</p></div>
            {token.revoked_at === null && <button type="button" className={styles.danger} disabled={busy} onClick={() => {
              void action(async () => {
                requireOk(await api.DELETE('/v1/tokens/{token_id}', { params: { path: { token_id: token.id } } }))
                setSecret(null)
                await tokens.refetch()
              })
            }}>{t('security.revoke')}</button>}
          </li>
        ))}
      </ul>
      {tokens.hasNextPage && <div className={styles.actions}>
        <button className={styles.button} disabled={tokens.isFetchingNextPage} onClick={() => { void tokens.fetchNextPage() }}>{t('workspace.more')}</button>
      </div>}
    </Section>
  )
}
