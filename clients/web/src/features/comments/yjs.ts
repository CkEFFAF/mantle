import * as Y from 'yjs'
import { pack, unpack } from '../documents/sync'
import type { Anchor, Row } from './anchor'

// Associate endpoints with the selected characters. Adjacent insertions stay outside.
export function selectedY(type: Y.Text | Y.XmlText, from: number, to: number, text: string, prefix = 0): Anchor | null {
  if (from < 0 || to <= from || to > text.length) return null
  function encode(at: number, assoc: number) {
    return pack(Y.encodeRelativePosition(Y.createRelativePositionFromTypeIndex(type, at, assoc)))
  }
  return { kind: 'yjs', start: prefix + Array.from(text.slice(0, from)).length, seq: 0,
    quote: text.slice(from, to), start_rel: encode(from, 0), end_rel: encode(to, -1) }
}

export function resolveY(doc: Y.Doc, row: Row) {
  try {
    const begin = Y.decodeRelativePosition(unpack(String(row.anchor.start_rel)))
    const end = Y.decodeRelativePosition(unpack(String(row.anchor.end_rel)))
    const left = Y.createAbsolutePositionFromRelativePosition(begin, doc)
    const right = Y.createAbsolutePositionFromRelativePosition(end, doc)
    if (!left || !right || left.type !== right.type || right.index <= left.index) return null
    return { begin, end, left, right }
  } catch { return null }
}
