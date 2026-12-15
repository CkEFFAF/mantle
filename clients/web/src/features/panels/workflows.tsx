import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useMatch, useNavigate } from '@tanstack/react-router'
import { ArrowLeft, ArrowRight, ChevronRight, FileInput, ListChecks, Play, Workflow } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime, QueryStatus } from '../../ui/workspace'
import ui from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { botsQuery, m2Key } from '../workbench/queries'
import styles from './panels.module.css'
import flow from './workflows.module.css'

type Schema = components['schemas']
type Source = Schema['ImportSource']
type Node = Schema['WorkflowNode-Output']
const detail = '/automations/workflows/$workflowId'
const examples = {
  github_actions: `name: Morning check
on: workflow_dispatch
jobs:
  reminder:
    runs-on: ubuntu-latest
    steps:
      - run: sleep 3
      - run: echo "Ready for review"`,
  n8n: JSON.stringify({ name: 'Morning check', nodes: [
    { name: 'Start', type: 'n8n-nodes-base.manualTrigger', parameters: {} },
    { name: 'Pause', type: 'n8n-nodes-base.wait', parameters: { amount: 3, unit: 'seconds' } },
    { name: 'Review', type: 'mantle.notify', parameters: { text: 'Ready for review' } },
  ], connections: {
    Start: { main: [[{ node: 'Pause', type: 'main', index: 0 }]] },
    Pause: { main: [[{ node: 'Review', type: 'main', index: 0 }]] },
  } }, null, 2),
}

function Steps({ nodes }: { nodes: Node[] }) {
  const { t } = useTranslation()
  return <ol className={flow.steps}>{nodes.map(node => <li key={node.id}>
    <div className={ui.actions}><strong>{t(`workflows.kind.${node.kind}`)}</strong><code>{node.id}</code></div>
    {node.kind === 'task' && <p>{node.task_template.title}<br />{node.task_template.description}</p>}
    {node.kind === 'approval' && <p>{node.summary}</p>}
    {node.kind === 'notify' && <p>{node.text}</p>}
    {node.kind === 'wait' && node.seconds && <p>{t('workflows.seconds', { value: node.seconds })}</p>}
    {node.kind === 'parallel' && <div className={flow.branches}>{node.branches.map((part, index) =>
      <Steps key={part[0]?.id ?? index} nodes={part} />)}</div>}
  </li>)}</ol>
}

function Graph({ graph }: { graph: Schema['WorkflowGraph-Output'] }) {
  const { t } = useTranslation()
  return <>
    <Steps nodes={graph.nodes} />
    <details><summary>{t('workflows.inspect')}</summary>
      <pre className={flow.code}>{JSON.stringify(graph, null, 2)}</pre>
    </details>
  </>
}

function Importer({ user }: { user: string }) {
  const { t, i18n } = useTranslation()
  const bots = useQuery(botsQuery(user))
  const navigate = useNavigate()
  const cache = useQueryClient()
  const verify = useStepUp()
  const state = useAction()
  const [format, choose] = useState<Source['format']>('github_actions')
  const [source, edit] = useState('')
  const [bot, bind] = useState('')
  const [result, display] = useState<Schema['ImportPreview']>()
  const body: Source = { format, source, bot_id: bot || null }
  function reset() {
    display(undefined)
    state.setError(null)
  }
  async function preview() {
    reset()
    if (new TextEncoder().encode(source).length > 131072) {
      state.setError(t('workflows.issue.limit'))
      return
    }
    const checked = await verify(async headers => responseData(await api.POST('/v1/workflows/import', { headers, body })))
    display(checked)
  }
  async function commit(digest: string) {
    // Reopening or rechecking the same source after a lost response must replay
    // the in-flight save. Only a digest and random key live in the viewer cache.
    const intent = [...m2Key(user), 'pending-import', digest]
    const key = cache.getQueryData<string>(intent) ?? uuidv7()
    cache.setQueryData(intent, key)
    const row = await verify(async headers => responseData(await api.POST('/v1/workflows/import/confirm', {
      headers, body: { ...body, digest },
    })), false, key)
    cache.removeQueries({ queryKey: intent, exact: true })
    edit('')
    reset()
    await cache.invalidateQueries({ queryKey: [...m2Key(user), 'workflows'] })
    await navigate({ to: detail, params: { workflowId: row.id } })
  }
  async function load(file: File) {
    reset()
    edit('')
    if (file.size > 131072) { state.setError(t('workflows.issue.limit')); return }
    const text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
    choose(file.name.toLowerCase().endsWith('.json') ? 'n8n' : 'github_actions')
    edit(text)
  }
  return <section className={styles.list}>
    <h2><FileInput size={17} /> {t('workflows.add')}</h2>
    <p className={ui.meta}>{t('workflows.help')}</p>
    <form className={ui.form} onSubmit={e => { e.preventDefault(); void state.action(preview) }}>
      <div className={flow.pair}>
        <label className={ui.field}>{t('workflows.format')}
          <select disabled={state.busy} value={format} onChange={e => { reset(); choose(e.target.value as Source['format']) }}>
            <option value="github_actions">GitHub Actions · YAML</option><option value="n8n">n8n · JSON</option>
          </select>
        </label>
        <label className={ui.field}>{t('workflows.bot')}
          <select disabled={state.busy} value={bot} onChange={e => { reset(); bind(e.target.value) }}>
            <option value="">{t('workflows.choose')}</option>
            {bots.data?.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
        </label>
      </div>
      <QueryStatus {...bots} />
      <div className={ui.actions}>
        <label className={flow.file}><span className={ui.button}><FileInput size={15} /> {t('workflows.upload')}</span>
          <input disabled={state.busy} type="file" accept=".json,.yml,.yaml" onChange={e => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (file) void state.action(() => load(file))
          }} />
        </label>
        <button type="button" disabled={state.busy || !!source} className={ui.button}
          onClick={() => {
            reset()
            edit(i18n.language.startsWith('zh') ? examples[format].replace('Morning check', '晨间检查').replace('Ready for review', '已准备好，请核对结果') : examples[format])
          }}>{t('workflows.example')}</button>
      </div>
      <label className={ui.field}>{t('workflows.source')}
        <textarea disabled={state.busy} required spellCheck={false} rows={10} autoComplete="off" className={flow.editor} value={source}
          onChange={e => { reset(); edit(e.target.value) }} />
      </label>
      <p className={ui.meta}>{t('workflows.mapping')}</p>
      <div className={ui.actions}><button className={ui.primary} disabled={state.busy || !source.trim()}>
        <ListChecks size={16} /> {t('workflows.preview')}</button></div>
    </form>
    <ActionError error={state.error} />
    {result && (result.definition && result.digest && !result.issues.length ?
      <section className={flow.preview} aria-label={t('workflows.checked')}>
        <span className={ui.status}>{t('workflows.checked')}</span>
        <h2>{result.definition.name}</h2>
        {bot && <p>{t('workflows.attached', { name: bots.data?.find(b => b.id === bot)?.name ?? bot })}</p>}
        <Graph graph={result.definition.graph} />
        <div><button disabled={state.busy} className={ui.primary} onClick={() => {
          const digest = result.digest
          if (digest) void state.action(() => commit(digest))
        }}>{t('workflows.confirm')} <ArrowRight size={16} /></button></div>
      </section> : <section role="alert" className={flow.preview}>
        <h2 className={ui.error}>{t('workflows.reject')}</h2>
        <ul className={ui.list}>{result.issues.map(({ at, code }, i) =>
          <li key={i}><code>{at}</code> · {t(`workflows.issue.${code}`)}</li>)}</ul>
      </section>)}
  </section>
}

function WorkflowUnavailable() {
  const { t } = useTranslation()
  return <div className={styles.detail}><Link to="/tasks">{t('m2.tasks')}</Link></div>
}

export function WorkflowsPage() {
  const features = useQuery(workspaceFeatures)
  if (!features.data?.approvals) return <WorkflowUnavailable />
  return <WorkflowList />
}

function WorkflowList() {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const [open, toggle] = useState(false)
  const list = useInfiniteQuery({
    queryKey: [...m2Key(profile.user_id), 'workflows', 'list'],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/v1/workflows', {
      signal, params: { query: { after: pageParam, limit: 30 } },
    })),
    getNextPageParam: page => page.length === 30 ? page.at(-1)?.id : undefined, gcTime: 0,
  })
  return <div className={styles.detail + ' ' + flow.wrapper}>
    <div><Link to="/automations" className={ui.button}><ArrowLeft size={16} /> {t('workflows.back')}</Link></div>
    <section className={styles.list}>
      <header className={ui.heading}><h1>{t('workflows.title')}</h1>
        <button className={ui.primary} aria-expanded={open} onClick={() => toggle(!open)}>
          <FileInput size={16} /> {t(open ? 'workflows.close' : 'workflows.add')}</button></header>
      <QueryStatus {...list} />
      {!open && list.data?.pages[0]?.length === 0 && <div className={styles.empty}><Workflow size={32} />{t('workflows.empty')}</div>}
      {list.data?.pages.flat().map(row => <Link to={detail} key={row.id} params={{ workflowId: row.id }} className={flow.row}>
        <span><strong>{row.name}</strong><br /><span className={ui.meta}>{row.source === 'import' && t('workflows.imported') + ' · '}
          {formatTime(row.updated_at, i18n.language)} · {t(row.enabled ? 'workflows.enabled' : 'workflows.disabled')}</span></span>
        <ChevronRight size={16} />
      </Link>)}
      {list.hasNextPage && <button className={ui.button} onClick={() => void list.fetchNextPage()} disabled={list.isFetching}>{t('workflows.more')}</button>}
    </section>
    {open && <Importer user={profile.user_id} />}
  </div>
}

function Run({ id, workflowId }: { id: string; workflowId: string }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const verify = useStepUp()
  const state = useAction()
  const params = { path: { run_id: id } }
  const run = useQuery({
    queryKey: [...m2Key(profile.user_id), 'workflows', workflowId, 'run', id],
    queryFn: async ({ signal }) => {
      const value = responseData(await api.GET('/v1/workflow-runs/{run_id}', { signal, params }))
      if (value.workflow_id !== workflowId) throw new Error()
      return value
    },
    gcTime: 0, retry: false,
    refetchInterval: q => q.state.data && !q.state.data.ended_at ? 3000 : false,
  })
  async function cancel() {
    await verify(async headers => responseData(await api.POST('/v1/workflow-runs/{run_id}/cancel', { params, headers })))
    await run.refetch()
  }
  return <section className={styles.list}>
    <h2>{t('workflows.run')}</h2>
    <QueryStatus {...run} />
    {run.data && <>
      <div className={ui.heading}><strong role="status" className={run.data.status === 'done' ? ui.status : undefined}>{t(`workflows.state.${run.data.status}`)}</strong>
        {!run.data.ended_at && <button disabled={state.busy} className={ui.danger} onClick={() => void state.action(cancel)}>
          {t('workflows.cancel')}</button>}</div>
      <ol className={ui.list}>{run.data.steps.map(step => <li className={ui.row} key={step.id}>
        <span><code>{step.node_id}</code> · {t(`workflows.state.${step.status}`)}</span>
        {step.task_id && <Link to="/tasks" search={{ focus: step.task_id }}>{t('inbox.open')}</Link>}
        {step.approval_id && <Link to="/approvals" search={{ focus: step.approval_id }}>{t('inbox.approvals')}</Link>}
      </li>)}</ol>
      {run.data.status === 'failed' && <pre className={flow.code}>{JSON.stringify(run.data.stop, null, 2)}</pre>}
    </>}
    <ActionError error={state.error} />
  </section>
}

export function WorkflowPage() {
  const features = useQuery(workspaceFeatures)
  if (!features.data?.approvals) return <WorkflowUnavailable />
  return <WorkflowDetail />
}

function WorkflowDetail() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { params: { workflowId }, search: { focus } } = useMatch({ from: '/workspace/m2/automations/workflows/$workflowId' })
  const navigate = useNavigate()
  const state = useAction()
  const verify = useStepUp()
  const pending = useRef<{ version: number; workflowId: string; key: string } | null>(null)
  const params = { path: { workflow_id: workflowId } }
  const response = useQuery({
    queryKey: [...m2Key(profile.user_id), 'workflows', workflowId],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/workflows/{workflow_id}', { params, signal })),
    gcTime: 0, retry: false,
  })
  async function start(version: number) {
    if (!pending.current || pending.current.workflowId !== workflowId || pending.current.version !== version) {
      pending.current = { version, workflowId, key: uuidv7() }
    }
    const run = await verify(async headers => responseData(await api.POST('/v1/workflows/{workflow_id}/runs', {
      headers, params, body: { version, inputs: {} },
    })), false, pending.current.key)
    pending.current = null
    await navigate({ to: detail, params: { workflowId }, search: { focus: run.id } })
  }
  const row = response.data
  return <div className={styles.detail + ' ' + flow.wrapper}>
    <div><Link className={ui.button} to="/automations/workflows"><ArrowLeft size={16} /> {t('workflows.title')}</Link></div>
    <QueryStatus {...response} />
    {row && <>
      {focus && <Run key={focus} id={focus} workflowId={workflowId} />}
      <section className={styles.list}>
        <header className={ui.heading}><div>
          <h1>{row.name}</h1>
          <span className={ui.meta}>{row.source === 'import' && t('workflows.imported') + ' · '}{t('workflows.version', { version: row.version })}</span>
        </div>
          <button className={ui.primary} disabled={state.busy || !row.enabled}
            onClick={() => void state.action(() => start(row.version))}><Play size={16} /> {t('workflows.start')}</button>
        </header>
        <ActionError error={state.error} />
        <Graph graph={row.graph} />
      </section>
    </>}
  </div>
}
