import { useQuery } from '@tanstack/react-query'
import { Pin } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { components } from '../../api/schema'
import { useViewer } from '../auth/viewer'
import { cardsQuery, money, useUsageZone } from '../usage/cards'
import { togglePin, usePins } from './pins'
import styles from './xiaomo.module.css'

type Card = components['schemas']['DeepSeekCard'] | components['schemas']['OpenCodeGoCard']

function duration(seconds: number, locale: string) {
  const minutes = Math.max(1, Math.round(seconds / 60))
  const format = (value: number, unit: 'hour' | 'minute' | 'day') =>
    new Intl.NumberFormat(locale, { style: 'unit', unit, unitDisplay: 'short' }).format(value)
  if (minutes >= 2880) return format(Math.round(minutes / 1440), 'day')
  if (minutes >= 60) return format(Math.floor(minutes / 60), 'hour') + ' ' + format(minutes % 60, 'minute')
  return format(minutes, 'minute')
}

function level(percent: number) {
  return percent >= 90 ? 'danger' : percent >= 75 ? 'warn' : 'ok'
}

export function useResourceCards() {
  const { profile } = useViewer()
  const zone = useUsageZone()
  return useQuery({ ...cardsQuery(profile.user_id, zone), retry: false })
}

// One short line per card, used for the top-bar chips.
export function summary(card: Card, t: (key: string, options?: Record<string, unknown>) => string, locale: string) {
  if (card.kind === 'deepseek') {
    const next = card.next_switch_in_s ? ' · ' + duration(card.next_switch_in_s, locale) : ''
    return { label: card.label, value: t('m2.meter.' + card.period) + next, state: card.period === 'peak' ? 'warn' : 'ok' }
  }
  const window = card.windows.find((item) => item.kind === 'rolling_5h') ?? card.windows[0]
  const percent = window?.percent_used ? Math.round(Number(window.percent_used)) : null
  return { label: card.label, value: percent === null ? t('m2.noData') : percent + '%', state: percent === null ? 'ok' : level(percent) }
}

export function ResourceCards() {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const cards = useResourceCards()
  const pins = usePins(profile.user_id)
  if (cards.isPending) return <p role="status" className={styles.muted}>{t('loading')}</p>
  if (cards.isError) return <p role="alert" className={styles.muted}>{t('errors.service_unavailable')}</p>
  if (!cards.data.length) return <p className={styles.muted}>{t('assistant.res.none')}</p>
  return <>{cards.data.map((card) => {
    const pinned = pins.includes(card.account_id)
    return <section key={card.account_id} className={styles.card}>
      <h4>{card.label}
        {card.kind === 'deepseek' && <span className={styles.pill} data-state={card.period === 'peak' ? 'warn' : 'ok'}>{t('m2.meter.' + card.period)}</span>}
        <button className={styles.pin} aria-pressed={pinned} aria-label={t(pinned ? 'assistant.res.unpin' : 'assistant.res.pin') + ' · ' + card.label}
          title={t(pinned ? 'assistant.res.unpin' : 'assistant.res.pin')} onClick={() => togglePin(profile.user_id, card.account_id)}>
          <Pin size={14} />
        </button>
      </h4>
      {card.kind === 'deepseek' ? <>
        {card.next_switch_in_s != null && <p className={styles.muted}>{t('assistant.res.switch', { time: duration(card.next_switch_in_s, i18n.language) })}</p>}
        <ol className={styles.hours} aria-label={t('m2.meter.todayHours', { zone: '' })}>
          {card.hours.map((period, hour) => <li key={hour} data-period={period} data-now={hour === new Date().getHours() || undefined}
            title={`${String(hour).padStart(2, '0')}:00 · ${t('m2.meter.' + period)}`} />)}
        </ol>
        {card.balances.map((balance) => <div key={balance.currency} className={styles.row}>
          <span className={styles.muted}>{t('assistant.res.balance')}</span>
          <strong>{typeof balance.total === 'string' || typeof balance.total === 'number' ? money(balance.total, balance.currency, i18n.language) : '—'}
            {card.days_left !== null && <small> · {t('assistant.res.days', { days: Math.round(Number(card.days_left)) })}</small>}</strong>
        </div>)}
      </> : card.windows.map((window) => {
        const percent = window.percent_used === null ? null : Math.round(Number(window.percent_used))
        return <div key={window.kind} className={styles.meter}>
          <div className={styles.row}>
            <span>{t('m2.meter.' + window.kind)}</span>
            <strong data-state={percent === null ? undefined : level(percent)}>{percent === null ? t('m2.noData') : percent + '%'}
              {window.resets_in_s != null && <small> · {t('assistant.res.reset', { time: duration(window.resets_in_s, i18n.language) })}</small>}</strong>
          </div>
          {percent !== null && <div className={styles.bar} data-state={level(percent)}><i style={{ width: Math.min(100, percent) + '%' }} /></div>}
        </div>
      })}
    </section>
  })}</>
}

export function PinnedResources() {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const pins = usePins(profile.user_id)
  const cards = useQuery({ ...cardsQuery(profile.user_id, useUsageZone()), enabled: pins.length > 0, retry: false })
  const shown = cards.data?.filter((card) => pins.includes(card.account_id)) ?? []
  if (!shown.length) return null
  return <div className={styles.chips}>{shown.map((card) => {
    const line = summary(card, t, i18n.language)
    return <span key={card.account_id} className={styles.chip} data-state={line.state} title={line.label + ' · ' + line.value}>
      <b>{line.label}</b>{line.value}
    </span>
  })}</div>
}
