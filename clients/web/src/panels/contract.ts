/** Trusted, built-in panels only. No runtime module or URL registration. */
import type { LucideIcon } from 'lucide-react'
import type { ComponentType } from 'react'
import type { components } from '../api/schema'
import type { Bot, Conversation } from '../features/workbench/queries'

const panelSizes = ['glance', 'docked', 'full'] as const
const permissions = ['records.read', 'notes.write', 'devices.read', 'files', 'library.read', 'library.write', 'events',
  'session', 'pin', 'open', 'memory.read'] as const
export type PanelSize = typeof panelSizes[number]
export type Capability = typeof permissions[number]
export type ScopeRef = Readonly<{ id: string; kind: 'user' | 'project' | 'agent'; agent?: string }>
export type PanelParams = Readonly<{ id?: string }>
export type ParamSchema = 'none' | 'uuid' | 'optional-uuid'
export type RecordRow = components['schemas']['RecordReply']
export type OwnedDevice = components['schemas']['DeviceReply']
export type Pin = components['schemas']['PinReply']
export type PinTarget = Readonly<{ kind: 'record' | 'memory'; id: string }>
export type PanelEvent = Readonly<{ type: string; recordId?: string }>
export type EventFilter = Readonly<{ types?: readonly string[] }>
export type Subscription = { unsubscribe: () => void }
export type Subscribe = (filter: EventFilter, receive: (event: PanelEvent) => void) => Subscription

export interface PanelApi {
  records(query: { type?: string; text?: string; cursor?: string }, signal?: AbortSignal): Promise<components['schemas']['RecordPage']>
  schemas(signal?: AbortSignal): Promise<string[]>
  record(id: string, signal?: AbortSignal): Promise<RecordRow>
  saveNote(text: string, key: string, current?: RecordRow): Promise<RecordRow>
  devices(cursor?: string, signal?: AbortSignal): Promise<{ items: OwnedDevice[]; next_cursor?: string | null }>
  pins(signal?: AbortSignal): Promise<Pin[]>
}

export const theme = Object.freeze({
  canvas: 'var(--canvas)', surface: 'var(--surface)', text: 'var(--ink)', muted: 'var(--muted)',
  border: 'var(--border)', primary: 'var(--primary)', font: 'var(--body-font)',
})

export interface PanelContext {
  readonly capabilities: readonly Capability[]
  readonly scope: ScopeRef
  readonly size: PanelSize
  readonly params: PanelParams
  readonly locale: string
  readonly theme: typeof theme
  readonly api: PanelApi
  readonly events: Subscribe
  openSession(options: { agent?: string; prompt?: string; pins?: readonly PinTarget[] }): Promise<void>
  pin(target: PinTarget): Promise<boolean>
  unpin(target: PinTarget): Promise<boolean>
  confirm(request: { title: string; description: string }): Promise<boolean>
  openPanel(key: string): void
}

export interface PanelModule {
  id: string
  mount(el: HTMLElement, context: PanelContext): () => void
}

export type WorkspaceData = {
  studio?: boolean
  space?: 'research' | 'daily' | 'learning' | 'home'
  scope?: string
  name: string
  bot?: Bot
  bots: Bot[]
  chats: Conversation[]
  memory: boolean
  pending?: ReadonlySet<string>
  targets?: ReadonlyMap<string, RecordRow | OwnedDevice>
}

export type PanelProps = { panel: PanelContext; workspace: WorkspaceData }

export interface PanelDefinition {
  readonly id: string
  readonly title: string
  readonly icon: LucideIcon
  readonly component: ComponentType<PanelProps>
  readonly params: ParamSchema
  readonly capabilities: readonly Capability[]
  readonly sizes: readonly PanelSize[]
  readonly quick?: boolean
  readonly feature?: 'memory'
}

export const isUuid = (value: unknown): value is string =>
  typeof value === 'string' && value.length === 36 && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(value)

export function createRegistry(definitions: readonly PanelDefinition[]) {
  const entries = new Map<string, PanelDefinition>()
  for (const definition of definitions) {
    const { id, sizes, capabilities, params } = definition
    if (!/^[a-z][a-z0-9-]{0,31}$/.test(id) || (params !== 'none' && id.length + 37 > 46)) throw new Error('Invalid panel identifier')
    if (entries.has(id) || !definition.title.trim() || !definition.icon || !definition.component
      || !['none', 'uuid', 'optional-uuid'].includes(params) || !sizes.length
      || !sizes.every((size) => panelSizes.includes(size)) || !capabilities.every((cap) => permissions.includes(cap))
      || new Set(sizes).size !== sizes.length || new Set(capabilities).size !== capabilities.length) {
      throw new Error('Invalid or duplicate panel definition')
    }
    entries.set(id, Object.freeze({ ...definition, sizes: Object.freeze([...sizes]), capabilities: Object.freeze([...capabilities]) }))
  }
  function resolve(key: string) {
    if (key.length > 46) return
    const [id, value, extra] = key.split(':')
    const definition = id && entries.get(id)
    if (!definition || extra !== undefined) return
    if (value === undefined ? definition.params === 'uuid' : definition.params === 'none' || !isUuid(value)) return
    return { definition, params: Object.freeze(value === undefined ? {} : { id: value }) as PanelParams }
  }
  return Object.freeze({ resolve, entries: Object.freeze([...entries.values()]) })
}
