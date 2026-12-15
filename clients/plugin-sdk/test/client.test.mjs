import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { createClient, MantleError } from '@mantle/sdk'
import contract from '@mantle/sdk/openapi.json' with { type: 'json' }

const origin = 'https://mantle.example.test'
const token = 'mtl_pat_' + 'A'.repeat(8) + '_' + 'B'.repeat(52)
const id = '01937fc9-2900-7000-8000-000000000001'
const scope = 'user:' + id

function fixture(answer = { ok: true }) {
  const calls = []
  const client = createClient({ origin, token, fetch: async request => {
    calls.push(request)
    return Response.json(answer)
  } })
  return { calls, client }
}

test('the packaged schema exposes exactly the reviewed PAT operations', async () => {
  const { calls, client } = fixture()
  const exposed = Object.values(contract.paths).flatMap(group => Object.values(group))
  assert.equal(exposed.length, 20)
  assert.deepEqual(exposed.map(op => op.operationId).sort(), Object.keys(client).sort())
  assert.equal(contract.paths['/v1/tasks'].post, undefined)
  assert.equal(contract.paths['/v1/auth/session'], undefined)
  assert.equal(contract.paths['/v1/me'].patch, undefined)
  for (const op of exposed) {
    assert.deepEqual(op.security, [{ personalToken: [] }])
    assert.ok(op['x-mantle-grant'])
  }
  assert.equal(calls.length, 0)
})

test('authentication is explicit, with no cookies, redirects, token in URLs or client serialization', async () => {
  const { calls, client } = fixture({ user_id: id })
  assert.deepEqual(await client.me(), { user_id: id })
  assert.equal(JSON.stringify(client), '{}')
  const [request] = calls
  assert.equal(request.method, 'GET')
  assert.equal(request.url, origin + '/v1/me')
  assert.equal(request.credentials, 'omit')
  assert.equal(request.redirect, 'error')
  assert.equal(request.cache, 'no-store')
  assert.equal(request.headers.get('authorization'), 'Bearer ' + token)
  assert.equal(request.headers.get('cookie'), null)
  assert.equal(request.headers.get('idempotency-key'), null)
})

test('path IDs, Unicode, repeated filters, false and reserved characters survive serialization', async () => {
  const { calls, client } = fixture()
  const path = '/reports/结果 + #&?.md'
  await client.stat({ path: { device_id: id }, query: { path, hash: false } })
  const stat = new URL(calls[0].url)
  assert.equal(stat.pathname, '/v1/devices/' + id + '/files/stat')
  assert.equal(stat.searchParams.get('path'), path)
  assert.equal(stat.searchParams.get('hash'), 'false')
  await client.memories({ query: { scope, kind: ['result', 'todo'], cursor: null } })
  const query = new URL(calls[1].url).searchParams
  assert.deepEqual(query.getAll('kind'), ['result', 'todo'])
  assert.equal(query.get('scope'), scope)
  assert.equal(query.has('cursor'), false)
  const body = { scopes: [scope], query: 'project result' }
  await client.recall({ body })
  assert.equal(calls[2].method, 'POST')
  assert.deepEqual(await calls[2].json(), body)
  assert.equal(calls[2].headers.has('idempotency-key'), false)
})

test('only the two create operations require a caller supplied key, including on retries', async () => {
  const { calls, client } = fixture()
  const body = { scope, type: 'metric', body: { score: 2 } }
  for (const key of [undefined, '', 'two,keys', 'has spaces', 'x'.repeat(129)]) {
    await assert.rejects(client.createRecord({ body, idempotencyKey: key }), TypeError)
  }
  await assert.rejects(client.remember({ body: { scope, content: 'note' } }), TypeError)
  assert.equal(calls.length, 0)
  for (let n = 0; n < 2; n++) await client.createRecord({ body, idempotencyKey: 'case-1' })
  await client.remember({ body: { scope, content: 'note' }, idempotencyKey: 'case-2' })
  assert.deepEqual(calls.map(call => call.headers.get('idempotency-key')), ['case-1', 'case-1', 'case-2'])
  assert.deepEqual(await calls[0].json(), body)
  assert.equal(calls[2].url, origin + '/v1/memory')
})

test('invalid origins, token forms and request shapes are rejected before fetch', async () => {
  for (const url of ['bad', 'http://example.test', 'http://127.0.0.1.example.test', origin + '/path',
    origin + '?secret', origin + '#', 'https://name@mantle.example.test', 'file:///']) {
    assert.throws(() => createClient({ origin: url, token }), TypeError)
  }
  for (const value of ['', token + '\n', 'Bearer ' + token, token.replace('pat', 'agt')]) {
    assert.throws(() => createClient({ origin, token: value }), TypeError)
  }
  for (const url of ['http://127.0.0.1:8000', 'http://[::1]:8000/', origin + '/']) {
    assert.doesNotThrow(() => createClient({ origin: url, token }))
  }
  const { client, calls } = fixture()
  await assert.rejects(client.task({ path: { task_id: '../me' } }), TypeError)
  await assert.rejects(client.task({ path: { task_id: id + '?foo' } }), TypeError)
  await assert.rejects(client.devices({ query: { token } }), TypeError)
  await assert.rejects(client.files({ path: { device_id: id } }), TypeError)
  await assert.rejects(client.me({ query: { test: false } }), TypeError)
  await assert.rejects(client.recall({}), TypeError)
  assert.equal(calls.length, 0)
})

test('failed requests never forward server text, malformed payloads or transport exceptions', async () => {
  for (const [response, status, code] of [
    [Response.json({ error: { code: 'not_found', message: token } }, { status: 404 }), 404, 'not_found'],
    [Response.json({ error: { code: token } }, { status: 403 }), 403, 'http_error'],
    [new Response(token, { status: 503 }), 503, 'http_error'],
    [new Response(token), 200, 'invalid_response'],
    [null, 0, 'network_error'],
  ]) {
    let attempts = 0
    const client = createClient({ origin, token, fetch: async () => {
      attempts++
      if (!response) throw new Error(token)
      return response
    } })
    await assert.rejects(client.me(), error => error instanceof MantleError && error.code === code
      && error.status === status && !(String(error) + JSON.stringify(error)).includes(token))
    assert.equal(attempts, 1)
  }
})

test('device event IDs and continuation cursors round-trip without int64 precision loss', async () => {
  const wire = readFileSync(new URL(import.meta.resolve('@mantle/sdk/openapi.json')), 'utf8')
  assert.match(wire, /"maximum": 9223372036854775807/)
  const path = { device_id: id }
  for (const digits of ['9007199254740991', '9007199254740992', '9007199254740993', '9223372036854775807']) {
    let after = null
    const client = createClient({ origin, token, fetch: async request => {
      after = new URL(request.url).searchParams.get('after')
      return new Response('{"items":[{"id":' + digits + ',"provenance":{"id":1}}],"next_cursor":' + digits + '}')
    } })
    const events = await client.deviceEvents({ path })
    assert.equal(events.next_cursor, digits)
    assert.equal(events.items[0].id, digits)
    assert.equal(events.items[0].provenance.id, 1)
    await client.deviceEvents({ path, query: { after: events.next_cursor } })
    assert.equal(after, digits)
  }
  const { client, calls } = fixture({ items: [], next_cursor: null })
  for (const after of [Number.MAX_SAFE_INTEGER + 1, '9223372036854775808', '1.5', -1]) {
    await assert.rejects(client.deviceEvents({ path, query: { after } }), TypeError)
  }
  assert.equal(calls.length, 0)
  assert.equal((await client.deviceEvents({ path, query: { after: 0 } })).next_cursor, null)
})

test('abort signals are forwarded and preserved as cancellation', async () => {
  const controller = new AbortController()
  const client = createClient({ origin, token, fetch: async request => {
    controller.abort()
    request.signal.throwIfAborted()
  } })
  await assert.rejects(client.me({ signal: controller.signal }), { name: 'AbortError' })
})
