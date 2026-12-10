import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { compact, extent, logTicks, nearest, smooth, stepExtent, ticks } from './chart-math'
import type { Series } from './chart-math'
import styles from './experiments.module.css'

export const MAX_SERIES = 8
const HEIGHT = 220
const PAD = { top: 12, right: 14, bottom: 26, left: 52 }

function useWidth() {
  const ref = useRef<HTMLElement>(null)
  const [width, setWidth] = useState(480)
  useEffect(() => {
    const node = ref.current
    if (!node || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.max(240, Math.floor(entry.contentRect.width)))
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  return { ref, width }
}

/** Series keep their slot (color) by position in ``series``; callers pass a stable order. */
export function MetricChart({ title, series, log, smoothing }: {
  title: string; series: Series[]; log: boolean; smoothing: number
}) {
  const { t } = useTranslation()
  const { ref, width } = useWidth()
  const titleId = useId()
  const [cursor, setCursor] = useState<number | null>(null)
  const [table, setTable] = useState(false)
  const shown = useMemo(
    () => series.slice(0, MAX_SERIES).map((entry, index) => ({
      ...entry, slot: entry.slot ?? index + 1, values: smooth(entry.values, smoothing),
    })),
    [series, smoothing],
  )
  const ys = extent(shown, log)
  const xs = stepExtent(shown)
  const plotWidth = width - PAD.left - PAD.right
  const plotHeight = HEIGHT - PAD.top - PAD.bottom
  if (!ys || !xs) {
    return <figure ref={ref} className={styles.chart} aria-labelledby={titleId}>
      <figcaption id={titleId} className={styles.chartTitle}>{title}</figcaption>
      <p className={styles.chartEmpty}>{t('experiments.noPoints')}</p>
    </figure>
  }
  const lo = log ? Math.log10(ys.min) : ys.min
  const hi = log ? Math.log10(ys.max) : ys.max
  const x = (step: number) => PAD.left + ((step - xs.min) / (xs.max - xs.min)) * plotWidth
  const y = (value: number) => PAD.top + (1 - ((log ? Math.log10(value) : value) - lo) / (hi - lo)) * plotHeight
  const yTicks = log ? logTicks(ys.min, ys.max) : ticks(ys.min, ys.max, 4)
  const xTicks = ticks(xs.min, xs.max, Math.max(2, Math.floor(plotWidth / 90)))
  const paths = shown.map((entry) => {
    let d = ''
    let open = false
    entry.steps.forEach((step, index) => {
      const value = entry.values[index]
      if (value === undefined || (log && value <= 0)) { open = false; return }
      d += `${open ? 'L' : 'M'}${x(step).toFixed(1)},${y(value).toFixed(1)}`
      open = true
    })
    return { id: entry.id, slot: entry.slot ?? 0, d }
  })
  const hover = cursor === null ? [] : shown.flatMap((entry, position) => {
    const index = nearest(entry.steps, cursor)
    const step = entry.steps[index]
    const value = entry.values[index]
    if (step === undefined || value === undefined || (log && value <= 0)) return []
    return [{ id: entry.id, label: entry.label, slot: entry.slot ?? position + 1, step, value }]
  })
  const allSteps = [...new Set(shown.flatMap((entry) => entry.steps))].sort((a, b) => a - b)

  const steps = xs
  function move(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect()
    const ratio = (event.clientX - box.left - PAD.left) / plotWidth
    if (ratio < -0.02 || ratio > 1.02) { setCursor(null); return }
    setCursor(steps.min + Math.min(1, Math.max(0, ratio)) * (steps.max - steps.min))
  }

  function key(event: KeyboardEvent<SVGSVGElement>) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    event.preventDefault()
    const current = cursor === null ? -1 : nearest(allSteps, cursor)
    const next = event.key === 'ArrowLeft' ? Math.max(0, current - 1) : Math.min(allSteps.length - 1, current + 1)
    setCursor(allSteps[next] ?? null)
  }

  const cursorX = cursor === null ? null : x(cursor)
  const firstHover = hover[0]
  return <figure ref={ref} className={styles.chart} aria-labelledby={titleId}>
    <figcaption className={styles.chartHead}>
      <span id={titleId} className={styles.chartTitle}>{title}</span>
      <button type="button" className={styles.linkButton} onClick={() => setTable(!table)} aria-expanded={table}>
        {t(table ? 'experiments.hideTable' : 'experiments.showTable')}
      </button>
    </figcaption>
    {shown.length > 1 && <ul className={styles.legend}>
      {shown.map((entry) => <li key={entry.id}>
        <span className={styles.swatch} data-slot={entry.slot} aria-hidden="true" />{entry.label}
      </li>)}
    </ul>}
    <div className={styles.plot}>
      <svg width={width} height={HEIGHT} role="img" aria-labelledby={titleId} tabIndex={0}
        onPointerMove={move} onPointerLeave={() => setCursor(null)} onKeyDown={key} onBlur={() => setCursor(null)}>
        <g className={styles.grid}>
          {yTicks.map((tick) => <g key={`y${tick}`}>
            <line x1={PAD.left} x2={width - PAD.right} y1={y(tick)} y2={y(tick)} />
            <text x={PAD.left - 6} y={y(tick)} textAnchor="end" dominantBaseline="middle">{compact(tick)}</text>
          </g>)}
          {xTicks.map((tick) => <text key={`x${tick}`} x={x(tick)} y={HEIGHT - 8} textAnchor="middle">{compact(tick)}</text>)}
        </g>
        {paths.map((path) => <path key={path.id} d={path.d} className={styles.line} data-slot={path.slot} />)}
        {cursorX !== null && <line className={styles.cursor} x1={cursorX} x2={cursorX} y1={PAD.top} y2={HEIGHT - PAD.bottom} />}
        {hover.map((point) => <circle key={point.id}
          className={styles.dot} data-slot={point.slot} cx={x(point.step)} cy={y(point.value)} r={4} />)}
      </svg>
      {cursorX !== null && firstHover && <div className={styles.tooltip} role="status"
        style={cursorX > width / 2 ? { right: width - cursorX + 10 } : { left: cursorX + 10 }}>
        <strong>{t('experiments.step')} {compact(firstHover.step)}</strong>
        {hover.map((point) => <span key={point.id}>
          {shown.length > 1 && <span className={styles.swatch} data-slot={point.slot} aria-hidden="true" />}
          {shown.length > 1 && `${point.label}: `}{compact(point.value)}
        </span>)}
      </div>}
    </div>
    {table && <div className={styles.tableWrap}><table className={styles.table}>
      <thead><tr><th>{t('experiments.step')}</th>{shown.map((entry) => <th key={entry.id}>{entry.label}</th>)}</tr></thead>
      <tbody>{allSteps.slice(-200).map((step) => <tr key={step}>
        <th scope="row">{step}</th>
        {shown.map((entry) => {
          const value = entry.values[entry.steps.indexOf(step)]
          return <td key={entry.id}>{value === undefined ? '' : compact(value)}</td>
        })}
      </tr>)}</tbody>
    </table></div>}
  </figure>
}
