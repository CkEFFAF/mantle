import { Link } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { Approval } from '../inbox/approval'
import { Entry, useNoticeFeed } from '../inbox/page'
import { usePending } from '../surfaces/tools'
import type { Bot } from '../workbench/queries'
import { m2Key } from '../workbench/queries'
import styles from './quick.module.css'

export function Pending({ members, more, edit }: {
  members: Bot[]; more?: () => void; edit: (bot: string, text: string) => void
}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const query = usePending(user, true)
  const [limit, setLimit] = useState(1)
  const rows = query.isFetchedAfterMount && query.isSuccess ? query.data.filter(item => item.status === 'pending') : []
  const shown = more ? 1 : limit
  return <div className={styles.stack}>
    <QueryStatus {...query} />
    {!rows.length && !more && query.isFetchedAfterMount && query.isSuccess && <p>{t('inbox.caughtUp')}</p>}
    {rows.slice(0, shown).map(item => {
      const bot = members.find(b => b.id === item.bot_id)
      return <article className={styles.approval} key={item.id}>
        <strong>{zh ? '需要你批准' : 'Approval requested'} · {bot?.name ?? 'Bot'}</strong>
        <Approval approval={item} user={user} disabled={query.isFetching}
          done={() => void query.refetch()} refresh={() => void query.refetch()} botName={bot?.name}
          extra={bot && <button className={styles.suggest} onClick={() => edit(bot.id,
          (zh ? '关于审批请求「' : 'For approval “') + (item.summary || item.op) +
          (zh ? '」，请调整后重新提交。修改建议：' : '”, please revise and resubmit. Changes requested: '))}>
          {zh ? '提修改建议' : 'Suggest changes'}
        </button>} />
      </article>
    })}
    {rows.length > shown && <button className={styles.secondary} onClick={more ?? (() => setLimit(limit + 5))}>
      {zh ? '还有 ' + (rows.length - shown) + ' 项' : (rows.length - shown) + ' more'}
    </button>}
  </div>
}

export function Notices({ members, dismiss }: { members: Bot[]; dismiss: () => void }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const cache = useQueryClient()
  const state = useAction()
  const [filter, choose] = useState(0)
  const [expanded, expand] = useState(false)
  const feed = useNoticeFeed(user, 'inbox')
  const all = [...new Map(feed.data?.pages.flatMap(p => p.items.map(row => [row.id, row] as const))).values()]
  const rows = all.filter(row => filter === 0 || (filter === 1 ? row.kind === 'message.question'
    : filter === 2 ? !!row.source.bot_id : !row.source.bot_id))
  const unread = rows.filter(row => !row.read_at).map(row => row.id)
  function mark() {
    void state.action(async () => {
      try {
        for (let start = 0; start < unread.length; start += 100) {
          requireOk(await api.POST('/v1/notifications/read', { body: { ids: unread.slice(start, start + 100) } }))
        }
      } finally { await cache.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] }) }
    })
  }
  return <div className={styles.feed}>
    <div className={styles.filters}>
      {(zh ? ['全部', '待回复', 'Bot', '系统'] : ['All', 'Questions', 'Bot', 'System']).map((name, i) =>
        <button key={name} aria-pressed={filter === i} onClick={() => { choose(i); expand(false) }}>{name}</button>)}
      <button onClick={mark} disabled={!unread.length || state.busy}>{filter || feed.hasNextPage
        ? zh ? '本组已读' : 'Read group' : zh ? '全部已读' : 'Read all'}</button>
    </div>
    <QueryStatus {...feed} /><ActionError error={state.error} />
    {feed.isSuccess && !rows.length && <p className={styles.muted}>{zh ? '暂无这类通知' : 'No matching notifications'}</p>}
    {rows.slice(0, expanded ? rows.length : 4).map(row =>
      <Entry key={row.id} row={row} view="inbox" user={user}
        label={members.find(b => b.id === row.source.bot_id)?.name ?? (row.source.bot_id ? 'Bot' : 'Mantle')} />)}
    {rows.length > 4 && <button className={styles.text} onClick={() => expand(!expanded)}>
      {expanded ? zh ? '折叠' : 'Collapse' : zh ? '更早 · 展开 ' + (rows.length - 4) + ' 条' : 'Show ' + (rows.length - 4) + ' earlier'}
    </button>}
    {feed.hasNextPage && <button className={styles.text} onClick={() => { expand(true); void feed.fetchNextPage() }}>
      {zh ? '加载更多' : 'Load more'}</button>}
    <Link className={styles.text} to="/inbox" onClick={dismiss}>{zh ? '打开收件箱' : 'Open inbox'}</Link>
  </div>
}
