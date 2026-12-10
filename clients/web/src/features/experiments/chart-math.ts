/** Pure helpers for the metric charts: smoothing, scales and tick choice. */

export type Series = { id: string; label: string; steps: number[]; values: number[]; slot?: number }

/** Exponential moving average with debiasing (as TensorBoard does); weight in [0, 1). */
export function smooth(values: number[], weight: number): number[] {
  if (weight <= 0) return values
  const out: number[] = []
  let last = 0
  let index = 0
  for (const value of values) {
    index += 1
    last = last * weight + (1 - weight) * value
    out.push(last / (1 - weight ** index))
  }
  return out
}

export type Extent = { min: number; max: number }

export function extent(series: Series[], log: boolean): Extent | null {
  let min = Infinity
  let max = -Infinity
  for (const entry of series) {
    for (const value of entry.values) {
      if (log && value <= 0) continue
      if (value < min) min = value
      if (value > max) max = value
    }
  }
  if (!Number.isFinite(min)) return null
  if (min === max) {
    const pad = log ? min * 0.5 : Math.abs(min) * 0.1 || 1
    return { min: min - (log ? pad : pad), max: max + pad }
  }
  return { min, max }
}

export function stepExtent(series: Series[]): Extent | null {
  let min = Infinity
  let max = -Infinity
  for (const entry of series) {
    const first = entry.steps[0]
    const last = entry.steps.at(-1)
    if (first === undefined || last === undefined) continue
    min = Math.min(min, first)
    max = Math.max(max, last)
  }
  if (!Number.isFinite(min)) return null
  return min === max ? { min: min - 1, max: max + 1 } : { min, max }
}

/** Round tick values covering [min, max], about ``count`` of them. */
export function ticks(min: number, max: number, count = 5): number[] {
  const span = max - min
  if (!(span > 0)) return [min]
  const raw = span / count
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10]
    .map((m) => m * power)
    .reduce((best, s) => (Math.abs(span / s - count) < Math.abs(span / best - count) ? s : best))
  const out: number[] = []
  for (let value = Math.ceil(min / step) * step; value <= max + step * 1e-9; value += step) {
    out.push(Number(value.toPrecision(12)))
  }
  return out
}

export function logTicks(min: number, max: number): number[] {
  const out: number[] = []
  for (let power = Math.ceil(Math.log10(min)); power <= Math.floor(Math.log10(max)); power++) {
    out.push(10 ** power)
  }
  return out.length >= 2 ? out : [min, max]
}

/** Index of the point with the step closest to ``step`` (steps are sorted). */
export function nearest(steps: number[], step: number): number {
  let low = 0
  let high = steps.length - 1
  if (high < 0) return -1
  while (low < high) {
    const middle = (low + high) >> 1
    if ((steps[middle] ?? Infinity) < step) low = middle + 1
    else high = middle
  }
  const before = steps[low - 1]
  const at = steps[low] ?? Infinity
  if (before !== undefined && Math.abs(before - step) <= Math.abs(at - step)) return low - 1
  return low
}

export function compact(value: number): string {
  const size = Math.abs(value)
  if (size !== 0 && (size >= 1e5 || size < 1e-3)) return value.toExponential(2)
  return Number(value.toPrecision(4)).toString()
}

/** Group metric keys by their prefix before the first slash ("train/loss" → "train"). */
export function groupKeys(keys: string[]): [string, string[]][] {
  const groups = new Map<string, string[]>()
  for (const key of keys) {
    const slash = key.indexOf('/')
    const group = slash > 0 ? key.slice(0, slash) : ''
    groups.set(group, [...(groups.get(group) ?? []), key])
  }
  return [...groups.entries()].sort(([a], [b]) => (a === '' ? -1 : b === '' ? 1 : a.localeCompare(b)))
}
