import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuid } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import type { RecordRow } from '../../panels/contract'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { deviceList } from '../devices/list'
import type { Experiment } from '../experiments/queries'
import { TaskCard } from '../tasks/page'
import { botsQuery, m2Key, tasksQuery } from '../workbench/queries'
import type { Task } from '../workbench/queries'
import { useItems } from './items'
import s from './studio.module.css'

const stages = { open: '待验证', testing: '验证中', supported: '支持', refuted: '否定', inconclusive: '证据不足' }

function Hypotheses({ scope, runs }: { scope: string; runs: Experiment[] }) {
  const items = useItems('org.mantle.experiments.hypothesis', scope)
  const [editing, edit] = useState<RecordRow | 'new'>()
  const row = editing === 'new' ? undefined : editing
  const zh = useTranslation().i18n.language.startsWith('zh')
  const value = (key: string) => String(row?.body[key] ?? '')
  const previous = value('experiment_id')
  return <>
    <QueryStatus {...items.query} /><ActionError error={items.action.error}/>
    {editing ? <form className={s.editor} key={row?.id ?? 'new'} onSubmit={event => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      const text = (key: string) => String(fields.get(key) ?? '').trim()
      if (!text('statement')) return
      void items.save({ title: text('statement').slice(0, 150), statement: text('statement'), status: text('status'),
        motivation: text('motivation'), conclusion: text('conclusion'), experiment_id: text('experiment_id') }, row, () => edit(undefined))
    }}>
      <label>{zh ? '假设' : 'Hypothesis'}<textarea name="statement" required maxLength={2000} defaultValue={value('statement')} /></label>
      <label>{zh ? '依据与验证方法' : 'Motivation and method'}<textarea name="motivation" maxLength={4000} defaultValue={value('motivation')} /></label>
      <label>{zh ? '关联实验' : 'Experiment'}<select name="experiment_id" defaultValue={previous}>
        <option value="">{zh ? '暂不关联' : 'None'}</option>
        {previous && !runs.some(r => r.id === previous) && <option value={previous}>{previous}</option>}
        {runs.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select></label>
      <label>{zh ? '状态' : 'Status'}<select name="status" defaultValue={value('status') || 'open'}>
        {Object.entries(stages).map(([key, label]) => <option value={key} key={key}>{zh ? label : key}</option>)}
      </select></label>
      <label>{zh ? '结论' : 'Conclusion'}<textarea name="conclusion" maxLength={4000} defaultValue={value('conclusion')} /></label>
      <div><button disabled={items.action.busy} type="submit">{zh ? '保存假设' : 'Save hypothesis'}</button>
        <button type="button" onClick={() => edit(undefined)}>{zh ? '取消' : 'Cancel'}</button></div>
    </form> : <>
      <button disabled={!items.query.isSuccess} onClick={() => edit('new')}>＋ {zh ? '新建假设' : 'New hypothesis'}</button>
      {items.rows.map(item => {
        const status = String(item.body.status)
        const linked = runs.find(r => r.id === item.body.experiment_id)
        return <article className={s.block} key={item.id}>
          <small>{zh && Object.hasOwn(stages, status) ? stages[status as keyof typeof stages] : status}</small>
          <b>{String(item.body.statement)}</b>
          <div>{String(item.body.motivation ?? '')}</div>
          {linked && <Link to="/experiments/$experimentId" params={{ experimentId: linked.id }}>{linked.name}</Link>}
          <p>{String(item.body.conclusion ?? '')}</p>
          <div><button onClick={() => edit(item)}>{zh ? '编辑' : 'Edit'}</button>
            <button disabled={items.action.busy} onClick={() => {
              if (window.confirm(zh ? '删除这条假设？' : 'Delete this hypothesis?')) void items.remove(item)
            }}>{zh ? '删除' : 'Delete'}</button></div>
        </article>
      })}
      {items.query.hasNextPage && <button onClick={() => void items.query.fetchNextPage()}>{zh ? '更多' : 'More'}</button>}
    </>}
  </>
}

function Launch({ scope, close }: { scope: string; close: () => void }) {
  const user = useViewer().profile.user_id
  const zh = useTranslation().i18n.language.startsWith('zh')
  const bots = useQuery(botsQuery(user))
  const devices = useInfiniteQuery(deviceList(user))
  const [selected, select] = useState('')
  const eligible = bots.data?.filter(bot => bot.projects.includes(scope)) ?? []
  const bot = eligible.find(b => b.id === selected) ?? eligible[0]
  const allowed = [bot?.home_device, ...(bot?.allowed_devices ?? [])].filter(Boolean)
  const targets = devices.data?.pages.flatMap(p => p.items).filter(d => !allowed.length || allowed.includes(d.id)) ?? []
  const write = useAction()
  const confirm = useStepUp()
  const client = useQueryClient()
  const attempt = useRef<{ key: string; plan: string } | null>(null)
  return <form className={s.editor} onSubmit={event => {
    event.preventDefault()
    if (!bot) return
    const fields = new FormData(event.currentTarget)
    const text = (name: string) => String(fields.get(name) ?? '').trim()
    let steps: unknown
    try { steps = JSON.parse(text('steps')) } catch { steps = null }
    if (!Array.isArray(steps) || !steps.length || steps.length > 32 || steps.some(step =>
      !Array.isArray(step) || !step.length || step.length > 64 || step.some(a => typeof a !== 'string' || !a.trim() || a.length > 2048))) {
      write.setError(zh ? '每步需提供完整的程序和参数数组，最多 32 步。' : 'Provide 1–32 complete argument arrays.')
      return
    }
    const log = text('metrics')
    if (log) {
      if (steps.length === 32 || log.startsWith('-') || [...log].some(char => char.charCodeAt(0) < 32)) {
        write.setError(zh ? '自动采集需要一个可用的日志路径和一个空余步骤。' : 'Provide a log path and leave one step for collection.')
        return
      }
      steps.push([text('python') || 'python', '-m', 'mantle_sdk', 'import', log, '--project',
        scope.split(':').at(-1), '--name=' + text('title')])
    }
    const gpu = text('gpu')
    const body: components['schemas']['CreateTask'] = {
      bot_id: bot.id, title: text('title'), scope_id: scope, priority: Number(text('priority')),
      description: 'Mantle · ' + (scope.split(':').at(-1) ?? ''),
      device_job: { op: 'compute.job' as const, device_id: text('device'), cwd: text('cwd'), steps: steps as string[][],
        timeout_s: Number(text('timeout')), data_devices: [], vram_gb: Number(text('vram')),
        gpu: gpu === 'nvidia' || gpu === 'amd' ? gpu : null, return_home: false },
    }
    const plan = JSON.stringify(body)
    if (attempt.current?.plan !== plan) attempt.current = { plan, key: uuid() }
    const key = attempt.current.key
    void write.action(async () => {
      await confirm(async headers => responseData(await api.POST('/v1/tasks', { body, headers })), false, key)
      await client.invalidateQueries({ queryKey: [...m2Key(user), 'tasks'] })
      close()
    })
  }}>
    <QueryStatus {...bots}/><QueryStatus {...devices}/><ActionError error={write.error}/>
    <label>{zh ? '实验名称' : 'Run name'}<input required name="title" maxLength={120} /></label>
    <label>Bot<select required value={bot?.id ?? ''} onChange={e => select(e.target.value)}>
      {eligible.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
    </select></label>
    {!bot && bots.isSuccess && <small>{zh ? '请先将 Bot 加入本项目，并授权设备任务。' : 'Add a bot to this project and allow device jobs.'}</small>}
    <label>{zh ? '执行设备' : 'Device'}<select required name="device" key={bot?.id}>
      <option value="">{zh ? '请选择设备' : 'Choose device'}</option>
      {targets.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
    </select></label>
    {devices.hasNextPage && <button type="button" onClick={() => void devices.fetchNextPage()}>{zh ? '更多设备' : 'More devices'}</button>}
    <label>{zh ? '设备工作目录（绝对路径）' : 'Working directory'}<input name="cwd" required maxLength={2048} placeholder="/workspace/train" /></label>
    <label>{zh ? '训练步骤 · JSON 参数数组' : 'Steps · JSON argument arrays'}
      <textarea required name="steps" maxLength={40000} placeholder='[["python", "train.py"]]' /></label>
    <div className={s.columns}>
      <label>GPU<select name="gpu"><option value="">{zh ? '不限' : 'Any'}</option><option value="nvidia">NVIDIA</option><option value="amd">AMD</option></select></label>
      <label>{zh ? '显存 GB' : 'VRAM GB'}<input name="vram" type="number" min={0} max={4096} defaultValue={0} required /></label>
      <label>{zh ? '优先级' : 'Priority'}<input name="priority" type="number" min={-100} max={100} defaultValue={0} required /></label>
      <label>{zh ? '超时（秒）' : 'Timeout (s)'}<input name="timeout" type="number" min={1} max={86400} defaultValue={3600} required /></label>
    </div>
    <details>
      <summary>{zh ? '训练结束后自动采集指标' : 'Collect metrics after training'}</summary>
      <p>{zh ? '设备上的 Python 需已安装 mantle-sdk 并配置 MANTLE_URL 和 MANTLE_TOKEN。训练脚本已上报时请留空，避免重复。' : 'Requires mantle-sdk, MANTLE_URL and MANTLE_TOKEN on your device. Leave blank if the training script reports metrics.'}</p>
      <label>{zh ? '日志路径（可选）' : 'Log path (optional)'}<input name="metrics" maxLength={1024} placeholder="runs/metrics.jsonl" /></label>
      <label>{zh ? 'Python 解释器' : 'Python executable'}<input name="python" maxLength={512} placeholder="python" /></label>
    </details>
    <small>{zh ? '提交后按设备权限调度，可能立即执行。请勿填写密钥。在训练脚本中用 SDK 上报指标，项目名为 ' : 'Submission may start execution immediately. No secrets in arguments. Report metrics via SDK project '}<b>{scope.split(':').at(-1)}</b></small>
    <div><button type="submit" disabled={write.busy || !bot || !targets.length}>{zh ? '提交设备任务' : 'Submit device job'}</button>
      <button type="button" onClick={close} disabled={write.busy}>{zh ? '取消' : 'Cancel'}</button></div>
  </form>
}

function Scheduled({ task }: { task: Task }) {
  const user = useViewer().profile.user_id
  const action = useAction()
  const zh = useTranslation().i18n.language.startsWith('zh')
  const client = useQueryClient()
  return <div className={s.block}>
    <TaskCard task={task} inline />
    {['queued','paused','waiting'].includes(task.status) && <form key={task.version} className={s.row} onSubmit={event => {
      event.preventDefault()
      const priority = Number(new FormData(event.currentTarget).get('priority'))
      void action.action(async () => {
        responseData(await api.PATCH('/v1/tasks/{task_id}', {
          params: { path: { task_id: task.id } }, body: { version: task.version, priority },
        }))
        await client.invalidateQueries({ queryKey: [...m2Key(user), 'tasks'] })
      })
    }}>
      <label>{zh ? '优先级' : 'Priority'} <input type="number" name="priority" min={-100} max={100} defaultValue={task.priority} required /></label>
      <button disabled={action.busy}>{zh ? '调整' : 'Update'}</button>
    </form>}
    <ActionError error={action.error}/>
  </div>
}

export function LabTools({ scope, runs }: { scope?: string; runs: Experiment[] }) {
  const user = useViewer().profile.user_id
  const zh = useTranslation().i18n.language.startsWith('zh')
  const [view, show] = useState<'queue' | 'hypothesis' | 'launch'>('queue')
  const tasks = useQuery({ ...tasksQuery(user, scope ? { scope } : {}), refetchInterval: 10000 })
  const jobs = tasks.data?.filter(t => t.has_device_job && (!scope || t.scope_id === scope))
    .sort((a,b) => b.priority - a.priority) ?? []
  return <>
    <div className={s.switcher}>
      <button aria-pressed={view === 'queue'} onClick={() => show('queue')}>{zh ? '设备任务' : 'Jobs'} · {jobs.length}</button>
      <button aria-pressed={view === 'hypothesis'} onClick={() => show('hypothesis')}>{zh ? '假设' : 'Hypotheses'}</button>
      <button aria-pressed={view === 'launch'} onClick={() => show('launch')}>＋ {zh ? '启动实验' : 'Launch'}</button>
    </div>
    {view === 'queue' ? <><QueryStatus {...tasks}/>{jobs.map(job => <Scheduled task={job} key={job.id} />)}</>
      : !scope ? <p>{zh ? '请先在左栏选择或新建科研项目。' : 'Select or create a research project first.'}</p>
        : view === 'hypothesis' ? <Hypotheses scope={scope} runs={runs}/> : <Launch scope={scope} close={() => show('queue')}/>}
  </>
}
