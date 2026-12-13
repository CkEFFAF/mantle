import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { tabs } from '../layouts/tree'
import { botsQuery, m2Key } from '../workbench/queries'
import type { Work } from './button'
import styles from './continuity.module.css'

type Destination = components['schemas']['Destination']
type Ref = components['schemas']['Reference']

export default function HandoffForm({ source, scope, tree, selection, close }: Work & { selection: string; close: () => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const user = useViewer().profile.user_id
  const action = useAction()
  const [result, setResult] = useState<Destination>()
  const [revoked, revoke] = useState(false)
  const [copied, mark] = useState(false)
  const [key, setKey] = useState(() => uuidv7())
  const [device, setDevice] = useState(false)
  const [target, setTarget] = useState('')
  const [summary, describe] = useState('')
  const [next, plan] = useState('')
  const [excerpt, quote] = useState(selection)
  const bots = useQuery(botsQuery(user))
  const devices = useQuery({
    queryKey: [...m2Key(user), 'handoff-devices'], enabled: device, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices', { params: { query: { limit: 100 } }, signal }))
      .items.filter((item) => !('shared_by' in item) && !item.revoked_at),
  })
  const refs: Ref[] = source ? [{ kind: source.kind, id: source.id }] : []
  for (const tab of tabs(tree ?? null)) {
    const [kind, id] = tab.split(':')
    if (!id) continue
    const refKind = kind === 'chat' ? 'conversation' : kind === 'documents' || kind === 'records' ? 'record' : null
    if (refKind && !refs.some((ref) => ref.kind === refKind && ref.id === id)) refs.push({ kind: refKind, id })
  }
  if (excerpt.trim()) refs.push({ kind: 'selection', text: excerpt.trim() })
  const options = device ? devices.data : bots.data
  async function send() {
    const response = responseData(await api.POST('/v1/handoffs', {
      headers: { 'Idempotency-Key': key },
      body: {
        summary: summary.trim(), next_step: next.trim() || undefined, refs,
        ...(device ? { to_device: target, layout: tree ? { scope_id: scope, tree } : undefined } : { to_bot: target }),
      },
    }))
    setResult(response)
    if (response.task_id) await client.invalidateQueries({ queryKey: [...m2Key(user), 'tasks'] })
  }
  const link = result?.link
  const url = link ? new URL(link, location.origin).href : ''
  return <Dialog.Root open onOpenChange={(value) => { if (!value && !action.busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={[shared.dialog, shared.section, styles.modal].join(' ')}>
        <Dialog.Title>{t('continuity.handoff')}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{t(device ? 'continuity.deviceHint' : 'continuity.help')}</Dialog.Description>
        {!result ? <form className={shared.form} onChange={() => setKey(uuidv7())}
          onSubmit={(event) => { event.preventDefault(); void action.action(send) }}>
          {source && <strong>{t('continuity.' + source.kind)} · {source.name}</strong>}
          {tree && <small>{t('continuity.panelCount', { count: tabs(tree).length })} · {refs.filter((r) => r.id).map((r) => t('continuity.' + r.kind) + ' ' + r.id?.slice(-6)).join(' · ')}</small>}
          <label>{t('continuity.target')}
            <select value={device ? 'device' : 'bot'} onChange={(e) => { setDevice(e.target.value === 'device'); setTarget('') }}>
              <option value="bot">{t('continuity.bot')}</option>
              <option value="device">{t('continuity.device')}</option>
            </select>
          </label>
          {device ? <QueryStatus {...devices} /> : <QueryStatus {...bots} />}
          <label>{t(device ? 'continuity.device' : 'continuity.bot')}
            <select required value={target} onChange={(e) => setTarget(e.target.value)}>
              <option value="">{t('continuity.destination')}</option>
              {options?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <label>{t('continuity.summary')}<textarea required maxLength={4000} rows={3} value={summary} onChange={(e) => describe(e.target.value)} /></label>
          <label>{t('continuity.next')}<textarea maxLength={4000} rows={2} value={next} onChange={(e) => plan(e.target.value)} /></label>
          <label>{t('continuity.selection')}<textarea maxLength={4000} rows={2} value={excerpt} onChange={(e) => quote(e.target.value)} /></label>
          <div className={shared.actions}>
            <button className={shared.primary} disabled={action.busy || !target || !summary.trim()}>{t(device ? 'continuity.link' : 'continuity.send')}</button>
            <Dialog.Close type="button" className={shared.button} disabled={action.busy}>{t('continuity.cancel')}</Dialog.Close>
          </div>
        </form> : <>
          {result.task_id && <>
            <p role="status">{t('continuity.sent')}</p>
            <Link to="/tasks" search={{ focus: result.task_id }} onClick={close}>{t('continuity.viewTask')}</Link>
          </>}
          {link && (revoked ? <p role="status">{t('continuity.revoked')}</p> : <>
            <a href={link} onClick={close}>{url}</a>
            <div className={shared.actions}>
              <button className={shared.primary} onClick={() => void action.action(async () => {
                await navigator.clipboard.writeText(url)
                mark(true)
              })}>{t(copied ? 'continuity.copied' : 'continuity.copy')}</button>
              <button className={shared.button} disabled={action.busy} onClick={() => void action.action(async () => {
                requireOk(await api.DELETE('/v1/handoffs/{handoff_id}', {
                  params: { path: { handoff_id: new URL(url).searchParams.get('handoff') ?? '' } },
                }))
                revoke(true)
              })}>{t('continuity.revoke')}</button>
            </div>
          </>)}
          <Dialog.Close className={shared.button}>{t('continuity.close')}</Dialog.Close>
        </>}
        <ActionError error={action.error} />
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
