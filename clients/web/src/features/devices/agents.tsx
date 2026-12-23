import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import { useStepUp } from '../auth/step-up'
import { workspaceFeatures } from '../auth/features'
import { useAction } from '../../ui/use-action'
import { useMobile } from '../../ui/mobile'
import { panelKey } from '../../panels/api'
import { partHash, uploadFile } from '../../panels/library-upload'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { ActionError, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useViewer, viewerKey } from '../auth/viewer'

export const agentInventoryQuery = (user: string, deviceId: string) => queryOptions({
  queryKey: [...viewerKey(user), 'devices', deviceId, 'agents'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/agents', {
    params: { path: { device_id: deviceId } }, signal,
  })),
  refetchInterval: 30_000,
})

export function AgentInventory({ deviceId, detailed = false }: { deviceId: string; detailed?: boolean }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const features = useQuery(workspaceFeatures)
  const mobile = useMobile()
  const agents = useQuery(agentInventoryQuery(profile.user_id, deviceId))
  const zh = i18n.language.startsWith('zh')
  const items = agents.data?.items ?? []
  const sessions = agents.data?.sessions ?? []
  const available = items.filter(agent => agent.available && agent.auth_status !== 'needs_login').length
  return <Section title={detailed ? (zh ? '设备检测' : 'Inventory') + (items.length ? ' · ' + available + ' / ' + items.length : '')
    : t('devices.agentInventory.title')} actions={detailed &&
      <button className={styles.button} disabled={agents.isFetching} onClick={() => void agents.refetch()}>
        {zh ? '刷新' : 'Refresh'}</button>}>
    <QueryStatus {...agents} />
    {agents.isSuccess && items.length === 0 && <p className={styles.meta}>{t('devices.agentInventory.noData')}</p>}
    {detailed && !!items.length ? <div data-inventory><table>
      <thead><tr>{(zh ? ['代理', '接入方式', '状态', '上次检测'] : ['Agent', 'Protocol', 'Status', 'Detected']).map(label =>
        <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{items.map(agent => <tr key={agent.id}>
        <td><strong>{agent.adapter}</strong> {agent.version}</td><td>{agent.tier.toUpperCase()}</td>
        <td className={agent.available && agent.auth_status !== 'needs_login' ? styles.status : styles.meta}>
          {agent.available && agent.auth_status === 'needs_login' ? zh ? '需登录' : 'Sign-in needed'
            : t(agent.available ? 'devices.agentInventory.available' : 'devices.agentInventory.missing')}
        </td><td>{formatTime(agent.detected_at, i18n.language)}</td>
      </tr>)}</tbody>
    </table></div> : <ul className={styles.list}>{items.map(agent => <li key={agent.id} className={styles.row}>
      <span><strong>{agent.adapter}</strong> · {agent.tier.toUpperCase()} {agent.version}</span>
      <span className={agent.available ? styles.status : styles.meta}>
        {t(agent.available ? 'devices.agentInventory.available' : 'devices.agentInventory.missing')}
      </span>
    </li>)}</ul>}
    {!!sessions.length && <>
      <h3>{t('devices.agentInventory.sessions')}</h3>
      <p className={styles.meta}>{t('devices.agentInventory.usage')}</p>
      <ul className={styles.list}>{sessions.map(run => <li key={run.id}>
        <div className={styles.row}>
          <strong>{items.find(item => item.id === run.install_id)?.adapter} · {run.status}</strong>
          <span className={styles.meta}>{formatTime(run.started_at, i18n.language)}</span>
        </div>
        {(typeof run.usage.input_tokens === 'number' || typeof run.usage.output_tokens === 'number') &&
          <div>{t('devices.agentInventory.tokens', { input: run.usage.input_tokens ?? '—', output: run.usage.output_tokens ?? '—' })}</div>}
        {typeof run.workspace.branch === 'string' && <code className={styles.meta}>{run.workspace.branch}</code>}
        {features.data?.layouts && !mobile && run.status === 'done' && run.workspace.patch === run.id.replaceAll('-', '') + '.patch'
          && typeof run.workspace.patch_sha256 === 'string' && /^[0-9a-f]{64}$/.test(run.workspace.patch_sha256) &&
          <SavePatch device={deviceId} session={run.id} digest={run.workspace.patch_sha256} />}
      </li>)}</ul>
    </>}
  </Section>
}

function SavePatch({ device, session, digest }: { device: string; session: string; digest: string }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const query = useQueryClient()
  const confirm = useStepUp()
  const { busy, action, error } = useAction()
  const [saved, setSaved] = useState<string>()
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])
  const save = () => action(async () => {
    const controller = new AbortController()
    pending.current = controller
    const scope = 'user:' + user
    const bytes = await confirm(async headers => responseData(await api.POST('/v1/devices/{device_id}/agents/sessions/{session_id}/patch', {
      headers, params: { path: { device_id: device, session_id: session } },
      parseAs: 'arrayBuffer', signal: controller.signal,
    })))
    if (await partHash(bytes) !== digest) throw { error: { code: 'upload_changed' } }
    controller.signal.throwIfAborted()
    const file = new File([bytes], 'mantle-' + session.replaceAll('-', '') + '.patch', { type: 'application/octet-stream' })
    const item = await uploadFile(file, scope, null, null, controller.signal, () => {}, digest)
    setSaved(item.id)
    pending.current = null
    await query.invalidateQueries({ queryKey: [...panelKey(user, scope), 'library'] })
  })
  return <div>
    <p className={styles.meta}>{t('devices.patch.note')}</p>
    {saved ? <Link to="/library" search={{ focus: saved }}>{t('devices.patch.open')}</Link>
      : <button className={styles.button} type="button" disabled={busy} onClick={() => { void save() }}>
        {t(busy ? 'devices.patch.saving' : 'devices.patch.save')}
      </button>}
    <ActionError error={error} />
  </div>
}
