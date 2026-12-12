import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ActionError } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { answer, formatDate, useMemoryAction } from './data'
import type { Question } from './data'
import { Evidence } from './detail'
import styles from './memory.module.css'

export function Review({ user, question, disabled, onAnswered }: { user: string; question: Question; disabled?: boolean; onAnswered?: () => void }) {
  const { t, i18n } = useTranslation()
  const state = useMemoryAction(user)
  const client = useQueryClient()
  return <article className={styles.question}>
    <div className={styles.spread}>
      <h2>{t('m2.chat.memoryQuestion')}</h2>
      <small>{formatDate(question.created_at, i18n.language)}</small>
    </div>
    <dl className={styles.comparison}>
      <div><dt>{t('m2.chat.memoryExisting')}</dt><dd>{question.existing_text}</dd></div>
      <div><dt>{t('m2.chat.memoryProposed')}</dt><dd>{question.proposed_text ?? t('m2.chat.memoryExpire')}</dd></div>
    </dl>
    {question.episode_id && <Evidence user={user} episode={question.episode_id} />}
    <div className={styles.actions}>
      <button className={shared.primary} disabled={disabled || state.busy}
        onClick={() => state.run(() => answer(user, question, 'use_new', client), onAnswered)}>{t('m2.chat.memoryUseNew')}</button>
      <button className={shared.button} disabled={disabled || state.busy}
        onClick={() => state.run(() => answer(user, question, 'keep_old', client), onAnswered)}>{t('m2.chat.memoryKeepOld')}</button>
      {question.action !== 'expire' && <button className={shared.button} disabled={disabled || state.busy}
        onClick={() => state.run(() => answer(user, question, 'keep_both', client), onAnswered)}>{t('m2.chat.memoryKeepBoth')}</button>}
    </div>
    <ActionError error={state.error} />
  </article>
}
