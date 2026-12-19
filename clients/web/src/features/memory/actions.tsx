import * as Dialog from '@radix-ui/react-dialog'
import { useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { requireOk } from '../../api/result'
import { ActionError } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { kinds, useMemoryAction } from './data'
import type { Memory, Scope } from './data'
import styles from './memory.module.css'

export function Confirm({ user, label, description, work, danger, children }: {
  user: string; label: string; description: string; work: () => Promise<unknown>; danger?: boolean; children?: ReactNode
}) {
  const { t } = useTranslation()
  const action = useMemoryAction(user)
  const [open, setOpen] = useState(false)
  return <Dialog.Root open={open} onOpenChange={(next) => {
    if (!action.busy) {
      setOpen(next)
      action.setError(null)
    }
  }}>
    <Dialog.Trigger className={danger ? styles.danger : styles.control}>
      {children}{label}
    </Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={`${shared.dialog} ${shared.section}`}>
        <Dialog.Title>{label}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{description}</Dialog.Description>
        <ActionError error={action.error} />
        <div className={shared.actions}>
          <Dialog.Close className={shared.button} disabled={action.busy}>{t('m2.cancel')}</Dialog.Close>
          <button className={danger ? shared.danger : shared.primary} disabled={action.busy}
            onClick={() => action.run(work, () => setOpen(false))}>{t('memory.confirm')}</button>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

export function Editor({ user, item, scopes, scope, close, copy }: {
  copy?: Memory
  user: string; item?: Memory; scopes: Scope[]; scope?: string | null; close: () => void
}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [target, select] = useState(item?.scope_id ?? (scope || (copy ? '' : 'user:' + user)))
  const entry = scopes.find(row => row.id === target)
  const state = useMemoryAction(user)
  const [content, setContent] = useState(item?.content ?? copy?.content ?? '')
  const lastRequest = useRef<{ request: string; key: string } | null>(null)
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const kind = kinds.find((entry) => entry === form.get('kind')) ?? 'fact'
    const body = { content: content.trim(), kind }
    state.run(async () => {
      if (item) {
        requireOk(await api.PATCH('/v1/memory/{memory_id}', {
          params: { path: { memory_id: item.id } }, body: { ...body, version: item.version },
        }))
      } else {
        if (!entry || (copy && !entry.members)) throw Error('Invalid project')
        const draft = { ...body, scope: entry.id, importance: 0.5 }
        const request = JSON.stringify(draft)
        if (lastRequest.current?.request !== request) lastRequest.current = { request, key: uuidv7() }
        requireOk(await api.POST('/v1/memory', {
          headers: { 'Idempotency-Key': lastRequest.current.key }, body: draft,
        }))
      }
    }, close)
  }
  return <Dialog.Root open onOpenChange={(open) => { if (!open && !state.busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={`${shared.dialog} ${shared.section}`}>
        <Dialog.Title>{copy ? zh ? '复制到项目' : 'Copy to project' : t(item ? 'memory.edit' : 'memory.add')}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{copy ? zh ? '请先核对正文。只复制内容和分类，保留原记忆和私有证据。' : 'Review the text. Only content and type are copied. Sources stay private.' : t('memory.confirmedHint')}</Dialog.Description>
        <form className={shared.form} onSubmit={submit}>
          <label>{t('memory.content')}
            <textarea value={content} onChange={(event) => setContent(event.target.value)}
              rows={5} maxLength={4000} required disabled={state.busy} />
          </label>
          <label>{t('memory.category')}
            <select name="kind" defaultValue={item?.kind ?? copy?.kind ?? 'fact'} disabled={state.busy}>
              {kinds.map((kind) => <option key={kind} value={kind}>{t(`memory.kind.${kind}`)}</option>)}
            </select>
          </label>
          {!item && <label>{t('memory.scope')}
            <select name="scope" value={target} onChange={event => select(event.target.value)} required disabled={state.busy}>
              {copy && <option value="">{zh ? '选择目标项目' : 'Choose a project'}</option>}
              {scopes.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
            </select>
          </label>}
          {entry?.members && <p className={styles.audience}>{zh ? '可引用的项目 Bot' : 'Project bots'} · {entry.members.map(bot => bot.name).join(' · ') || '—'}</p>}
          <ActionError error={state.error} />
          <div className={shared.actions}>
            <button className={shared.primary} disabled={state.busy || !content.trim() || (!item && !entry)}>{copy ? zh ? '确认复制' : 'Confirm copy' : t('memory.save')}</button>
            <Dialog.Close type="button" className={shared.button} disabled={state.busy}>{t('m2.cancel')}</Dialog.Close>
          </div>
        </form>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
