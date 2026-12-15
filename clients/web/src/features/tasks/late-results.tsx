import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus, formatTime } from '../../ui/workspace'
import { useViewer, viewerKey } from '../auth/viewer'
import { workspaceFeatures } from '../auth/features'
import shared from '../../ui/workspace.module.css'

export function LateResults({ runId }: { runId: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const features = useQuery(workspaceFeatures)
  const { busy, error, action } = useAction()
  const results = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'late-results', runId],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/runs/{run_id}/late-results', {
      params: { path: { run_id: runId } }, signal,
    })),
    enabled: !!features.data?.network,
    refetchInterval: 30000,
    retry: false,
  })
  if (!features.data?.network || !results.data?.length && !results.isError) return null
  return <div>
    <QueryStatus {...results} />
    <ActionError error={error} />
    <strong>{t('devices.offline.title')}</strong>
    <p className={shared.meta}>{t('devices.offline.note')}</p>
    {results.data?.map(item => <div className={shared.row} key={item.dispatch_id}>
      <span>
        {t('devices.offline.result', { step: item.step + 1, epoch: item.epoch, code: item.exit_code })}
        {item.timed_out && t('devices.offline.timeout')}
        <br /><small>{item.device_id} · {formatTime(item.received_at, i18n.language)}</small>
      </span>
      {item.adopted_at
        ? <span>{t('devices.offline.adopted')}</span>
        : <button className={shared.button} disabled={busy} type="button" onClick={() => {
          void action(async () => {
            requireOk(await api.POST('/v1/runs/{run_id}/late-results/{dispatch_id}/adopt', {
              params: { path: { run_id: runId, dispatch_id: item.dispatch_id } },
            }))
            await results.refetch()
          })
        }}>{t('devices.offline.adopt')}</button>}
    </div>)}
  </div>
}
