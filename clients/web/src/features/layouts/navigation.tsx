import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { CalendarDays, GraduationCap, Microscope, PanelsTopLeft, Settings2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Brand } from '../../ui/brand'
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

export function Activity({ bots, ctx }: Pick<Directory, 'bots' | 'ctx'>) {
  const { t, i18n } = useTranslation()
  const { companion } = useWorkbench()
  const { profile } = useViewer()
  const tasks = useQuery({ ...tasksQuery(profile.user_id), enabled: bots.length > 0 })
  const active = tasks.data?.filter(task => ['running', 'waiting', 'queued'].includes(task.status)) ?? []
  return <>
    {bots.map(bot => ({ bot, task: active.find(task => task.bot_id === bot.id) }))
      .sort((a, b) => Number(!!b.task) - Number(!!a.task))
      .map(({ bot, task }) => <div key={bot.id} className={styles.bot} data-current={ctx.scope === bot.scope_id}>
        <button type="button" aria-label={(i18n.language.startsWith('zh') ? '查看资料 · ' : 'Bot profile · ') + bot.name}
          onClick={() => companion.open(bot.id)}><BotAvatar bot={bot} working={task?.status === 'running'} /></button>
        <Link to="/workspace" search={{ scope: bot.scope_id }}>
          <strong>{bot.name}</strong><small>{task?.title ?? t('m2.botSettings.' + bot.status)}</small>
        </Link>
      </div>)}
  </>
}
