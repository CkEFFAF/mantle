import { useInfiniteQuery } from '@tanstack/react-query'
import { ArrowUp, FolderOpen } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { QueryStatus } from '../../ui/workspace'
import { readRange, snapshot } from '../viewers/source'
import { m2Key } from '../workbench/queries'
import type { LibraryItem } from '../../panels/library-upload'

const supported = /\.(md|markdown|txt|json|csv|tsv|rst)$/i
const maxBytes = 2 * 1024 * 1024

export default function Library({ user, zh, preview }: {
  user: string; zh: boolean; preview: (title: string, text: string) => void
}) {
  const scope = 'user:' + user
  const [folders, open] = useState<LibraryItem[]>([])
  const [item, pick] = useState('')
  const [busy, wait] = useState(false)
  const [error, warn] = useState('')
  const request = useRef<AbortController>(null)
  const parent = folders.at(-1)
  useEffect(() => () => request.current?.abort(), [])
  const query = useInfiniteQuery({
    queryKey: [...m2Key(user), 'study-materials', parent?.id],
    initialPageParam: undefined as string | undefined, gcTime: 0,
    queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/v1/library', {
      signal, params: { query: { scope_id: scope, parent_id: parent?.id ?? null, trash: false, cursor: pageParam, limit: 50 } },
    })),
    getNextPageParam: page => page.next_cursor ?? undefined,
  })
  const options = query.data?.pages.flatMap(page => page.items).filter(row =>
    row.scope_id === scope && !row.deleted_at && (row.kind === 'folder' ||
      row.kind === 'file' && row.current_version_id && supported.test(row.name))) ?? []
  const selected = options.find(row => row.id === item)
  function navigate(next: LibraryItem[]) {
    pick(''); open(next); warn('')
  }
  async function read() {
    if (!selected) return
    if (selected.kind === 'folder') return navigate([...folders, selected])
    if (!selected.current_version_id) return
    const ctl = new AbortController()
    request.current = ctl
    wait(true); warn('')
    try {
      const file = await snapshot({ name: selected.name, item: selected.id, revision: selected.current_version_id }, ctl.signal)
      if (file.size > maxBytes) {
        warn(zh ? '超过 2 MB，请改用粘贴节选' : 'Over 2 MB. Paste an excerpt instead.')
        return
      }
      const bytes = await readRange(file, 0, file.size, ctl.signal)
      ctl.signal.throwIfAborted()
      const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes).trim()
      if (!text || text.includes('\0')) throw Error()
      if (text.length > 20000) {
        warn(zh ? '超过 2 万字，请改用粘贴节选' : 'Over 20,000 characters. Paste an excerpt instead.')
        return
      }
      preview(selected.name, text)
    } catch {
      if (!ctl.signal.aborted) warn(zh ? '请检查文件版本和 UTF-8 文本格式' : 'Check the file version and UTF-8 format')
    } finally { if (!ctl.signal.aborted) wait(false) }
  }
  return <header>
    {parent && <button disabled={busy} onClick={() => navigate(folders.slice(0, -1))}><ArrowUp size={14} />{parent.name}</button>}
    <select value={item} disabled={busy} aria-label={zh ? '个人资料库' : 'Personal library'}
      onChange={e => { pick(e.target.value); warn('') }}>
      <option value="">{zh ? '选择文件夹或文本文件' : 'Choose a folder or text file'}</option>
      {options.map(row => <option key={row.id} value={row.id}>{row.name}{row.kind === 'folder' && '/'}</option>)}
    </select>
    <QueryStatus {...query} />
    {query.hasNextPage && <button disabled={query.isFetchingNextPage}
      onClick={() => void query.fetchNextPage()}>{zh ? '加载更多' : 'More'}</button>}
    <button disabled={!selected || busy} onClick={() => void read()}><FolderOpen size={14} />
      {selected?.kind === 'folder' ? zh ? '打开文件夹' : 'Open folder' : zh ? '预览文字' : 'Preview text'}</button>
    {error ? <span role="alert">{error}</span> : <span>UTF-8 · TXT / MD / JSON / CSV / TSV / RST</span>}
  </header>
}
