import { useQuery, useQueryClient } from '@tanstack/react-query'
import { use, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { queryRefresher } from '../../realtime/query-refresher'
import { connectEvents } from '../../realtime/socket'
import { useMobile } from '../../ui/mobile'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { recheckSession } from '../auth/session'
import { workspaceFeatures } from '../auth/features'
import { useViewer, viewerKey } from '../auth/viewer'
import { TransferFeed } from './transfer-feed'
import { size } from './file-size'
import ui from './transfers.module.css'

type Control = 'pause' | 'resume' | 'cancel'

const transfersKey = (userId: string) => [...viewerKey(userId), 'transfers'] as const

function useTransferUpdates(userId: string) {
  const query = useQueryClient()
  const shared = use(TransferFeed)
  const [blocked, setBlocked] = useState(false)
  useEffect(() => {
    const key = transfersKey(userId)
    const updates = queryRefresher(query)
    function refresh() {
      setBlocked(false)
      void updates.request(key)
    }
    function revoke() {
      setBlocked(true)
      updates.forget(key)
      query.removeQueries({ queryKey: key, exact: true })
    }
    if (shared) {
      const unwatch = shared.subscribe({ refresh, revoke })
      return () => { unwatch(); updates.close() }
    }
    // Standalone device details have no workbench socket.
    const socket = connectEvents({
      refresh, revoke, event: refresh,
      reauthorize: () => recheckSession(query, userId),
      status() { /* HTTP polling stays active if the socket is offline. */ },
    })
    socket.setChannels(['transfers'])
    return () => {
      socket.close()
      updates.close()
    }
  }, [query, shared, userId])
  return blocked
}

class TransferAccessDenied extends Error {}

export function DeviceTransfers({ deviceId }: { deviceId: string }) {
  const { profile } = useViewer()
  const { t, i18n } = useTranslation()
  const { action, busy, error } = useAction()
  const mobile = useMobile()
  const features = useQuery(workspaceFeatures)
  const blocked = useTransferUpdates(profile.user_id)
  const query = useQueryClient()
  const transfers = useQuery({
    enabled: !blocked,
    queryKey: transfersKey(profile.user_id),
    queryFn: async ({ signal }) => {
      const result = features.data?.library_transfers
        ? await api.GET('/v1/transfers/queue/recent', { signal })
        : await api.GET('/v1/transfers', { signal })
      signal.throwIfAborted()
      if (result.response.status === 401 || result.response.status === 403) {
        // React Query otherwise preserves the previous successful rows after a failed refresh.
        query.setQueryData(transfersKey(profile.user_id), [])
        void recheckSession(query, profile.user_id)
        throw new TransferAccessDenied()
      }
      return responseData(result).items
    },
    refetchInterval: query => query.state.data?.some(x => x.status === 'running' || x.status === 'verifying') ? 2000 : 30000,
    retry: false,
  })
  if (blocked || transfers.error instanceof TransferAccessDenied) {
    return <Section title={t('devices.transfers.title')}>
      <button type="button" className={styles.button} onClick={() => window.location.reload()}>{t('workspace.reload')}</button>
    </Section>
  }
  const items = transfers.data?.filter(row => row.source_device === deviceId || row.dest_device === deviceId)
  const change = (transfer_id: string, operation: Control, library: boolean) => {
    void action(async () => {
      try {
        const params = { path: { transfer_id, action: operation } }
        if (library) responseData(await api.POST('/v1/transfers/from-library/{transfer_id}/{action}', { params }))
        else responseData(await api.POST('/v1/transfers/{transfer_id}/{action}', { params }))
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
          <strong className={ui.path}>{row.source_device === null && t('library.personal') + ' / '}<bdi>{row.source_path}</bdi> → <bdi>{row.dest_path}</bdi></strong>
          <span className={active ? styles.status : styles.meta}>{t(`devices.transfers.${row.status}`)}</span>
        </div>
        <div className={ui.line}>
          <progress aria-label={row.dest_path} value={percent} max={100} />
          <span>{size(row.bytes_done, i18n.language)} / {row.size === null ? '—' : size(row.size, i18n.language)}</span>
        </div>
        <div className={styles.row}>
          <span className={styles.meta}>{t(row.route === 'via_server' ? 'devices.transfers.via' : `devices.transfers.${row.route}`)} · {formatTime(row.updated_at, i18n.language)}</span>
          {!mobile && <div className={styles.actions}>{controls.map(op => <button key={op} type="button" className={styles.button}
            disabled={busy} onClick={() => change(row.id, op, row.source_device === null)}>{t(`devices.transfers.${op}`)}</button>)}</div>}
        </div>
        {row.error_code && <span className={styles.meta}>{uncertain ? t('devices.transfers.uncertain') : row.error_code}</span>}
        {row.status === 'done' && <details className={styles.meta}><summary>{t('devices.transfers.verified')}</summary><code className={ui.path}>{row.content_hash}</code></details>}
      </li>
    })}</ul>
  </Section>
}
