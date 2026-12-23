import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section } from '../../ui/workspace'
import ui from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { agentInventoryQuery } from '../devices/agents'
import { botsQuery, m2Key } from '../workbench/queries'
import type { Bot } from '../workbench/queries'

type Schema = components['schemas']
type Device = Pick<Schema['DeviceReply'], 'id' | 'name' | 'status'>
type Fields = { mode: 'native' | 'acp'; device: string; agent: string; cwd: string }
type Draft = { fields: Fields; version: number }
type Runtime = Schema['NativeRuntime'] | Schema['AcpRuntime']

const botDetails = (user: string, botId: string) => queryOptions({
  queryKey: [...m2Key(user), 'bot', botId],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/bots/{bot_id}', {
    params: { path: { bot_id: botId } }, signal,
  })),
})

function runtimeFields(bot: Bot): Fields {
  const saved = bot.runtime
  if (saved?.kind !== 'acp') return { mode: 'native', device: '', agent: '', cwd: '' }
  return {
    mode: 'acp',
    device: typeof saved.device_id === 'string' ? saved.device_id : '',
    agent: typeof saved.agent === 'string' ? saved.agent : '',
    cwd: typeof saved.cwd === 'string' ? saved.cwd : '',
  }
}

function absoluteDirectory(value: string) {
  const path = value.trim().replaceAll('\\', '/')
  return /^(?:\/(?!\/)|\/\/[^/]+\/[^/]+(?:\/|$)|[a-z]:\/)/i.test(path) &&
    path.length <= 1024 && !path.includes('\0') && !path.split('/').includes('..')
}

export function AgentRuntimeSettings({ devices, preferredDevice }: { devices: Device[]; preferredDevice?: string }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const [selected, select] = useState('')
  const bots = useQuery(botsQuery(user))
  const botId = bots.data?.some(bot => bot.id === selected) ? selected : ''
  const label = zh ? '选择 Bot' : 'Choose a bot'
  return <Section title={zh ? 'Bot 运行方式' : 'Bot runtime'}>
    <QueryStatus {...bots} />
    <label className={ui.field}>{label}
      <select aria-label={label} value={botId} onChange={event => select(event.target.value)}>
        <option value="">{zh ? '选择已有 Bot' : 'Select an existing bot'}</option>
        {bots.data?.map(bot => <option key={bot.id} value={bot.id}>{bot.name} · {bot.slug}</option>)}
      </select>
    </label>
    {bots.isSuccess && !bots.data.length && <p className={ui.meta}>{zh ? '当前账号没有 Bot。' : 'This account has no bots.'}</p>}
    {botId && <RuntimeForm key={botId} user={user} botId={botId} devices={devices} preferredDevice={preferredDevice} />}
  </Section>
}

function RuntimeForm({ user, botId, devices, preferredDevice }: {
  user: string; botId: string; devices: Device[]; preferredDevice?: string
}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const client = useQueryClient()
  const state = useAction()
  const detailOptions = botDetails(user, botId)
  const details = useQuery(detailOptions)
  const [draft, setDraft] = useState<Draft>()
  const [conflict, setConflict] = useState(false)
  const [saved, setSaved] = useState(false)
  const hintId = useId()
  const current = details.data
  const previous = current ? runtimeFields(current) : undefined
  const fields = draft?.fields ?? previous
  const selectedDevice = devices.find(row => row.id === fields?.device)
  const agents = useQuery({
    ...agentInventoryQuery(user, fields?.device ?? ''),
    enabled: fields?.mode === 'acp' && !!selectedDevice,
  })
  const candidates = new Map<string, Schema['Installed']>()
  for (const agent of agents.data?.items ?? []) {
    if (agent.tier !== 'acp' || !/^[a-z0-9][a-z0-9_-]{0,31}$/.test(agent.adapter)) continue
    if (!candidates.has(agent.adapter) || agent.available && agent.auth_status !== 'needs_login') {
      candidates.set(agent.adapter, agent)
    }
  }
  const adapters = [...candidates.values()]
  const isReady = (agent: Schema['Installed'] | undefined) => !!agent?.available && agent.auth_status !== 'needs_login'
  if (!current || !previous || !fields) return <QueryStatus {...details} />
  const stale = conflict || (draft !== undefined && draft.version !== current.version)
  const validCwd = absoluteDirectory(fields.cwd)
  const changed = fields.mode !== previous.mode || fields.mode === 'acp' &&
    (fields.device !== previous.device || fields.agent !== previous.agent || fields.cwd.trim() !== previous.cwd)
  const valid = fields.mode === 'native' || (!!selectedDevice && agents.isSuccess && isReady(candidates.get(fields.agent)) && validCwd)

  function edit(update: Partial<Fields>) {
    if (!fields || !current) return
    setDraft({ fields: { ...fields, ...update }, version: draft?.version ?? current.version })
    setSaved(false)
    state.setError(null)
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!draft || !fields || stale || !changed || !valid || !details.isSuccess) return
    const runtime: Runtime = fields.mode === 'native' ? { kind: 'native' }
      : { kind: 'acp', device_id: fields.device, agent: fields.agent, cwd: fields.cwd.trim() }
    void state.action(async () => {
      const result = await api.PATCH('/v1/bots/{bot_id}', {
        params: { path: { bot_id: botId } }, body: { version: draft.version, runtime },
      })
      if (result.response.status === 409) {
        setConflict(true)
        await details.refetch()
        return
      }
      const updated = responseData(result)
      client.setQueryData(detailOptions.queryKey, old => old && old.version > updated.version ? old : updated)
      client.setQueryData(botsQuery(user).queryKey, old => old?.map(bot =>
        bot.id === botId && bot.version <= updated.version ? updated : bot))
      void client.invalidateQueries({ queryKey: botsQuery(user).queryKey })
      setDraft(undefined)
      setSaved(true)
    })
  }

  function reload() {
    void state.action(async () => {
      const latest = await details.refetch({ throwOnError: true })
      if (!latest.data) return
      setDraft(undefined)
      setConflict(false)
      setSaved(false)
    })
  }

  const modeLabel = zh ? '运行方式' : 'Runtime'
  const deviceLabel = zh ? '执行设备' : 'Execution device'
  const agentLabel = zh ? 'ACP 适配器' : 'ACP adapter'
  const directoryLabel = zh ? '工作目录' : 'Working directory'
  return <form className={ui.form} onSubmit={submit}>
    <QueryStatus {...details} />
    <label className={ui.field}>{modeLabel}
      <select aria-label={modeLabel} value={fields.mode} disabled={state.busy} onChange={event => {
        const mode = event.target.value === 'acp' ? 'acp' : 'native'
        edit({ mode, device: fields.device || (mode === 'acp' ? preferredDevice ?? '' : '') })
      }}>
        <option value="native">{zh ? '原生（模型服务）' : 'Native (model service)'}</option>
        <option value="acp">{zh ? 'ACP（设备上的代理）' : 'ACP (device agent)'}</option>
      </select>
    </label>
    {fields.mode === 'acp' && <>
      <label className={ui.field}>{deviceLabel}
        <select aria-label={deviceLabel} value={fields.device} required disabled={state.busy}
          onChange={event => edit({ device: event.target.value, agent: '', cwd: '' })}>
          <option value="">{zh ? '选择设备' : 'Select a device'}</option>
          {!!fields.device && !selectedDevice && <option value={fields.device} disabled>
            {zh ? '当前设备不在可用列表中' : 'The saved device is unavailable'}
          </option>}
          {devices.map(device => <option key={device.id} value={device.id}>{device.name} · {t('devices.status.' + device.status)}</option>)}
        </select>
      </label>
      {selectedDevice && <QueryStatus {...agents} />}
      <label className={ui.field}>{agentLabel}
        <select aria-label={agentLabel} value={fields.agent} required disabled={state.busy || !selectedDevice}
          onChange={event => edit({ agent: event.target.value })}>
          <option value="">{zh ? '选择已检测到的 ACP 代理' : 'Select a detected ACP agent'}</option>
          {!!fields.agent && !candidates.has(fields.agent) && <option value={fields.agent} disabled>
            {fields.agent} · {zh ? '未检测到' : 'Not detected'}
          </option>}
          {adapters.map(agent => <option key={agent.adapter} value={agent.adapter} disabled={!isReady(agent)}>
            {agent.adapter}{agent.auth_status === 'needs_login' ? zh ? ' · 需登录' : ' · Sign-in needed'
              : !agent.available ? zh ? ' · 不可用' : ' · Unavailable' : ''}
          </option>)}
        </select>
      </label>
      {agents.isSuccess && selectedDevice && !adapters.some(isReady) && <p className={ui.meta}>
        {zh ? '此设备未上报可用的 ACP 代理。' : 'This device has not reported an available ACP agent.'}
      </p>}
      <Input label={directoryLabel} aria-label={directoryLabel} value={fields.cwd} required maxLength={1024}
        disabled={state.busy} aria-describedby={hintId} aria-invalid={!!fields.cwd && !validCwd || undefined}
        onChange={event => edit({ cwd: event.target.value })} />
      <p id={hintId} className={ui.meta}>{zh ? '填写执行设备上的绝对路径，例如 /srv/project 或 C:\\Projects\\app。路径不能包含 ..。'
        : 'Use an absolute path on the execution device, such as /srv/project or C:\\Projects\\app. Do not include .. segments.'}</p>
    </>}
    {stale && <p role="alert" className={ui.error}>{zh ? 'Bot 设置已更改。请载入最新设置后再保存。'
      : 'The bot settings changed. Load the latest settings before saving.'}</p>}
    <ActionError error={state.error} />
    {saved && <p role="status" className={ui.meta}>{zh ? '运行方式已保存。' : 'Runtime saved.'}</p>}
    <div className={ui.actions}>
      <button className={ui.primary} disabled={state.busy || stale || !changed || !valid || !details.isSuccess}>
        {zh ? '保存运行方式' : 'Save runtime'}
      </button>
      {stale && <button type="button" className={ui.button} disabled={state.busy} onClick={reload}>
        {zh ? '载入最新设置' : 'Load latest settings'}
      </button>}
    </div>
  </form>
}
