import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams } from '@tanstack/react-router'
import { ArrowLeft, Check, CloudOff, Folder, Save, Users } from 'lucide-react'
import { lazy, Suspense, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import * as Y from 'yjs'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { panelKey } from '../../panels/api'
import { isUuid } from '../../panels/contract'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import ReviewSpace from '../comments/space'
import { collaborate } from './sync'
import { HandoffButton } from '../continuity/button'
import type { Progress } from './sync'
import ui from './documents.module.css'

const Markdown = lazy(() => import('./markdown'))
const RichText = lazy(() => import('./richtext'))
type Entry = components['schemas']['DocumentReply']

function Session({ entry, user }: { entry: Entry; user: string }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const action = useAction()
  const [connection, setConnection] = useState<{ doc: Y.Doc; state: Progress }>()
  const [saved, setSaved] = useState<number>()
  const id = entry.id
  const state = connection?.state
  const phase = state?.phase ?? 'connecting'
  const live = phase === 'live'
  const error = ['limit', 'revoked', 'failed'].includes(phase)
  const Editor = entry.format === 'markdown' ? Markdown : RichText
  const scope = entry.scope_id === 'user:' + user ? undefined : entry.scope_id
  useEffect(() => {
    const doc = new Y.Doc()
    return collaborate(user, id, doc, (next) => setConnection({ doc, state: next }))
  }, [id, user])
  async function save() {
    const result = responseData(await api.POST('/v1/documents/{document_id}/snapshot', {
      params: { path: { document_id: id } },
    }))
    setSaved(result.snapshot_seq)
    await client.invalidateQueries({ queryKey: panelKey(user, entry.scope_id) })
  }
  return <main className={ui.page}>
    <header className={ui.top}>
      <Link to="/p/$panel" params={{ panel: 'documents' }} search={{ scope }} aria-label={t('documents.back')}>
        <ArrowLeft size={18} />
      </Link>
      <div className={ui.title}><h1 title={entry.name}>{entry.name}</h1><small>{t('documents.' + entry.format)}</small></div>
      <span className={ui.presence} title={t('documents.peers', { count: state?.peers ?? 1 })}>
        <Users size={16} />{state?.peers ?? 1}
      </span>
      <HandoffButton source={{ kind: 'file', id, name: entry.name }} />
      <Link to="/library" search={{ scope }} aria-label={t('documents.versions')}><Folder size={17} /></Link>
      <button className={ui.primary} disabled={!live || action.busy} onClick={() => void action.action(save)}>
        <Save size={16} />{t('documents.save')}
      </button>
    </header>
    <div className={ui.status} data-state={phase} role={error ? 'alert' : 'status'}>
      {live ? <Check size={14} /> : phase === 'offline' ? <CloudOff size={15} /> : null}
      {t('documents.status.' + phase)}
      {!!state?.editing && <span>{t('continuity.editing', { count: state.editing })}</span>}
      {live && saved !== undefined && state?.seq === saved && <span>{t('documents.saved')}</span>}
      {state && !state.cached && !error && <span>{t('documents.local')}</span>}
      <ActionError error={action.error} />
    </div>
    {connection?.state.ready && phase !== 'revoked' && <Suspense fallback={<p role="status">{t('loading')}</p>}>
      <ReviewSpace target={{ document_id: id }} scope={entry.scope_id} seq={connection.state.seq} disabled={!live}
        committed={() => window.dispatchEvent(new Event('mantle:document:' + id))}>
        <Editor doc={connection.doc} />
      </ReviewSpace>
    </Suspense>}
  </main>
}

export function DocumentPage() {
  const { documentId } = useParams({ from: '/workspace/m2/d/$documentId' })
  const user = useViewer().profile.user_id
  const query = useQuery({
    queryKey: ['viewer', user, 'document', documentId], retry: false, gcTime: 0,
    queryFn: async ({ signal }) => {
      if (!isUuid(documentId)) throw { error: { code: 'not_found' } }
      return responseData(await api.GET('/v1/documents/{document_id}', {
        params: { path: { document_id: documentId } }, signal,
      }))
    },
  })
  if (!query.data || query.isError) return <main className={ui.page}>
    <Link to="/workspace" search={{}}><ArrowLeft size={18} /> Mantle</Link><QueryStatus {...query} />
  </main>
  return <Session key={user + '/' + documentId} user={user} entry={query.data} />
}
