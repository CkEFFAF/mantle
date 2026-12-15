import { InfiniteQueryObserver, QueryClient, QueryObserver, onlineManager } from '@tanstack/react-query'
import type { InfiniteData } from '@tanstack/react-query'
import { expect, test, vi } from 'vitest'
import { messageKey } from './queries'
import type { ChatMessage } from './queries'
import { messageRefresher } from './realtime'
import { queryRefresher } from '../../realtime/query-refresher'

function pageOf(text: string): InfiniteData<ChatMessage[]> {
  const message: ChatMessage = {
    id: 'assistant', conversation_id: 'conversation', thread_id: null,
    author_kind: 'bot', author_id: 'bot', role: 'assistant', content: [{ type: 'text', text }],
    task_id: null, run_id: null, reply_to: null, status: 'streaming', trust: 'internal',
    created_at: '2026-01-01T00:00:00Z', edited_at: null,
  }
  return { pages: [[message]], pageParams: [null] }
}

function cachedHistory() {
  const query = new QueryClient()
  const key = messageKey('viewer', 'conversation')
  const reads: { signal: AbortSignal; finish: (messages: InfiniteData<ChatMessage[]>) => void }[] = []
  query.setQueryData(key, pageOf('cached'))
  const observer = new QueryObserver(query, {
    queryKey: key,
    staleTime: Infinity,
    retry: false,
    queryFn: ({ signal }) => new Promise<InfiniteData<ChatMessage[]>>((finish) => reads.push({ signal, finish })),
  })
  const unsubscribe = observer.subscribe(() => {})
  return { query, key, reads, observer, unsubscribe }
}

test('lets an older history read finish and follows it with one current read', async () => {
  const { query, key, reads, observer, unsubscribe } = cachedHistory()
  const history = messageRefresher(query, 'viewer')
  try {
    const olderRead = observer.refetch()
    const active = history.delta('conversation', {
      channel: 'conversation:conversation', cursor: '1.1', type: 'message.delta',
      payload: { message_id: 'assistant', start: 6, end: 12 }, delta: ' reply',
    })
    expect(query.getQueryData(key)).toEqual(pageOf('cached'))
    await history.request('conversation')
    await history.request('conversation')
    expect(reads).toHaveLength(1)
    expect(reads[0]?.signal.aborted).toBe(false)

    reads[0]?.finish(pageOf('earlier snapshot'))
    await olderRead
    await vi.waitFor(() => expect(reads).toHaveLength(2))
    reads[1]?.finish(pageOf('complete reply'))
    await active
    expect(query.getQueryData(key)).toEqual(pageOf('complete reply'))
    expect(reads).toHaveLength(2)
  } finally {
    unsubscribe()
    query.clear()
  }
})

test('drops a pending refresh when conversation access is revoked', async () => {
  const { query, key, reads, unsubscribe } = cachedHistory()
  const history = messageRefresher(query, 'viewer')
  try {
    const active = history.request('conversation')
    await history.request('conversation')
    history.forget('conversation')
    query.removeQueries({ queryKey: key })
    reads[0]?.finish(pageOf('earlier snapshot'))
    await active
    expect(reads).toHaveLength(1)
    expect(query.getQueryData(key)).toBeUndefined()
  } finally {
    unsubscribe()
    query.clear()
  }
})

test('refreshes the latest messages after pagination takes over a read', async () => {
  const query = new QueryClient()
  const key = messageKey('viewer', 'conversation')
  const reads: { page: number; signal: AbortSignal; finish: (messages: ChatMessage[]) => void }[] = []
  query.setQueryData(key, { ...pageOf('cached'), pageParams: [0] })
  const observer = new InfiniteQueryObserver(query, {
    queryKey: key,
    initialPageParam: 0,
    getNextPageParam: (_page, _pages, number) => number === 0 ? 1 : undefined,
    staleTime: Infinity,
    retry: false,
    queryFn: ({ pageParam, signal }) => new Promise<ChatMessage[]>((finish) => {
      reads.push({ page: pageParam, signal, finish })
    }),
  })
  const unsubscribe = observer.subscribe(() => {})
  const history = messageRefresher(query, 'viewer')
  try {
    const active = history.request('conversation')
    const older = observer.fetchNextPage()
    expect(reads.map(({ page }) => page)).toEqual([0, 1])
    expect(reads[0]?.signal.aborted).toBe(true)
    reads[1]?.finish([])
    await older
    await vi.waitFor(() => expect(reads[2]?.page).toBe(0))
    reads[2]?.finish(pageOf('latest').pages[0] ?? [])
    await vi.waitFor(() => expect(reads[3]?.page).toBe(1))
    reads[3]?.finish([])
    await active
    expect(query.getQueryData<InfiniteData<ChatMessage[]>>(key)?.pages[0])
      .toEqual(pageOf('latest').pages[0])
  } finally {
    unsubscribe()
    query.clear()
  }
})

test('rereads after an older paused request resumes', async () => {
  const { query, key, reads, observer, unsubscribe } = cachedHistory()
  const history = messageRefresher(query, 'viewer')
  const wasOnline = onlineManager.isOnline()
  query.mount()
  try {
    onlineManager.setOnline(false)
    const older = observer.refetch()
    expect(query.getQueryState(key)?.fetchStatus).toBe('paused')
    const active = history.request('conversation')
    onlineManager.setOnline(true)

    await vi.waitFor(() => expect(reads).toHaveLength(1))
    reads[0]?.finish(pageOf('earlier snapshot'))
    await older
    await vi.waitFor(() => expect(reads).toHaveLength(2))
    reads[1]?.finish(pageOf('latest'))
    await active
    expect(query.getQueryData(key)).toEqual(pageOf('latest'))
  } finally {
    unsubscribe()
    query.clear()
    query.unmount()
    onlineManager.setOnline(wasOnline)
  }
})

test('coalesces events during the first sidebar read and follows it with one new snapshot', async () => {
  const query = new QueryClient()
  const panels = queryRefresher(query)
  const key = ['viewer', 'user', 'm2', 'sidebar', 'bot']
  const reads: ((text: string) => void)[] = []
  const observer = new QueryObserver(query, {
    queryKey: key, retry: false,
    queryFn: () => new Promise<string>(resolve => reads.push(resolve)),
  })
  const stop = observer.subscribe(() => {})
  try {
    const subscribed = panels.request(key)
    void panels.request(key)
    void panels.request(key)
    expect(reads).toHaveLength(1)
    reads[0]?.('waiting')
    await vi.waitFor(() => expect(reads).toHaveLength(2))
    reads[1]?.('done')
    await subscribed
    expect(observer.getCurrentResult().data).toBe('done')
    expect(reads).toHaveLength(2)
  } finally {
    stop()
    panels.close()
    query.clear()
  }
})
