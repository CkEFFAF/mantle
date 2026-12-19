import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { m2Key } from '../workbench/queries'
import styles from './inbox.module.css'

export function Approval({ user, approval, disabled, done, refresh, extra, botName }: {
  extra?: ReactNode; botName?: string
  user: string; approval: components['schemas']['ApprovalReply']; disabled: boolean; done: () => void; refresh: () => void
}) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const verify = useStepUp()
  const query = useQueryClient()
  const state = useAction()
  const [confirming, confirm] = useState(false)
  const [remember, setRemember] = useState(false)
  const action = approval.action
  const category = typeof action?.class === 'string' ? action.class : ''
  const scope = typeof action?.scope === 'string' ? action.scope : ''
  const sources = approval.tainted_by ?? []
  const canSave = category && scope && !action?.multiple_scopes && !sources.length && action?.irreversible === false
  const save = Boolean(canSave && remember)
  const params = { path: { approval_id: approval.id } }
  function decide(decision: 'once' | 'deny') {
    void state.action(async () => {
      const result = !action
        ? await api.POST('/v1/approvals/{approval_id}/decide', { params, body: { decision } })
        : decision === 'deny'
          ? await api.POST('/v1/approvals/{approval_id}/deny', { params })
          : await verify((headers) => api.POST('/v1/approvals/{approval_id}/approve', {
            params, headers, body: { remember: save },
          }), save)
      if ([404, 409].includes(result.response.status)) refresh()
      responseData(result)
      void query.invalidateQueries({ queryKey: [...viewerKey(user), 'approvals'] })
      void query.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
      if (save) void query.invalidateQueries({ queryKey: [...m2Key(user), 'bots'] })
      if (approval.device_id) void query.invalidateQueries({ queryKey: [...viewerKey(user), 'devices', approval.device_id, 'folder-grants'] })
      done()
    })
  }
  return <>
    {approval.summary && <p className={styles.description} dir="auto">{approval.summary}</p>}
    <dl className={styles.details}>
      {approval.device_id && <><dt>{t('inbox.device')}</dt><dd>{approval.device_id}</dd></>}
      <dt>{t('inbox.bot')}</dt><dd>{botName ? <details><summary>{botName}</summary>{approval.bot_id}</details> : approval.bot_id}</dd>
      <dt>{t('inbox.operation')}</dt><dd><code dir="ltr">{typeof action?.operation === 'string' ? action.operation : approval.op}</code></dd>
      {scope && <><dt>{t('inbox.scope')}</dt><dd><code dir="ltr">{action?.multiple_scopes ? t('inbox.allScopes') : scope}</code></dd></>}
      {approval.device_id && <><dt>{t('inbox.path')}</dt><dd><code dir="ltr">{approval.path}</code></dd></>}
      {approval.estimate && <><dt>{t('inbox.estimate')}</dt><dd><code>{JSON.stringify(approval.estimate)}</code></dd></>}
      {approval.expires_at && <><dt>{t('inbox.expires')}</dt><dd><time dateTime={approval.expires_at}>
        {formatTime(approval.expires_at, i18n.language, profile.time_zone ?? undefined)}
      </time></dd></>}
      {!action && !!Object.keys(approval.detail).length && <>
        <dt>{t('inbox.details')}</dt><dd><code>{JSON.stringify(approval.detail, null, 2)}</code></dd>
      </>}
    </dl>
    {sources.length > 0 && <aside className={styles.warning}>
      <strong>{t('inbox.external')}</strong>
      <ul>{sources.map((source) => <li key={source}><code dir="ltr">{source}</code></li>)}</ul>
    </aside>}
    {action?.irreversible === true && <p className={styles.warning}>{t('inbox.irreversible')}</p>}
    {confirming && canSave && <label className={styles.remember}>
      <input type="checkbox" disabled={state.busy || disabled} checked={save} onChange={(event) => setRemember(event.target.checked)} />
      <span>{t(approval.device_id ? 'inbox.rememberDevice' : 'inbox.remember', { category, scope })}</span>
    </label>}
    <div className={shared.actions}>
      {confirming ? <>
        <button className={shared.primary} disabled={disabled || state.busy} onClick={() => decide('once')}>{t(save ? 'inbox.confirmRule' : 'inbox.confirm')}</button>
        <button className={shared.button} disabled={state.busy} onClick={() => { confirm(false); setRemember(false) }}>{t('inbox.cancel')}</button>
      </> : <>
        <button className={shared.button} disabled={disabled || state.busy} onClick={() => confirm(true)}>{t(action ? 'inbox.allow' : 'devices.work.decide.once')}</button>
        {extra}
        <button className={shared.danger} disabled={disabled || state.busy} onClick={() => decide('deny')}>{t('devices.work.decide.deny')}</button>
      </>}
    </div>
    <ActionError error={state.error} />
  </>
}
