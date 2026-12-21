import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Activity, BookOpen, CalendarDays, FlaskConical, Inbox, LayoutGrid, Maximize2, MessageCirclePlus, NotebookPen, X } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Loading } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { ProviderCards } from '../usage/cards'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { botsQuery } from '../workbench/queries'
import { Note } from './quick-actions'
import { QuickChat } from './quick-chat'
import { Notices, Pending } from './quick-feed'
import { useStudyAction } from './shortcuts'
import type { useCompanion } from './state'
import styles from './mini.module.css'

export type MiniKind = 'ask' | 'resources' | 'approvals' | 'notifications' | 'shortcuts' | 'note'
type OpenFull = ReturnType<typeof useCompanion>['open']

// Prototype 小窗: a small, single-purpose window beside the bubble arc. The full assistant stays one click away.
export function MiniWindow({ kind, close, openFull, anchor, scope }: {
  kind: MiniKind; close: () => void; openFull: OpenFull; scope?: string
  anchor: { left: number; top: number; width: number; height: number }
}) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const titles: Record<MiniKind, string> = {
    ask: zh ? '问一句' : 'Ask', resources: zh ? '资源' : 'Resources', approvals: zh ? '审批与审阅' : 'Approvals',
    notifications: zh ? '通知' : 'Notices', shortcuts: zh ? '快捷入口' : 'Shortcuts', note: zh ? '记一笔' : 'Quick note',
  }
  const box = useRef<HTMLElement>(null)
  const [place, setPlace] = useState<CSSProperties>({ visibility: 'hidden' })
  useLayoutEffect(() => {
    const element = box.current
    if (!element) return
    // Sit on the side of the mascot that faces the screen centre, beyond the bubble arc, bottom-aligned with it.
    const width = Math.min(360, innerWidth - 24)
    const right = anchor.left + anchor.width / 2 > innerWidth / 2
    const gap = 200
    const left = right ? anchor.left - gap - width : anchor.left + anchor.width + gap
    // Anchor by the bottom edge so the window grows upward as content loads; max-height keeps it on screen.
    const bottom = Math.max(12, innerHeight - (anchor.top + anchor.height))
    setPlace({ width, left: Math.max(12, Math.min(innerWidth - width - 12, left)), bottom, maxHeight: innerHeight - bottom - 12 })
  }, [anchor.left, anchor.top, anchor.width, anchor.height, kind])
  return <section ref={box} className={styles.window} role="dialog" aria-label={titles[kind]} style={place} data-mini={kind}>
    <header><h3>{titles[kind]}</h3>
      <button onClick={close} aria-label={zh ? '关闭小窗' : 'Close window'} title={zh ? '关闭小窗' : 'Close window'}><X size={16} /></button>
    </header>
    <div className={styles.body}>
      {kind === 'ask' && <AskMini scope={scope} />}
      {kind === 'resources' && <ProviderCards compact />}
      {kind === 'approvals' && <ApprovalsMini openFull={openFull} />}
      {kind === 'notifications' && <NoticesMini close={close} />}
      {kind === 'shortcuts' && <ShortcutsMini close={close} openFull={openFull} />}
      {kind === 'note' && <Note scope={scope} done={close} />}
    </div>
  </section>
}

function useBots() {
  const user = useViewer().profile.user_id
  return useQuery({ ...botsQuery(user), staleTime: 30_000 })
}

function AskMini({ scope }: { scope?: string }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const bots = useBots()
  const options = (bots.data ?? []).filter(bot => bot.status === 'active' && (!scope || !scope.includes('/project:') || bot.projects.includes(scope)))
  const [chosen, choose] = useState<string>()
  const [draft, setDraft] = useState<string>()
  const bot = options.find(item => item.id === chosen) ?? options[0]
  const quick = zh ? ['现在跑什么最便宜？', '今天还剩什么事？', '帮我总结刚才的进展'] : ['What is cheapest to run now?', 'What is left today?', 'Summarize recent progress']
  if (bots.isPending) return <Loading lines={2} compact />
  if (!bot) return <p className={styles.muted}>{zh ? '还没有可用的 Bot。' : 'No active bots yet.'}</p>
  return <>
    <p className={styles.muted}>{zh ? '不打开对话，直接问。' : 'Ask without leaving what you are doing.'}</p>
    {options.length > 1 && <div className={styles.chips}>{options.slice(0, 6).map(item =>
      <button key={item.id} aria-pressed={item.id === bot.id} onClick={() => choose(item.id)}><BotAvatar bot={item} />{item.name}</button>)}</div>}
    <div className={styles.chat}><QuickChat key={bot.id + (draft ?? '')} bot={bot} project={scope?.includes('/project:') ? scope : undefined} draft={draft} /></div>
    <div className={styles.chips}>{quick.map(text => <button key={text} onClick={() => setDraft(text)}>{text}</button>)}</div>
  </>
}

function ApprovalsMini({ openFull }: { openFull: OpenFull }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const enabled = !!useQuery(workspaceFeatures).data?.approvals
  const bots = useBots()
  if (!enabled) return <p className={styles.muted}>{zh ? '没有要你批的事。' : 'Nothing to approve.'}</p>
  return <>
    <Pending members={bots.data ?? []} edit={(bot, draft) => openFull(bot, undefined, draft)} />
    <Link className={styles.more} to="/approvals">{zh ? '全部审批' : 'All approvals'}</Link>
  </>
}

function NoticesMini({ close }: { close: () => void }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const bots = useBots()
  return <>
    <Notices members={bots.data ?? []} dismiss={close} />
    <Link className={styles.more} to="/inbox" onClick={close}>{zh ? '打开收件箱' : 'Open inbox'}</Link>
  </>
}

function ShortcutsMini({ close, openFull }: { close: () => void; openFull: OpenFull }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { openNew, search } = useWorkbench()
  const study = useStudyAction()
  const tile = (key: string, icon: ReactNode, label: string, action: () => void) =>
    <button key={key} onClick={() => { close(); action() }}>{icon}<span>{label}</span></button>
  const link = (key: string, icon: ReactNode, label: string, search: Record<string, string>) =>
    <Link key={key} to="/workspace" search={search} onClick={close}>{icon}<span>{label}</span></Link>
  return <>
    <div className={styles.quick}>
      {tile('chat', <MessageCirclePlus size={18} />, zh ? '新对话' : 'New chat', () => openNew())}
      {tile('note', <NotebookPen size={18} />, zh ? '记一笔' : 'Note', () => openFull(undefined, 'note'))}
      {link('paper', <BookOpen size={18} />, zh ? '读论文' : 'Papers', { space: 'research' })}
      {link('exp', <FlaskConical size={18} />, zh ? '实验看板' : 'Experiments', { space: 'research' })}
      {tile('learn', <Activity size={18} />, zh ? '今日复习' : 'Review', () => study.start('review'))}
      {link('daily', <CalendarDays size={18} />, zh ? '今天日程' : 'Today', { space: 'daily' })}
      {tile('inbox', <Inbox size={18} />, zh ? '收件箱' : 'Inbox', () => openFull(undefined, 'notifications'))}
      {tile('tools', <LayoutGrid size={18} />, zh ? '全部工具' : 'All tools', search)}
    </div>
    <button className={styles.full} onClick={() => openFull()}><Maximize2 size={14} />{zh ? '打开完整助手' : 'Open full assistant'}</button>
    <p className={styles.muted}>{zh ? '记忆、设备、模型、资料库在「全部工具」里（Ctrl / ⌘ K）。' : 'Memory, devices, models and the library are in All tools (Ctrl / ⌘ K).'}</p>
  </>
}
