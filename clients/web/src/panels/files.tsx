import { useInfiniteQuery } from '@tanstack/react-query'
import { ArrowLeft, FolderOpen, Laptop } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from '@tanstack/react-router'
import { useViewer } from '../features/auth/viewer'
import { DeviceFiles } from '../features/devices/work'
import { QueryStatus } from '../ui/workspace'
import { authorize, panelKey } from './api'
import type { PanelProps } from './contract'
import styles from './panels.module.css'

function Chooser({ panel }: PanelProps) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const devices = useInfiniteQuery({
    queryKey: [...panelKey(user, panel.scope.id), 'file-devices'],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) => panel.api.devices(pageParam, signal),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchInterval: 15_000,
  })
  const rows = devices.data?.pages.flatMap((page) => page.items)
  return <>
    <header className={styles.heading}><h2>{t('panels.files')}</h2><Link to="/devices">{t('panels.manage')}</Link></header>
    <p className={styles.muted}>{t('panels.roots')}</p>
    <QueryStatus {...devices} />
    {rows?.map((row) => <button className={styles.entry} key={row.id} onClick={() => panel.openPanel('files:' + row.id)}>
      <Laptop size={18} /><strong>{row.name}</strong>
      <span data-online={row.status === 'online'}>{t(row.status === 'online' ? 'panels.online' : 'panels.offline')}</span>
      <FolderOpen size={16} />
    </button>)}
    {rows?.length === 0 && !devices.hasNextPage && <p className={styles.empty}>{t('panels.noDevices')}</p>}
    {devices.hasNextPage && <button className={styles.button} disabled={devices.isFetchingNextPage}
      onClick={() => void devices.fetchNextPage()}>{t('panels.more')}</button>}
  </>
}

export default function Files(props: PanelProps) {
  const { t } = useTranslation()
  const { panel, workspace } = props
  authorize(panel, 'devices.read')
  authorize(panel, 'files')
  const id = panel.params.id
  const device = workspace.targets?.get('files:' + id)
  return <div className={styles.page}>
    {id && device && 'name' in device ? <>
      <header className={styles.heading}>
        <button className={styles.back} onClick={() => panel.openPanel('files')}><ArrowLeft />{t('panels.files')}</button>
        <h2>{device.name}</h2>
      </header>
      {device.status === 'online'
        ? <DeviceFiles key={id} deviceId={id} />
        : <p className={styles.empty}>{t('devices.work.offline')}</p>}
    </> : <Chooser {...props} />}
  </div>
}
