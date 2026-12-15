import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { FileText, FolderOpen, Search, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { errorCode } from '../../api/errors'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer, viewerKey } from '../auth/viewer'
import styles from '../../ui/workspace.module.css'
import ui from './files.module.css'

const WINDOW = 4 * 1024 * 1024

export async function readDeviceRange(deviceId: string, path: string, offset: number, length: number,
    version?: string, total?: number, signal?: AbortSignal) {
  const result = await api.GET('/v1/devices/{device_id}/files/content', {
    params: { path: { device_id: deviceId }, query: { path, offset, length, version } },
    parseAs: 'arrayBuffer', signal,
  })
  // openapi-fetch omits data on a successful response with Content-Length 0.
  const data = result.response.ok && result.response.headers.get('Content-Length') === '0'
    ? new ArrayBuffer(0) : responseData(result)
  const stamp = result.response.headers.get('X-File-Version')
  const size = Number(result.response.headers.get('X-File-Size') ?? -1)
  if (!stamp || (version && version !== stamp) || !Number.isSafeInteger(size) || size < offset
    || (total !== undefined && total !== size) || data.byteLength !== Math.min(length, size - offset)) {
    throw { error: { code: 'version_conflict' } }
  }
  return { data, stamp, size }
}

export async function readDeviceFile(deviceId: string, path: string, progress: (done: number, total: number) => void,
    expected?: { version: string; size: number }) {
  let version = expected?.version
  let total = expected?.size
  let offset = 0
  const parts: ArrayBuffer[] = []
  do {
    const { data, stamp, size } = await readDeviceRange(deviceId, path, offset, WINDOW, version, total)
    version = stamp
    total = size
    parts.push(data)
    offset += data.byteLength
    progress(offset, total)
  } while (offset < total)
  return new Blob(parts)
}

type Mode = 'name' | 'content'

export function FileSearch({ deviceId, root, open, inspect }: {
  deviceId: string; root: string; open: (path: string) => void; inspect: (path: string) => void
}) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const [mode, choose] = useState<Mode>('name')
  const [input, type] = useState('')
  const [request, search] = useState<{ query: string; mode: Mode } | null>(null)
  const result = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'device-search', deviceId, root, request],
    queryFn: async ({ signal }) => responseData(await api.POST('/v1/devices/{device_id}/files/search', {
      signal, params: { path: { device_id: deviceId } },
      body: { root, mode: request?.mode ?? mode, query: request?.query ?? '', limit: 100 },
    })),
    enabled: !!request, gcTime: 0, retry: false, refetchOnWindowFocus: false,
  })
  return <div className={ui.search}>
    <form className={ui.tools} onSubmit={(event) => {
      event.preventDefault()
      const query = input.trim()
      if (!query) return
      if (query === request?.query && mode === request.mode) void result.refetch()
      else search({ query, mode })
    }}>
      <select aria-label={t('devices.files.mode')} value={mode} onChange={(event) => {
        choose(event.target.value === 'content' ? 'content' : 'name')
        search(null)
      }}>
        <option value="name">{t('devices.files.names')}</option>
        <option value="content">{t('devices.files.contents')}</option>
      </select>
      <input type="search" required maxLength={256} value={input} onChange={(event) => {
        type(event.target.value)
        if (!event.target.value) search(null)
      }} aria-label={t('devices.files.query')} placeholder={t(mode === 'name' ? 'devices.files.glob' : 'devices.files.regex')} />
      <button className={styles.primary} aria-label={t('devices.files.search')} disabled={!input.trim() || result.isFetching}><Search size={17} /></button>
    </form>
    {request && <>
      <div className={styles.row}>
        <strong>{t('devices.files.results', { query: request.query })}</strong>
        <button className={styles.button} onClick={() => { search(null); type('') }}>{t('devices.files.clear')}</button>
      </div>
      <QueryStatus {...result} />
      {result.data && <ul className={ui.matches}>
        {result.data.matches.map((item) => <li key={item.path}>
          <button onClick={() => item.kind === 'dir' ? open(item.path) : inspect(item.path)}>
            {item.kind === 'dir' ? <FolderOpen size={17} /> : <FileText size={17} />}
            <span><strong>{item.name}</strong><small>{item.path}</small></span>
          </button>
        </li>)}
        {!result.data.matches.length && <li>{t('devices.files.none')}</li>}
        {result.data.truncated && <li className={styles.meta}>{t('devices.files.partial')}</li>}
      </ul>}
    </>}
  </div>
}

type Draft = { initial: string; text: string; bom: boolean; crlf: boolean }

function textBytes(draft: Draft) {
  const text = draft.crlf ? draft.text.replaceAll('\n', '\r\n') : draft.text
  return new TextEncoder().encode((draft.bom ? '\uFEFF' : '') + text)
}

export function FileInspector({ deviceId, path, canWrite, close, saved }: {
  deviceId: string; path: string; canWrite: boolean; close: () => void; saved: () => void
}) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const [draft, edit] = useState<Draft | null>(null)
  const [replacement, replace] = useState<File | null>(null)
  const [confirm, ask] = useState<'save' | 'close' | null>(null)
  const [conflict, setConflict] = useState(false)
  const action = useAction()
  useEffect(() => {
    if (!canWrite && confirm === 'save') ask(null)
  }, [canWrite, confirm])
  const dirty = !!replacement || (!!draft && draft.text !== draft.initial)
  const stat = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'device-stat', deviceId, path],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/files/stat', {
      signal, params: { path: { device_id: deviceId }, query: { path, hash: true } },
    })),
    retry: false, gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false, refetchOnReconnect: false,
  })
  const entry = stat.data

  function dismiss() {
    if (!action.busy) {
      if (confirm) ask(null)
      else if (dirty) ask('close')
      else close()
    }
  }

  async function loadText() {
    if (!entry || entry.size > WINDOW) return
    const blob = await readDeviceFile(deviceId, path, () => {}, entry)
    try {
      const bytes = new Uint8Array(await blob.arrayBuffer())
      const decoded = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
      const crlf = decoded.includes('\r\n')
      const initial = decoded.replaceAll('\r\n', '\n')
      if (initial.includes('\0') || initial.includes('\r') || (crlf && /(^|[^\r])\n/.test(decoded))) throw new Error()
      edit({ initial, text: initial, crlf, bom: bytes[0] === 239 && bytes[1] === 187 && bytes[2] === 191 })
    } catch { action.setError(t('devices.files.notText')) }
  }

  async function save() {
    if (!canWrite || !entry?.content_hash || !dirty || conflict) return
    const content = replacement ? await replacement.arrayBuffer() : draft && textBytes(draft).buffer
    if (!content || content.byteLength > WINDOW) {
      ask(null)
      action.setError(t('devices.files.tooBig'))
      return
    }
    const result = await api.PUT('/v1/devices/{device_id}/files/content', {
      params: { path: { device_id: deviceId }, query: { path, base_hash: entry.content_hash },
        header: { 'X-Mantle-Confirm': 'files.write' } },
      headers: { 'Content-Type': 'application/octet-stream' }, body: '', bodySerializer: () => content,
    })
    ask(null)
    if (errorCode(result.error) === 'version_conflict') {
      setConflict(true)
      return
    }
    responseData(result)
    saved()
  }

  return <Dialog.Root open onOpenChange={(open) => { if (!open) dismiss() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={styles.overlay} />
      <Dialog.Content className={styles.section + ' ' + styles.dialog + ' ' + ui.dialog}>
        <div className={styles.row}>
          <Dialog.Title>{t('devices.files.details')}</Dialog.Title>
          <button className={styles.button} disabled={action.busy} aria-label={t('workspace.cancel')} onClick={dismiss}><X size={16} /></button>
        </div>
        <Dialog.Description className={styles.meta}>{path}</Dialog.Description>
        <QueryStatus {...stat} />
        {entry && <>
          <div className={ui.digest}><strong>SHA-256</strong><code>{entry.content_hash}</code></div>
          {!draft && !replacement && !confirm && entry.kind === 'file' && <div className={styles.actions}>
            {entry.size <= WINDOW && <button className={styles.button} disabled={action.busy}
              onClick={() => void action.action(loadText)}>{t(canWrite ? 'devices.files.edit' : 'devices.files.read')}</button>}
            {canWrite && <label className={styles.field}>{t('devices.files.replace')}
              <input type="file" disabled={action.busy} onChange={(event) => {
                const file = event.target.files?.[0]
                if (!file) return
                if (file.size > WINDOW) {
                  action.setError(t('devices.files.tooBig'))
                  event.target.value = ''
                } else { replace(file); action.setError(null) }
              }} />
            </label>}
          </div>}
          {draft && <label className={styles.field}>{t('devices.files.text')}
            <textarea rows={10} readOnly={!canWrite || action.busy || !!confirm} spellCheck={false} value={draft.text}
              onChange={(event) => edit({ ...draft, text: event.target.value })} />
          </label>}
          {replacement && <p>{t('devices.files.chosen', { name: replacement.name })}</p>}
          {conflict && <p role="alert" className={styles.error}>{t('devices.files.conflict')}</p>}
          {canWrite && !confirm && dirty && !conflict && <button className={styles.primary} onClick={() => ask('save')}>{t('devices.files.save')}</button>}
          {confirm && (canWrite || confirm === 'close') && <div className={ui.confirm}>
            <strong>{t(confirm === 'save' ? 'devices.files.confirm' : 'devices.files.discard', { name: entry.name })}</strong>
            <div className={styles.actions}>
              <button className={styles.button} disabled={action.busy} onClick={() => ask(null)}>{t('workspace.cancel')}</button>
              <button className={styles.danger} disabled={action.busy} onClick={() => {
                if (confirm === 'close') close()
                else void action.action(save)
              }}>{t(confirm === 'save' ? 'devices.files.write' : 'devices.files.drop')}</button>
            </div>
          </div>}
        </>}
        <ActionError error={action.error} />
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
