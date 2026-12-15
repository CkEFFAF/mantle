import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { AuthCard } from '../auth/fields'
import { useFragmentValue } from '../auth/fragment'
import { browserSession } from '../auth/session'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { invitationAfterLogin } from './invite-navigation'

type Grant = components['schemas']['GrantReply']
type Invitation = components['schemas']['InvitationReply']

export function AcceptSharePage() {
  const { t } = useTranslation()
  const session = useQuery(browserSession)
  const query = useQueryClient()
  const fromLink = useFragmentValue('code')
  const [code, setCode] = useState(() => fromLink || invitationAfterLogin())
  const [grant, setGrant] = useState<Grant | null>(null)
  const { action, busy, error } = useAction()
  const account = session.data

  return (
    <AuthCard title={t('devices.acceptInvite')}>
      <QueryStatus {...session} />
      {account === null || account?.pending === true ? (
        <Link to="/login" onClick={() => invitationAfterLogin(code)}>{t('auth.login')}</Link>
      ) : account !== undefined && grant === null && (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          void action(async () => {
            const result = responseData(await api.POST('/v1/invitations/redeem', { body: { code: code.trim().toUpperCase() } }))
            setCode('')
            invitationAfterLogin('')
            setGrant(result)
            await query.invalidateQueries({ queryKey: [...viewerKey(account.id), 'devices'] })
          })
        }}>
          <Input name="code" label={t('auth.invite')} maxLength={10} minLength={10} required value={code}
            onChange={(event) => setCode(event.target.value)} autoComplete="off" />
          <ActionError error={error} />
          <button className={styles.primary} disabled={busy}>{t('devices.acceptInvite')}</button>
        </form>
      )}
      {grant && <p role="status">{t('devices.grantStatus.' + grant.status)}</p>}
      {grant?.status === 'active' ? (
        <Link to="/devices/$deviceId" params={{ deviceId: grant.device_id }}>{t('devices.openDevice')}</Link>
      ) : (
        <Link to="/devices" onClick={() => invitationAfterLogin('')}>{t('devices.title')}</Link>
      )}
    </AuthCard>
  )
}

export function DeviceSharing({ deviceId, revoked, guestJobs }: { deviceId: string; revoked: boolean; guestJobs: boolean }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const confirm = useStepUp()
  const { action, busy, error } = useAction()
  const [invitation, setInvitation] = useState<Invitation | null>(null)
  const grants = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', deviceId, 'grants'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/grants', {
      params: { path: { device_id: deviceId } }, signal,
    })),
    refetchInterval: 5_000,
    retry: false,
  })
  return (
    <Section title={t('devices.sharing')}>
      {!revoked && (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          const fields = new FormData(event.currentTarget)
          const selected = fields.get('permission')
          const permissions = selected === 'guest' && guestJobs ? { 'device.view': true, exec: true }
            : selected === 'use' || selected === 'full' ? selected : 'view'
          const ends = String(fields.get('ends'))
          void action(async () => {
            const result = await confirm(async (headers) => responseData(await api.POST('/v1/devices/{device_id}/invitations', {
              headers, params: { path: { device_id: deviceId } },
              body: {
                permissions,
                access_ends_at: ends === '' ? null : new Date(ends).toISOString(),
                code_ttl_hours: Number(fields.get('ttl')),
                max_uses: Number(fields.get('max')),
                requires_confirmation: fields.get('confirm') === 'on',
              },
            })))
            setInvitation(result)
          })
        }}>
          <div className={styles.columns}>
            <label>{t('devices.permission')}<select name="permission" defaultValue="view">
              <option value="view">{t('devices.permissionView')}</option>
              <option value="use">{t('devices.permissionUse')}</option>
              {guestJobs && <option value="guest">{t('devices.guest.share')}</option>}
              <option value="full">{t('devices.permissionFull')}</option>
            </select></label>
            <Input name="ends" label={t('devices.accessEnds')} type="datetime-local" />
            <Input name="ttl" label={t('devices.inviteHours')} type="number" defaultValue={24} min={1} max={168} required />
            <Input name="max" label={t('devices.inviteUses')} type="number" defaultValue={1} min={1} max={32} required />
          </div>
          <label className={styles.checkbox}><input type="checkbox" name="confirm" defaultChecked />{t('devices.ownerApproval')}</label>
          <div className={styles.actions}><button className={styles.primary} disabled={busy}>{t('devices.createInvite')}</button></div>
        </form>
      )}
      <ActionError error={error} />
      {invitation !== null && <div className={styles.secret}>
        <p role="status">{t('workspace.oneTime')} · {t('workspace.expires', { time: formatTime(invitation.expires_at, i18n.language) })}</p>
        {invitation.code === null ? <ActionError error={t('security.secretUnavailable')} /> : (
          <>
            <Input label={t('auth.invite')} value={invitation.code} readOnly onFocus={(event) => event.currentTarget.select()} />
            {invitation.link && <Input label={t('devices.invitationLink')} value={invitation.link} readOnly onFocus={(event) => event.currentTarget.select()} />}
          </>
        )}
        <div className={styles.actions}>
          <button type="button" className={styles.button} onClick={() => setInvitation(null)}>{t('workspace.done')}</button>
        </div>
      </div>}
      <h3>{t('devices.grants')}</h3>
      <QueryStatus {...grants} />
      {grants.data?.length === 0 && <p className={styles.meta}>{t('devices.noGrants')}</p>}
      <ul className={styles.list}>
        {grants.data?.map((grant) => <GrantEntry key={grant.id} grant={grant} onUpdated={async () => { await grants.refetch() }} />)}
      </ul>
    </Section>
  )
}

function GrantEntry({ grant, onUpdated }: { grant: Grant; onUpdated: () => Promise<void> }) {
  const { t, i18n } = useTranslation()
  const confirm = useStepUp()
  const { action, busy, error } = useAction()
  const [editing, setEditing] = useState(false)

  function decision(approve: boolean) {
    void action(async () => {
      requireOk(await api.POST('/v1/invitations/{invitation_id}/confirm', {
        params: { path: { invitation_id: grant.invitation_id } },
        body: { approve, grantee_id: grant.grantee_id },
      }))
      await onUpdated()
    })
  }

  return (
    <li>
      <div className={styles.row}>
        <div>
          <strong>{t('devices.grantStatus.' + grant.status)}</strong>
          <p className={styles.meta}>{t('devices.recipient')} · <code>{grant.grantee_id}</code></p>
          <p className={styles.meta}>{Object.keys(grant.permissions).join(', ')}
            {grant.ends_at && ' · ' + t('workspace.expires', { time: formatTime(grant.ends_at, i18n.language) })}</p>
        </div>
        <div className={styles.actions}>
          {grant.status === 'pending_confirmation' && <>
            <button type="button" className={styles.primary} disabled={busy} onClick={() => decision(true)}>{t('devices.approve')}</button>
            <button type="button" className={styles.button} disabled={busy} onClick={() => decision(false)}>{t('devices.reject')}</button>
          </>}
          {grant.status === 'active' && <>
            <button type="button" className={styles.button} disabled={busy} onClick={() => setEditing(!editing)}>
              {t(editing ? 'workspace.cancel' : 'devices.editGrant')}
            </button>
            <button type="button" className={styles.danger} disabled={busy} onClick={() => {
              void action(async () => {
                requireOk(await api.POST('/v1/grants/{grant_id}/revoke', { params: { path: { grant_id: grant.id } } }))
                setEditing(false)
                await onUpdated()
              })
            }}>{t('security.revoke')}</button>
          </>}
        </div>
      </div>
      {editing && grant.status === 'active' && (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault()
          const fields = new FormData(event.currentTarget)
          const ends = String(fields.get('ends'))
          void action(async () => {
            const parsed: unknown = JSON.parse(String(fields.get('permissions')))
            if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
              throw { error: { code: 'validation_failed' } }
            }
            const permissions = parsed as components['schemas']['InviteDevice']['permissions']
            if (typeof permissions === 'string') throw { error: { code: 'validation_failed' } }
            await confirm(async (headers) => requireOk(await api.PATCH('/v1/grants/{grant_id}', {
              headers, params: { path: { grant_id: grant.id } },
              body: {
                permissions,
                ends_at: ends === '' ? grant.ends_at : new Date(ends).toISOString(),
                grace_seconds: Number(fields.get('grace')),
              },
            })))
            setEditing(false)
            await onUpdated()
          })
        }}>
          <label>{t('devices.permissionsJson')}<textarea name="permissions" defaultValue={JSON.stringify(grant.permissions, null, 2)} rows={4} required /></label>
          <div className={styles.columns}>
            <Input name="ends" label={t('devices.newEnd')} type="datetime-local" />
            <Input name="grace" label={t('devices.grace')} type="number" min={0} max={3600} defaultValue={grant.grace_seconds} required />
          </div>
          <div className={styles.actions}><button className={styles.primary} disabled={busy}>{t('workspace.save')}</button></div>
        </form>
      )}
      <ActionError error={error} />
    </li>
  )
}
