import { useInfiniteQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { BookOpen, FlaskConical, List, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { experimentListQuery, numericSummary } from '../experiments/queries'
import type { Experiment } from '../experiments/queries'
import { useDesk } from './desk'
import { useItems } from './items'
import s from './studio.module.css'
import pane from './work-panels.module.css'

type Props = { scope?: string; id: string; original: () => void }
function Notebook({ id, scope, original, runs }: Props & { runs: Experiment[] }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const drafts = useItems('org.mantle.research.' + id, scope)
  const [selected, choose] = useState('')
  const row = drafts.rows.find(r => r.id === selected)
  const [title, back] = id === 'overview' ? zh ? ['论文草稿','总览'] : ['Paper draft','Overview'] :
    id === 'memory' ? zh ? ['基线登记','记忆'] : ['Baselines','Memory'] : zh ? ['周报','用量'] : ['Weekly report','Usage']
  const template = id === 'usage' ? runs.filter(r => Date.now() - Date.parse(r.updated_at) <= 604800000).map(r =>
    r.name + ' · ' + r.status + '\n' + numericSummary(r).map(([k,v]) => k + ' = ' + v).join('  ') + '\n' + r.notes).join('\n\n') : ''
  return <div className={[s.sheet, pane.pane, pane.section].join(' ')}>
    <header><strong>{title}</strong><button onClick={original}>{back}</button></header>
    <QueryStatus {...drafts.query}/><ActionError error={drafts.action.error}/>
    <div className={s.switcher}><button aria-pressed={!row} onClick={() => choose('')}><Plus size={14}/>{zh ? '新建' : 'New'}</button>
      {drafts.rows.map(r => <button key={r.id} aria-pressed={selected === r.id} onClick={() => choose(r.id)}>{String(r.body.title)}</button>)}</div>
    <form key={row?.id ?? 'new'} className={s.editor} onSubmit={e => {
      e.preventDefault()
      const form = new FormData(e.currentTarget)
      void drafts.save({ title: String(form.get('title')), content: String(form.get('content')), run: String(form.get('run') ?? '') }, row, r => choose(r.id))
    }}>
      <input name="title" aria-label={zh ? '标题' : 'Title'} maxLength={150} required defaultValue={String(row?.body.title ?? title)} />
      {id === 'memory' && <select name="run" aria-label={zh ? '基线实验' : 'Baseline'} defaultValue={String(row?.body.run ?? '')}>
        <option value="">{zh ? '选择实验' : 'Choose run'}</option>
        {runs.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select>}
      <textarea name="content" aria-label={title} rows={12} maxLength={15000} required defaultValue={String(row?.body.content ?? template.slice(0,15000))}/>
      <button type="submit" disabled={drafts.action.busy}>{zh ? '保存' : 'Save'}</button>
      {row && <button type="button" onClick={() => { if (confirm(zh ? '删除这份记录？' : 'Delete record?')) void drafts.remove(row) }}>{zh ? '删除' : 'Delete'}</button>}
    </form>
  </div>
}

export function ResearchPanel(props: Props) {
  const { id, scope, original } = props
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { speak, quote, paper } = useDesk()
  const user = useViewer().profile.user_id
  const query = useInfiniteQuery({ ...experimentListQuery(user, scope?.split(':').at(-1) ?? '', ''), refetchInterval: 15000 })
  const runs = query.data?.pages.flatMap(page => page.items) ?? []
  const [focus, select] = useState('')
  const run = runs.find(r => r.id === focus) ?? runs[0]
  const [browse, show] = useState(false)
  const [baseline, compareWith] = useState('')
  const [search, filter] = useState('')
  const dashboard = id === 'devices'
  const compare = runs.find(item => item.id === baseline && item.id !== run?.id)
  const visible = runs.filter(item => (item.name + ' ' + item.project).toLowerCase().includes(search.trim().toLowerCase()))
  const number = new Intl.NumberFormat(i18n.language, { maximumSignificantDigits: 6 })
  if (!dashboard && id !== 'experiments') return <Notebook {...props} runs={runs}/>
  if (!run && !dashboard && query.isSuccess && !query.hasNextPage) return <div className={[s.sheet, pane.pane, pane.section].join(' ')}>
    <header><strong>{zh ? '实验记录' : 'Experiments'}</strong><button onClick={original}>{zh ? '接入 SDK' : 'Connect SDK'}</button></header>
    <div className={s.idea}><b>{zh ? '还没有实验' : 'No runs yet'}</b>
      <p>{zh ? '在训练脚本中上报指标，或在下方实验队列中启动设备任务。' : 'Report metrics from your script or launch a device job in the queue.'}</p>
      {scope && <code>{scope.split(':').at(-1)}</code>}</div>
    <button onClick={original}><FlaskConical size={15}/>{zh ? '从训练脚本上报' : 'Log from a training script'}</button>
  </div>
  return <div className={[s.sheet, pane.pane, pane.section].join(' ')}>
    <header>
      <strong>{dashboard ? zh ? '实验看板' : 'Experiment dashboard' : zh ? '实验记录' : 'Experiments'}</strong>
      <button onClick={original}>{dashboard ? zh ? '设备' : 'Devices' : zh ? '全部实验' : 'All experiments'}</button>
    </header>
    <QueryStatus {...query}/>
    <div className={pane.actions}>
      <button aria-pressed={!browse} onClick={() => show(false)}>{zh ? '实验详情' : 'Run details'}</button>
      <button aria-pressed={browse} onClick={() => show(true)}><List size={15}/>{zh ? '实验表' : 'Run table'}</button>
    </div>
    {browse && <>
      <form className={s.row} role="search" onSubmit={event => event.preventDefault()}>
        <input type="search" value={search} onChange={event => filter(event.target.value)}
          placeholder={zh ? '搜索已加载的实验' : 'Search loaded runs'} aria-label={zh ? '搜索实验' : 'Search runs'} />
      </form>
      <RunTable runs={visible} current={run?.id} open={item => { select(item.id); show(false) }} />
      {!visible.length && query.isSuccess && <p>{zh ? '没有符合条件的实验' : 'No matching runs'}</p>}
    </>}
    {query.hasNextPage && <button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
      {zh ? '加载更多实验' : 'Load more runs'}
    </button>}
    {!browse && run && <article>
      <small>{zh ? '实验记录' : 'Experiment'} / {run.project}</small>
      <div className={pane.runSummary}><h2>{run.name}</h2><small>{t('experiments.state.' + run.status)}</small></div>
      <div className={pane.actions}>
        <Link to="/experiments/$experimentId" params={{ experimentId: run.id }}>{zh ? '查看曲线' : 'Metrics'}</Link>
        <button onClick={() => { speak(); quote([run.name, ...numericSummary(run).map(([k,v]) => k + ' = ' + v),
          zh ? '请分析这次实验的结果。' : 'Analyse this run.'].join('\n')) }}>{zh ? '问助手' : 'Ask assistant'}</button>
      </div>
      <section className={s.idea}>
        <small>{zh ? '实验笔记' : 'Notes'} · {new Date(run.created_at).toLocaleDateString(i18n.language)}</small>
        <p>{run.notes || (zh ? '尚未记录实验思路。打开实验详情补充笔记，或在实验队列里添加待验证的假设。' : 'Add notes in run details or a hypothesis in the queue.')}</p>
        {paper && <small><BookOpen size={13}/> {zh ? '当前阅读' : 'Reading'} · {paper.name}</small>}
        <div>{run.tags.map(tag => <span key={tag}>{tag}</span>)}</div>
      </section>
      {runs.length > 1 && <div className={pane.actions}>
        <label>{zh ? '对比基线' : 'Compare with baseline'}{' '}
          <select value={compare?.id ?? ''} onChange={event => compareWith(event.target.value)}>
            <option value="">{zh ? '选择实验' : 'Choose a run'}</option>
            {runs.filter(item => item.id !== run.id).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        {compare && <Link to="/experiments/compare/$ids" params={{ ids: [compare.id, run.id].join(',') }}>
          {zh ? '对比曲线' : 'Compare metrics'}
        </Link>}
      </div>}
      <dl className={pane.statTiles}>{numericSummary(run).map(([key, value]) => {
        const baseValue = compare?.summary[key]
        const difference = typeof baseValue === 'number' ? value - baseValue : null
        return <div key={key}>
          <dt>{key}</dt><dd>{number.format(value)}</dd>
          {compare && <small>{difference === null ? '—' : (difference > 0 ? '+' : '') + number.format(difference)}</small>}
        </div>
      })}</dl>
      {Object.keys(run.config).length > 0 && <details>
        <summary>{zh ? '运行配置' : 'Configuration'}</summary>
        <dl className={pane.config}>{Object.entries(run.config).map(([key, value]) =>
          <div key={key}><dt>{key}</dt><dd><code>{JSON.stringify(value)}</code></dd></div>)}</dl>
      </details>}
    </article>}
  </div>
}

function RunTable({ runs, current, open }: { runs: Experiment[]; current?: string; open: (item: Experiment) => void }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  if (!runs.length) return null
  const columns = [...new Set(runs.flatMap(item => numericSummary(item).map(([key]) => key)))].slice(0, 6)
  const number = new Intl.NumberFormat(i18n.language, { maximumSignificantDigits: 6 })
  const label = zh ? '实验指标表' : 'Experiment metrics table'
  return <div className={pane.tableScroll} role="region" aria-label={label} tabIndex={0}>
    <table className={pane.runTable} aria-label={label}>
      <thead><tr>
        <th scope="col">{zh ? '实验' : 'Run'}</th><th scope="col">{zh ? '状态' : 'Status'}</th>
        {columns.map(key => <th scope="col" key={key}>{key}</th>)}
      </tr></thead>
      <tbody>{runs.map(item => <tr key={item.id} aria-current={item.id === current || undefined}>
        <th scope="row"><button onClick={() => open(item)}>{item.name}</button><small>{item.project}</small></th>
        <td>{t('experiments.state.' + item.status)}</td>
        {columns.map(key => {
          const value = item.summary[key]
          return <td key={key} data-number>{typeof value === 'number' ? number.format(value) : '—'}</td>
        })}
      </tr>)}</tbody>
    </table>
  </div>
}
