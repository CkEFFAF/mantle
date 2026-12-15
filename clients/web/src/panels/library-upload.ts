import { api } from '../api/client'
import { isUuid } from './contract'
import { errorCode } from '../api/errors'
import { requireOk, responseData } from '../api/result'
import type { components } from '../api/schema'

export type LibraryItem = components['schemas']['LibraryReply']
type Session = components['schemas']['LibraryUploadReply']

export async function partHash(bytes: ArrayBuffer) {
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(digest), (v) => v.toString(16).padStart(2, '0')).join('')
}

function storage(key: string, value?: string | null) {
  try {
    if (value === null) sessionStorage.removeItem(key)
    else if (value !== undefined) sessionStorage.setItem(key, value)
    return sessionStorage.getItem(key)
  } catch { return null }
}

// The session ID survives reloads in this tab. Local bytes and filenames never enter web storage.
export async function uploadFile(file: File, scope: string, parent: string | null, revision: LibraryItem | null,
    signal: AbortSignal, progress: (percent: number, cancel: () => Promise<void>) => void, expectedSha256?: string) {
  const slot = JSON.stringify([scope, parent, revision?.id, revision?.version, file.name, file.size, ...(expectedSha256 ? [expectedSha256] : [])])
  const key = 'mantle:upload:' + await partHash(new TextEncoder().encode(slot).buffer)
  const previous = storage(key)
  let session: Session | undefined
  if (isUuid(previous)) {
    const result = await api.GET('/v1/uploads/{upload_id}', { signal, params: { path: { upload_id: previous } } })
    if (result.data) {
      const row = result.data
      if (row.scope_id === scope && row.parent_id === parent && row.item_id === (revision?.id ?? null)
        && (!expectedSha256 || row.expected_sha256 === expectedSha256)
        && row.size === file.size && row.name === (revision?.name ?? file.name.normalize('NFC'))) session = row
    } else if (errorCode(result.error) !== 'not_found') throw result.error
  }
  session ??= responseData(await api.POST('/v1/uploads', { signal, body: {
    scope_id: scope, name: file.name, size: file.size, expected_sha256: expectedSha256, parent_id: parent, item_id: revision?.id, version: revision?.version,
  } }))
  // A completed session may have lost its final HTTP reply. Recheck all part hashes
  // before retrying the idempotent completion, including after a page reload.
  const { id: upload_id, part_size: size, received, completed_id } = session
  storage(key, upload_id)
  const cancel = async () => {
    if (!completed_id) {
      const result = await api.DELETE('/v1/uploads/{upload_id}', { params: { path: { upload_id } } })
      if (result.response.status !== 404) requireOk(result)
    }
    storage(key, null)
  }
  progress(0, cancel)
  if (size !== 8 * 1024 * 1024) throw new Error('Unknown upload part size')
  for (let offset = 0; offset < file.size; offset += size) {
    signal.throwIfAborted()
    const number = offset / size + 1
    const chunk = await file.slice(offset, offset + size).arrayBuffer()
    const digest = await partHash(chunk)
    const already = received[String(number)]
    if (already && already !== digest) throw { error: { code: 'upload_changed' } }
    if (!already) {
      const result = responseData(await api.PUT('/v1/uploads/{upload_id}/parts/{number}', {
        signal, params: { path: { upload_id, number }, header: { 'X-Part-SHA256': digest } },
        headers: { 'Content-Type': 'application/octet-stream' },
        body: '', bodySerializer: () => chunk,
      }))
      if (result.sha256 !== digest) throw { error: { code: 'upload_changed' } }
    }
    progress(Math.floor((offset + chunk.byteLength) / file.size * 100), cancel)
  }
  const saved = responseData(await api.POST('/v1/uploads/{upload_id}/complete', {
    signal, params: { path: { upload_id } }, body: { message: '' },
  }))
  storage(key, null)
  return saved
}
