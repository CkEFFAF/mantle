/** Local SDK for compiled-in panels. Third-party packages are not loaded by this entry point. */
export type {
  Capability, EventFilter, PanelApi, PanelContext, PanelDefinition, PanelEvent, PanelModule, PanelParams,
  PanelProps, PanelSize, PinTarget, RecordRow, ScopeRef, Subscription,
} from './contract'
export { createRegistry, theme } from './contract'
export { moduleComponent, usePanel, usePanelEvents, usePanelParams, useRecords } from './sdk'
