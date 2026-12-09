import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { describeError } from '../../api/errors'
import type { components } from '../../api/schema'
import { Field, FormError } from './fields'
import styles from './auth.module.css'

type Challenge = components['schemas']['SliderChallenge']
type EmailChallenge = components['schemas']['EmailChallenge']
type Point = components['schemas']['PointerSample']
export type SliderProof = components['schemas']['VisualAttempt'] | components['schemas']['EmailAttempt']

function pngImage(png: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('Challenge image could not be loaded'))
    image.src = `data:image/png;base64,${png}`
  })
}

type Props = {
  email: string
  mailEnabled: boolean
  onProof: (proof: SliderProof | null) => void
}

export function Slider({ email, mailEnabled, onProof }: Props) {
  const { t } = useTranslation()
  const [challenge, setChallenge] = useState<Challenge | null>(null)
  const [emailChallenge, setEmailChallenge] = useState<{ email: string; challenge: EmailChallenge } | null>(null)
  const [x, setX] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(true)
  const [dimensions, setDimensions] = useState({ width: 320, height: 160 })
  const canvas = useRef<HTMLCanvasElement>(null)
  const images = useRef<{ id: string; background: HTMLImageElement; piece: HTMLImageElement }>(null)
  const requested = useRef(false)
  const started = useRef<number | null>(null)
  const trace = useRef<Point[]>([])

  const refresh = useCallback(async () => {
    setBusy(true)
    setError(null)
    setChallenge(null)
    setEmailChallenge(null)
    onProof(null)
    try {
      const result = await api.POST('/v1/auth/slider')
      if (result.data === undefined) {
        setError(describeError(result.error, t))
        return
      }
      const data = result.data
      const [background, piece] = await Promise.all([pngImage(data.background_png), pngImage(data.piece_png)])
      images.current = { id: data.id, background, piece }
      setDimensions({ width: background.naturalWidth, height: background.naturalHeight })
      setChallenge(data)
      setX(0)
      started.current = null
      trace.current = []
    } catch {
      setError(t('errors.generic'))
    } finally {
      setBusy(false)
    }
  }, [onProof, t])

  useEffect(() => {
    if (requested.current) return
    requested.current = true
    void refresh()
  }, [refresh])

  useEffect(() => {
    const source = images.current
    const context = canvas.current?.getContext('2d')
    if (source === null || context == null || challenge?.id !== source.id) return
    context.drawImage(source.background, 0, 0)
    context.drawImage(source.piece, x, challenge.y)
  }, [challenge, dimensions, x, emailChallenge])

  function begin(value: number) {
    started.current = performance.now()
    trace.current = [{ x: value, t_ms: 0 }]
    onProof(null)
  }

  function move(event: ChangeEvent<HTMLInputElement>) {
    const next = Number(event.target.value)
    setX(next)
    if (started.current === null) begin(x)
    const elapsed = performance.now() - (started.current ?? 0)
    const last = trace.current.at(-1)?.t_ms ?? 0
    if (elapsed > last && trace.current.length < 2048) {
      trace.current.push({ x: next, t_ms: elapsed })
    }
    if (challenge !== null && trace.current.length >= 8 && elapsed >= 300) {
      onProof({ challenge_id: challenge.id, x: next, trace: [...trace.current] })
    } else {
      onProof(null)
    }
  }

  async function requestEmail() {
    const recipient = email.trim()
    if (challenge === null || recipient === '') return
    setBusy(true)
    setError(null)
    onProof(null)
    try {
      const result = await api.POST('/v1/auth/slider/{challenge_id}/email-fallback', {
        params: { path: { challenge_id: challenge.id } },
        body: { email: recipient },
      })
      if (result.response.status === 429) {
        setError(t('auth.emailCodeLimit'))
        return
      }
      setChallenge(null)
      if (result.data === undefined) setError(describeError(result.error, t))
      else setEmailChallenge({ email: recipient, challenge: result.data })
    } catch {
      setChallenge(null)
      setError(t('errors.generic'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={styles.slider} aria-busy={busy}>
      {challenge !== null && emailChallenge === null && (
        <>
          <canvas ref={canvas} width={dimensions.width} height={dimensions.height} role="img" aria-label={t('auth.puzzle')} className={styles.board} />
          <input type="range" className={styles.range} aria-label={t('auth.puzzle')}
            min={0} max={Math.max(0, dimensions.width - challenge.width)} value={x}
            onPointerDown={() => begin(x)} onChange={move} disabled={busy} />
        </>
      )}
      {emailChallenge !== null && emailChallenge.email === email.trim() && (
        <Field label={t('auth.emailCode')} inputMode="numeric" autoComplete="one-time-code" maxLength={6}
          onChange={(event) => {
            const code = event.target.value.trim()
            const { id, proof } = emailChallenge.challenge
            onProof(/^\d{6}$/.test(code) ? { challenge_id: id, proof, code } : null)
          }} />
      )}
      {emailChallenge !== null && emailChallenge.email !== email.trim() && (
        <p className={styles.note} role="status">{t('auth.emailChanged')}</p>
      )}
      {busy && <p className={styles.note} role="status">{t('auth.loadingPuzzle')}</p>}
      <FormError message={error} />
      <div className={`${styles.actions} ${styles.sliderActions}`}>
        <button type="button" className={styles.secondary} disabled={busy} onClick={() => { void refresh() }}>
          {t('auth.newPuzzle')}
        </button>
        {mailEnabled && challenge !== null && emailChallenge === null && (
          <button type="button" className={styles.secondary} disabled={busy || email.trim() === ''} onClick={() => { void requestEmail() }}>
            {t('auth.useEmail')}
          </button>
        )}
      </div>
    </div>
  )
}
