import * as Dialog from '@radix-ui/react-dialog'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'

type DeviceLink = components['schemas']['LinkView']
type Invitation = components['schemas']['RelayInvitation']

function Token({ invitation }: { invitation: Invitation }) {
  const { t, i18n } = useTranslation()
  const [visible, setVisible] = useState(false)
  return <div className={styles.secret}>
    <strong>{t('devices.network.oneTime')}</strong>
    {visible && <code>{invitation.token}</code>}
    <div className={styles.actions}>
      <button className={styles.button} type="button" aria-pressed={visible} onClick={() => setVisible(!visible)}>
        {t(visible ? 'devices.network.hide' : 'devices.network.reveal')}
      </button>
      <span className={styles.meta}>{t('workspace.expires', { time: formatTime(invitation.expires_at, i18n.language) })}</span>
    </div>
  </div>
}

function Pair({ link, reload }: { link: DeviceLink, reload: () => void }) {
  const { t } = useTranslation()
  const confirm = useStepUp()
  const { action, busy, error } = useAction()
  const [issued, setIssued] = useState<Invitation | null>(null)
  useEffect(() => {
    if (!issued) return
    const expiry = window.setTimeout(() => setIssued(null), Math.max(0, Date.parse(issued.expires_at) - Date.now()))
    return () => window.clearTimeout(expiry)
  }, [issued])
  if (issued) return <>
    <p>{t('devices.network.onTarget')}</p>
    <code className={styles.secret}>{`mantle device enroll --server "${issued.server}" --via ${link.from_device} --via-port ${issued.port}`}</code>
    <p className={styles.meta}>{t('devices.network.paste')}</p>
    <Token invitation={issued} />
    <div className={styles.actions}>
      <button type="button" className={styles.primary} onClick={reload}>{t('devices.network.check')}</button>
      <Dialog.Close type="button" className={styles.button}>{t('workspace.done')}</Dialog.Close>
    </div>
  </>
  return <>
    <p>{t('devices.network.prepare')}</p>
    <code className={styles.secret}>{`mantle device relay prepare ${link.alias} --link ${link.id}`}</code>
    <p className={styles.meta}>{t('devices.network.prepareHint')}</p>
    <ActionError error={error} />
    <div className={styles.actions}>
      <button type="button" className={styles.primary} disabled={busy} onClick={() => {
        void action(async () => {
          const invite = await confirm(async () => responseData(await api.POST('/v1/devices/{device_id}/links/{link_id}/enrollment', {
            params: { path: { device_id: link.from_device, link_id: link.id } },
          })), true)
          setIssued(invite)
        })
      }}>{t('devices.network.openEnrollment')}</button>
      <Dialog.Close type="button" disabled={busy} className={styles.button}>{t('workspace.cancel')}</Dialog.Close>
    </div>
  </>
}

export function RelayEnrollment({ link, source, reload }: { link: DeviceLink, source: string, reload: () => void }) {
  const { t } = useTranslation()
  return <Dialog.Root>
    <Dialog.Trigger type="button" className={link.to_device ? styles.button : styles.primary}>
      {t(link.to_device ? 'devices.network.allow' : 'devices.network.enroll')}
    </Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className={styles.overlay} />
      <Dialog.Content className={styles.section + ' ' + styles.dialog}>
        <Dialog.Title>{t(link.to_device ? 'devices.network.bind' : 'devices.network.enroll')}</Dialog.Title>
        <Dialog.Description className={styles.meta}>{source} → {link.alias}</Dialog.Description>
        {link.to_device ? <>
          <p>{t('devices.network.bindHint')}</p>
          <code className={styles.secret}>{`mantle device relay allow ${link.alias} --target ${link.to_device} --port 16443`}</code>
          <Dialog.Close type="button" className={styles.primary}>{t('workspace.done')}</Dialog.Close>
        </> : <Pair link={link} reload={reload} />}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
