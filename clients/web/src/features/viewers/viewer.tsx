import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Pause, Radio } from 'lucide-react'
import { lazy, useEffect, useId, useRef, useState } from 'react'
import { useMobile } from '../../ui/mobile'
import { useTranslation } from 'react-i18next'
import { errorCode } from '../../api/errors'
import { useViewer } from '../auth/viewer'
import { revealText, selectedText, useSelectionPort } from '../comments/anchor'
import ReviewSpace, { CommentToggle } from '../comments/space'
import { m2Key } from '../workbench/queries'
import { checkImage } from './images'
import { Failure, Pager, transient, Zoom } from './controls'
import type { DisplayProps } from './controls'
import { extension, format, languages, PAGE, PreviewError, readRange, readText, snapshot } from './source'
import type { PreviewTarget, Snapshot } from './source'
import ui from './viewer.module.css'

const Markup = lazy(() => import('./markup').then(({ Markup }) => ({ default: Markup })))
const Code = lazy(() => import('./markup').then(({ Code }) => ({ default: Code })))
const Pdf = lazy(() => import('./pdf'))
const Table = lazy(() => import('./table'))
const Notebook = lazy(() => import('./notebook'))

type Props = { file: Snapshot; reload: () => void }

function Text({ file, reload, setSize }: Props & { setSize: (size: number) => void }) {
  const { t } = useTranslation()
  const id = useId()
  const [page, change] = useState(0)
  const [raw, setRaw] = useState(false)
  const [follow, setFollow] = useState(false)
  const [paused, pause] = useState(false)
  const display = useRef<HTMLDivElement>(null)
  const [highlight, show] = useState<{ page: number; start: number; length: number }>()
  const kind = format(file.target.name)
  const log = kind === 'log' && 'device' in file.target
  const pages = Math.max(1, Math.ceil(file.size / PAGE))
  const content = useQuery({
    queryKey: ['preview-text', id, page, follow],
    queryFn: async ({ signal }) => {
      const current = follow ? await snapshot(file.target, signal) : file
      return { text: await readText(current, page, signal, follow), size: current.size }
    },
    ...transient,
    retry: (attempt, error) => follow && attempt < 2 && errorCode(error) === 'version_conflict',
    enabled: !paused,
    refetchInterval: (query) => follow && !paused && query.state.status !== 'error' ? 2000 : false,
  })
  useEffect(() => {
    if (content.data) setSize(content.data.size)
    const el = display.current
    if (el) el.scrollTop = follow ? el.scrollHeight : 0
  }, [content.data, follow, raw, setSize])
  useSelectionPort({
    capture() {
      if (follow || !content.data || (kind === 'markdown' && pages === 1 && !raw)) return null
      return selectedText(display.current, content.data.text, page)
    },
    reveal(row) {
      if (row.start === null || row.end === null || row.anchor.kind !== 'text') return false
      const at = Number(row.anchor.page)
      setRaw(true)
      setFollow(false)
      pause(false)
      change(at)
      show({ page: at, start: Number(row.anchor.offset), length: row.end - row.start })
      return true
    },
  })
  useEffect(() => {
    if (!highlight || page !== highlight.page || !content.data || content.isFetching) return
    const frame = requestAnimationFrame(() => {
      if (revealText(display.current, highlight.start, highlight.length)) show(undefined)
    })
    return () => cancelAnimationFrame(frame)
  }, [highlight, page, content.data, content.isFetching])
  if (content.isError) return <Failure error={content.error} retry={reload} />
  return <>
    <div className={ui.tools}>
      {kind === 'markdown' && pages > 1 && <span>{t('viewer.pagedSource')}</span>}
      {kind === 'markdown' && pages === 1 && <div className={ui.controls}>
        <button aria-pressed={!raw} onClick={() => setRaw(false)}>{t('viewer.rendered')}</button>
        <button aria-pressed={raw} onClick={() => setRaw(true)}>{t('viewer.source')}</button>
      </div>}
      {log && <button aria-pressed={follow && !paused} onClick={() => {
        if (!follow) setFollow(true)
        else {
          if (paused) void content.refetch()
          pause(!paused)
        }
      }}>{follow && !paused ? <Pause size={16} /> : <Radio size={16} />}{t(follow && !paused ? 'viewer.stop' : 'viewer.follow')}</button>}
      {follow && paused && <button onClick={reload}>{t('viewer.restart')}</button>}
      {follow ? <span role="status">{t(paused ? 'viewer.paused' : 'viewer.live')}</span> : <Pager index={page} count={pages} change={change} />}
    </div>
    <div className={ui.scroll} ref={display} tabIndex={0} role="region" aria-label={t('viewer.content')}>
      {content.isPending ? <p className={ui.status} role="status">{t('viewer.loading')}</p>
        : !content.data.text ? <p className={ui.status}>{t('viewer.empty')}</p>
        : kind === 'markdown' && pages === 1 && !raw ? <Markup text={content.data.text} />
        : kind === 'code' ? <Code text={content.data.text} language={languages[extension(file.target.name)]} />
        : <pre className={kind === 'log' ? ui.logs : ui.plain}>{content.data.text}</pre>}
    </div>
  </>
}

function Picture({ bytes, name, retry }: DisplayProps) {
  const { t } = useTranslation()
  const [scale, zoom] = useState(100)
  const [image, show] = useState<HTMLCanvasElement | null>(null)
  const [failure, fail] = useState<unknown>()
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let active = true
    void Promise.resolve().then(() => {
      checkImage(bytes)
      return createImageBitmap(new Blob([bytes]))
    }).then((bitmap) => {
      try {
        if (!active) return
        if (bitmap.width * bitmap.height > 32_000_000) throw new PreviewError('large')
        const canvas = document.createElement('canvas')
        canvas.width = bitmap.width
        canvas.height = bitmap.height
        const context = canvas.getContext('2d')
        if (!context) throw new PreviewError('invalid')
        context.drawImage(bitmap, 0, 0)
        canvas.setAttribute('role', 'img')
        canvas.setAttribute('aria-label', name)
        show(canvas)
      } finally { bitmap.close() }
    }).catch((error: unknown) => { if (active) fail(error) })
    return () => { active = false }
  }, [bytes, name])
  useEffect(() => {
    if (image && host.current) {
      host.current.replaceChildren(image)
      image.style.width = scale + '%'
    }
  }, [image, scale])
  if (failure) return <Failure error={failure} retry={retry} />
  return <>
    <div className={ui.tools}>
      <span>{image ? image.width + ' × ' + image.height : t('viewer.loading')}</span>
      <Zoom scale={scale} change={zoom} />
    </div>
    <div className={ui.media} ref={host} tabIndex={0} role="region" aria-label={name} />
  </>
}

function Binary({ file, reload }: Props) {
  const id = useId()
  const { t } = useTranslation()
  const kind = format(file.target.name)
  const result = useQuery({
    queryKey: ['preview-data', id],
    queryFn: ({ signal }) => {
      const limit = (kind === 'notebook' ? 4 : kind === 'table' ? 8 : 16) * 1024 * 1024
      if (file.size > limit) throw new PreviewError('large')
      return readRange(file, 0, file.size, signal)
    },
    ...transient,
  })
  if (result.isError) return <Failure error={result.error} retry={reload} />
  if (result.isPending) return <p className={ui.status} role="status">{t('viewer.loading')}</p>
  const Component = kind === 'table' ? Table : kind === 'notebook' ? Notebook : Picture
  return <Component name={file.target.name} bytes={result.data} retry={reload} />
}

export default function Viewer({ target, reload }: { target: PreviewTarget; reload: () => void }) {
  const { t, i18n } = useTranslation()
  const id = useId()
  const [size, setSize] = useState<number>()
  const readOnly = useMobile()
  const client = useQueryClient()
  const user = useViewer().profile.user_id
  const file = useQuery({
    queryKey: ['preview-info', id],
    queryFn: ({ signal }) => snapshot(target, signal),
    ...transient,
  })
  if (file.isError) return <Failure error={file.error} retry={reload} />
  if (file.isPending) return <p className={ui.status} role="status">{t('viewer.loading')}</p>
  const kind = format(target.name)
  const Component = kind === 'pdf' ? Pdf : ['image', 'table', 'notebook'].includes(kind) ? Binary : Text
  const text = ['log', 'markdown', 'code', 'text'].includes(kind)
  const enabled = !readOnly && (text ? file.data.size <= 1048576 : kind === 'pdf' || kind === 'table')
    && file.data.size > 0 && !('item' in target && target.collaborative)
  const content = <>
    <div className={ui.workspace}>
      {file.data.size === 0 && kind !== 'log'
        ? <p className={ui.status}>{t('viewer.empty')}</p>
        : <Component file={file.data} reload={reload} setSize={setSize} />}
    </div>
    <footer className={ui.footer}>
      <strong>{t('viewer.kind.' + kind)}</strong>
      {enabled && <CommentToggle />}
      <span>{(size ?? file.data.size).toLocaleString(i18n.language)} B</span>
    </footer>
  </>
  if (!enabled) return content
  const reference = 'device' in target
    ? { device_id: target.device, path: target.path, version: file.data.version }
    : { library_item: target.item, version: target.revision }
  return <ReviewSpace target={reference} scope={'item' in target ? target.scope : undefined}
    hint={kind === 'table' ? 'tableHint' : kind === 'pdf' ? 'pdfHint' : 'hint'} committed={() => {
      void client.invalidateQueries({ queryKey: [...m2Key(user), 'panel-data'] })
      if ('device' in target) reload()
    }}>{content}</ReviewSpace>
}
