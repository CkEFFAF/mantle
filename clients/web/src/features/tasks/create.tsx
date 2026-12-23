import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronLeft, Plus, X } from 'lucide-react'
import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { CreateBotForm } from '../bots/pages'
import { botsQuery, m2Key } from '../workbench/queries'
import type { Task } from '../workbench/queries'
import styles from './tasks.module.css'

type CreateProps = { initialBot?: string; scope?: string; onCreated: (task: Task) => void }

export function TaskComposer({ initialBot, scope, onCreated }: CreateProps) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const bots = useQuery(botsQuery(user))
  const query = useQueryClient()
  const create = useAction()
  const [adding, add] = useState(false)
  const [title, setTitle] = useState('')
  const [description, describe] = useState('')
  const [bot, select] = useState(initialBot)
  const attempt = useRef<{ body: string; key: string } | null>(null)
  const project = scope?.startsWith('user:' + user + '/') ? scope : undefined
  const choices = bots.data?.filter(b => !project || b.projects.includes(project)) ?? []
  const selected = choices.find(b => b.id === bot) ?? choices[0]

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected || !title.trim()) return
    const body = { title: title.trim(), description: description.trim(), bot_id: selected.id,
      priority: 0, scope_id: project ?? null }
    const payload = JSON.stringify(body)
    if (attempt.current?.body !== payload) attempt.current = { body: payload, key: uuidv7() }
    const key = attempt.current.key
    void create.action(async () => {
      const task = responseData(await api.POST('/v1/tasks', { body, headers: { 'Idempotency-Key': key } }))
      void query.invalidateQueries({ queryKey: [...m2Key(user), 'tasks'] })
      void query.invalidateQueries({ queryKey: [...m2Key(user), 'sidebar', selected.id] })
      onCreated(task)
    })
  }

  if (!bots.data) return <QueryStatus {...bots} />
  if (!choices.length || adding) return <div className={styles.editor}>
    {choices.length > 0 ? <button type="button" className={styles.return} onClick={() => add(false)}>
      <ChevronLeft size={15} />{zh ? '返回任务' : 'Back to task'}</button>
      : <p className={styles.help}>{zh ? '先创建一位执行任务的 Bot。' : 'Create a bot to take the task.'}</p>}
    <CreateBotForm project={project} onCreated={member => { select(member.id); add(false) }} />
  </div>
  return <form className={styles.editor} onSubmit={submit}>
    <Input label={zh ? '任务名称' : 'Task title'} required placeholder={zh ? '例如，整理本周实验结果' : 'Summarize this week’s experiments'}
      value={title} onChange={e => setTitle(e.target.value)} maxLength={200} />
    <div className={styles.picker}>
      <label>{zh ? '交给' : 'Assign to'}
        <select value={selected?.id} onChange={e => select(e.target.value)} required>
          {choices.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
      </label>
      <button type="button" className={styles.addBot} onClick={() => add(true)} disabled={create.busy}
        title={t('m2.newBot')} aria-label={t('m2.newBot')}><Plus size={16} /></button>
    </div>
    <label>{zh ? '补充说明（可选）' : 'Details (optional)'}
      <textarea rows={3} value={description} maxLength={20000} onChange={e => describe(e.target.value)}
        placeholder={zh ? '要求、参考资料、预期结果…' : 'Requirements, references, expected result…'} /></label>
    <ActionError error={create.error} />
    <button className={styles.primary} disabled={create.busy || !selected || !title.trim()}>{zh ? '创建任务' : 'Create task'}</button>
  </form>
}

export function TaskDialog({ onClose, ...props }: CreateProps & { onClose: () => void }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={styles.dialog} aria-describedby={undefined}>
        <div className={styles.row}>
          <Dialog.Title>{zh ? '新建任务' : 'New task'}</Dialog.Title>
          <Dialog.Close aria-label={zh ? '关闭' : 'Close'}><X size={17} /></Dialog.Close>
        </div>
        <TaskComposer {...props} />
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
