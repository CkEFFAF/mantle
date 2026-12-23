import { gzipSync, gunzipSync, strFromU8, strToU8 } from 'fflate'
import { v7 as uuid } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { RecordRow } from '../../panels/contract'

const application = 'org.mantle.learning'
const keys = ['learn-surface-v1', 'learn-spaces-v1', 'learn-voice-v1', 'last', 'panel']
const limit = 2_000_000
export type State = Record<string, string>

export function check(value: unknown): State {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw Error('Invalid study data')
  for (const [key, raw] of Object.entries(value)) {
    if (!keys.includes(key) || typeof raw !== 'string') throw Error('Unexpected field')
    if (key === 'panel') {
      if (!/^(lib|vis|graph)\/(pre|attach|feyn|review|interview)$/.test(raw)) throw Error('Invalid panel')
    } else if (key === 'last') {
      if (!/^[a-z0-9-]{1,60}$/.test(raw)) throw Error('Invalid topic')
    } else {
      const data: unknown = JSON.parse(raw, (key, item) => {
        if (['__proto__','prototype','constructor'].includes(key)) throw Error('Invalid field')
        return item
      })
      if (!data || typeof data !== 'object' || Array.isArray(data)) throw Error('Invalid learning state')
    }
  }
  return value as State
}

export function encode(state: State) {
  const raw = strToU8(JSON.stringify(check(state)))
  if (raw.length > limit) throw Error('capacity')
  const packed = gzipSync(raw, { mtime: 0 })
  if (packed.length > 48000) throw Error('capacity')
  return { title: 'Mantle · 学习进度', application, revision: 1, bytes: raw.length, progress: btoa(String.fromCharCode(...packed)) }
}

export function decode(body: RecordRow['body']) {
  const { progress, bytes, revision } = body
  if (revision !== 1 || typeof progress !== 'string' || progress.length > 64000 ||
    typeof bytes !== 'number' || !Number.isSafeInteger(bytes) || bytes < 1 || bytes > limit) throw Error('Invalid size')
  const packed = Uint8Array.from(atob(progress), ch => ch.charCodeAt(0))
  const raw = gunzipSync(packed, { out: new Uint8Array(bytes) })
  if (raw.length !== bytes) throw Error('Invalid content')
  return check(JSON.parse(strFromU8(raw)))
}

export async function load(user: string, signal: AbortSignal) {
  const scope = 'user:' + user
  const page = responseData(await api.POST('/v1/records/query', { signal, body: {
    scope, descendants: false, types: ['item'], limit: 2, where: [{ path: ['application'], op: 'eq', value: application }],
  } }))
  if (page.items.length > 1) throw Error('Multiple workbooks')
  const row = page.items[0]
  if (!row) return { state: {} }
  if (row.type !== 'item' || row.scope_id !== scope || row.owner_id !== user || row.owner_kind !== 'user'
    || row.body.application !== application) throw Error('Unexpected workbook')
  return { state: decode(row.body), row }
}

// Serialize revisions. Never replay stale state over a newer version from another device.
export function writer(user: string, row?: Pick<RecordRow,'id' | 'version'>) {
  let current = row
  let attempt: { key: string; progress: string } | undefined
  return async (state: State) => {
    const body = encode(state)
    if (attempt?.progress !== body.progress) attempt = { key: uuid(), progress: body.progress }
    const headers = { 'Idempotency-Key': attempt.key }
    if (current) {
      current = responseData(await api.PATCH('/v1/records/{record_id}', {
        headers, params: { path: { record_id: current.id } }, body: { version: current.version, body },
      }))
    } else {
      const created = responseData(await api.POST('/v1/records', { headers, body: { scope: 'user:' + user, type: 'item', body } }))
      current = created
    }
    attempt = undefined
  }
}
