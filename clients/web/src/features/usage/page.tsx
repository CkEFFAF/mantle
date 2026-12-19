import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarRange, Layers, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { QueryStatus, Section, formatTime } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { ProviderNavigation } from '../providers/navigation'
import { providerQuery } from '../providers/queries'
import { botsQuery, m2Key } from '../workbench/queries'
import work from '../workbench/workbench.module.css'
import { decimal, money, ProviderCards } from './cards'
import { UsageLimits } from './limits'
import styles from './usage.module.css'

type Group = components['schemas']['GroupBy']
const groupings = ['provider', 'model', 'bot', 'project'] as const satisfies Group[]
const ranges = [1, 7, 30] as const

export const totalsQuery = (user: string, group: Group | '', days: number) => queryOptions({
  queryKey: [...m2Key(user), 'usage-totals', group, days],
  queryFn: async ({ signal }) => {
    const now = Date.now()
    return responseData(await api.GET('/v1/usage', { signal, params: { query: {
      group_by: group || undefined,
      from: new Date(now - days * 86_400_000).toISOString(),
      to: new Date(now).toISOString(),
    } } }))
  },
})

export function UsagePage({ embedded = false }: { embedded?: boolean } = {}) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const [group, setGroup] = useState<Group | ''>('')
  const [days, setDays] = useState(7)
  const totals = useQuery(totalsQuery(profile.user_id, group, days))
  const accounts = useQuery(providerQuery(profile.user_id))
  const bots = useQuery(botsQuery(profile.user_id))
  const rangeLabels = { 1: 'last24', 7: 'last7', 30: 'last30' } as const
  const groupLabels = new Map<string, string>(group === 'bot'
    ? bots.data?.map((bot) => [bot.id, bot.name])
    : group === 'provider' ? accounts.data?.map((account) => [account.id, account.label]) : [])
  const entries = totals.data?.items
  const count = (value: number) => decimal(value, i18n.language)

  return <div className={work.page + ' ' + styles.summary}>
    {!embedded && <ProviderNavigation />}
    <div className={styles.dashboard} data-empty={entries?.length === 0 || undefined}>
    <div className={styles.totals}><Section title={t('m2.meter.overview')} actions={
      <div className={styles.filters} role="group" aria-label={t('m2.meter.overview')}>
        <label title={t('m2.meter.period')}><CalendarRange size={14} aria-hidden />
          <select aria-label={t('m2.meter.period')} value={days}
          onChange={(event) => setDays(Number(event.target.value))}>
          {ranges.map((value) => <option key={value} value={value}>{t(`m2.meter.${rangeLabels[value]}`)}</option>)}
        </select></label>
        <label title={t('m2.meter.groupBy')}><Layers size={14} aria-hidden />
          <select aria-label={t('m2.meter.groupBy')} value={group}
          onChange={(event) => setGroup(event.target.value as Group | '')}>
          <option value="">{t('m2.meter.total')}</option>
          {groupings.map((value) => <option key={value} value={value}>{t(`m2.meter.${value}`)}</option>)}
        </select></label>
        <button type="button" aria-label={t('m2.refresh')} title={t('m2.refresh')} disabled={totals.isFetching}
          onClick={() => { void query.invalidateQueries({ queryKey: totalsQuery(profile.user_id, group, days).queryKey }) }}>
          <RefreshCw size={14} aria-hidden />
        </button>
      </div>}>
      <QueryStatus {...totals} />
      {entries?.length === 0 && <p className={work.meta}>{t('m2.meter.none')}</p>}
      {totals.data && Boolean(entries?.length) && <>
        <p className={work.meta}>{formatTime(totals.data.start, i18n.language)} – {formatTime(totals.data.end, i18n.language)} · {t('m2.meter.estimateSource')}</p>
        <div className={styles.tableWrap}><table className={styles.table}>
          <thead><tr>
            <th>{t(group ? `m2.meter.${group}` : 'm2.meter.total')}</th>
            <th>{t('m2.meter.requests')}</th><th>{t('m2.meter.tokens')}</th><th>{t('m2.meter.cost')}</th>
          </tr></thead>
          <tbody>{entries?.map((row) => <tr key={row.key ?? ''}>
            <th scope="row">{row.key === null ? t(group ? 'm2.meter.unassigned' : 'm2.meter.total') : groupLabels.get(row.key) ?? row.key}</th>
            <td>{count(row.requests)}<small>{t('m2.meter.errors')} {count(row.errors)}</small></td>
            <td>
              <span>{t('m2.meter.input')} {count(row.input_tokens)}</span>
              <span>{t('m2.meter.output')} {count(row.output_tokens)}</span>
              <small>{t('m2.meter.cached')} {count(row.cached_tokens)}</small>
              {row.reasoning_tokens > 0 && <small>{t('m2.meter.reasoning')} {count(row.reasoning_tokens)}</small>}
            </td>
            <td>{Object.entries(row.cost).map(([currency, cost]) => <span key={currency}>{money(cost, currency, i18n.language)}</span>)}
              {Object.keys(row.cost).length === 0 && '—'}</td>
          </tr>)}</tbody>
        </table></div>
      </>}
    </Section>
    <UsageLimits accounts={accounts.data ?? []} bots={bots.data ?? []} /></div>
    <ProviderCards />
    </div>
  </div>
}
