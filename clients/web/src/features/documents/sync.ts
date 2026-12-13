import * as decoding from 'lib0/decoding'
import * as encoding from 'lib0/encoding'
import { IndexeddbPersistence } from 'y-indexeddb'
import { Awareness, applyAwarenessUpdate, encodeAwarenessUpdate } from 'y-protocols/awareness'
import * as sync from 'y-protocols/sync'
import * as Y from 'yjs'

import { presenceQueue, readPresence } from '../../realtime/presence'
export type Phase = 'connecting' | 'offline' | 'live' | 'saving' | 'revoked' | 'limit' | 'failed'
export type Progress = { phase: Phase; peers: number; editing?: number; ready: boolean; cached: boolean; seq: number }

export const storageKey = (user: string, id: string) => 'mantle:document:v1:' + user + ':' + id
export function pack(bytes: Uint8Array) {
  let binary = ''
  for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192))
  return btoa(binary)
}
export function unpack(encoded: string) {
  return Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0))
}

function packet(kind = 0) {
  const result = encoding.createEncoder()
  encoding.writeVarUint(result, kind)
  return result
}

export function collaborate(user: string, id: string, doc: Y.Doc, progress: (s: Progress) => void) {
  const ch = 'document:' + id
  const url = new URL('/v1/ws', location.href)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  const presence = new Awareness(doc)
  presence.setLocalState({ active: true })
  const remote = {}
  let socket: WebSocket | undefined
  let storage: IndexeddbPersistence | undefined
  let retry: number | undefined
  let heartbeat: number | undefined
  let attempts = 0
  let closed = false
  let stopped = false
  let ready = false
  let subscribed = false
  let received = false
  let seq = 0
  let sent = 0
  let confirmed = 0
  let lastReply = 0
  let waiting = 0
  let phase: Phase = 'connecting'
  let editing = 0
  let lastEdit = 0
  const queue = presenceQueue((frame) => {
    if (subscribed && socket?.readyState === WebSocket.OPEN) socket.send(frame)
  })
  function sendPresence() {
    if (subscribed && socket?.readyState === WebSocket.OPEN) {
      queue.update(ch, Date.now() - lastEdit < 12000 ? 'editing' : 'reading')
    }
  }
  function edited(_: Uint8Array, origin: unknown) {
    if (origin === remote || !received) return
    const last = lastEdit
    lastEdit = Date.now()
    if (lastEdit - last > 1000) sendPresence()
  }
  doc.on('update', edited)

  function notify(next = phase) {
    if (closed) return
    phase = next
    progress({ phase, editing: phase === 'live' || phase === 'saving' ? editing : 0, peers: presence.getStates().size, ready, cached: storage?.synced === true, seq })
  }
  function stop(reason: Phase) {
    stopped = true
    queue.clear()
    socket?.close()
    window.clearInterval(heartbeat)
    window.clearTimeout(retry)
    // Expired sessions and a trashed item can both regain access. Unsent edits
    // stay in the owner's partition, behind the next authenticated metadata read.
    if (reason === 'revoked') ready = false
    notify(reason)
  }
  function send(out: encoding.Encoder, tracked = false) {
    if (closed || stopped || !subscribed || socket?.readyState !== WebSocket.OPEN) return
    const bytes = encoding.toUint8Array(out)
    if (bytes.length > 384 * 1024 + 8) { stop('limit'); return }
    if (tracked && sent === confirmed) waiting = Date.now()
    const request = tracked ? ++sent : 0
    socket.send(JSON.stringify({ op: 'document', ch, request, data: pack(bytes) }))
    if (tracked) notify('saving')
  }
  function localPresence(_: unknown, origin: unknown) {
    if (origin === 'local') announce()
  }
  function announce() {
    const out = packet(1)
    encoding.writeVarUint8Array(out, encodeAwarenessUpdate(presence, [doc.clientID]))
    send(out)
  }
  function pull() {
    const out = packet()
    sync.writeSyncStep1(out, doc)
    send(out)
  }
  function local(update: Uint8Array, origin: unknown) {
    if (origin === remote || origin === storage || stopped || closed) return
    if (!subscribed || socket?.readyState !== WebSocket.OPEN) { notify('offline'); return }
    const out = packet()
    sync.writeUpdate(out, update)
    send(out, true)
  }
  function status() {
    if (received && confirmed > 0) notify(confirmed === sent ? 'live' : 'saving')
  }
  function incoming(data: string) {
    const message = JSON.parse(data) as { ch?: string; op?: string; type?: string; code?: string; data?: string; request?: number; seq?: number }
    if (message.ch !== ch) {
      if (message.op === 'error') stop('failed')
      return
    }
    if (message.type === 'presence') {
      const here = readPresence(message as { users?: unknown; bots?: unknown })
      editing = here?.users.filter((peer) => !peer.self && peer.activity === 'editing').length ?? 0
      notify()
      return
    }
    if (message.op === 'subscribed') {
      subscribed = true
      sendPresence()
      pull()
      announce()
      return
    }
    if (message.op === 'resync' || message.code === 'rate_limited') { socket?.close(); return }
    if (message.op === 'revoked' || message.code === 'not_found') { stop('revoked'); return }
    if (message.op === 'error') { stop(message.code === 'quota_exceeded' ? 'limit' : 'failed'); return }
    if (message.type === 'document.ack' && message.request && message.request <= sent) {
      confirmed = Math.max(confirmed, message.request)
      waiting = Date.now()
      seq = Math.max(seq, message.seq ?? 0)
      status()
      return
    }
    if (message.type !== 'document.sync' || !message.data) return
    const reader = decoding.createDecoder(unpack(message.data))
    const kind = decoding.readVarUint(reader)
    if (kind === 1) {
      const old = presence.getStates().size
      applyAwarenessUpdate(presence, decoding.readVarUint8Array(reader), remote)
      if (presence.getStates().size > old) announce()
      notify()
      return
    }
    if (kind !== 0) return
    seq = Math.max(seq, message.seq ?? 0)
    const out = packet()
    const step = sync.readSyncMessage(reader, out, doc, remote, () => { throw new Error('Invalid update') })
    if (step === sync.messageYjsSyncStep1) send(out, true)
    if (step === sync.messageYjsSyncStep2) {
      ready = received = true
      attempts = 0
      lastReply = Date.now()
    }
    notify()
    status()
  }
  function connect() {
    if (closed || stopped) return
    window.clearTimeout(retry)
    sent = confirmed = 0
    received = subscribed = false
    const channel = new WebSocket(url)
    socket = channel
    channel.onopen = () => {
      if (channel !== socket || closed || stopped) return
      channel.send(JSON.stringify({ op: 'subscribe', channels: [{ name: ch }] }))
      lastReply = Date.now()
      heartbeat = window.setInterval(() => {
        if (Date.now() - lastReply > 35000 || !subscribed || (sent !== confirmed && Date.now() - waiting > 15000)) channel.close()
        else { pull(); sendPresence() }
      }, 15000)
    }
    channel.onmessage = (event) => {
      if (channel !== socket || closed || stopped || typeof event.data !== 'string') return
      try { incoming(event.data) } catch { stop('failed') }
    }
    channel.onclose = (event) => {
      if (channel !== socket || closed || stopped) return
      window.clearInterval(heartbeat)
      subscribed = false
      queue.clear()
      if (event.code === 4401) { stop('revoked'); return }
      notify('offline')
      retry = window.setTimeout(connect, Math.min(15000, 500 * 2 ** attempts++))
    }
  }
  const onPresence = () => notify()
  async function start() {
    try {
      storage = new IndexeddbPersistence(storageKey(user, id), doc)
      await storage._db
      await storage.whenSynced
    } catch { storage = undefined }
    if (closed) return
    ready = doc.share.size > 0
    notify()
    doc.on('update', local)
    presence.on('update', localPresence)
    presence.on('change', onPresence)
    connect()
  }
  void start()
  window.addEventListener('mantle:document:' + id, pull)
  return () => {
    window.removeEventListener('mantle:document:' + id, pull)
    doc.off('update', local)
    presence.off('change', onPresence)
    presence.setLocalState(null)
    presence.off('update', localPresence)
    closed = true
    queue.clear()
    doc.off('update', edited)
    window.clearTimeout(retry)
    window.clearInterval(heartbeat)
    socket?.close()
    presence.destroy()
    doc.destroy()
  }
}
