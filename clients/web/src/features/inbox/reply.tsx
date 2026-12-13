import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useViewer, viewerKey } from '../auth/viewer'
import { m2Key, messageKey } from '../workbench/queries'
import styles from './inbox.module.css'

type Props = {
  ids: string[]
  disabled: boolean
  card?: { message: string; conversation: string }
  decided: (id: string) => void
  onStale?: (changed: boolean) => void
}

export function ApprovalReply({ ids, disabled, card, decided, onStale }: Props) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const user = profile.user_id
  const features = useQuery(workspaceFeatures)
  const cache = useQueryClient()
  const state = useAction()
  const [draft, setDraft] = useState('')
  const [clarify, ask] = useState(false)
  const hint = useId()
  const field = useId()
  if (!features.data?.approvals) return null

  function refresh() {
    void cache.invalidateQueries({ queryKey: [...viewerKey(user), 'approvals'] })
    void cache.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
    if (card) void cache.invalidateQueries({ queryKey: messageKey(user, card.conversation) })
  }
  function send() {
    if (!draft.trim() || disabled) return
    void state.action(async () => {
      ask(false)
      const result = await api.POST('/v1/approvals/reply', {
        body: { approval_ids: ids, message_id: card?.message, text: draft.trim() },
      })
      if ([404, 409].includes(result.response.status)) {
        setDraft('')
        refresh()
        if (onStale) {
          onStale(true)
          return
        }
      }
      const outcome = responseData(result)
      if (outcome.result === 'clarify' || !outcome.approval_id) {
        ask(true)
        return
      }
      setDraft('')
      decided(outcome.approval_id)
      refresh()
    })
  }

  return <details className={styles.reply}>
    <summary>{t('inbox.replyInWords')}</summary>
    <div className={styles.replyFields}>
      <label htmlFor={field}>{t('inbox.replyLabel')}</label>
      <p id={hint}>{t(ids.length > 1 ? 'inbox.replyListHint' : 'inbox.replyHint')}</p>
      <div className={styles.replyRow}>
        <input id={field} aria-describedby={hint} maxLength={256} autoComplete="off" disabled={state.busy}
          value={draft} onChange={(event) => { setDraft(event.target.value); ask(false); state.setError(null); onStale?.(false) }} />
        <button type="button" className={shared.button} disabled={disabled || state.busy || !draft.trim()}
          onClick={send}>{t('inbox.sendReply')}</button>
      </div>
      {clarify && <p role="status">{t('inbox.replyClarify')}</p>}
      <ActionError error={state.error} />
    </div>
  </details>
}
