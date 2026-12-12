import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, CornerDownRight, MessageSquarePlus, RefreshCw, X } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import type { MutableRefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { column } from '../viewers/sheets'
import type { Anchor, Row, SelectionPort, Target } from './anchor'
import ui from './comments.module.css'

type Props = {
  target: Target; seq?: number; scope?: string; initial: Anchor | null; disabled: boolean
  port: MutableRefObject<SelectionPort | null>; capture: () => Anchor | null; close: () => void
  hint: 'hint' | 'pdfHint' | 'tableHint'; committed?: () => void
}
type Draft = { anchor?: Anchor; parent?: Row; edit?: Row }
type Confirm = { row: Row; revision?: string; action: 'accept' | 'delete' }

function queryFor(target: Target) {
  if ('library_item' in target) return { target: 'library:' + target.library_item, version: target.version ?? undefined }
  if ('device_id' in target) return { target: 'device:' + target.device_id, path: target.path, version: target.version ?? undefined }
  return { target: 'document:' + target.document_id }
}

function Quote({ anchor }: { anchor: Row['anchor'] | Anchor }) {
  const { t } = useTranslation()
  if (anchor.kind === 'pdf') return <span>{t('comments.page', { page: Number(anchor.page) })}</span>
  if (anchor.kind === 'cells') {
    const from = column(Number(anchor.column) - 1) + String(anchor.row)
    const to = column(Number(anchor.end_column) - 1) + String(anchor.end_row)
    return <span>{String(anchor.sheet)} · {from}{to === from ? '' : ' – ' + to}</span>
  }
  return <span>{String('quote' in anchor ? anchor.quote : '')}</span>
}

export default function Panel({ target, seq, scope, initial, disabled, port, capture, close, hint, committed }: Props) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const client = useQueryClient()
  const [draft, set] = useState<Draft | null>(initial ? { anchor: initial } : null)
  const [suggest, propose] = useState(false)
  const [bot, mention] = useState('')
  const [message, notify] = useState('')
  const [confirm, ask] = useState<Confirm>()
  const confirmation = useRef<HTMLDivElement>(null)
  const form = useRef<HTMLFormElement>(null)
  useLayoutEffect(() => {
    const active = confirm ? confirmation.current : draft ? form.current : null
    active?.scrollIntoView({ block: 'nearest' })
  }, [confirm, draft])
  const { busy, action, error, setError } = useAction()
  const query = queryFor(target)
  const key = ['viewer', user, 'comments', query]
  const rows = useInfiniteQuery({
    queryKey: key, retry: false, gcTime: 0, initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/v1/comments', {
      signal, params: { query: { ...query, cursor: pageParam } },
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchInterval: disabled ? false : 10000, enabled: !disabled,
  })
  const list = rows.data?.pages.flatMap((p) => p.items) ?? []
  const revision = rows.data?.pages[0]?.revision
  const editable = draft?.anchor?.kind === 'text' || draft?.anchor?.kind === 'yjs'
    || draft?.parent?.anchor.kind === 'text' || draft?.parent?.anchor.kind === 'yjs'
  const bots = useQuery({
    queryKey: ['viewer', user, 'commentBots'], retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/bots', { signal })),
    enabled: !!draft?.anchor && editable && !('device_id' in target) && !disabled,
  })
  const options = bots.data?.filter((item) => item.status === 'active' && item.runtime?.kind !== 'acp'
    && (!scope || scope === 'user:' + user || item.scope_id === scope || item.projects.includes(scope))) ?? []
  function start(form: Draft | null) {
    set(form); propose(form?.edit?.kind === 'suggestion'); mention(''); notify(''); ask(undefined); setError(null)
  }
  function add() {
    const anchor = capture()
    if (anchor) start({ anchor })
    else notify(t('comments.unavailable'))
  }
  async function refresh() {
    start(null)
    await client.invalidateQueries({ queryKey: key })
  }
  async function post(data: FormData) {
    if (!draft) return
    const body = String(data.get('body')).trim()
    const replacement = suggest ? String(data.get('replacement')) : undefined
    if (draft.edit) {
      const { id, version } = draft.edit
      responseData(await api.PATCH('/v1/comments/{comment_id}', { params: { path: { comment_id: id } }, body: { version, body, replacement } }))
    } else {
      responseData(await api.POST('/v1/comments', { body: {
        body, replacement, target, anchor: draft.anchor, thread_root: draft.parent?.id, bot_id: bot || undefined,
      } }))
    }
    await refresh()
  }
  const device = 'device_id' in target
  async function act(row: Row, mode: 'accept' | 'reject' | 'resolve' | 'delete') {
    const params = { path: { comment_id: row.id } }
    const body = { version: row.version }
    if (mode === 'delete') requireOk(await api.DELETE('/v1/comments/{comment_id}', { params: { ...params, query: body } }))
    if (mode === 'resolve') responseData(await api.POST('/v1/comments/{comment_id}/resolve', { params, body }))
    if (mode === 'reject') responseData(await api.POST('/v1/comments/{comment_id}/reject', { params, body }))
    if (mode === 'accept') {
      if (!revision || confirm?.revision !== revision || row.start == null || (row.anchor.kind === 'yjs' && (String(seq) !== revision || !port.current?.valid?.(row)))) {
        notify(t('comments.stale')); ask(undefined); return
      }
      responseData(await api.POST('/v1/comments/{comment_id}/accept', {
        params, headers: device ? { 'X-Mantle-Confirm': 'files.write' } : {},
        body: { ...body, start: row.start, revision },
      }))
      committed?.()
    }
    await refresh()
    if (mode === 'accept') notify(t('comments.applied') + ('library_item' in target ? ' ' + t('comments.archived') : ''))
  }
  function card(row: Row, closed = false) {
    const open = !closed && (row.status === 'open' || row.status === 'orphaned')
    const own = row.author_kind === 'user'
    const pending = row.bot_status === 'pending' && open
    return <article key={row.id} className={ui.card} data-reply={!!row.thread_root}>
      <header>{row.thread_root && <CornerDownRight size={14} />}<strong>{t(own ? 'comments.you' : 'comments.bot')}</strong>
        <small>{t('comments.state.' + row.status)}</small></header>
      {!row.thread_root && <button className={ui.quote} title={t('comments.locate')} disabled={!row.distance && row.start === null}
        onClick={() => notify(port.current?.reveal(row) ? '' : t('comments.stale'))}><Quote anchor={row.anchor} /></button>}
      <p>{!own && row.body === 'comment.suggestion_unavailable' ? t('comments.failed') : row.body}</p>
      {pending ? <small>{t('comments.pending')}</small> : null}
      {row.bot_status === 'cancelled' && <small>{t('comments.cancelled')}</small>}
      {row.reconcile && <small>{t('comments.recover')}</small>}
      {row.replacement !== null && <div className={ui.diff}>
        <del>{String(row.anchor.quote)}</del><ins>{row.replacement || t('comments.empty')}</ins>
      </div>}
      {!!row.distance && <small>{t('comments.approximate')}</small>}
      <div className={ui.actions}>
        {open && !row.thread_root && row.status === 'open' && <button onClick={() => start({ parent: row })}>{t('comments.reply')}</button>}
        {open && own && !row.reconcile && <button onClick={() => start({ edit: row })}>{t('comments.edit')}</button>}
        {open && row.kind === 'comment' && <button onClick={() => void action(() => act(row, 'resolve'))}>{t('comments.resolve')}</button>}
        {open && row.kind === 'suggestion' && <>
          {row.can_accept && <button className={ui.highlight} onClick={() => ask({ row, revision, action: 'accept' })}><Check size={14} />{t(row.reconcile ? 'comments.complete' : 'comments.accept')}</button>}
          {!row.reconcile && <button onClick={() => void action(() => act(row, 'reject'))}>{t('comments.reject')}</button>}
        </>}
        {own && !row.reconcile && <button onClick={() => ask({ row, action: 'delete' })}>{t('comments.remove')}</button>}
      </div>
      {confirm?.row.id === row.id && <div ref={confirmation} className={ui.actions}>
        <button className={ui.highlight} onClick={() => void action(() => act(confirm.row, confirm.action))}>
          {t(confirm.action === 'delete' ? 'comments.confirmDelete' : row.reconcile ? 'comments.complete' : device ? 'comments.confirmDevice' : 'comments.confirm')}
        </button>
        <button onClick={() => ask(undefined)}>{t('comments.cancel')}</button>
      </div>}
    </article>
  }

  return <aside className={ui.panel} aria-label={t('comments.title')}>
    <header className={ui.header}>
      <h2>{t('comments.title')}</h2>
      <button disabled={busy || disabled} title={t('comments.refresh')} aria-label={t('comments.refresh')} onClick={() => void rows.refetch()}><RefreshCw size={15} /></button>
      <button aria-label={t('comments.close')} onClick={close}><X size={17} /></button>
    </header>
    <div className={ui.scroll}>
      <ActionError error={error} />
      {message && <p className={ui.help} aria-live="polite">{message}</p>}
      <QueryStatus {...rows} />
      {!rows.isError && <fieldset disabled={disabled || busy}>
        {!draft ? <>
          <button className={ui.add} onMouseDown={(event) => event.preventDefault()} onClick={add}><MessageSquarePlus size={16} />{t('comments.add')}</button>
          {!list.length && <p className={ui.help}>{t('comments.' + hint)}</p>}
        </> : <form ref={form} key={draft.edit?.id ?? draft.parent?.id ?? 'new'} className={ui.form} onSubmit={(event) => {
          event.preventDefault()
          const fields = new FormData(event.currentTarget)
          void action(() => post(fields))
        }}>
          <blockquote><Quote anchor={draft.anchor ?? draft.parent?.anchor ?? draft.edit?.anchor ?? {}} /></blockquote>
          <textarea required maxLength={8000} name="body" aria-label={t('comments.note')} placeholder={t('comments.note')} defaultValue={draft.edit?.body} />
          {editable && !bot && <label><input type="checkbox" checked={suggest} onChange={(e) => propose(e.target.checked)} />{t('comments.suggest')}</label>}
          {suggest && <textarea name="replacement" maxLength={8000} aria-label={t('comments.next')} placeholder={t('comments.next')} defaultValue={draft.edit?.replacement ?? ''} />}
          {draft.anchor && editable && !suggest && !device && options.length > 0 && <label>{t('comments.ask')}
            <select value={bot} onChange={(e) => mention(e.target.value)}>
              <option value="">{t('comments.manual')}</option>
              {options.map((item) => <option key={item.id} value={item.id}>@{item.slug} · {item.name}</option>)}
            </select></label>}
          {bot && <small>{t('comments.askHelp')}</small>}
          <div className={ui.actions}>
            <button className={ui.highlight} type="submit">{t(draft.edit ? 'comments.update' : 'comments.send')}</button>
            <button type="button" onClick={() => start(null)}>{t('comments.cancel')}</button>
          </div>
        </form>}
        {list.filter((r) => !r.thread_root).map((row) => <section key={row.id}>
          {card(row)}
          {list.filter((r) => r.thread_root === row.id).map((r) => card(r, row.status !== 'open' && row.status !== 'orphaned'))}
        </section>)}
        {rows.hasNextPage && <button onClick={() => void rows.fetchNextPage()}>{t('comments.more')}</button>}
      </fieldset>}
    </div>
  </aside>
}
