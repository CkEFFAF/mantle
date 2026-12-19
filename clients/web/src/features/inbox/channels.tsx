import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, BellRing, Clock3, Mail, MessageCircle, Monitor, Send, Webhook } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime, Input, QueryStatus } from '../../ui/workspace'
import ui from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { m2Key } from '../workbench/queries'
import { Settings as QuietHours } from './settings'
import Rules from '../manage/rules'
import { Pick } from '../manage/connectors'
import { useWorkbench } from '../workbench/layout'
import type { Selection } from '../manage/connectors'
import s from '../manage/manage.module.css'
import styles from './inbox.module.css'

type Schema = components['schemas']
type Kind = Schema['Transport']
type Channel = Schema['Channel']
const kinds: Kind[] = ['email', 'web_push', 'telegram', 'qq', 'webhook']

async function subscribe(key: string) {
  if (await Notification.requestPermission() !== 'granted') throw new Error()
  const registration = await navigator.serviceWorker.getRegistration()
  if (!registration?.active) throw new Error()
  const applicationServerKey = Uint8Array.from(atob(key.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0))
  const sub = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey })
  const { auth, p256dh } = sub.toJSON().keys ?? {}
  if (!auth || !p256dh) throw new Error()
  return { address: sub.endpoint, auth, p256dh }
}

function Minimum({ value }: { value: Schema['Minimum'] }) {
  const { t } = useTranslation()
  return <label className={ui.field}>{t('channels.minimum')}
    <select name="minimum" defaultValue={value}>{(['normal', 'high', 'urgent'] as const).map(p =>
      <option key={p} value={p}>{t(`inbox.priority.${p}`)}</option>)}</select>
  </label>
}

function Add({ config, refresh, kind }: { kind: Kind; config: Schema['ChannelList']; refresh: () => Promise<void> }) {
  const { t } = useTranslation()
  const state = useAction()
  const verify = useStepUp()
  const available = kind === 'email' ? config.smtp : kind === 'web_push' ?
    !!config.application_key && 'Notification' in window && 'PushManager' in window && 'serviceWorker' in navigator :
    kind === 'telegram' || config.relay
  async function create(form: HTMLFormElement) {
    const data = new FormData(form)
    const field = (name: string) => String(data.get(name) ?? '').trim()
    let destination: Schema['ChannelTarget']
    if (kind === 'web_push') {
      try { destination = await subscribe(config.application_key ?? '') }
      catch { state.setError(t('channels.permission')); return }
    } else {
      destination = { address: field('address'), token: field('token') || undefined, recipient: field('recipient') || undefined }
    }
    const body = { kind, destination, name: field('name'), minimum: field('minimum') as Channel['minimum'] }
    await verify(async headers => responseData(await api.POST('/v1/notification-channels', { headers, body })))
    form.reset()
    await refresh()
  }
  return <section className={ui.section}>
    <h2><BellRing size={16} />{t('channels.add')} · {t('channels.' + kind)}</h2>
    {!available ? <p className={ui.meta}>{t('channels.unavailable')}</p> :
      <form autoComplete="off" key={kind} className={ui.form + ' ' + styles.bind} onSubmit={e => {
        e.preventDefault()
        const form = e.currentTarget
        void state.action(() => create(form))
      }}>
        <Input label={t('channels.name')} name="name" maxLength={60} required />
        {kind === 'qq' && <p className={ui.meta}>{t('channels.qqHint')}</p>}
        {kind !== 'web_push' && <Input name="address" required autoComplete="off"
          type={kind === 'email' ? 'email' : kind === 'telegram' ? 'text' : 'url'}
          label={t(kind === 'email' ? 'channels.email' : kind === 'telegram' ? 'channels.chat' : 'channels.endpoint')} />}
        {kind === 'qq' && <Input name="recipient" label={t('channels.recipient')} inputMode="numeric" required />}
        {!['web_push', 'email'].includes(kind) && <Input label={t(kind === 'webhook' ? 'channels.secret' : 'channels.token')}
          type="password" name="token" minLength={16} autoComplete="new-password" required />}
        <Minimum value="normal" />
        <div className={styles.send}>
          <small>{t('channels.private')}</small>
          <button className={ui.primary} disabled={state.busy}>{t('channels.send')}</button>
        </div>
      </form>}
    <ActionError error={state.error} />
  </section>
}

function Destination({ row, refresh }: { row: Channel; refresh: () => Promise<void> }) {
  const { t, i18n } = useTranslation()
  const verify = useStepUp()
  const [confirm, ask] = useState(false)
  const state = useAction()
  const params = { path: { channel_id: row.id } }
  function run(op: 'verify' | 'change' | 'resend' | 'remove', form?: HTMLFormElement) {
    const fields = new FormData(form)
    void state.action(async () => {
      try {
        await verify(async headers => {
          if (op === 'verify') requireOk(await api.POST('/v1/notification-channels/{channel_id}/verify', {
            params, headers, body: { code: String(fields.get('code')) },
          }))
          if (op === 'resend') requireOk(await api.POST('/v1/notification-channels/{channel_id}/resend', { params, headers }))
          if (op === 'change') requireOk(await api.PATCH('/v1/notification-channels/{channel_id}', {
            params, headers, body: { version: row.version, enabled: form ? row.enabled : !row.enabled,
              minimum: (fields.get('minimum') ?? row.minimum) as Channel['minimum'] },
          }))
          if (op === 'remove') requireOk(await api.DELETE('/v1/notification-channels/{channel_id}', {
            params: { ...params, query: { version: row.version } }, headers,
          }))
        })
      } finally { await refresh() }
    })
  }
  return <article className={ui.section}>
    <div className={ui.heading}><h2>{row.name}</h2><span className={row.enabled ? ui.status : ui.meta}>
      {t(!row.verified_at ? 'channels.pending' : row.enabled ? 'channels.enabled' : 'channels.disabled')}</span></div>
    <div className={ui.meta}>{t(`channels.${row.kind}`)}
      {row.last_result && <> · {t(`channels.${row.last_result}`)} {row.last_attempt && formatTime(row.last_attempt, i18n.language)}</>}
    </div>
    {row.verified_at ? <form className={ui.actions} onSubmit={e => { e.preventDefault(); run('change', e.currentTarget) }}>
      <Minimum value={row.minimum} /><button className={ui.button} disabled={state.busy}>{t('channels.save')}</button>
    </form> : <form className={ui.form} onSubmit={e => { e.preventDefault(); run('verify', e.currentTarget) }}>
      <Input name="code" label={t('channels.code')} inputMode="numeric" pattern="[0-9]{8}" autoComplete="one-time-code" required />
      <div className={ui.actions}>
        <button className={ui.primary} disabled={state.busy}>{t('channels.verify')}</button>
        <button className={ui.button} disabled={state.busy} type="button" onClick={() => run('resend')}>{t('channels.resend')}</button>
      </div>
      <p className={ui.meta}>{t('channels.wait')}</p>
    </form>}
    <div className={ui.actions}>
      {row.verified_at && <button className={ui.button} disabled={state.busy} onClick={() => run('change')}>
        {t(row.enabled ? 'channels.pause' : 'channels.resume')}</button>}
      <button className={ui.danger} disabled={state.busy} onClick={() => confirm ? run('remove') : ask(true)}>
        {t(confirm ? 'channels.confirm' : 'channels.remove')}</button>
      {confirm && <button className={ui.button} onClick={() => ask(false)}>{t('channels.cancel')}</button>}
    </div>
    <ActionError error={state.error} />
  </article>
}

function Schedule({ current, refresh }: { current: Schema['Schedule'] | null; refresh: () => Promise<void> }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const state = useAction()
  const [saved, mark] = useState(false)
  return <section className={ui.section}>
    <h2><Clock3 size={17} /> {t('channels.morning')}</h2>
    <p className={ui.meta}>{t('channels.hint')}</p>
    <form className={ui.form + ' ' + styles.schedule} onChange={() => mark(false)} onSubmit={e => {
      e.preventDefault()
      const fields = new FormData(e.currentTarget)
      const body = { zone: String(fields.get('zone')).trim(), hour: Number(fields.get('hour')), away_hours: Number(fields.get('away')) }
      void state.action(async () => {
        requireOk(await api.PUT('/v1/notification-channels/schedule', { body }))
        await refresh()
        mark(true)
      })
    }}>
      <Input name="zone" label={t('channels.zone')} defaultValue={current?.zone || profile.time_zone || 'UTC'} required />
      <Input name="hour" label={t('channels.hour')} type="number" min={0} max={23} defaultValue={current?.hour ?? 8} required />
      <Input name="away" label={t('channels.hours')} type="number" min={1} max={168} defaultValue={current?.away_hours ?? 6} required />
      <button className={ui.button} disabled={state.busy}>{t('channels.save')}</button>
      {saved && <span role="status" className={ui.status}>{t('channels.updated')}</span>}
      <ActionError error={state.error} />
    </form>
  </section>
}

const icons = { email: Mail, web_push: Monitor, telegram: Send, qq: MessageCircle, webhook: Webhook }

export default function ChannelsPage(props: Selection) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { settings, openTool } = useWorkbench()
  const [selected, choose] = useState<Kind>()
  const [editing, edit] = useState(false)
  const [section, select] = useState<'bindings' | 'digest' | 'rules'>(props.bot ? 'rules' : 'bindings')
  const modes = {
    bindings: zh ? '通道绑定' : 'Destinations',
    rules: zh ? 'Bot 规则' : 'Bot rules',
    digest: t('channels.morning'),
  }
  const user = useViewer().profile.user_id
  const cache = useQueryClient()
  const key = [...m2Key(user), 'inbox', 'channels']
  const list = useQuery({ queryKey: key, retry: false, refetchInterval: 30000, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/notification-channels', { signal })),
  })
  const refresh = () => cache.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
  const kind = selected ?? (list.data?.smtp ? 'email' : 'telegram')
  return <section className={styles.inbox + ' ' + s.routes + ' ' + styles.channels}>
    <div className={styles.modeBar}>
      <div role="group" aria-label={t('channels.title')}>
        {(Object.keys(modes) as (keyof typeof modes)[]).map(key =>
          <button key={key} aria-pressed={section === key} onClick={() => select(key)}>{modes[key]}</button>)}
      </div>
      {section === 'rules' && props.bot
        ? <select aria-label={zh ? '配置通知的 Bot' : 'Bot for notifications'} value={props.bot.scope_id} onChange={e => props.select(e.target.value)}>
          {props.members.map(bot => <option key={bot.scope_id} value={bot.scope_id}>{bot.name}</option>)}
        </select>
        : settings.active ? <button onClick={() => openTool({ view: 'inbox' })}><ArrowLeft size={14} />{t('inbox.title')}</button>
          : <Link to="/inbox"><ArrowLeft size={14} />{t('inbox.title')}</Link>}
    </div>
    {editing && <QuietHours user={user} close={() => edit(false)} />}
    <QueryStatus {...list} />
    {list.data && <>
      {section === 'rules' && (props.bot
        ? <Rules key={props.bot.id} bot={props.bot} items={list.data.items} />
        : <Pick {...props} />)}
      {section === 'rules' && <div className={ui.actions}>
        <button className={ui.button} onClick={() => edit(true)}>{zh ? '免打扰与通知偏好' : 'Quiet hours & preferences'}</button>
      </div>}
      {section === 'digest' && <Schedule current={list.data.schedule} refresh={refresh} />}
      {section === 'bindings' && <>
        <div className={s.tiles} role="group" aria-label={t('channels.kind')}>{kinds.map(key => {
          const Icon = icons[key]
          const items = list.data.items.filter(row => row.kind === key)
          const active = items.filter(row => row.verified_at && row.enabled).length
          return <button key={key} aria-pressed={kind === key} onClick={() => choose(key)}>
            <Icon size={19} /><span>{t('channels.' + key)}
              <small data-active={active > 0}>{active ? active + (zh ? ' 个已启用' : ' enabled')
                : items.length ? zh ? '待验证或暂停' : 'Pending or paused' : zh ? '未绑定' : 'Not bound'}</small>
            </span>
          </button>
        })}</div>
        {list.data.items.filter(row => row.kind === kind).map(row =>
          <Destination key={row.id + row.version} row={row} refresh={refresh} />)}
        <Add key={kind} kind={kind} config={list.data} refresh={refresh} />
        <small className={ui.meta}>{!list.data.items.length && t('channels.empty')} {t('channels.intro')}</small>
      </>}
    </>}
  </section>
}
