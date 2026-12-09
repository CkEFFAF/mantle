import type { ComponentProps, ReactNode } from 'react'
import styles from './auth.module.css'

export function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className={styles.screen}>
      <section className={styles.card} aria-labelledby="auth-title">
        <h1 id="auth-title" className={styles.title}>{title}</h1>
        {children}
      </section>
    </div>
  )
}

export function Field({ label, ...props }: ComponentProps<'input'> & { label: string }) {
  return <label className={styles.field}>{label}<input {...props} /></label>
}

export function FormError({ message }: { message: string | null }) {
  return message === null ? null : <p role="alert" className={styles.error}>{message}</p>
}
