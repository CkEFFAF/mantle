import { Bell, Bot, CheckCheck, ListPlus, MessageCircle, ScanLine, NotebookPen,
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

export function Bubbles({ style, enabled, approvals, unread, run }: {
  style: { left: number; top: number; width: number }
  enabled: boolean; approvals?: number; unread?: number; run: (key: Destination) => void
}) {
  const { labels, order } = useShortcuts(enabled)
  const zh = useTranslation().i18n.language.startsWith('zh')
  const keys: Destination[] = [...order.slice(0, 4), 'shortcuts']
  const margin = style.width < 80 ? 74 : 88
  const x = Math.max(margin, Math.min(style.left + style.width / 2, innerWidth - margin))
  const y = Math.max(margin, Math.min(style.top + style.width / 2, innerHeight - margin))
  const small = style.width < 80
  const radius = small ? 102 : 122
  const size = small ? 50 : 58
  const center = (n: number, limit: number) => Math.max(6, Math.min(n - size / 2, limit - size - 6))
  return <div data-bubbles="" role="group" aria-label={zh ? '助手快捷气泡' : 'Assistant bubbles'}>
    {keys.map((key, i) => {
      const { icon: Icon, label } = labels[key]
      const count = key === 'approvals' ? approvals : key === 'notifications' ? unread : undefined
      const angle = (i * 35 - 25) * Math.PI / 180
      const left = center(x + (x > innerWidth / 2 ? -1 : 1) * radius * Math.cos(angle), innerWidth)
      const top = center(y + (y > innerHeight / 2 ? -1 : 1) * radius * Math.sin(angle), innerHeight)
      return <button key={key} type="button" className={styles.orb} data-urgent={key === 'approvals' && !!count || undefined}
        style={{ left, top, width: size, height: size, animationDelay: i * 26 + 'ms' }} onClick={() => run(key)}>
        <Icon size={15} /><span>{label}{count ? ' ' + count : ''}</span>
      </button>
    })}
  </div>
}
