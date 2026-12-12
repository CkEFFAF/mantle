import { render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { group, isTree } from '../features/layouts/tree'
import type { EventFrame } from '../realtime/socket'
import { authorize, scopedApi, scopeFor, setPin } from './api'
import { createPanelEvents } from './events'
import { createRegistry, moduleComponent, theme } from './index'
import type { PanelContext, PanelDefinition, PanelEvent, PanelModule } from './index'
import { fixedPanels, panelRegistry, quickPanels } from './registry'

const id = '01937fc9-2900-7000-8000-0000000000ab'
const scope = 'user:' + id
const workspace = { name: 'Test', bots: [], chats: [], memory: false }
const frame: EventFrame = {
  type: 'ui.focus', channel: 'user', cursor: '1', ownerKind: 'user', ownerId: id,
  scopeId: scope, payload: { record_id: id, text: 'Never forward this' }, trust: 'internal',
}

function definition(key: string) {
  const match = panelRegistry.resolve(key)
  if (!match) throw new Error('Missing panel')
  return match.definition
}

describe('first-party panel SDK', () => {
  it('round trips compatible layouts and only accepts declared arguments', () => {
    expect(fixedPanels).toEqual(['overview', 'tasks', 'experiments', 'memory', 'devices', 'library', 'files', 'documents', 'records', 'usage'])
    expect(quickPanels).toEqual(fixedPanels)
    for (const name of ['chat', 'files', 'documents', 'records']) {
      const key = name + ':' + id
      expect(panelRegistry.resolve(key)?.params).toEqual({ id })
      expect(isTree(group('overview', key))).toBe(true)
    }
    for (const key of ['chat', 'devices:' + id, 'documents:', 'documents:' + id + ':', 'records:../bad', 'records:' + id.toUpperCase(),
      'files:' + id + '\n', 'files:/home', 'files:' + id + '?url=other', 'https://other.invalid', 'constructor', '__proto__']) {
      expect(panelRegistry.resolve(key)).toBeUndefined()
      expect(isTree(group('overview', key))).toBe(false)
    }
  })

  it('freezes declarations, refuses duplicates, unknown permissions and malformed identifiers', () => {
    const panel = definition('documents')
    expect(Object.isFrozen(panel)).toBe(true)
    expect(Object.isFrozen(panel.capabilities)).toBe(true)
    expect(() => createRegistry([panel, panel])).toThrow()
    for (const overrides of [
      { id: 'remote:path' }, { id: 'a'.repeat(10) }, { sizes: [] }, { params: 'url' }, { sizes: ['huge'] },
      { capabilities: ['open', 'open'] }, { capabilities: ['unknown'] }, { title: ' ' },
    ]) {
      expect(() => createRegistry([{ ...panel, ...overrides } as PanelDefinition])).toThrow()
    }
  })

  it('rejects undeclared operations before any request and binds scopes explicitly', async () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    try {
      expect(scopeFor(id)).toMatchObject({ id: scope, kind: 'user' })
      expect(scopeFor(id, scope + '/project:x').kind).toBe('project')
      expect(scopeFor(id, scope + '/agent:x', id)).toMatchObject({ kind: 'agent', agent: id })
      const table = definition('records')
      expect(() => authorize(table, 'files')).toThrow()
      expect(() => authorize(definition('files'), 'files')).not.toThrow()
      const client = scopedApi(id, scope, table)
      const denied = { error: { code: 'forbidden' } }
      await expect(client.saveNote('test', id)).rejects.toEqual(denied)
      await expect(client.devices()).rejects.toEqual(denied)
      await expect(setPin(id, scope, table, { kind: 'memory', id }, true)).rejects.toEqual(denied)
      await expect(scopedApi(id, scope, definition('files')).records({})).rejects.toEqual(denied)
      await expect(client.record('invalid')).rejects.toEqual({ error: { code: 'not_found' } })
      expect(fetch).not.toHaveBeenCalled()
    } finally { vi.unstubAllGlobals() }
  })

  it('drops unrelated scopes, bad focus events and private fields, and removes only the requested subscription', () => {
    const bus = createPanelEvents(id)
    const receive = vi.fn()
    const changes = vi.fn()
    const sub = bus.scoped(scope)({ types: ['ui.focus'] }, receive)
    const other = bus.scoped(scope)({ types: ['record.updated'] }, changes)
    for (const diff of [{ channel: 'group' }, { ownerKind: 'group' }, { ownerId: 'other' }, { scopeId: scope + '/project:x' },
      { trust: 'untrusted' }, { trust: undefined }, { payload: { record_id: 'bad' } }]) {
      bus.publish({ ...frame, ...diff })
    }
    expect(receive).not.toHaveBeenCalled()
    bus.publish(frame)
    expect(receive).toHaveBeenCalledWith({ type: 'ui.focus', recordId: id })
    sub.unsubscribe()
    bus.publish(frame)
    bus.publish({ ...frame, type: 'record.updated' })
    expect(receive).toHaveBeenCalledTimes(1)
    expect(changes).toHaveBeenCalledTimes(1)
    other.unsubscribe()
    bus.publish({ ...frame, type: 'record.updated' })
    expect(changes).toHaveBeenCalledTimes(1)
  })

  it('mounts imperative modules and releases outstanding subscriptions on scope change and unmount', () => {
    const bus = createPanelEvents(id)
    const received: PanelEvent[] = []
    const release = vi.fn()
    const module: PanelModule = {
      id: 'sample',
      mount(node, panel) {
        node.textContent = panel.scope.id
        panel.events({}, (event) => received.push(event))
        return release
      },
    }
    function context(scope: string): PanelContext {
      return {
        capabilities: definition('records').capabilities,
        scope: scopeFor(id, scope), events: bus.scoped(scope), size: 'docked', params: {}, locale: 'en', theme,
        api: scopedApi(id, scope, definition('records')), confirm: vi.fn(), openPanel: vi.fn(),
        pin: vi.fn(), unpin: vi.fn(), openSession: vi.fn(),
      }
    }
    const TestPanel = moduleComponent(module)
    const rendered = render(<TestPanel workspace={workspace} panel={context(scope)} />)
    expect(rendered.container.textContent).toBe(scope)
    bus.publish(frame)
    const project = scope + '/project:sandbox'
    rendered.rerender(<TestPanel workspace={workspace} panel={context(project)} />)
    expect(rendered.container.textContent).toBe(project)
    bus.publish(frame)
    bus.publish({ ...frame, scopeId: project })
    rendered.unmount()
    bus.publish({ ...frame, scopeId: project })
    expect(received).toHaveLength(2)
    expect(release).toHaveBeenCalledTimes(2)
  })
})
