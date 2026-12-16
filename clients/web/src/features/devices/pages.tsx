import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, getRouteApi } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { EnrollDialog } from './enrollment'
import { DeviceSharing } from './sharing'
import { GuestActivity, GuestJob } from './guest-job'
import { AgentInventory } from './agents'
import { DeviceTransfers } from './transfers'
import { workspaceFeatures } from '../auth/features'
import { DeviceFiles, DeviceWork } from './work'
import { PageTitle, useTitled } from '../workbench/page-title'

type Device = components['schemas']['DeviceReply'] | components['schemas']['SharedDeviceReply']
const route = getRouteApi('/workspace/m2/devices/$deviceId')
const live = { refetchInterval: 5_000, refetchIntervalInBackground: false }

function DeviceStatus({ device }: { device: Device }) {
  const { t } = useTranslation()
  const status = 'revoked_at' in device && device.revoked_at !== null ? 'revoked' : device.status
  return <span className={status === 'online' ? styles.status : styles.meta}>{t('devices.status.' + status)}</span>
}

export function DeviceListPage() {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const features = useQuery(workspaceFeatures)
  const devices = useInfiniteQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', 'list'],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/devices', {
      params: { query: { cursor: pageParam } }, signal,
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    ...live,
  })
  const rows = devices.data?.pages.flatMap((page) => page.items) ?? []
  return (
    <>
      <div className={styles.heading}>
        <PageTitle>{t('devices.title')}</PageTitle>
        <div className={styles.actions}>{features.data?.network && <Link to="/network">{t('devices.network.title')}</Link>}<Link to="/devices/share">{t('devices.acceptInvite')}</Link><EnrollDialog /></div>
      </div>
      <QueryStatus {...devices} />
      {devices.isSuccess && rows.length === 0 && <p className={styles.meta}>{t('devices.empty')}</p>}
      <div className={styles.columns}>
        {[false, true].map((shared) => (
          <Section key={String(shared)} title={t(shared ? 'devices.shared' : 'devices.owned')}>
            <ul className={styles.list}>
              {rows.filter((device) => ('shared_by' in device) === shared).map((device) => (
                <li key={device.id} className={styles.row}>
                  <div>
                    <Link to="/devices/$deviceId" params={{ deviceId: device.id }}>{device.name}</Link>
                    {'last_seen_at' in device && device.last_seen_at !== null && (
                      <p className={styles.meta}>{t('security.lastSeen', { time: formatTime(device.last_seen_at, i18n.language) })}</p>
                    )}
                  </div>
                  <DeviceStatus device={device} />
                </li>
              ))}
            </ul>
          </Section>
        ))}
      </div>
      {devices.hasNextPage && <div className={styles.actions}>
        <button className={styles.button} disabled={devices.isFetchingNextPage} onClick={() => { void devices.fetchNextPage() }}>{t('workspace.more')}</button>
      </div>}
    </>
  )
}

export function DeviceDetailPage() {
  const { deviceId } = route.useParams()
  return <DeviceDetail key={deviceId} deviceId={deviceId} />
}

function DeviceDetail({ deviceId }: { deviceId: string }) {
  const { t, i18n } = useTranslation()
  // Inside the workbench the Settings tabs lead back to the device list.
  const titled = useTitled()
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
      {!titled && <Link to="/devices">{t('devices.title')}</Link>}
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
