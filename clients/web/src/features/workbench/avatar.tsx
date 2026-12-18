import { queryOptions, useQuery } from '@tanstack/react-query'
import { Bell, CalendarClock, Bot as BotIcon, Zap } from 'lucide-react'
import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { m2Key } from './queries'
import type { Bot } from './queries'
import styles from './avatar.module.css'

type Trigger = components['schemas']['TriggerReply']
export type AutomationKind = 'schedule' | 'remind' | 'event'
export type AutomationCounts = Record<AutomationKind, number>

const color = (value?: string) => value && /^#[0-9a-f]{6}$/i.test(value) ? value : undefined

// The first visible character of the name, so bots stay recognisable without uploaded images.
function initial(name?: string) {
  const first = name ? [...new Intl.Segmenter().segment(name.trim())][0]?.segment : undefined
  return first ? first.toLocaleUpperCase() : ''
}

export function BotAvatar({ bot, large = false, busy = false }: { bot?: Bot; large?: boolean; busy?: boolean }) {
  const text = initial(bot?.name)
  const tint = color(bot?.avatar_color)
  return <span className={styles.avatar} data-large={large || undefined} data-busy={busy || undefined} aria-hidden="true"
    style={tint ? { '--bot': tint } as CSSProperties : undefined}>
    {text ? <span>{text}</span> : <BotIcon size={large ? 22 : 15} strokeWidth={2.2} />}
  </span>
}

// Mantle trigger kinds map onto the three badges shown next to a bot.
export function automationKind(kind: Trigger['kind']): AutomationKind | null {
  return kind === 'schedule' ? 'schedule' : kind === 'absence' ? 'remind' : kind === 'event' || kind === 'webhook' ? 'event' : null
}

export const triggersQuery = (user: string) => queryOptions({
  queryKey: [...m2Key(user), 'triggers', 'all'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/triggers', { signal, params: { query: { limit: 200 } } })),
  retry: false,
  staleTime: 60_000,
})

export function useAutomationCounts(user: string, enabled: boolean) {
  const query = useQuery({ ...triggersQuery(user), enabled })
  const counts = new Map<string, AutomationCounts>()
  for (const trigger of query.data ?? []) {
    const kind = automationKind(trigger.kind)
    if (!trigger.enabled || !kind) continue
    const entry = counts.get(trigger.bot_id) ?? { schedule: 0, remind: 0, event: 0 }
    entry[kind]++
    counts.set(trigger.bot_id, entry)
  }
  return counts
}

const icons = { schedule: CalendarClock, remind: Bell, event: Zap } as const

export function AutomationBadge({ counts }: { counts?: AutomationCounts }) {
  const { t } = useTranslation()
  if (!counts) return null
  const kinds = (['schedule', 'remind', 'event'] as const).filter((kind) => counts[kind] > 0)
  if (!kinds.length) return null
  const label = kinds.map((kind) => `${t('assistant.auto.' + kind)} ${counts[kind]}`).join(' · ')
  return <span className={styles.badge} role="img" aria-label={label} title={label}>
    {kinds.map((kind) => {
      const Icon = icons[kind]
      return <i key={kind} data-kind={kind}><Icon size={10} strokeWidth={2.4} />{counts[kind]}</i>
    })}
  </span>
}
