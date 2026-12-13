import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { m2Key } from '../workbench/queries'
import styles from './continuity.module.css'

export type Handoff = components['schemas']['Handoff']

function FileLink({ id }: { id: string }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const lookup = useQuery({
    queryKey: [...m2Key(user), 'handoff-file', id], retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/library/{item_id}', {
      params: { path: { item_id: id } }, signal,
    })),
  })
  if (!lookup.data || lookup.isError) return <QueryStatus {...lookup} />
  const scope = lookup.data.scope_id === 'user:' + user ? undefined : lookup.data.scope_id
  return <Link to="/library" search={{ scope, focus: id }}>{t('continuity.file')} · {lookup.data.name}</Link>
}

export function Incoming({ handoff }: { handoff: Handoff }) {
  const { t } = useTranslation()
  const [visible, show] = useState(true)
  const action = useAction()
  const navigate = useNavigate()
  const { packet } = handoff
  return <Dialog.Root open={visible} onOpenChange={show}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={[shared.dialog, shared.section, styles.modal].join(' ')}>
        <Dialog.Title>{t('continuity.received')}</Dialog.Title>
        <Dialog.Description className={styles.excerpt}>{packet.summary}</Dialog.Description>
        {packet.next_step && <p className={styles.excerpt}><strong>{t('continuity.next')}</strong>{' · ' + packet.next_step}</p>}
        {packet.refs.map(({ kind, id, text }, index) => {
          if (!id) return <blockquote className={styles.excerpt} key={index}>{text}</blockquote>
          const label = t('continuity.' + kind) + ' · ' + id.slice(-8)
          if (kind === 'file') return <FileLink key={index} id={id} />
          if (kind === 'conversation') return <Link key={index} to="/c/$conversationId" params={{ conversationId: id }}>{label}</Link>
          if (kind === 'task') return <Link key={index} to="/tasks" search={{ focus: id }}>{label}</Link>
          return <span key={index}>{label}</span>
        })}
        <ActionError error={action.error} />
        <div className={shared.actions}>
          <Dialog.Close className={shared.primary}>{t('continuity.resume')}</Dialog.Close>
          <button className={shared.button} disabled={action.busy} onClick={() => void action.action(async () => {
            requireOk(await api.DELETE('/v1/handoffs/{handoff_id}', { params: { path: { handoff_id: handoff.id } } }))
            await navigate({ to: '/workspace', search: {}, replace: true })
          })}>{t('continuity.revoke')}</button>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
