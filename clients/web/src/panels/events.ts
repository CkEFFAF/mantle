import type { EventFrame } from '../realtime/socket'
import type { PanelEvent, Subscribe } from './contract'
import { isUuid } from './contract'

/** One bus per authenticated workbench. Never forward raw frames or event bodies. */
export function createPanelEvents(user: string) {
  const listeners = new Map<string, Set<(event: PanelEvent) => void>>()
  function scoped(scope: string): Subscribe {
    return (filter, receive) => {
      const dispatch = (event: PanelEvent) => {
        if (!filter.types || filter.types.includes(event.type)) receive(event)
      }
      const bucket = listeners.get(scope) ?? new Set()
      bucket.add(dispatch)
      listeners.set(scope, bucket)
      return { unsubscribe() {
        bucket.delete(dispatch)
        if (!bucket.size && listeners.get(scope) === bucket) listeners.delete(scope)
      } }
    }
  }
  function publish(frame: EventFrame) {
    if (frame.channel !== 'user' || frame.ownerKind !== 'user' || frame.ownerId !== user || !frame.scopeId) return
    const id = frame.payload.record_id
    if (frame.type === 'ui.focus' && (!isUuid(id) || (frame.trust !== 'trusted' && frame.trust !== 'internal'))) return
    const clean = Object.freeze({ type: frame.type, recordId: isUuid(id) ? id : undefined })
    for (const listener of listeners.get(frame.scopeId) ?? []) listener(clean)
  }
  return { scoped, publish }
}

export type PanelEvents = ReturnType<typeof createPanelEvents>
