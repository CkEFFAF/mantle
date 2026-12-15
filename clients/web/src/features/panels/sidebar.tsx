import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Activity, ChartNoAxesColumn, FileText, Laptop, ListChecks, MessageCircleQuestion, Table2, Workflow } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { QueryStatus, formatTime } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { decimal } from '../usage/cards'
import { TaskCard } from '../tasks/page'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { m2Key } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import { Customize } from './preferences'
import { Questions } from './questions'
import { TriggerRow } from './triggers'
import type { Schema } from './triggers'
import styles from './panels.module.css'

const icons = { tasks: Activity, questions: MessageCircleQuestion, triggers: Workflow, records: Table2,
  files: FileText, usage: ChartNoAxesColumn, devices: Laptop, custom: ListChecks }

export function useWatchBot(id: string) {
  const { watchBot } = useWorkbench()
  useEffect(() => watchBot(id), [watchBot, id])
}

export function BotPicker({ bots, bot, change }: { bots: Bot[]; bot: Bot; change: (id: string) => void }) {
  const { t } = useTranslation()
  return <div className={styles.picker}>
    <BotAvatar bot={bot} />
    {bots.length === 1 ? <strong>{bot.name}</strong> : <select aria-label={t('m2.bot')} value={bot.id} onChange={e => change(e.target.value)}>
      {bots.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select>}
  </div>
}

export default function ChatSidebar({ bots }: { bots: Bot[] }) {
  const [selected, select] = useState('')
  const bot = bots.find(row => row.id === selected) ?? bots[0]
  if (!bot) return null
  return <div className={styles.stack}>
    <BotPicker bots={bots} bot={bot} change={select} />
    <BotSidebar key={bot.id} bot={bot} />
  </div>
}

function Content({ data, panel, bot, refresh }: {
  data: Schema['Sidebar']; panel: Schema['Panel']['panel']; bot: Bot; refresh: () => void
}) {
  const { t, i18n } = useTranslation()
  if (panel === 'questions') return <Questions data={data} refresh={refresh} />
  if (panel === 'usage') return data.usage && <>
    <small>{t('auto.day')}</small>
    <div className={styles.metrics}>
      <div>{t('auto.requests')}<strong>{data.usage.requests.toLocaleString(i18n.language)}</strong></div>
      <div>{t('m2.meter.tokens')}<strong>{data.usage.tokens.toLocaleString(i18n.language)}</strong></div>
    </div>
    {data.usage.limits.map((limit, i) => {
      const unit = ['cny', 'usd'].includes(limit.unit) ? limit.unit.toUpperCase() : t('m2.meter.' + limit.unit)
      return <small key={i}>{t('m2.meter.periods.' + limit.period)} · {decimal(limit.amount, i18n.language)} {unit}</small>
    })}
  </>
  if (!data[panel].length) return <small>{t('auto.none')}</small>
  if (panel === 'tasks') return data.tasks.map(task => <TaskCard compact key={task.id} task={task} bot={bot} />)
  if (panel === 'triggers') return data.triggers.map(row => <TriggerRow row={row} compact key={row.id} />)
  if (panel === 'devices') return data.devices.map(row => <div className={styles.line} key={row.id}>
    <strong className={styles.grow}>{row.name}</strong><small data-live={row.online}>{t(row.online ? 'auto.online' : 'auto.offline')}</small>
  </div>)
  return <table className={styles.items}><tbody>
    {data[panel].map(row => <tr key={row.id}>
      <td>{panel === 'files' ? <Link to="/library" search={{ scope: row.scope_id, focus: row.id }}>{row.title}</Link>
        : <Link to="/p/$panel" params={{ panel: (row.kind === 'note' ? 'documents:' : 'records:') + row.id }}
          search={{ scope: row.scope_id }}>{row.title}</Link>}</td>
      <td>{panel === 'files' ? formatTime(row.updated_at, i18n.language) : t('auto.record.' + row.kind, { defaultValue: row.kind })}</td>
    </tr>)}
  </tbody></table>
}

export function BotSidebar({ bot, overview }: { bot: Bot; overview?: boolean }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { connection } = useWorkbench()
  const files = !!useQuery(workspaceFeatures).data?.layouts
  useWatchBot(bot.id)
  const { data, refetch, ...query } = useQuery({
    queryKey: [...m2Key(profile.user_id), 'sidebar', bot.id], retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/bots/{bot_id}/sidebar', {
      params: { path: { bot_id: bot.id } }, signal,
    })),
    refetchInterval: connection === 'live' ? 60_000 : 5000,
  })
  const refresh = () => void refetch()
  return <div className={styles.stack}>
    <QueryStatus {...query} />
    {query.isError && <button className={styles.configure} onClick={refresh}>{t('inbox.retry')}</button>}
    {query.isSuccess && data && <>
      <div className={styles.line}>
        <Customize data={data} files={files} refresh={refresh} />
        {!overview && <Link to="/automations" search={{ bot: bot.id }}>{t('auto.title')}</Link>}
      </div>
      {data.layout.panels.map(({ panel, config }) => {
        if (!config.visible || (!files && panel === 'files') || (overview && panel === 'triggers')) return null
        const Icon = icons[panel]
        return <section key={panel} className={styles.panel}>
          <header className={styles.line}>
            <Icon size={16} />
            <h2 className={styles.grow}>{t('auto.panel.' + panel)}{config.record_type && ' · ' + t('auto.record.' + config.record_type)}</h2>
            {panel === 'tasks' && <Link to="/tasks">{t('m2.task.all')}</Link>}
            {panel === 'usage' && <Link to="/usage">{t('m2.meter.limits')}</Link>}
            {panel === 'devices' && <Link to="/devices">{t('auto.manage')}</Link>}
            {panel === 'triggers' && <Link to="/automations" search={{ bot: bot.id }}>{t('auto.manage')}</Link>}
          </header>
          <Content data={data} panel={panel} bot={bot} refresh={refresh} />
        </section>
      })}
    </>}
  </div>
}
