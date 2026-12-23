import type { Character } from './animal'

export const side = 320
export type Drawing = { image: HTMLImageElement; index: number; kind: Character }
type Ctx = CanvasRenderingContext2D

export function paint(ctx: Ctx, { image, index }: Drawing) {
  if (index === -1) {
    const w = side * 1.37
    const h = w * image.naturalHeight / image.naturalWidth
    ctx.drawImage(image, (side - w) / 2, (side - h) / 2, w, h)
  } else {
    const size = image.naturalWidth / 4
    ctx.drawImage(image, index % 4 * size, Math.floor(index / 4) * size, size, size, 0, 0, side, side)
  }
}

// Anchors in the 320-unit drawing space. Keep the gaze on a continuous path while
// the artist's key poses take over from each other at the fastest point of motion.
const eyes: Record<number, [x: number, y: number]> = {
  [-1]: [133, 152], 0: [149, 161], 1: [147, 159], 2: [148, 158], 3: [141, 153],
  4: [161, 157], 5: [159, 160], 6: [154, 167], 7: [148, 181],
  8: [149, 160], 9: [156, 151], 10: [151, 139], 11: [158, 139],
  12: [143, 196], 13: [155, 151], 14: [147, 136], 15: [147, 121],
}

const smooth = (t: number) => t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t)
const mix = (a: number, b: number, t: number) => a + (b - a) * t

// Neck centres in each pose. Use the unobstructed flask from drawing 8 during
// pick-up and set-down, so it travels with the hand instead of fading in twice.
const flask: Record<number, [x: number, y: number]> = { 8: [60, 230], 9: [103, 181], 10: [61, 121], 11: [68, 127] }
const glass = 'M43 230 C43 218 78 218 78 230 Q78 236 72 237 L72 246 C110 258 98 298 60 296 C19 298 12 256 47 246 L47 237 Q42 235 43 230 Z'
const hand: Record<number, string> = {
  9: 'M113 241 Q112 223 132 225 Q154 230 169 214 L188 222 Q186 264 141 264 Q115 261 113 241',
  10: 'M70 190 C70 170 96 169 108 184 Q124 196 151 181 Q151 227 115 229 Q71 226 70 190',
  11: 'M70 198 C70 172 97 172 108 186 Q124 194 151 182 Q151 230 115 231 Q70 227 70 198',
}

// The sleeping pose has two folded tentacles in front of the face. These stay
// planted on the desk as the head sinks onto them, and lift last on waking.
function curl(ctx: Ctx, drawing: Drawing, down: number, buffer: HTMLCanvasElement) {
  const rest = { ...drawing, index: 12 }
  const weight = smooth((down - .13) / .18)
  if (weight < 1) {
    ctx.save()
    ctx.globalAlpha = 1 - weight
    ctx.translate(-3 * down, 10 * down)
    paint(ctx, { ...drawing, index: 13 })
    ctx.restore()
  }
  if (!weight) return
  if (buffer.width !== side) buffer.width = buffer.height = side
  const layer = buffer.getContext('2d')
  if (!layer) return
  layer.clearRect(0, 0, side, side)
  // The two layers overlap behind the hood. Keep the front tentacles fixed.
  layer.save()
  layer.clip(new Path2D('M0 188 H242 L272 223 V320 H0 Z'))
  paint(layer, rest)
  layer.fillStyle = '#fff1df'
  layer.beginPath()
  layer.ellipse(146, 199, 47, 20, .13, 0, 2 * Math.PI)
  layer.fill()
  layer.restore()
  layer.save()
  layer.translate(0, -23 * (1 - down))
  layer.clip(new Path2D('M0 0 H320 V220 H196 Q162 214 135 220 Q80 211 56 220 H0 Z'))
  paint(layer, rest)
  layer.restore()
  ctx.save()
  ctx.globalAlpha = weight
  ctx.globalCompositeOperation = 'lighter'
  ctx.drawImage(buffer, 0, 0)
  ctx.restore()
}

function carry(ctx: Ctx, pose: Drawing, x: number, y: number, tilt: number) {
  const grip = flask[pose.index]
  if (!grip) { paint(ctx, pose); return }
  const [gx, gy] = grip
  const outline = new Path2D()
  outline.addPath(new Path2D(glass), new DOMMatrix().translate(gx, gy).scale(1.1).translate(-60, -230))
  ctx.save()
  ctx.clip(outline)
  if (pose.index !== 8) paint(ctx, { ...pose, index: 0 })
  ctx.restore()
  outline.rect(0, 0, side, side)
  ctx.save()
  ctx.clip(outline, 'evenodd')
  paint(ctx, pose)
  ctx.restore()
  ctx.save()
  ctx.translate(x, y)
  ctx.rotate(tilt)
  ctx.translate(-60, -230)
  ctx.clip(new Path2D(glass))
  paint(ctx, { ...pose, index: 8 })
  ctx.restore()
  const arm = hand[pose.index]
  if (arm) {
    ctx.save()
    ctx.clip(new Path2D(arm))
    paint(ctx, pose)
    ctx.restore()
  }
}

export function transition(ctx: Ctx, before: Drawing, after: Drawing, progress: number, buffer: HTMLCanvasElement) {
  const t = smooth(progress)
  const actor = before.kind === after.kind
  const mantle = actor && before.kind === 'mantle'
  const a = mantle ? eyes[before.index] : undefined
  const b = mantle ? eyes[after.index] : undefined
  const dx = a && b ? b[0] - a[0] : 0
  const dy = a && b ? b[1] - a[1] : 0
  if (mantle && ((before.index === 13 && after.index === 12) || (before.index === 12 && after.index === 13))) {
    curl(ctx, before, before.index === 13 ? t : 1 - t, buffer)
    return
  }
  if (mantle && ((before.index === 8 && after.index === 0) || (before.index === 0 && after.index === 8))) {
    const pick = after.index === 8 ? t : 1 - t
    if (pick > .43) {
      carry(ctx, { ...before, index: 8 }, 60 - 92 * (1 - pick) ** 2, 230, 0)
    } else {
      paint(ctx, { ...before, index: 0 })
      ctx.save()
      ctx.translate(-92 * (1 - pick) ** 2, 0)
      ctx.clip(new Path2D(glass))
      paint(ctx, { ...before, index: 8 })
      ctx.restore()
    }
    return
  }
  const start = mantle ? flask[before.index] : undefined
  const end = mantle ? flask[after.index] : undefined
  if (start && end && Math.abs(start[1] - end[1]) > 20) {
    if (t < .025 || t > .975) { paint(ctx, t < .5 ? before : after); return }
    const pose = t < .5 ? before : after
    const shift = t < .5 ? t : t - 1
    const lift = Math.sin(Math.PI * t)
    ctx.save()
    ctx.translate(dx * shift, dy * shift)
    carry(ctx, pose, mix(start[0], end[0], t) - dx * shift - lift * 6,
      mix(start[1], end[1], t) - dy * shift - lift * 8, lift * -.09)
    ctx.restore()
    return
  }
  // Give a character change a little more overlap than a change of expression.
  const overlap = actor ? .18 : .33
  const weight = smooth((progress - .5) / overlap + .5)
  for (const [drawing, alpha, shift] of [[before, 1 - weight, t], [after, weight, t - 1]] as const) {
    if (!alpha) continue
    ctx.save()
    ctx.globalAlpha = alpha
    ctx.globalCompositeOperation = 'lighter'
    ctx.translate(dx * shift, actor ? dy * shift : 32 * shift * shift)
    paint(ctx, drawing)
    ctx.restore()
  }
}
