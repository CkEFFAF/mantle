import { ArrowUp, X } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import { useWorkbench } from '../workbench/layout'
import type { ChatDraft } from '../workbench/layout'
import type { Bot, ChatMessage, Task } from '../workbench/queries'
import { messageExcerpt } from './message'
import styles from './conversation.module.css'

type Suggestion = { id: string; label: string; insert: string }

export function completionAt(value: string, caret: number, bots: Bot[], tasks: Task[], summaryLabel: string) {
  const match = /(?:^|\s)([@#/])([^\s@#/]*?)$/u.exec(value.slice(0, caret))
  if (!match) return null
  const prefix = match[1]
  const fragment = match[2] ?? ''
  const term = fragment.toLocaleLowerCase()
  const start = caret - fragment.length - 1
  let options: Suggestion[]
  if (prefix === '@') {
    options = bots.filter((bot) => `${bot.slug} ${bot.name}`.toLocaleLowerCase().includes(term))
      .map((bot) => ({ id: bot.id, label: bot.name, insert: `@${bot.slug}` }))
  } else if (prefix === '#') {
    options = tasks.filter((task) => ['queued', 'running', 'waiting', 'paused'].includes(task.status)
      && `${task.title} ${task.id}`.toLocaleLowerCase().includes(term))
      .map((task) => ({ id: task.id, label: task.title, insert: `#task:${task.id}` }))
  } else {
    options = start === 0 && 'summary'.startsWith(term)
      ? [{ id: 'summary', label: summaryLabel, insert: '/summary' }] : []
  }
  return { start, end: caret, options: options.slice(0, 7) }
}

export function Composer({ id, bots, tasks, reply, onPost, onSummary }: {
  id: string
  bots: Bot[]
  tasks: Task[]
  reply?: ChatMessage
  onPost: (draft: ChatDraft, key: string) => Promise<void>
  onSummary: () => Promise<void>
}) {
  const { t } = useTranslation()
  const { drafts, changeDraft, typing } = useWorkbench()
  const draft = drafts[id] ?? { text: '' }
  const input = useRef<HTMLTextAreaElement>(null)
  const listId = useId()
  const [caret, setCaret] = useState(draft.text.length)
  const [index, setIndex] = useState(0)
  const [dismissed, setDismissed] = useState(false)
  const state = useAction()
  const completion = dismissed ? null : completionAt(draft.text, caret, bots, tasks, t('m2.chat.requestSummary'))
  const options = completion?.options ?? []
  const active = Math.min(index, Math.max(0, options.length - 1))
  const highlighted = options[active]

  function submit(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    const text = draft.text.trim()
    if (!text) return
    setDismissed(true)
    void state.action(async () => {
      if (text === '/summary') {
        await onSummary()
        changeDraft(id, (current) => current.text === draft.text ? { text: '' } : current)
        return
      }
      const key = draft.key ?? uuidv7()
      changeDraft(id, (current) => ({ ...current, key }))
      await onPost({ ...draft, text }, key)
      changeDraft(id, (current) => current.key === key ? { text: '' } : current)
      input.current?.focus()
    })
  }

  function choose(option: Suggestion) {
    if (!completion) return
    const text = draft.text.slice(0, completion.start) + option.insert + ' ' + draft.text.slice(completion.end)
    const next = completion.start + option.insert.length + 1
    changeDraft(id, (current) => ({ ...current, text, key: undefined }))
    setCaret(next)
    setDismissed(true)
    requestAnimationFrame(() => {
      input.current?.focus()
      input.current?.setSelectionRange(next, next)
    })
  }

  function keyboard(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.nativeEvent.isComposing) return
    if (options.length > 0 && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
      event.preventDefault()
      const direction = event.key === 'ArrowUp' ? -1 : 1
      setIndex((active + direction + options.length) % options.length)
    } else if (highlighted && !event.shiftKey && (event.key === 'Tab' || event.key === 'Enter')) {
      event.preventDefault()
      choose(highlighted)
    } else if (event.key === 'Escape') {
      setDismissed(true)
    } else if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      submit()
    }
  }

  return <form className={styles.composer} data-chat-composer onSubmit={submit}>
    {draft.replyTo && <div className={styles.replyDraft}>
      <span>{t('m2.chat.referenced')} {reply && messageExcerpt(reply)}</span>
      <button type="button" aria-label={t('m2.chat.removeQuote')} onClick={() => {
        changeDraft(id, (current) => ({ ...current, replyTo: undefined, key: undefined }))
      }}><X size={15} /></button>
    </div>}
    {options.length > 0 && <ul className={styles.suggestions} id={listId} aria-label={t('m2.chat.options')} role="listbox">
      {options.map((option, position) => <li key={option.id}>
        <button type="button" role="option" id={`${listId}-${position}`} aria-selected={position === active}
          onMouseDown={(event) => event.preventDefault()} onClick={() => choose(option)}>
          <code>{option.insert}</code><span>{option.label}</span>
        </button>
      </li>)}
    </ul>}
    <div className={styles.inputRow}>
      <textarea ref={input} rows={2} value={draft.text} maxLength={100_000}
        aria-label={t('m2.chat.placeholder')} placeholder={t('m2.chat.placeholder')}
        aria-controls={highlighted ? listId : undefined} aria-activedescendant={highlighted ? `${listId}-${active}` : undefined}
        onKeyDown={keyboard}
        onSelect={(event) => setCaret(event.currentTarget.selectionStart)}
        onChange={(event) => {
          const text = event.target.value
          setCaret(event.target.selectionStart)
          typing(id, event.target.selectionStart)
          setIndex(0)
          setDismissed(false)
          changeDraft(id, (current) => ({ ...current, text, key: undefined }))
        }} />
      <button type="submit" className={styles.send} disabled={state.busy || !draft.text.trim()}
        aria-label={t(state.busy ? 'm2.chat.sending' : state.error ? 'm2.chat.retrySend' : 'm2.chat.send')}>
        <ArrowUp size={19} />
      </button>
    </div>
    <ActionError error={state.error} />
  </form>
}
