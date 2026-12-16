import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useMatch } from '@tanstack/react-router'
import { ArrowUp, Check, ChevronRight, CloudUpload, Download, File, Folder, FolderPlus, History, Link2,
  MoreHorizontal, Pencil, RefreshCw, RotateCcw, Search, Trash2, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { HandoffButton } from '../features/continuity/button'
import { useTranslation } from 'react-i18next'
import { api } from '../api/client'
import { requireOk, responseData } from '../api/result'
import { useViewer } from '../features/auth/viewer'
import { OfficeButton, officeFile } from '../features/viewers/office'
import { PreviewButton } from '../features/viewers/preview'
import { useAction } from '../ui/use-action'
import { ActionError, formatTime, QueryStatus } from '../ui/workspace'
import { authorize, panelKey } from './api'
import type { PanelProps } from './contract'
import { isMobile, useMobile } from '../ui/mobile'
import { uploadFile } from './library-upload'
import type { LibraryItem } from './library-upload'
import { LibrarySend } from './library-send'
import { usePanel, usePanelEvents } from './sdk'
import styles from './library.module.css'

type Edit = 'folder' | 'link' | LibraryItem
type Transfer = { file: File; revision: LibraryItem | null; percent: number; cancel?: () => Promise<void> }

const collaborative = (row: LibraryItem) => row.provenance.ref === 'document:' + row.id
const downloadUrl = (id: string, version?: string) => '/v1/library/' + encodeURIComponent(id) + '/content'
  + (version ? '?version=' + encodeURIComponent(version) : '')

function HistoryList({ row, refresh }: { row: LibraryItem; refresh: () => Promise<void> }) {
  const { t } = useTranslation()
  const panel = usePanel()
  const readOnly = useMobile()
  const user = useViewer().profile.user_id
  const change = useAction()
  const versions = useInfiniteQuery({
    queryKey: [...panelKey(user, panel.scope.id), 'library', row.id, row.version],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/v1/library/{item_id}/versions', {
      signal, params: { path: { item_id: row.id }, query: { cursor: pageParam, limit: 20 } },
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined, retry: false, gcTime: 0,
  })
  async function revert(revision: string) {
    if (!await panel.confirm({ title: t('library.revert'), description: t('library.revertHint') })) return
    if (isMobile()) return
    responseData(await api.POST('/v1/library/{item_id}/versions/{revision}/restore', {
      params: { path: { item_id: row.id, revision } }, body: { version: row.version },
    }))
    await refresh()
  }
  return <div className={styles.history}>
    <h3><History />{t('library.history')}</h3>
    <QueryStatus {...versions} /><ActionError error={change.error} />
    {versions.data?.pages.flatMap((page) => page.items).map((revision) =>
      <div className={styles.version} key={revision.id}>
        <div><strong>{formatTime(revision.created_at, panel.locale)}</strong>
          <small>{revision.size.toLocaleString(panel.locale)} B · {revision.media_type}</small>
          {typeof revision.author.restored_from === 'string' && <small>{t('library.restored')}</small>}
          {revision.message && <small>{revision.message}</small>}
        </div>
        {revision.id === row.current_version_id
          ? <span className={styles.tag}><Check />{t('library.current')}</span>
          : readOnly || collaborative(row) ? null : <button disabled={change.busy} onClick={() => void change.action(() => revert(revision.id))}>{t('library.revert')}</button>}
        {officeFile(row.name) && !row.name.toLowerCase().endsWith('.xlsx')
          ? <OfficeButton item={row.id} name={row.name} revision={revision.id} versionTime={formatTime(revision.created_at, panel.locale)} />
          : <PreviewButton compact target={{ item: row.id, name: row.name, revision: revision.id, size: revision.size, collaborative: collaborative(row), scope: row.scope_id }} />}
        <a href={downloadUrl(row.id, revision.id)} download aria-label={t('library.downloadVersion')}><Download /></a>
      </div>)}
    {versions.hasNextPage && <button disabled={versions.isFetchingNextPage}
      onClick={() => void versions.fetchNextPage()}>{t('panels.more')}</button>}
  </div>
}

function LocatedFile({ id, scope, refresh }: { id: string; scope: string; refresh: () => Promise<void> }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const readOnly = useMobile()
  const file = useQuery({
    queryKey: [...panelKey(user, scope), 'library', 'focus', id], retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/library/{item_id}', {
      params: { path: { item_id: id } }, signal,
    })),
  })
  const row = file.isFetchedAfterMount && !file.isError && file.data?.scope_id === scope && file.data.id === id && file.data.kind === 'file' && !!file.data.current_version_id && !file.data.deleted_at ? file.data : null
  return <div className={styles.library}>
    <Link to="/library" search={{ scope: scope === 'user:' + user ? undefined : scope }}>
      {t('commands.back')}
    </Link>
    <QueryStatus {...file} />
    {file.isSuccess && file.isFetchedAfterMount && !row && <p role="alert">{t('commands.missing')}</p>}
    {row && row.current_version_id && <>
      <h2>{row.name}</h2>
      {readOnly && <p className={styles.notice}>{t('mobile.readOnly')}</p>}
      <div className={styles.actions}>
        <HandoffButton source={{ kind: 'file', id, name: row.name }} />
        {collaborative(row) && <Link to="/d/$documentId" params={{ documentId: id }}><Pencil />{t(readOnly ? 'mobile.openDocument' : 'documents.open')}</Link>}
        {officeFile(row.name) && <OfficeButton expanded item={id} name={row.name} revision={row.current_version_id} refresh={refresh} />}
        {(!officeFile(row.name) || row.name.toLowerCase().endsWith('.xlsx')) &&
          <PreviewButton target={{ item: id, name: row.name, revision: row.current_version_id, collaborative: collaborative(row), scope }} />}
        <a href={downloadUrl(id, row.current_version_id)} download><Download />{t('library.downloadVersion')}</a>
        <LibrarySend row={row} />
      </div>
      <HistoryList row={row} refresh={refresh} />
    </>}
  </div>
}

export default function Library({ panel, workspace }: PanelProps) {
  const { t } = useTranslation()
  authorize(panel, 'library.read')
  const readOnly = useMobile()
  authorize(panel, 'library.write')
  const user = useViewer().profile.user_id
  const client = useQueryClient()
  const scope = panel.scope.id
  const focus = useMatch({ from: '/workspace/m2/library', shouldThrow: false })?.search.focus
  const key = [...panelKey(user, scope), 'library']
  const [path, setPath] = useState<LibraryItem[]>([])
  const [trash, showTrash] = useState(false)
  const [selected, select] = useState<string | null>(null)
  const [edit, setEdit] = useState<Edit | null>(null)
  const [moving, move] = useState<LibraryItem | null>(null)
  const [transfer, track] = useState<Transfer | null>(null)
  const [query, search] = useState('')
  const [typed, type] = useState('')
  const [notice, notify] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const target = useRef<LibraryItem | null>(null)
  const controller = useRef<AbortController | null>(null)
  const action = useAction()
  const parent = path.at(-1)?.id ?? null
  const refresh = () => client.invalidateQueries({ queryKey: key })
  usePanelEvents((event) => { if (event.type.startsWith('library.')) void refresh() })
  useEffect(() => () => controller.current?.abort(), [])
  useEffect(() => {
    if (readOnly) {
      controller.current?.abort()
      move(null)
    }
  }, [readOnly])
  const result = useInfiniteQuery({
    queryKey: [...key, 'items', parent, trash, query], enabled: !focus,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/v1/library', {
      signal, params: { query: { scope_id: scope, parent_id: parent, trash, cursor: pageParam, limit: 50, search: query } },
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined, retry: false, gcTime: 0,
  })
  const rows = result.data?.pages.flatMap((page) => page.items) ?? []

  function navigate(folders: LibraryItem[], deleted = false) {
    // A narrow viewer may browse away from a paused desktop upload. Release
    // the file handle here. Reselecting it in the original directory resumes
    // the session keyed by scope, parent, revision and file metadata.
    track(null)
    setPath(folders); showTrash(deleted); select(null); setEdit(null); notify(''); type(''); search('')
    action.setError(null)
  }
  function choose(revision: LibraryItem | null) {
    target.current = revision
    input.current?.click()
  }
  function upload(file: File, revision: LibraryItem | null) {
    if (isMobile()) return
    void action.action(async () => {
      const abort = new AbortController()
      controller.current = abort
      notify('')
      track({ file, revision, percent: 0 })
      try {
        const saved = await uploadFile(file, scope, parent, revision, abort.signal, (percent, cancel) => {
          track({ file, revision, percent, cancel })
        })
        track(null); type(''); search('')
        select(revision ? saved.id : null)
        notify(t('library.uploaded', { name: saved.name }))
        await refresh()
      } catch (error) {
        if (!abort.signal.aborted) throw error
      } finally {
        controller.current = null
      }
    })
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (readOnly || !edit) return
    const data = new FormData(event.currentTarget)
    const name = String(data.get('name') ?? '').trim()
    const tags = String(data.get('tags') ?? '').split(/[,，]/).map((tag) => tag.trim()).filter(Boolean)
    await action.action(async () => {
      if (typeof edit === 'string') {
        responseData(await api.POST('/v1/library', { body: { scope_id: scope, parent_id: parent, kind: edit,
          name, tags, url: edit === 'link' ? String(data.get('url')) : null } }))
      } else {
        responseData(await api.PATCH('/v1/library/{item_id}', {
          params: { path: { item_id: edit.id } }, body: { name, tags, version: edit.version },
        }))
      }
      setEdit(null); type(''); search('')
      await refresh()
    })
  }
  async function remove(row: LibraryItem) {
    if (!await panel.confirm({ title: t('library.remove'), description: t('library.removeHint', { name: row.name }) })) return
    if (isMobile()) return
    requireOk(await api.DELETE('/v1/library/{item_id}', { params: { path: { item_id: row.id }, query: { version: row.version } } }))
    select(null)
    await refresh()
  }
  async function restore(row: LibraryItem, root = false) {
    responseData(await api.POST('/v1/library/{item_id}/restore', { params: { path: { item_id: row.id } },
      body: { version: row.version, ...(root ? { parent_id: null } : {}) } }))
    await refresh()
  }
  async function paste(row: LibraryItem) {
    responseData(await api.PATCH('/v1/library/{item_id}', { params: { path: { item_id: row.id } },
      body: { version: row.version, parent_id: parent } }))
    move(null); type(''); search('')
    await refresh()
  }
  if (focus) return <LocatedFile key={focus} id={focus} scope={scope} refresh={refresh} />
  const locked = action.busy || (!readOnly && !!transfer)
  const original = typeof edit === 'object' ? edit : null
  return <div className={styles.library}>
    <header className={styles.heading}>
      <div><h2>{t('library.title')}</h2><small>{workspace.name}</small></div>
      <button className={styles.quiet} disabled={locked || !!moving} aria-pressed={trash} onClick={() => navigate([], !trash)}>
        <Trash2 />{t(trash ? 'library.back' : 'library.trash')}
      </button>
    </header>
    {readOnly ? <p className={styles.notice}>{t('mobile.readOnly')}</p>
      : <input hidden ref={input} type="file" aria-label={t('library.upload')} onChange={(event) => {
      const file = event.currentTarget.files?.[0]
      event.currentTarget.value = ''
      if (file) upload(file, target.current)
    }} />}
    {!readOnly && !trash && !moving && !transfer && <div className={styles.actions}>
      <button className={styles.primary} disabled={locked} onClick={() => choose(null)}><Upload />{t('library.upload')}</button>
      <button disabled={locked} onClick={() => setEdit('folder')}><FolderPlus />{t('library.newFolder')}</button>
      <button disabled={locked} onClick={() => setEdit('link')}><Link2 />{t('library.newLink')}</button>
    </div>}
    {!readOnly && transfer && <div className={styles.box}>
      <strong>{transfer.file.name}</strong>
      <progress max={100} value={transfer.percent} aria-label={t('library.progress')} />
      <div className={styles.actions}>
        <span>{transfer.percent}%</span>
        {action.busy ? <button disabled={transfer.percent === 100} onClick={() => controller.current?.abort()}>{t('library.pause')}</button>
          : <><button onClick={() => upload(transfer.file, transfer.revision)}>{t('library.resume')}</button>
            <button onClick={() => void action.action(async () => {
              await transfer.cancel?.()
              track(null)
            })}>{t('m2.cancel')}</button></>}
      </div>
    </div>}
    {!readOnly && edit && <form key={original?.id ?? String(edit)} className={styles.box} onSubmit={(event) => void submit(event)}>
      <label>{t('library.name')}<input name="name" required maxLength={255} defaultValue={original?.name} /></label>
      {edit === 'link' && <label>{t('library.url')}<input name="url" type="url" required maxLength={2048} placeholder="https://" /></label>}
      <label>{t('library.tags')}<input name="tags" defaultValue={original?.tags.join(', ')} placeholder={t('library.tagHint')} /></label>
      <div className={styles.actions}>
        <button className={styles.primary} disabled={locked}>{t('m2.save')}</button>
        <button type="button" disabled={locked} onClick={() => { setEdit(null); action.setError(null) }}>{t('m2.cancel')}</button>
      </div>
    </form>}
    {trash && <p>{t('library.trashHint')}</p>}
    {!readOnly && moving && <div className={styles.box}>
      <strong>{t('library.moving', { name: moving.name })}</strong>
      <div className={styles.actions}>
        <button className={styles.primary} disabled={locked || moving.parent_id === parent}
          onClick={() => void action.action(() => paste(moving))}>{t('library.moveHere')}</button>
        <button onClick={() => move(null)} disabled={locked}>{t('m2.cancel')}</button>
      </div>
    </div>}
    <div className={styles.tools}>
      <div className={styles.crumbs}>
        {!trash && path.length > 0 && <button disabled={locked} aria-label={t('library.up')} onClick={() => navigate(path.slice(0, -1))}><ArrowUp /></button>}
        <strong>{trash ? t('library.trash') : path.at(-1)?.name ?? t('library.all')}</strong>
      </div>
      <form onSubmit={(event) => { event.preventDefault(); search(typed.trim()) }}>
        <input type="search" value={typed} maxLength={500} aria-label={t('library.search')} placeholder={t('library.search')}
          onChange={(event) => { type(event.target.value); if (!event.target.value) search('') }} />
        <button aria-label={t('library.search')}><Search /></button>
        <button type="button" aria-label={t('m2.refresh')} onClick={() => void refresh()}><RefreshCw /></button>
      </form>
    </div>
    <ActionError error={action.error} />
    {notice && <p className={styles.notice} role="status">{notice}</p>}
    <QueryStatus {...result} />
    {result.isSuccess && !rows.length && <div className={styles.empty}>
      {trash ? <Trash2 /> : query ? <Search /> : <CloudUpload />}
      <strong>{t(query ? 'panels.noMatch' : trash ? 'library.noTrash' : 'library.empty')}</strong>
      {!readOnly && !trash && !query && <small>{t('library.emptyHint')}</small>}
    </div>}
    <ul className={styles.rows}>
      {rows.map((row) => {
        const Icon = row.kind === 'folder' ? Folder : row.kind === 'file' ? File : Link2
        const active = selected === row.id
        const expand = () => select(active ? null : row.id)
        return <li key={row.id} data-active={active}>
          <div className={styles.row}>
            <button className={styles.name} disabled={locked || moving?.id === row.id}
              onClick={() => row.kind === 'folder' && !trash ? navigate([...path, row]) : expand()}>
              <span className={styles.glyph} data-kind={row.kind}><Icon /></span>
              <span><strong>{row.name}</strong>
                <small>{formatTime(row.deleted_at ?? row.updated_at, panel.locale)}{row.tags.length ? ' · ' + row.tags.join(' · ') : ''}</small>
              </span>
            </button>
            {!trash && row.kind === 'file' && row.current_version_id &&
              (officeFile(row.name) && !row.name.toLowerCase().endsWith('.xlsx')
                ? <OfficeButton className={styles.quiet} item={row.id} name={row.name} revision={row.current_version_id} refresh={refresh} />
                : <PreviewButton compact className={styles.quiet} target={{ item: row.id, name: row.name, revision: row.current_version_id, collaborative: collaborative(row), scope: row.scope_id }} />)}
            {trash ? !readOnly && <button onClick={() => void action.action(() => restore(row))} disabled={locked}><RotateCcw />{t('library.restore')}</button>
              : row.kind === 'file' ? <a href={downloadUrl(row.id)} download aria-label={t('library.download', { name: row.name })}><Download /></a>
              : row.kind === 'link' && row.url ? <a href={row.url} target="_blank" rel="noopener noreferrer" aria-label={t('library.visit', { name: row.name })}><ChevronRight /></a>
              : null}
            <button className={styles.quiet} disabled={locked || !!moving} aria-expanded={active}
              aria-label={t('library.options', { name: row.name })} onClick={expand}><MoreHorizontal /></button>
          </div>
          {active && <div className={styles.details}>
            <div className={styles.actions}>
              {trash ? !readOnly && <button disabled={locked} onClick={() => void action.action(() => restore(row, true))}>{t('library.toRoot')}</button>
                : <>
                  {row.current_version_id && row.name.toLowerCase().endsWith('.xlsx') && !collaborative(row)
                    && <OfficeButton expanded item={row.id} name={row.name} revision={row.current_version_id} refresh={refresh} />}
                  {row.kind === 'file' && <HandoffButton source={{ kind: 'file', id: row.id, name: row.name }} />}
                  {collaborative(row) && <Link to="/d/$documentId" params={{ documentId: row.id }}><Pencil />{t(readOnly ? 'mobile.openDocument' : 'documents.open')}</Link>}
                  {!readOnly && <>
                    {row.kind === 'file' && !collaborative(row) && <button disabled={locked} onClick={() => choose(row)}><Upload />{t('library.newVersion')}</button>}
                    <button disabled={locked} onClick={() => setEdit(row)}><Pencil />{t('library.rename')}</button>
                    <button disabled={locked} onClick={() => { setEdit(null); select(null); move(row) }}>{t('library.move')}</button>
                    <button className={styles.danger} disabled={locked} onClick={() => void action.action(() => remove(row))}>
                      <Trash2 />{t('library.remove')}</button>
                    <LibrarySend row={row} disabled={locked} />
                  </>}
                </>}
            </div>
            {!trash && row.kind === 'file' && <HistoryList row={row} refresh={refresh} />}
          </div>}
        </li>
      })}
    </ul>
    {result.hasNextPage && <button disabled={result.isFetchingNextPage} onClick={() => void result.fetchNextPage()}>{t('panels.more')}</button>}
  </div>
}
