import DOMPurify from 'dompurify'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Failure, Pager } from './controls'
import type { DisplayProps } from './controls'
import { checkImage } from './images'
import { Code, Markup } from './markup'
import { PreviewError, utf8 } from './source'
import ui from './viewer.module.css'

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new PreviewError('invalid')
  return value as Record<string, unknown>
}

function lines(value: unknown, join = ''): string {
  if (typeof value === 'string') return value
  if (Array.isArray(value) && value.every((item) => typeof item === 'string')) return value.join(join)
  return ''
}

type Output = { type: 'text' | 'html' | 'image' | 'markdown' | 'error' | 'omitted'; value: string }

function output(raw: unknown, budget: { pixels: number }): Output {
  const block = record(raw)
  if (block.output_type === 'stream') return { type: 'text', value: lines(block.text) }
  if (block.output_type === 'error') return { type: 'error', value: lines(block.traceback, '\n') || lines(block.evalue) }
  const data = record(block.data ?? {})
  for (const mime of ['image/png', 'image/jpeg']) {
    const image = lines(data[mime]).replace(/\s/g, '')
    if (image && /^[a-zA-Z0-9+/]+={0,2}$/.test(image)) {
      const info = checkImage(Uint8Array.from(atob(image), (ch) => ch.charCodeAt(0)))
      if (info.type !== (mime === 'image/png' ? 'png' : 'jpg')) throw new PreviewError('invalid')
      budget.pixels += info.pixels
      if (budget.pixels > 32_000_000) throw new PreviewError('large')
      return { type: 'image', value: 'data:' + mime + ';base64,' + image }
    }
  }
  const html = lines(data['text/html'])
  if (html) return { type: 'html', value: html }
  if (data['text/markdown']) return { type: 'markdown', value: lines(data['text/markdown']) }
  if (data['text/plain']) return { type: 'text', value: lines(data['text/plain']) }
  return { type: 'omitted', value: '' }
}

export function notebook(bytes: Uint8Array) {
  const doc = record(JSON.parse(utf8(bytes)))
  if (doc.nbformat !== 4 || !Array.isArray(doc.cells)) throw new PreviewError('invalid')
  if (doc.cells.length > 2000) throw new PreviewError('large')
  const metadata = record(doc.metadata ?? {})
  const language = lines(record(metadata.language_info ?? {}).name) || lines(record(metadata.kernelspec ?? {}).language)
  let total = 0
  const budget = { pixels: 0 }
  const cells = doc.cells.map((value: unknown) => {
    const cell = record(value)
    const source = lines(cell.source)
    const outputs = Array.isArray(cell.outputs) ? cell.outputs : []
    total += outputs.length
    if (total > 2000 || outputs.length > 100 || source.length > 256 * 1024) throw new PreviewError('large')
    return { type: lines(cell.cell_type), source, outputs: outputs.map((block: unknown) => output(block, budget)) }
  })
  return { language, cells }
}

function Html({ value }: { value: string }) {
  const { t } = useTranslation()
  const doc = useMemo(() => {
    const body = DOMPurify.sanitize(value, {
      ALLOWED_TAGS: ['p', 'div', 'span', 'b', 'em', 'strong', 'i', 'br', 'code', 'pre', 'ol', 'ul', 'li',
        'h1', 'h2', 'h3', 'h4', 'table', 'caption', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td'],
      ALLOWED_ATTR: [], ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
    })
    return '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
      + 'content="default-src \'none\'; base-uri \'none\'; form-action \'none\'"><body>' + body
  }, [value])
  return <iframe sandbox="" referrerPolicy="no-referrer" title={t('viewer.html')} srcDoc={doc} />
}

function Result({ item }: { item: Output }) {
  const { t } = useTranslation()
  switch (item.type) {
    case 'image': return <img src={item.value} alt={t('viewer.output')} />
    case 'html': return <Html value={item.value} />
    case 'markdown': return <Markup text={item.value} />
    case 'omitted': return <p>{t('viewer.omitted')}</p>
    default: return <pre data-error={item.type === 'error'}>{item.value}</pre>
  }
}

export default function Notebook({ bytes, retry }: DisplayProps) {
  const { t } = useTranslation()
  const [page, change] = useState(0)
  const result = useMemo(() => {
    try { return notebook(bytes) }
    catch (error) { return error instanceof PreviewError ? error : new PreviewError('invalid') }
  }, [bytes])
  if (result instanceof PreviewError) return <Failure error={result} retry={retry} />
  if (!result.cells.length) return <p className={ui.status}>{t('viewer.empty')}</p>
  const from = page * 10
  return <>
    <div className={ui.tools}>
      <span>{t('viewer.cells', { total: result.cells.length })}</span>
      <Pager index={page} count={Math.ceil(result.cells.length / 10)} change={change} />
    </div>
    <div key={page} className={ui.scroll} tabIndex={0} role="region" aria-label={t('viewer.kind.notebook')}>
      {result.cells.slice(from, from + 10).map((cell, i) =>
        <section className={ui.cell} key={i}>
          <span>{t('viewer.cell', { index: from + i + 1 })}</span>
          {cell.type === 'markdown' ? <Markup text={cell.source} />
            : <Code language={cell.type === 'code' ? result.language : undefined} text={cell.source} />}
          {cell.outputs.length > 0 && <div className={ui.output}>
            <span>{t('viewer.output')}</span>
            {cell.outputs.map((item, n) => <Result key={n} item={item} />)}
          </div>}
        </section>)}
    </div>
  </>
}
