import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { QueryStatus } from '../../ui/workspace'
import { Choice } from '../conversations/message'
import { Review } from '../memory/review'
import { m2Key } from '../workbench/queries'
import { Approval } from './approval'
import styles from './inbox.module.css'

export function Actions({ user, id, done }: { user: string; id: string; done: () => void }) {
  const { t } = useTranslation()
  const live = useQuery({
    queryKey: [...m2Key(user), 'inbox', 'action', id], retry: false, gcTime: 0, refetchInterval: 30_000,
    queryFn: async ({ signal }) => {
      const result = await api.GET('/v1/notifications/{notification_id}/action', {
        params: { path: { notification_id: id } }, signal,
      })
      return result.response.status === 404 ? null : responseData(result)
    },
  })
  if (live.isError) return <>
    <QueryStatus {...live} />
    <button className={styles.textButton} onClick={() => void live.refetch()}>{t('inbox.retry')}</button>
  </>
  if (!live.isFetchedAfterMount || live.isPending) return <p role="status">{t('loading')}</p>
  const { approval, question, memory } = live.data ?? {}
  if (approval) return <Approval key={approval.id} user={user} approval={approval}
    done={done} disabled={live.isFetching} refresh={() => void live.refetch()} />
  if (question?.content[0]) return <Choice message={question} block={question.content[0]} archived={live.isFetching} onAnswered={done} />
  if (memory) return <Review user={user} question={memory} disabled={live.isFetching} onAnswered={done} />
  return <p role="status">{t('inbox.stale')}</p>
}
