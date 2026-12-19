import type { CSSProperties } from 'react'
import artwork from './mantle.webp'
import partners from './partners.webp'
import { Painting, useArtwork } from './painting'
import { useFrames } from './motion'
import type { Pose } from './motion'
import styles from './animal.module.css'

export const characters = ['mantle', 'research', 'lab', 'code', 'chat'] as const
export type Character = typeof characters[number]

export function roleFor(role = '', name = ''): Exclude<Character, 'mantle'> {
  for (const hint of [role, name]) {
    if (/lab|experiment|train|实验|训练/i.test(hint)) return 'lab'
    if (/research|paper|read|writ|研究|科研|论文|写作|阅读/i.test(hint)) return 'research'
    if (/code|develop|program|代码|开发|编程/i.test(hint)) return 'code'
  }
  return 'chat'
}

const colors = { research: '#4065c9', lab: '#07846e', code: '#7055b9', chat: '#b66f23' }

export function BotPortrait({ role, name, color, working }: {
  role?: string; name?: string; color?: string | null; working: boolean
}) {
  const kind = roleFor(role, name)
  const accent = color && /^#[a-f0-9]{6}$/i.test(color) ? color : colors[kind]
  return <span className={styles.portrait} style={{ color: accent }} data-busy={working || undefined} data-character={kind}>
    <span className={styles.mask}>
      <img src={partners} draggable={false} alt="" className={styles.partner} />
      {working && <img src={partners} draggable={false} alt="" className={styles.partner} />}
    </span>
  </span>
}

export function Cameo({ kind }: { kind: Character }) {
  return <span className={styles.mask} data-character={kind} aria-hidden="true">
    {kind === 'mantle' ? <img className={styles.original} src={artwork} draggable={false} alt="" />
      : <img className={styles.partner} src={partners} draggable={false} alt="" />}
  </span>
}

export function Mascot({ pose, moving, greeting, kind = 'mantle', pace = 1, replay = 0 }: {
  pose: Pose; moving: boolean; greeting: boolean; kind?: Character; pace?: number; replay?: number
}) {
  const { images, ready } = useArtwork(kind)
  const action = moving ? 'lifted' : greeting && pose === 'idle' ? 'wave' : pose
  const { frame, still } = useFrames(action, ready, pace, replay)
  const flask = (kind === 'lab' || kind === 'mantle') && (frame === 10 || frame === 11)
  const celebrate = frame === 15 && !moving
  const star = celebrate || (action === 'waiting' && frame === 14)
  return <span aria-hidden="true" className={styles.figure} style={{ '--pace': pace } as CSSProperties}
    data-character={kind} data-action={action}
    data-frame={frame} data-moving={moving || undefined} data-celebrate={celebrate || undefined}>
    <span className={styles.shadow} />
    <span className={styles.body}>
      <span className={styles.gesture}>
        <Painting kind={kind} frame={frame} images={images} pace={pace} still={still} />
        <span className={styles.bubbles} data-visible={flask || undefined}><i /><i /><i /></span>
        <span className={styles.star} data-visible={star || undefined} />
        {kind !== 'mantle' && <span className={styles.sleep} data-visible={frame === 12 || undefined}>z Z</span>}
      </span>
    </span>
  </span>
}
