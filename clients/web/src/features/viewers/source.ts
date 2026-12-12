import { api } from '../../api/client'
import { responseData } from '../../api/result'

export const PAGE = 64 * 1024
export const MAX_PDF = 64 * 1024 * 1024
const WINDOW = 4 * 1024 * 1024

export type PreviewTarget = { name: string } & (
  | { device: string; path: string }
  | { item: string; revision: string; size?: number; officePdf?: boolean; collaborative?: boolean; scope?: string }
)

export type Snapshot = { target: PreviewTarget; size: number; version: string; prefix?: Uint8Array }

export class PreviewError extends Error {
  constructor(readonly reason: 'large' | 'invalid' | 'binary' | 'changed' | 'encrypted') {
    super(reason)
  }
}

function validSize(size: number) {
  if (!Number.isSafeInteger(size) || size < 0) throw new PreviewError('invalid')
  return size
}

async function libraryRange(target: Extract<PreviewTarget, { item: string }>, start: number, end: number,
    signal: AbortSignal, expected?: number) {
  const result = await api.GET(target.officePdf ? '/v1/library/{item_id}/office/preview/content' : '/v1/library/{item_id}/content', {
    signal, parseAs: 'arrayBuffer',
    params: { path: { item_id: target.item }, query: { version: target.revision },
      header: { Range: 'bytes=' + start + '-' + (end - 1) } },
  })
  const range = result.response.headers.get('Content-Range') ?? ''
  if (!start && expected === undefined && result.response.status === 416 && range === 'bytes */0') {
    return { size: 0, bytes: new Uint8Array() }
  }
  const match = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(range)
  const bytes = new Uint8Array(responseData(result))
  const size = validSize(Number(match?.[3]))
  if (result.response.status !== 206 || start !== Number(match?.[1]) || (expected !== undefined && expected !== size)
    || Number(match?.[2]) !== Math.min(end, size) - 1 || bytes.length !== Math.min(end, size) - start) {
    throw new PreviewError('changed')
  }
  return { bytes, size }
}

export async function snapshot(target: PreviewTarget, signal: AbortSignal): Promise<Snapshot> {
  if ('device' in target) {
    const stat = responseData(await api.GET('/v1/devices/{device_id}/files/stat', {
      signal, params: { path: { device_id: target.device }, query: { path: target.path, hash: false } },
    }))
    if (stat.kind !== 'file' || !stat.version) throw new PreviewError('invalid')
    return { target, size: validSize(stat.size), version: stat.version }
  }
  if (target.size !== undefined) return { target, size: validSize(target.size), version: target.revision }
  const { size, bytes } = await libraryRange(target, 0, PAGE, signal)
  return { target, size, version: target.revision, prefix: bytes }
}

/** End is exclusive. Return an owned buffer even if a PDF worker transfers it. */
export async function readRange(file: Snapshot, start: number, end: number, signal: AbortSignal) {
  const { target, version, size, prefix } = file
  // PDF.js can coalesce many chunks of one large scan into a single request.
  // Return one matching buffer, but keep each HTTP request below the API limit.
  const limit = format(target.name) === 'pdf' ? MAX_PDF : 16 * 1024 * 1024
  if (![start, end].every(Number.isSafeInteger) || start < 0 || end < start || end > size || end - start > limit) {
    throw new PreviewError('invalid')
  }
  signal.throwIfAborted()
  const result = new Uint8Array(end - start)
  let cursor = start
  if (prefix && cursor < prefix.length) {
    result.set(prefix.subarray(cursor, end))
    cursor = Math.min(prefix.length, end)
  }
  while (cursor < end) {
    const next = Math.min(end, cursor + WINDOW)
    let chunk: Uint8Array
    if ('device' in target) {
      const response = await api.GET('/v1/devices/{device_id}/files/content', {
        signal, parseAs: 'arrayBuffer',
        params: { path: { device_id: target.device }, query: { path: target.path, offset: cursor, length: next - cursor, version } },
      })
      chunk = new Uint8Array(responseData(response))
      const headers = response.response.headers
      if (headers.get('X-File-Version') !== version || headers.get('X-File-Size') !== String(size)
        || chunk.length !== next - cursor) throw new PreviewError('changed')
    } else {
      chunk = (await libraryRange(target, cursor, next, signal, size)).bytes
    }
    result.set(chunk, cursor - start)
    cursor = next
  }
  return result
}

export function utf8(bytes: Uint8Array, first = true) {
  try {
    const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: !first }).decode(bytes)
    if (!text.includes('\0')) return text
  } catch { /* Invalid bytes are never interpreted as markup. */ }
  throw new PreviewError('binary')
}

/** A code point belongs to the page containing its first byte. */
export async function readText(file: Snapshot, page: number, signal: AbortSignal, tail = false) {
  const start = tail ? Math.max(0, file.size - PAGE) : page * PAGE
  const end = Math.min(file.size, start + PAGE)
  const bytes = await readRange(file, start, Math.min(file.size, end + 3), signal)
  let from = 0
  let to = end - start
  if (start) while (from < 3 && ((bytes[from] ?? 0) & 192) === 128) from++
  while (to < bytes.length && ((bytes[to] ?? 0) & 192) === 128) to++
  return utf8(bytes.subarray(from, to), start === 0)
}

export const languages: Record<string, string> = {
  py: 'python', js: 'javascript', jsx: 'javascript', mjs: 'javascript', cjs: 'javascript',
  ts: 'typescript', tsx: 'typescript', json: 'json', jsonl: 'json', html: 'xml', xml: 'xml',
  css: 'css', sql: 'sql', java: 'java', c: 'c', h: 'c', cpp: 'cpp', hpp: 'cpp', cs: 'csharp',
  rs: 'rust', rb: 'ruby', go: 'go', yaml: 'yaml', yml: 'yaml', sh: 'bash', bash: 'bash', php: 'php',
  swift: 'swift', kt: 'kotlin', toml: 'ini', ini: 'ini', diff: 'diff',
}

export function extension(name: string) {
  return name.toLowerCase().split('.').pop() ?? ''
}

export function format(name: string) {
  const ext = extension(name)
  if (ext === 'pdf') return 'pdf'
  if (['png', 'jpg', 'jpeg', 'bmp', 'webp', 'gif', 'avif'].includes(ext)) return 'image'
  if (['csv', 'tsv', 'xlsx'].includes(ext)) return 'table'
  if (ext === 'ipynb') return 'notebook'
  if (['md', 'markdown', 'mdown'].includes(ext)) return 'markdown'
  if (['log', 'out'].includes(ext)) return 'log'
  if (Object.hasOwn(languages, ext)) return 'code'
  return 'text'
}
