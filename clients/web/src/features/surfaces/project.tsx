import * as Dialog from '@radix-ui/react-dialog'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { ArrowRight, FolderPlus, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, Input } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { projectOptions } from '../workbench/queries'
import styles from './surfaces.module.css'

export function ProjectDialog({ close, project, research, onCreate }: {
  onCreate?: (scope: string) => void
  research?: boolean
  close: () => void
  project?: { id: string; title?: string | null }
}) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const navigate = useNavigate()
  const client = useQueryClient()
  const [name, setName] = useState(project?.title ?? '')
  const [slug] = useState(() => 'p-' + uuidv7())
  const retry = useRef<{ title: string; id: string } | null>(null)
  const save = useAction()
  function submit() {
    if (!name.trim()) return
    void save.action(async () => {
      const title = name.trim()
      if (retry.current?.title !== title) retry.current = { title, id: uuidv7() }
      const row = project
        ? responseData(await api.PATCH('/v1/scopes/{scope_id}', {
          params: { path: { scope_id: project.id } }, body: { title },
        }))
        : responseData(await api.POST('/v1/scopes', {
          headers: { 'Idempotency-Key': retry.current.id },
          body: { kind: 'project', parent: 'user:' + user, title, slug },
        }))
      const key = projectOptions(user).queryKey
      client.setQueryData<components['schemas']['ScopeReply'][]>(key,
        old => [...(old ?? []).filter(item => item.id !== row.id), row])
      await client.invalidateQueries({ queryKey: key })
      if (!project) onCreate?.(row.id)
      await navigate({ to: '/workspace', search: { scope: row.id, space: research ? 'research' : undefined }, replace: true })
      close()
    })
  }
  return <Dialog.Root open onOpenChange={value => { if (!value && !save.busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={shared.dialog + ' ' + shared.section}>
        <div className={styles.line}>
          <FolderPlus size={19} />
          <Dialog.Title>{project ? zh ? '项目改名' : 'Rename project' : zh ? '新建项目' : 'Create project'}</Dialog.Title>
          <Dialog.Close className={styles.small} aria-label={t('commands.close')} disabled={save.busy}><X size={17} /></Dialog.Close>
        </div>
        <Dialog.Description className={shared.meta}>
          {project ? zh ? '改名会保留项目资料、会话和布局。' : 'The project keeps its files, conversations and layouts.'
            : zh ? '项目保存在你的账户下。新工作面从空白开始，示例资料不会复制进来。' : 'This creates a workspace in your account. No sample data will be copied.'}
        </Dialog.Description>
        <form className={shared.form} onSubmit={event => { event.preventDefault(); submit() }}>
          <Input label={zh ? '项目名称' : 'Project name'} required maxLength={200} value={name}
            placeholder={zh ? '例如 3DSSG 论文与实验' : 'e.g. 3DSSG research'} disabled={save.busy}
            onChange={event => setName(event.target.value)} />
          <ActionError error={save.error} />
          <div className={shared.actions}>
            <Dialog.Close type="button" className={shared.button} disabled={save.busy}>{t('m2.cancel')}</Dialog.Close>
            <button type="submit" className={shared.primary} disabled={save.busy || !name.trim() || name.trim() === project?.title}>
              {project ? zh ? '保存' : 'Save' : zh ? '创建并进入' : 'Create and open'}<ArrowRight size={14} />
            </button>
          </div>
        </form>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
