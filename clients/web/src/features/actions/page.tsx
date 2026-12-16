import * as Dialog from '@radix-ui/react-dialog'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowRight, Bot, Brain, Check, ChevronDown, FilePenLine, Folder, History, LockKeyhole, Pin, RefreshCw, Terminal, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { isMobile, useMobile } from '../../ui/mobile'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { botsQuery, m2Key, projectOptions } from '../workbench/queries'
import styles from './history.module.css'
import { PageTitle } from '../workbench/page-title'

type Entry = components['schemas']['Action']
const actors = ['user', 'bot', 'writer'] as const
const symbols = { memory: Brain, file: Folder, device: Terminal, bot: Bot, record: FilePenLine, ref: Pin }

function Destination({ row }: { row: Entry }) {
  const { t } = useTranslation()
  const features = useQuery(workspaceFeatures)
  const focus = row.target_id
  const scope = row.scope_id === `user:${row.target_owner_id}` ? undefined : row.scope_id
  const label = t('actions.current')
  if (row.action === 'bot.settings') return <Link to="/bots/$botId/settings" params={{ botId: focus }}>{label}</Link>
  if (row.action === 'file.write') return <Link to="/library" search={{ scope, focus }}>{label}</Link>
  if (row.action.startsWith('memory.') && features.data?.memory && (row.action !== 'memory.forget' || row.undone_at)) {
    return <Link to="/memory" search={{ focus }}>{label}</Link>
  }
  if (row.action === 'record.update') return <RecordLink id={focus} after={row.after_version} />
  return null
}

function renderField(value: components['schemas']['JsonValue'] | undefined) {
  if (value == null) return '—'
  if (typeof value === 'string') return value
  if (Array.isArray(value) && value.every((v) => typeof v === 'string')) return value.join(', ') || '—'
  return JSON.stringify(value, null, 2)
}

function Compare({ versions, after }: { versions: components['schemas']['VersionReply'][]; after: number }) {
  const { t } = useTranslation()
  const current = versions[0]
  if (!current) return <p>{t('actions.unavailable')}</p>
  const prior = versions.find((entry) => entry.version === after && after !== current.version)
  const keys = [...new Set([...Object.keys(current.body), ...Object.keys(prior?.body ?? {})])]
  const fields = keys.filter((key) => prior
    ? JSON.stringify(prior.body[key]) !== JSON.stringify(current.body[key])
    : current.body[key] != null && renderField(current.body[key]) !== '—')
  return <>
    <strong dir="auto">{current.title}</strong>
    <p className={styles.meta}>{prior ? t('actions.compare', { after, current: current.version })
      : t('actions.latest', { current: current.version })}</p>
    {prior && !fields.length && <p>{t('actions.same')}</p>}
    <dl>{fields.map((key) => <div key={key}>
      <dt>{t(`actions.fields.${key}`, { defaultValue: key })}</dt>
      {prior && <dd><del dir="auto">{renderField(prior.body[key])}</del></dd>}
      <dd dir="auto">{prior ? <ins>{renderField(current.body[key])}</ins> : renderField(current.body[key])}</dd>
    </div>)}</dl>
  </>
}

function RecordLink({ id, after }: { id: string; after: number }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const [show, expand] = useState(false)
  const current = useQuery({
    queryKey: [...m2Key(profile.user_id), 'actions', 'record', id],
    enabled: show, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/records/{record_id}/history', {
      params: { path: { record_id: id } }, signal,
    })),
  })
  return <div>
    <button className={styles.text} aria-expanded={show} onClick={() => expand(!show)}>
      {t('actions.current')} <ChevronDown size={14} />
    </button>
    {show && <div className={styles.preview}>
      <QueryStatus {...current} />
      {current.isSuccess && !current.isFetching && <Compare versions={current.data} after={after} />}
    </div>}
  </div>
}

function Reversal({ row, name }: { row: Entry; name: string }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const state = useAction()
  const confirm = useStepUp()
  const [open, show] = useState(false)
  const [conflict, setConflict] = useState<string>()
  const readOnly = useMobile() && row.action === 'file.write'
  if (row.undone_at) return <span role="status" className={styles.status}><Check size={16} />{t('actions.undone')}</span>
  if (readOnly) return <span className={styles.status}>{t('mobile.readOnly')}</span>
  if (!row.undoable) return <span className={styles.status}><LockKeyhole size={14} />{t('actions.fixed')}</span>
  function submit() {
    show(false)
    void state.action(async () => {
      await confirm(async (headers) => {
        if (row.action === 'file.write' && isMobile()) return
        const result = await api.POST('/v1/actions/{action_id}/undo', {
          params: { path: { action_id: row.id } }, headers,
        })
        if (result.response.status === 409 || result.response.status === 404) {
          const failure = result.error?.error
          const expected = failure?.details?.expected
          const current = failure?.details?.current
          setConflict(failure?.code === 'version_conflict'
            ? typeof current === 'number' && typeof expected === 'number' && current !== expected
              ? t('actions.diff', { current, expected }) : t('actions.changed')
            : t('actions.unavailable'))
        } else requireOk(result)
        await query.invalidateQueries({ queryKey: viewerKey(profile.user_id) })
        await query.invalidateQueries({ queryKey: ['palette', profile.user_id] })
      }, row.sensitive)
    })
  }
  return <div className={styles.undo}>
    <Dialog.Root open={open} onOpenChange={show}>
      <Dialog.Trigger asChild><button className={shared.button} disabled={state.busy}>
        <Undo2 size={15} />{t('actions.undo')}
      </button></Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className={shared.overlay} />
        <Dialog.Content className={shared.dialog + ' ' + shared.section}>
          <Dialog.Title>{t('actions.question', { name })}</Dialog.Title>
          <Dialog.Description>{row.action.startsWith('ref.') ? t('actions.restorePin') : row.before_version ? t('actions.restore', { version: row.before_version }) : t('actions.remove')}</Dialog.Description>
          <p className={shared.meta}>{t('actions.target')} · {row.target_id}</p>
          {row.sensitive && <p>{t('actions.sensitive')}</p>}
          <div className={shared.actions}>
            <Dialog.Close asChild><button className={shared.button}>{t('actions.cancel')}</button></Dialog.Close>
            <button className={shared.primary} disabled={state.busy} onClick={submit}>{t('actions.confirm')}</button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
    <ActionError error={state.error} />
    {conflict && <p role="alert" className={styles.conflict}>{conflict}</p>}
  </div>
}

function Activity({ row, scope, by }: { row: Entry; scope: string; by: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const kind = row.action.split('.')[0] ?? ''
  const Icon = Object.hasOwn(symbols, kind) ? symbols[kind as keyof typeof symbols] : History
  const name = t(`actions.kind.${row.action.replace('.', '_')}`, { defaultValue: t('actions.unknown') })
  return <article className={styles.entry}>
    <div className={styles.symbol} data-kind={kind}><Icon size={19} /></div>
    <div className={styles.content}>
      <div className={styles.summary}>
        <h2>{name}</h2>
        <time dateTime={row.created_at}>{formatTime(row.created_at, i18n.language, profile.time_zone ?? undefined)}</time>
      </div>
      <p className={styles.meta}><bdi>{by}</bdi> · <bdi>{scope}</bdi></p>
      <div className={styles.details}>
        {row.undoable && <span className={styles.version} title={t('actions.version')}>
          v{row.before_version} <ArrowRight size={13} /> v{row.after_version}
        </span>}
        <span title={row.target_id}>{t('actions.target')} <code>{row.target_id.slice(-8)}</code></span>
        {row.run_id && <span title={row.run_id}>{t('actions.run')} <code>{row.run_id.slice(-8)}</code></span>}
      </div>
      <div className={styles.controls}>
        <Destination row={row} />
        <Reversal row={row} name={name} />
      </div>
    </div>
  </article>
}

export function ActionHistoryPage() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const user = profile.user_id
  const [actor, filter] = useState<Entry['actor'] | ''>('')
  const [scope, choose] = useState('')
  const bots = useQuery(botsQuery(user))
  const projects = useQuery(projectOptions(user))
  const feed = useInfiniteQuery({
    queryKey: [...m2Key(user), 'actions', 'list', actor, scope], retry: false,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam: cursor, signal }) => responseData(await api.GET('/v1/actions', {
      params: { query: { actor: actor || undefined, scope: scope || undefined, cursor, limit: 30 } }, signal,
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
  const rows = [...new Map(feed.data?.pages.flatMap((page) => page.items.map((row) => [row.id, row] as const))).values()]
  const names = new Map([['user:' + user, t('actions.personal')]])
  for (const project of projects.data ?? []) names.set(project.id, project.title || project.id)
  for (const bot of bots.data ?? []) names.set(bot.scope_id, bot.name)
  for (const id of [scope, ...rows.map((row) => row.scope_id)]) {
    if (id && !names.has(id)) names.set(id, id.split('/').at(-1) ?? id)
  }
  function actorName(row: Entry) {
    const name = bots.data?.find((bot) => bot.id === row.actor_id)?.name
    return row.actor === 'bot' && name ? name : t(`actions.actors.${row.actor}`)
  }
  return <section className={styles.page} aria-label={t('actions.title')}>
    <div className={styles.heading}>
      <PageTitle>{t('actions.title')}</PageTitle>
      <button className={styles.text} onClick={() => void feed.refetch()} disabled={feed.isFetching}>
        <RefreshCw size={15} />{t('actions.refresh')}
      </button>
    </div>
    <p className={styles.meta}>{t('actions.intro')}</p>
    <div className={styles.filters}>
      <select aria-label={t('actions.actor')} value={actor}
        onChange={(e) => filter(actors.find((key) => key === e.target.value) ?? '')}>
        <option value="">{t('actions.all')}</option>
        {actors.map((key) => <option key={key} value={key}>{t(`actions.actors.${key}`)}</option>)}
      </select>
      <select aria-label={t('actions.scope')} value={scope} onChange={(e) => choose(e.target.value)}>
        <option value="">{t('actions.everywhere')}</option>
        {[...names].map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </div>
    <QueryStatus {...feed} />
    {feed.isSuccess && !rows.length && <div className={styles.empty}><History size={38} />
      <h2>{t('actions.empty')}</h2><p>{t('actions.emptyHint')}</p>
    </div>}
    {!!rows.length && !feed.isError && <div className={styles.timeline} aria-label={t('actions.activity')} role="group">
      {rows.map((row) => <Activity key={row.id} row={row} scope={names.get(row.scope_id) ?? row.scope_id} by={actorName(row)} />)}
    </div>}
    {feed.hasNextPage && <button className={shared.button} disabled={feed.isFetching}
      onClick={() => void feed.fetchNextPage()}>{t('actions.more')}</button>}
  </section>
}
