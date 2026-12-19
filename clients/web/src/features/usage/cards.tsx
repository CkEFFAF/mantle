import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import work from '../workbench/workbench.module.css'
import { m2Key } from '../workbench/queries'
import styles from './usage.module.css'

type Budget = components['schemas']['Budget']
type DeepSeek = components['schemas']['DeepSeekCard']
type OpenCodeGo = components['schemas']['OpenCodeGoCard']
type WindowCard = components['schemas']['WindowCard']

export function useUsageZone() {
  const { profile } = useViewer()
  return profile.time_zone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
}

export const cardsKey = (user: string, zone: string) => [...m2Key(user), 'usage-cards', zone] as const
export const cardsQuery = (user: string, zone: string) => queryOptions({
  queryKey: cardsKey(user, zone),
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/usage/cards', {
    params: { query: { tz: zone } }, signal,
  })),
  refetchInterval: 60_000,
})

export function decimal(value: string | number, locale: string) {
  return new Intl.NumberFormat(locale, { maximumFractionDigits: 6 }).format(Number(value))
}

export function money(value: string | number, currency: string, locale: string) {
  return `${decimal(value, locale)} ${currency.toUpperCase()}`
}

function Meter({ label, value, state }: { label: string; value: string | null; state?: string }) {
  const { i18n, t } = useTranslation()
  if (value === null) return <span className={work.meta}>{t('m2.noData')}</span>
  return <div className={styles.meter} data-status={state}>
    <progress aria-label={label} max={100} value={Math.max(0, Math.min(100, Number(value)))} />
    <span>{decimal(value, i18n.language)}%</span>
  </div>
}

function BudgetRow({ label, budget, currency }: { label: string; budget: Budget; currency: string }) {
  const { t, i18n } = useTranslation()
  return <div className={styles.entry}>
    <div className={styles.line}>
      <strong>{label}</strong>
      <span>{money(budget.spent, currency, i18n.language)}
        {budget.budget !== null && ` / ${money(budget.budget, currency, i18n.language)}`}
      </span>
    </div>
    {budget.budget !== null && <Meter label={label} value={budget.percent} />}
    <small>{t('m2.meter.estimateSource')}</small>
  </div>
}

function relativeTime(seconds: number, locale: string) {
  const format = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' })
  if (seconds >= 86_400) return format.format(Math.ceil(seconds / 86_400), 'day')
  if (seconds >= 3_600) return format.format(Math.ceil(seconds / 3_600), 'hour')
  return format.format(Math.ceil(seconds / 60), 'minute')
}

function ProviderWindow({ window, grouped }: { window: WindowCard; grouped: boolean }) {
  const { t, i18n } = useTranslation()
  const name = t(`m2.meter.${window.kind}`)
  const expired = window.resets_at !== null && new Date(window.resets_at).getTime() <= Date.now()
  return <div className={styles.entry}>
    <div className={styles.line}>
      <strong>{name}</strong>
      {expired && <span className={styles.stale}>{t('m2.meter.stale')}</span>}
      {!expired && window.resets_at !== null && <small title={formatTime(window.resets_at, i18n.language)}>
        {t('m2.meter.reset', { time: relativeTime(window.resets_in_s ?? 0, i18n.language) })}
      </small>}
    </div>
    <Meter label={name} value={window.percent_used} state={window.status} />
    {!grouped && <small>{t('m2.meter.providerSource')} · {t('m2.meter.updates', { time: formatTime(window.observed_at, i18n.language) })}</small>}
  </div>
}

const goWindows = ['rolling_5h', 'weekly', 'monthly'] as const

function GoCard({ card, compact }: { card: OpenCodeGo; compact: boolean }) {
  const { t, i18n } = useTranslation()
  const observed = card.windows[0]?.observed_at
  const grouped = !!observed && card.windows.every(window => window.observed_at === observed)
  return <article className={styles.card} data-adapter="go">
    <header><h3>{card.label}</h3>{card.label !== 'OpenCode Go' && <span>OpenCode Go</span>}
      {grouped && <small>{t('m2.meter.providerSource')} · {t('m2.meter.updates', { time: formatTime(observed, i18n.language) })}</small>}
    </header>
    {goWindows.map((kind) => {
      const entry = card.windows.find((window) => window.kind === kind)
      return entry ? <ProviderWindow key={kind} window={entry} grouped={grouped} /> : <div key={kind} className={styles.line}>
        <strong>{t(`m2.meter.${kind}`)}</strong><small>{t('m2.noData')}</small>
      </div>
    })}
    {!compact && <>
      <BudgetRow label={t('m2.meter.daily')} budget={card.daily} currency="USD" />
      {card.by_model.length > 0 && <details>
        <summary>{t('m2.meter.last7')} · {t('m2.meter.model')}</summary>
        <ul className={styles.models}>{card.by_model.map((model) => <li key={model.model}>
          <strong>{model.model}</strong>
          <span>{decimal(model.requests, i18n.language)} {t('m2.meter.requests')}</span>
          <small>{t('m2.meter.input')} {decimal(model.input_tokens, i18n.language)} · {t('m2.meter.output')} {decimal(model.output_tokens, i18n.language)}</small>
          {Object.entries(model.cost).map(([currency, cost]) => <small key={currency}>{money(cost, currency, i18n.language)}</small>)}
        </li>)}</ul>
      </details>}
    </>}
    <div className={styles.line}>
      <span>{t('m2.meter.extra')}</span>
      <small>{t(card.extra_usage === null ? 'm2.noData' : card.extra_usage ? 'm2.meter.on' : 'm2.meter.off')}</small>
    </div>
    <small>{t('m2.meter.flat')}</small>
  </article>
}

const periods = ['day', 'week', 'month'] as const

function DeepSeekCard({ card, compact, zone }: { card: DeepSeek; compact: boolean; zone: string }) {
  const { i18n, t } = useTranslation()
  return <article className={styles.card}>
    <header><h3>{card.label}</h3><span>DeepSeek</span></header>
    <div className={styles.line}>
      <strong className={styles.period} data-period={card.period}>{t(`m2.meter.${card.period}`)}</strong>
      {card.next_switch_at !== null && <small title={formatTime(card.next_switch_at, i18n.language)}>
        {t('m2.meter.nextSwitch', { time: relativeTime(card.next_switch_in_s ?? 0, i18n.language) })}
      </small>}
    </div>
    <div className={styles.entry}>
      <small>{t('m2.meter.todayHours', { zone })}</small>
      <ol className={styles.hours} aria-label={t('m2.meter.todayHours', { zone })}>
        {card.hours.map((period, hour) => {
          const label = `${String(hour).padStart(2, '0')}:00 · ${t(`m2.meter.${period}`)}`
          return <li key={hour} data-period={period} title={label} aria-label={label} />
        })}
      </ol>
      <div className={styles.hourLabels} aria-hidden="true"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>
    </div>
    <div className={styles.entry}>
      <strong>{t('m2.meter.balance')}</strong>
      {card.balances.length === 0 && <small>{t('m2.noData')}</small>}
      {card.balances.map((balance) => {
        function amount(value: unknown) {
          return typeof value === 'string' || typeof value === 'number' ? money(value, balance.currency, i18n.language) : '—'
        }
        return <div key={balance.currency} className={styles.entry}>
          <div className={styles.line}><span>{t('m2.meter.total')}</span><strong>{amount(balance.total)}</strong></div>
          {!compact && <>
            <div className={styles.line}><span>{t('m2.meter.granted')}</span><span>{amount(balance.granted)}</span></div>
            <div className={styles.line}><span>{t('m2.meter.toppedUp')}</span><span>{amount(balance.topped_up)}</span></div>
            <small>{t('m2.meter.providerSource')} · {t('m2.meter.updates', { time: formatTime(balance.observed_at, i18n.language) })}</small>
          </>}
        </div>
      })}
    </div>
    {card.days_left !== null && <small>{t('m2.meter.days', { days: decimal(card.days_left, i18n.language) })} · {t('m2.meter.estimateSource')}</small>}
    {!compact && periods.map((period) => {
      const budget = card.spend[period]
      return budget && <BudgetRow key={period} label={t(`m2.meter.periods.${period}`)} budget={budget} currency="CNY" />
    })}
  </article>
}

export function ProviderCards({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const zone = useUsageZone()
  const cards = useQuery(cardsQuery(profile.user_id, zone))
  const refresh = useAction()
  const entries = cards.data
  function refreshWindows() {
    void refresh.action(async () => {
      responseData(await api.POST('/v1/usage/windows/refresh'))
      await query.invalidateQueries({ queryKey: cardsKey(profile.user_id, zone) })
    })
  }
  return <section className={work.panel}>
    <header className={work.panelHeader}>
      <h2>{t('m2.meter.providerCards')}</h2>
      <div className={styles.tools}>
        {compact && <Link to="/usage">{t('m2.readMore')}</Link>}
        <button type="button" className={shared.button} onClick={refreshWindows} disabled={refresh.busy || !entries?.length}>
          <RefreshCw size={14} aria-hidden="true" /> {t('m2.meter.refresh')}
        </button>
      </div>
    </header>
    <div className={work.panelBody}>
      <QueryStatus {...cards} />
      <ActionError error={refresh.error} />
      {entries?.length === 0 && <p className={work.meta}>{t('m2.meter.noCards')} <Link to="/settings/providers">{t('m2.provider.add')}</Link></p>}
      <div className={styles.grid}>{entries?.map((card) => card.kind === 'deepseek'
        ? <DeepSeekCard key={card.account_id} card={card} compact={compact} zone={zone} />
        : <GoCard key={card.account_id} card={card} compact={compact} />)}</div>
    </div>
  </section>
}
