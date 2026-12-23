import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Check, Circle, Pencil, Plus } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { RecordRow } from '../../panels/contract'
import { ActionError, formatTime, QueryStatus } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { experimentListQuery, numericSummary } from '../experiments/queries'
import { LabTools } from './lab'
export { Shelf } from './shelf'
import { useRoutines } from './navigation'
import { Editor } from '../panels/editor'
import { icons, TriggerRow } from '../panels/triggers'
import type { Schema } from '../panels/triggers'
import { m2Key } from '../workbench/queries'
import { useWorkbench } from '../workbench/layout'
import { Schedule, stamp, useCalendar } from './planner'
import s from './studio.module.css'
import pane from './work-panels.module.css'

type Back = { original: () => void }
const Automations = lazy(() => import('../panels/page').then(m => ({ default: m.AutomationsPage })))

export function Queue({ scope, original }: Back & { scope?: string }) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const runs = useInfiniteQuery({ ...experimentListQuery(user, scope?.split(':').at(-1) ?? '', ''), refetchInterval: 15000 })
  const rows = runs.data?.pages.flatMap(page => page.items) ?? []
  function download() {
    const lines = rows.flatMap(item => [
      '## ' + item.name, item.project + ' · ' + item.status + ' · ' + item.created_at,
      ...numericSummary(item).map(([key, value]) => '- ' + key + ' = ' + value),
      item.notes, '',
    ])
    const url = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/plain;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = 'mantle-experiments.txt'
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <section className={[s.sheet, pane.pane, pane.section].join(' ')}>
    <header><strong>{zh ? '实验队列' : 'Run queue'}</strong>
      {!!rows.length && <button onClick={download}>{zh ? '导出已加载的实验' : 'Export loaded runs'}</button>}
      <button onClick={original}>{t('m2.tasks')}</button></header>
    <LabTools scope={scope} runs={rows} />
    <QueryStatus {...runs}/>
    {runs.isSuccess && [true, false].map(live => {
      const subset = rows.filter(item => (item.status === 'running') === live)
      return <section key={String(live)}>
        <h3>{live ? zh ? '运行中' : 'Running' : zh ? '最近结束' : 'Recent'} · {subset.length}</h3>
        {subset.map(item => <Link className={s.line} key={item.id} to="/experiments/$experimentId" params={{ experimentId: item.id }}>
          <span><b>{item.name}</b><small>{item.project}</small></span>
          <small data-live={live}>{t(`experiments.state.${item.status}`)}</small>
        </Link>)}
      </section>
    })}
    {runs.hasNextPage && <button disabled={runs.isFetching} onClick={() => void runs.fetchNextPage()}>{zh ? '加载更多' : 'Load more'}</button>}
  </section>
}

function RoutineDetail({ row }: { row: Schema['PanelTrigger'] }) {
  const user = useViewer().profile.user_id
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [tab, show] = useState<'latest' | 'settings' | 'history'>('latest')
  const path = { trigger_id: row.id }
  const detail = useQuery({
    queryKey: [...m2Key(user), 'triggers', row.id],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/triggers/{trigger_id}', { signal, params: { path } })),
  })
  const history = useQuery({
    queryKey: [...m2Key(user), 'triggers', row.id, 'fires'],
    enabled: tab === 'history',
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/triggers/{trigger_id}/fires', { signal, params: { path } })),
  })
  const current = detail.data
  return <section className={pane.routineDetail}>
    <TriggerRow row={row} />
    <div className={pane.actions}>
      <button aria-pressed={tab === 'latest'} onClick={() => show('latest')}>{zh ? '最近运行' : 'Latest run'}</button>
      <button aria-pressed={tab === 'settings'} onClick={() => show('settings')}>{zh ? '设置' : 'Settings'}</button>
      <button aria-pressed={tab === 'history'} onClick={() => show('history')}>{t('auto.history')}</button>
    </div>
    {tab === 'history' ? <>
      <QueryStatus {...history}/>
      {history.data?.length === 0 && <p>{t('auto.never')}</p>}
      <ul className={pane.history}>{history.data?.map(item => <li key={item.fired_at + (item.task_id ?? '')}>
        <time dateTime={item.fired_at}>{formatTime(item.fired_at, i18n.language)}</time>
        <span>{t('auto.outcome.' + item.outcome)}</span>
        {item.task_id && <Link to="/tasks" search={{ focus: item.task_id }}>{t('inbox.open')}</Link>}
      </li>)}</ul>
    </> : <>
      <QueryStatus {...detail}/>
      {current && (tab === 'settings' ? <Editor bot={current.bot_id} initial={current} close={() => show('latest')} /> : <>
        <strong>{current.task_template.title}</strong>
        {current.task_template.description && <p>{current.task_template.description}</p>}
        <dl className={pane.facts}>
          {Object.entries(current.spec).map(([name, value]) => <div key={name}><dt>{t('auto.spec.' + name, { defaultValue: name })}</dt><dd>{String(value)}</dd></div>)}
          <div><dt>{t('auto.count')}</dt><dd>{current.fire_count}</dd></div>
        </dl>
      </>)}
    </>}
  </section>
}

// Prototype 例程: a one-line request ("每周五下午把本周工作填进台账") goes to a bot, which creates the routine
// with its trigger tools; existing routines show as cards with state; a card opens its detail below.
export function Routines({ original }: Back) {
  const features = useQuery(workspaceFeatures)
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { openNew } = useWorkbench()
  const routines = useRoutines()
  const [manage, show] = useState(false)
  const [selected, select] = useState('')
  const [line, write] = useState('')
  const active = routines.data?.find(row => row.id === selected)
  const status = (row: Schema['PanelTrigger']) => !row.enabled ? ['off', zh ? '已暂停' : 'Paused']
    : row.last_result === 'failed' ? ['bad', zh ? '上次失败' : 'Last run failed']
      : row.last_result === 'queued' ? ['wait', zh ? '排队中' : 'Queued'] : ['ok', zh ? '正常' : 'On']
  return <div className={[s.sheet, pane.pane, pane.section].join(' ')}>
    <header><strong>{zh ? '例程' : 'Routines'}</strong>
      <button onClick={original}>{t('layouts.overview')}</button></header>
    <QueryStatus {...features}/>
    {features.data?.approvals ? <>
      <form className={pane.oneLine} onSubmit={event => {
        event.preventDefault()
        if (!line.trim()) return
        openNew(undefined, undefined, (zh ? '帮我创建一个例程：' : 'Create a routine: ') + line.trim())
        write('')
      }}>
        <input value={line} onChange={e => write(e.target.value)} maxLength={300}
          aria-label={zh ? '用一句话描述例程' : 'Describe the routine'}
          placeholder={zh ? '用一句话：每周五下午把本周工作填进台账' : 'In one line: every Friday afternoon, fill in the weekly log'} />
        <button disabled={!line.trim()}>{zh ? '创建' : 'Create'}</button>
      </form>
      <div className={pane.actions}><button aria-pressed={!manage} onClick={() => show(false)}>{zh ? '全部例程' : 'All routines'}{routines.data ? ' · ' + routines.data.length : ''}</button>
        <button aria-pressed={manage} onClick={() => show(true)}>＋ {zh ? '手动创建与管理' : 'Manage'}</button></div>
      {manage ? <Suspense fallback={<p role="status">{zh ? '正在加载' : 'Loading'}</p>}><Automations embedded /></Suspense> : <>
        <QueryStatus {...routines}/>
        <div className={pane.routineCards}>{routines.data?.map(row => {
          const Icon = icons[row.kind]
          const [state, label] = status(row)
          return <button key={row.id} aria-pressed={row.id === active?.id} onClick={() => select(row.id === selected ? '' : row.id)}>
            <i><Icon size={16} /></i>
            <span><strong>{row.name}</strong>
              <small>{t('auto.kind.' + row.kind)}{row.next_fire_at ? ' · ' + (zh ? '下次 ' : 'next ') + formatTime(row.next_fire_at, i18n.language) : ''}</small></span>
            <em data-state={state}>{label}</em>
          </button>
        })}</div>
        {active && <RoutineDetail key={active.id} row={active} />}
        {routines.isSuccess && !routines.data.length && <p>{zh ? '还没有例程。用上面一句话描述，Bot 会帮你建好；也可以手动创建。' : 'No routines yet.'}</p>}
      </>}
    </> : features.isSuccess && <p>{zh ? '当前服务器未开启自动化。' : 'Automations are unavailable on this server.'}</p>}
  </div>
}

type Filter = 'open' | 'today' | 'upcoming' | 'done'

export function TodoList({ goals, original }: Back & { goals: boolean }) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { action, key, save, user } = useCalendar()
  const [text, edit] = useState('')
  const [filter, apply] = useState<Filter>('open')
  const [goal, selectGoal] = useState('')
  const [editing, openEditor] = useState<RecordRow>()
  const scope = 'user:' + user
  const query = useInfiniteQuery({
    queryKey: [...key, 'personal-todos'], initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => responseData(await api.POST('/v1/records/query', {
      signal, body: { types: ['todo'], scope, descendants: false, limit: 200, cursor: pageParam },
    })),
    getNextPageParam: page => page.next_cursor ?? undefined,
  })
  const items = (query.data?.pages.flatMap(page => page.items) ?? []).filter(row =>
    row.type === 'todo' && row.owner_id === user && row.owner_kind === 'user' && row.scope_id === scope &&
    (Array.isArray(row.body.tags) && row.body.tags.includes('goal')) === goals)
  const done = items.filter(row => row.body.done).length
  const today = stamp(new Date())
  const filters: [Filter, string][] = [
    ['open', zh ? '待完成' : 'Open'], ['today', zh ? '今天' : 'Today'],
    ['upcoming', zh ? '接下来' : 'Upcoming'], ['done', zh ? '已完成' : 'Done'],
  ]
  const visible = items.filter(row => {
    if (goals) return true
    if (filter === 'done') return !!row.body.done
    if (row.body.done) return false
    if (filter === 'open') return true
    if (typeof row.body.due !== 'string') return false
    const date = stamp(new Date(row.body.due))
    return filter === 'today' ? date === today : date > today
  }).sort((a, b) => String(a.body.due ?? '9999').localeCompare(String(b.body.due ?? '9999')))
  const activeGoal = goals ? visible.find(row => row.id === goal) ?? visible[0] : undefined
  const title = goals ? zh ? '目标' : 'Goals' : zh ? '待办' : 'To-dos'
  return <section className={[s.sheet, pane.pane, pane.section].join(' ')}>
    <header><strong>{title} · {done}/{items.length}</strong>
      <button onClick={original}>{t(goals ? 'panels.documents' : 'panels.files')}</button></header>
    {goals && !!items.length && <progress aria-label={title} value={done} max={items.length}/>}
    <form className={s.row + ' ' + pane.actions} onSubmit={event => {
      event.preventDefault()
      if (text.trim()) save({ text: text.trim(), tags: goals ? ['goal'] : [] }, undefined, row => {
        edit('')
        if (goals) selectGoal(row.id)
        else apply('open')
      })
    }}>
      <input className={pane.todoInput} required maxLength={2000} disabled={action.busy} value={text} onChange={e => edit(e.target.value)}
        placeholder={(zh ? '添加' : 'Add ') + title} aria-label={title}/>
      <button disabled={!text.trim() || action.busy}><Plus size={15}/>{zh ? '添加' : 'Add'}</button>
    </form>
    {!goals && <div className={pane.actions}>{filters.map(([key, label]) =>
      <button key={key} aria-pressed={filter === key} onClick={() => apply(key)}>{label}</button>)}</div>}
    <QueryStatus {...query}/><ActionError error={action.error}/>
    {query.isSuccess && !query.hasNextPage && !visible.length && <p>{zh ? '没有记录' : 'No records'}</p>}
    {activeGoal && <>
      <nav className={pane.goalTabs} aria-label={title}>{visible.map(row => <button key={row.id}
        aria-pressed={row.id === activeGoal.id} onClick={() => selectGoal(row.id)}>
        {row.body.done ? <Check size={16}/> : <Circle size={16}/>}
        {String(row.body.text)}
      </button>)}</nav>
      <article className={pane.goalCard}>
        <strong>{String(activeGoal.body.text)}</strong>
        <p>{activeGoal.body.done ? (zh ? '已完成' : 'Complete') : (zh ? '进行中' : 'In progress')}
          {typeof activeGoal.body.due === 'string' && ' · ' + formatTime(activeGoal.body.due, i18n.language)}
        </p>
        <div className={pane.actions}>
          <button disabled={action.busy} aria-pressed={!!activeGoal.body.done}
            onClick={() => save({ ...activeGoal.body, done: !activeGoal.body.done }, activeGoal)}>
            {activeGoal.body.done ? zh ? '重新开启' : 'Reopen' : zh ? '标为完成' : 'Mark complete'}
          </button>
          <button onClick={() => openEditor(activeGoal)}><Pencil size={14}/>{zh ? '编辑' : 'Edit'}</button>
        </div>
      </article>
    </>}
    {!goals && <ul className={pane.todoList}>{visible.map(row => <li className={pane.todoRow} key={row.id} data-done={!!row.body.done}>
      <button disabled={action.busy} aria-pressed={!!row.body.done}
        aria-label={(zh ? '完成 ' : 'Complete ') + String(row.body.text)} onClick={() => save({ ...row.body, done: !row.body.done }, row)}>
        {row.body.done ? <Check size={16}/> : <Circle size={16}/>}
      </button>
      <span>{String(row.body.text)}
        {typeof row.body.due === 'string' && <small>{formatTime(row.body.due, i18n.language)}</small>}
      </span>
      <button aria-label={zh ? '编辑' : 'Edit'} onClick={() => openEditor(row)}><Pencil size={14}/></button>
    </li>)}</ul>}
    {query.hasNextPage && <button disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>{zh ? '加载更多' : 'Load more'}</button>}
    {editing && <Schedule item={editing} mode={goals ? 'goal' : 'todo'} close={() => openEditor(undefined)} />}
  </section>
}
