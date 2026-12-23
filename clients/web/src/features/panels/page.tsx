import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Link, useMatch, useNavigate } from '@tanstack/react-router'
import { ArrowLeft, Plus, Workflow } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus, formatTime } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { useWorkbench } from '../workbench/layout'
import { botsQuery, m2Key } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import { Editor } from './editor'
import { BotPicker, BotSidebar, useWatchBot } from './sidebar'
import { CreateBotForm } from '../bots/pages'
import { icons, TriggerRow, useRefresh } from './triggers'
import type { Schema } from './triggers'
import styles from './panels.module.css'

export function TriggerList({ bot, preset, webhooks = false }: { bot: Bot; preset?: Schema['TriggerKind']; webhooks?: boolean }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { connection } = useWorkbench()
  const [creating, create] = useState<Schema['TriggerKind'] | undefined>(preset)
  const triggers = useInfiniteQuery({
    queryKey: [...m2Key(profile.user_id), 'triggers', 'list', bot.id],
    queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/triggers', {
      params: { query: { bot_id: bot.id, after: pageParam, limit: 30 } }, signal,
    })),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: page => page.length === 30 ? page.at(-1)?.id : undefined,
    gcTime: 0, refetchInterval: connection === 'live' ? 60_000 : 5000,
  })
  const rows = triggers.data?.pages.flat().filter(row => !webhooks || row.kind === 'webhook')
  return <section className={styles.list}>
    <header className={shared.row}>
      <h2>{webhooks ? 'Webhook' : t('auto.panel.triggers')}</h2>
      {!creating && <button className={shared.primary} onClick={() => create(webhooks ? 'webhook' : 'schedule')}><Plus size={16} />{t('auto.create')}</button>}
    </header>
    {creating && <Editor bot={bot.id} preset={creating} close={() => create(undefined)} />}
    <QueryStatus {...triggers} />
    {rows?.length === 0 && !creating && !triggers.hasNextPage &&
      <div className={styles.empty}><Workflow size={36} /><p>{t('auto.empty')}</p></div>}
    {rows?.map(row => <TriggerRow key={row.id} row={row} />)}
    {triggers.hasNextPage && <button className={shared.button} disabled={triggers.isFetchingNextPage}
      onClick={() => void triggers.fetchNextPage()}>{t('panels.more')}</button>}
  </section>
}

export function AutomationsPage({ embedded, initialBot }: { embedded?: boolean; initialBot?: string } = {}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [selected, select] = useState(initialBot)
  const [preset, choose] = useState<Schema['TriggerKind']>()
  const [first, created] = useState<string>()
  const { profile } = useViewer()
  const features = useQuery(workspaceFeatures)
  const bots = useQuery(botsQuery(profile.user_id))
  const preferred = useMatch({ from: '/workspace/m2/automations', shouldThrow: false })?.search.bot
  const navigate = useNavigate()
  const bot = bots.data?.find(row => row.id === (selected ?? preferred)) ?? bots.data?.[0]
  if (!features.data?.approvals) return <Link to="/tasks">{t('m2.tasks')}</Link>
  return <div className={styles.page}>
    <div className={shared.actions}>
      <Link className={shared.button} to="/automations/workflows"><Workflow size={16} />{t('workflows.title')}</Link>
    </div>
    <QueryStatus {...bots} />
    {!bots.data?.length && bots.isSuccess && <section className={styles.list}>
      <h2>{zh ? '选择触发方式，创建第一个 Bot' : 'Choose a trigger and create your first bot'}</h2>
      <div className={styles.presets}>{(['schedule', 'event', 'absence', 'webhook'] as const).map(kind => {
        const Icon = icons[kind]
        return <button key={kind} aria-pressed={preset === kind} onClick={() => choose(kind)}>
          <Icon size={18} />{t('auto.kind.' + kind)}
        </button>
      })}</div>
      {preset && <CreateBotForm onCreated={row => { select(row.id); created(row.id) }} />}
      {!preset && <button className={shared.primary} onClick={() => choose('schedule')}>{t('m2.newBot')}</button>}
    </section>}
    {bot && <div className={styles.columns}>
      <div className={styles.main}>
        <BotPicker bots={bots.data ?? []} bot={bot} change={id => embedded ? select(id) : void navigate({ to: '/automations', search: { bot: id } })} />
        <TriggerList bot={bot} key={bot.id} preset={first === bot.id ? preset : undefined} />
      </div>
      <BotSidebar key={bot.id} bot={bot} overview />
    </div>}
  </div>
}

function Detail({ row }: { row: Schema['TriggerReply'] }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const { connection } = useWorkbench()
  useWatchBot(row.bot_id)
  const [editing, edit] = useState(false)
  const [deleting, confirm] = useState<number>()
  const verify = useStepUp()
  const navigate = useNavigate()
  const refresh = useRefresh()
  const state = useAction()
  const path = { trigger_id: row.id }
  const history = useQuery({
    queryKey: [...m2Key(profile.user_id), 'triggers', row.id, 'fires'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/triggers/{trigger_id}/fires', { params: { path }, signal })),
    gcTime: 0, refetchInterval: connection === 'live' ? 60_000 : 5000,
  })
  function remove(version: number) {
    void state.action(async () => {
      try {
        await verify(async headers => requireOk(await api.DELETE('/v1/triggers/{trigger_id}', {
          params: { path, query: { version } }, headers,
        })))
        await navigate({ to: '/automations', search: { bot: row.bot_id }, replace: true })
      } finally { refresh() }
    })
  }
  return <>
    <Link className={styles.back} to="/automations" search={{ bot: row.bot_id }}><ArrowLeft size={16} />{t('auto.title')}</Link>
    <section className={styles.list}>
      <TriggerRow row={row} detail />
      {editing ? <Editor bot={row.bot_id} initial={row} close={() => edit(false)} /> : <>
        <h2>{row.task_template.title}</h2>
        {row.task_template.description && <p className={styles.description}>{row.task_template.description}</p>}
        <dl className={styles.facts}>
          {Object.entries(row.spec).map(([name, value]) => <div key={name}><dt>{t('auto.spec.' + name, { defaultValue: name })}</dt><dd>{String(value)}</dd></div>)}
          <div><dt>{t('auto.priority')}</dt><dd>{row.task_template.priority}</dd></div>
          <div><dt>{t('auto.count')}</dt><dd>{row.fire_count}</dd></div>
          <div><dt>{t('auto.streak')}</dt><dd>{row.failure_streak}</dd></div>
        </dl>
        <div className={shared.actions}>
          {deleting !== undefined ? <>
            <p>{t(row.version === deleting ? 'auto.confirm' : 'auto.changed')}</p>
            <button className={shared.danger} disabled={state.busy || row.version !== deleting} onClick={() => remove(deleting)}>{t('auto.remove')}</button>
            <button className={shared.button} disabled={state.busy} onClick={() => confirm(undefined)}>{t('inbox.cancel')}</button>
          </> : <>
            <button className={shared.button} onClick={() => edit(true)}>{t('auto.edit')}</button>
            <button className={shared.button} onClick={() => confirm(row.version)}>{t('auto.remove')}</button>
          </>}
        </div>
        <ActionError error={state.error} />
      </>}
    </section>
    <section className={styles.list}>
      <h2>{t('auto.history')}</h2>
      <QueryStatus {...history} />
      {history.data?.length === 0 && <p>{t('auto.never')}</p>}
      {history.data?.map(item => <div className={styles.line} key={item.fired_at}>
        <time className={styles.grow} dateTime={item.fired_at}>{formatTime(item.fired_at, i18n.language)}</time>
        <span data-failed={item.outcome === 'failed'}>{t('auto.outcome.' + item.outcome)}</span>
        {item.task_id && <Link to="/tasks" search={{ focus: item.task_id }}>{t('inbox.open')}</Link>}
      </div>)}
    </section>
  </>
}

export function TriggerPage() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { connection } = useWorkbench()
  const features = useQuery(workspaceFeatures)
  const { triggerId } = useMatch({ from: '/workspace/m2/automations/triggers/$triggerId' }).params
  const row = useQuery({
    queryKey: [...m2Key(profile.user_id), 'triggers', triggerId],
    enabled: !!features.data?.approvals, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/triggers/{trigger_id}', {
      params: { path: { trigger_id: triggerId } }, signal,
    })),
    refetchInterval: connection === 'live' ? 60_000 : 5000,
  })
  if (!features.data?.approvals) return <Link to="/tasks">{t('m2.tasks')}</Link>
  return <div className={styles.detail}>
    {row.isError && <Link to="/automations">{t('auto.title')}</Link>}
    <QueryStatus {...row} />
    {row.isSuccess && <Detail key={triggerId} row={row.data} />}
  </div>
}
