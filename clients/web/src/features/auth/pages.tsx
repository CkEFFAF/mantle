import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Navigate, useNavigate } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, setCsrf } from '../../api/client'
import { describeError, errorCode } from '../../api/errors'
import { AuthCard, Field, FormError } from './fields'
import { passkeyLogin, passkeysSupported } from './passkey'
import { authConfig, browserSession } from './session'
import { Slider } from './slider'
import type { SliderProof } from './slider'
import styles from './auth.module.css'

function field(form: FormData, name: string): string {
  const value = form.get(name)
  return typeof value === 'string' ? value : ''
}

function useAction() {
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { t } = useTranslation()

  async function action(run: () => Promise<void>) {
    if (running.current) return
    running.current = true
    setBusy(true)
    setError(null)
    try {
      await run()
    } catch (reason) {
      setError(describeError(reason, t))
    } finally {
      setBusy(false)
      running.current = false
    }
  }
  return { action, busy, error, setError }
}

function Registration({ setup }: { setup: boolean }) {
  const { t } = useTranslation()
  const config = useQuery(authConfig)
  const query = useQueryClient()
  const [email, setEmail] = useState('')
  const [proof, setProof] = useState<SliderProof | null>(null)
  const [challenge, setChallenge] = useState(0)
  const [outcome, setOutcome] = useState<string | null>(null)
  const { action, busy, error } = useAction()
  const title = t(setup ? 'auth.setup' : 'auth.signup')

  if (config.data !== undefined && outcome === null && setup !== Boolean(config.data.bootstrap_required)) {
    return <Navigate to={setup ? '/signup' : '/setup'} replace />
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    if (proof === null) return
    const invitation = field(form, 'invite').trim()
    void action(async () => {
      const result = await api.POST('/v1/auth/register', {
        body: {
          username: field(form, 'username').trim(),
          email: email.trim(),
          password: field(form, 'password'),
          ...(invitation === '' ? {} : { invite_code: invitation }),
          slider: proof,
        },
      })
      setProof(null)
      setChallenge((value) => value + 1)
      if (result.data === undefined) throw result.error
      setOutcome(result.data.status)
      if (setup) await query.invalidateQueries({ queryKey: authConfig.queryKey })
    })
  }

  return (
    <AuthCard title={title}>
      {config.isPending && <p role="status">{t('loading')}</p>}
      {config.isError && <FormError message={describeError(config.error, t)} />}
      {outcome !== null ? (
        <p role="status" className={styles.note}>{t(`auth.registration.${outcome}`)}</p>
      ) : config.data?.registration_mode === 'closed' ? (
        <p className={styles.note}>{t('auth.registration.closed')}</p>
      ) : config.data !== undefined && (
        <form className={styles.form} onSubmit={submit}>
          <Field label={t('auth.username')} name="username" autoComplete="username" minLength={3} maxLength={32} required />
          <Field label={t('auth.email')} name="email" type="email" autoComplete="email" value={email}
            onChange={(event) => { setEmail(event.target.value); setProof(null) }} required />
          <Field label={t('auth.password')} name="password" type="password" autoComplete="new-password" minLength={12} required />
          <p className={styles.note}>{t('auth.passwordHint')}</p>
          {config.data.registration_mode === 'invite' && (
            <Field label={t('auth.invite')} name="invite" autoComplete="off" required />
          )}
          <Slider key={challenge} email={email} mailEnabled={config.data.mail_enabled} onProof={setProof} />
          <FormError message={error} />
          <button className={styles.primary} disabled={busy || proof === null}>{title}</button>
        </form>
      )}
      <Link to="/login">{t('auth.login')}</Link>
    </AuthCard>
  )
}

export function SetupPage() { return <Registration setup /> }
export function SignupPage() { return <Registration setup={false} /> }

export function LoginPage() {
  const { t } = useTranslation()
  const config = useQuery(authConfig)
  const session = useQuery(browserSession)
  const query = useQueryClient()
  const navigate = useNavigate()
  const [pending, setPending] = useState(false)
  const [recovery, setRecovery] = useState(false)
  const [login, setLogin] = useState('')
  const [fallbackEmail, setFallbackEmail] = useState('')
  const [needSlider, setNeedSlider] = useState(false)
  const [proof, setProof] = useState<SliderProof | null>(null)
  const [challenge, setChallenge] = useState(0)
  const { action, busy, error, setError } = useAction()
  const factor = pending || session.data?.pending === true

  if (config.data?.bootstrap_required === true && !factor) {
    return <Navigate to="/setup" replace />
  }
  if (session.data !== undefined && session.data !== null && !session.data.pending && !factor) {
    return <Navigate to="/" replace />
  }

  async function complete(result: { csrf_token: string; mfa_required: boolean }) {
    setCsrf(result.csrf_token)
    if (result.mfa_required) {
      setPending(true)
      setNeedSlider(false)
      return
    }
    await query.invalidateQueries({ queryKey: browserSession.queryKey })
    await navigate({ to: '/', replace: true })
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void action(async () => {
      await query.cancelQueries({ queryKey: browserSession.queryKey })
      if (factor) {
        const value = field(form, 'factor').trim()
        const result = await api.POST('/v1/auth/mfa', {
          body: recovery ? { recovery_code: value } : { code: value },
        })
        if (result.data === undefined) throw result.error
        await complete({ csrf_token: result.data.csrf_token, mfa_required: false })
        return
      }
      const result = await api.POST('/v1/auth/login', {
        body: { login: login.trim(), password: field(form, 'password'), ...(proof === null ? {} : { slider: proof }) },
      })
      if (result.data !== undefined) {
        await complete(result.data)
        return
      }
      const code = errorCode(result.error)
      if (code === 'slider_required' || code === 'slider_failed' || needSlider) {
        setProof(null)
        setNeedSlider(true)
        setChallenge((value) => value + 1)
      }
      const retryAfter = Number(result.response.headers.get('Retry-After'))
      if (code === 'locked' && retryAfter > 0) {
        setError(t('auth.locked', { seconds: retryAfter }))
        return
      }
      throw result.error
    })
  }

  const passkey = config.data?.mfa_methods.includes('passkey') === true && passkeysSupported()
  return (
    <AuthCard title={t(factor ? 'auth.verifyIdentity' : 'auth.login')}>
      <form className={styles.form} onSubmit={submit}>
        {factor ? (
          <>
            <Field key={String(recovery)} label={t(recovery ? 'auth.recoveryCode' : 'auth.totp')}
              name="factor" autoComplete="one-time-code" inputMode={recovery ? 'text' : 'numeric'} required autoFocus />
            <button type="button" className={styles.secondary} onClick={() => setRecovery(!recovery)}>
              {t(recovery ? 'auth.useTotp' : 'auth.useRecovery')}
            </button>
          </>
        ) : (
          <>
            <Field label={t('auth.loginName')} name="login" autoComplete="username" value={login}
              onChange={(event) => { setLogin(event.target.value); setProof(null) }} required />
            <Field label={t('auth.password')} name="password" type="password" autoComplete="current-password" required />
            {needSlider && (
              <>
                {config.data?.mail_enabled && !login.includes('@') && (
                  <Field label={t('auth.email')} value={fallbackEmail} type="email"
                    onChange={(event) => { setFallbackEmail(event.target.value); setProof(null) }} />
                )}
                <Slider key={challenge} onProof={setProof} email={login.includes('@') ? login : fallbackEmail}
                  mailEnabled={config.data?.mail_enabled ?? false} />
              </>
            )}
          </>
        )}
        <FormError message={error} />
        <button className={styles.primary} disabled={busy || (!factor && needSlider && proof === null)}>
          {t(factor ? 'auth.confirm' : 'auth.login')}
        </button>
      </form>
      {passkey && (
        <button type="button" className={styles.secondary} disabled={busy}
          onClick={() => { void action(async () => {
            await query.cancelQueries({ queryKey: browserSession.queryKey })
            await complete(await passkeyLogin())
          }) }}>
          {t('auth.passkey')}
        </button>
      )}
      {!factor && (
        <div className={styles.actions}>
          <Link to="/signup">{t('auth.signup')}</Link>
          <Link to="/password-reset">{t('auth.forgot')}</Link>
        </div>
      )}
    </AuthCard>
  )
}

function useFragmentToken(): string {
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get('token') ?? '')
  useEffect(() => {
    if (token !== '') {
      const { pathname, search } = window.location
      window.history.replaceState(window.history.state, '', pathname + search)
    }
  }, [token])
  return token
}

export function VerifyPage() {
  const { t } = useTranslation()
  const token = useFragmentToken()
  const [done, setDone] = useState(false)
  const { action, busy, error } = useAction()
  return (
    <AuthCard title={t('auth.verifyEmail')}>
      {done ? <p role="status">{t('auth.emailVerified')}</p> : (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          const value = token || field(new FormData(event.currentTarget), 'token')
          void action(async () => {
            const result = await api.POST('/v1/auth/verify-email', { body: { token: value } })
            if (!result.response.ok) throw result.error
            setDone(true)
          })
        }}>
          {token === '' && <Field label={t('auth.verificationToken')} name="token" required />}
          <FormError message={error} />
          <button className={styles.primary} disabled={busy}>{t('auth.confirm')}</button>
        </form>
      )}
      <Link to="/login">{t('auth.login')}</Link>
    </AuthCard>
  )
}

export function ResetPage() {
  const { t } = useTranslation()
  const token = useFragmentToken()
  const config = useQuery(authConfig)
  const [email, setEmail] = useState('')
  const [slider, setSlider] = useState<SliderProof | null>(null)
  const [challenge, setChallenge] = useState(0)
  const [done, setDone] = useState(false)
  const { action, busy, error } = useAction()
  const confirm = token !== ''

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void action(async () => {
      if (confirm) {
        const code = field(form, 'code').trim()
        const result = await api.POST('/v1/auth/password-reset/confirm', {
          body: { token, password: field(form, 'password'), ...(code === '' ? {} : { code }) },
        })
        if (!result.response.ok) throw result.error
      } else {
        if (slider === null) return
        const result = await api.POST('/v1/auth/password-reset', { body: { email: email.trim(), slider } })
        setSlider(null)
        setChallenge((value) => value + 1)
        if (!result.response.ok) throw result.error
      }
      setDone(true)
    })
  }
  return (
    <AuthCard title={t(confirm ? 'auth.resetPassword' : 'auth.forgot')}>
      {done ? (
        <p role="status">{t(confirm ? 'auth.passwordReset' : 'auth.resetSent')}</p>
      ) : (
        <form className={styles.form} onSubmit={submit}>
          {confirm ? (
            <>
              <Field label={t('auth.password')} name="password" type="password" autoComplete="new-password" minLength={12} required />
              <Field label={t('auth.optionalFactor')} name="code" autoComplete="one-time-code" />
            </>
          ) : (
            <>
              <Field label={t('auth.email')} type="email" autoComplete="email" value={email}
                onChange={(event) => { setEmail(event.target.value); setSlider(null) }} required />
              <Slider key={challenge} email={email} mailEnabled={config.data?.mail_enabled ?? false} onProof={setSlider} />
            </>
          )}
          <FormError message={error} />
          <button className={styles.primary} disabled={busy || (!confirm && slider === null)}>
            {t(confirm ? 'auth.confirm' : 'auth.sendReset')}
          </button>
        </form>
      )}
      <Link to="/login">{t('auth.login')}</Link>
    </AuthCard>
  )
}
