import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useRouterState } from '@tanstack/react-router'
import {
  Activity, Bell, BookOpen, ChartNoAxesColumn, CheckCheck, Crosshair, FlaskConical, Gauge, Inbox, LayoutGrid,
  MessageCirclePlus, MessageSquareText, MoreHorizontal, Send, ShieldCheck, Workflow, X,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { workspaceFeatures } from '../auth/features'
import { useViewer, viewerKey } from '../auth/viewer'
import { Approval } from '../inbox/approval'
import { BotAvatar } from '../workbench/avatar'
import { useWorkbench } from '../workbench/layout'
import { botsQuery, m2Key } from '../workbench/queries'
import mascot from './mascot.png'
import { ResourceCards } from './resources'
import styles from './xiaomo.module.css'

type Window = 'ask' | 'res' | 'appr' | 'note' | 'more'
const bubbles = [
  ['ask', MessageSquareText], ['res', Gauge], ['focus', Crosshair], ['appr', ShieldCheck], ['note', Bell], ['more', MoreHorizontal],
] as const

// Mo sits at the bottom left of the content (m32 §6), clear of chat composers that usually sit on the right.
// Bubbles fan out on an arc up and to the right; windows open to the right of the arc.
const radius = 186
const position = (index: number) => {
  const angle = (96 - 18 * index) * Math.PI / 180
  return { left: 38 + radius * Math.cos(angle), top: 58 - radius * Math.sin(angle) }
}

// Follow the right edge of the side bars so Mo stays over the content, also in focus mode and narrow layouts.
function useAnchor(focus: boolean) {
  const path = useRouterState({ select: ({ location }) => location.pathname })
  const [left, setLeft] = useState(16)
  useEffect(() => {
    function measure() {
      const edges = [...document.querySelectorAll('[data-mantle-workspace] :is(nav, aside)')]
        .map((element) => element.getBoundingClientRect())
        .filter((rect) => rect.width > 0 && rect.left < innerWidth / 2)
        .map((rect) => rect.right)
      setLeft(Math.max(0, ...edges) + 14)
    }
    const frame = requestAnimationFrame(measure)
    const observer = new ResizeObserver(measure)
    observer.observe(document.body)
    return () => { cancelAnimationFrame(frame); observer.disconnect() }
  }, [focus, path])
  return left
}

function useFocusMode() {
  const [focus, setFocus] = useState(false)
  useEffect(() => {
    const root = document.documentElement
    if (focus) root.dataset.mantleFocus = ''
    else delete root.dataset.mantleFocus
    return () => { delete root.dataset.mantleFocus }
  }, [focus])
  return [focus, setFocus] as const
}

function Ask({ done }: { done: () => void }) {
  const { t } = useTranslation()
  const { openNew } = useWorkbench()
  const [text, setText] = useState('')
  function submit(event: FormEvent) {
    event.preventDefault()
    const prompt = text.trim()
    if (!prompt) return
    done()
    openNew(undefined, undefined, prompt)
  }
  return <form className={styles.ask} onSubmit={submit}>
    <p className={styles.muted}>{t('assistant.ask.hint')}</p>
    <label className={styles.hidden} htmlFor="xiaomo-ask">{t('assistant.ask.label')}</label>
    <textarea id="xiaomo-ask" rows={3} maxLength={4000} autoFocus value={text} placeholder={t('assistant.ask.placeholder')}
      onChange={(event) => setText(event.target.value)}
      onKeyDown={(event) => { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) submit(event) }} />
    <button className={styles.send} disabled={!text.trim()}><Send size={15} />{t('assistant.ask.send')}</button>
  </form>
}

function Approvals({ user, enabled }: { user: string; enabled: boolean }) {
  const { t } = useTranslation()
  const cache = useQueryClient()
  const bots = useQuery(botsQuery(user))
  const queryKey = [...viewerKey(user), 'approvals', 'pending', 'xiaomo']
  const list = useQuery({
    queryKey, enabled, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/approvals', { signal, params: { query: { status: 'pending', limit: 20 } } })),
  })
  if (!enabled) return <p className={styles.muted}>{t('assistant.appr.empty')}</p>
  if (list.isPending) return <p role="status" className={styles.muted}>{t('loading')}</p>
  if (list.isError) return <p role="alert" className={styles.muted}>{t('errors.service_unavailable')}</p>
  return <>
    {!list.data.length && <div className={styles.empty}><CheckCheck size={22} /><p>{t('assistant.appr.empty')}</p></div>}
    {list.data.map((row) => {
      const bot = bots.data?.find((item) => item.id === row.bot_id)
      return <article key={row.id} className={styles.item}>
        <header><BotAvatar bot={bot} /><b>{bot?.name ?? t('inbox.bot')}</b></header>
        <Approval user={user} approval={row} disabled={list.isFetching}
          done={() => {
            cache.setQueryData<typeof list.data>(queryKey, (data) => data?.filter((item) => item.id !== row.id))
            void cache.invalidateQueries({ queryKey: [...viewerKey(user), 'approvals'] })
          }}
          refresh={() => void list.refetch()} />
      </article>
    })}
    <Link className={styles.more} to="/approvals">{t('assistant.appr.all')}</Link>
  </>
}

function Notices({ user }: { user: string }) {
  const { t } = useTranslation()
  const bots = useQuery(botsQuery(user))
  const feed = useQuery({
    queryKey: [...m2Key(user), 'inbox', 'xiaomo'], retry: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/notifications', { signal, params: { query: { view: 'unread', limit: 10 } } })),
  })
  if (feed.isPending) return <p role="status" className={styles.muted}>{t('loading')}</p>
  if (feed.isError) return <p role="alert" className={styles.muted}>{t('errors.service_unavailable')}</p>
  return <>
    {!feed.data.items.length && <div className={styles.empty}><Inbox size={22} /><p>{t('assistant.note.empty')}</p></div>}
    {feed.data.items.map((row) => <article key={row.id} className={styles.item}>
      <header><BotAvatar bot={bots.data?.find((bot) => bot.id === row.source.bot_id)} /><b>{row.title}</b></header>
      <p className={styles.muted}>{row.body}</p>
    </article>)}
    <Link className={styles.more} to="/inbox">{t('assistant.note.all')}</Link>
  </>
}

function More({ memory, done }: { memory: boolean; done: () => void }) {
  const { t } = useTranslation()
  const { openNew, search } = useWorkbench()
  const links: [string, ReactNode, string][] = [
    ['/tasks', <Activity key="i" size={18} />, 'tasks'], ['/inbox', <Inbox key="i" size={18} />, 'inbox'],
    ['/automations', <Workflow key="i" size={18} />, 'auto'], ['/experiments', <FlaskConical key="i" size={18} />, 'exp'],
    ...(memory ? [['/memory', <BookOpen key="i" size={18} />, 'memory'] as [string, ReactNode, string]] : []),
    ['/usage', <ChartNoAxesColumn key="i" size={18} />, 'usage'],
  ]
  return <>
    <div className={styles.quick}>
      <button onClick={() => { done(); openNew() }}><MessageCirclePlus size={18} /><span>{t('assistant.more.chat')}</span></button>
      {links.map(([to, icon, name]) => <Link key={to} to={to} onClick={done}>{icon}<span>{t('assistant.more.' + name)}</span></Link>)}
      <button onClick={() => { done(); search() }}><LayoutGrid size={18} /><span>{t('assistant.more.tools')}</span></button>
    </div>
    <p className={styles.muted}>{t('assistant.more.hint')}</p>
  </>
}

export default function Xiaomo() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const user = profile.user_id
  const features = useQuery(workspaceFeatures)
  const approvalsOn = !!features.data?.approvals
  const [open, setOpen] = useState(false)
  const [win, setWin] = useState<Window | null>(null)
  const [focus, setFocus] = useFocusMode()
  const left = useAnchor(focus)
  const [notice, setNotice] = useState('')
  const face = useRef<HTMLButtonElement>(null)
  const pending = useQuery({
    queryKey: [...viewerKey(user), 'approvals', 'pending', 'count'], enabled: approvalsOn, retry: false, refetchInterval: 30_000,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/approvals', { signal, params: { query: { status: 'pending', limit: 99 } } })).length,
  })
  const unread = useQuery({
    queryKey: [...m2Key(user), 'inbox', 'badge'], retry: false, refetchInterval: 30_000,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/notifications', { signal, params: { query: { view: 'unread', limit: 1 } } })).unread_count,
  })
  const counts: Partial<Record<Window, number>> = { appr: pending.data ?? 0, note: unread.data ?? 0 }
  const total = (counts.appr ?? 0) + (counts.note ?? 0)
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      if (document.querySelector('[role=dialog][aria-modal=true], [role=alertdialog]')) return
      if (win) { setWin(null); face.current?.focus() } else if (open) setOpen(false)
      else if (focus) { setFocus(false); setNotice(t('assistant.focus.off')) }
    }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  }, [focus, open, setFocus, t, win])
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 3200)
    return () => clearTimeout(timer)
  }, [notice])
  const close = () => { setWin(null); setOpen(false) }
  return <div className={styles.root} style={{ left }} data-open={open || undefined}>
    {open && bubbles.map(([key, Icon], index) => {
      const pressed = key === 'focus' ? focus : win === key
      const count = key === 'focus' ? 0 : counts[key] ?? 0
      return <button key={key} className={styles.bubble} style={{ ...position(index), animationDelay: index * 28 + 'ms' }} aria-pressed={pressed}
        onClick={() => {
          if (key === 'focus') {
            setFocus(!focus)
            setNotice(t(focus ? 'assistant.focus.off' : 'assistant.focus.on'))
          } else setWin(win === key ? null : key)
        }}>
        <Icon size={17} /><span>{t('assistant.bubble.' + key)}</span>
        {count > 0 && <em className={styles.count}>{count > 99 ? '99+' : count}</em>}
      </button>
    })}
    <button ref={face} className={styles.face} aria-expanded={open} aria-label={t(open ? 'assistant.closeMenu' : 'assistant.open') + (total ? ' · ' + t('assistant.pending', { count: total }) : '')}
      title={total ? t('assistant.pending', { count: total }) : t('assistant.name')} data-waiting={total > 0 || undefined}
      onClick={() => { if (open) close(); else setOpen(true) }}>
      <img src={mascot} alt="" width={76} height={110} draggable={false} />
      {!open && total > 0 && <em className={styles.count} aria-hidden="true">{total > 99 ? '99+' : total}</em>}
    </button>
    {win && <section className={styles.window} role="dialog" aria-label={t('assistant.bubble.' + win)}>
      <header><h3>{t('assistant.bubble.' + win)}</h3>
        <button aria-label={t('assistant.closeWindow')} onClick={() => { setWin(null); face.current?.focus() }}><X size={16} /></button>
      </header>
      <div className={styles.body}>
        {win === 'ask' && <Ask done={close} />}
        {win === 'res' && <><p className={styles.muted}>{t('assistant.res.hint')}</p><ResourceCards />
          <Link className={styles.more} to="/usage" onClick={close}>{t('assistant.res.all')}</Link></>}
        {win === 'appr' && <Approvals user={user} enabled={approvalsOn} />}
        {win === 'note' && <Notices user={user} />}
        {win === 'more' && <More memory={!!features.data?.memory} done={close} />}
      </div>
    </section>}
    <p className={styles.toast} aria-live="polite" data-shown={!!notice || undefined}>{notice}</p>
  </div>
}
