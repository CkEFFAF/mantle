import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { ArrowUpRight, FilePlus2, FileText } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { authorize, panelKey } from '../../panels/api'
import type { PanelContext } from '../../panels/contract'
import { usePanelEvents } from '../../panels/sdk'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import ui from './documents.module.css'

export function DocumentList({ panel }: { panel: PanelContext }) {
  const { t } = useTranslation()
  const [adding, toggle] = useState(false)
  const action = useAction()
  const navigate = useNavigate()
  const client = useQueryClient()
  const scope = panel.scope.id
  const user = useViewer().profile.user_id
  authorize(panel, 'library.read')
  const queryKey = [...panelKey(user, scope), 'documents']
  usePanelEvents((event) => {
    if (event.type.startsWith('library.')) void client.invalidateQueries({ queryKey })
  })
  const query = useInfiniteQuery({
    queryKey, initialPageParam: undefined as string | undefined, retry: false,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/v1/documents', {
      signal, params: { query: { scope_id: scope, limit: 20, cursor: pageParam } },
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
  const rows = query.data?.pages.flatMap((page) => page.items) ?? []
  async function create(form: FormData) {
    authorize(panel, 'library.write')
    const body = { scope_id: scope, name: String(form.get('name')).trim(),
      format: form.get('format') === 'richtext' ? 'richtext' as const : 'markdown' as const, text: '' }
    const row = responseData(await api.POST('/v1/documents', { body }))
    await client.invalidateQueries({ queryKey: panelKey(user, scope) })
    await navigate({ to: '/d/$documentId', params: { documentId: row.id } })
  }
  return <section className={ui.list}>
    <header><h2>{t('documents.title')}</h2>
      {!adding && <button className={ui.primary} onClick={() => toggle(true)}><FilePlus2 size={16} />{t('documents.new')}</button>}
    </header>
    {adding && <form onSubmit={(event) => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      void action.action(() => create(fields))
    }}>
      <input required name="name" placeholder={t('documents.name')} aria-label={t('documents.name')} maxLength={240} />
      <select name="format" aria-label={t('documents.format')}>
        <option value="markdown">Markdown</option><option value="richtext">{t('documents.richtext')}</option>
      </select>
      <button className={ui.primary} disabled={action.busy}>{t('documents.new')}</button>
      <button type="button" disabled={action.busy} onClick={() => { toggle(false); action.setError(null) }}>{t('m2.cancel')}</button>
    </form>}
    <ActionError error={action.error} />
    <QueryStatus {...query} />
    {query.isSuccess && !adding && !rows.length && <p>{t('documents.empty')}</p>}
    {rows.map((row) => <Link key={row.id} to="/d/$documentId" params={{ documentId: row.id }}>
      <FileText size={17} /><strong>{row.name}</strong><small>{t('documents.' + row.format)}</small><ArrowUpRight size={14} />
    </Link>)}
    {query.hasNextPage && <button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>{t('panels.more')}</button>}
  </section>
}
