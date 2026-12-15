import { useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { CalendarClock, CirclePlay, Pause, Play, Radio, TimerOff, Webhook } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { m2Key } from '../workbench/queries'
import styles from './panels.module.css'

export type Schema = components['schemas']
export const icons = { manual: CirclePlay, schedule: CalendarClock, event: Radio, absence: TimerOff, webhook: Webhook }

export function useRefresh() {
  const query = useQueryClient()
  const { profile } = useViewer()
  return () => {
    for (const part of ['triggers', 'sidebar', 'tasks']) {
      void query.invalidateQueries({ queryKey: [...m2Key(profile.user_id), part] })
    }
  }
}

export function TriggerRow({ row, compact, detail }: { row: Schema['PanelTrigger']; compact?: boolean; detail?: boolean }) {
  const { t, i18n } = useTranslation()
  const verify = useStepUp()
  const refresh = useRefresh()
  const state = useAction()
  const retry = useRef<string | undefined>(undefined)
  const [fired, setFired] = useState<Schema['FireReply']>()
  const Icon = icons[row.kind]
  const path = { trigger_id: row.id }
  function toggle() {
    void state.action(async () => {
      try {
        await verify(async headers => responseData(await api.PATCH('/v1/triggers/{trigger_id}', {
          params: { path }, headers, body: { version: row.version, enabled: !row.enabled },
        })))
      } finally { refresh() }
    })
  }
  function fire() {
    void state.action(async () => {
      retry.current ??= uuidv7()
      const result = await verify(async headers => responseData(await api.POST('/v1/triggers/{trigger_id}/fire', {
        params: { path }, headers,
      })), false, retry.current)
      retry.current = undefined
      setFired(result)
      refresh()
    })
  }
  const label = t(row.enabled ? 'auto.disable' : 'auto.enable')
  return <article className={styles.trigger} data-compact={compact || undefined}>
    <div className={styles.line}>
      <span className={styles.glyph} data-enabled={row.enabled}><Icon size={18} /></span>
      <div className={styles.grow}>
        {detail ? <h1>{row.name}</h1> : <Link to="/automations/triggers/$triggerId" params={{ triggerId: row.id }}>{row.name}</Link>}
        <small>{t('auto.kind.' + row.kind)} · {t(row.enabled ? 'auto.enabled' : 'auto.disabled')}</small>
      </div>
      <button className={styles.icon} disabled={state.busy} title={label} aria-label={label + ' ' + row.name} onClick={toggle}>
        {row.enabled ? <Pause size={16} /> : <Play size={16} />}
      </button>
      {!compact && <button className={shared.button} disabled={!row.enabled || state.busy} onClick={fire}>{t('auto.fire')}</button>}
    </div>
    <div className={styles.times}>
      {row.enabled && row.next_fire_at && <span>{t('auto.next')} {formatTime(row.next_fire_at, i18n.language)}</span>}
      <span data-failed={row.last_result === 'failed'}>{row.last_result
        ? [t('auto.last'), t('auto.outcome.' + row.last_result), formatTime(row.last_fired_at, i18n.language)].join(' · ')
        : t('auto.never')}</span>
    </div>
    {fired && <p role="status">{t('auto.outcome.' + fired.outcome)} {fired.task_id &&
      <Link to="/tasks" search={{ focus: fired.task_id }}>{t('inbox.open')}</Link>}</p>}
    <ActionError error={state.error} />
  </article>
}
