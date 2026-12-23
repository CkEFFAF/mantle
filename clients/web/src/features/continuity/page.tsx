import * as Dialog from '@radix-ui/react-dialog'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Bot, Copy, FileText, LayoutGrid, ListChecks, Plus, Search, Table2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { layoutsQuery } from '../layouts/data'
import { isTree, tabs } from '../layouts/tree'
import { useWorkbench } from '../workbench/layout'
import { m2Key } from '../workbench/queries'
import styles from './continuity.module.css'

type Template = components['schemas']['Template']
type CopyRow = components['schemas']['Instance']
type Draft = components['schemas']['mantle__substrate__continuity_protocol__Draft']
type Mode = { action: 'create' } | { action: 'edit' | 'use' | 'erase'; source: Template } | { action: 'forget'; source: CopyRow }
const icons = { prompt: FileText, bot: Bot, workflow: ListChecks, record_schema: Table2, layout: LayoutGrid }
const kinds = Object.keys(icons) as Draft['kind'][]
const field = { prompt: 'content', bot: 'instructions', workflow: 'steps', record_schema: 'fields', layout: 'layout' }

function text(item?: Template | CopyRow) {
  if (!item) return ''
  const { body } = item
  const value = body.text ?? body.instructions ?? body.steps ?? body.fields
  return Array.isArray(value) ? value.join('\n') : typeof value === 'string' ? value : ''
}

function Editor({ mode, close, finish }: { mode: Mode; close: () => void; finish: (copy: boolean) => Promise<void> }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const action = useAction()
  const source = 'source' in mode ? mode.source : undefined
  const editing = mode.action === 'create' || mode.action === 'edit'
  const removing = mode.action === 'erase' || mode.action === 'forget'
  const [kind, setKind] = useState<Draft['kind']>(source?.kind ?? 'prompt')
  const [name, rename] = useState(source?.name ?? '')
  const [content, change] = useState(text(source))
  const [layout, choose] = useState('')
  const pinned = source?.kind === 'bot' ? { id: String(source.body.role), version: Number(source.body.version) } : undefined
  const [role, pick] = useState(pinned ? '' : 'general')
  const layouts = useQuery({ ...layoutsQuery(user), enabled: editing && kind === 'layout' })
  const roles = useQuery({
    queryKey: [...m2Key(user), 'role-templates'], enabled: editing && kind === 'bot',
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/role-templates', { signal })),
  })
  const selected = role ? roles.data?.find((row) => row.id === role) : pinned
  const tree = layouts.data?.find((row) => row.id === layout)?.tree ?? source?.body.tree
  const [key, setKey] = useState(() => uuidv7())
  const title = t('continuity.' + mode.action)
  const confirm = t('continuity.' + (editing ? 'save' : removing ? mode.action : 'apply'))
  async function submit() {
    const params = { path: { template_id: source?.id ?? '' } }
    const headers = { 'Idempotency-Key': key }
    if (mode.action === 'erase') {
      requireOk(await api.DELETE('/v1/templates/{template_id}', { headers, params: { ...params, query: { version: mode.source.version } } }))
    } else if (mode.action === 'forget') {
      requireOk(await api.DELETE('/v1/template-instances/{instance_id}', { headers, params: { path: { instance_id: mode.source.id } } }))
    } else if (mode.action === 'use') {
      responseData(await api.POST('/v1/templates/{template_id}/instantiate', {
        params, headers, body: { name: name.trim(), version: mode.source.version },
      }))
    } else {
      const lines = content.split('\n').map((s) => s.trim()).filter(Boolean)
      const body: Draft = { name: name.trim(), kind, body:
        kind === 'bot' ? { role: selected?.id, version: selected?.version, instructions: content.trim() }
        : kind === 'layout' ? { tree, ...(!layout && source?.body.scope_id ? { scope_id: source.body.scope_id } : {}) }
        : kind === 'record_schema' ? { fields: lines } : kind === 'workflow' ? { steps: lines } : { text: content.trim() } }
      if (mode.action === 'edit') {
        responseData(await api.PUT('/v1/templates/{template_id}', { params, headers, body: { ...body, version: mode.source.version } }))
      } else responseData(await api.POST('/v1/templates', { headers, body }))
    }
    await finish(mode.action === 'use')
  }
  return <Dialog.Root open onOpenChange={(value) => { if (!value && !action.busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={[shared.dialog, shared.section, styles.modal].join(' ')}>
        <Dialog.Title>{title}</Dialog.Title>
        <Dialog.Description className={shared.meta}>{removing ? t('continuity.deleteHint') : t('continuity.intro')}</Dialog.Description>
        <form className={shared.form} onChange={() => setKey(uuidv7())}
          onSubmit={(e) => { e.preventDefault(); void action.action(submit) }}>
          {removing ? <strong>{name}</strong> : <label className={shared.field}>{t('continuity.name')}
            <input required maxLength={60} value={name} onChange={(e) => rename(e.target.value)} />
          </label>}
          {mode.action === 'create' && <label>{t('continuity.kind')}
            <select value={kind} onChange={(e) => { setKind(e.target.value as Draft['kind']); change('') }}>
              {kinds.map((value) => <option key={value} value={value}>{t('continuity.kinds.' + value)}</option>)}
            </select>
          </label>}
          {editing && kind === 'bot' && <>
            <QueryStatus {...roles} />
            <label>{t('continuity.baseRole')}<select value={role} onChange={(e) => pick(e.target.value)}>
              {pinned && <option value="">{roles.data?.find((row) => row.id === pinned.id)?.name ?? pinned.id} · v{pinned.version}</option>}
              {roles.data?.filter((row) => row.id !== pinned?.id || row.version !== pinned.version)
                .map((row) => <option key={row.id} value={row.id}>{row.name} · v{row.version}</option>)}
            </select></label>
          </>}
          {editing && (kind === 'layout' ? <>
            <QueryStatus {...layouts} />
            <label>{t('continuity.layout')}<select required={!source} value={layout} onChange={(e) => choose(e.target.value)}>
              <option value="">{source?.name ?? t('continuity.destination')}</option>
              {layouts.data?.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select></label>
            {!source && !layouts.data?.length && <p>{t('continuity.noLayout')}</p>}
          </> : <label>{t('continuity.' + field[kind])}
            <textarea required rows={6} maxLength={4000} value={content} onChange={(e) => change(e.target.value)} />
          </label>)}
          {mode.action === 'use' && <p className={styles.excerpt}>{text(mode.source)}</p>}
          <ActionError error={action.error} />
          <div className={shared.actions}>
            <button className={removing ? shared.danger : shared.primary}
              disabled={action.busy || !name.trim() || (editing && (kind === 'layout' ? !isTree(tree) : !content.trim() || (kind === 'bot' && !selected)))}>{confirm}</button>
            <Dialog.Close type="button" className={shared.button} disabled={action.busy}>{t('continuity.cancel')}</Dialog.Close>
          </div>
        </form>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

function Card({ item, show }: { item: Template | CopyRow; show: (mode: Mode) => void }) {
  const { t } = useTranslation()
  const { openNew } = useWorkbench()
  const Icon = icons[item.kind]
  const action = useAction()
  const [copied, mark] = useState(false)
  const { tree } = item.body
  const preview = isTree(tree) ? t('continuity.panelCount', { count: tabs(tree).length }) : text(item)
  return <article className={styles.card} data-kind={item.kind}>
    <span className={styles.symbol}><Icon size={20} /></span>
    <div className={styles.info}>
      <div className={styles.kind}><h2 dir="auto">{item.name}</h2><span>{t('continuity.kinds.' + item.kind)}</span>
        <small>{'source' in item ? t('continuity.sources.' + item.source) : t('continuity.version')} · v{item.version}</small>
      </div>
      <p className={styles.preview} dir="auto">{preview.split('\n').filter(Boolean).join('  /  ')}</p>
    </div>
    {(item.kind === 'workflow' || item.kind === 'record_schema') && <small className={styles.draft}>{t('continuity.draft')}</small>}
    {'latest' in item && !item.latest && <small>{t('continuity.gone')}</small>}
    {'latest' in item && item.latest && item.latest > item.version && <>
      <strong>{t('continuity.latest', { version: item.latest })}</strong>
      <button className={shared.primary} disabled={action.busy} onClick={() => void action.action(async () => {
        const source = responseData(await api.GET('/v1/templates/{template_id}', { params: { path: { template_id: item.template_id } } }))
        show({ action: 'use', source })
      })}>{t('continuity.upgrade')}</button>
    </>}
    <div className={styles.actions}>
      {'source' in item ? <>
        <button className={styles.use} onClick={() => show({ action: 'use', source: item })}>{t('continuity.use')}</button>
        {item.source === 'user' && <>
          <button className={shared.button} onClick={() => show({ action: 'edit', source: item })}>{t('continuity.edit')}</button>
          <button className={shared.button} onClick={() => show({ action: 'erase', source: item })}>{t('continuity.erase')}</button>
        </>}
      </> : <>
        {item.kind === 'bot' && <Link to="/bots/$botId/settings" params={{ botId: item.id }}>{t('continuity.open')}</Link>}
        {item.kind === 'layout' && <Link to="/workspace" search={{ scope: typeof item.body.scope_id === 'string' ? item.body.scope_id : undefined, layout: item.id }}>{t('continuity.open')}</Link>}
        {item.kind === 'prompt' && <button className={shared.primary} onClick={() => openNew(undefined, undefined, text(item))}>{t('continuity.chat')}</button>}
        {text(item) && <button className={shared.button} onClick={() => void action.action(async () => {
          await navigator.clipboard.writeText(text(item))
          mark(true)
        })}><Copy size={14} /> {t(copied ? 'continuity.copied' : 'continuity.copy')}</button>}
        <button className={shared.button} onClick={() => show({ action: 'forget', source: item })}>{t('continuity.forget')}</button>
      </>}
    </div>
    <ActionError error={action.error} />
  </article>
}

export function TemplatesPage() {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [query, filter] = useState('')
  const user = useViewer().profile.user_id
  const client = useQueryClient()
  const [mode, show] = useState<Mode>()
  const [copies, choose] = useState(false)
  const feed = useInfiniteQuery({
    queryKey: [...m2Key(user), 'template-library', copies], retry: false, gcTime: 0,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam: cursor }) => {
      const params = { query: { cursor } }
      return copies ? responseData(await api.GET('/v1/template-instances', { signal, params }))
        : responseData(await api.GET('/v1/templates', { signal, params }))
    },
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
  const rows = feed.data?.pages.flatMap<Template | CopyRow>((page) => page.items) ?? []
  const needle = query.trim().toLowerCase()
  const visible = needle ? rows.filter(item => [item.name, t('continuity.kinds.' + item.kind), text(item)]
    .join(' ').toLowerCase().includes(needle)) : rows
  async function finish(copy: boolean) {
    const keys = ['template-library', 'bots', 'layouts']
    await Promise.all(keys.map((key) => client.invalidateQueries({ queryKey: [...m2Key(user), key] })))
    filter('')
    if (copy) choose(true)
    show(undefined)
  }
  return <section className={styles.page} aria-labelledby="tpl">
    <div className={styles.head}>
      <h1 id="tpl">{t('continuity.title')}</h1>
      <button className={shared.primary + ' ' + styles.new} onClick={() => show({ action: 'create' })}>
        <Plus size={16} />{t('continuity.create')}
      </button>
    </div>
    <p className={styles.intro}>{t('continuity.intro')}</p>
    <div className={styles.tabs}>
      <button aria-pressed={!copies} onClick={() => { choose(false); filter('') }}>{t('continuity.templates')}</button>
      <button aria-pressed={copies} onClick={() => { choose(true); filter('') }}>{t('continuity.copies')}</button>
      <label className={styles.find}><Search size={15} />
        <input type="search" aria-label={zh ? '筛选模板' : 'Filter templates'}
          placeholder={zh ? '按名称或类型筛选' : 'Filter by name or type'} value={query}
          onChange={event => filter(event.target.value)} />
      </label>
    </div>
    <QueryStatus {...feed} />
    {feed.isSuccess && copies && !rows.length && <p>{t('continuity.empty')}</p>}
    {!feed.isError && <div className={styles.cards}>{visible.map((item) => <Card key={item.id} item={item} show={show} />)}</div>}
    {feed.isSuccess && needle && !visible.length && <p className={styles.intro} role="status">
      {zh ? '当前列表里没有匹配的模板' : 'No matches in this list'}
    </p>}
    {feed.hasNextPage && <button className={shared.button} disabled={feed.isFetchingNextPage}
      onClick={() => void feed.fetchNextPage()}>{t('continuity.more')}</button>}
    {mode && <Editor mode={mode} close={() => show(undefined)} finish={finish} />}
  </section>
}
