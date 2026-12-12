import { createContext, useContext, useLayoutEffect } from 'react'
import type { MutableRefObject } from 'react'
import type { components } from '../../api/schema'

export type Row = components['schemas']['CommentReply']
export type Target = components['schemas']['CreateComment']['target']
export type Anchor = NonNullable<components['schemas']['CreateComment']['anchor']>
export interface SelectionPort {
  capture: () => Anchor | null
  reveal: (row: Row) => boolean
  valid?: (row: Row) => boolean
}

export const ReviewContext = createContext<{
  opened: boolean
  toggle: () => void
  port: MutableRefObject<SelectionPort | null>
  disabled: boolean
} | null>(null)

export function useSelectionPort(value: SelectionPort) {
  const context = useContext(ReviewContext)
  const ref = context?.port
  useLayoutEffect(() => {
    if (ref) ref.current = value
    return () => { if (ref?.current === value) ref.current = null }
  }, [ref, value])
  return !!context?.opened
}

export function selectedText(container: HTMLElement | null, text: string, page: number): Anchor | null {
  const selection = window.getSelection()
  if (!container || !selection?.rangeCount || selection.isCollapsed) return null
  const range = selection.getRangeAt(0)
  if (!container.contains(range.commonAncestorContainer)) return null
  const before = range.cloneRange()
  before.selectNodeContents(container)
  before.setEnd(range.startContainer, range.startOffset)
  const prefix = before.toString()
  const quote = range.toString()
  if (!quote || !text.startsWith(prefix + quote)) return null
  return { kind: 'text', start: Array.from(prefix).length, quote, page }
}

export function revealText(container: HTMLElement | null, from: number, count: number) {
  if (!container || from < 0 || count < 1) return false
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT)
  const range = document.createRange()
  let end = from + count
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const chars = Array.from(node.textContent ?? '')
    if (from >= 0 && from < chars.length) range.setStart(node, chars.slice(0, from).join('').length)
    if (end <= chars.length) {
      range.setEnd(node, chars.slice(0, end).join('').length)
      const selection = window.getSelection()
      selection?.removeAllRanges()
      selection?.addRange(range)
      container.scrollTop += range.getBoundingClientRect().top - container.getBoundingClientRect().top - 50
      return true
    }
    from -= chars.length
    end -= chars.length
  }
  return false
}
