import { Bell, Bot, CheckCheck, Gauge, ListPlus, MessageCircle, ScanLine, NotebookPen,
  Plus, RotateCcw, Send, Timer, Upload } from 'lucide-react'
import { useNavigate } from '@tanstack/react-router'
import { use } from 'react'
import { Study } from '../learning/panels'
import { useTranslation } from 'react-i18next'
import { ordered } from './state'
import type { Destination } from './state'
import { useWorkbench } from '../workbench/layout'
import styles from './pet.module.css'

export function useStudyAction() {
  const study = use(Study)
  const navigate = useNavigate()
  return {
    due: study?.catalog?.due,
    start: (tool: 'import' | 'review') => {
      if (!study) void navigate({ to: '/workspace', search: { space: 'learning', tool } })
      else if (tool === 'import') study.import()
      else study.send('review', undefined, 'graph')
    },
  }
}

export function useShortcuts(enabled: boolean) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { companion: { prefs } } = useWorkbench()
  const order = ordered(prefs.order).filter(key => enabled || key !== 'approvals')
  const labels = {
    ask: { icon: MessageCircle, label: zh ? '问一句' : 'Ask' },
    focus: { icon: Timer, label: zh ? '专注' : 'Focus' },
    approvals: { icon: CheckCheck, label: zh ? '审批' : 'Review' },
    notifications: { icon: Bell, label: zh ? '通知' : 'Inbox' },
    task: { icon: ListPlus, label: zh ? '新任务' : 'Task' },
    note: { icon: NotebookPen, label: zh ? '记一条' : 'Note' },
    inspect: { icon: ScanLine, label: zh ? '截图提问' : 'Capture' },
    agent: { icon: Send, label: zh ? '交给代理' : 'Agent' },
    import: { icon: Upload, label: zh ? '导入材料' : 'Import' },
    review: { icon: RotateCcw, label: zh ? '今日复习' : 'Study' },
    bot: { icon: Bot, label: zh ? '创建 Bot' : 'Add bot' },
    shortcuts: { icon: Plus, label: zh ? '更多' : 'More' },
  }
  return { labels, order }
}

// Prototype layout: six equal bubbles on one even arc that fans from the mascot toward the middle of the screen,
// far enough out that nothing overlaps the mascot or each other. Counts sit in a corner badge.
export function Bubbles({ style, enabled, approvals, unread, run, resources }: {
  style: { left: number; top: number; width: number; height?: number }
  enabled: boolean; approvals?: number; unread?: number; run: (key: Destination) => void; resources?: () => void
}) {
  const { labels, order } = useShortcuts(enabled)
  const zh = useTranslation().i18n.language.startsWith('zh')
  const first = order.slice(0, 4)
  const keys: (Destination | 'resources')[] = [first[0] ?? 'ask', ...(resources ? ['resources' as const] : []), ...first.slice(1), 'shortcuts']
  const small = style.width < 80
  const size = small ? 52 : 58
  let radius = small ? 128 : 150
  // Neighbouring bubbles keep a fixed gap: the angular step follows from the radius.
  const stepFor = (r: number) => 2 * Math.asin(Math.min(1, (size + 8) / 2 / r))
  let step = stepFor(radius)
  const x = style.left + style.width / 2
  const y = style.top + (style.height ?? style.width) / 2
  // Fan toward the viewport centre, then rotate the arc until every bubble fits on screen (corners included),
  // so bubbles never get squeezed onto each other at an edge.
  const centre = Math.atan2(innerHeight / 2 - y, innerWidth / 2 - x)
  const spread = (keys.length - 1) / 2
  const fits = (base: number) => keys.every((_, i) => {
    const angle = base + (i - spread) * step
    const bx = x + radius * Math.cos(angle), by = y + radius * Math.sin(angle)
    return bx - size / 2 >= 6 && bx + size / 2 <= innerWidth - 6 && by - size / 2 >= 6 && by + size / 2 <= innerHeight - 6
  })
  let toward = centre
  // In a corner a wide arc cannot fit: widen the radius (which tightens the angle) until it does.
  search: for (; radius <= 280; radius += 20) {
    step = stepFor(radius)
    for (let turn = 0; turn <= 120; turn += 5) {
      const rad = turn * Math.PI / 180
      if (fits(centre + rad)) { toward = centre + rad; break search }
      if (fits(centre - rad)) { toward = centre - rad; break search }
    }
  }
  if (radius > 280) { radius = small ? 128 : 150; step = stepFor(radius) }
  const clamp = (n: number, limit: number) => Math.max(6, Math.min(n - size / 2, limit - size - 6))
  return <div data-bubbles="" role="group" aria-label={zh ? '助手快捷气泡' : 'Assistant bubbles'}>
    {keys.map((key, i) => {
      const { icon: Icon, label } = key === 'resources' ? { icon: Gauge, label: zh ? '资源' : 'Resources' } : labels[key]
      const count = key === 'approvals' ? approvals : key === 'notifications' ? unread : undefined
      const angle = toward + (i - (keys.length - 1) / 2) * step
      const left = clamp(x + radius * Math.cos(angle), innerWidth)
      const top = clamp(y + radius * Math.sin(angle), innerHeight)
      return <button key={key} type="button" className={styles.orb} data-urgent={key === 'approvals' && !!count || undefined}
        aria-label={label + (count ? ' · ' + count : '')}
        style={{ left, top, width: size, height: size, animationDelay: i * 26 + 'ms' }}
        onClick={() => key === 'resources' ? resources?.() : run(key)}>
        <Icon size={16} /><span>{label}</span>
        {!!count && <em className={styles.orbCount} aria-hidden="true">{count > 99 ? '99+' : count}</em>}
      </button>
    })}
  </div>
}
