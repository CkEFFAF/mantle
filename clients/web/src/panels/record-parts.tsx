import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ArrowUpRight, FileText, MessageCirclePlus, Pin, PinOff, Search } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useViewer } from '../features/auth/viewer'
import { useAction } from '../ui/use-action'
import { ActionError, formatTime, QueryStatus } from '../ui/workspace'
import { panelKey } from './api'
import type { PanelProps, RecordRow } from './contract'
import { usePanel, useRecords } from './sdk'
import styles from './panels.module.css'

export function currentRecord({ workspace, panel }: PanelProps, kind: 'records' | 'documents') {
  const target = workspace.targets?.get(kind + ':' + panel.params.id)
  return target && 'type' in target ? target : undefined
}

function Trust({ row }: { row: RecordRow }) {
  const { t } = useTranslation()
  return row.trust === 'untrusted'
    ? <span className={styles.warning}>{t('panels.untrusted')}</span> : null
}

export function Detail({ row, children, note = false }: { row: RecordRow; children: ReactNode; note?: boolean }) {
  const { t } = useTranslation()
  const panel = usePanel()
  const user = useViewer().profile.user_id
  const action = useAction()
  const pins = useQuery({
    queryKey: [...panelKey(user, panel.scope.id), 'pins'],
    queryFn: ({ signal }) => panel.api.pins(signal), retry: false,
  })
  const pinned = pins.data?.some(({ ref }) => ref.kind === 'record' && ref.target === row.id)
  const target = { kind: 'record', id: row.id } as const
  return <>
    <header className={styles.heading}>
      <button className={styles.back} onClick={() => panel.openPanel(note ? 'documents' : 'records')}>
        <ArrowLeft />{t(note ? 'panels.documents' : 'panels.records')}
      </button>
      <span className={styles.muted}>{t('panels.version', { version: row.version })}</span>
    </header>
    <h2>{row.title}</h2>
    <div className={styles.meta}>
      <span className={styles.kind}>{row.type}</span><Trust row={row} />
      <time dateTime={row.updated_at}>{formatTime(row.updated_at, panel.locale)}</time>
    </div>
    <div className={styles.actions}>
      <button className={styles.button} disabled={action.busy || !pins.data} aria-pressed={!!pinned}
        onClick={() => void action.action(async () => {
          if (pinned) await panel.unpin(target)
          else await panel.pin(target)
        })}>
        {pinned ? <PinOff /> : <Pin />}{t(pinned ? 'panels.unpin' : 'panels.pin')}
      </button>
      <button className={styles.button} disabled={action.busy || !pins.data}
        onClick={() => void action.action(() => panel.openSession({
          prompt: t('panels.prompt', { id: row.id }), pins: pinned ? [] : [target],
        }))}>
        <MessageCirclePlus />{t('panels.ask')}
      </button>
      {!note && row.type === 'note' && <button className={styles.button}
        onClick={() => panel.openPanel('documents:' + row.id)}><FileText />{t('panels.asDoc')}</button>}
    </div>
    <QueryStatus {...pins} /><ActionError error={action.error} />
    {children}
  </>
}

export function RecordList({ notes = false, action }: { notes?: boolean; action?: ReactNode }) {
  const { t } = useTranslation()
  const panel = usePanel()
  const user = useViewer().profile.user_id
  const [kind, select] = useState('')
  const [typed, type] = useState('')
  const [search, find] = useState('')
  const schemas = useQuery({
    queryKey: [...panelKey(user, panel.scope.id), 'schemas'],
    queryFn: ({ signal }) => panel.api.schemas(signal),
    enabled: !notes, staleTime: 300_000,
  })
  const rows = useRecords(notes ? 'note' : kind || undefined, search)
  const items = rows.data?.pages.flatMap((page) => page.items) ?? []
  function open(id: string) {
    panel.openPanel((notes ? 'documents:' : 'records:') + id)
  }
  return <>
    <header className={styles.heading}>
      <h2>{t(notes ? 'panels.documents' : 'panels.records')}</h2>
      {action}
    </header>
    <form className={styles.filter} onSubmit={(event) => { event.preventDefault(); find(typed.trim()) }}>
      {!notes && <select aria-label={t('panels.kind')} value={kind} onChange={(event) => select(event.target.value)}>
        <option value="">{t('panels.allKinds')}</option>
        {schemas.data?.map((entry) => <option key={entry}>{entry}</option>)}
      </select>}
      <label><input type="search" maxLength={500} autoComplete="off" aria-label={t('panels.search')}
        placeholder={t('panels.search')} value={typed}
        onChange={(event) => { type(event.target.value); if (!event.target.value) find('') }} /></label>
      <button className={styles.button} aria-label={t('panels.search')}><Search /></button>
    </form>
    {!notes && schemas.isError && <QueryStatus {...schemas} />}
    <QueryStatus {...rows} />
    {rows.isSuccess && !items.length && <p className={styles.empty}>{t(search || kind ? 'panels.noMatch'
      : notes ? 'panels.noDocuments' : 'panels.noRecords')}</p>}
    {notes ? items.map((row) => <button key={row.id} className={styles.entry} onClick={() => open(row.id)}>
      <FileText size={17} />
      <strong>{row.title}</strong><Trust row={row} />
      <time dateTime={row.updated_at}>{new Date(row.updated_at).toLocaleDateString(panel.locale)}</time>
    </button>) : items.length > 0 && <table className={styles.table}>
      <thead><tr><th>{t('panels.title')}</th><th>{t('panels.kind')}</th><th>{t('panels.updated')}</th></tr></thead>
      <tbody>{items.map((row) => <tr key={row.id}>
        <td><button className={styles.rowLink} onClick={() => open(row.id)}>{row.title}<ArrowUpRight size={14} /></button>
          <Trust row={row} /></td>
        <td><span className={styles.kind}>{row.type}</span></td>
        <td><time dateTime={row.updated_at}>{new Date(row.updated_at).toLocaleDateString(panel.locale)}</time></td>
      </tr>)}</tbody>
    </table>}
    {rows.hasNextPage && <button className={styles.button} disabled={rows.isFetchingNextPage}
      onClick={() => void rows.fetchNextPage()}>{t('panels.more')}</button>}
  </>
}
