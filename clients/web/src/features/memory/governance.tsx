import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, Download, History, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { formatDate, memoryKey, scopeName } from './data'
import type { Scope } from './data'
import styles from './memory.module.css'

type Policy = components['schemas']['MemoryPolicy']
type Row = components['schemas']['MemoryAuditEntry']
type Filter = 'all' | 'write' | 'sens' | 'shared' | 'denied'

export function MemoryPolicy({ user }: { user: string }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const client = useQueryClient()
  const key = [...memoryKey(user), 'settings']
  const { action, busy, error } = useAction()
  const query = useQuery({
    queryKey: key, retry: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/memory/settings', { signal })),
  })
  const policy = query.data
  function update(patch: Partial<Policy>) {
    if (!policy) return
    void action(async () => {
      try {
        const saved = responseData(await api.PUT('/v1/memory/settings', { body: { ...policy, ...patch } }))
        await client.cancelQueries({ queryKey: key })
        client.setQueryData(key, saved)
        if (patch.audit_retention_days) client.removeQueries({ queryKey: [...memoryKey(user), 'audit'] })
      } catch (reason) {
        await query.refetch()
        throw reason
      }
    })
  }
  const nightly = zh ? '夜间整理' : 'Nightly maintenance'
  const audit = zh ? '审计查询期限' : 'Audit window'
  return <>
    <QueryStatus {...query} />
    <ActionError error={error} />
    {policy && <fieldset className={styles.policy} disabled={busy} aria-busy={busy}>
      <h2>{zh ? '写入' : 'Writing'}</h2>
      <label>
        <span>{zh ? '自动提炼' : 'Automatic extraction'}
          <small>{zh ? '对话空闲 30 分钟后生成摘要。关闭后，摘要不再自动写入长期记忆。' : 'A summary is created after 30 idle minutes. Turn off to skip automatic writes to long-term memory.'}</small>
        </span>
        <input type="checkbox" role="switch" checked={policy.automatic_extraction}
          onChange={e => update({ automatic_extraction: e.target.checked })} />
      </label>
      <h2>{zh ? '生命周期' : 'Lifecycle'}</h2>
      <label>
        <span>{nightly}<small>{zh ? '按账户时区运行。关闭后仍会清理已忘记内容的残留记录。' : 'Uses your account time zone. Forgotten record cleanup continues when off.'}</small></span>
        <select aria-label={nightly} className={styles.range} value={policy.maintenance_hour ?? ''}
          onChange={e => update({ maintenance_hour: e.target.value === '' ? null : e.target.value === '5' ? 5 : 3 })}>
          <option value="3">03:00</option><option value="5">05:00</option><option value="">{zh ? '关闭' : 'Off'}</option>
        </select>
      </label>
      <label>
        <span>{zh ? '降级' : 'Demotion'}
          <small>{zh ? '夜间整理时，将 30 天未使用、未确认且没有独立佐证的「观察到」记忆调为「暂定」。' : 'During maintenance, demote unused, unconfirmed observations without supporting evidence after 30 days.'}</small>
        </span>
        <input type="checkbox" role="switch" disabled={policy.maintenance_hour === null} checked={policy.decay_observations}
          onChange={e => update({ decay_observations: e.target.checked })} />
      </label>
      <div><span>{zh ? '忘记' : 'Forgetting'}<small>{zh ? '立即删除内容与嵌入，30 天后清理墓碑和谱系。' : 'Remove content and embeddings immediately. Clear tombstones and lineage after 30 days.'}</small></span></div>
      <h2>{zh ? '审计' : 'Audit'}</h2>
      <label>
        <span>{audit}<small>{zh ? '限定可查看和导出的时间范围，底层事件仍按系统策略保留。' : 'Limits viewing and export. Source events follow system retention.'}</small></span>
        <select aria-label={audit} className={styles.range} value={policy.audit_retention_days ?? 180}
          onChange={e => update({ audit_retention_days: e.target.value === '365' ? 365 : 180 })}>
          <option value="180">{zh ? '180 天' : '180 days'}</option><option value="365">{zh ? '1 年' : '1 year'}</option>
        </select>
      </label>
    </fieldset>}
  </>
}

const actions = { protected_created: '新增敏感记忆', protected_forgotten: '忘记敏感记忆', created: '新增', updated: '编辑', written: '写入', retracted: '撤回', feedback: '反馈', read: '读取', recalled: '召回', used: '使用', access: '访问检查' }
const results = { recorded: '已记录', allowed: '允许', denied: '拒绝', approval_required: '待批准', approved: '已批准', rejected: '已驳回' }
const actors = { user: '用户', bot: 'Bot', device: '设备', system: '系统', plugin: '插件', app: '应用' }
const categories = { health: '健康', financial: '财务', identity: '证件', location: '位置', third_party: '他人信息', other: '其他' }
const filters: Filter[] = ['all', 'write', 'sens', 'shared', 'denied']

export function AuditLog({ user, scopes, show, scope, choose }: {
  user: string; scopes: Scope[]; show: (id: string) => void; scope: string; choose: (id: string) => void
}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const labels = zh ? ['全部', '写入与修改', '敏感读取', '共享空间', '拒绝与等待'] : ['All', 'Changes', 'Sensitive reads', 'Shared', 'Denied or pending']
  const [filter, select] = useState<Filter>('all')
  const { action, busy, error } = useAction()
  const load = async (cursor?: string, signal?: AbortSignal) => {
    const page = responseData(await api.GET('/v1/memory/audit', {
      params: { query: { cursor, limit: 100, filter, scope: scope || undefined } }, signal,
    }))
    if (typeof page === 'string' || !('summary' in page)) throw new Error('Unexpected memory audit response')
    return page
  }
  const query = useInfiniteQuery({
    queryKey: [...memoryKey(user), 'audit', scope, filter], initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) => load(pageParam, signal),
    getNextPageParam: page => page.next_cursor ?? undefined, retry: false, gcTime: 0,
  })
  const rows = query.data?.pages.flatMap(page => page.items) ?? []
  const summary = query.data?.pages[0]?.summary
  async function download() {
    const parts: string[] = []
    let cursor: string | undefined
    do {
      const page = await load(cursor)
      parts.push(...page.items.map(row => JSON.stringify(row) + '\n'))
      cursor = page.next_cursor ?? undefined
    } while (cursor)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob(parts, { type: 'application/x-ndjson' }))
    link.download = 'mantle-audit-' + filter + '.jsonl'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  function actor(row: Row) {
    const bot = scopes.find(s => s.bot?.id === row.actor_id)?.bot
    if (row.actor_kind === 'bot' && bot) return bot.name
    if (row.actor_kind === 'user' && row.actor_id === user && row.actor_via === 'session') return zh ? '你' : 'You'
    const label = zh ? actors[row.actor_kind] : row.actor_kind
    return label + (row.actor_id ? ' · ' + row.actor_id.slice(-6) : '')
  }
  return <section className={styles.question}>
    <div className={styles.spread}>
      <h2>{zh ? '记忆访问与变更记录' : 'Memory access and changes'}</h2>
      <div className={styles.actions}>
        <button className={styles.control} disabled={busy || !rows.length} onClick={() => void action(download)}>
          <Download />{zh ? '导出当前筛选' : 'Export matching records'}
        </button>
        <button className={styles.control} onClick={() => void query.refetch()} disabled={query.isFetching}>
          <RefreshCw />{t('actions.refresh')}
        </button>
      </div>
    </div>
    <ActionError error={error} />
    {summary && <div className={styles.summary}>
      <div><h3>{zh ? '近 7 天' : 'Last 7 days'}</h3>
        <p>{zh ? `召回 ${summary.recalled} · 读取 ${summary.direct_reads} · 写入 ${summary.written} · 编辑 ${summary.updated} · 共享召回 ${summary.shared_recalled}`
          : `Recall ${summary.recalled} · Read ${summary.direct_reads} · Write ${summary.written} · Edit ${summary.updated} · Shared recall ${summary.shared_recalled}`}</p>
        <small>{zh ? `敏感读取 ${summary.sensitive_reads}（批准 ${summary.sensitive_approved}，拒绝 ${summary.sensitive_denied}）`
          : `Sensitive reads ${summary.sensitive_reads} (${summary.sensitive_approved} approved, ${summary.sensitive_denied} denied)`}</small>
      </div>
      <div data-attention={summary.attention > 0}><h3><Bell />{zh ? '需要注意' : 'Attention'}</h3>
        <p>{zh ? `近 7 天有 ${summary.attention} 条拒绝、驳回或申请批准的记录。` : `${summary.attention} denials, rejections or approval requests in the last 7 days.`}</p>
        <small>{zh ? '运行轨迹保留 30 天' : 'Run traces are kept for 30 days'}</small>
      </div>
    </div>}
    <div className={styles.spread}>
      <div className={styles.tabs}>{filters.map((key, i) => <button key={key} aria-pressed={filter === key}
        onClick={() => select(key)}>{labels[i]}</button>)}</div>
      <select className={styles.range} aria-label={t('memory.scope')} value={scope} onChange={e => choose(e.target.value)}>
        <option value="">{t('memory.allScopes')}</option>
        {scopes.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
      </select>
    </div>
    {filter === 'sens' && <p className={styles.muted}>{zh ? '仅显示明确标注了敏感类别的访问事件。未分类的记录可在「全部」查看。' : 'Only explicitly classified access events are shown. All includes unclassified records.'}</p>}
    <QueryStatus {...query} isError={query.isError && !query.isFetchNextPageError} />
    {!!rows.length && <div className={styles.tableWrap} tabIndex={0} role="region" aria-label={t('memory.views.audit')}>
      <table className={styles.auditTable}><thead><tr>
        {(zh ? ['时间', '谁', '动作', '记忆', '范围', '来源', '结果'] : ['Time', 'Who', 'Action', 'Memory', 'Scope', 'Source', 'Result']).map(v => <th scope="col" key={v}>{v}</th>)}
      </tr></thead><tbody>{rows.map(row => <tr key={row.id}>
        <td><time dateTime={row.occurred_at}>{formatDate(row.occurred_at, i18n.language)}</time></td>
        <td>{actor(row)}</td><td>{zh ? actions[row.action] : row.action}{row.count != null && ' × ' + row.count}
          {row.category && <small className={styles.auditSensitive}>{zh ? categories[row.category] : row.category}</small>}</td>
        <td>{row.memory_id && !row.protected && !row.category && !['denied','approval_required','rejected'].includes(row.outcome) && row.action !== 'retracted'
          ? <button className={styles.control} onClick={() => row.memory_id && show(row.memory_id)}>{t('memory.details')}</button> : '—'}</td>
        <td>{row.scope_id ? scopeName(row.scope_id, scopes) : '—'}</td>
        <td>{row.source === 'run_trace' ? zh ? '运行轨迹' : 'Run trace' : row.actor_via ?? '—'}</td>
        <td data-outcome={row.outcome}>{zh ? results[row.outcome] : row.outcome}</td>
      </tr>)}</tbody></table>
    </div>}
    {query.isSuccess && !rows.length && <div className={styles.empty}><History /><p>{t('memory.noActions')}</p></div>}
    {query.hasNextPage && <button className={styles.more} disabled={query.isFetching}
      onClick={() => void query.fetchNextPage()}>{t(query.isFetchNextPageError ? 'retry' : 'memory.more')}</button>}
  </section>
}
