import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import original from './mantle.webp'
import expressions from './expressions.webp'
import partners from './partners.webp'
import type { Character } from './animal'
import { paint, side, transition } from './transitions'
import type { Drawing } from './transitions'

// One decoded copy of each sheet for the lifetime of the workbench.
const sheets = new Map<string, Promise<HTMLImageElement>>()
function load(url: string) {
  const cached = sheets.get(url)
  if (cached) return cached
  const img = new Image()
  img.src = url
  const promise = img.decode().then(() => img)
  sheets.set(url, promise)
  promise.catch(() => sheets.delete(url))
  return promise
}

export function useArtwork(kind: Character) {
  const [images, setImages] = useState<Record<string, HTMLImageElement>>({})
  const sheet = kind === 'mantle' ? expressions : partners
  useEffect(() => {
    let active = true
    for (const url of [original, sheet]) {
      load(url).then(img => {
        if (active) setImages(prev => prev[url] ? prev : { ...prev, [url]: img })
      }, () => { /* Keep the last drawing visible if an atlas is unavailable. */ })
    }
    return () => { active = false }
  }, [sheet])
  return { images, ready: !!images[sheet] }
}

const rows = { research: 0, lab: 1, code: 2, chat: 3 }
export function cell(kind: Character, frame: number) {
  if (kind === 'mantle') return frame
  const col = frame === 7 || frame === 10 || frame === 11 ? 2
    : frame >= 4 && frame <= 9 ? 1
    : frame === 15 || (frame > 0 && frame <= 3) ? 3 : 0
  return rows[kind] * 4 + col
}

// Only draw during an actual change of pose. The previous composite is the starting
// point even if a new gesture interrupts the last one before it has settled.
export function Painting({ images, kind, frame, pace, still }: {
  images: Record<string, HTMLImageElement>; kind: Character; frame: number; pace: number; still: boolean
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const buffer = useRef<HTMLCanvasElement | null>(null)
  const shown = useRef<Drawing | undefined>(undefined)
  const busy = useRef(false)
  const index = cell(kind, frame)
  const image = images[kind !== 'mantle' ? partners : index === -1 ? original : expressions]
  useLayoutEffect(() => {
    const el = canvas.current
    const ctx = el?.getContext('2d')
    if (!el || !image || !ctx) return
    const previous = shown.current
    const incoming = { image, index, kind }
    const duration = !previous || still ? 0 : (previous.kind !== kind ? 610 : 380) * pace
    const interrupted = busy.current
    const last = buffer.current ??= document.createElement('canvas')
    if (interrupted) {
      last.width = last.height = side
      last.getContext('2d')?.drawImage(el, 0, 0)
    }
    shown.current = incoming
    const start = performance.now()
    let request = 0
    function draw(context: CanvasRenderingContext2D, now: number) {
      const progress = duration ? Math.max(0, Math.min(1, (now - start) / duration)) : 1
      busy.current = progress < 1
      context.clearRect(0, 0, side, side)
      if (!previous || progress === 1) paint(context, incoming)
      else if (interrupted) {
        const opacity = progress * progress * (3 - 2 * progress)
        context.save()
        context.globalAlpha = 1 - opacity
        context.drawImage(last, 0, 0)
        context.globalCompositeOperation = 'lighter'
        context.globalAlpha = opacity
        paint(context, incoming)
        context.restore()
      } else transition(context, previous, incoming, progress, last)
      if (progress < 1) request = requestAnimationFrame(time => draw(context, time))
    }
    draw(ctx, start)
    el.dataset.painted = ''
    return () => cancelAnimationFrame(request)
  }, [image, index, kind, pace, still])
  return <canvas ref={canvas} width={side} height={side} />
}
