import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useViewer, viewerKey } from '../auth/viewer'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'

export function GuestJob({ deviceId }: { deviceId: string }) {
  const { t } = useTranslation()
  const query = useQueryClient()
  const { profile } = useViewer()
  const [text, setText] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [result, setResult] = useState<components['schemas']['GuestResult'] | null>(null)
  const [stopped, setStopped] = useState(false)
  const pending = useRef<AbortController | null>(null)
  const { busy, error, action } = useAction()
  const bytes = new TextEncoder().encode(text).byteLength
  useEffect(() => () => pending.current?.abort(), [])
  return <Section title={t('devices.guest.title')}>
    <p className={styles.meta}>{t('devices.guest.note')}</p>
    <form className={styles.form} onSubmit={event => {
      event.preventDefault()
      if (!confirmed || bytes > 16384) return
      const timeout = Number(new FormData(event.currentTarget).get('seconds'))
      void action(async () => {
        const controller = new AbortController()
        pending.current = controller
        setResult(null)
        setConfirmed(false)
        setStopped(false)
        try {
          const answer = responseData(await api.POST('/v1/devices/{device_id}/guest-jobs', {
            params: { path: { device_id: deviceId } },
            body: { input: text, timeout_s: timeout, confirmed: true },
            signal: controller.signal,
          }))
          if (!controller.signal.aborted) setResult(answer)
        } catch (reason) {
          if (!controller.signal.aborted) throw reason
          setStopped(true)
        } finally {
          pending.current = null
          void query.invalidateQueries({ queryKey: [...viewerKey(profile.user_id), 'guest-jobs', deviceId] })
        }
      })
    }}>
      <label>{t('devices.guest.input')}
        <textarea rows={4} value={text} disabled={busy} maxLength={16384} onChange={event => {
          setText(event.target.value)
          setConfirmed(false)
        }} />
      </label>
      <small aria-live="polite" className={styles.meta}>{bytes} / 16384 B</small>
      <Input type="number" name="seconds" label={t('devices.guest.limit')} min={1} max={300} defaultValue={60} required disabled={busy} />
      <label>
        <input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} />
        {t('devices.guest.consent')}
      </label>
      <div className={styles.actions}>
        <button className={styles.primary} disabled={busy || !confirmed || bytes > 16384} type="submit">
          {busy ? t('devices.work.running') : t('devices.guest.run')}
        </button>
        {busy && <button type="button" className={styles.button} onClick={() => pending.current?.abort()}>{t('devices.guest.stop')}</button>}
      </div>
    </form>
    <ActionError error={error} />
    {stopped && <p role="status">{t('devices.guest.stopped')}</p>}
    {result && <div role="status">
      <p>{t('devices.work.exitCode', { code: String(result.exit_code) })}</p>
      <pre className={styles.data}>{result.output}</pre>
    </div>}
  </Section>
}

export function GuestActivity({ deviceId }: { deviceId: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const [open, setOpen] = useState(false)
  const activity = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'guest-jobs', deviceId],
    enabled: open,
    refetchInterval: open ? 10000 : false,
    retry: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/guest-jobs', {
      params: { path: { device_id: deviceId } }, signal,
    })),
  })
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{t('devices.guest.history')}</summary>
    {open && <>
      <QueryStatus {...activity} />
      {activity.data?.length === 0 && <p className={styles.meta}>{t('devices.guest.noHistory')}</p>}
      {activity.data?.map(row => <div key={row.job_id + row.stage} className={styles.row}>
        <span>{t(`devices.guest.stage.${row.stage}`)} · <code title={row.job_id}>{row.job_id.slice(-8)}</code></span>
        <small className={styles.meta}>{t('devices.recipient')} · {row.grantee_id} · {formatTime(row.ts, i18n.language)}</small>
      </div>)}
    </>}
  </details>
}
