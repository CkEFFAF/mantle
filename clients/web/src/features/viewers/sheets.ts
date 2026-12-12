import { PreviewError, utf8 } from './source'

export type Sheet = { name: string; rows: string[][]; width: number }
const MAX_ROWS = 100_000
const MAX_COLUMNS = 256
const MAX_CELLS = 300_000
const MAX_CHARS = 65_536

function large(): never { throw new PreviewError('large') }
function invalid(): never { throw new PreviewError('invalid') }

export function column(index: number): string {
  const prefix = index >= 26 ? column(Math.floor(index / 26) - 1) : ''
  return prefix + String.fromCharCode(65 + index % 26)
}

export function delimited(text: string, delimiter: string): Sheet {
  const rows: string[][] = []
  let row: string[] = []
  let width = 0
  let cells = 0
  let quoted = false
  let closed = false
  let field = ''
  function finish(last: boolean) {
    if (++cells > MAX_CELLS || row.length >= MAX_COLUMNS) large()
    row.push(field)
    field = ''
    closed = false
    if (last) {
      if (rows.length >= MAX_ROWS) large()
      width = Math.max(row.length, width)
      rows.push(row)
      row = []
    }
  }
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (quoted) {
      if (ch !== '"') field += ch
      else if (text[i + 1] === '"') { field += '"'; i++ }
      else { quoted = false; closed = true }
    } else if (ch === delimiter) finish(false)
    else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++
      finish(true)
    } else if (closed) invalid()
    else if (ch === '"' && !field) quoted = true
    else field += ch
    if (field.length > MAX_CHARS) large()
  }
  if (quoted) invalid()
  if (row.length || closed || field) finish(true)
  return { name: '', width, rows }
}

function xml(bytes: Uint8Array | undefined) {
  if (!bytes) invalid()
  const content = utf8(bytes)
  if (/<!DOCTYPE|<!ENTITY/i.test(content)) invalid()
  const doc = new DOMParser().parseFromString(content, 'application/xml')
  if (doc.getElementsByTagName('parsererror').length) invalid()
  return doc
}

function children(node: Document | Element, name: string) {
  return Array.from(node.getElementsByTagNameNS('*', name))
}

function strings(node: Element) {
  return children(node, 't').map((part) => part.textContent ?? '').join('')
}

function reference(value: string) {
  const match = /^([A-Z]{1,3})[1-9]\d*$/.exec(value)
  if (!match?.[1]) invalid()
  return Array.from(match[1]).reduce((total, letter) => total * 26 + letter.charCodeAt(0) - 64, 0) - 1
}

/** Only decode workbook XML. External relationships and embedded objects are never opened. */
export async function workbook(bytes: Uint8Array): Promise<Sheet[]> {
  const { Unzip, UnzipInflate } = await import('fflate')
  const files = new Map<string, Uint8Array>()
  let count = 0
  let expanded = 0
  let pending = 0
  const zip = new Unzip((entry) => {
    if (++count > 1024) large()
    if (!/^xl\/(workbook\.xml|_rels\/workbook\.xml\.rels|sharedStrings\.xml|worksheets\/[a-zA-Z0-9_-]+\.xml)$/.test(entry.name)) return
    if (files.has(entry.name)) invalid()
    if ((entry.originalSize ?? 0) > 8 * 1024 * 1024) large()
    const chunks: Uint8Array[] = []
    let size = 0
    pending++
    entry.ondata = (error, data, final) => {
      if (error instanceof PreviewError) throw error
      if (error) invalid()
      size += data.length
      expanded += data.length
      if (size > 8 * 1024 * 1024 || expanded > 24 * 1024 * 1024) large()
      chunks.push(data)
      if (final) {
        pending--
        const combined = new Uint8Array(size)
        let offset = 0
        for (const part of chunks) {
          combined.set(part, offset)
          offset += part.length
        }
        files.set(entry.name, combined)
      }
    }
    entry.start()
  })
  zip.register(UnzipInflate)
  // Bound actual output per push rather than trusting lengths in archive headers.
  for (let pos = 0; pos < bytes.length; pos += 4096) zip.push(bytes.subarray(pos, pos + 4096), pos + 4096 >= bytes.length)
  if (pending) invalid()
  const rels = new Map<string, string>()
  for (const rel of children(xml(files.get('xl/_rels/workbook.xml.rels')), 'Relationship')) {
    const target = (rel.getAttribute('Target') ?? '').replace(/^\/xl\//, '')
    const id = rel.getAttribute('Id')
    if (id && /^worksheets\/[a-zA-Z0-9_-]+\.xml$/.test(target) && rel.getAttribute('TargetMode') !== 'External') {
      rels.set(id, 'xl/' + target)
    }
  }
  const shared = files.has('xl/sharedStrings.xml') ? children(xml(files.get('xl/sharedStrings.xml')), 'si').map(strings) : []
  const sheets: Sheet[] = []
  let cells = 0
  let records = 0
  let chars = 0
  const used = new Set<string>()
  for (const tab of children(xml(files.get('xl/workbook.xml')), 'sheet')) {
    if (['hidden', 'veryHidden'].includes(tab.getAttribute('state') ?? '')) continue
    const path = rels.get(tab.getAttribute('r:id') ?? '')
    if (!path) continue
    if (used.has(path)) invalid()
    used.add(path)
    if (sheets.length >= 64) large()
    const sheet: Sheet = { name: tab.getAttribute('name') ?? String(sheets.length + 1), rows: [], width: 0 }
    for (const row of children(xml(files.get(path)), 'row')) {
      const values: string[] = []
      const position = Number(row.getAttribute('r') ?? sheet.rows.length + 1)
      if (!Number.isSafeInteger(position) || position <= sheet.rows.length) invalid()
      records += position - sheet.rows.length
      if (records > MAX_ROWS) large()
      while (sheet.rows.length < position - 1) sheet.rows.push([])
      for (const cell of children(row, 'c')) {
        const ref = cell.getAttribute('r')
        const index = ref ? reference(ref) : values.length
        if (++cells > MAX_CELLS || index >= MAX_COLUMNS) large()
        const type = cell.getAttribute('t')
        const v = children(cell, 'v')[0]?.textContent ?? ''
        // Formula cells expose only the cached value. No evaluation or resource loading.
        const value = type === 'inlineStr' ? strings(cell) : type === 's' ? shared[Number(v)] ?? ''
          : type === 'b' ? v === '1' ? 'TRUE' : 'FALSE' : v
        chars += value.length
        if (value.length > MAX_CHARS || chars > 16 * 1024 * 1024) large()
        values[index] = value
      }
      sheet.width = Math.max(sheet.width, values.length)
      sheet.rows.push(values)
    }
    sheets.push(sheet)
  }
  if (!sheets.length) invalid()
  return sheets
}
