import * as Dialog from '@radix-ui/react-dialog'
import { useQueryClient } from '@tanstack/react-query'
import { Check, Plus, Save, SlidersHorizontal, Trash2 } from 'lucide-react'
import { useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { useStore } from 'zustand'
import { errorCode } from '../../api/errors'
import { useAction } from '../../ui/use-action'
import { ActionError, Input } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { HandoffButton } from '../continuity/button'
import { useWorkbench } from '../workbench/layout'
import work from '../workbench/workbench.module.css'
import { canAdd, changed, deleteLayout, layoutsQuery, saveLayout } from './data'
import type { Saved, Workspace } from './data'
import { options, PanelIcon, useLabel } from './panels'
import type { Context } from './panels'
import { containing } from './tree'
import { quickPanels } from '../../panels/registry'
import type { Tree } from './tree'
import { PinnedResources } from '../assistant/resources'
import styles from './layouts.module.css'

type Props = { ctx: Context; store: Workspace }
type Mode = 'save' | 'delete' | 'settings' | 'replace'

function Modal({ title, help, close, children, busy }: {
  title: string; help: string; close: () => void; children: ReactNode; busy?: boolean
}) {
  return <Dialog.Root open onOpenChange={(value) => { if (!value && !busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={shared.dialog + ' ' + shared.section}>
        <Dialog.Title>{title}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{help}</Dialog.Description>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

function Cancel({ busy }: { busy?: boolean }) {
  const { t } = useTranslation()
  return <Dialog.Close type="button" disabled={busy} className={shared.button}>{t('m2.cancel')}</Dialog.Close>
}

export function Palette({ store, ctx, close, mobile }: Props & { close: () => void; mobile: boolean }) {
  const { t } = useTranslation()
  const { tree, open } = useStore(store)
  const [filter, setFilter] = useState('')
  const label = useLabel(ctx)
  const items = options(ctx).filter((id) => label(id).toLowerCase().includes(filter.trim().toLowerCase()))
  return <Modal title={t('layouts.add')} help={t(mobile ? 'layouts.choose' : 'layouts.drag')} close={close}>
    <Input type="search" label={t('layouts.search')} value={filter} onChange={(event) => setFilter(event.target.value)} />
    <div className={styles.palette}>
      {!items.length && <p>{t('layouts.noMatch')}</p>}
      {items.map((id) => <button key={id} disabled={!canAdd(tree, id)}
        onClick={() => { open(id); close() }}>
        <PanelIcon id={id} /><span>{label(id)}</span>{containing(tree, id) && <Check size={15} />}
      </button>)}
    </div>
    <Cancel />
  </Modal>
}

export function Strip({ ctx, store }: Props) {
  const { t } = useTranslation()
  const { tree, open } = useStore(store)
  const label = useLabel(ctx)
  return <div role="group" className={styles.strip} aria-label={t('layouts.quick')}>
    {quickPanels.filter((id) => options(ctx).includes(id)).map((id) => <button key={id}
      disabled={!canAdd(tree, id)} onClick={() => open(id)} aria-pressed={containing(tree, id)?.active === id}>
      <PanelIcon id={id} />{label(id)}
    </button>)}
  </div>
}

function SaveDialog({ store, ctx, deleting, close }: Props & { deleting: boolean; close: () => void }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const client = useQueryClient()
  const { tree, saved, load } = useStore(store)
  const [copy, setCopy] = useState(!saved)
  const [name, setName] = useState(saved?.name ?? '')
  const [makeDefault, choose] = useState(saved?.is_default ?? true)
  const [conflict, setConflict] = useState(false)
  const state = useAction()
  const retry = useRef<{ body: string; key: string } | null>(null)
  function submit() {
    void state.action(async () => {
      const target = copy ? undefined : saved
      const body = JSON.stringify([deleting, name.trim(), makeDefault, tree, target?.id, target?.version])
      if (retry.current?.body !== body) retry.current = { body, key: uuidv7() }
      const queryKey = layoutsQuery(user, ctx.scope).queryKey
      try {
        if (deleting && saved) {
          await deleteLayout(saved, retry.current.key)
          const rows = client.getQueryData<Saved[]>(queryKey) ?? []
          load(rows.find((row) => row.id !== saved.id && row.is_default))
        } else if (tree) {
          const result = await saveLayout({ tree, name: name.trim(), is_default: makeDefault, scope_id: ctx.scope }, retry.current.key, target)
          load(result)
        }
      } catch (error) {
        const code = errorCode(error)
        if (code) retry.current = null
        if (code === 'version_conflict' || code === 'not_found' || code === 'already_exists') {
          await client.invalidateQueries({ queryKey })
          if (code === 'already_exists') state.setError(t('layouts.duplicate'))
          else setConflict(true)
          return
        }
        throw error
      }
      await client.invalidateQueries({ queryKey })
      close()
    })
  }
  return <Modal title={t(deleting ? 'layouts.delete' : 'layouts.save')}
    help={deleting ? t('layouts.confirm', { name }) : t('layouts.saveHelp', { name: ctx.name })}
    close={close} busy={state.busy}>
    <form className={shared.form} onSubmit={(event) => { event.preventDefault(); submit() }}>
      {!deleting && <>
        <Input label={t('layouts.name')} value={name} required maxLength={60}
          onChange={(event) => setName(event.target.value)} />
        {saved && <label className={shared.checkbox}>
          <input type="checkbox" checked={copy} onChange={(event) => setCopy(event.target.checked)} />
          {t('layouts.copy')}
        </label>}
        <label className={shared.checkbox}>
          <input type="checkbox" checked={makeDefault} onChange={(event) => choose(event.target.checked)} />
          {t('layouts.default')}
        </label>
      </>}
      {conflict && <p role="alert" className={shared.error}>{t('layouts.conflict')}</p>}
      <ActionError error={state.error} />
      <div className={shared.actions}>
        <button className={deleting ? shared.danger : shared.primary}
          disabled={state.busy || (!deleting && !name.trim()) || (conflict && !copy)}>
          {t(deleting ? 'layouts.delete' : 'layouts.commit')}
        </button>
        <Cancel busy={state.busy} />
      </div>
    </form>
  </Modal>
}

function Settings({ store, close }: { store: Workspace; close: () => void }) {
  const { t } = useTranslation()
  const { placement, resume, configure } = useStore(store)
  const positions = ['side', 'bottom', 'floating', 'hidden'] as const
  return <Modal title={t('layouts.settings')} help={t('layouts.local')} close={close}>
    <div className={shared.form}>
      <label className={shared.checkbox}><input type="checkbox" checked={resume}
        onChange={(event) => configure({ resume: event.target.checked, placement })} />{t('layouts.resume')}</label>
      <label>{t('layouts.chat')}<select value={placement} onChange={(event) => {
        const value = positions.find((key) => key === event.target.value)
        if (value) configure({ resume, placement: value })
      }}>
        {positions.map((value) => <option key={value} value={value}>{t('layouts.' + value)}</option>)}
      </select></label>
      <Dialog.Close className={shared.primary}>{t('workspace.done')}</Dialog.Close>
    </div>
  </Modal>
}

export function Toolbar({ ctx, store, layouts, fallback, mobile, palette, showPalette }: Props & {
  layouts: Saved[]; fallback: Tree; mobile: boolean; palette: boolean; showPalette: (show: boolean) => void
}) {
  const { t } = useTranslation()
  const { connection } = useWorkbench()
  const [mode, show] = useState<Mode>()
  const [next, select] = useState<Saved>()
  const state = useStore(store)
  const { tree, saved, load } = state
  const dirty = changed(state, fallback)
  const close = () => show(undefined)
  function change(id: string) {
    const item = layouts.find((entry) => entry.id === id)
    if (dirty && !mobile) { select(item); show('replace') }
    else load(item)
  }
  return <header className={styles.toolbar}>
    <h1 title={ctx.name}>{ctx.name}</h1>
    <span className={work.connection} data-state={connection} role="status">{t('m2.connection.' + connection)}</span>
    <div className={styles.controls}>
      {!mobile && <PinnedResources />}
      <select aria-label={t('layouts.switch')} title={t('layouts.switch')} value={dirty ? 'custom' : saved?.id ?? ''}
        onChange={(event) => change(event.target.value)}>
        {dirty && <option disabled value="custom">{saved?.name ?? t('layouts.custom')} ·</option>}
        <option value="">{t('layouts.preset')}</option>
        {layouts.map((item) => <option key={item.id} value={item.id}>{item.name}{item.is_default ? ' ★' : ''}</option>)}
      </select>
      {!mobile && <>
        <button className={styles.control} disabled={!tree} onClick={() => show('save')}><Save size={15} />{t('layouts.save')}</button>
        {saved && <button className={styles.control} aria-label={t('layouts.delete')} onClick={() => show('delete')}>
          <Trash2 size={15} />
        </button>}
        <button className={styles.control} aria-label={t('layouts.settings')} onClick={() => show('settings')}>
          <SlidersHorizontal size={15} />
        </button>
      </>}
      <HandoffButton className={styles.control} tree={tree} scope={ctx.scope} />
      <button className={styles.primary} onClick={() => showPalette(true)}><Plus size={15} />{t('layouts.add')}</button>
    </div>
    {palette && <Palette store={store} ctx={ctx} close={() => showPalette(false)} mobile={mobile} />}
    {mode === 'settings' && <Settings store={store} close={close} />}
    {(mode === 'save' || mode === 'delete') && <SaveDialog ctx={ctx} store={store} close={close} deleting={mode === 'delete'} />}
    {mode === 'replace' && <Modal title={t('layouts.switch')} help={t('layouts.discard')} close={close}>
      <div className={shared.actions}>
        <button className={shared.primary} onClick={() => { load(next); close() }}>{t('layouts.switch')}</button>
        <Cancel />
      </div>
    </Modal>}
  </header>
}
