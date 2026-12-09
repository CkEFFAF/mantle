import { Link } from '@tanstack/react-router'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { MantleMark } from '../../ui/mantle-mark'
import styles from './auth.module.css'

export function AuthCard({ title, mode, children }: {
  title: string
  mode?: 'login' | 'signup'
  children: ReactNode
}) {
  const { t } = useTranslation()
  return (
    <main className={styles.screen}>
      <section className={styles.card} aria-labelledby="auth-title">
        <header>
          <Link className={styles.brand} to="/" aria-label="Mantle">
            <MantleMark />
            <div>
              <span className={styles.wordmark}>Mantle</span>
              <p className={styles.note}>{t('auth.brandDescription')}</p>
            </div>
          </Link>
        </header>
        {mode && (
          <nav className={styles.tabs} aria-label={t('auth.accountNavigation')}>
            <Link to="/login" aria-current={mode === 'login' ? 'page' : undefined}>{t('auth.login')}</Link>
            <Link to="/signup" aria-current={mode === 'signup' ? 'page' : undefined}>{t('auth.signupTab')}</Link>
          </nav>
        )}
        <h1 id="auth-title" className={mode ? styles.hiddenTitle : styles.title}>{title}</h1>
        {children}
      </section>
    </main>
  )
}

export function Field({ label, ...props }: ComponentProps<'input'> & { label: string }) {
  return <label className={styles.field}>{label}<input {...props} /></label>
}

export function FormError({ message }: { message: string | null }) {
  return message === null ? null : <p role="alert" className={styles.error}>{message}</p>
}
