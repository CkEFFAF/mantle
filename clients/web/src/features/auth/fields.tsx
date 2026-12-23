import { Link } from '@tanstack/react-router'
import { Eye, EyeOff } from 'lucide-react'
import { useId, useState } from 'react'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Appearance } from '../../ui/theme'
import { Brand } from '../../ui/brand'
import styles from './auth.module.css'

export function AuthCard({ title, children, tabs }: { title: string; children: ReactNode; tabs?: boolean }) {
  const { t } = useTranslation()
  return (
    <div className={styles.screen} data-auth-screen>
      <section className={styles.card} aria-labelledby="auth-title">
        <header className={styles.header}>
          <Link to="/"><Brand /></Link><Appearance />
          <p>{t('start.subtitle')}</p>
        </header>
        {tabs && <nav className={styles.tabs}>
          <Link to="/login">{t('auth.login')}</Link>
          <Link to="/signup">{t('auth.signup')}</Link>
        </nav>}
        <h1 id="auth-title" className={tabs ? styles.srOnly : styles.title}>{title}</h1>
        {children}
      </section>
    </div>
  )
}

export function Field({ label, ...props }: ComponentProps<'input'> & { label: string }) {
  const { t } = useTranslation()
  const [visible, setVisible] = useState(false)
  const id = useId()
  if (props.type !== 'password') return <label className={styles.field}>{label}<input {...props} /></label>
  return <div className={styles.field}>
    <label htmlFor={id}>{label}</label>
    <div className={styles.secret}>
      <input {...props} id={id} type={visible ? 'text' : 'password'} />
      <button type="button" aria-label={t(visible ? 'start.hide' : 'start.show')} aria-controls={id}
        onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={18} /> : <Eye size={18} />}</button>
    </div>
  </div>
}

export function FormError({ message }: { message: string | null }) {
  return message === null ? null : <p role="alert" className={styles.error}>{message}</p>
}
