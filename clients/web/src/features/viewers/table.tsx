import { useQuery } from '@tanstack/react-query'
import { useVirtualizer } from '@tanstack/react-virtual'
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSelectionPort } from '../comments/anchor'
import type { Row as Comment } from '../comments/anchor'
import { Failure, transient } from './controls'
import type { DisplayProps } from './controls'
import { column, delimited, workbook } from './sheets'
import type { Sheet } from './sheets'
import { extension, utf8 } from './source'
import ui from './viewer.module.css'

type Area = { row: number; column: number; end_row: number; end_column: number }
function Grid({ sheet, area, mark }: { sheet: Sheet; area?: Area; mark: (area: Area) => void }) {
  const { t, i18n } = useTranslation()
  const scroll = useRef<HTMLDivElement>(null)
  const [filter, search] = useState('')
  const [order, sort] = useState<{ index: number; direction: number } | null>(null)
  const rows = useMemo(() => {
    const needle = filter.toLowerCase()
    const matches = sheet.rows.map((cells, index) => ({ index, cells }))
      .filter((row) => !needle || row.cells.some((value) => value.toLowerCase().includes(needle)))
    if (order) {
      const collator = new Intl.Collator(i18n.language, { numeric: true, sensitivity: 'base' })
      matches.sort((a, b) => order.direction * collator.compare(a.cells[order.index] ?? '', b.cells[order.index] ?? ''))
    }
    return matches
  }, [filter, order, sheet, i18n.language])
  const virtual = useVirtualizer({
    count: rows.length, getScrollElement: () => scroll.current, estimateSize: () => 36, overscan: 8,
  })
  useEffect(() => {
    if (!area) return
    const pos = rows.findIndex((row) => row.index === area.row - 1)
    if (pos < 0) { search(''); return }
    virtual.scrollToIndex(pos, { align: 'auto' })
    const frame = requestAnimationFrame(() => scroll.current?.querySelector('[data-selected="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' }))
    return () => cancelAnimationFrame(frame)
  }, [area, rows, virtual])
  function pick(row: number, index: number, extend: boolean) {
    const first = extend && area ? area : { row, column: index }
    mark({ row: Math.min(first.row, row), column: Math.min(first.column, index),
      end_row: Math.max(first.row, row), end_column: Math.max(first.column, index) })
  }
  const selectedId = useId()
  function selected(row: number, column: number) {
    return !!area && row >= area.row && row <= area.end_row && column >= area.column && column <= area.end_column
  }
  const [focus, setFocus] = useState([0, 0])
  function move(event: React.KeyboardEvent, r: number, c: number) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      pick((rows[r]?.index ?? r) + 1, c + 1, event.shiftKey)
      return
    }
    const delta: Record<string, [number, number]> = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] }
    const step = delta[event.key]
    if (!step) return
    event.preventDefault()
    const next = r + step[0]
    const columnIndex = c + step[1]
    if (!rows[next] || columnIndex < 0 || columnIndex >= sheet.width) return
    setFocus([next, columnIndex])
    virtual.scrollToIndex(next, { align: 'auto' })
    // Move focus before the next keydown. Only an unmounted virtual row
    // needs a later frame, and must not take focus back from another cell.
    const origin = event.currentTarget
    const target = () => scroll.current?.querySelector<HTMLElement>('tr[aria-rowindex="' + (next + 2) + '"] td[data-column="' + columnIndex + '"]')
    const cell = target()
    if (cell) cell.focus()
    else requestAnimationFrame(() => {
      if (document.activeElement === origin) target()?.focus()
    })
  }
  const visible = virtual.getVirtualItems()
  const activeRow = visible.some((item) => item.index === focus[0]) ? focus[0] : visible[0]?.index
  const columns = Array.from({ length: sheet.width }, (_, i) => i)
  const top = visible[0]?.start ?? 0
  const bottom = virtual.getTotalSize() - (visible.at(-1)?.end ?? 0)
  return <>
    <div className={ui.tools}>
      <input type="search" maxLength={256} aria-label={t('viewer.filter')} placeholder={t('viewer.filter')} value={filter}
        onChange={(event) => { search(event.target.value); scroll.current?.scrollTo(0, 0) }} />
      <span role="status">{t('viewer.rows', { rows: rows.length, total: sheet.rows.length, cols: sheet.width })}</span>
    </div>
    <div ref={scroll} tabIndex={0} className={ui.sheet} role="region" aria-label={t('viewer.kind.table')}>
      <span hidden id={selectedId}>{t('comments.selected')}</span>
      <table aria-rowcount={rows.length + 1}>
        <thead><tr><th scope="col">#</th>{columns.map((index) => {
          const direction = order?.index === index ? order.direction : 0
          const Icon = !direction ? ChevronsUpDown : direction === 1 ? ArrowUp : ArrowDown
          return <th key={index} scope="col" aria-sort={!direction ? 'none' : direction === 1 ? 'ascending' : 'descending'}>
            <button aria-label={t('viewer.sort', { name: column(index) })} onClick={() => {
              sort(direction < 0 ? null : { index, direction: direction ? -1 : 1 })
              scroll.current?.scrollTo({ top: 0 })
            }}>{column(index)}<Icon size={14} /></button>
          </th>
        })}</tr></thead>
        <tbody>
          {top > 0 && <tr aria-hidden><td colSpan={sheet.width + 1} style={{ height: top }} /></tr>}
          {visible.map((item) => {
            const row = rows[item.index]
            return row && <tr key={row.index} aria-rowindex={item.index + 2}>
              <th scope="row">{row.index + 1}</th>
              {columns.map((index) => <td key={index} title={row.cells[index]} data-column={index}
                tabIndex={activeRow === item.index && focus[1] === index ? 0 : -1} onFocus={() => setFocus([item.index, index])}
                data-selected={selected(row.index + 1, index + 1)}
                aria-describedby={selected(row.index + 1, index + 1) ? selectedId : undefined}
                onClick={(e) => pick(row.index + 1, index + 1, e.shiftKey)}
                onKeyDown={(e) => move(e, item.index, index)}>{row.cells[index]}</td>)}
            </tr>
          })}
          {bottom > 0 && <tr aria-hidden><td colSpan={sheet.width + 1} style={{ height: bottom }} /></tr>}
        </tbody>
      </table>
      {!rows.length && <p className={ui.status}>{t('viewer.noRows')}</p>}
    </div>
  </>
}

export default function Table({ bytes, name, retry }: DisplayProps) {
  const { t } = useTranslation()
  const id = useId()
  const [index, choose] = useState(0)
  const ext = extension(name)
  const result = useQuery({
    queryKey: ['preview-sheet', id],
    queryFn: async () => ext === 'xlsx' ? workbook(bytes) : [delimited(utf8(bytes), ext === 'tsv' ? '\t' : ',')],
    ...transient,
  })
  const [area, mark] = useState<Area>()
  useSelectionPort({
    capture() {
      const tab = result.data?.[index]
      return tab && area ? { kind: 'cells', sheet: tab.name || '1', ...area } : null
    },
    reveal({ anchor }: Comment) {
      const next = result.data?.findIndex((tab) => (tab.name || '1') === anchor.sheet)
      if (next == null || next < 0) return false
      choose(next)
      mark({ row: Number(anchor.row), column: Number(anchor.column), end_row: Number(anchor.end_row), end_column: Number(anchor.end_column) })
      return true
    },
  })
  if (result.isError) return <Failure error={result.error} retry={retry} />
  const sheet = result.data?.[index]
  if (!sheet) return <p role="status" className={ui.status}>{t('viewer.loading')}</p>
  return <>
    {ext === 'xlsx' && <div className={ui.tabs}>
      <label>{t('viewer.sheet')}
        <select value={index} onChange={(event) => { mark(undefined); choose(Number(event.target.value)) }}>
          {result.data?.map((item, at) => <option value={at} key={at}>{item.name}</option>)}
        </select>
      </label>
    </div>}
    <Grid key={index} sheet={sheet} area={area} mark={mark} />
  </>
}
