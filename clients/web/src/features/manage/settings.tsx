import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { ArrowLeft, BookOpen, CalendarDays, Globe, GraduationCap, Plus, Search, Settings2, X } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useDefaults } from '../surfaces/items'
import { Appearance } from '../../ui/theme'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { deviceList } from '../devices/list'
import { Strip } from '../layouts/controls'
import { defaultKey, preferredIndex, studioPresets } from '../surfaces/presets'
import { NewWorkspace } from '../surfaces/new-workspace'
import { questionsQuery } from '../memory/data'
import { useWorkbench } from '../workbench/layout'
import { botsQuery } from '../workbench/queries'
import Hub from './hub'
import { Bots, Library, LocalAgents } from './resources'
import type { Destination, Section } from './tab'
import s from './settings.module.css'

const Providers = lazy(() => import('../providers/page').then(m => ({ default: m.ProvidersPage })))
const Models = lazy(() => import('../providers/models').then(m => ({ default: m.ModelsPage })))
const Usage = lazy(() => import('../usage/page').then(m => ({ default: m.UsagePage })))
const Devices = lazy(() => import('../devices/pages').then(m => ({ default: m.DeviceListPage })))
const Automations = lazy(() => import('../panels/page').then(m => ({ default: m.AutomationsPage })))
const Security = lazy(() => import('../account/security').then(m => ({ default: m.SecurityPage })))
const Admin = lazy(() => import('../admin/pages').then(m => ({ default: m.AdminPage })))

function Preferences() {
  const { t, i18n } = useTranslation()
  const { companion } = useWorkbench()
  const zh = i18n.language.startsWith('zh')
  return <div className={s.preferences}>
    <div>{t('start.appearance')}<Appearance /></div>
    <label>{zh ? '显示桌面助手' : 'Show assistant'}
      <input type="checkbox" checked={!companion.prefs.hidden} onChange={companion.toggle} /></label>
  </div>
}

function Defaults({ space }: { space: NonNullable<Destination['space']> }) {
  const { profile } = useViewer()
  const { settings } = useWorkbench()
  const zh = useTranslation().i18n.language.startsWith('zh')
  const list = studioPresets(space, !!useQuery(workspaceFeatures).data?.memory, zh)
  const prefs = useDefaults(space)
  const bots = useQuery(botsQuery(profile.user_id))
  const index = prefs.layout ?? preferredIndex(profile.user_id, space)
  function save(layout: number, speaker: string) {
    void prefs.save({ title: 'Mantle · ' + space, layout, speaker }, prefs.record, () => {
      try { localStorage.setItem(defaultKey(profile.user_id, space), String(layout)) } catch { /* Cloud saved */ }
    })
  }
  const busy = !prefs.query.isSuccess || prefs.action.busy
  return <section className={s.defaults}>
    <QueryStatus {...prefs.query} /><ActionError error={prefs.action.error} />
    <label>
      <span>{zh ? '默认布局' : 'Default layout'}
        <small>{zh ? '随账号同步。优先恢复上次保存的自定义布局。' : 'Synced to your account. Saved custom layouts take priority.'}</small>
      </span>
      <select value={index} disabled={busy} onChange={e => save(Number(e.target.value), prefs.speaker ?? '')}>
        {list.map((item, i) => <option key={item.name} value={i}>{item.name}</option>)}
      </select>
    </label>
    <label><span>{zh ? '默认助手' : 'Default assistant'}
      <small>{zh ? '下次进入时生效。未加入当前项目的 Bot 会自动跳过。' : 'Applies next visit. Only project members can be selected in a project.'}</small></span>
      <select disabled={busy || !bots.isSuccess} value={prefs.speaker ?? ''} onChange={e => save(index, e.target.value)}>
        <option value="">{zh ? '群聊' : 'Group chat'}</option>
        {bots.data?.map(bot => <option key={bot.id} value={bot.id}>{bot.name}</option>)}
      </select>
    </label>
    {prefs.action.busy && <small role="status">{zh ? '同步中…' : 'Syncing…'}</small>}
    <div><span>{zh ? '模型与供应商' : 'Models and providers'}<small>{zh ? '账号共用，单个 Bot 可在成员设置中选择模型。' : 'Shared account defaults. Models can also be selected per bot.'}</small></span>
      <button onClick={() => settings.open({ view: 'models' })}>{zh ? '全局设置' : 'Global settings'}</button></div>
    <div><span>{zh ? '成员与能力' : 'Members and capabilities'}<small>{zh ? '按项目或个人范围管理 Bot 和权限。' : 'Manage bots and permissions by project or personal scope.'}</small></span>
      <button onClick={() => settings.open({ view: 'bots', space, scope: settings.page?.scope })}>{zh ? '管理 Bot' : 'Manage bots'}</button></div>
  </section>
}

function Body({ page }: { page: Destination }) {
  const { t } = useTranslation()
  const { settings } = useWorkbench()
  switch (page.view) {
    case 'defaults': return page.space && <Defaults space={page.space} />
    case 'agents': return <LocalAgents />
    case 'bots': return <Bots initial={page.bot} />
    case 'memory':
    case 'channels':
    case 'connectors': return <Hub key={page.scope} initial={page.view} scope={page.scope} />
    case 'library': return <Library />
    case 'models': return <>
      <div className={s.subnav}>
        {(['providers', 'models'] as const).map(service => <button key={service}
          aria-pressed={(page.service ?? 'providers') === service}
          onClick={() => settings.open({ view: 'models', service })}>{t('m2.' + service)}</button>)}
      </div>
      {page.service === 'models' ? <Models embedded /> : <Providers embedded />}
    </>
    case 'usage': return <Usage embedded />
    case 'devices': return <Devices />
    case 'automation': return <Automations key={page.bot} embedded initialBot={page.bot} />
    case 'preferences': return <Preferences />
    case 'security': return <Security />
    case 'admin': return <Admin />
  }
}

export default function Settings({ page }: { page: Destination }) {
  const { settings, recent } = useWorkbench()
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { profile } = useViewer()
  const user = profile.user_id
  const features = useQuery(workspaceFeatures)
  const bots = useQuery(botsQuery(user))
  const devices = useInfiniteQuery(deviceList(user))
  const pending = useQuery({ ...questionsQuery(user), enabled: !!features.data?.memory })
  const [filter, search] = useState('')
  const back = useRef<HTMLButtonElement>(null)
  const [adding, add] = useState(false)
  const scopes = [
    [undefined, Globe, '全局', 'Global'], ['research', BookOpen, '科研', 'Research'],
    ['learning', GraduationCap, '学习', 'Learning'], ['daily', CalendarDays, '个人日常', 'Daily'],
  ] as const
  const labels: Record<Section, string> = {
    defaults: zh ? '概览与默认' : 'Overview and defaults',
    agents: zh ? '本地代理' : 'Local agents', models: zh ? '模型与供应商' : 'Models & providers',
    bots: zh ? 'Bot' : 'Bots', memory: t('memory.nav'), library: t('library.title'),
    connectors: zh ? '连接器' : 'Connectors', channels: t('channels.title'),
    automation: t('auto.nav'), devices: t('devices.title'), usage: t('m2.usage'),
    security: zh ? '安全与令牌' : 'Security & tokens', admin: t('admin.title'),
    preferences: zh ? '外观与助手' : 'Appearance & assistant',
  }
  const groups: [string, Section[]][] = page.space ? [
    [zh ? '常规' : 'General', ['defaults']],
    [zh ? '成员与能力' : 'Members and capabilities', ['bots', 'connectors', 'automation']],
    [zh ? '数据' : 'Data', ['memory', 'library']],
    [zh ? '通知与消耗' : 'Notifications and usage', ['channels', 'usage']],
  ] : [
    [zh ? '账号' : 'Account', ['security', 'preferences']],
    [zh ? '连接' : 'Connections', ['channels', 'models', 'connectors', 'agents', 'devices']],
    [zh ? '总览' : 'Overview', ['bots', 'automation', 'memory', 'library', 'usage']],
    [zh ? '实例（管理员）' : 'Instance administration', ['admin']],
  ]
  function navigate(view: Section, space = page.space) {
    settings.open({ view, space, scope: space === 'research' && recent.space === 'research' ? recent.scope : undefined })
    search('')
  }
  function switchScope(space: Destination['space']) {
    if (space === page.space) return
    const common = ['bots', 'memory', 'library', 'channels', 'connectors', 'usage', 'automation'].includes(page.view)
    if (space) navigate(common ? page.view : 'defaults', space)
    else { settings.open({ view: common ? page.view : 'security' }); search('') }
  }
  const visible = (key: Section) => {
    if (key === 'admin') return profile.is_admin
    if (key === 'memory') return !!features.data?.memory
    if (key === 'automation') return !!features.data?.approvals
    return true
  }
  const terms: Partial<Record<Section, string>> = {
    agents: 'ACP Codex Claude Code OpenCode Agent', connectors: 'Webhook MCP',
    channels: '通知 推送 摘要 规则 QQ Telegram email', preferences: 'theme 主题 深色 桌宠',
    models: 'model provider 服务 模型 密钥 API', security: 'token 密码 口令 安全 账户',
  }
  const pages = groups.flatMap(([name, list]) => {
    const keys = list.filter(key => visible(key) &&
      [labels[key], name, terms[key], key].join(' ').toLowerCase().includes(filter.trim().toLowerCase()))
    return keys.length ? [{ name, keys }] : []
  })
  const count = devices.data?.pages.flatMap(p => p.items).filter(d => !('revoked_at' in d && d.revoked_at)).length
  const badges: Partial<Record<Section, string | number>> = {
    bots: bots.data?.length, devices: count && count + (devices.hasNextPage ? '+' : ''),
    memory: pending.data?.length && pending.data.length + (zh ? ' 待确认' : ' pending'),
    admin: zh ? '管理员' : 'Admin',
  }
  useEffect(() => {
    if (settings.active) back.current?.focus({ preventScroll: true })
  }, [settings.active])
  const title = labels[page.view]
  return <div className={s.shell} data-mantle-workspace data-settings={page.view}>
    <header className={s.scopeBar}>
      <strong><Settings2 size={16}/>{t('m2.settings')}</strong>
      <nav aria-label={zh ? '设置范围' : 'Settings scope'}>
        {scopes.map(([space, Icon, cn, en]) => <button key={cn} aria-pressed={space === page.space} onClick={() => switchScope(space)}>
          <Icon size={15}/>{zh ? cn : en}
        </button>)}
        <button aria-label={zh ? '新建工作面' : 'New workspace'} onClick={() => add(true)}><Plus size={16}/></button>
      </nav>
      <button onClick={settings.close} aria-label={t('commands.close')}><X size={17}/></button>
    </header>
    {adding && <NewWorkspace initial={page.space ?? 'research'} close={() => add(false)} />}
    <aside className={s.sidebar} aria-label={zh ? '设置分类' : 'Settings categories'}>
      <label><Search size={14} /><input type="search" aria-label={zh ? '搜索设置' : 'Find settings'}
        placeholder={zh ? '搜索设置' : 'Find settings'} value={filter} onChange={event => search(event.target.value)}
        onKeyDown={event => {
          if (event.key === 'Escape') search('')
          if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
            const key = pages[0]?.keys[0]
            if (key) { navigate(key) }
          }
        }} /></label>
      {pages.map(group => <section key={group.name}>
        <h2>{group.name}</h2>
        {group.keys.map(key => <button key={key} aria-current={key === page.view ? 'page' : undefined}
          onClick={() => { navigate(key) }}>
          {labels[key]}{!!badges[key] && <small>{badges[key]}</small>}
        </button>)}
      </section>)}
      {!pages.length && <p>{t('layouts.noMatch')}</p>}
    </aside>
    <div className={s.main}>
      <header className={s.tabs}>
        <div><Settings2 size={14} /><strong><span>{t('m2.settings')}</span><span className={s.detail}> · {title}</span></strong>
          <button aria-label={t('layouts.close', { name: t('m2.settings') })} onClick={settings.close}><X size={14} /></button>
        </div>
        <button ref={back} title={t('start.back')} aria-label={t('start.back')} onClick={settings.leave}>
          <ArrowLeft size={14} /><span>{recent.panel ?? t('start.back')}</span>
        </button>
      </header>
      <select className={s.mobile} aria-label={zh ? '设置分类' : 'Settings categories'} value={page.view}
        onChange={event => navigate(event.target.value as Section)}>
        {groups.map(([name, keys]) => <optgroup label={name} key={name}>
          {keys.filter(visible).map(key => <option key={key} value={key}>{labels[key]}</option>)}
        </optgroup>)}
      </select>
      <main className={s.scroll} key={(page.space ?? 'global') + page.view}>
        <div className={s.body}>
          {!['security', 'admin', 'memory', 'devices'].includes(page.view) && <h1>{title}</h1>}
          {page.space && ['usage', 'channels', 'connectors', 'automation'].includes(page.view) &&
            <p className={s.sharedNote}>{zh ? '此项使用账号的全局设置，更改会影响所有工作面。' : 'Shared account settings. Changes apply to all workspaces.'}</p>}
          <Suspense fallback={<p role="status">{t('loading')}</p>}>
            {visible(page.view) ? <Body page={page} /> : <p>{t('layouts.unavailable')}</p>}
          </Suspense>
        </div>
      </main>
    </div>
    <Strip minimal />
  </div>
}
