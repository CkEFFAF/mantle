import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useMobile } from '../../ui/mobile'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useViewer, viewerKey } from '../auth/viewer'
import { size } from './file-size'
import ui from './transfers.module.css'

type Control = 'pause' | 'resume' | 'cancel'

export function DeviceTransfers({ deviceId }: { deviceId: string }) {
  const { profile } = useViewer()
  const { t, i18n } = useTranslation()
  const { action, busy, error } = useAction()
  const mobile = useMobile()
  const transfers = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'transfers'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/transfers', { signal })).items,
    refetchInterval: query => query.state.data?.some(x => x.status === 'running' || x.status === 'verifying') ? 2000 : 30000,
    retry: false,
  })
  const items = transfers.data?.filter(row => row.source_device === deviceId || row.dest_device === deviceId)
  const change = (transfer_id: string, operation: Control) => {
    void action(async () => {
      try {
        responseData(await api.POST('/v1/transfers/{transfer_id}/{action}', {
          params: { path: { transfer_id, action: operation } },
        }))
      } finally {
        await transfers.refetch()
      }
    })
  }

  return <Section title={t('devices.transfers.title')}>
    <QueryStatus {...transfers} />
    <ActionError error={error} />
    {!items?.length && transfers.isSuccess && <p className={styles.meta}>{t('devices.transfers.empty')}</p>}
    <ul className={styles.list}>{items?.map(row => {
      const active = row.status === 'running' || row.status === 'verifying'
      const uncertain = row.error_code === 'commit_uncertain'
      const controls: Control[] = []
      if (row.status === 'running' && !row.stale) controls.push('pause')
      if (row.stale || row.status === 'paused' || (row.status === 'failed' && !uncertain)) controls.push('resume')
      if (row.status === 'running' || row.status === 'paused' || row.status === 'failed') controls.push('cancel')
      const percent = row.size ? Math.floor(row.bytes_done * 100 / row.size) : row.status === 'done' ? 100 : 0
      return <li key={row.id} className={ui.item}>
        <div className={styles.row}>
          <strong className={ui.path}>{row.source_path} → {row.dest_path}</strong>
          <span className={active ? styles.status : styles.meta}>{t(`devices.transfers.${row.status}`)}</span>
        </div>
        <div className={ui.line}>
          <progress aria-label={row.dest_path} value={percent} max={100} />
          <span>{size(row.bytes_done, i18n.language)} / {row.size === null ? '—' : size(row.size, i18n.language)}</span>
        </div>
        <div className={styles.row}>
          <span className={styles.meta}>{t('devices.transfers.via')} · {formatTime(row.updated_at, i18n.language)}</span>
          {!mobile && <div className={styles.actions}>{controls.map(op => <button key={op} type="button" className={styles.button}
            disabled={busy} onClick={() => change(row.id, op)}>{t(`devices.transfers.${op}`)}</button>)}</div>}
        </div>
        {row.error_code && <span className={styles.meta}>{uncertain ? t('devices.transfers.uncertain') : row.error_code}</span>}
        {row.status === 'done' && <details className={styles.meta}><summary>{t('devices.transfers.verified')}</summary><code className={ui.path}>{row.content_hash}</code></details>}
      </li>
    })}</ul>
  </Section>
}
