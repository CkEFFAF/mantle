import { useQuery } from '@tanstack/react-query'
import { useVirtualizer } from '@tanstack/react-virtual'
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react'
import { useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Failure, transient } from './controls'
import type { DisplayProps } from './controls'
import { column, delimited, workbook } from './sheets'
import type { Sheet } from './sheets'
import { extension, utf8 } from './source'
import ui from './viewer.module.css'

function Grid({ sheet }: { sheet: Sheet }) {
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
  const visible = virtual.getVirtualItems()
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
              {columns.map((index) => <td key={index} title={row.cells[index]}>{row.cells[index]}</td>)}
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
  if (result.isError) return <Failure error={result.error} retry={retry} />
  const sheet = result.data?.[index]
  if (!sheet) return <p role="status" className={ui.status}>{t('viewer.loading')}</p>
  return <>
    {ext === 'xlsx' && <div className={ui.tabs}>
      <label>{t('viewer.sheet')}
        <select value={index} onChange={(event) => choose(Number(event.target.value))}>
          {result.data?.map((item, at) => <option value={at} key={at}>{item.name}</option>)}
        </select>
      </label>
    </div>}
    <Grid key={index} sheet={sheet} />
  </>
}
