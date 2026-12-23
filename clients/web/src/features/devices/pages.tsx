import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, getRouteApi } from '@tanstack/react-router'
import { ChevronDown, ChevronRight, History, Laptop, MailPlus, Network, Share2 } from 'lucide-react'
import { useState } from 'react'
import directory from './directory.module.css'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { deviceList } from './list'
import { EnrollDialog } from './enrollment'
import { DeviceSharing } from './sharing'
import { GuestActivity, GuestJob } from './guest-job'
import { AgentInventory } from './agents'
import { DeviceTransfers } from './transfers'
import { workspaceFeatures } from '../auth/features'
import { DeviceFiles, DeviceWork } from './work'

type Device = components['schemas']['DeviceReply'] | components['schemas']['SharedDeviceReply']
const route = getRouteApi('/workspace/devices/$deviceId')
const live = { refetchInterval: 5_000, refetchIntervalInBackground: false }

function DeviceStatus({ device }: { device: Device }) {
  const { t } = useTranslation()
  const status = deviceStatus(device)
  return <span className={status === 'online' ? styles.status : styles.meta}>{t('devices.status.' + status)}</span>
}

function deviceStatus(device: Device) {
  return 'revoked_at' in device && device.revoked_at != null ? 'revoked' : device.status
}

function DeviceRows({ rows }: { rows: Device[] }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  return <ul className={directory.rows}>
    {rows.map(device => {
      const status = deviceStatus(device)
      const shared = 'shared_by' in device
      const time = 'revoked_at' in device && device.revoked_at ? device.revoked_at
        : 'last_seen_at' in device ? device.last_seen_at : null
      const Icon = status === 'revoked' ? History : shared ? Share2 : Laptop
      return <li key={device.id}>
        <Link to="/devices/$deviceId" params={{ deviceId: device.id }} data-status={status} aria-label={device.name}
          aria-describedby={'status-' + device.id}>
          <span className={directory.icon}><Icon size={20} /></span>
          <span className={directory.info}>
            <strong>{device.name}</strong>
            {time && <small>{status === 'revoked' ? (zh ? '撤销于 ' : 'Revoked ') + formatTime(time, i18n.language)
              : t('security.lastSeen', { time: formatTime(time, i18n.language) })}</small>}
          </span>
          <span id={'status-' + device.id} className={directory.status}>{t('devices.status.' + status)}</span>
          <ChevronRight className={directory.arrow} size={15} />
        </Link>
      </li>
    })}
  </ul>
}

export function DeviceListPage() {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { profile } = useViewer()
  const features = useQuery(workspaceFeatures)
  const [history, toggle] = useState(false)
  const devices = useInfiniteQuery({ ...deviceList(profile.user_id), ...live })
  const all = devices.data?.pages.flatMap(page => page.items) ?? []
  const rows = [...new Map(all.map(row => [row.id, row])).values()]
  const revoked = rows.filter(row => deviceStatus(row) === 'revoked')
  const active = rows.filter(row => deviceStatus(row) !== 'revoked')
    .sort((a, b) => Number(b.status === 'online') - Number(a.status === 'online'))
  const owned = active.filter(row => !('shared_by' in row))
  const shared = active.filter(row => 'shared_by' in row)
  return <section className={directory.directory} aria-label={t('devices.title')}>
    <div className={directory.bar}>
      <h1>{t('devices.title')}</h1>
      {features.data?.network && <Link to="/network" title={t('devices.network.title')} aria-label={t('devices.network.title')}>
        <Network size={15} /><span>{t('devices.network.title')}</span>
      </Link>}
      <Link to="/devices/share" title={t('devices.acceptInvite')} aria-label={t('devices.acceptInvite')}>
        <MailPlus size={15} /><span>{t('devices.acceptInvite')}</span>
      </Link>
      <EnrollDialog />
    </div>
    <QueryStatus {...devices} />
    {devices.isSuccess && active.length === 0 && !devices.hasNextPage &&
      <div className={directory.empty}><Laptop size={26} />{t('devices.empty')}</div>}
    {owned.length > 0 && <><h2>{t('devices.owned')}<small>{owned.length}</small></h2><DeviceRows rows={owned} /></>}
    {shared.length > 0 && <><h2>{t('devices.shared')}<small>{shared.length}</small></h2><DeviceRows rows={shared} /></>}
    {devices.hasNextPage && <button className={styles.button} disabled={devices.isFetchingNextPage}
      onClick={() => { void devices.fetchNextPage() }}>{t('workspace.more')}</button>}
    {revoked.length > 0 && <div className={directory.history}>
      <button type="button" aria-expanded={history} onClick={() => toggle(!history)}>
        <History size={14} />{zh ? '已撤销的登记' : 'Revoked registrations'} ({revoked.length})<ChevronDown size={14} />
      </button>
      {history && <DeviceRows rows={revoked} />}
    </div>}
  </section>
}

export function DeviceDetailPage() {
  const { deviceId } = route.useParams()
  return <DeviceDetail key={deviceId} deviceId={deviceId} />
}

function DeviceDetail({ deviceId }: { deviceId: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const device = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', deviceId],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}', {
      params: { path: { device_id: deviceId } }, signal,
    })),
    ...live,
    retry: false,
  })
  const features = useQuery(workspaceFeatures)
  const row = device.data
  const permissions = row && 'shared_by' in row ? row.permissions : undefined
  const read = permissions?.['files.read']
  const write = permissions?.['files.write']
  const roots = Array.isArray(read) ? read.filter((path): path is string => typeof path === 'string') : []
  const owns = row !== undefined && 'revoked_at' in row
  const revoked = owns && row.revoked_at !== null
  const manage = row !== undefined && ('permissions' in row ? row.permissions['device.manage'] === true : !revoked)
  return (
    <>
      <Link to="/devices">{t('devices.title')}</Link>
      <QueryStatus {...device} />
      {row !== undefined && (
        <>
          <div className={styles.heading}><h1>{row.name}</h1><DeviceStatus device={row} /></div>
          {owns && <p className={styles.meta}>
            {t('devices.clientVersion', { version: row.client_version, protocol: row.protocol_version })}
            {' · '}{t('workspace.expires', { time: formatTime(row.certificate_expires_at, i18n.language) })}
            {row.labels.length > 0 && ' · ' + row.labels.join(', ')}
          </p>}
          {'shared_by' in row && <p className={styles.meta}>{t('devices.sharedAccess')} · {Object.keys(row.permissions).join(', ')}</p>}
          {owns && !revoked && features.data?.network && <Link to="/network" search={{ via: deviceId }}>{t('devices.network.add')}</Link>}
          {device.isSuccess && features.data?.network && row.status === 'online' && permissions?.exec === true &&
            <GuestJob key={deviceId} deviceId={deviceId} />}
          {manage && <DeviceSettings device={row} />}
          {owns && !revoked && features.data?.network && <AgentInventory deviceId={deviceId} />}
          {owns && !revoked && <DeviceWork deviceId={deviceId} online={row.status === 'online'} />}
          {device.isSuccess && features.data?.layouts && row.status === 'online' && (read === true || roots.length > 0) &&
            <DeviceFiles key={JSON.stringify([read, write])} deviceId={deviceId}
              shared={{ roots, write: Array.isArray(write) ? write.filter((path): path is string => typeof path === 'string') : write === true }} />}
          {owns && !revoked && row.status !== 'online' && features.data?.network && <DeviceTransfers deviceId={deviceId} />}
          <DeviceInventory deviceId={deviceId} showInventory={owns || manage} />
          {features.data?.network && (owns || permissions?.exec === true) && <GuestActivity deviceId={deviceId} />}
          {owns && <DeviceEvents deviceId={deviceId} />}
          {owns && <DeviceSharing deviceId={deviceId} revoked={revoked} guestJobs={!!features.data?.network} />}
        </>
      )}
    </>
  )
}

function DeviceSettings({ device }: { device: Device }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const cache = useQueryClient()
  const confirm = useStepUp()
  const { action, busy, error } = useAction()
  const refresh = () => cache.invalidateQueries({ queryKey: [...viewerKey(profile.user_id), 'devices'] })
  return (
    <Section title={t('devices.settings')}>
      <form className={styles.form} onSubmit={(event) => {
        event.preventDefault()
        const fields = new FormData(event.currentTarget)
        const name = String(fields.get('name')).trim()
        void action(async () => {
          const labels = fields.get('labels')
          requireOk(await api.PATCH('/v1/devices/{device_id}', {
            params: { path: { device_id: device.id } },
            body: { name, ...(typeof labels === 'string' ? { labels: labels.split(',').map((label) => label.trim()).filter(Boolean) } : {}) },
          }))
          await refresh()
        })
      }}>
        <div className={styles.columns}>
          <Input name="name" label={t('devices.name')} maxLength={100} defaultValue={device.name} required />
          {'labels' in device && <Input name="labels" label={t('devices.labels')} maxLength={512} defaultValue={device.labels.join(', ')} />}
        </div>
        <ActionError error={error} />
        <div className={styles.actions}>
          <button className={styles.primary} disabled={busy}>{t('workspace.save')}</button>
          {'revoked_at' in device && (
            <button type="button" className={styles.danger} disabled={busy} onClick={() => {
              void action(async () => {
                await confirm(async (headers) => requireOk(await api.POST('/v1/devices/{device_id}/revoke', {
                  headers, params: { path: { device_id: device.id } },
                })), true)
                await refresh()
              })
            }}>{t('devices.revokeDevice')}</button>
          )}
        </div>
      </form>
    </Section>
  )
}

function DeviceInventory({ deviceId, showInventory }: { deviceId: string; showInventory: boolean }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const key = [...viewerKey(profile.user_id), 'devices', deviceId]
  const path = { device_id: deviceId }
  const inventory = useQuery({
    queryKey: [...key, 'inventory'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/inventory', { params: { path }, signal })),
    enabled: showInventory,
    retry: false,
  })
  const capabilities = useQuery({
    queryKey: [...key, 'capabilities'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/capabilities', { params: { path }, signal })),
    retry: false,
  })
  return (
    <div className={styles.columns}>
      {showInventory && (
        <Section title={t('devices.inventory')}>
          <QueryStatus {...inventory} />
          {inventory.data && <>
            <p className={styles.meta}>{t('devices.updated', { time: formatTime(inventory.data.updated_at, i18n.language) })}</p>
            {inventory.data.excluded.length > 0 && <p className={styles.meta}>{t('devices.excluded', { items: inventory.data.excluded.join(', ') })}</p>}
            <ul className={styles.list}>
              {Object.entries(inventory.data.data).map(([category, value]) => (
                <li key={category}><details><summary>{category}</summary><pre className={styles.data}>{JSON.stringify(value, null, 2)}</pre></details></li>
              ))}
            </ul>
          </>}
        </Section>
      )}
      <Section title={t('devices.capabilities')}>
        <QueryStatus {...capabilities} />
        {capabilities.data?.length === 0 && <p className={styles.meta}>{t('devices.noCapabilities')}</p>}
        <ul className={styles.list}>
          {capabilities.data?.map((ad) => (
            <li key={ad.capability}><details>
              <summary>{ad.capability} · {ad.health}</summary>
              <pre className={styles.data}>{JSON.stringify(ad.attributes, null, 2)}</pre>
            </details></li>
          ))}
        </ul>
      </Section>
    </div>
  )
}

function DeviceEvents({ deviceId }: { deviceId: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const events = useInfiniteQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', deviceId, 'events'],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/devices/{device_id}/events', {
      params: { path: { device_id: deviceId }, query: { after: pageParam } }, signal,
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
  return (
    <Section title={t('devices.events')}>
      <QueryStatus {...events} />
      {events.data?.pages[0]?.items.length === 0 && <p className={styles.meta}>{t('devices.noEvents')}</p>}
      <ul className={styles.list}>
        {events.data?.pages.flatMap((page) => page.items).map((event) => (
          <li className={styles.row} key={event.id}><span>{event.type}</span><time className={styles.meta} dateTime={event.ts}>{formatTime(event.ts, i18n.language)}</time></li>
        ))}
      </ul>
      {events.hasNextPage && <div className={styles.actions}>
        <button className={styles.button} disabled={events.isFetchingNextPage} onClick={() => { void events.fetchNextPage() }}>{t('workspace.more')}</button>
      </div>}
    </Section>
  )
}
