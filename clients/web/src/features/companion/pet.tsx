import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import { Check, Pause, Play, Square, Timer } from 'lucide-react'
import { lazy, Suspense, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { workspaceFeatures } from '../auth/features'
import { useUnread } from '../workbench/mobile-tabs'
import { usePending } from '../surfaces/tools'
import { Bubbles, useStudyAction } from './shortcuts'
import { useViewer } from '../auth/viewer'
import { experimentListQuery } from '../experiments/queries'
import { useWorkbench } from '../workbench/layout'
import { botsQuery, tasksQuery } from '../workbench/queries'
import { Mascot } from './animal'
import { MiniWindow } from './mini'
import type { MiniKind } from './mini'
import { useMove } from './move'
import { countdown } from './state'
import { useActivity, useClock } from './updates'
import styles from './pet.module.css'

// The mascot renders with the workspace. Editors, token setup and chat load separately.
const loadPanel = () => import('./quick-panel').then(module => ({ default: module.QuickPanel }))
const QuickPanel = lazy(loadPanel)

export default function Companion({ docked, minimal, scope }: { docked: boolean; minimal?: boolean; scope?: string }) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const { companion, connection } = useWorkbench()
  const study = useStudyAction()
  const { prefs, open, close, target } = companion
  const enabled = !!useQuery(workspaceFeatures).data?.approvals
  const approvals = usePending(user, enabled)
  const pending = enabled && approvals.isSuccess ? approvals.data.filter(item => item.status === 'pending').length : undefined
  const inbox = useUnread(user)
  const move = useMove(companion, docked)
  const [hover, hint] = useState(false)
  // Prototype: clicking Mo toggles the bubble ring; a bubble opens a small window (小窗).
  const [ring, setRing] = useState(false)
  const [mini, setMini] = useState<MiniKind>()
  const [greet, welcome] = useState(true)
  const id = useId()
  const param = useRouterState({ select: ({ location }) => new URLSearchParams(location.searchStr).get('scope') ?? '' })
  const leave = useRef<number | undefined>(undefined)
  const bots = useQuery({ ...botsQuery(user), staleTime: 30_000 })
  const tasks = useQuery({ ...tasksQuery(user), staleTime: 15_000, refetchInterval: 30_000 })
  const labs = useInfiniteQuery({ ...experimentListQuery(user, '', ''), staleTime: 10_000,
    retry: false, refetchInterval: target ? 15_000 : 45_000, enabled: !prefs.quiet || !!target })
  const experiments = labs.data?.pages.flatMap(page => page.items)
  const offline = connection === 'offline'
  const taskData = offline || tasks.isError ? undefined : tasks.data
  const labData = offline || labs.isError ? undefined : experiments
  const active = taskData?.filter(task => ['running', 'waiting', 'queued'].includes(task.status)) ?? []
  const waiting = active.filter(task => task.status === 'waiting')
  const running = active.filter(task => task.status === 'running')
  const trials = labData?.filter(item => item.status === 'running') ?? []
  const news = useActivity(taskData, labData)
  const until = prefs.focusUntil
  const now = useClock(until)
  const focus = (!!until && until > now) || !!prefs.remaining
  const finished = !!until && !focus
  const duration = prefs.remaining ? countdown(prefs.remaining, 0) : focus && until ? countdown(until, now) : ''
  const compact = !target && (!!minimal || (!move.moving && (focus || finished)))
  const preview = target?.destination === 'approvals'
  const notice = prefs.quiet || focus ? undefined : news
  const pose = focus ? 'focus' : finished ? 'happy' : notice?.pose ?? (waiting.length ? 'waiting'
    : trials.length ? 'lab' : running.length ? 'working' : 'idle')
  const count = pending || trials.length + active.length
  const title = zh ? 'Mantle 助手' : 'Mantle assistant'
  const note = finished ? zh ? '专注结束，休息一下吧' : 'Focus complete. Take a break.'
    : focus ? (zh ? '专注中 ' : 'Focusing ') + duration
    : offline ? zh ? '连接中断，等待恢复' : 'Waiting for connection'
    : pending ? zh ? pending + ' 项审批等你处理' : pending + ' pending approvals'
    : waiting.length ? zh ? `有 ${waiting.length} 个任务在等待` : `${waiting.length} waiting`
    : trials.length ? zh ? `${trials.length} 个实验正在运行` : `${trials.length} running experiments`
    : running.length ? zh ? `Bot 正在处理 ${running.length} 个任务` : `${running.length} running tasks`
    : active.length ? zh ? `${active.length} 个任务排队中` : `${active.length} queued tasks`
    : zh ? '点我看动态，拖动可换位置' : 'Click for activity, drag to move'
  // Only speak up when there is something to say; the idle "click me" hint covered panel content (prototype: badge only).
  const idle = !finished && !offline && !pending && !active.length && !trials.length
  const showHint = hover || (!prefs.quiet && ((greet && !idle) || finished || !!notice) && !focus)
  const message = notice ? (notice.kind === 'lab' ? zh ? '实验' : 'Experiment' : zh ? '任务' : 'Task') +
    (notice.pose === 'happy' ? zh ? '已完成' : ' finished' : notice.pose === 'waiting' ? zh ? '需要关注' : ' needs attention'
      : zh ? '已启动' : ' started') + ' · ' + notice.label : note
  useEffect(() => {
    if (!ring && !mini) return
    function escape(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector('[role=dialog][aria-modal=true]')) return
      if (mini) setMini(undefined)
      else setRing(false)
    }
    addEventListener('keydown', escape)
    return () => removeEventListener('keydown', escape)
  }, [ring, mini])
  useEffect(() => {
    const timer = window.setTimeout(() => welcome(false), 5200)
    return () => { window.clearTimeout(timer); window.clearTimeout(leave.current) }
  }, [])
  function hoverIn() {
    window.clearTimeout(leave.current)
    hint(true)
    if (!target) void loadPanel().catch(() => {})
  }
  function hoverOut() {
    window.clearTimeout(leave.current)
    leave.current = window.setTimeout(() => {
      if (!move.container.current?.querySelector('[data-bubbles] :focus')) hint(false)
    }, 420)
  }
  function dismiss() {
    close()
    hint(false)
    welcome(false)
    move.button.current?.focus({ preventScroll: true })
  }
  function openFromMini(...args: Parameters<typeof open>) {
    setMini(undefined)
    setRing(false)
    open(...args)
  }
  const size = duration ? 164 : 126
  const position = compact && minimal ? { width: size, height: 24, left: 104, bottom: 1 }
    : compact ? { width: size, height: 36,
    left: Math.min(innerWidth - size - 8, Math.max(8, move.style.left + (move.style.width - size) / 2)),
    top: Math.min(innerHeight - 68, move.style.top + move.style.height - 42) } : move.style
  return <div ref={move.container} className={styles.host} data-assistant="" style={position}
    data-capsule={compact || undefined} data-docked={compact && minimal || undefined} onMouseEnter={hoverIn} onMouseLeave={hoverOut}
    onKeyDown={event => {
      if (event.key === 'Escape' && !target && hover) {
        event.preventDefault()
        move.button.current?.focus({ preventScroll: true })
        hint(false)
      }
    }}
    data-moving={move.moving || undefined} data-pose={pose}
    onBlur={event => { if (target && event.relatedTarget && !event.relatedTarget.closest('[data-step-up]') && !event.currentTarget.contains(event.relatedTarget)) close() }}>
    <button ref={move.button} type="button" className={styles.pet} aria-label={title} aria-describedby={compact ? undefined : id + '-count'} aria-expanded={!!target || ring || !!mini}
      aria-controls={target ? id : undefined} onContextMenu={event => {
        event.preventDefault()
        if (!compact && !target) hoverIn()
      }}
      onFocus={event => { if (event.currentTarget.matches(':focus-visible')) hint(true) }} onBlur={event => { if (!move.container.current?.contains(event.relatedTarget)) hint(false) }}
      {...move.handlers} onPointerDown={minimal ? undefined : move.handlers.onPointerDown}
      onClick={event => {
        if (compact) { move.handlers.onClick(event); return }
        if (event.detail !== 0 && move.moving) return
        if (target) close()
        hint(false); welcome(false)
        if (ring || mini) { setRing(false); setMini(undefined) } else setRing(true)
      }}>
      {compact ? <><Timer size={15} />{duration ? <time>{duration}</time> : finished
        ? zh ? '时间到' : 'Done' : zh ? '专注' : 'Focus'}</> : <Mascot kind={prefs.character} pace={prefs.slow ? 1.4 : 1} pose={pose}
        moving={move.moving} greeting={hover || !!target} />}
    </button>
    {compact ? <>
      {focus ? <button onClick={companion.pause} aria-label={prefs.remaining
        ? zh ? '继续专注' : 'Resume focus' : zh ? '暂停专注' : 'Pause focus'}>
        {prefs.remaining ? <Play /> : <Pause />}</button> : !finished &&
        <button onClick={companion.start} aria-label={zh ? '开始专注' : 'Start focus'}><Play /></button>}
      {(focus || finished) && <button onClick={companion.stop}
        aria-label={zh ? '结束专注' : 'Stop focus'}>{finished ? <Check /> : <Square />}</button>}
    </> : <span id={id + '-count'} className={styles.indicator}>
      {focus ? <span className={styles.time}>{duration}</span>
        : finished || count > 0 ? <span className={styles.badge} data-urgent={!!pending || undefined}>{finished ? <Check size={13} /> : count > 99 ? '99+' : count}</span> : null}
    </span>}
    {!move.moving && ((!target && ring) || preview) && !compact && <Bubbles style={move.style} enabled={enabled}
      approvals={pending} unread={inbox.data} resources={() => { hint(false); setMini(mini === 'resources' ? undefined : 'resources') }} run={key => {
        hint(false)
        if (target) close()
        if (key === 'focus') { companion.start(); welcome(false); setRing(false); setMini(undefined) }
        else if (key === 'import' || key === 'review') { setRing(false); study.start(key) }
        else if (key === 'ask' || key === 'approvals' || key === 'notifications' || key === 'shortcuts' || key === 'note') setMini(mini === key ? undefined : key)
        else { setRing(false); open(undefined, key) }
      }} />}
    {mini && !move.moving && !compact && <MiniWindow kind={mini} scope={scope ?? param} anchor={{ ...move.style, height: move.style.height ?? move.style.width }}
      openFull={openFromMini}
      close={() => { setMini(undefined); move.button.current?.focus({ preventScroll: true }) }} />}
    {!move.moving && !compact && !ring && !mini && (target || (!hover && showHint)) && <div ref={move.floating} className={styles.float} onMouseEnter={hoverIn} onMouseLeave={hoverOut}>
      {target ? <Suspense fallback={<span className={styles.bubble} role="status">{t('loading')}</span>}>
        <QuickPanel key={target.bot ?? target.destination ?? 'home'} id={id} dismiss={dismiss} reset={move.reset} title={title}
          target={target.bot} scope={scope ?? param} tasks={tasks} bots={bots} labs={labs} duration={duration} finished={finished}
          enabled={enabled} pending={pending} unread={inbox.data} notice={notice} />
      </Suspense> : <button type="button" className={styles.bubble} onClick={() => open()}>{message}</button>}
    </div>}
  </div>
}
