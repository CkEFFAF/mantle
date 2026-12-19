import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSelectionPort } from '../comments/anchor'
import type { Anchor } from '../comments/anchor'
import type { PointerEvent } from 'react'
import { Failure, Pager, Zoom } from './controls'
import { MAX_PDF, PreviewError, readRange } from './source'
import type { Snapshot } from './source'
import ui from './viewer.module.css'

export default function Pdf({ file, reload, onPage, start = 1 }: { file: Snapshot | File; reload: () => void; onPage?: (page: number) => void; start?: number }) {
  const { t } = useTranslation()
  const [count, ready] = useState(1)
  const [error, fail] = useState<unknown>()
  const [index, select] = useState(0)
  const [scale, zoom] = useState(100)
  const [busy, pending] = useState(true)
  const canvas = useRef<HTMLCanvasElement>(null)
  const port = useRef<MessagePort | null>(null)
  const current = useRef(0)
  const loading = useRef<AbortController | null>(null)
  const [box, draw] = useState<Extract<Anchor, { kind: 'pdf' }>>()
  const corner = useRef<{ x: number; y: number } | null>(null)
  function jump(page: number) {
    if (page === index) return
    current.current = page
    pending(true)
    select(page)
    onPage?.(page + 1)
    port.current?.postMessage({ type: 'show', index: page })
  }
  const opened = useSelectionPort({
    capture: () => busy ? null : box ?? { kind: 'pdf', page: index + 1, x: 0, y: 0, width: 1, height: 1 },
    reveal({ anchor }) {
      const page = Number(anchor.page)
      if (!page || page > count || busy) return false
      jump(page - 1)
      draw({ kind: 'pdf', page, x: Number(anchor.x), y: Number(anchor.y), width: Number(anchor.width), height: Number(anchor.height) })
      return true
    },
  })
  function point(event: PointerEvent<HTMLCanvasElement>) {
    const bounds = event.currentTarget.getBoundingClientRect()
    const clamp = (v: number) => Math.min(1, Math.max(0, v))
    return { x: clamp((event.clientX - bounds.left) / bounds.width), y: clamp((event.clientY - bounds.top) / bounds.height) }
  }
  function move(event: PointerEvent<HTMLCanvasElement>) {
    const start = corner.current
    if (!start) return
    const end = point(event)
    const width = Math.abs(start.x - end.x)
    const height = Math.abs(start.y - end.y)
    if (width > .002 && height > .002) draw({ kind: 'pdf', page: index + 1,
      x: Math.min(start.x, end.x), y: Math.min(start.y, end.y), width, height })
  }

  useEffect(() => () => {
    port.current?.close()
    loading.current?.abort()
  }, [])
  useEffect(() => {
    if (!busy || error || file.size > MAX_PDF) return
    const timeout = setTimeout(() => {
      loading.current?.abort()
      port.current?.close()
      fail(new PreviewError('invalid'))
    }, 30_000)
    return () => clearTimeout(timeout)
  }, [busy, error, file.size, index])
  function connect(frame: HTMLIFrameElement) {
    if (!frame.contentWindow || port.current) return
    const request = new AbortController()
    loading.current = request
    const { port1, port2 } = new MessageChannel()
    port.current = port1
    let inflight = 0
    let requested = 0
    function reject(reason: unknown) {
      if (request.signal.aborted) return
      request.abort()
      port1.close()
      fail(reason)
    }
    port1.onmessage = ({ data }) => {
      if (request.signal.aborted || !data) return
      if (data.type === 'range') {
        const { begin, end } = data
        if (!Number.isSafeInteger(begin) || !Number.isSafeInteger(end) || begin < 0 || end > file.size
          || end <= begin || ++inflight > 32 || (requested += end - begin) > MAX_PDF * 2) {
          reject(new PreviewError('invalid'))
          return
        }
        const range = file instanceof File ? file.slice(begin, end).arrayBuffer().then(buffer => new Uint8Array(buffer))
          : readRange(file, begin, end, request.signal)
        void range.then((bytes) => {
          inflight--
          if (!request.signal.aborted) port1.postMessage({ type: 'bytes', begin, bytes }, [bytes.buffer])
        }).catch(reject)
        return
      }
      const node = canvas.current
      const image = data.image
      if (data.type !== 'page' || !(image instanceof ImageBitmap) || !node || !Number.isSafeInteger(data.count)
        || data.count <= 0 || image.width > 1800 || image.height > 3200) {
        reject(new PreviewError(data.encrypted ? 'encrypted' : 'invalid'))
        return
      }
      if (data.index === current.current) {
        node.width = image.width
        node.height = image.height
        const ctx = node.getContext('2d')
        if (!ctx) {
          image.close()
          reject(new PreviewError('invalid'))
          return
        }
        ctx.drawImage(image, 0, 0)
        node.parentElement?.parentElement?.scrollTo(0, 0)
        if (!current.current && !node.dataset.initial && start > 1 && start <= data.count) {
          node.dataset.initial = 'true'
          jump(start - 1)
          image.close()
          return
        }
        ready(data.count)
        pending(false)
      }
      image.close()
    }
    // The opaque frame can request only bounded ranges on this one pinned snapshot.
    frame.contentWindow.postMessage({ type: 'open', size: file.size }, '*', [port2])
  }

  if (file.size > MAX_PDF) return <Failure error={new PreviewError('large')} retry={reload} />
  if (error) return <Failure error={error} retry={reload} />
  return <>
    <iframe className={ui.sandbox} aria-hidden tabIndex={-1} title="PDF" sandbox="allow-scripts" referrerPolicy="no-referrer" src="/assets/pdf-frame.html"
      onLoad={(event) => connect(event.currentTarget)} />
    <div className={ui.tools}>
      <Pager index={index} count={count} change={(page) => {
        draw(undefined)
        jump(page)
      }} />
      <Zoom scale={scale} change={zoom} />
    </div>
    <div className={ui.media} role="region" aria-label={file instanceof File ? file.name : file.target.name} tabIndex={0}>
      {busy && <p role="status" className={ui.status}>{t('viewer.loading')}</p>}
      <div className={ui.pageCanvas} style={{ width: scale + '%' }}>
        <canvas hidden={busy} ref={canvas} role="img" aria-label={t('viewer.pdfPage', { page: index + 1 })}
          style={{ width: '100%', touchAction: opened ? 'none' : 'auto', cursor: opened ? 'crosshair' : 'auto' }}
          onPointerDown={(e) => {
            if (opened && e.button === 0) { draw(undefined); corner.current = point(e); e.currentTarget.setPointerCapture(e.pointerId) }
          }} onPointerMove={move} onPointerUp={(e) => { move(e); corner.current = null }}
          onPointerCancel={() => { corner.current = null }} />
        {!busy && box && box.page === index + 1 && <div className={ui.area} style={{ top: box.y * 100 + '%', left: box.x * 100 + '%',
          width: box.width * 100 + '%', height: box.height * 100 + '%' }} />}
      </div>
    </div>
  </>
}
