import { useInfiniteQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { History, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { QueryStatus } from '../../ui/workspace'
import { formatDate, memoryKey, scopeName } from './data'
import type { Scope } from './data'
import styles from './memory.module.css'

type Action = components['schemas']['Action']
const lifecycle = new Set(['memory.promote', 'memory.demote', 'memory.supersede', 'memory.expire', 'memory.archive'])
const actors: Action['actor'][] = ['user', 'writer', 'bot']

export function MemoryHistory({ user, scope, scopes, maintenance, show, choose }: {
  user: string; scope: string; scopes: Scope[]; maintenance: boolean
  show: (id: string) => void; choose: (scope: string) => void
}) {
  const { t, i18n } = useTranslation()
  const [actor, filter] = useState<Action['actor'] | ''>(maintenance ? 'writer' : '')
  const [sensitive, showSensitive] = useState(false)
  const query = useInfiniteQuery({
    queryKey: [...memoryKey(user), 'history', scope, actor],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam: cursor, signal }) => responseData(await api.GET('/v1/actions', {
      params: { query: { actor: actor || undefined, scope: scope || undefined, cursor, limit: 60 } }, signal,
    })),
    getNextPageParam: page => page.next_cursor ?? undefined,
    retry: false,
  })
  const rows = query.data?.pages.flatMap(page => page.items).filter(row => maintenance
    ? lifecycle.has(row.action)
    : row.action.startsWith('memory.') && (!sensitive || row.sensitive)) ?? []
  return <section className={styles.question}>
    <div className={styles.spread}>
      <div>
        <h2>{t(maintenance ? 'memory.lifecycle' : 'memory.auditTitle')}</h2>
        <p className={styles.muted}>{t(maintenance ? 'memory.lifecycleHint' : 'memory.auditHint')}</p>
      </div>
      <button type="button" className={styles.control} onClick={() => void query.refetch()} disabled={query.isFetching}>
        <RefreshCw />{t('actions.refresh')}
      </button>
    </div>
    <div className={styles.actions}>
      <label className={styles.preference}>{t('memory.scope')}
        <select aria-label={t('memory.scope')} value={scope} className={styles.range} onChange={event => choose(event.target.value)}>
          <option value="">{t('memory.allScopes')}</option>
          {scopes.map(value => <option key={value.id} value={value.id}>{value.name}</option>)}
        </select>
      </label>
      {!maintenance && <><label className={styles.preference}>{t('actions.actor')}
        <select aria-label={t('actions.actor')} value={actor} className={styles.range}
          onChange={event => filter(actors.find(value => value === event.target.value) ?? '')}>
          <option value="">{t('actions.all')}</option>
          {actors.map(value => <option key={value} value={value}>{t('actions.actors.' + value)}</option>)}
        </select>
      </label>
      <label className={styles.preference}>
        <input type="checkbox" checked={sensitive} onChange={event => showSensitive(event.target.checked)} />
        {t('memory.sensitiveOnly')}
      </label>
      <Link to="/actions" className={styles.control}>{t('actions.title')}</Link>
      </>}
    </div>
    <QueryStatus {...query} isError={query.isError && !query.isFetchNextPageError} />
    {rows.length > 0 && <div className={styles.tableWrap} tabIndex={0} role="region" aria-label={t(maintenance ? 'memory.lifecycle' : 'memory.auditTitle')}>
      <table className={styles.auditTable}>
        <thead><tr>
          <th scope="col">{t('memory.timestamp')}</th><th scope="col">{t('actions.actor')}</th>
          <th scope="col">{t('memory.operation')}</th><th scope="col">{t('memory.scope')}</th>
          <th scope="col">{t('memory.status')}</th><th scope="col">{t('memory.content')}</th>
        </tr></thead>
        <tbody>{rows.map(row => {
          const bot = scopes.find(entry => entry.bot?.id === row.actor_id)?.bot
          return <tr key={row.id}>
            <td><time dateTime={row.created_at}>{formatDate(row.created_at, i18n.language)}</time></td>
            <td>{row.actor === 'bot' && bot ? bot.name : t('actions.actors.' + row.actor)}</td>
            <td>{t('actions.kind.' + row.action.replace('.', '_'), { defaultValue: row.action })}
              {row.sensitive && <small className={styles.auditSensitive}>{t('memory.sensitive')}</small>}</td>
            <td>{scopeName(row.scope_id, scopes)}</td>
            <td>{t(row.undone_at ? 'memory.undone' : 'memory.recorded')}</td>
            <td><button type="button" className={styles.control} onClick={() => show(row.target_id)}>
              {t('memory.details')}
            </button></td>
          </tr>
        })}</tbody>
      </table>
    </div>}
    {query.isSuccess && !rows.length && <div className={styles.empty}>
      <History /><p>{t(query.hasNextPage ? 'memory.noActionsOnPage' : 'memory.noActions')}</p>
    </div>}
    {query.hasNextPage && <button type="button" className={styles.more} disabled={query.isFetching}
      onClick={() => void query.fetchNextPage()}>{t(query.isFetchNextPageError ? 'retry' : 'memory.more')}</button>}
  </section>
}
