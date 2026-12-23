import * as Dialog from '@radix-ui/react-dialog'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { X } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { errorCode } from '../../api/errors'
import { useAction } from '../../ui/use-action'
import { ActionError, Input } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { layoutsQuery, saveLayout } from '../layouts/data'
import type { Saved } from '../layouts/data'
import { choices, starterLayout } from './choices'
import type { Choice } from './choices'
import { pinSurface } from './preference'
import { icons, Preview, words } from './welcome'
import styles from './new-workspace.module.css'

export function NewWorkspace({ initial, close }: { initial: Choice; close: () => void }) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const copy = zh ? words.zh : words.en
  const [choice, choose] = useState<Choice>(initial)
  const [name, edit] = useState('')
  const user = useViewer().profile.user_id
  const client = useQueryClient()
  const navigate = useNavigate()
  const save = useAction()
  const attempt = useRef<{ body: string; id: string } | undefined>(undefined)
  function create() {
    if (!name.trim() || save.busy) return
    void save.action(async () => {
      const draft = { name: name.trim(), tree: starterLayout(choice), is_default: false }
      const body = JSON.stringify(draft)
      if (attempt.current?.body !== body) attempt.current = { body, id: uuidv7() }
      try {
        const result = await saveLayout(draft, attempt.current.id)
        const space = choice === 'focus' ? 'home' : choice
        pinSurface(user, result.id, space)
        client.setQueryData<Saved[]>(layoutsQuery(user).queryKey, rows => [
          ...(rows ?? []).filter(row => row.id !== result.id), result,
        ])
        await navigate({ to: '/workspace', search: { space, layout: result.id } })
        close()
      } catch (error) {
        if (errorCode(error) === 'already_exists') {
          attempt.current = undefined
          save.setError(t('layouts.duplicate'))
        } else throw error
      }
    })
  }
  return <Dialog.Root open onOpenChange={open => { if (!open && !save.busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={shared.dialog + ' ' + styles.create}>
        <header><Dialog.Title>{zh ? '新建工作面' : 'Create workspace'}</Dialog.Title>
          <Dialog.Close aria-label={t('commands.close')} disabled={save.busy}><X size={17} /></Dialog.Close>
        </header>
        <form onSubmit={event => { event.preventDefault(); create() }}>
          <Input label={zh ? '工作面名称' : 'Workspace name'} maxLength={60} required value={name}
            placeholder={zh ? '例如，论文复现' : 'e.g. Paper replication'} onChange={event => edit(event.target.value)} />
          <fieldset disabled={save.busy}>
            <legend>{zh ? '选择模板' : 'Choose a template'}</legend>
            {choices.map(key => {
              const Icon = icons[key]
              return <label key={key}>
                <input type="radio" name="template" checked={key === choice} onChange={() => choose(key)} />
                <Icon size={17} />{copy[key][0]}
              </label>
            })}
          </fieldset>
          <section>
            <Preview value={choice} copy={copy} />
            <div>
              <strong>{copy[choice][0]}</strong>
              <p>{copy[choice][1]}</p>
              <Dialog.Description>{zh ? '独立保存分屏和标签，沿用已有数据。' : 'Separate tabs and layout using your existing data.'}</Dialog.Description>
            </div>
          </section>
          <ActionError error={save.error} />
          <footer>
            <Dialog.Close type="button" disabled={save.busy} className={shared.button}>{t('m2.cancel')}</Dialog.Close>
            <button type="submit" className={shared.primary} disabled={!name.trim() || save.busy}>
              {save.busy ? copy.loading : zh ? '创建并打开' : 'Create and open'}
            </button>
          </footer>
        </form>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
