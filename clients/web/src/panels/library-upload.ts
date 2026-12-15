import { v7 as uuidv7 } from 'uuid'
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

type DeviceSource = {
  name: string
  size: number
  sha256: string
  read: (offset: number, length: number) => Promise<ArrayBuffer>
}

type Progress = (percent: number, cancel: () => Promise<void>) => void

export function uploadFromDevice(source: DeviceSource, user: string, signal: AbortSignal, progress: Progress) {
  return upload(source, 'user:' + user, null, null, signal, progress, source.sha256)
}

export function uploadFile(file: File, scope: string, parent: string | null, revision: LibraryItem | null,
    signal: AbortSignal, progress: Progress, expectedSha256?: string) {
  return upload(file, scope, parent, revision, signal, progress, expectedSha256)
}

// Persist a creation key before sending the first byte. Replace it with the upload ID
// only after a successful reply. No original filename or source path enters web storage.
async function upload(file: File | DeviceSource, scope: string, parent: string | null, revision: LibraryItem | null,
    signal: AbortSignal, progress: Progress, expectedSha256?: string) {
  const slot = JSON.stringify([scope, parent, revision?.id, revision?.version, file.name, file.size,
    ...(expectedSha256 ? [expectedSha256] : []), ...('read' in file ? ['device'] : [])])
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
  if (!session) {
    const pending = previous?.startsWith('begin:') ? previous.slice(6) : null
    const creation = isUuid(pending) ? pending : uuidv7()
    storage(key, 'begin:' + creation)
    const created = await api.POST('/v1/uploads', {
      signal, headers: { 'Idempotency-Key': creation }, body: {
        scope_id: scope, name: file.name, size: file.size, expected_sha256: expectedSha256,
        parent_id: parent, item_id: revision?.id, version: revision?.version,
      },
    })
    // A definite rejection may itself be cached by the server for 24 hours. Network
    // errors, server failures and ongoing requests must keep the original key.
    if (['quota_exceeded', 'validation_failed', 'already_exists', 'version_conflict'].includes(errorCode(created.error) ?? '')
      && storage(key) === 'begin:' + creation) storage(key, null)
    session = responseData(created)
  }
  // Device reads may be skipped only for a personal upload bound to the entire file digest.
  // Ordinary local files still need to be rehashed on every retry.
  if ('read' in file && (session.scope_id !== scope || session.parent_id !== null || session.item_id !== null
    || session.name !== file.name.normalize('NFC') || session.size !== file.size || session.expected_sha256 !== file.sha256
    || !/^[0-9a-f]{64}$/.test(file.sha256))) throw { error: { code: 'upload_changed' } }
  const { id: upload_id, part_size: size, received, completed_id } = session
  storage(key, upload_id)
  const cancel = async () => {
    if (!completed_id) {
      const result = await api.DELETE('/v1/uploads/{upload_id}', { params: { path: { upload_id } } })
      if (result.response.status !== 404) requireOk(result)
    }
    if (storage(key) === upload_id) storage(key, null)
  }
  progress(0, cancel)
  if (size !== 8 * 1024 * 1024) throw new Error('Unknown upload part size')
  for (let offset = 0; offset < file.size; offset += size) {
    signal.throwIfAborted()
    const number = offset / size + 1
    const length = Math.min(size, file.size - offset)
    const already = received[String(number)]
    if ('read' in file && already && /^[0-9a-f]{64}$/.test(already)) {
      progress(Math.floor((offset + length) / file.size * 100), cancel)
      continue
    }
    const chunk = 'read' in file ? await file.read(offset, length) : await file.slice(offset, offset + length).arrayBuffer()
    if (chunk.byteLength !== length) throw { error: { code: 'upload_changed' } }
    const digest = await partHash(chunk)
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
  signal.throwIfAborted()
  if (file.size === 0) progress(100, cancel)
  const saved = responseData(await api.POST('/v1/uploads/{upload_id}/complete', {
    signal, params: { path: { upload_id } }, body: { message: '' },
  }))
  if (storage(key) === upload_id) storage(key, null)
  return saved
}
