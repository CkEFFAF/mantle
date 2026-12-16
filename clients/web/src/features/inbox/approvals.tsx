import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearch } from '@tanstack/react-router'
import { CheckCheck, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useViewer, viewerKey } from '../auth/viewer'
import { botsQuery } from '../workbench/queries'
import { Approval } from './approval'
import { ApprovalReply } from './reply'
import styles from './inbox.module.css'
import { PageTitle } from '../workbench/page-title'

export function ApprovalsPage() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const user = profile.user_id
  const [stale, setStale] = useState(false)
  const features = useQuery(workspaceFeatures)
  const bots = useQuery(botsQuery(user))
  const cache = useQueryClient()
  const { focus } = useSearch({ from: '/workspace/m2/approvals' })
  const queryKey = [...viewerKey(user), 'approvals', 'pending', ...(focus ? [focus] : [])]
  const list = useQuery({
    queryKey,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/approvals', {
      signal, params: { query: { status: 'pending', approval_id: focus, limit: focus ? 1 : 200 } },
    })),
    retry: false, gcTime: 0, refetchInterval: 10_000,
  })
  const pending = list.isFetchedAfterMount && list.isSuccess ? list.data : []
  const rows = focus ? pending.filter(row => row.id === focus) : pending
  const ids = rows.map((row) => row.id)
  function remove(id: string) {
    setStale(false)
    cache.setQueryData<typeof rows>(queryKey, (data) => data?.filter((item) => item.id !== id))
  }
  return <section className={styles.inbox} aria-label={t('inbox.approvals')}>
    <div className={styles.heading}>
      <div><PageTitle>{t('inbox.approvals')}</PageTitle>
        {list.isSuccess && <span role="status">{rows.length === 200 ? '200+' : rows.length}</span>}
      </div>
      {features.data?.layouts && <Link to="/inbox" className={shared.button}>{t('inbox.title')}</Link>}
    </div>
    <QueryStatus {...list} />
    {focus && <Link to="/approvals">{t('channels.allApprovals')}</Link>}
    {stale && <p role="status">{t('inbox.replyChanged')}</p>}
    {list.isError && <button className={shared.button} onClick={() => void list.refetch()}>{t('inbox.retry')}</button>}
    {!rows.length && list.isSuccess && list.isFetchedAfterMount && <div className={styles.empty}>
      <CheckCheck size={34} /><p role="status">{t(focus ? 'channels.expired' : 'inbox.caughtUp')}</p>
    </div>}
    {!focus && rows.length > 0 && <ApprovalReply key={ids.join(',')} ids={ids} disabled={list.isFetching} decided={remove} onStale={setStale} />}
    {rows.length > 0 && <div className={styles.list}>
      {rows.map((row, index) => <article key={row.id} className={styles.entry}>
        <div className={styles.icon}><ShieldCheck size={19} /></div>
        <div className={styles.content}>
          <div className={styles.summary}>
            <h2>{rows.length > 1 && <span>#{index + 1} · </span>}{bots.data?.find((bot) => bot.id === row.bot_id)?.name ?? t('inbox.bot')}</h2>
            {row.task_id && <Link to="/tasks" search={{ focus: row.task_id }}>{t('inbox.open')}</Link>}
          </div>
          <Approval user={user} approval={row} disabled={list.isFetching}
            done={() => remove(row.id)}
            refresh={() => void list.refetch()} />
        </div>
      </article>)}
    </div>}
  </section>
}
