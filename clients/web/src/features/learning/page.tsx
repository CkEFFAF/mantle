import { useQuery } from '@tanstack/react-query'
import { Link, useBlocker, useNavigate, useSearch } from '@tanstack/react-router'
import * as Dialog from '@radix-ui/react-dialog'
import { FilePlus2, LibraryBig, MessagesSquare, Upload, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { ReactNode } from 'react'
import shared from '../../ui/workspace.module.css'
import { QueryStatus } from '../../ui/workspace'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useViewer } from '../auth/viewer'
import type { Workspace } from '../layouts/data'
import { restoreWorkspaceView, workspaceDialogIsOpen } from '../layouts/display'
import { useWorkbench } from '../workbench/layout'
import { conversationList, m2Key } from '../workbench/queries'
import Library from './library'
import { check, load, writer } from './storage'
import type { State } from './storage'
import { Study, studyIds } from './panels'
import type { Catalog, View } from './panels'
import styles from './learning.module.css'

type Props = { store?: Workspace; children: ReactNode }
function Reader({ data, user, store, children }: Props & { data: Awaited<ReturnType<typeof load>>; user: string }) {
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [save] = useState(() => writer(user, data.row))
  const navigate = useNavigate()
  const { search, recent } = useWorkbench()
  const route = useSearch({ strict: false })
  const [course, chooseCourse] = useState('')
  function browse(panel: string, id = '') {
    chooseCourse(id)
    if (store) store.getState().open(panel)
    else void navigate({ to: '/workspace', search: { space: 'learning', open: panel } })
  }
  const [catalog, setCatalog] = useState<Catalog>()
  const ports = useRef(new Map<View, MessagePort>())
  const requests = useRef(new Map<View, unknown>())
  const positions = useRef(new Map<View, unknown>())
  const revision = useRef(0)
  const queued = useRef<State>(null)
  const last = useRef<State>(data.state)
  const saving = useRef(false)
  const [status, setStatus] = useState('')
  const [failed, setFailed] = useState(false)
  const [source, show] = useState<'chat' | 'library' | 'menu'>()
  useEffect(() => {
    if (catalog) recent.course = catalog.items.find(item => item.id === catalog.topic)?.name
  }, [catalog, recent])
  useEffect(() => {
    if (!store || (route.tool !== 'import' && route.tool !== 'review')) return
    if (route.tool === 'import') show('menu')
    else {
      const payload = { type: 'action', action: 'review' }
      const graph = ports.current.get('graph')
      if (graph) graph.postMessage(payload)
      else requests.current.set('graph', payload)
      store.getState().open(studyIds.graph)
    }
    void navigate({ to: '/workspace', search: { space: 'learning', layout: route.layout }, replace: true })
  }, [route.tool, store, navigate, route.layout])
  const choosing = source === 'chat'
  useBlocker({
    shouldBlockFn: () => !!(queued.current || saving.current) &&
      !window.confirm(zh ? '学习进度尚未保存，仍要离开？' : 'Study progress is unsaved. Leave anyway?'),
    enableBeforeUnload: false,
  })
  const chats = useQuery({ ...conversationList(user), enabled: choosing })
  const [material, setMaterial] = useState('')
  const [error, report] = useState(false)
  const [loading, wait] = useState(false)
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (queued.current || saving.current) event.preventDefault()
    }
    const theme = new MutationObserver(() => {
      for (const peer of ports.current.values()) peer.postMessage({ type: 'theme', theme: document.documentElement.dataset.appearance })
    })
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-appearance'] })
    window.addEventListener('beforeunload', warn)
    return () => { theme.disconnect(); window.removeEventListener('beforeunload', warn) }
  }, [])
  async function flush() {
    if (saving.current) return
    saving.current = true
    setFailed(false)
    setStatus(zh ? '保存中…' : 'Saving…')
    try {
      while (queued.current) {
        const version = queued.current
        await save(version)
        if (queued.current === version) queued.current = null
      }
      setStatus(zh ? '已保存到个人记录' : 'Saved to personal records')
    } catch (e) {
      setFailed(true)
      setStatus(e instanceof Error && e.message === 'capacity'
        ? zh ? '超出记录容量，请减少材料' : 'Remove material to fit this record'
        : zh ? '未保存，请重试或检查其他设备的修改' : 'Unsaved. Retry or check other devices')
    } finally { saving.current = false }
  }
  function dispatch(view: View, payload: unknown) {
    const target = ports.current.get(view)
    if (!store && !target) {
      void navigate({ to: '/workspace', search: { space: 'learning', open: studyIds[view] } })
      return
    }
    store?.getState().open(studyIds[view])
    if (target) target.postMessage(payload)
    else requests.current.set(view, payload)
  }
  function send(action: string, value?: string | number, view?: View) {
    const payload = { type: 'action', action, value }
    if (view) return dispatch(view, payload)
    const first = ports.current.values().next().value
    if (first && action !== 'voice') first.postMessage(payload)
    else dispatch('lib', payload)
  }
  function connect(frame: HTMLIFrameElement, view: View, ready: () => void) {
    const { port1: port, port2 } = new MessageChannel()
    ports.current.set(view, port)
    // The three sandboxed tools share one ordered writer. A stale peer cannot
    // overwrite a newer edit, even when tabs are moved between groups.
    port.onmessage = ({ data }) => {
      if (ports.current.get(view) !== port) return
      if (data?.type === 'catalog') ready()
      if (data?.type === 'dialog') {
        frame.toggleAttribute('data-learning-dialog', data.open === true)
        return
      }
      if (data?.type === 'escape') {
        if (!workspaceDialogIsOpen()) restoreWorkspaceView(store)
      } else if (data?.type === 'commands') search()
      else if (data?.type === 'catalog' && data.revision === revision.current) {
        setCatalog(data.catalog)
      } else if (data?.type === 'position') {
        positions.current.set(view, data.position)
      } else if (data?.type === 'open' && Object.hasOwn(studyIds, data.view)) {
        dispatch(data.view, { type: 'goto', position: data.position })
      } else if (data?.type === 'save') {
        if (data.revision !== revision.current) {
          port.postMessage({ type: 'sync', state: last.current, revision: revision.current })
          setStatus(zh ? '进度已变化，请重做上一步' : 'Progress changed. Repeat the last edit.')
          return
        }
        try {
          const next = check(data.state)
          if (last.current.last !== next.last) positions.current.clear()
          last.current = queued.current = next
        } catch {
          setStatus(zh ? '未保存，学习数据格式异常' : 'Invalid study data. Unsaved.')
          return
        }
        revision.current++
        for (const peer of ports.current.values()) {
          if (peer !== port) peer.postMessage({ type: 'sync', state: last.current, revision: revision.current })
        }
        void flush()
      }
    }
    frame.contentWindow?.postMessage({ type: 'mantle.learning.init', state: last.current, view,
      revision: revision.current, position: positions.current.get(view),
      theme: document.documentElement.dataset.appearance }, '*', [port2])
    if (requests.current.has(view)) {
      port.postMessage(requests.current.get(view))
      requests.current.delete(view)
    }
    return () => {
      if (ports.current.get(view) === port) ports.current.delete(view)
      frame.removeAttribute('data-learning-dialog')
      port.close()
    }
  }
  function preview(title: string, text: string) {
    dispatch('lib', { type: 'material', title: title.slice(0,120), text })
    show(undefined)
  }
  async function importChat() {
    const chat = chats.data?.find(item => item.id === material)
    if (!chat) return
    report(false); wait(true)
    try {
      const messages = responseData(await api.GET('/v1/conversations/{conversation_id}/messages', {
        params: { path: { conversation_id: chat.id }, query: { limit: 40 } },
      }))
      const text = messages.filter(row => row.author_kind !== 'system').flatMap(row =>
        row.content.flatMap(part => typeof part.text === 'string' ? [part.text] : [])).join('\n').slice(-20000)
      if (!text.trim()) throw Error()
      preview(chat.title || 'Mantle', text)
    } catch { report(true) } finally { wait(false) }
  }
  return <Study value={{ catalog, course, browse, preview, send, connect, failed, status, retry: () => void flush(), import: () => show('menu') }}>
    {children}
    <Dialog.Root open={!!source} onOpenChange={open => { if (!open) show(undefined) }}>
      <Dialog.Portal>
        <Dialog.Overlay className={shared.overlay} />
        <Dialog.Content className={shared.dialog + ' ' + styles.reader} aria-describedby={undefined}>
          <div><Dialog.Title>{zh ? '导入学习材料' : 'Import material'}</Dialog.Title>
            <Dialog.Close aria-label={zh ? '关闭' : 'Close'}><X size={16} /></Dialog.Close>
          </div>
          <div>
            <button disabled={loading} onClick={() => { show(undefined); send('new', undefined, 'graph') }}>
              <FilePlus2 size={15} />{zh ? '新建学习空间' : 'New course'}</button>
            <button disabled={loading} onClick={() => { show(undefined); send('import', undefined, 'graph') }}>
              <Upload size={15} />{zh ? '添加参考材料' : 'Add reference'}</button>
            <button disabled={loading} onClick={() => show('library')} aria-expanded={source === 'library'}>
              <LibraryBig size={15} />{zh ? '从资料库导入' : 'From library'}</button>
            <button disabled={loading} onClick={() => show('chat')} aria-expanded={choosing}>
              <MessagesSquare size={15} />{zh ? '从对话导入' : 'From chat'}</button>
          </div>
          {source === 'library' && <Library user={user} zh={zh} preview={preview} />}
          {choosing && <header>
            <select aria-label={zh ? '选择对话' : 'Conversation'} value={material} onChange={e => setMaterial(e.target.value)}>
              <option value="">{zh ? '选择最近的对话' : 'Recent conversation'}</option>
              {chats.data?.filter(c => !c.archived_at).map(c => <option key={c.id} value={c.id}>{c.title ?? 'Mantle'}</option>)}
            </select>
            <QueryStatus {...chats} />
            <button disabled={!material || loading} onClick={() => void importChat()}>{zh ? '预览最近 40 条消息（最多 2 万字）' : 'Preview last 40 messages (up to 20,000 characters)'}</button>
            {error && <span role="alert">{zh ? '没有可用文字或读取失败' : 'No readable text'}</span>}
          </header>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  </Study>
}

export default function Learning(props: Props) {
  const user = useViewer().profile.user_id
  const query = useQuery({ queryKey: [...m2Key(user), 'learning'], queryFn: ({ signal }) => load(user, signal),
    gcTime: 0, staleTime: Infinity, retry: false })
  return query.data ? <Reader key={user} user={user} data={query.data} {...props} />
    : <section className={styles.waiting}><QueryStatus {...query} /><Link to="/workspace" search={{ space: 'home' }}>Mantle</Link></section>
}
