import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Failure, Pager, Zoom } from './controls'
import { MAX_PDF, PreviewError, readRange } from './source'
import type { Snapshot } from './source'
import ui from './viewer.module.css'

export default function Pdf({ file, reload }: { file: Snapshot; reload: () => void }) {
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
        void readRange(file, begin, end, request.signal).then((bytes) => {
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
        node.parentElement?.scrollTo(0, 0)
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
        current.current = page
        pending(true)
        select(page)
        port.current?.postMessage({ type: 'show', index: page })
      }} />
      <Zoom scale={scale} change={zoom} />
    </div>
    <div className={ui.media} role="region" aria-label={file.target.name} tabIndex={0}>
      {busy && <p role="status" className={ui.status}>{t('viewer.loading')}</p>}
      <canvas hidden={busy} ref={canvas} role="img" aria-label={t('viewer.pdfPage', { page: index + 1 })}
        style={{ width: scale + '%' }} />
    </div>
  </>
}
