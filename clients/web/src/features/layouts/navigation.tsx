import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { CalendarDays, GraduationCap, Microscope, PanelsTopLeft, Plus, Settings2, Users } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Brand } from '../../ui/brand'
import { Loading } from '../../ui/workspace'
import { ArchiveButton } from '../conversations/archive'
import { AutoBadge } from '../surfaces/navigation'
import { ProfileButton } from '../surfaces/tools'
import { useViewer } from '../auth/viewer'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { tasksQuery } from '../workbench/queries'
import type { Directory, SidebarState } from './page'
import styles from './navigation.module.css'

export function Rail({ sidebar, configuring = false }: { sidebar?: SidebarState; configuring?: boolean }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { settings } = useWorkbench()
  const hint = t(sidebar?.collapsed ? 'start.expand' : 'start.collapse')
  return <nav className={styles.rail} aria-label={t('workspace.navigation')}>
    <Link to="/workspace" search={{ view: 'live' }} aria-label="Mantle"><Brand compact /></Link>
    {configuring ? null : sidebar ? <button aria-expanded={!sidebar.collapsed} title={hint} aria-label={(zh ? '工作面' : 'Spaces') + ' · ' + hint}
      aria-controls={sidebar.collapsed ? undefined : 'workspace-sidebar'} onClick={sidebar.toggle} data-current={!sidebar.collapsed}>
      <PanelsTopLeft />{zh ? '工作面' : 'Spaces'}
    </button> : <Link to="/workspace" search={{ view: 'live' }} title={t('start.back')}>
      <PanelsTopLeft />{zh ? '工作面' : 'Spaces'}
    </Link>}
    {(!sidebar || sidebar.collapsed) && <>
      {([['research', Microscope, zh ? '科研' : 'Research'], ['daily', CalendarDays, zh ? '个人日常' : 'Daily'],
        ['learning', GraduationCap, zh ? '学习' : 'Learning']] as const).map(([space, Icon, name]) =>
        <Link key={space} to="/workspace" search={{ space }} title={name} aria-label={name}
          onClick={() => settings.leave()}><Icon /></Link>)}
    </>}
    <button className={styles.settings} data-current={configuring} aria-label={t('m2.settings')} title={t('m2.settings')}
      onClick={() => configuring ? settings.leave() : settings.open()}><Settings2 /></button>
    <div className={styles.profile}><ProfileButton /></div>
  </nav>
}

// Overview sidebar (prototype 「总览」): what each bot is doing right now, then recent conversations.
export function Activity({ bots, ctx }: Pick<Directory, 'bots' | 'ctx'>) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { companion, openNew, openTool } = useWorkbench()
  const { profile } = useViewer()
  const tasks = useQuery({ ...tasksQuery(profile.user_id), enabled: bots.length > 0, refetchInterval: 30_000 })
  const active = tasks.data?.filter(task => ['running', 'waiting', 'queued'].includes(task.status)) ?? []
  const rows = bots.map(bot => ({ bot, task: active.find(task => task.bot_id === bot.id) }))
    .sort((a, b) => Number(!!b.task) - Number(!!a.task))
  const busy = rows.filter(row => row.task).length
  const chats = ctx.chats.slice(0, 6)
  return <>
    <section className={styles.block}>
      <h3>{zh ? '正在运行' : 'Running now'}{busy > 0 && <em>{busy}</em>}
        <button type="button" onClick={() => openTool({ view: 'create', scope: ctx.scope })}><Plus size={13} />{zh ? '创建 Bot' : 'New bot'}</button></h3>
      {tasks.isPending && bots.length > 0 && <Loading lines={2} compact />}
      {rows.map(({ bot, task }) => <div key={bot.id} className={styles.bot} data-current={ctx.scope === bot.scope_id} data-state={task?.status}>
        <button type="button" aria-label={(zh ? '查看资料 · ' : 'Bot profile · ') + bot.name}
          onClick={() => companion.open(bot.id)}><BotAvatar bot={bot} working={task?.status === 'running'} /></button>
        <Link to="/workspace" search={{ scope: bot.scope_id }}>
          <strong>{bot.name}<AutoBadge bot={bot.id} /></strong>
          <small>{task ? (task.status === 'waiting' ? (zh ? '等你：' : 'Waiting: ') : '') + task.title
            : t('m2.botSettings.' + bot.status) + (zh ? ' · 空闲' : ' · idle')}</small>
        </Link>
        {task?.status === 'running' && <i className={styles.pulse} aria-hidden="true" />}
      </div>)}
      {!bots.length && <p className={styles.hint}>{zh ? '还没有 Bot。建一个，让它替你读论文、跑实验或整理日程。' : 'No bots yet.'}</p>}
    </section>
    <section className={styles.block}>
      <h3>{zh ? '会话' : 'Conversations'}{ctx.chats.length > 0 && <em>{ctx.chats.length}</em>}
        <button type="button" onClick={() => openNew()}><Plus size={13} />{zh ? '新建' : 'New'}</button>
        {!ctx.scope && <ArchiveButton />}
      </h3>
      {chats.map(chat => {
        const bot = bots.find(item => chat.bot_ids.includes(item.id))
        return <Link key={chat.id} className={styles.chat} to="/workspace" search={{ scope: ctx.scope, space: ctx.space, open: 'chat:' + chat.id }}>
          {chat.bot_ids.length > 1 ? <i className={styles.group}><Users size={14} /></i> : <BotAvatar bot={bot} />}
          <span><strong>{chat.title || t('m2.unnamed')}</strong>
            <small>{chat.last_message_at ? when(chat.last_message_at, zh) : zh ? '还没有消息' : 'No messages yet'}</small></span>
        </Link>
      })}
      {!chats.length && <p className={styles.hint}>{zh ? '还没有会话。' : 'No conversations yet.'}</p>}
    </section>
  </>
}

function when(iso: string, zh: boolean) {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  const format = new Intl.RelativeTimeFormat(zh ? 'zh-CN' : 'en', { numeric: 'auto' })
  if (minutes < 60) return format.format(-Math.max(0, minutes), 'minute')
  if (minutes < 1440) return format.format(-Math.round(minutes / 60), 'hour')
  return format.format(-Math.round(minutes / 1440), 'day')
}
