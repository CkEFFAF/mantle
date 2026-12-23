import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Bell, CalendarDays, CheckSquare, ChevronDown, Clock3, Zap, Inbox, Medal, Repeat, WandSparkles, Share2, Plus } from 'lucide-react'
import { use, useState } from 'react'
import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useViewer } from '../auth/viewer'
import { workspaceFeatures } from '../auth/features'
import { Study } from '../learning/panels'
import { readLesson } from '../learning/lesson'
import type { Workspace } from '../layouts/data'
import { useWorkbench } from '../workbench/layout'
import { useUnread } from '../workbench/mobile-tabs'
import { m2Key, projectOptions } from '../workbench/queries'
import { ProjectDialog } from './project'
import { useDesk } from './desk'
import { useItems } from './items'
import { useCalendar } from './planner'
import s from './studio.module.css'

export function LearnAction() {
  const study = use(Study)
  const zh = useTranslation().i18n.language.startsWith('zh')
  return <button className={s.mainAction} onClick={() => study?.browse('tasks','new')}><Plus size={15}/>{zh ? '学一个新东西' : 'New course'}</button>
}

export function LearnNav() {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const study = use(Study)
  const { rows } = useItems('org.mantle.learning.course')
  const courses = rows.map(r => readLesson(r.body.lesson))
  const { switchSection, expand } = useDesk()
  const due = study?.catalog?.due ?? 0
  return <section className={s.shortcuts}>
    <LearnAction/>
    <h4>{zh ? '今天' : 'Today'}<button onClick={() => study?.browse('library')}>{zh ? '学习总览' : 'Overview'}</button></h4>
    <button onClick={() => study?.send('review',undefined,'graph')}><Repeat/>{zh ? '复习到期' : 'Review'}<b>{due}</b></button>
    <button onClick={() => { expand(true); switchSection('pending') }}><CheckSquare/>{zh ? '等你批准' : 'Pending'}</button>
    <button onClick={() => study?.browse('tasks')}><WandSparkles/>{zh ? '生成中' : 'Generating'}<b>{courses.filter(c => !c).length}</b></button>
    <button onClick={() => study?.browse('documents')}><Medal/>{zh ? '章节小测' : 'Quizzes'}<b>{courses.reduce((n,c) => n + (c?.quiz.length ?? 0),0)}</b></button>
    <button onClick={() => study?.browse('records')}><Share2/>{zh ? '未挂接的点' : 'Unlinked'}<b>{study?.catalog?.items.reduce((n,c) => n+c.total-c.linked,0)}</b></button>
    {rows.slice(0,4).map(r => <button key={r.id} onClick={() => study?.browse(r.body.lesson ? 'documents' : 'tasks', r.id)}>{String(r.body.title)}</button>)}
  </section>
}

export function useRoutines() {
  const user = useViewer().profile.user_id
  const enabled = !!useQuery(workspaceFeatures).data?.approvals
  return useQuery({ queryKey: [...m2Key(user), 'triggers','studio'], enabled,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/triggers',{ signal, params:{ query:{ limit: 100 } } })),
    staleTime: 25000, refetchInterval: 60000 })
}
// Goal progress: done = 100; otherwise an explicit 0–100 \`progress\` field when present (set when editing the goal).
function goalProgress(goal: { body: Record<string, unknown>; created_at?: string }) {
  if (goal.body.done) return 100
  if (typeof goal.body.progress === 'number') return Math.max(0, Math.min(100, goal.body.progress))
  return 0
}

export function useToday() {
  const { key, user } = useCalendar()
  const query = useQuery({ queryKey:[...key,'today-shortcuts'], queryFn:async ({signal}) =>
    responseData(await api.POST('/v1/records/query', { signal, body:{ types:['todo'],scope:'user:'+user, descendants:false, limit:200 } })),
    staleTime:20000, refetchInterval:60000 })
  const now = new Date()
  const todos = (query.data?.items ?? []).filter(r => r.owner_id === user && !r.body.done)
  const today = todos.flatMap(r => typeof r.body.due === 'string' && new Date(r.body.due).toDateString() === now.toDateString()
    ? [{ time:new Date(r.body.due), text:String(r.body.text) }] : []).sort((a,b) => +a.time- +b.time)
  const goals = (query.data?.items ?? []).filter(r => r.owner_id === user && Array.isArray(r.body.tags) && r.body.tags.includes('goal'))
  return { today, todos, goals, next:today.find(r => r.time > now) }
}

export function DayNav({ store }: { store: Workspace }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { setInbox, setDate, switchSection, expand } = useDesk()
  const { settings } = useWorkbench()
  const count = useUnread(useViewer().profile.user_id).data ?? 0
  const routines = useRoutines().data ?? []
  const { today, todos, goals } = useToday()
  const open = store.getState().open
  return <section className={s.shortcuts}>
    <h4>{zh ? '今天 · ' : 'Today · '}{new Date().toLocaleDateString(zh?'zh-CN':'en',{month:'short',day:'numeric'})}
      <button onClick={() => settings.open({view:'automation',space:'daily'})}>{zh ? '全部自动化' : 'Automations'}</button></h4>
    <button onClick={() => { setDate(new Date()); open('records') }}><CalendarDays/>{zh ? '日程' : 'Agenda'}<b>{today.length}</b></button>
    <button onClick={() => open('files')}><CheckSquare/>{zh ? '待办' : 'To-do'}<b>{todos.filter(r => !(Array.isArray(r.body.tags) && r.body.tags.includes('goal'))).length}</b></button>
    <button onClick={() => { setInbox(true); open('tasks') }}><Inbox/>{zh ? '收件箱' : 'Inbox'}<b>{count}</b></button>
    <button onClick={() => { expand(true); switchSection('pending') }}><Repeat/>{zh ? '例程等你' : 'Pending'}</button>
    <h4>{zh ? '例程' : 'Routines'}<button onClick={() => open('overview')}>{zh ? '全部' : 'All'} {routines.length}</button></h4>
    {routines.slice(0,6).map(row => <button key={row.id} onClick={() => open('overview')}><Clock3/>
      <span>{row.name}<small>{row.next_fire_at && new Date(row.next_fire_at).toLocaleString()} · {row.enabled ? zh ? '正常' : 'On' : zh ? '暂停' : 'Paused'}</small></span></button>)}
    <h4>{zh ? '目标' : 'Goals'}<button onClick={() => open('documents')}>{zh ? '全部' : 'All'}</button></h4>
    {goals.slice(0, 4).map(goal => <button key={goal.id} className={s.goal} onClick={() => open('documents')}>
      <span>{String(goal.body.text)}<small>{goal.body.done ? (zh ? '已完成' : 'Done') : typeof goal.body.due === 'string'
        ? (zh ? '截止 ' : 'Due ') + new Date(goal.body.due).toLocaleDateString(zh ? 'zh-CN' : 'en') : (zh ? '进行中' : 'In progress')}</small>
        <i style={{ '--p': goalProgress(goal) + '%' } as CSSProperties} /></span></button>)}
    {!goals.length && <button className={s.goal} onClick={() => open('documents')}><span><small>{zh ? '还没有目标，点这里设定一个' : 'Set your first goal'}</small></span></button>}
  </section>
}

export function SurfaceHeading({ caption, space }: { caption: string; space?: string }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { date } = useDesk()
  const study = use(Study)
  const topic = study?.catalog?.items.find(item => item.id === study?.catalog?.topic)
  const title = space === 'daily' ? date.toLocaleDateString(i18n.language,{month:'long',day:'numeric',weekday:'short'})
    : space === 'learning' ? topic?.name ?? caption : caption
  return <>
    {space === 'research' ? <ProjectSwitch title={title} /> : <h1 title={title}>{title}</h1>}
    <small>{space === 'daily' ? zh ? '个人日常' : 'Daily' : space === 'learning' ? zh ? '学习' : 'Learning' : zh ? '科研' : 'Research'}</small>
    {space === 'learning' && <LearnAction/>}
    {space !== 'learning' && <NextEvent />}
  </>
}

// Prototype top bar: the next timed item today, e.g. "14:00 组会 · 40 分钟后". Hidden when nothing is left today.
export function NextEvent() {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { next } = useToday()
  if (!next) return null
  const minutes = Math.max(0, Math.round((+next.time - Date.now()) / 60000))
  const time = next.time.toLocaleTimeString(zh ? 'zh-CN' : 'en', { hour: '2-digit', minute: '2-digit', hour12: false })
  const left = minutes >= 60 ? (zh ? `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分后` : `in ${Math.floor(minutes / 60)} h ${minutes % 60} min`)
    : zh ? `${minutes} 分钟后` : `in ${minutes} min`
  return <Link to="/workspace" search={{ space: 'daily' }} className={s.next} title={time + ' ' + next.text}>
    <Clock3 size={15} /><b>{time}</b><span>{next.text}</span><small>{left}</small>
  </Link>
}

// Trigger kinds → prototype badges beside a bot: schedule = 定时, absence = 提醒, event / webhook = 事件唤醒.
export function AutoBadge({ bot }: { bot: string }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const routines = useRoutines().data ?? []
  const counts = { schedule: 0, remind: 0, event: 0 }
  for (const row of routines) {
    if (row.bot_id !== bot || !row.enabled) continue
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

// Prototype research heading: the project name is the switcher (projects moved out of the sidebar).
function ProjectSwitch({ title }: { title: string }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const projects = useQuery(projectOptions(user))
  const [open, setOpen] = useState(false)
  const [creating, create] = useState(false)
  const desk = useDesk()
  return <span className={s.project}>
    <button type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
      <h1 title={title}>{title}</h1><ChevronDown size={15} />
    </button>
    {open && <div className={s.projectMenu} role="menu" onMouseLeave={() => setOpen(false)}>
      <Link role="menuitem" to="/workspace" search={{ space: 'research' }} onClick={() => setOpen(false)}>{zh ? '全部科研' : 'All research'}</Link>
      {projects.data?.map(project => <Link role="menuitem" key={project.id} to="/workspace"
        search={{ space: 'research', scope: project.id }} onClick={() => { setOpen(false); desk.moveReading?.(project.id) }}>
        {project.title || project.id.split(':').at(-1)}</Link>)}
      <button role="menuitem" onClick={() => { setOpen(false); create(true) }}><Plus size={14} />{zh ? '新建项目' : 'New project'}</button>
    </div>}
    {creating && <ProjectDialog research onCreate={desk.moveReading} close={() => create(false)} />}
  </span>
}
