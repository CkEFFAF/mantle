import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { Approval } from '../inbox/approval'
import { messageKey } from '../workbench/queries'
import type { Schema } from './triggers'
import styles from './panels.module.css'

function Answer({ row, refresh }: { row: Schema['PanelQuestion']; refresh: () => void }) {
  const state = useAction()
  const { profile } = useViewer()
  const query = useQueryClient()
  const verify = useStepUp()
  const [answered, mark] = useState(false)
  function choose(id: string) {
    void state.action(async () => {
      try {
        await verify(async headers => requireOk(await api.POST('/v1/messages/{message_id}/choose', {
          params: { path: { message_id: row.id } }, headers, body: { option_id: id },
        })), id === 'always')
        mark(true)
      } finally {
        refresh()
        void query.invalidateQueries({ queryKey: messageKey(profile.user_id, row.conversation_id) })
      }
    })
  }
  return <div className={styles.answer}>
    <Link to="/c/$conversationId" params={{ conversationId: row.conversation_id }}>{row.prompt}</Link>
    <div className={shared.actions}>
      {row.options.map(option => <button key={option.id} className={shared.button} disabled={answered || state.busy}
        onClick={() => choose(option.id)}>{option.label}</button>)}
    </div>
    <ActionError error={state.error} />
  </div>
}

export function Questions({ data, refresh }: { data: Schema['Sidebar']; refresh: () => void }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const [selected, select] = useState<string>()
  const user = profile.user_id
  const list = useQuery({
    queryKey: [...viewerKey(user), 'approvals', 'pending', selected],
    enabled: !!selected && data.approvals.some(a => a.id === selected),
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/approvals', {
      signal, params: { query: { status: 'pending', approval_id: selected, limit: 1 } },
    })),
    retry: false, gcTime: 0, refetchInterval: 10_000,
  })
  const active = list.isSuccess && list.isFetchedAfterMount && list.data.find(a => a.id === selected && a.bot_id === data.bot_id && a.status === 'pending')
  function sync() {
    refresh()
    void list.refetch()
  }
  return <>
    {data.questions.map(row => <Answer key={row.id} row={row} refresh={refresh} />)}
    {data.approvals.map(row => <div key={row.id} className={styles.answer}>
      <button className={shared.button} aria-expanded={selected === row.id}
        onClick={() => select(selected === row.id ? undefined : row.id)}>{t('auto.review')} · {row.op}</button>
      {selected === row.id && <>
        <QueryStatus {...list} />
        {active ? <Approval user={user} approval={active} disabled={list.isFetching}
          done={() => { select(undefined); sync() }} refresh={sync} />
          : !list.isFetching && <Link to="/approvals">{t('inbox.approvals')}</Link>}
      </>}
    </div>)}
    {!data.questions.length && !data.approvals.length && <small>{t('auto.clear')}</small>}
  </>
}
