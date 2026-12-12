import { expect } from '@playwright/test'
import type { Page, WebSocketRoute } from '@playwright/test'
import * as decoding from 'lib0/decoding'
import * as encoding from 'lib0/encoding'
import * as Y from 'yjs'
import * as sync from 'y-protocols/sync'

export async function documentsFixture(page: Page, id: string, user: string, format: 'markdown' | 'richtext') {
  const doc = new Y.Doc()
  const scope = 'user:' + user
  const channel = 'document:' + id
  const item = { id, library_item_id: id, format, name: format === 'markdown' ? 'Fieldwork.md' : 'Findings.json',
    scope_id: scope, seq: 0, snapshot_seq: 0, snapshot_version_id: id, updated_at: new Date().toISOString() }
  let offline = false
  let expired = false
  let active: WebSocketRoute | undefined
  let created = false
  let snapshots = 0
  doc.on('update', () => { item.seq++ })
  await page.route('**/v1/documents**', (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'POST') {
      expect(req.headers()['x-csrf-token']).toBe('fixture-csrf')
      expect(req.headers()['idempotency-key']).toBeTruthy()
      if (url.pathname.endsWith('/snapshot')) {
        snapshots++
        item.snapshot_seq = item.seq
      } else {
        expect(req.postDataJSON()).toMatchObject({ format, scope_id: scope, name: 'Fieldwork' })
        created = true
      }
    } else if (url.pathname === '/v1/documents') {
      expect(url.searchParams.get('scope_id')).toBe(scope)
      return route.fulfill({ json: { items: created ? [item] : [], next_cursor: null } })
    }
    return route.fulfill({ json: item })
  })
  await page.routeWebSocket('**/v1/ws', (route) => {
    function emit(out: encoding.Encoder) {
      route.send(JSON.stringify({ type: 'document.sync', ch: channel, seq: item.seq,
        data: Buffer.from(encoding.toUint8Array(out)).toString('base64') }))
    }
    route.onMessage((data) => {
      const msg = JSON.parse(String(data)) as { op: string; channels: { name: string }[]; data: string; request: number }
      if (msg.op === 'subscribe') {
        for (const { name } of msg.channels) {
          if (offline && name === channel) { void route.close(); return }
          if (expired && name === channel) {
            expired = false
            route.send(JSON.stringify({ op: 'revoked', ch: name }))
            return
          }
          route.send(JSON.stringify({ op: 'subscribed', ch: name }))
          if (name === channel) {
            active = route
            const out = encoding.createEncoder()
            encoding.writeVarUint(out, 0)
            sync.writeSyncStep1(out, doc)
            emit(out)
          }
        }
      }
      if (msg.op !== 'document' || offline) return
      const reader = decoding.createDecoder(Buffer.from(msg.data, 'base64'))
      if (decoding.readVarUint(reader) !== 0) return
      const reply = encoding.createEncoder()
      encoding.writeVarUint(reply, 0)
      const step = sync.readSyncMessage(reader, reply, doc, route)
      if (step === sync.messageYjsSyncStep1) emit(reply)
      else route.send(JSON.stringify({ ch: channel, type: 'document.ack', seq: item.seq, request: msg.request }))
    })
  })
  return {
    text: () => doc.getText('body').toString(), xml: () => doc.getXmlFragment('body').toString(),
    saved: () => snapshots,
    async disconnect() { offline = true; await active?.close() },
    resume() { offline = false },
    expire() { expired = true; offline = false },
    append(text: string) { const body = doc.getText('body'); body.insert(body.length, text) },
    revoke() { active?.send(JSON.stringify({ op: 'revoked', ch: channel })) },
  }
}
