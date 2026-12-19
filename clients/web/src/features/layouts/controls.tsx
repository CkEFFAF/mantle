import * as Dialog from '@radix-ui/react-dialog'
import { useQueryClient } from '@tanstack/react-query'
import { BookOpen, Check, ChevronDown, GitBranch, History, LibraryBig, PanelsTopLeft, Plus, Save, Search, SlidersHorizontal, Trash2, X } from 'lucide-react'
import { useId, useLayoutEffect, useRef, useState } from 'react'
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
import { Link, useNavigate } from '@tanstack/react-router'
import { pinSurface, surfaceKind } from '../surfaces/preference'
import { studioPresets } from '../surfaces/presets'
import { firstGroup } from './tree'
import { ProfileButton, LiveTools } from '../surfaces/tools'
import { NextEvent } from '../surfaces/navigation'
import { SearchTrigger, useWorkbench } from '../workbench/layout'
import work from '../workbench/workbench.module.css'
import { canAdd, changed, deleteLayout, layoutsQuery, saveLayout } from './data'
import type { Saved, Workspace } from './data'
import { options, PanelIcon, useLabel } from './panels'
import type { Context } from './panels'
import { containing } from './tree'
import { SurfaceHeading } from '../surfaces/navigation'
import { StudyTools } from '../learning/panels'
import { variant } from '../surfaces/desk'
import type { Tree } from './tree'
import { WorkspaceFullscreenButton } from './display'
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

export function Palette({ store, ctx, close, mobile, anchor }: Props & { close: () => void; mobile: boolean; anchor?: string }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { tree, open } = useStore(store)
  const [filter, setFilter] = useState('')
  const label = useLabel(ctx)
  const items = options(ctx).filter(id => label(id).toLowerCase().includes(filter.trim().toLowerCase()))
  const extension = (id: string) => !!variant(ctx, id, false) || id === 'experiments'
  const groups = [
    { name: zh ? '内置视图' : 'Built-in', ids: items.filter(id => !extension(id) && !id.includes(':')) },
    { name: zh ? '工作面插件' : 'Workspace extensions', ids: items.filter(extension) },
    { name: zh ? '会话与资源' : 'Conversations and resources', ids: items.filter(id => id.includes(':')) },
  ]
  return <Dialog.Root open onOpenChange={show => { if (!show) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={shared.dialog + ' ' + styles.chooser}>
        <header>
          <Dialog.Title>{zh ? '添加视图' : 'Add view'}</Dialog.Title>
          {anchor && <small> · {label(anchor)}</small>}
          <Dialog.Close aria-label={t('commands.close')}><X size={16} /></Dialog.Close>
        </header>
        <label><Search size={16} /><input type="search" aria-label={t('layouts.search')}
          placeholder={zh ? '搜索视图、插件或会话…' : 'Find views, extensions or chats…'}
          value={filter} onChange={event => setFilter(event.target.value)} /></label>
        <div className={styles.viewList}>
          {!items.length && <p>{t('layouts.noMatch')}</p>}
          {groups.map(group => group.ids.length > 0 && <section key={group.name}>
            <h3>{group.name}</h3>
            <div>{group.ids.map(id => <button key={id} disabled={!canAdd(tree, id)}
              title={label(id)} data-open={!!containing(tree, id)}
              onClick={() => { open(id, anchor); close() }}>
              <PanelIcon id={id} ctx={ctx} /><span>{label(id)}</span>{containing(tree, id) && <Check size={14} />}
            </button>)}</div>
          </section>)}
        </div>
        {!filter && <nav className={styles.resources}>
          <Link to="/workspace" search={{ tool: 'git' }}><GitBranch />Git</Link>
          <Link to="/templates"><LibraryBig />{t('continuity.nav')}</Link>
          <Link to="/actions"><History />{t('actions.nav')}</Link>
          {import.meta.env.DEV && <Link to="/workspace" search={{ view: 'example' }}><BookOpen />{zh ? '示例' : 'Examples'}</Link>}
        </nav>}
        <Dialog.Description>{mobile ? t('layouts.choose')
          : zh ? '已打开的视图会直接定位。拖动标签可拆分或合并。' : 'Open views are focused in place. Drag tabs to split or join.'}</Dialog.Description>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

export function Strip({ minimal = false, title, children }: { minimal?: boolean; title?: string; children?: ReactNode }) {
  const { t, i18n } = useTranslation()
  const { search, connection } = useWorkbench()
  const zh = i18n.language.startsWith('zh')
  return <div role="group" className={styles.strip} aria-label={zh ? '工作面状态' : 'Workspace status'}>
    <span role="status" className={styles.signal} data-state={connection}>{t('m2.connection.' + connection)}</span>
    {title && <h1 title={title}>{title}</h1>}
    {!minimal && <LiveTools />}
    {children}
    <button className={styles.command} onClick={search} aria-keyshortcuts="Control+k Meta+k" aria-haspopup="dialog"
      aria-label={zh ? '搜索内容或命令 · Ctrl K' : 'Search content or commands · Ctrl K'}>
      <Search size={13} />Ctrl K
    </button>
  </div>
}

function SaveDialog({ store, ctx, deleting, close, named }: Props & { deleting: boolean; close: () => void; named?: string }) {
  const navigate = useNavigate()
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
          if (named && saved.id === named) {
            pinSurface(user, named)
            await navigate({ to: '/workspace', search: { space: ctx.space }, replace: true })
            await client.invalidateQueries({ queryKey })
            return
          }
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
        {saved && !named && <label className={shared.checkbox}>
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

export function WorkspaceFrame({ ctx, store, layouts, fallback, mobile, palette, showPalette, anchor, named, children }: Props & {
  children: ReactNode;
  layouts: Saved[]; fallback: Tree; mobile: boolean; palette: boolean; named?: string; anchor?: string; showPalette: (show: boolean) => void
}) {
  const { t } = useTranslation()
  const { connection } = useWorkbench()
  const zh = useTranslation().i18n.language.startsWith('zh')
  const menu = useId()
  const mast = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const header = mast.current
    const shell = header?.closest<HTMLElement>('[data-studio]')
    if (!header || !shell) return
    const sync = () => {
      if (header.offsetHeight) shell.style.setProperty('--mast-height', header.offsetHeight + 'px')
    }
    sync()
    const observer = new ResizeObserver(sync)
    observer.observe(header)
    return () => {
      observer.disconnect()
      shell.style.removeProperty('--mast-height')
    }
  }, [mobile])
  const popover = useRef<HTMLDivElement>(null)
  const user = useViewer().profile.user_id
  const [mode, show] = useState<Mode>()
  const [next, select] = useState<string>('')
  const presets = ctx.studio ? studioPresets(ctx.space, ctx.memory, zh) : []
  const state = useStore(store)
  const { tree, saved, load } = state
  const dirty = changed(state, fallback)
  const close = () => show(undefined)
  const preset = presets.findIndex(p => JSON.stringify(p.tree) === JSON.stringify(tree))
  function apply(id: string) {
    const choice = id.startsWith('preset:') ? presets[Number(id.slice(7))] : undefined
    if (choice) {
      const focus = firstGroup(choice.tree).active
      store.setState({ tree: choice.tree, saved: undefined, focus, maximized: undefined, fullscreenTab: undefined,
        pinned: state.pinned.filter(k => containing(choice.tree, k)) })
    } else load(layouts.find(entry => entry.id === id))
  }
  function change(id: string) {
    popover.current?.hidePopover()
    if (dirty && !mobile && preset < 0) { select(id); show('replace') }
    else apply(id)
  }
  const picker = !named && <select aria-label={t('layouts.switch')} title={t('layouts.switch')} value={!saved && preset >= 0 ? 'preset:' + preset : dirty ? 'custom' : saved?.id ?? ''}
        onChange={(event) => change(event.target.value)}>
        {dirty && <option disabled value="custom">{saved?.name ?? t('layouts.custom')} ·</option>}
        {presets.length ? presets.map((p, i) => <option key={i} value={'preset:' + i}>{p.name}</option>)
          : <option value="">{t('layouts.preset')}</option>}
        {layouts.filter(item => !surfaceKind(user, item.id)).map((item) => <option key={item.id} value={item.id}>{item.name}{item.is_default ? ' ★' : ''}</option>)}
      </select>
  const actions = <>
      {mobile && picker}
      {!mobile && <>
        <button className={styles.control} disabled={!tree} onClick={() => show('save')}><Save size={15} />{t('layouts.save')}</button>
        {saved && <button className={styles.control} aria-label={t('layouts.delete')} onClick={() => show('delete')}>
          <Trash2 size={15} />{t('layouts.delete')}
        </button>}
        <button className={styles.control} aria-label={t('layouts.settings')} onClick={() => show('settings')}>
          <SlidersHorizontal size={15} />{t('layouts.settings')}
        </button>
      </>}
      <HandoffButton className={styles.control} tree={tree} scope={ctx.scope} labelled={!mobile} />
  </>
  const caption = ctx.scope || (ctx.space && ctx.space !== 'home') ? ctx.name : t('layouts.overview')
  return <>
    {mobile && <header className={styles.toolbar} data-space={ctx.space}>
      <h1 title={ctx.name}>{caption}</h1>
      {mobile && <span className={work.connection} data-state={connection} role="status">{t('m2.connection.' + connection)}</span>}
      {ctx.space === 'learning' && <StudyTools />}
      {mobile && <div className={styles.controls}>
        {actions}
        <button className={styles.primary} title={t('layouts.add')} onClick={() => showPalette(true)}><Plus size={15} />{t('layouts.add')}</button>
      </div>}
    </header>}
    {children}
    {!mobile && <>
      <header ref={mast} className={styles.mast} data-workspace-header>
        <Link to="/workspace" search={{ view: 'live' }} className={styles.wordmark}><b>M</b>Mantle</Link>
        {ctx.studio ? <SurfaceHeading caption={caption} space={ctx.space}/> : <h1 title={caption}>{caption}</h1>}
        {ctx.studio && ctx.space !== 'learning' && <NextEvent />}
        {ctx.space === 'learning' && <StudyTools />}
        <span className={styles.spacer}/>
        {picker}
        <button className={styles.control} aria-label={zh ? '面板' : 'Panels'} onClick={() => showPalette(true)}><Plus size={15}/>{zh ? '面板' : 'Panels'}</button>
        <button className={styles.layoutButton} popoverTarget={menu} aria-label={zh ? '布局' : 'Layout'}
          title={dirty ? t('layouts.custom') : saved?.name ?? t('layouts.preset')}>
          <PanelsTopLeft size={15} />{dirty && <i />}<ChevronDown size={13} />
        </button>
        <div role="group" className={styles.statusTools} aria-label={zh ? '工作面状态' : 'Workspace status'}>
          <LiveTools />
          <SearchTrigger />
        </div>
        <WorkspaceFullscreenButton />
        <ProfileButton />
      </header>
      <div ref={popover} id={menu} className={styles.layoutMenu} popover="auto"
        onClickCapture={event => {
          if ((event.target as Element).closest('button')) popover.current?.hidePopover()
        }}>
        <strong>{caption}</strong>
        {actions}
      </div>
    </>}
    {palette && <Palette anchor={anchor} store={store} ctx={ctx} close={() => showPalette(false)} mobile={mobile} />}
    {mode === 'settings' && <Settings store={store} close={close} />}
    {(mode === 'save' || mode === 'delete') && <SaveDialog named={named} ctx={ctx} store={store} close={close} deleting={mode === 'delete'} />}
    {mode === 'replace' && <Modal title={t('layouts.switch')} help={t('layouts.discard')} close={close}>
      <div className={shared.actions}>
        <button className={shared.primary} onClick={() => { apply(next); close() }}>{t('layouts.switch')}</button>
        <Cancel />
      </div>
    </Modal>}
  </>
}
