import { useQueries, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Activity, ArrowUpRight, BookOpen, ChartNoAxesColumn, FlaskConical, Laptop, LayoutGrid, MessageCircle, Plus } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { WeeklyNotice } from '../memory/weekly'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import type { Bot, Conversation } from '../workbench/queries'
import { conversationQuery } from '../workbench/queries'
import type { FixedPanel } from './tree'
import { fixedPanels, group, isTree } from './tree'
import styles from './layouts.module.css'

const Chat = lazy(() => import('../conversations/page').then((mod) => ({ default: mod.ConversationView })))
const Tasks = lazy(() => import('../tasks/page').then((mod) => ({ default: mod.TasksPage })))
const Experiments = lazy(() => import('../experiments/page').then((mod) => ({ default: mod.ExperimentsPage })))
const Usage = lazy(() => import('../usage/page').then((mod) => ({ default: mod.UsagePage })))
const Devices = lazy(() => import('../devices/pages').then((mod) => ({ default: mod.DeviceListPage })))
const Memory = lazy(() => import('../memory/page').then((mod) => ({ default: mod.DockedMemory })))

const icons = {
  overview: LayoutGrid, tasks: Activity, experiments: FlaskConical, devices: Laptop, usage: ChartNoAxesColumn, memory: BookOpen,
}
export function PanelIcon({ id }: { id: string }) {
  const Icon = fixedPanels.some((key) => key === id) ? icons[id as FixedPanel] : MessageCircle
  return <Icon aria-hidden size={16} />
}

export type Context = {
  scope?: string
  name: string
  bot?: Bot
  bots: Bot[]
  chats: Conversation[]
  memory: boolean
}

export function inContext(chat: Conversation, scope?: string, bot?: Bot) {
  return !chat.archived_at && (!scope || chat.scope_id === scope || !!bot && chat.bot_ids.includes(bot.id))
}

export function options(ctx: Context) {
  return [
    ...fixedPanels.filter((id) => id !== 'memory' || ctx.memory),
    ...ctx.chats.map((chat) => 'chat:' + chat.id),
  ]
}

export function useLabel(ctx: Context) {
  const { t } = useTranslation()
  return (id: string) => {
    if (fixedPanels.some((key) => key === id)) return t('layouts.' + id)
    const chat = ctx.chats.find((entry) => 'chat:' + entry.id === id)
    return chat ? chat.title || t('m2.unnamed') : t('layouts.unavailable')
  }
}

function Overview({ ctx, open }: { ctx: Context; open?: (id: string) => void }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { openNew } = useWorkbench()
  return <div className={styles.overview}>
    <div className={styles.welcome}>
      <h2>{ctx.scope ? ctx.name : t('m2.welcome', { name: profile.username })}</h2>
      <button className={styles.primary} onClick={() => openNew(ctx.bot?.id, ctx.bot ? undefined : ctx.scope)}><Plus size={15} />{t('m2.newConversation')}</button>
    </div>
    {ctx.memory && <WeeklyNotice user={profile.user_id} />}
    <div className={styles.listTitle}><h3>{t('m2.conversations')}</h3><span>{ctx.chats.length}</span></div>
    {ctx.chats.length === 0 && <p>{t('m2.noConversations')}</p>}
    {ctx.chats.slice(0, 8).map((chat) => {
      const title = <><BotAvatar bot={ctx.bots.find((item) => chat.bot_ids.includes(item.id))} />
        <span>{chat.title || t('m2.unnamed')}</span><ArrowUpRight size={15} /></>
      return open ? <button key={chat.id} className={styles.entry} onClick={() => open('chat:' + chat.id)}>{title}</button>
        : <Link key={chat.id} className={styles.entry} to="/p/$panel" params={{ panel: 'chat:' + chat.id }}
            search={{ scope: ctx.scope }}>{title}</Link>
    })}
    <div className={styles.listTitle}><h3>{t('m2.bots')}</h3>
      <Link to="/bots/new"><Plus size={14} />{t('m2.newBot')}</Link>
    </div>
    {ctx.bots.length === 0 && <p>{t('m2.noBots')}</p>}
    {ctx.bots.map((bot) => <Link className={styles.entry} key={bot.id} to="/bots/$botId/settings" params={{ botId: bot.id }}>
      <BotAvatar bot={bot} /><span>{bot.name}</span><small>{t('m2.botSettings.' + bot.status)}</small>
    </Link>)}
  </div>
}

export function Unavailable() {
  const { t } = useTranslation()
  return <div className={styles.center}><p role="status">{t('layouts.unavailable')}</p>
    <Link to="/workspace">{t('layouts.return')}</Link>
  </div>
}

export function Panel({ id, ctx, open }: { id: string; ctx: Context; open?: (id: string) => void }) {
  const { t } = useTranslation()
  const features = useQuery(workspaceFeatures)
  const project = ctx.bot ? undefined : ctx.scope
  let content
  switch (id) {
    case 'overview': content = <Overview ctx={ctx} open={open} />; break
    case 'tasks': content = <Tasks initialBot={ctx.bot?.id} scope={project} />; break
    case 'experiments': content = <Experiments initialProject={project?.split(':').at(-1)} />; break
    case 'usage': content = <Usage />; break
    case 'devices': content = <div className={styles.devices}><Devices /></div>; break
    case 'memory': content = ctx.memory && features.data?.memory ? <Memory scope={ctx.scope} /> : <Unavailable />; break
    default: content = ctx.chats.some((chat) => 'chat:' + chat.id === id)
      ? <Chat docked key={id} id={id.slice(5)} /> : <Unavailable />
  }
  return <div className={styles.panel} data-panel={id}>
    <Suspense fallback={<p role="status">{t('loading')}</p>}>{content}</Suspense>
  </div>
}

// Conversations outside the recent list are resolved individually. Never mount a
// chat or subscribe it until the viewer and the requested scope have been checked.
export function useOlderChats(ctx: Context, ids: string[]) {
  const user = useViewer().profile.user_id
  const known = options(ctx)
  const missing = Array.from(new Set(ids.filter((id) =>
    id.startsWith('chat:') && !known.includes(id) && isTree(group(id)))))
  const lookups = useQueries({
    queries: missing.map((id) => ({ ...conversationQuery(user, id.slice(5)), retry: false })),
  })
  const chats = [...ctx.chats]
  for (const query of lookups) {
    if (query.data && !query.isError && inContext(query.data, ctx.scope, ctx.bot)) chats.push(query.data)
  }
  const pending = lookups.find((query) => query.isPending)
  return { resolved: { ...ctx, chats }, waiting: pending && <QueryStatus {...pending} /> }
}
