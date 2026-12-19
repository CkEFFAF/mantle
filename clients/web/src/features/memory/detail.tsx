import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Clock3, Copy, Fingerprint, History, Pencil, RotateCcw, ThumbsUp, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { Confirm, Editor } from './actions'
import { CaseEditor } from './evaluations'
import { feedback, formatDate, memoryKey, readDetail, scopeName, undo, undoOptions, useMemoryAction } from './data'
import type { Detail, Line, Scope } from './data'
import styles from './memory.module.css'

export function Evidence({ user, episode, line }: { user: string; episode: string; line?: Line }) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const detail = useQuery({
    queryKey: [...memoryKey(user), 'episode', episode],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/episodes/{episode_id}', {
      params: { path: { episode_id: episode } }, signal,
    })),
    enabled: open, retry: false, gcTime: 0,
  })
  const cited = new Set(line?.evidence.map((item) => item.message_id))
  const messages = detail.data?.messages.filter((message) => !cited.size || cited.has(message.id))
  return <details onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{t('memory.evidence')}{cited.size ? ` (${cited.size})` : ''}</summary>
    {open && <div className={styles.source}>
      <QueryStatus {...detail} />
      {!detail.isError && detail.data && <>
        <strong>{t(`memory.source.${detail.data.source_kind}`)}</strong>
        {detail.data.trust === 'untrusted' && <small> · {t('memory.trust.untrusted')}</small>}
        <p>{detail.data.summary}</p>
        {messages?.map((message) => <blockquote key={message.id}>
          <small>{message.role} · {formatDate(message.created_at, i18n.language)} · {t(`memory.trust.${message.trust}`)}</small>
          <p>{message.text}</p>
        </blockquote>)}
        {cited.size > (messages?.length ?? 0) && <p>{t('memory.unavailable')}</p>}
      </>}
    </div>}
  </details>
}

function Trace({ user, id, memory }: { user: string; id: string; memory: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const trace = useQuery({
    queryKey: [...memoryKey(user), 'trace', id],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/runs/{run_id}/context', {
      params: { path: { run_id: id } }, signal,
    })),
    enabled: open, retry: false, gcTime: 0,
  })
  return <details onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{t('memory.trace')}</summary>
    {open && <div className={styles.source}>
      <QueryStatus {...trace} />
      {!trace.isError && trace.data && <>
        <small>{t('memory.run')} · {id}</small>
        <p>{t('memory.totalTokens', { count: trace.data.tokens })}</p>
        <ol className={styles.blocks}>
          {trace.data.blocks.map((piece, index) => <li key={index} data-current={piece.id === memory}>
            <span>{t(`memory.block.${piece.block}`)} · {t(`memory.kind.${piece.kind}`)}</span>
            <span>{piece.tokens} tokens</span>
          </li>)}
        </ol>
      </>}
    </div>}
  </details>
}

function Why({ user, item }: { user: string; item: Detail }) {
  const { t, i18n } = useTranslation()
  const use = item.latest_use
  return <section>
    <h3><Fingerprint />{t('memory.why')}</h3>
    {use ? <>
      <p>{t(`memory.whyBlock.${use.block}`)}</p>
      <p className={styles.muted}>{formatDate(use.created_at, i18n.language)} · {use.tokens} tokens
        {use.score != null && <> · {t('memory.score')} {use.score.toFixed(3)}</>}</p>
      <Trace user={user} id={use.run_id} memory={item.id} />
    </> : <p className={styles.muted}>{t(item.use_count ? 'memory.noTrace' : 'memory.unused')}</p>}
  </section>
}

function Timeline({ user, item, canChange }: { user: string; item: Detail; canChange: boolean }) {
  const { t, i18n } = useTranslation()
  return <section>
    <h3><History />{t('memory.history')}</h3>
    {item.lineage.length === 0 && <p className={styles.muted}>{t('memory.noHistory')}</p>}
    <ol className={styles.timeline}>
      {item.lineage.map((line) => {
        const actor = typeof line.actor.kind === 'string' ? line.actor.kind : 'unknown'
        const before = line.before?.content
        const after = line.after.content
        return <li key={line.id}>
          <div className={styles.spread}>
            <strong>{t(`memory.op.${line.operation}`)}{line.undone_by && ` · ${t('memory.undone')}`}</strong>
            <small>{formatDate(line.created_at, i18n.language)}</small>
          </div>
          <p className={styles.muted}>{t(`memory.actor.${actor}`, { defaultValue: t('memory.actor.unknown') })}</p>
          {typeof before === 'string' && before !== after && <p className={styles.previous}>{before}</p>}
          {typeof after === 'string' && after && after !== item.content && <p>{after}</p>}
          {line.episode_id && <Evidence user={user} episode={line.episode_id} line={line} />}
          {canChange && <div className={styles.actions}>
            {undoOptions(line, item).map((target) => <Confirm key={target.target} user={user}
              label={t(`memory.undo.${target.target}`)} description={t(`memory.undoHint.${target.target}`)}
              work={() => undo(target)}><RotateCcw /></Confirm>)}
          </div>}
        </li>
      })}
    </ol>
  </section>
}

function ItemActions({ user, item, edit }: { user: string; item: Detail; edit: () => void }) {
  const { t } = useTranslation()
  const state = useMemoryAction(user)
  if (item.status !== 'active') return null
  return <>
    <div className={styles.actions}>
      <button className={styles.control} onClick={edit}><Pencil />{t('memory.edit')}</button>
      <button className={styles.control} disabled={state.busy} onClick={() => state.run(() => feedback(item, 'useful'))}>
        <ThumbsUp />{t('memory.useful')}
      </button>
      <Confirm user={user} label={t('memory.stale')} description={t('memory.staleHint')}
        work={() => feedback(item, 'stale')}><Clock3 /></Confirm>
      <Confirm user={user} label={t('memory.wrong')} description={t('memory.wrongHint')}
        work={() => feedback(item, 'wrong')} danger />
      <Confirm user={user} label={t('memory.forget')} description={t('memory.forgetHint')}
        work={async () => requireOk(await api.DELETE('/v1/memory/{memory_id}', {
          params: { path: { memory_id: item.id }, query: { version: item.version } },
        }))} danger><Trash2 /></Confirm>
    </div>
    <ActionError error={state.error} />
    {state.notice && <small role="status">{state.notice}</small>}
    {item.owner_kind === 'user' && item.owner_id === user && <CaseEditor user={user} memory={item.id} />}
  </>
}

export function MemoryDetail({ user, id, scopes, back, edit, readOnly }: {
  user: string; id: string; scopes: Scope[]; back: () => void; edit: (item: Detail) => void; readOnly?: boolean
}) {
  const { t, i18n } = useTranslation()
  const detail = useQuery({
    queryKey: [...memoryKey(user), 'detail', id],
    queryFn: ({ signal }) => readDetail(id, signal),
    gcTime: 0, retry: false,
  })
  const item = detail.data
  const [copying, copy] = useState<string>()
  const canChange = !readOnly && item?.owner_kind === 'user' && item.owner_id === user
  const eligible = canChange && item?.status === 'active' && item.trust !== 'untrusted'
  const revision = item?.id + ':' + item?.version
  const zh = i18n.language.startsWith('zh')
  const entry = scopes.find(row => row.id === item?.scope_id)
  const projects = scopes.filter(row => row.members && (entry?.bot?.projects.includes(row.id) || item?.scope_id === 'user:' + user))
  return <article className={styles.detail} aria-label={t('memory.details')}>
    <button className={styles.back} onClick={back}><ArrowLeft />{t('memory.back')}</button>
    <QueryStatus {...detail} />
    {!detail.isError && item && <>
      <section>
        <div className={styles.spread}>
          <span className={styles.tier} data-tier={item.tier}>{t(`memory.tier.${item.tier}`)}</span>
          <small>{t(`memory.kind.${item.kind}`)} · {scopeName(item.scope_id, scopes)} · {t('memory.states.' + item.status)}</small>
        </div>
        <h2>{item.status === 'deleted' ? t('memory.removed') : item.content}</h2>
        <p className={styles.muted}>{t('memory.uses', { count: item.use_count })} · {t(`memory.trust.${item.trust}`)} · v{item.version}</p>
        {item.valid_until && <p className={styles.muted}>{t('memory.validUntil')} {formatDate(item.valid_until, i18n.language)}</p>}
        {entry?.members && <div className={styles.audience}>
          <strong>{zh ? '项目共享' : 'Shared with project bots'}</strong>
          <span>{entry.members.map(bot => bot.name).join(' · ') || (zh ? '项目尚无成员' : 'No bots in this project')}</span>
        </div>}
        {eligible && projects.length > 0 &&
          <button className={styles.control} onClick={() => copy(revision)}><Copy />{zh ? '复制到项目' : 'Copy to project'}</button>}
        {eligible && projects.length > 0 && copying === revision && <Editor key={revision} user={user}
          copy={item} scopes={projects} close={() => copy(undefined)} />}
        {canChange && <ItemActions key={item.version} user={user} item={item} edit={() => edit(item)} />}
        {item.episode_id && !item.lineage.some((line) => line.episode_id === item.episode_id) &&
          <Evidence user={user} episode={item.episode_id} />}
      </section>
      <Why user={user} item={item} />
      <Timeline user={user} item={item} canChange={canChange} />
    </>}
  </article>
}
