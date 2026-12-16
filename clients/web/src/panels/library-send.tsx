import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowRight, Check, MonitorDown } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../api/client'
import { responseData } from '../api/result'
import { workspaceFeatures } from '../features/auth/features'
import { useViewer, viewerKey } from '../features/auth/viewer'
import { isMobile, useMobile } from '../ui/mobile'
import { useAction } from '../ui/use-action'
import { ActionError, QueryStatus } from '../ui/workspace'
import type { LibraryItem } from './library-upload'
import styles from './library.module.css'

function destination(root: string, name: string) {
  if (!root || !name.trim() || name === '.' || name === '..' || /[\\/]/.test(name)) return ''
  const windows = /^[a-z]:[\\/]/i.test(root)
  if (windows && (/[<>:"|?*]|[. ]$/.test(name) || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name))) return ''
  const path = root.replace(/[\\/]+$/, '') + (windows ? '\\' : '/') + name
  return path.length <= 1024 ? path : ''
}

export function LibrarySend({ row, disabled }: { row: LibraryItem; disabled?: boolean }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const features = useQuery(workspaceFeatures)
  const readOnly = useMobile()
  const [open, show] = useState(false)
  if (readOnly || !features.data?.library_transfers || row.scope_id !== 'user:' + user ||
    row.kind !== 'file' || !row.current_version_id || row.deleted_at) return null
  if (!open) return <button type="button" disabled={disabled} onClick={() => show(true)}>
    <MonitorDown />{t('library.send')}
  </button>
  return <SendForm key={row.current_version_id} user={user} item={row.id} version={row.current_version_id}
    name={row.name} close={() => show(false)} disabled={disabled} />
}

function SendForm({ user, item, version, name, close, disabled }: {
  user: string; item: string; version: string; name: string; close: () => void; disabled?: boolean
}) {
  const { t } = useTranslation()
  const query = useQueryClient()
  const action = useAction()
  const [device, choose] = useState('')
  const [folder, select] = useState('')
  const [filename, edit] = useState(name)
  const [rename, keepBoth] = useState(false)
  const [queued, accept] = useState('')
  const devices = useInfiniteQuery({
    queryKey: [...viewerKey(user), 'devices', 'library-destinations'],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/devices', {
      signal, params: { query: { limit: 100, cursor: pageParam } },
    })),
    getNextPageParam: page => page.next_cursor ?? undefined,
    enabled: !queued, retry: false, gcTime: 0,
  })
  const online = devices.isSuccess ? devices.data.pages.flatMap(page => page.items)
    .filter(row => !('shared_by' in row) && row.status === 'online') : []
  const target = online.find(row => row.id === device)
  const folders = useQuery({
    queryKey: [...viewerKey(user), 'devices', device, 'library-roots'],
    queryFn: async ({ signal }) => {
      const reply = responseData(await api.POST('/v1/devices/{device_id}/invoke', {
        signal, params: { path: { device_id: device } },
        body: { op: 'system.info', args: {}, timeout_s: 30 },
      }))
      const info = reply.data
      if (!reply.ok || !info || typeof info !== 'object' || Array.isArray(info) ||
        !('file_service' in info) || info.file_service !== 'files.v2' ||
        !('allowed' in info) || !Array.isArray(info.allowed)) return []
      return info.allowed.filter((path): path is string => typeof path === 'string' && !!path)
    },
    enabled: !!target && !queued, retry: false, gcTime: 0,
  })
  const roots = folders.isSuccess ? folders.data : []
  const root = folder || roots[0] || ''
  const path = roots.includes(root) ? destination(root, filename) : ''
  const locked = disabled || action.busy
  async function send() {
    if (!path || !target || locked || isMobile() || queued) return
    const result = responseData(await api.POST('/v1/transfers/from-library', {
      params: { header: { 'X-Mantle-Confirm': 'files.write' } },
      body: { item_id: item, version_id: version, to_device: target.id, to_path: path,
        on_conflict: rename ? 'rename' : 'fail' },
    }))
    accept(result.dest_device)
    void query.invalidateQueries({ queryKey: [...viewerKey(user), 'transfers'] })
  }
  const track = (id: string) => <Link to="/devices/$deviceId" params={{ deviceId: id }}>
    {t('library.track')}<ArrowRight />
  </Link>
  if (queued) return <div className={styles.actions}>
    <span role="status"><Check /> {t('library.queued')}</span>{track(queued)}
    <button type="button" onClick={close}>{t('library.close')}</button>
  </div>
  return <section className={styles.box + ' ' + styles.send} aria-label={t('library.send')}>
    <h3><MonitorDown />{t('library.send')}</h3>
    <small>{t('library.sendHint')}</small>
    <QueryStatus {...devices} />
    {devices.isSuccess && !online.length && <p>{t('library.noDevice')}</p>}
    {!!online.length && <label>{t('devices.work.targetDevice')}
      <select value={target?.id ?? ''} disabled={locked} onChange={event => {
        choose(event.target.value); select(''); action.setError(null)
      }}>
        <option value="">{t('library.chooseDevice')}</option>
        {online.map(row => <option key={row.id} value={row.id}>{row.name} · {row.id.slice(-8)}</option>)}
      </select>
    </label>}
    {devices.hasNextPage && <button type="button" disabled={locked || devices.isFetchingNextPage}
      onClick={() => void devices.fetchNextPage()}>{t('panels.more')}</button>}
    {target && <QueryStatus {...folders} />}
    {target && folders.isSuccess && !roots.length && <p>{t('library.noRoot')}</p>}
    {target && !!roots.length && <>
      <label>{t('devices.work.folder')}<select value={root} disabled={locked} onChange={event => select(event.target.value)}>
        {roots.map(dir => <option key={dir} value={dir}>{dir}</option>)}
      </select></label>
      <label>{t('library.name')}<input maxLength={255} value={filename} disabled={locked} onChange={event => edit(event.target.value)} /></label>
      <label>{t('devices.transfers.conflict')}
        <select value={rename ? 'rename' : 'fail'} disabled={locked} onChange={event => keepBoth(event.target.value === 'rename')}>
          <option value="fail">{t('devices.transfers.fail')}</option>
          <option value="rename">{t('devices.transfers.rename')}</option>
        </select>
      </label>
      {path ? <div>{t('devices.work.targetPath')} <bdi>{path}</bdi></div> : <span role="alert">{t('library.badName')}</span>}
    </>}
    <ActionError error={action.error} />
    {action.error && target && <div>{t('library.checkFirst')} {track(target.id)}</div>}
    <div className={styles.actions}>
      <button type="button" className={styles.primary} disabled={locked || !target || !path}
        onClick={() => void action.action(send)}>{t('library.confirmSend')}</button>
      <button type="button" disabled={action.busy} onClick={close}>{t('devices.transfers.cancel')}</button>
    </div>
  </section>
}
