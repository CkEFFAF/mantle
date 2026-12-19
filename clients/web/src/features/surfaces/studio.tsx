import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Bell, BookOpen, CalendarDays, Check, Clock3, Zap, GraduationCap, Grid2X2, MessageSquare, PanelLeft, PanelRight, Plus, Settings2, Users } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { useWorkbench, BotAvatar } from '../workbench/layout'
import { useUnread } from '../workbench/mobile-tabs'
import { tasksQuery } from '../workbench/queries'
import type { Context } from '../layouts/panels'
import type { SidebarState } from '../layouts/page'
import { ArchiveButton } from '../conversations/archive'
import { TaskCard } from '../tasks/page'
import { useDesk } from './desk'
import { usePending } from './tools'
import { useRoutines } from './navigation'
import s from './studio.module.css'

const Pending = lazy(() => import('../companion/quick-feed').then(m => ({ default: m.Pending })))
const Notices = lazy(() => import('../companion/quick-feed').then(m => ({ default: m.Notices })))
const Group = lazy(() => import('./views').then(m => ({ default: m.Group })))
const QuickChat = lazy(() => import('../companion/quick-chat').then(m => ({ default: m.QuickChat })))

const surfaces = [
  ['research', BookOpen, '科研', 'Research', '论文与实验', 'Papers and experiments'],
  ['learning', GraduationCap, '学习', 'Learning', '阅读 · 图解 · 知识网', 'Reading · Visuals · Map'],
  ['daily', CalendarDays, '个人日常', 'Daily', '日历 · 目标 · 待办', 'Calendar · Goals · Tasks'],
] as const

export function Spaces({ ctx, collapsed = false, named }: { ctx: Context; collapsed?: boolean; named?: string }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  return <nav className={s.spaces} data-compact={collapsed || undefined}>
    {surfaces.map(([space, Icon, cn, en, sub, hint]) => {
      const active = ctx.space === space && !named
      const label = zh ? cn : en
      return <Link key={space} to="/workspace" search={{ space }} data-active={active} title={label}>
        <i><Icon size={17} /></i>
        {collapsed ? <span>{label}</span> : <>
          <span><b>{label}</b><small>{space === 'research' && ctx.scope && active ? ctx.name + ' · ' : ''}{zh ? sub : hint}</small></span>
          {active && <Check size={15} />}
        </>}
      </Link>
    })}
  </nav>
}

export function CompactSide({ ctx, toggle }: SidebarState & { ctx: Context }) {
  const { settings } = useWorkbench()
  const { t, i18n } = useTranslation()
  return <aside className={s.rail}>
    <button onClick={toggle} aria-label={i18n.language.startsWith('zh') ? '展开左栏' : 'Expand sidebar'}><PanelLeft size={18} /></button>
    <Spaces ctx={ctx} collapsed />
    <button onClick={() => settings.open()} aria-label={t('m2.settings')}><Settings2 size={18} /></button>
  </aside>
}

export function Tools({ ctx }: { ctx: Context }) {
  const { settings } = useWorkbench()
  const features = useQuery(workspaceFeatures).data
  const { profile } = useViewer()
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const items = [
    ['memory', '记忆', 'Memory', features?.memory], ['bots', 'Bot', 'Bots', true],
    ['channels', '通道', 'Channels', true], ['models', '模型', 'Models', true],
    ['library', '资料库', 'Library', true], ['admin', '管理', 'Admin', profile.is_admin],
  ] as const
  const space = ctx.space !== 'home' ? ctx.space : undefined
  return <footer className={s.tools}>
    <button onClick={() => settings.open(space ? { view: 'defaults', space, scope: ctx.scope } : { view: 'preferences' })} title={t('m2.settings')}>
      <Grid2X2 size={16} />{zh ? '全部工具' : 'All tools'}
    </button>
    <button className={s.gear} aria-label={t('m2.settings')} onClick={() => settings.open()}><Settings2 size={15} /></button>
    <div>{items.map(([view, cn, en, enabled]) => enabled && <button key={view}
      onClick={() => settings.open(view === 'bots' || view === 'library' ? { view, scope: ctx.scope, space } : { view })}>{zh ? cn : en}</button>)}</div>
  </footer>
}

function useActivity(ctx: Context) {
  const user = useViewer().profile.user_id
  const query = useQuery({ ...tasksQuery(user, ctx.scope ? { scope: ctx.scope } : {}), refetchInterval: 30000 })
  const tasks = (query.data ?? []).filter(item => ['queued', 'running', 'waiting', 'paused'].includes(item.status))
  return { query, tasks }
}

export function Members({ ctx }: { ctx: Context }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { openTool, settings } = useWorkbench()
  const { tasks } = useActivity(ctx)
  const { speak, speaker, chats, select, active } = useDesk()
  const routines = useRoutines().data ?? []
  const group = zh ? '群聊' : 'Group chat'
  // Trigger kinds → prototype badges: schedule = 定时, absence = 提醒, event / webhook = 事件唤醒.
  const badges = (botId: string) => {
    const counts = { schedule: 0, remind: 0, event: 0 }
    for (const row of routines) {
      if (row.bot_id !== botId || !row.enabled) continue
      if (row.kind === 'schedule') counts.schedule++
      else if (row.kind === 'absence') counts.remind++
      else if (row.kind === 'event' || row.kind === 'webhook') counts.event++
    }
    const names = { schedule: zh ? '定时' : 'Scheduled', remind: zh ? '提醒' : 'Reminders', event: zh ? '事件唤醒' : 'Events' }
    const kinds = (['schedule', 'remind', 'event'] as const).filter(kind => counts[kind])
    if (!kinds.length) return null
    const label = kinds.map(kind => names[kind] + ' ' + counts[kind]).join(' · ')
    return <span className={s.auto} role="img" aria-label={label} title={label}>
      {kinds.map(kind => <i key={kind} data-kind={kind}>{kind === 'schedule' ? <Clock3 size={9}/> : kind === 'remind' ? <Bell size={9}/> : <Zap size={9}/>}{counts[kind]}</i>)}
    </span>
  }
  const name = surfaces.find(([id]) => id === ctx.space)
  return <section className={s.members}>
    <h2>{zh ? '群组' : 'Groups'} · {name ? name[zh ? 2 : 3] : ctx.name}
      <button onClick={() => openTool({ view: 'create', scope: ctx.bot ? undefined : ctx.scope })}>
        <Plus size={13}/>{zh ? '创建 Bot' : 'New bot'}
      </button>
    </h2>
    <button className={s.member} aria-pressed={!speaker} onClick={() => speak()}>
      <i><Users size={17}/></i><span><b>{active?.title || ctx.name + ' ' + group}</b>
        <small>{ctx.bots.map(bot => bot.name).join(zh ? '、' : ', ') || (zh ? '选择成员开始对话' : 'Choose participants')}</small></span>
    </button>
    {ctx.bots.map(bot => {
      const task = tasks.find(row => row.bot_id === bot.id)
      return <div key={bot.id} className={s.member} data-active={speaker === bot.id}>
        <button aria-label={t('m2.botSettings.edit') + ' · ' + bot.name} onClick={() => settings.open({ view: 'bots', bot: bot.id, scope: ctx.scope, space: ctx.space === 'home' ? undefined : ctx.space })}>
          <BotAvatar bot={bot} working={task?.status === 'running'} />
        </button>
        <button onClick={() => speak(bot.id)}>
          <b>{bot.name}{badges(bot.id)}</b><small>{task?.title || t('m2.botSettings.' + bot.status)}</small>
        </button>
      </div>
    })}
    {chats.length > 0 && <details><summary>{t('start.recent')}</summary>
      {chats.map(chat => <button key={chat.id} className={s.member} onClick={() => { select(chat.id); speak() }}>
        <MessageSquare size={15}/>{chat.title || t('m2.unnamed')}
      </button>)}
    </details>}
  </section>
}

export function ConversationSide({ ctx }: { ctx: Context }) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const approvals = !!useQuery(workspaceFeatures).data?.approvals
  const pending = usePending(user, approvals)
  const unread = useUnread(user).data ?? 0
  const { tasks, query } = useActivity(ctx)
  const { active, speaker, open, narrow, expand, section, switchSection, speak, select, chats } = useDesk()
  const bot = ctx.bots.find(member => member.id === speaker)
  const [suggestion, suggest] = useState<{ id: string; text: string }>()
  const tabs = [
    ['chat', zh ? '对话' : 'Chat', 0], ['pending', zh ? '待处理' : 'Pending', (pending.data?.length ?? 0) + unread],
    ['tasks', zh ? '进行中' : 'Ongoing', tasks.length],
  ] as const
  const room = ctx.space === 'daily' ? zh ? '日常' : 'Daily' : ctx.name
  const title = bot?.name || active?.title || room + (zh ? ' 群聊' : ' chat')
  const toggle = open ? zh ? '收起助手' : 'Collapse assistant' : zh ? '展开助手' : 'Expand assistant'
  return <aside className={s.chat} data-chat-side="" data-open={open} data-drawer={narrow || undefined} aria-label={zh ? '助手' : 'Assistant'}>
    <header>
      {open && <>{bot ? <BotAvatar bot={bot} /> : <i className={s.groupIcon}><MessageSquare size={15}/></i>}
        <span><b>{title}</b><small>{bot ? t('m2.botSettings.' + bot.status) : ctx.bots.map(b => b.name).join(' · ')}</small></span>
        <ArchiveButton />
        {!bot && !!chats.length && <button onClick={() => select('')} title={t('m2.newConversation')} aria-label={t('m2.newConversation')}><Plus size={16}/></button>}
      </>}
      <button aria-label={toggle} title={toggle} aria-expanded={open} onClick={() => expand(!open)}><PanelRight size={18}/></button>
    </header>
    <nav>{tabs.map(([id, name, count]) => <button key={id} aria-pressed={open && section === id}
      onClick={() => { expand(true); switchSection(id) }}>{name}{count > 0 && <em>{count}</em>}</button>)}</nav>
    <Suspense fallback={<p>{t('loading')}</p>}>
      <div hidden={!open || section !== 'chat'} className={s.conversation}>
        <div className={s.context}>{zh ? '助手能看到' : 'Assistant sees'} <span>{ctx.space === 'learning' ? zh ? '学习收纳' : 'Study' : ctx.space === 'daily' ? zh ? '今天的日程和待办' : 'Today' : ctx.name}</span></div>
        {bot ? <QuickChat key={bot.id + (suggestion?.id === bot.id ? suggestion.text : '')} bot={bot} project={ctx.bot ? undefined : ctx.scope}
          draft={suggestion?.id === bot.id ? suggestion.text : undefined} /> : <Group workspace={ctx} />}
      </div>
      {open && section === 'pending' && <div className={s.feed}>
        {approvals && <Pending members={ctx.bots} edit={(id, text) => { suggest({ id, text }); speak(id) }} />}
        <Notices members={ctx.bots} dismiss={() => expand(false)} />
      </div>}
      {open && section === 'tasks' && <div className={s.feed}>
        <QueryStatus {...query} />
        {query.isSuccess && !tasks.length && <p>{zh ? '没有进行中的任务' : 'No active tasks'}</p>}
        {tasks.map(task => <TaskCard key={task.id} task={task} compact bot={ctx.bots.find(b => b.id === task.bot_id)} />)}
        <Link to="/tasks">{zh ? '全部任务' : 'All tasks'}</Link>
      </div>}
    </Suspense>
  </aside>
}
