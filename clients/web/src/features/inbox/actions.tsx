import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { viewerKey } from '../auth/viewer'
import { Choice } from '../conversations/message'
import { Review } from '../memory/review'
import { m2Key } from '../workbench/queries'
import styles from './inbox.module.css'

type Schema = components['schemas']

function Approval({ user, approval, disabled, done, refresh }: {
  user: string; approval: Schema['ApprovalReply']; disabled: boolean; done: () => void; refresh: () => void
}) {
  const { t } = useTranslation()
  const query = useQueryClient()
  const state = useAction()
  const [confirming, confirm] = useState(false)
  function decide(decision: 'once' | 'deny') {
    void state.action(async () => {
      const result = await api.POST('/v1/approvals/{approval_id}/decide', {
        params: { path: { approval_id: approval.id } }, body: { decision },
      })
      if (result.response.status === 404 || result.response.status === 409) refresh()
      responseData(result)
      void query.invalidateQueries({ queryKey: [...viewerKey(user), 'approvals'] })
      void query.invalidateQueries({ queryKey: [...viewerKey(user), 'devices', approval.device_id, 'folder-grants'] })
      done()
    })
  }
  return <>
    <dl className={styles.details}>
      <dt>{t('inbox.device')}</dt><dd>{approval.device_id}</dd>
      <dt>{t('inbox.bot')}</dt><dd>{approval.bot_id}</dd>
      <dt>{t('inbox.operation')}</dt><dd><code>{approval.op}</code></dd>
      <dt>{t('inbox.path')}</dt><dd><code dir="ltr">{approval.path}</code></dd>
      {!!Object.keys(approval.detail).length && <>
        <dt>{t('inbox.details')}</dt><dd><code>{JSON.stringify(approval.detail, null, 2)}</code></dd>
      </>}
    </dl>
    <div className={shared.actions}>
      {confirming ? <>
        <button className={shared.primary} disabled={disabled || state.busy} onClick={() => decide('once')}>{t('inbox.confirm')}</button>
        <button className={shared.button} disabled={state.busy} onClick={() => confirm(false)}>{t('inbox.cancel')}</button>
      </> : <>
        <button className={shared.button} disabled={disabled || state.busy} onClick={() => confirm(true)}>{t('devices.work.decide.once')}</button>
        <button className={shared.danger} disabled={disabled || state.busy} onClick={() => decide('deny')}>{t('devices.work.decide.deny')}</button>
      </>}
    </div>
    <ActionError error={state.error} />
  </>
}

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
