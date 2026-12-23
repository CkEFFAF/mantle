import { BookOpen, Images, Network, Plus, RotateCcw, Upload, Volume2, X } from 'lucide-react'
import { createContext, use, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import url from './learning.html?url&no-inline'
import styles from './learning.module.css'

// The layout API stores the same fixed panel keys across surfaces, just as it
// does for the research reader and the daily calendar. Study data stays private.
export const studyIds = { lib: 'overview', vis: 'experiments', graph: 'records' } as const
export type View = keyof typeof studyIds
export function studyPanel(id: string, zh: boolean) {
  if (id === studyIds.lib) return { view: 'lib' as const, icon: BookOpen, name: zh ? '知识库' : 'Reading' }
  if (id === studyIds.vis) return { view: 'vis' as const, icon: Images, name: zh ? '图形库' : 'Visuals' }
  if (id === studyIds.graph) return { view: 'graph' as const, icon: Network, name: zh ? '知识网' : 'Knowledge map' }
}

export type Course = { id: string; name: string; total: number; linked: number; edges: number; personal: boolean }
export type Catalog = { topic: string; due: number; items: Course[]; refs: { title: string; index: number }[] }
export const Study = createContext<{
  catalog?: Catalog
  course: string
  browse: (panel: string, course?: string) => void
  preview: (title: string, text: string) => void
  connect: (frame: HTMLIFrameElement, view: View, ready: () => void) => () => void
  send: (action: string, value?: string | number, view?: View) => void
  status: string
  failed: boolean
  retry: () => void
  import: () => void
} | null>(null)

export function StudyTab({ view, active = true, preload }: { view: View; active?: boolean; preload?: boolean }) {
  // Keep visited panes mounted for drafts, but do not load unused tabs.
  const [visited, visit] = useState(active)
  const [attempt, retry] = useState(0)
  useEffect(() => { if (active) visit(true) }, [active])
  if (!active && !visited && !preload) return null
  return <div className={styles.slot} data-study-active={active || undefined} hidden={!active}>
    <StudyFrame key={attempt} view={view} retry={() => retry(n => n + 1)} />
  </div>
}

function StudyFrame({ view, retry }: { view: View; retry: () => void }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const study = use(Study)
  const detach = useRef<() => void>(undefined)
  const [ready, signal] = useState(false)
  const [slow, warn] = useState(false)
  useEffect(() => () => detach.current?.(), [])
  useEffect(() => {
    if (ready) return
    const timer = window.setTimeout(() => warn(true), 10000)
    return () => window.clearTimeout(timer)
  }, [ready])
  const item = studyPanel(studyIds[view], zh)
  if (!study || !item) return null
  const Icon = item.icon
  return <>
    <iframe className={styles.frame} title={item.name} referrerPolicy="no-referrer" sandbox="allow-scripts" src={url}
      onLoad={event => { detach.current?.(); detach.current = study.connect(event.currentTarget, view, () => signal(true)) }} />
    {!ready && <div className={styles.opening} role="status">
      <Icon size={17} />{zh ? '正在打开' + item.name + '…' : 'Opening ' + item.name + '…'}
      {slow && <button onClick={retry}>{zh ? '重试' : 'Retry'}</button>}
    </div>}
  </>
}

export function StudyCourses() {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const study = use(Study)
  if (!study) return null
  const { catalog, send } = study
  return <section className={styles.courses}>
    <div>{zh ? '学习空间' : 'Courses'}
      <button onClick={() => send('new', undefined, 'graph')} aria-label={zh ? '新建学习空间' : 'New course'}>
        <Plus size={14} />{zh ? '新建' : 'New'}</button>
    </div>
    {catalog?.items.map(course => <div key={course.id} data-current={course.id === catalog.topic}>
      <button className={styles.course} aria-pressed={course.id === catalog.topic} onClick={() => send('topic', course.id, 'lib')}>
        <svg viewBox="0 0 32 32" width="27" aria-hidden>
          <circle cx="16" cy="16" r="13" fill="none" stroke="var(--border)" strokeWidth="3" />
          <circle cx="16" cy="16" r="13" fill="none" stroke="var(--primary)" strokeWidth="3"
            pathLength="100" strokeDasharray={100 * course.linked / (course.total || 1) + ' 100'} transform="rotate(-90 16 16)" />
        </svg>
        <span><b>{course.name}</b><small>{course.linked}/{course.total} · {course.edges} {zh ? '条联系' : 'links'}</small></span>
      </button>
      {course.personal && <button aria-label={(zh ? '删除空间 ' : 'Delete course ') + course.name} onClick={() => {
        if (window.confirm(zh ? '删除「' + course.name + '」及其学习进度？' : 'Delete this course and its progress?')) send('delete', course.id)
      }}><X size={13} /></button>}
    </div>)}
    {!!catalog?.refs.length && <><div>{zh ? '参考材料' : 'Materials'}</div>
      {catalog.refs.map(({ index, title }) => <button key={index} onClick={() => send('ref', index, 'graph')}>
        <BookOpen size={14} /><span title={title}>{title}</span></button>)}</>}
  </section>
}

export function StudyTools() {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const study = use(Study)
  if (!study) return null
  const { catalog, send, status, failed, retry } = study
  const voice = zh ? '配音设置' : 'Voice settings'
  return <div className={styles.tools}>
    <select aria-label={zh ? '学习空间' : 'Course'} value={catalog?.topic ?? ''} onChange={e => send('topic', e.target.value)}>
      {catalog?.items.map(course => <option key={course.id} value={course.id}>{course.name}</option>)}
    </select>
    <button aria-label={voice} title={voice} onClick={() => send('voice')}><Volume2 size={15} /></button>
    <button onClick={study.import} title={zh ? '导入' : 'Import'}><Upload size={14} />{zh ? '导入' : 'Import'}</button>
    <button title={zh ? '复习' : 'Review'} onClick={() => send('review', undefined, 'graph')}><RotateCcw size={14} />{zh ? '复习' : 'Review'}</button>
    <small role="status" data-failed={failed} title={status}>{status}</small>
    {failed && <button onClick={retry}>{zh ? '重试' : 'Retry'}</button>}
  </div>
}
