import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

export type Pose = 'idle' | 'working' | 'lab' | 'waiting' | 'focus' | 'happy'
export type Action = Pose | 'wave' | 'lifted'
type Beat = [frame: number, ms: number]
type Motion = { still: number; enter: Beat[]; loop: Beat[] }

// Hold a pose long enough to read it before moving on. Frames 4–7 open the laptop,
// 8–11 lift the flask, 12–15 sleep, yawn, react and jump. -1 is the original portrait.
// Look around, lift one arm, wink, rest, then peek once more. The uneven
// pauses keep this independent of the work loop and of incoming activity.
const atRest: Beat[] = [
  [1, 620], [2, 980], [1, 610], [-1, 4250],
  [0, 1650], [1, 820], [-1, 5100],
  [1, 620], [2, 650], [3, 1060], [2, 530], [1, 600], [-1, 6800],
]
const actions: Record<Action, Motion> = {
  idle: { still: -1, enter: [[0, 480], [-1, 2600]], loop: atRest },
  wave: { still: -1, enter: [[1, 500], [2, 540], [3, 1450], [2, 520], [1, 480], [-1, 4600]], loop: atRest },
  working: { still: 6, enter: [[0, 440], [4, 680], [5, 740], [6, 2100]],
    loop: [[7, 1350], [6, 2800], [7, 1900], [6, 3550]] },
  lab: { still: 10, enter: [[0, 440], [8, 720], [9, 880], [10, 2100]],
    loop: [[11, 1700], [10, 2850], [9, 1800], [10, 3150]] },
  waiting: { still: 14, enter: [[0, 460], [14, 0]], loop: [] },
  focus: { still: 12, enter: [[0, 480], [13, 1160], [12, 0]], loop: [] },
  happy: { still: 15, enter: [[14, 560], [15, 1080], [3, 1380], [2, 480], [1, 470], [-1, 0]], loop: [] },
  lifted: { still: 14, enter: [[14, 100]], loop: [] },
}

export function choreography(from: number, to: Action, reduced = false, replay = false): Pick<Motion, 'enter' | 'loop'> {
  const action = actions[to]
  if (reduced) return { enter: [[action.still, 0]], loop: [] }
  if (to === 'lifted') return action
  if (from === -1 && to === 'idle') return { enter: [[-1, 1550]], loop: atRest }
  if (from === 12 && to === 'focus' && !replay) return { enter: [], loop: [] }
  if (from >= 1 && from <= 3 && to === 'idle') {
    // Let a greeting settle even if the pointer already left the button.
    return { enter: actions.wave.enter.slice(actions.wave.enter.length - from), loop: atRest }
  }
  const exit: Beat[] = []
  if (from >= 5 && from <= 7 && (to !== 'working' || replay)) {
    if (from > 5) exit.push([5, 470])
    exit.push([4, 450])
  } else if (from >= 9 && from <= 11 && (to !== 'lab' || replay)) {
    if (from > 9) exit.push([9, 500])
    exit.push([8, 480])
  } else if (from === 12 && (to !== 'focus' || replay)) exit.push([13, 840])
  else if (from >= 2 && from <= 3 && to !== 'wave') exit.push([1, 430])

  // Resume at the nearest drawing if the user reverses a change mid-gesture.
  const start = action.enter.findIndex(([frame]) => frame === from)
  const continuing = !replay && start >= 0 && (to === 'working' || to === 'lab' || to === 'focus')
  if (!replay && ((to === 'working' && from === 7) || (to === 'lab' && from === 11))) {
    return { enter: [[from, 1300]], loop: [...action.loop.slice(1), ...action.loop.slice(0, 1)] }
  }
  return { enter: [...exit, ...action.enter.slice(continuing ? start : 0)], loop: action.loop }
}

function subscribe(callback: () => void) {
  const media = window.matchMedia('(prefers-reduced-motion: reduce)')
  media.addEventListener('change', callback)
  document.addEventListener('visibilitychange', callback)
  return () => {
    media.removeEventListener('change', callback)
    document.removeEventListener('visibilitychange', callback)
  }
}

function playback() {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return 'still'
  return document.hidden ? 'paused' : 'play'
}

export function useFrames(action: Action, ready: boolean, pace: number, replay: number) {
  const mode = useSyncExternalStore(subscribe, playback)
  const [frame, setFrame] = useState(-1)
  const current = useRef(-1)
  const settle = useRef(0)
  const played = useRef(replay)
  useEffect(() => {
    if (!ready || mode === 'paused') return
    // Keep the props in hand during a drag. The outer element handles the tilt.
    if (action === 'lifted' && current.current >= 4 && current.current <= 13) return
    const { enter, loop } = choreography(current.current, action, mode === 'still', replay !== played.current)
    played.current = replay
    let timer: number | undefined
    let index = 0
    function next() {
      const beat = index < enter.length ? enter[index] : loop.length ? loop[(index - enter.length) % loop.length] : undefined
      if (!beat) return
      if (current.current !== beat[0]) {
        current.current = beat[0]
        setFrame(beat[0])
        settle.current = performance.now() + 410 * pace
      }
      index++
      if (index < enter.length || loop.length) timer = window.setTimeout(next, beat[1] * pace)
    }
    // Input stays responsive, but don't cut an in-flight transition in half.
    const delay = mode === 'still' || action === 'lifted' ? 0 : settle.current - performance.now()
    if (delay > 0) timer = window.setTimeout(next, delay)
    else next()
    return () => window.clearTimeout(timer)
  }, [action, ready, mode, pace, replay])
  return { frame, still: mode === 'still' }
}
