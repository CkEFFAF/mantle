import { describe, expect, it } from 'vitest'
import { check, decode, encode } from './storage'
import { lastSurface, rememberSurface } from '../surfaces/preference'

describe('personal learning record', () => {
  it('round-trips text and links with stable retries and preserves the last panel', () => {
    const state = { last: 's7', panel: 'graph/attach', 'learn-spaces-v1': JSON.stringify({
      spaces: { s7: { name: '深度学习 👋', notes: ['[[神经网络]]'] } },
    }) }
    const body = encode(state)
    expect(encode(state)).toEqual(body)
    expect(decode(body)).toEqual(state)
    expect(() => decode({ ...body, bytes: body.bytes + 1 })).toThrow()
    expect(() => decode({ ...body, revision: 2 })).toThrow()
  })
  it('rejects unrelated data, corrupt books and overlong snapshots', () => {
    expect(() => check({ other: 'ignored' })).toThrow()
    expect(() => check({ panel: 'graph/bogus' })).toThrow()
    expect(() => check({ last: '../file' })).toThrow()
    expect(() => check({ 'learn-surface-v1': '{"__proto__":{}}' })).toThrow()
    expect(() => decode({ revision: 1, bytes: 20_000_000, progress: 'AAAA' })).toThrow()
    expect(() => encode({ 'learn-spaces-v1': JSON.stringify({ text: '本'.repeat(700000) }) })).toThrow('capacity')
  })
})

describe('work surface selection', () => {
  it('keeps user preferences separate and drops a revoked project', () => {
    const project = { id: 'user:ada/project:vision' }
    rememberSurface('ada', 'research', project.id)
    expect(lastSurface('ada', [project])).toEqual({ space: 'research', scope: project.id })
    expect(lastSurface('ada', []).scope).toBeUndefined()
    expect(lastSurface('another', [project])).toEqual({})
    rememberSurface('ada', 'daily')
    expect(lastSurface('ada', [project])).toEqual({ space: 'daily' })
    rememberSurface('ada')
    expect(lastSurface('ada', [project])).toEqual({})
  })
})
