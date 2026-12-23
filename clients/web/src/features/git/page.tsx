import { Link } from '@tanstack/react-router'
import { ArrowLeft, FileDiff, FolderOpen, GitBranch, GitCommitHorizontal, HardDrive, RefreshCw, Search, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Appearance } from '../../ui/theme'
import { InspectButton } from '../selector/button'
import { graph } from './data'
import type { Commit, Patch, Reply, Request } from './data'
import styles from './git.module.css'

type Picker = { showDirectoryPicker?: (options: { mode: 'read' }) => Promise<FileSystemDirectoryHandle> }
type History = Extract<Reply, { type: 'history' }>
type Files = Extract<Reply, { type: 'files' }>
type Source = Extract<Request, { type: 'open' | 'patch' }>

function Diff({ patch }: { patch: Patch }) {
  const { t } = useTranslation()
  if (!patch) return <p className={styles.note}>{t('tools.noPreview')}</p>
  if (!patch.hunks.length) return <p className={styles.note}>{t('tools.noChanges')}</p>
  const all = patch.hunks.flatMap(hunk => hunk.lines)
  const added = all.filter(line => line.startsWith('+')).length
  const removed = all.filter(line => line.startsWith('-')).length
  if (all.length > 5000) return <p className={styles.note}>{t('tools.noPreview')}</p>
  return <div className={styles.diff}>
    <div className={styles.stats}>{t('tools.diffSummary', { added, removed })}</div>
    <div className={styles.lines} tabIndex={0}>
      {patch.hunks.map((hunk, i) => {
        let old = hunk.oldStart
        let next = hunk.newStart
        return <div key={i}>
          <div className={styles.hunk}>@@ -{hunk.oldStart},{hunk.oldLines} +{hunk.newStart},{hunk.newLines} @@</div>
          {hunk.lines.map((line, index) => <div key={index} className={styles.line} data-kind={line[0]}>
            <span>{line[0] === '+' || line[0] === '\\' ? '' : old++}</span>
            <span>{line[0] === '-' || line[0] === '\\' ? '' : next++}</span>
            <code>{line}</code>
          </div>)}
        </div>
      })}
    </div>
  </div>
}

function HistoryList({ history, selected, choose }: {
  history: History; selected: string; choose: (item: Commit) => void
}) {
  const { t, i18n } = useTranslation()
  const [filter, setFilter] = useState('')
  const graphRows = graph(history.commits)
  const width = Math.min(110, Math.max(1, ...graphRows.map(row => row.width)) * 14 + 8)
  const term = filter.trim().toLowerCase()
  const results = history.commits.filter(c => [c.author, c.message, c.oid].some(value => value.toLowerCase().includes(term)))
  return <aside className={styles.history} aria-label={t('tools.commits')}>
    <h2>{t('tools.history', { total: history.commits.length })}</h2>
    <label className={styles.filter}>
      <Search size={15} /><input type="search" aria-label={t('tools.find')} placeholder={t('tools.find')}
        value={filter} onChange={e => setFilter(e.target.value)} />
    </label>
    <div className={styles.scroll}>
      {!results.length && <p className={styles.note}>{t('tools.noMatches')}</p>}
      {results.map((commit, index) => {
        const row = graphRows[index]
        const x = (lane: number) => lane * 14 + 11
        return <button type="button" key={commit.oid} aria-pressed={selected === commit.oid} onClick={() => choose(commit)}>
          {!term && row ? <svg width={width} height="64" aria-hidden>
            {row.edges.map(({ from, to }, i) => <path key={i}
              d={'M' + x(from) + ' 0V28 C' + x(from) + ' 49 ' + x(to) + ' 38 ' + x(to) + ' 64'}
              stroke={['#6283e7', '#29977c', '#c27c38', '#9c72cb'][Math.max(from, to) % 4]} strokeWidth="2" fill="none" />)}
            <circle cx={x(row.lane)} cy="28" r="4" stroke="currentColor" strokeWidth="2" fill="var(--surface)" />
          </svg> : <GitCommitHorizontal size={17} />}
          <span><strong>{commit.message.split('\n')[0] || commit.oid.slice(0, 8)}</strong>
            <small>{commit.oid.slice(0, 8)} · {commit.author} · {new Date(commit.time).toLocaleDateString(i18n.language)}</small>
          </span>
        </button>
      })}
    </div>
  </aside>
}

export default function GitView() {
  const { t } = useTranslation()
  const worker = useRef<Worker | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const latest = useRef(0)
  const [source, setSource] = useState<Source>()
  const [name, setName] = useState('')
  const [history, setHistory] = useState<History>()
  const [commit, setCommit] = useState<Commit>()
  const [parent, setParent] = useState<string>()
  const [files, setFiles] = useState<Files>()
  const [index, setIndex] = useState(0)
  const [patch, setPatch] = useState<Patch>()
  const [status, setStatus] = useState<'loading' | 'error'>()
  const pick = (window as Picker).showDirectoryPicker
  useEffect(() => () => { worker.current?.terminate() }, [])

  function send(request: Request) {
    setStatus('loading')
    worker.current?.postMessage({ id: ++latest.current, request })
  }
  function selectFile(index: number) {
    setIndex(index)
    setPatch(undefined)
    send({ type: 'file', index })
  }
  function choose(item: Commit, against = item.parents[0]) {
    setCommit(item)
    setParent(against)
    setFiles(undefined)
    setPatch(undefined)
    send({ type: 'commit', oid: item.oid, parent: against })
  }
  function close() {
    latest.current++
    worker.current?.terminate()
    worker.current = null
    setStatus(undefined)
    setSource(undefined)
    setHistory(undefined)
    setCommit(undefined)
    setFiles(undefined)
    setPatch(undefined)
    setName('')
  }
  function load(next: Source, title: string) {
    close()
    setName(title)
    setSource(next)
    const reader = new Worker(new URL('./reader.worker.ts', import.meta.url), { type: 'module' })
    worker.current = reader
    reader.onerror = event => { event.preventDefault(); setStatus('error') }
    reader.onmessage = ({ data }: MessageEvent<{ id: number; reply: Reply }>) => {
      if (data.id !== latest.current) return
      const reply = data.reply
      setStatus(undefined)
      if (reply.type === 'history') {
        setHistory(reply)
        if (reply.commits[0]) choose(reply.commits[0])
      } else if (reply.type === 'files') {
        setFiles(reply)
        if (reply.files.length) selectFile(0)
      } else if (reply.type === 'diff') setPatch(reply.patch)
      else setStatus('error')
    }
    send(next)
  }
  async function folder() {
    try {
      const root = await pick?.call(window, { mode: 'read' })
      if (!root) return
      const dir = root.name === '.git' ? root : await root.getDirectoryHandle('.git')
      load({ type: 'open', dir }, root.name)
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError')) setStatus('error')
    }
  }
  const actions = <div className={styles.actions}>
    {pick && <button type="button" className={styles.primary} onClick={() => void folder()}><FolderOpen size={16} />{t('tools.open')}</button>}
    <button type="button" onClick={() => file.current?.click()}><FileDiff size={16} />{t('tools.patch')}</button>
    <input type="file" ref={file} hidden accept=".patch,.diff" onChange={e => {
      const next = e.target.files?.[0]
      if (next) load({ type: 'patch', file: next }, next.name)
      e.target.value = ''
    }} />
  </div>
  return <div className={styles.root} data-private-view>
    <header className={styles.header}>
      <Link to="/workspace" search={{}} aria-label={t('start.back')} title={t('start.back')}><ArrowLeft size={18} /></Link>
      <h1>{t('tools.git')}</h1>
      <span><HardDrive size={15} />{t('tools.local')}</span>
      <InspectButton /><Appearance />
    </header>
    {!source && <div className={styles.empty}>
      <GitBranch size={36} /><h2>{t('tools.heading')}</h2>
      <p>{t('tools.intro')}</p>
      {!pick && <p>{t('tools.unsupported')}</p>}
      {actions}
    </div>}
    {source && <div className={styles.bar}>
      <strong>{name}</strong>
      {history && <label><GitBranch size={16} />
        <select aria-label={t('tools.branch')} value={history.branch} onChange={e => {
          setFiles(undefined); setPatch(undefined); setCommit(undefined)
          send({ type: 'branch', branch: e.target.value })
        }}>
          {!history.branch && <option value="">{t('tools.detached')}</option>}
          {history.branches.map(branch => <option key={branch}>{branch}</option>)}
        </select>
      </label>}
      {actions}
      <button type="button" title={t('tools.refresh')} aria-label={t('tools.refresh')} onClick={() => load(source, name)}><RefreshCw size={16} /></button>
      <button type="button" title={t('tools.close')} aria-label={t('tools.close')} onClick={close}><X size={16} /></button>
    </div>}
    {status && <p role={status === 'error' ? 'alert' : 'status'} className={styles.status}>{t('tools.' + status)}</p>}
    {source && <div className={styles.browser} data-patch={!history || undefined}>
      {history && <HistoryList key={history.branch} history={history} selected={commit?.oid ?? ''} choose={choose} />}
      <section className={styles.details} aria-label={t('tools.details')}>
        {commit && <div className={styles.message}>
          <h2>{commit.message.split('\n')[0]}</h2>
          <small>{commit.oid.slice(0, 12)} · {commit.author}</small>
          {commit.parents.length > 1 && <label>{t('tools.against')}
            <select value={parent} onChange={e => choose(commit, e.target.value)}>
              {commit.parents.map(oid => <option key={oid} value={oid}>{oid.slice(0, 10)}</option>)}
            </select>
          </label>}
        </div>}
        {files && <div className={styles.changes}>
          <div className={styles.paths}>
            <h2>{t('tools.file')} · {files.files.length}</h2>
            {files.limited && <p>{t('tools.limited')}</p>}
            {!files.files.length && <p>{t('tools.empty')}</p>}
            {files.files.map((item, i) => <button type="button" key={i} aria-pressed={index === i} onClick={() => selectFile(i)}>
              <b data-kind={item.kind}>{item.kind}</b><span>{item.path}</span>
            </button>)}
          </div>
          {patch !== undefined && <Diff patch={patch} />}
        </div>}
      </section>
    </div>}
  </div>
}
