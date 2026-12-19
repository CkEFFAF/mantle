import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { describeError } from '../api/errors'
import styles from './workspace.module.css'

export function Section({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return <section className={styles.section}>
    {actions ? <div className={styles.heading}><h2>{title}</h2>{actions}</div> : <h2>{title}</h2>}
    {children}
  </section>
}

export function Input({ label, ...input }: ComponentProps<'input'> & { label: string }) {
  return <label className={styles.field}>{label}<input {...input} /></label>
}

// Loading placeholder: shimmering lines that fade in after a short delay (fast loads never flash).
// The status text stays for assistive technology.
export function Loading({ lines = 3, compact = false }: { lines?: number; compact?: boolean }) {
  const { t } = useTranslation()
  return <div className={styles.skeleton} data-compact={compact || undefined} role="status">
    <span className={styles.srOnly}>{t('loading')}</span>
    {Array.from({ length: lines }, (_, index) => <i key={index} aria-hidden="true" />)}
  </div>
}

export function QueryStatus({ isPending, isError, error }: { isPending: boolean; isError: boolean; error: unknown }) {
  const { t } = useTranslation()
  if (isPending) return <Loading />
  if (isError) return <p className={styles.error} role="alert">{describeError(error, t)}</p>
  return null
}

export function ActionError({ error }: { error: string | null }) {
  return error === null ? null : <p className={styles.error} role="alert">{error}</p>
}

export function SecretNotice({ values, onDismiss }: { values: string[]; onDismiss: () => void }) {
  const { t } = useTranslation()
  return (
    <div className={styles.secret}>
      <p role="status">{t('workspace.oneTime')}</p>
      <ul className={styles.codes}>{values.map((value) => <li key={value}><code>{value}</code></li>)}</ul>
      <div className={styles.actions}>
        <button type="button" className={styles.button} onClick={onDismiss}>{t('workspace.done')}</button>
      </div>
    </div>
  )
}

export function formatTime(value: string | null, locale: string, timeZone?: string): string {
  return value === null ? '—' : new Intl.DateTimeFormat(locale, {
    dateStyle: 'medium', timeStyle: 'short', timeZone,
  }).format(new Date(value))
}
