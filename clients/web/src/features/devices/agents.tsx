import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useViewer, viewerKey } from '../auth/viewer'

export function AgentInventory({ deviceId }: { deviceId: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const agents = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', deviceId, 'agents'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/agents', {
      params: { path: { device_id: deviceId } }, signal,
    })),
    refetchInterval: 30_000,
  })
  const items = agents.data?.items ?? []
  const sessions = agents.data?.sessions ?? []
  return <Section title={t('devices.agentInventory.title')}>
    <QueryStatus {...agents} />
    {agents.isSuccess && items.length === 0 && <p className={styles.meta}>{t('devices.agentInventory.noData')}</p>}
    <ul className={styles.list}>{items.map(agent => <li key={agent.id} className={styles.row}>
      <span><strong>{agent.adapter}</strong> · {agent.tier.toUpperCase()} {agent.version}</span>
      <span className={agent.available ? styles.status : styles.meta}>
        {t(agent.available ? 'devices.agentInventory.available' : 'devices.agentInventory.missing')}
      </span>
    </li>)}</ul>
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
      </li>)}</ul>
    </>}
  </Section>
}
