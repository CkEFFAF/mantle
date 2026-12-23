import * as Dialog from '@radix-ui/react-dialog'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { Component, Suspense, lazy, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useViewer } from '../features/auth/viewer'
import { useWorkbench } from '../features/workbench/layout'
import shared from '../ui/workspace.module.css'
import styles from '../features/layouts/layouts.module.css'
import { authorize, panelKey, scopedApi, scopeFor, setPin } from './api'
import { theme } from './contract'
import type { PanelContext, PanelDefinition, PanelParams, PanelSize, PinTarget, WorkspaceData } from './contract'
import { panelRegistry } from './registry'
import { ActivePanel } from './sdk'
import { Loading } from '../ui/workspace'

import { variant } from '../features/surfaces/desk'

const SurfaceView = lazy(() => import('../features/surfaces/views'))

type Question = Parameters<PanelContext['confirm']>[0]

function useConfirmation() {
  const { t } = useTranslation()
  const pending = useRef<((result: boolean) => void) | null>(null)
  const [question, ask] = useState<Question | null>(null)
  useEffect(() => () => { pending.current?.(false); pending.current = null }, [])
  const confirm = useCallback((value: Question) => new Promise<boolean>((resolve) => {
    if (pending.current) { resolve(false); return }
    pending.current = resolve
    ask(value)
  }), [])
  function finish(result: boolean) {
    pending.current?.(result)
    pending.current = null
    ask(null)
  }
  const dialog = question && <Dialog.Root open onOpenChange={(show) => { if (!show) finish(false) }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={shared.dialog + ' ' + shared.section}>
        <Dialog.Title>{question.title}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{question.description}</Dialog.Description>
        <div className={shared.actions}>
          <button className={shared.button} onClick={() => finish(false)}>{t('m2.cancel')}</button>
          <button className={shared.primary} onClick={() => finish(true)}>{t('panels.confirm')}</button>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
  return { dialog, confirm }
}

class Boundary extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? this.props.fallback : this.props.children }
}

function supportedSize(sizes: readonly PanelSize[], width: number | null): PanelSize {
  const preferred = width === null || width > 600 ? 'full' : width < 360 ? 'glance' : 'docked'
  return sizes.includes(preferred) ? preferred : sizes.includes('docked') ? 'docked' : sizes[0] ?? 'full'
}

export function PanelHost({ id, workspace, definition, params, open }: {
  id: string; workspace: WorkspaceData; definition: PanelDefinition; params: PanelParams; open?: (id: string) => void
}) {
  const { t, i18n } = useTranslation()
  const user = useViewer().profile.user_id
  const { openNew, panelEvents } = useWorkbench()
  const navigate = useNavigate()
  const client = useQueryClient()
  const { dialog, confirm } = useConfirmation()
  const element = useRef<HTMLDivElement>(null)
  const docked = !!open
  const actions = useRef({ open, openNew, workspace })
  useLayoutEffect(() => { actions.current = { open, openNew, workspace } }, [open, openNew, workspace])
  const [size, setSize] = useState<PanelSize>(() => supportedSize(definition.sizes, null))
  useLayoutEffect(() => {
    const area = element.current
    if (!area) return
    const measure = () => setSize(supportedSize(definition.sizes, docked ? area.clientWidth : null))
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(area)
    return () => observer.disconnect()
  }, [definition, docked])
  const { name, scope: scopeId, bot } = workspace
  const scope = useMemo(() => scopeFor(user, scopeId, bot?.id), [user, scopeId, bot?.id])
  const panel = useMemo<PanelContext>(() => {
    const events = panelEvents.scoped(scope.id)
    async function changePin(target: PinTarget, enable: boolean) {
      authorize(definition, 'pin')
      const accepted = await confirm({
        title: t(enable ? 'panels.pin' : 'panels.unpin'),
        description: t(enable ? 'panels.pinHelp' : 'panels.unpinHelp', { scope: name }),
      })
      if (!accepted) return false
      await setPin(user, scope.id, definition, target, enable)
      await client.invalidateQueries({ queryKey: [...panelKey(user, scope.id), 'pins'] })
      return true
    }
    return {
      capabilities: definition.capabilities,
      scope, size, params: Object.freeze(params.id ? { id: params.id } : {}), locale: i18n.language, theme, confirm,
      api: scopedApi(user, scope.id, definition),
      events: (filter, receive) => {
        authorize(definition, 'events')
        return events(filter, receive)
      },
      pin: (target) => changePin(target, true),
      unpin: (target) => changePin(target, false),
      async openSession({ agent, prompt, pins = [] }) {
        authorize(definition, 'session')
        if (agent && !actions.current.workspace.bots.some((bot) => bot.id === agent)) throw { error: { code: 'not_found' } }
        for (const target of pins) if (!await changePin(target, true)) return
        actions.current.openNew(agent ?? scope.agent, scope.kind === 'project' ? scope.id : undefined, prompt)
      },
      openPanel(key) {
        authorize(definition, 'open')
        const { open, workspace } = actions.current
        const target = panelRegistry.resolve(key)
        if (!target || (target.definition.feature === 'memory' && !workspace.memory)) return
        if (open) open(key)
        else void navigate({ to: '/p/$panel', params: { panel: key }, search: { scope: workspace.scope } })
      },
    }
  }, [client, confirm, definition, i18n.language, name, navigate, panelEvents, params.id, scope, size, t, user])

  const View = definition.component
  return <div className={styles.panel} ref={element} data-panel={id} data-size={size}>
    <Boundary key={id} fallback={<p role="alert" className={shared.error}>{t('panels.failed')}</p>}>
      <Suspense fallback={<Loading />}>
        <ActivePanel.Provider value={panel}>
          {variant(workspace, id, false)
            ? <SurfaceView id={id} workspace={workspace} panel={panel}><View workspace={workspace} panel={panel} /></SurfaceView>
            : <View workspace={workspace} panel={panel} />}
        </ActivePanel.Provider>
      </Suspense>
    </Boundary>
    {dialog}
  </div>
}
