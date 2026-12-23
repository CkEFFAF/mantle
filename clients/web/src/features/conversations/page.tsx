import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import type { InfiniteData } from '@tanstack/react-query'
import { Link, getRouteApi } from '@tanstack/react-router'
import { useVirtualizer } from '@tanstack/react-virtual'
import { Archive, ArrowDown, ArrowLeft, ScrollText } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { describeError, errorCode } from '../../api/errors'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { workspaceFeatures } from '../auth/features'
import { TaskPanel } from '../tasks/page'
import { HandoffButton } from '../continuity/button'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import type { ChatDraft } from '../workbench/layout'
import { botsQuery, conversationList, conversationQuery, messageKey, messagesQuery, summariesQuery, tasksQuery } from '../workbench/queries'
import type { ChatMessage, Conversation } from '../workbench/queries'
import work from '../workbench/workbench.module.css'
import { Composer } from './composer'
import { MessageItem, MessageMarkdown } from './message'
import styles from './conversation.module.css'

const route = getRouteApi('/workspace/m2/c/$conversationId')

function accessLost(error: unknown) {
  return ['not_found', 'unauthenticated', 'forbidden', 'scope_forbidden'].some((code) => errorCode(error) === code)
}

// UUIDs are ordered as 128-bit values. The messages endpoint takes an exclusive
// cursor, so a single row immediately before this bound is the hit or a miss.
function afterMessage(id: string) {
  const upper = (BigInt('0x' + id.replaceAll('-', '')) + 1n).toString(16).padStart(32, '0')
  return upper.length === 32 ? upper.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, '$1-$2-$3-$4-$5') : undefined
}

function EarlierMessage({ conversation, target }: { conversation: string; target: string }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const bots = useQuery(botsQuery(user))
  const query = useQuery({
    queryKey: [...messageKey(user, conversation), 'focus', target],
    retry: false, gcTime: 0, refetchInterval: 5_000,
    queryFn: async ({ signal }) => {
      const [row] = responseData(await api.GET('/v1/conversations/{conversation_id}/messages', {
        signal, params: { path: { conversation_id: conversation }, query: { before: afterMessage(target), limit: 1 } },
      }))
      return row?.id === target && row.conversation_id === conversation && row.status !== 'redacted' ? row : null
    },
  })
  const row = query.isFetchedAfterMount && query.isSuccess && query.data
  return <aside className={styles.earlier} aria-label={t('commands.earlier')}>
    <Link to="/c/$conversationId" params={{ conversationId: conversation }} search={{}}>{t('m2.chat.newest')}</Link>
    <QueryStatus {...query} />
    {row ? <div data-target="true"><MessageItem message={row} archived onReply={() => {}}
      bot={bots.data?.find((bot) => bot.id === row.author_id)} /></div>
      : query.isSuccess && <p role="status">{t('commands.missing')}</p>}
  </aside>
}

export function ConversationView({ id, docked = false, focus }: { id: string; docked?: boolean; focus?: string }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { connection, presence, drafts, changeDraft, watchChat } = useWorkbench()
  useEffect(() => watchChat(id), [watchChat, id])
  const here = presence[id]
  const others = here?.users.filter((peer) => !peer.self) ?? []
  const typing = others.find((peer) => peer.activity === 'typing')
  const user = profile.user_id
  const query = useQueryClient()
  const retryRead = (count: number, error: unknown) => !accessLost(error) && count < 2
  const lookup = useQuery({ ...conversationQuery(user, id), retry: retryRead })
  const features = useQuery(workspaceFeatures)
  const allBots = useQuery(botsQuery(user))
  const fetchInterval = connection === 'live' ? false : 5_000
  const feed = useInfiniteQuery({
    ...messagesQuery(user, id), enabled: lookup.data !== undefined && !accessLost(lookup.error), refetchInterval: fetchInterval, retry: retryRead,
  })
  const summaries = useQuery({
    ...summariesQuery(user, id), enabled: lookup.data !== undefined, refetchInterval: fetchInterval,
  })
  const tasks = useQuery({ ...tasksQuery(user, { conversation: id }), enabled: lookup.data !== undefined })
  const archive = useAction()
  const summaryAction = useAction()
  const [summaryRequest, setSummaryRequest] = useState<{ target: string | null } | null>(null)
  const [showSummary, setShowSummary] = useState(false)
  const [following, setFollowing] = useState(true)
  const pinned = useRef(true)
  const scroll = useRef<HTMLDivElement>(null)
  const olderViewport = useRef<{ size: number; top: number } | null>(null)
  // The virtualizer re-renders while scrolling. Rebuild the history index only
  // when a page changes. Later copies of a message replace older page data.
  const pages = feed.data?.pages
  const { byId, messages } = useMemo(() => {
    const byId = new Map<string, ChatMessage>()
    for (const page of [...(pages ?? [])].reverse()) {
      for (const message of page) byId.set(message.id, message)
    }
    return { byId, messages: [...byId.values()] }
  }, [pages])
  const itemKey = useCallback((index: number) => messages[index]?.id ?? index, [messages])
  const replyTo = useCallback((value: ChatMessage) => {
    changeDraft(id, (draft) => ({ ...draft, replyTo: value.id, key: undefined }))
  }, [changeDraft, id])
  const last = messages.at(-1)
  const botList = allBots.data?.filter((bot) => lookup.data?.bot_ids.includes(bot.id)) ?? []

  const rows = useVirtualizer({
    count: messages.length,
    getScrollElement: () => scroll.current,
    estimateSize: () => 118,
    getItemKey: itemKey,
    overscan: 8,
  })

  useLayoutEffect(() => {
    const previous = olderViewport.current
    if (previous && scroll.current && !feed.isFetchingNextPage) {
      scroll.current.scrollTop = previous.top + rows.getTotalSize() - previous.size
      olderViewport.current = null
    } else if (last && pinned.current) {
      rows.scrollToIndex(messages.length - 1, { align: 'end' })
    }
  }, [last, messages.length, feed.isFetchingNextPage, rows])

  const positioned = useRef<string | undefined>(undefined)
  const targetIndex = useMemo(() => focus ? messages.findIndex((message) => message.id === focus) : -1,
    [messages, focus])
  useEffect(() => {
    if (!focus || positioned.current === focus) return
    if (targetIndex >= 0) {
      pinned.current = false
      rows.scrollToIndex(targetIndex, { align: 'center' })
      positioned.current = focus
    }
  }, [focus, targetIndex, rows])

  async function loadOlder() {
    if (!scroll.current || olderViewport.current) return
    pinned.current = false
    olderViewport.current = { size: rows.getTotalSize(), top: scroll.current.scrollTop }
    await feed.fetchNextPage()
  }

  function onScroll() {
    const viewport = scroll.current
    if (!viewport) return
    const nearEnd = viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 104
    pinned.current = nearEnd
    setFollowing(nearEnd)
  }

  async function post(draft: ChatDraft, key: string) {
    const sent = responseData(await api.POST('/v1/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: id } },
      headers: { 'Idempotency-Key': key },
      body: { content: [{ type: 'text', text: draft.text }], reply_to: draft.replyTo, new_topic: false },
    }))
    pinned.current = true
    query.setQueryData<InfiniteData<ChatMessage[]>>(messageKey(user, id), (data) => {
      if (!data || data.pages.some((page) => page.some((message) => message.id === sent.id))) return data
      const [latest, ...older] = data.pages
      return { ...data, pages: [[...(latest ?? []), sent].sort((a, b) => a.id.localeCompare(b.id)), ...older] }
    })
    void query.invalidateQueries({ queryKey: messageKey(user, id) })
    void query.invalidateQueries({ queryKey: conversationList(user).queryKey })
  }

  async function requestSummary() {
    const result = responseData(await api.POST('/v1/conversations/{conversation_id}/summaries', {
      params: { path: { conversation_id: id } },
    }))
    setSummaryRequest({ target: result.queued ? result.upto_message_id : null })
    setShowSummary(true)
    void query.invalidateQueries({ queryKey: summariesQuery(user, id).queryKey })
  }

  function changeArchive(conversation: Conversation) {
    void archive.action(async () => {
      const updated = responseData(await api.PATCH('/v1/conversations/{conversation_id}', {
        params: { path: { conversation_id: id } },
        body: { version: conversation.version, archived: !conversation.archived_at },
      }))
      query.setQueryData(conversationQuery(user, id).queryKey, updated)
      void query.invalidateQueries({ queryKey: conversationList(user).queryKey })
    })
  }

  const conversation = lookup.data
  const denied = [lookup.error, feed.error].find(accessLost)
  if (denied) return <div className={work.page}>
    <ActionError error={describeError(denied, t)} />
    <Link to="/">{t('m2.back')}</Link>
  </div>
  if (!conversation) return <div className={work.page}><QueryStatus {...lookup} />
    {lookup.isError && <Link to="/">{t('m2.back')}</Link>}</div>
  const archived = Boolean(conversation.archived_at)
  const summary = summaries.data?.[0]
  const summaryTarget = summaryRequest?.target
  const summaryPending = summaryTarget != null && (!summary || summary.upto_message_id < summaryTarget)

  return <div className={docked ? styles.docked : `${work.content} ${styles.layout}`}>
    <section className={`${work.panel} ${styles.chat}`} aria-label={t('m2.conversations')}>
      <header className={work.panelHeader}>
        <div className={styles.chatTitle}>
          <Link to="/" aria-label={t('m2.back')} className={work.iconButton}><ArrowLeft size={17} /></Link>
          <BotAvatar bot={botList[0]} />
          <div>
            <h1>{conversation.title || t('m2.unnamed')}</h1>
            {botList.length > 0 && <span>{botList.map((bot) => {
              const stage = here?.bots.find((active) => active.id === bot.id)?.stage
              return stage ? bot.name + ' · ' + t('continuity.stages.' + stage) : bot.name
            }).join(' · ')}</span>}
            {others.length > 0 && <span style={{ display: 'block' }}>{typing ? t('continuity.typing', { cursor: typing.cursor ?? 0 }) : t('continuity.here', { count: others.length })}</span>}
          </div>
        </div>
        <div className={work.buttonRow}>
          {!archived && <HandoffButton className={work.iconButton} source={{ kind: 'conversation', id, name: conversation.title || t('m2.unnamed') }} />}
          <button type="button" className={work.iconButton} aria-label={t('m2.chat.summary')}
            title={t('m2.chat.summary')} aria-expanded={showSummary} onClick={() => setShowSummary(!showSummary)}>
            <ScrollText size={17} />
          </button>
          <button type="button" className={work.iconButton}
            aria-label={t(archived ? 'm2.chat.unarchive' : 'm2.chat.archive')}
            title={t(archived ? 'm2.chat.unarchive' : 'm2.chat.archive')}
            disabled={archive.busy} onClick={() => changeArchive(conversation)}><Archive size={17} /></button>
        </div>
      </header>
      <ActionError error={archive.error} />
      {showSummary && <div className={styles.summary}>
        <div className={work.buttonRow}>
          <strong>{t('m2.chat.summary')}</strong>
          {!archived && <button type="button" className={shared.button} disabled={summaryAction.busy}
            onClick={() => { void summaryAction.action(requestSummary) }}>{t('m2.chat.requestSummary')}</button>}
          {summaryRequest && <small role="status">{t(summaryPending ? 'm2.chat.summaryQueued' : 'm2.chat.summaryReady')}</small>}
        </div>
        <ActionError error={summaryAction.error} />
        <QueryStatus {...summaries} />
        {summary ? <MessageMarkdown text={summary.content} /> : summaries.data && <p>{t('m2.chat.emptySummary')}</p>}
      </div>}
      {focus && targetIndex < 0 && feed.isSuccess && feed.isFetchedAfterMount && (feed.hasNextPage
        ? <EarlierMessage conversation={id} target={focus} />
        : <div className={styles.pageOld} role="status">{t('commands.missing')}</div>)}
      {feed.hasNextPage && <div className={styles.pageOld}>
        <button type="button" className={shared.button} disabled={feed.isFetchingNextPage}
          onClick={() => { void loadOlder() }}>{t('m2.chat.old')}</button>
      </div>}
      <div className={styles.feed} ref={scroll} onScroll={onScroll} aria-label={t('m2.conversations')} tabIndex={0}>
        <QueryStatus {...feed} />
        {feed.data && messages.length === 0 && <div className={styles.welcome}>
          <BotAvatar bot={botList[0]} large /><p>{t('m2.noMessages')}</p>
        </div>}
        {messages.length > 0 && <div className={styles.virtualList} style={{ height: rows.getTotalSize() }}>
          {rows.getVirtualItems().map((row) => {
            const message = messages[row.index]
            if (!message) return null
            return <div className={styles.virtualRow} data-target={focus === message.id || undefined} key={row.key} data-index={row.index}
              ref={rows.measureElement} style={{ transform: `translateY(${row.start}px)` }}>
              <MessageItem
                message={message}
                bot={allBots.data?.find((bot) => bot.id === message.author_id)}
                parent={message.reply_to ? byId.get(message.reply_to) : undefined}
                archived={archived}
                onReply={replyTo}
              />
            </div>
          })}
        </div>}
      </div>
      {!following && messages.length > 0 && <button type="button" className={styles.jump} onClick={() => {
        pinned.current = true
        rows.scrollToIndex(messages.length - 1, { align: 'end' })
      }}><ArrowDown size={14} />{t('m2.chat.newest')}</button>}
      {archived ? <p className={styles.archived}>{t('m2.chat.archived')}</p> :
        <Composer id={id} bots={botList} tasks={tasks.data ?? []} onPost={post} onSummary={requestSummary}
          reply={byId.get(drafts[id]?.replyTo ?? '')} />}
    </section>
    {!docked && <aside className={styles.taskSide}>
      {features.data?.approvals && botList.length > 0
        ? <Suspense><ChatSidebar key={id} bots={botList} /></Suspense>
        : <TaskPanel filter={{ conversation: id }} compact />}
    </aside>}
  </div>
}

export function ConversationPage() {
  const { conversationId } = route.useParams()
  const { focus } = route.useSearch()
  return <ConversationView key={conversationId + (focus ?? '')} id={conversationId} focus={focus} />
}

const ChatSidebar = lazy(() => import('../panels/sidebar'))
