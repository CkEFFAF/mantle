/** Built separately for an opaque sandbox. There is no application API in this bundle. */
import { AnnotationMode, getDocument, PDFDataRangeTransport, PDFWorker } from 'pdfjs-dist'
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'

declare const PDF_WORKER_MODULE: string
declare const PDF_RESOURCES: Record<string, string>

class LocalResources {
  async fetch({ kind, filename }: { kind: string; filename: string }) {
    if ((kind === 'cMapUrl' || kind === 'standardFontDataUrl') && Object.hasOwn(PDF_RESOURCES, filename)) {
      const value = PDF_RESOURCES[filename]
      if (value) return Uint8Array.from(atob(value), (ch) => ch.charCodeAt(0))
    }
    throw new Error('Resource unavailable')
  }
}

class Ranges extends PDFDataRangeTransport {
  constructor(size: number, private port: MessagePort) { super(size, null, true) }
  requestDataRange(begin: number, end: number) { this.port.postMessage({ type: 'range', begin, end }) }
}

async function start(port: MessagePort, size: number) {
  function fail(error?: unknown) {
    port.postMessage({ type: 'error', encrypted: error instanceof Error && error.name === 'PasswordException' })
  }
  // Construct the worker explicitly. A failed worker must never fall back to the host.
  const url = URL.createObjectURL(new Blob([PDF_WORKER_MODULE], { type: 'text/javascript' }))
  const worker = new Worker(url, { name: 'mantle-pdf' })
  worker.addEventListener('message', () => URL.revokeObjectURL(url), { once: true })
  worker.onerror = fail
  const parser = PDFWorker.create({ port: worker })
  const range = new Ranges(size, port)
  let pdf: PDFDocumentProxy | undefined
  let task: RenderTask | undefined
  let latest = -1
  async function render(index: number) {
    if (!pdf) return
    latest = index
    task?.cancel()
    const page = await pdf.getPage(index + 1)
    if (index !== latest) return
    const view = page.getViewport({ scale: 1 })
    const ratio = Math.min(1800 / view.width, 3200 / view.height)
    if (!Number.isFinite(ratio) || ratio <= 0) throw new Error('Invalid page')
    const viewport = page.getViewport({ scale: ratio })
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.floor(viewport.width))
    canvas.height = Math.max(1, Math.floor(viewport.height))
    task = page.render({ canvas, viewport, annotationMode: AnnotationMode.DISABLE })
    await task.promise
    const image = await createImageBitmap(canvas)
    port.postMessage({ type: 'page', index, count: pdf.numPages, image }, [image])
    page.cleanup()
  }
  port.onmessage = ({ data }) => {
    if (data.type === 'bytes') range.onDataRange(data.begin, data.bytes)
    if (data.type === 'show') void render(data.index).catch((error: unknown) => {
      if (!(error instanceof Error && error.name === 'RenderingCancelledException')) fail(error)
    })
  }
  const loading = getDocument({
    worker: parser, range, rangeChunkSize: 65536, disableAutoFetch: true, disableStream: true,
    BinaryDataFactory: LocalResources, cMapPacked: true, useWorkerFetch: false, useWasm: false,
    // Use packaged standard fonts, then the browser's generic glyph fallback.
    // Do not probe platform-specific aliases for missing unembedded fonts.
    useSystemFonts: false, enableXfa: false, maxImageSize: 32_000_000,
  })
  try {
    pdf = await loading.promise
    await render(0)
  } catch (error) { fail(error) }
}

if (window.parent !== window && window.origin === 'null') {
  window.addEventListener('message', function init(event) {
    const port = event.ports[0]
    if (!port || event.source !== window.parent || event.data?.type !== 'open') return
    window.removeEventListener('message', init)
    void start(port, event.data.size).catch(() => port.postMessage({ type: 'error' }))
  })
}
