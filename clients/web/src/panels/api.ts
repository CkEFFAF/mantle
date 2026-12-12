import { api } from '../api/client'
import { requireOk, responseData } from '../api/result'
import { m2Key } from '../features/workbench/queries'
import { isUuid } from './contract'
import type { Capability, OwnedDevice, PanelApi, PanelDefinition, PinTarget, RecordRow, ScopeRef } from './contract'

export const panelKey = (user: string, scope: string) => [...m2Key(user), 'panel-data', scope] as const

export function scopeFor(user: string, scope?: string, agent?: string): ScopeRef {
  return Object.freeze({
    id: scope ?? 'user:' + user,
    kind: agent ? 'agent' : scope ? 'project' : 'user',
    agent,
  })
}

function unavailable(): never {
  throw { error: { code: 'not_found' } }
}

export function authorize(definition: Pick<PanelDefinition, 'capabilities'>, capability: Capability) {
  if (!definition.capabilities.includes(capability)) throw { error: { code: 'forbidden' } }
}

function checkOwner(user: string, scope: string, row: Pick<RecordRow, 'owner_kind' | 'owner_id' | 'scope_id'>) {
  if (row.owner_kind !== 'user' || row.owner_id !== user || row.scope_id !== scope) unavailable()
}

export async function readRecord(user: string, scope: string, id: string, signal?: AbortSignal): Promise<RecordRow> {
  if (!isUuid(id)) unavailable()
  const row = responseData(await api.GET('/v1/records/{record_id}', {
    params: { path: { record_id: id } }, signal,
  }))
  checkOwner(user, scope, row)
  return row.id === id ? row : unavailable()
}

export async function readDevice(id: string, signal?: AbortSignal): Promise<OwnedDevice> {
  if (!isUuid(id)) unavailable()
  const device = responseData(await api.GET('/v1/devices/{device_id}', {
    params: { path: { device_id: id } }, signal,
  }))
  return device.id === id && 'revoked_at' in device && device.revoked_at === null ? device : unavailable()
}

export function scopedApi(user: string, scope: string, definition: PanelDefinition): PanelApi {
  const notesOnly = definition.id === 'documents'
  const client: PanelApi = {
    async records({ type, text, cursor }, signal) {
      authorize(definition, 'records.read')
      const kind = notesOnly ? 'note' : type
      const page = responseData(await api.POST('/v1/records/query', {
        body: { scope, descendants: false, types: kind ? [kind] : [],
          text: text?.trim() || undefined, cursor, limit: 30, where: [] },
        signal,
      }))
      for (const row of page.items) {
        checkOwner(user, scope, row)
        if (kind && row.type !== kind) unavailable()
      }
      return page
    },
    async schemas(signal) {
      authorize(definition, 'records.read')
      if (notesOnly) return ['note']
      return Object.keys(responseData(await api.GET('/v1/record-schemas', { signal }))).sort()
    },
    async record(id, signal) {
      authorize(definition, 'records.read')
      const row = await readRecord(user, scope, id, signal)
      if (notesOnly && row.type !== 'note') unavailable()
      return row
    },
    async saveNote(text, key, current) {
      authorize(definition, 'notes.write')
      const headers = { 'Idempotency-Key': key }
      if (current) {
        checkOwner(user, scope, current)
        const existing = await client.record(current.id)
        if (existing.type !== 'note') unavailable()
        if (existing.version !== current.version) throw { error: { code: 'version_conflict' } }
        return responseData(await api.PATCH('/v1/records/{record_id}', {
          params: { path: { record_id: current.id } }, headers,
          body: { version: current.version, body: { ...existing.body, text } },
        }))
      }
      const created = responseData(await api.POST('/v1/records', { headers, body: { scope, type: 'note', body: { text } } }))
      // Idempotent replays may redact body fields. Resolve the stored revision by ID.
      return client.record(created.id)
    },
    async devices(cursor, signal) {
      authorize(definition, 'devices.read')
      const page = responseData(await api.GET('/v1/devices', { params: { query: { cursor, limit: 50 } }, signal }))
      return { items: page.items.filter((row): row is OwnedDevice => 'revoked_at' in row && row.revoked_at === null),
        next_cursor: page.next_cursor }
    },
    async pins(signal) {
      authorize(definition, 'pin')
      return responseData(await api.GET('/v1/pins', { params: { query: { scope } }, signal }))
    },
  }
  return Object.freeze(client)
}

export async function setPin(user: string, scope: string, definition: PanelDefinition, target: PinTarget, enabled: boolean) {
  authorize(definition, 'pin')
  const client = scopedApi(user, scope, definition)
  if (!isUuid(target.id)) unavailable()
  if (target.kind === 'record') {
    await client.record(target.id)
  } else if (target.kind === 'memory') {
    authorize(definition, 'memory.read')
    const row = responseData(await api.GET('/v1/memory/{memory_id}', { params: { path: { memory_id: target.id } } }))
    checkOwner(user, scope, row)
    if (row.id !== target.id || row.status !== 'active') unavailable()
  } else unavailable()
  const match = (await client.pins()).find(({ ref }) => ref.kind === target.kind && ref.target === target.id)
  if (enabled && !match) {
    const ref = responseData(await api.POST('/v1/refs', { body: { scope, kind: target.kind, target: target.id } }))
    requireOk(await api.PUT('/v1/pins', { body: { scope, ref_id: ref.id, position: 0 } }))
  } else if (!enabled && match) {
    requireOk(await api.DELETE('/v1/pins', { params: { query: { scope, ref_id: match.ref.id } } }))
  }
}
