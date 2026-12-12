import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { m2Key } from '../workbench/queries'
import styles from './inbox.module.css'

type Preferences = components['schemas']['Preferences']

export function Settings({ user, close }: { user: string; close: () => void }) {
  const { t } = useTranslation()
  const query = useQueryClient()
  const state = useAction()
  const [draft, edit] = useState<Preferences>()
  const [conflict, warn] = useState(false)
  const key = [...m2Key(user), 'inbox', 'settings']
  const latest = useQuery({
    queryKey: key, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/notification-settings', { signal })),
  })
  const { profile } = useViewer()
  const initial = latest.data?.version === 0 ? {
    ...latest.data, quiet_hours: { ...latest.data.quiet_hours, time_zone: profile.time_zone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' },
  } : latest.data
  const data = draft ?? initial
  const quiet = data?.quiet_hours
  const changed = conflict || (draft && latest.data && draft.version !== latest.data.version)

  async function save() {
    if (!data || changed) return
    const result = await api.PUT('/v1/notification-settings', { body: data })
    if (result.response.status === 409) { warn(true); return }
    if (result.response.status === 422) { state.setError(t('inbox.invalid')); return }
    query.setQueryData(key, responseData(result))
    close()
  }

  return <Dialog.Root open onOpenChange={(open) => { if (!open && !state.busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={`${shared.dialog} ${shared.section}`}>
        <Dialog.Title>{t('inbox.settings')}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{t('inbox.description')}</Dialog.Description>
        <QueryStatus {...latest} />
        {latest.isError && <button className={shared.button} onClick={() => void latest.refetch()}>{t('inbox.retry')}</button>}
        {data && quiet && <form id="inbox-settings" className={shared.form}
          onSubmit={(e) => { e.preventDefault(); void state.action(save) }}>
          <label className={shared.checkbox}><input type="checkbox" checked={data.channels.in_app}
            onChange={(e) => edit({ ...data, channels: { ...data.channels, in_app: e.target.checked } })} />{t('inbox.app')}</label>
          <label>{t('inbox.minimum')}
            <select disabled={!data.channels.in_app} value={data.channels.minimum}
              onChange={(e) => edit({ ...data, channels: { ...data.channels, minimum: e.target.value as components['schemas']['Priority'] } })}>
              {['normal', 'high', 'urgent'].map((value) => <option key={value} value={value}>{t(`inbox.priority.${value}`)}</option>)}
            </select>
          </label>
          <label className={shared.checkbox}><input type="checkbox" checked={data.digest.enabled}
            onChange={(e) => edit({ ...data, digest: { enabled: e.target.checked } })} />{t('inbox.digest')}</label>
          <label className={shared.checkbox}><input type="checkbox" checked={quiet.enabled}
            onChange={(e) => edit({ ...data, quiet_hours: { ...(!e.target.checked && initial ? initial.quiet_hours : quiet), enabled: e.target.checked } })} />{t('inbox.quiet')}</label>
          <p className={shared.meta}>{t('inbox.quietHint')}</p>
          {quiet.enabled && <>
            <div className={styles.times}>
              {(['start', 'end'] as const).map((field) => <Input key={field} type="time" required
                label={t(`inbox.${field}`)} value={quiet[field]}
                onChange={(e) => edit({ ...data, quiet_hours: { ...quiet, [field]: e.target.value } })} />)}
            </div>
            <Input label={t('inbox.zone')} required maxLength={80} value={quiet.time_zone} placeholder="Asia/Shanghai"
              onChange={(e) => edit({ ...data, quiet_hours: { ...quiet, time_zone: e.target.value } })} />
            <button type="button" className={styles.textButton} onClick={() => edit({
              ...data, quiet_hours: { ...quiet, time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone },
            })}>{t('inbox.local')}</button>
          </>}
          {changed && <div role="alert" className={styles.conflict}>
            <p>{t('inbox.conflict')}</p>
            <button type="button" className={styles.textButton} disabled={latest.isFetching}
              onClick={async () => {
                if ((await latest.refetch()).isSuccess) {
                  edit(undefined)
                  warn(false)
                  state.setError(null)
                }
              }}>{t('inbox.reload')}</button>
          </div>}
          <ActionError error={state.error} />
        </form>}
        <div className={shared.actions}>
          <button type="submit" form="inbox-settings" className={shared.primary} disabled={state.busy || changed || !draft}>
            {t('inbox.save')}
          </button>
          <Dialog.Close className={shared.button} disabled={state.busy}>{t('inbox.cancel')}</Dialog.Close>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
