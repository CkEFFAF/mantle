import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Pencil, Laptop, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import ui from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { BotForm } from '../bots/pages'
import { AgentInventory } from '../devices/agents'
import { deviceList } from '../devices/list'
import { Panel } from '../layouts/panels'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import type { Bot } from '../workbench/queries'
import { botsQuery, projectOptions, tasksQuery } from '../workbench/queries'
import { AgentRuntimeSettings } from './agent-runtime'
import s from './settings.module.css'

export function LocalAgents() {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { settings } = useWorkbench()
  const devices = useInfiniteQuery({ ...deviceList(useViewer().profile.user_id), refetchInterval: 30_000 })
  const rows = devices.data?.pages.flatMap(page => page.items)
    .filter(row => !('shared_by' in row) && !row.revoked_at) ?? []
  const [id, select] = useState('')
  const device = rows.find(row => row.id === id) ?? rows.find(row => row.status === 'online') ?? rows[0]
  return <>
    <p>{zh ? '查看设备上报的代理和运行记录。设备离线时显示最近一次检测结果。'
      : 'View reported agents and runs. Offline devices show the last inventory.'}</p>
    <QueryStatus {...devices} />
    <div className={s.choices}>
      {rows.map(row => <button key={row.id} aria-pressed={row.id === device?.id} data-online={row.status === 'online'}
        onClick={() => select(row.id)}><Laptop size={15} />{row.name}<small>{t('devices.status.' + row.status)}</small></button>)}
      {devices.hasNextPage && <button onClick={() => void devices.fetchNextPage()}>{t('panels.more')}</button>}
      <button onClick={() => settings.open({ view: 'devices' })}><Plus size={14} />{zh ? '管理设备' : 'Manage devices'}</button>
    </div>
    {device && <AgentInventory key={device.id} deviceId={device.id} detailed />}
    {!device && devices.isSuccess && <p>{zh ? '登记自己的设备后，即可查看本地代理。' : 'Register your own device to view its agents.'}</p>}
    <AgentRuntimeSettings devices={rows} preferredDevice={device?.id} />
  </>
}

function useScope() {
  const user = useViewer().profile.user_id
  const { settings } = useWorkbench()
  const projects = useQuery(projectOptions(user))
  const [chosen, choose] = useState(settings.page?.scope ?? (settings.page?.space && settings.page.space !== 'research' ? 'personal' : undefined))
  const project = projects.data?.find(row => row.id === chosen)
  return { user, projects, project, chosen, choose }
}

export function Library() {
  const { t, i18n } = useTranslation()
  const { user, projects, project, choose } = useScope()
  const bots = useQuery(botsQuery(user))
  return <>
    <QueryStatus {...projects} />
    {projects.data && <>
      <select className={s.scope} aria-label={t('memory.scope')} value={project?.id ?? ''} onChange={e => choose(e.target.value)}>
        <option value="">{t('memory.personal')}</option>
        {projects.data.map(row => <option key={row.id} value={row.id}>
          {row.title || row.id} · {i18n.language.startsWith('zh') ? '项目共享' : 'Shared project'}</option>)}
      </select>
      <Panel key={project?.id ?? user} id="library" ctx={{ scope: project?.id, bots: (bots.data ?? []).filter(row =>
        project ? row.projects.includes(project.id) : !row.projects.length), name: project?.title || t('memory.personal'), chats: [], memory: false }} />
    </>}
  </>
}

export function Bots({ initial }: { initial?: string }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { openTool } = useWorkbench()
  const { user, projects, project, chosen, choose } = useScope()
  const bots = useQuery(botsQuery(user))
  const [selected, select] = useState(initial)
  const personal = chosen === 'personal'
  const list = (bots.data ?? []).filter(bot => project ? bot.projects.includes(project.id) : !personal || !bot.projects.length)
  const bot = list.find(row => row.id === selected) ?? list[0]
  return <>
    <QueryStatus {...projects} /><QueryStatus {...bots} />
    <div className={s.actions}>
      <select aria-label={t('memory.scope')} value={project?.id ?? (personal ? 'personal' : '')} onChange={e => choose(e.target.value)}>
        <option value="">{t('memory.allScopes')}</option>
        <option value="personal">{t('memory.personal')}</option>
        {projects.data?.map(row => <option value={row.id} key={row.id}>{row.title || row.id} · {zh ? '项目' : 'Project'}</option>)}
      </select>
      <button className={ui.primary} onClick={() => openTool({ view: 'create', scope: project?.id })}>
        <Plus size={14} />{zh ? '新建 Bot' : 'Create bot'}</button>
    </div>
    {bots.isSuccess && !bot && <p>{zh ? '这个范围还没有 Bot。' : 'No bots in this scope.'}</p>}
    {bot && <div className={s.bots}>
      <div className={s.botList}>{list.map(row => <button key={row.id} aria-pressed={row.id === bot.id}
        onClick={() => select(row.id)}><BotAvatar bot={row} /><span>{row.name}<small>{row.role} · {t('m2.botSettings.' + row.status)}</small></span></button>)}</div>
      <BotDetails key={bot.id} bot={bot} projects={projects.data ?? []} />
    </div>}
  </>
}

function BotDetails({ bot, projects }: { bot: Bot; projects: { id: string; title?: string | null }[] }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { settings, openNew } = useWorkbench()
  const features = useQuery(workspaceFeatures)
  const user = useViewer().profile.user_id
  const devices = useInfiniteQuery(deviceList(user))
  const home = devices.data?.pages.flatMap(page => page.items).find(row => row.id === bot.home_device)
  const history = useQuery(tasksQuery(user, { bot: bot.id, limit: 3 }))
  const [editing, edit] = useState(false)
  const names = projects.filter(row => bot.projects.includes(row.id)).map(row => row.title || row.id)
  const runtime = bot.runtime?.kind === 'acp' ? 'ACP' : (zh ? '模型服务' : 'Model service')
  return <div className={s.card}>
    <div className={s.actions}>
      <strong>{bot.name}</strong>
      <small>{t('m2.botSettings.' + bot.status)}</small>
      <button className={ui.button} aria-expanded={editing} onClick={() => edit(!editing)}>
        <Pencil size={13} />{editing ? t('m2.cancel') : zh ? '编辑设置' : 'Edit settings'}</button>
    </div>
    {editing ? <BotForm bot={bot} onSaved={() => edit(false)} /> : <>
      <dl className={s.facts}>
        <div><dt>{zh ? '角色' : 'Role'}</dt><dd>{bot.role}</dd></div>
        <div><dt>{zh ? '运行方式' : 'Runtime'}</dt><dd>{runtime}{home ? ' · ' + home.name : ''}</dd></div>
        <div><dt>{zh ? '工作范围' : 'Scope'}</dt><dd>{bot.projects.length ? names.join(' · ') || t('m2.project') : t('memory.personal')}</dd></div>
        <div><dt>{t('m2.botSettings.maxRuns')}</dt><dd>{bot.max_concurrent_runs}</dd></div>
      </dl>
      {!!bot.instructions && <p className={s.instructions}>{bot.instructions}</p>}
      <div className={s.actions}>
        <button className={ui.button} onClick={() => openNew(bot.id)}>{t('m2.newConversation')}</button>
        {features.data?.memory && <button className={ui.button}
          onClick={() => settings.open({ view: 'memory', scope: bot.scope_id })}>{zh ? '私有记忆' : 'Private memory'}</button>}
        {features.data?.approvals && <>
          <button className={ui.button} onClick={() => settings.open({ view: 'automation', bot: bot.id })}>{t('auto.nav')}</button>
          <button className={ui.button} onClick={() => settings.open({ view: 'channels', scope: bot.scope_id })}>{t('channels.title')}</button>
        </>}
      </div>
      <h2>{zh ? '最近运行' : 'Recent runs'}</h2>
      <QueryStatus {...history} />
      {history.data?.length === 0 && <small>{t('start.noTasks')}</small>}
      {history.data?.filter(row => row.bot_id === bot.id).slice(0, 3).map(row =>
        <div className={s.run} key={row.id}><span>{row.title}</span><small>{t('m2.task.state.' + row.status)}</small></div>)}
    </>}
  </div>
}
