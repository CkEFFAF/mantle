import { useQueries, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { CircleHelp } from 'lucide-react'
import { variant } from '../surfaces/desk'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useViewer } from '../auth/viewer'
import { useWorkbench } from '../workbench/layout'
import { conversationQuery } from '../workbench/queries'
import type { Bot, Conversation } from '../workbench/queries'
import { panelKey, readDevice, readRecord, scopeFor } from '../../panels/api'
import type { OwnedDevice, RecordRow, WorkspaceData } from '../../panels/contract'
import { studyPanel, StudyTab } from '../learning/panels'
import { PanelHost } from '../../panels/host'
import { fixedPanels, panelRegistry } from '../../panels/registry'
import styles from './layouts.module.css'

export type Context = WorkspaceData

export function PanelIcon({ id, ctx }: { id: string; ctx?: Context }) {
  const Icon = (ctx && variant(ctx, id, false)?.icon) ?? panelRegistry.resolve(id)?.definition.icon ?? CircleHelp
  return <Icon aria-hidden size={16} />
}

export function inContext(chat: Conversation, scope?: string, bot?: Bot) {
  return !chat.archived_at && (!scope || chat.scope_id === scope || !!bot && chat.bot_ids.includes(bot.id))
}

export function allowed(ctx: Context, key: string) {
  const match = panelRegistry.resolve(key)
  if (!match || (match.definition.feature === 'memory' && !ctx.memory)) return false
  if (match.definition.id === 'chat') return ctx.chats.some((chat) => chat.id === match.params.id)
  return !match.params.id || !!ctx.targets?.has(key)
}

export function options(ctx: Context) {
  return [
    ...fixedPanels.filter((id) => allowed(ctx, id)),
    ...ctx.chats.map((chat) => 'chat:' + chat.id),
    ...(ctx.targets?.keys() ?? []),
  ]
}

export function useLabel(ctx: Context) {
  const { t, i18n } = useTranslation()
  return (id: string) => {
    const match = panelRegistry.resolve(id)
    if (ctx.pending?.has(id)) return t('loading')
    if (!match || !allowed(ctx, id)) return t('layouts.unavailable')
    if (match.definition.id === 'chat') {
      return ctx.chats.find((entry) => entry.id === match.params.id)?.title || t('m2.unnamed')
    }
    const target = ctx.targets?.get(id)
    if (target) return 'name' in target ? target.name : target.title || t(match.definition.title)
    if (ctx.studio && ctx.space === 'research' && id === 'experiments') return i18n.language.startsWith('zh') ? '实验记录' : 'Experiments'
    return variant(ctx, id, i18n.language.startsWith('zh'))?.name ?? t(match.definition.title)
  }
}

export function Unavailable() {
  const { t } = useTranslation()
  return <div className={styles.center}><p role="status">{t('layouts.unavailable')}</p>
    <Link to="/workspace">{t('layouts.return')}</Link>
  </div>
}

export function Panel({ id, ctx, open }: { id: string; ctx: Context; open?: (id: string) => void }) {
  const { t } = useTranslation()
  if (ctx.pending?.has(id)) return <p role="status">{t('loading')}</p>
  const match = panelRegistry.resolve(id)
  if (!match || !allowed(ctx, id)) return <Unavailable />
  const study = ctx.space === 'learning' && studyPanel(id, true)
  if (study) return <StudyTab key={id} view={study.view} />
  return <PanelHost key={id} id={id} workspace={ctx} {...match} open={open} />
}

export function usePanelChanges(scope: string | undefined, focus?: (id: string) => void) {
  const user = useViewer().profile.user_id
  const scopeId = scope ?? 'user:' + user
  const { panelEvents } = useWorkbench()
  const client = useQueryClient()
  useEffect(() => {
    const controller = new AbortController()
    const subscription = panelEvents.scoped(scopeId)({}, (event) => {
      if (event.type.startsWith('record.') || event.type.startsWith('ref.')) {
        void client.invalidateQueries({ queryKey: panelKey(user, scopeId) })
      }
      if (focus && event.type === 'ui.focus' && event.recordId) {
        void readRecord(user, scopeId, event.recordId, controller.signal).then((row) => {
          if (!controller.signal.aborted) focus((row.type === 'note' ? 'documents:' : 'records:') + row.id)
        }).catch(() => { /* A stale or inaccessible event cannot open a panel. */ })
      }
    })
    return () => { controller.abort(); subscription.unsubscribe() }
  }, [client, focus, panelEvents, scopeId, user])
}

// Old chats can be outside the recent list. Other resource links always resolve
// through the user's API before exposing a label or mounting a component.
export function usePanelAccess(ctx: Context, ids: string[]) {
  const user = useViewer().profile.user_id
  const { t } = useTranslation()
  const scope = scopeFor(user, ctx.scope, ctx.bot?.id)
  const matches = [...new Set(ids)].flatMap((key) => {
    const match = panelRegistry.resolve(key)
    if (!match?.params.id || allowed(ctx, key)) return []
    return [{ key, id: match.params.id, kind: match.definition.id }]
  })
  const missing = matches.filter((item) => item.kind === 'chat')
  const chats = useQueries({
    queries: missing.map(({ id }) => ({ ...conversationQuery(user, id), retry: false })),
  })
  const resources = matches.filter((item) => item.kind !== 'chat')
  const entries = useQueries({ queries: resources.map(({ key, kind, id }) => ({
    queryKey: [...panelKey(user, scope.id), 'target', key],
    queryFn: async ({ signal }: { signal: AbortSignal }) => kind === 'files'
      ? readDevice(id, signal) : readRecord(user, scope.id, id, signal),
    retry: false, gcTime: 0, refetchOnMount: 'always' as const,
    refetchInterval: kind === 'files' ? 15_000 : false as const,
  })) })
  const targets = new Map<string, RecordRow | OwnedDevice>()
  entries.forEach((entry, index) => {
    const target = resources[index]
    const row = entry.data
    if (!target || !row || entry.isError || !entry.isFetchedAfterMount) return
    if (target.kind === 'documents' && (!('type' in row) || row.type !== 'note')) return
    targets.set(target.key, row)
  })
  const pending = new Set<string>()
  const requested = [...missing, ...resources]
  const requests = [...chats, ...entries]
  requests.forEach((query, index) => {
    const target = requested[index]
    if (target && (query.isPending || (!query.isFetchedAfterMount && query.isFetching))) pending.add(target.key)
  })
  const resolved = { ...ctx, pending, targets, chats: [...ctx.chats] }
  for (const query of chats) {
    const chat = query.data
    if (!chat || query.isError || !inContext(chat, ctx.scope, ctx.bot)) continue
    if (ctx.space === 'research' && !ctx.scope) continue
    if (ctx.space === 'daily' && (chat.scope_id !== 'user:' + user || chat.kind !== 'direct'
      || !chat.bot_ids.every(id => ctx.bots.some(bot => bot.id === id)))) continue
    resolved.chats.push(chat)
  }
  return { resolved, waiting: pending.size > 0 && <p role="status">{t('loading')}</p> }
}
