import * as Dialog from '@radix-ui/react-dialog'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { AuthCard } from '../auth/fields'
import { useFragmentValue } from '../auth/fragment'
import { useStepUp } from '../auth/step-up'

type Issued = components['schemas']['EnrollmentTokenReply']
const platforms: Record<string, string> = { linux: 'Linux', macos: 'macOS', windows: 'Windows' }

function EnrollmentCommands({ commands }: { commands: Record<string, string> }) {
  const { t } = useTranslation()
  return (
    <div className={styles.secret}>
      <p>{t('devices.commandHint')}</p>
      <ul className={styles.list}>
        {Object.entries(commands).map(([platform, command]) => (
          <li key={platform}><strong>{platforms[platform] ?? platform}</strong><p><code>{command}</code></p></li>
        ))}
      </ul>
    </div>
  )
}

export function EnrollDialog() {
  const { t, i18n } = useTranslation()
  const confirm = useStepUp()
  const { action, busy, error, setError } = useAction()
  const [open, setOpen] = useState(false)
  const [issued, setIssued] = useState<Issued | null>(null)

  return (
    <Dialog.Root open={open} onOpenChange={(next) => {
      if (!next && busy) return
      setOpen(next)
      setError(null)
      if (!next) setIssued(null)
    }}>
      <Dialog.Trigger type="button" className={styles.primary}>{t('devices.enroll')}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className={styles.overlay} />
        <Dialog.Content className={styles.section + ' ' + styles.dialog}>
          <Dialog.Title>{t('devices.enroll')}</Dialog.Title>
          <Dialog.Description className={styles.meta}>{t('devices.enrollHint')}</Dialog.Description>
          {issued === null ? (
            <form className={styles.form} onSubmit={(event) => {
              event.preventDefault()
              const values = new FormData(event.currentTarget)
              const name = String(values.get('name')).trim()
              const labels = String(values.get('labels')).split(',').map((label) => label.trim()).filter(Boolean)
              const ttl_minutes = Number(values.get('ttl'))
              void action(async () => {
                const result = await confirm(async (headers) => responseData(await api.POST('/v1/devices/enrollment-tokens', {
                  headers, body: { name: name || null, labels, projects: [], ttl_minutes },
                })), true)
                setIssued(result)
              })
            }}>
              <Input name="name" label={t('devices.optionalName')} maxLength={100} />
              <Input name="labels" label={t('devices.labels')} maxLength={512} />
              <Input name="ttl" label={t('devices.tokenMinutes')} type="number" defaultValue={15} min={15} max={1440} required />
              <ActionError error={error} />
              <div className={styles.actions}>
                <button className={styles.primary} disabled={busy}>{t('devices.generateEnrollment')}</button>
                <Dialog.Close type="button" className={styles.button} disabled={busy}>{t('workspace.cancel')}</Dialog.Close>
              </div>
            </form>
          ) : (
            <>
              <p className={styles.meta}>{t('workspace.expires', { time: formatTime(issued.expires_at, i18n.language) })}</p>
              {issued.commands === null ? <ActionError error={t('security.secretUnavailable')} /> : <EnrollmentCommands commands={issued.commands} />}
              {issued.link && <div className={styles.secret}>
                <label className={styles.field}>{t('devices.enrollmentLink')}<input value={issued.link} readOnly /></label>
              </div>}
              <div className={styles.actions}><Dialog.Close type="button" className={styles.button}>{t('workspace.done')}</Dialog.Close></div>
            </>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export function EnrollmentLinkPage() {
  const { t } = useTranslation()
  const token = useFragmentValue('token')
  const valid = /^mtl_enroll_[A-Za-z0-9_-]{43}$/.test(token)
  const origin = window.location.origin
  const posix = "mantle device enroll --server '" + origin.replaceAll("'", "'\\''") + "' --token " + token
  const windows = "mantle device enroll --server '" + origin.replaceAll("'", "''") + "' --token " + token
  return (
    <AuthCard title={t('devices.enroll')}>
      {valid ? <EnrollmentCommands commands={{ linux: posix, macos: posix, windows }} /> : <ActionError error={t('devices.invalidEnrollment')} />}
      <Link to="/devices">{t('devices.title')}</Link>
    </AuthCard>
  )
}
