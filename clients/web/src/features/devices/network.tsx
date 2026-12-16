import { useQuery } from '@tanstack/react-query'
import { Link, getRouteApi } from '@tanstack/react-router'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { useMobile } from '../../ui/mobile'
import { ActionError, Input, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { workspaceFeatures } from '../auth/features'
import { RelayEnrollment } from './relay-enrollment'
import { PageTitle, useTitled } from '../workbench/page-title'

const route = getRouteApi('/workspace/m2/network')

export function NetworkPage() {
  const { t, i18n } = useTranslation()
  // Inside the workbench the Settings tabs lead back to the device list.
  const titled = useTitled()
  const { profile } = useViewer()
  const { via } = route.useSearch()
  const [selected, setSelected] = useState(via)
  const features = useQuery(workspaceFeatures)
  const { action, busy, error } = useAction()
  const confirm = useStepUp()
  const readOnly = useMobile() && !!features.data?.layouts
  const graph = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', 'network'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/graph', { signal })),
    enabled: !!features.data?.network,
    refetchInterval: 15_000,
  })
  const devices = graph.data?.devices ?? []
  const links = graph.data?.links ?? []
  const source = devices.find(d => d.id === selected) ?? devices[0]
  const name = (id: string) => devices.find(d => d.id === id)?.name ?? t('devices.network.unavailable')
  function change(device_id: string, link_id: string, operation: 'connect' | 'probe' | 'remove') {
    void action(async () => {
      await confirm(async () => {
        if (operation === 'remove') {
          requireOk(await api.DELETE('/v1/devices/{device_id}/links/{link_id}', { params: { path: { device_id, link_id } } }))
        } else {
          requireOk(await api.POST('/v1/devices/{device_id}/links/{link_id}/{action}', { params: { path: { device_id, link_id, action: operation } } }))
        }
      }, operation === 'remove')
      await graph.refetch()
    })
  }
  return <>
    {!titled && <Link to="/devices">{t('devices.title')}</Link>}
    <div className={styles.heading}>
      <PageTitle>{t('devices.network.title')}</PageTitle>
      {features.data?.network && <button className={styles.button} disabled={graph.isFetching} onClick={() => { void graph.refetch() }}>{t('m2.refresh')}</button>}
    </div>
    <QueryStatus {...features} />
    {!!features.data?.network && <><QueryStatus {...graph} />
      <ActionError error={error} />
      {graph.data && <>
        <Section title={t('devices.network.routes')}>
          {!devices.length && <p className={styles.meta}>{t('devices.empty')}</p>}
          <ul className={styles.list}>
            {devices.map(device => <li className={styles.row} key={device.id}>
              <div><span className={styles.meta}>Mantle{device.path.slice(0, -1).map(id => ' → ' + name(id))} → </span>
                <Link to="/devices/$deviceId" params={{ deviceId: device.id }}>{device.name}</Link>
              </div>
              <span className={device.path.length ? styles.status : styles.meta}>
                {t(!device.path.length ? 'devices.network.unavailable' : device.path.length === 1 ? 'devices.network.direct' : 'devices.network.relay')}
              </span>
            </li>)}
          </ul>
        </Section>
        <Section title={t('devices.network.links')}>
          {!links.length && <p className={styles.meta}>{t('devices.network.noLinks')}</p>}
          <ul className={styles.list}>{links.map(link => <li key={link.id} className={styles.row}>
            <div><strong>{name(link.from_device)} → {link.to_device ? name(link.to_device) : link.alias}</strong>
              <div className={styles.meta}>{link.alias} · {t('devices.network.' + link.status)}
                {link.last_probe_at && ' · ' + t('devices.network.recent') + ' ' + formatTime(link.last_probe_at, i18n.language)}
                {link.rtt_ms != null && ' · ' + link.rtt_ms.toFixed(1) + ' ms'}
                {link.bandwidth_mbps != null && ' · ' + link.bandwidth_mbps.toFixed(2) + ' Mbit/s'}</div></div>
            {!readOnly && <div className={styles.actions}>
              <RelayEnrollment link={link} source={name(link.from_device)} reload={() => { void graph.refetch() }} />
              {(['connect', 'probe', 'remove'] as const).filter(op => link.to_device || op === 'remove').map(op =>
                <button key={op} className={op === 'remove' ? styles.danger : styles.button} disabled={busy}
                  onClick={() => change(link.from_device, link.id, op)}>
                  {t('devices.network.' + (op === 'connect' ? 'start' : op))}
                </button>)}
            </div>}
          </li>)}</ul>
        </Section>
        {!readOnly && source && <Section title={t('devices.network.add')}>
          <p className={styles.meta}>{t('devices.network.hint')}</p>
          <form className={styles.form} onSubmit={event => {
            event.preventDefault()
            const form = event.currentTarget
            const fields = new FormData(form)
            const alias = String(fields.get('alias')).trim()
            const target = String(fields.get('target') || '')
            void action(async () => {
              await confirm(async () => requireOk(await api.POST('/v1/devices/{device_id}/links', {
                params: { path: { device_id: source.id } }, body: { alias, to_device: target === 'new' ? null : target, kind: 'ssh' },
              })))
              form.reset()
              await graph.refetch()
            })
          }}>
            <div className={styles.columns}>
              <label>{t('devices.network.via')}<select value={source.id} onChange={e => setSelected(e.target.value)}>
                {devices.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
              </select></label>
              <label>{t('devices.network.target')}<select key={source.id} name="target" required>
                <option value="">{t('devices.network.waiting')}</option>
                <option value="new">{t('devices.network.fresh')}</option>
                {devices.filter(d => d.id !== source.id).map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
              </select></label>
              <Input label={t('devices.network.alias')} name="alias" required maxLength={63} />
            </div>
            <div className={styles.actions}><button type="submit" className={styles.primary} disabled={busy}>{t('devices.network.create')}</button></div>
          </form>
        </Section>}
      </>}
    </>}
  </>
}
