import * as Dialog from '@radix-ui/react-dialog'
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronLeft, ChevronRight, Circle, Pencil, Plus, X } from 'lucide-react'
import { useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { panelKey } from '../../panels/api'
import type { RecordRow } from '../../panels/contract'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { useDesk } from './desk'
import s from './desk.module.css'
import pane from './work-panels.module.css'

const types = ['meeting','deadline','reminder','todo','study','life']
const names = ['会议','截止','提醒','待办','学习','生活']
function kind(row?: RecordRow) {
  const tags = row?.body.tags
  return types.find(t => Array.isArray(tags) && tags.includes('calendar-' + t)) ?? 'todo'
}
function shift(date: Date, days: number) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days)
}
export function stamp(date: Date) {
  const pad = (n: number) => String(n).padStart(2, '0')
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate())
}
function clock(date: Date) { return date.toTimeString().slice(0, 5) }
export function useCalendar() {
  const user = useViewer().profile.user_id
  const key = panelKey(user, 'user:' + user)
  const client = useQueryClient()
  const action = useAction()
  const request = useRef<{ payload: string; id: string }>(null)
  function save(body: RecordRow['body'], row?: RecordRow, done?: (record: RecordRow) => void) {
    void action.action(async () => {
      const payload = JSON.stringify([row?.id, row?.version, body])
      if (request.current?.payload !== payload) request.current = { payload, id: uuidv7() }
      const headers = { 'Idempotency-Key': request.current.id }
      try {
        if (row && (row.type !== 'todo' || row.owner_kind !== 'user' || row.owner_id !== user || row.scope_id !== 'user:' + user)) throw new Error()
        const record = row
          ? responseData(await api.PATCH('/v1/records/{record_id}', {
            params: { path: { record_id: row.id } }, headers, body: { version: row.version, body },
          }))
          : responseData(await api.POST('/v1/records', { headers, body: { type: 'todo', scope: 'user:' + user, body } }))
        request.current = null
        done?.(record)
      } finally { await client.invalidateQueries({ queryKey: key }) }
    })
  }
  return { key, save, user, action }
}

export function Schedule({ item, close, mode = 'event' }: { item: Date | RecordRow; close: () => void; mode?: 'event' | 'todo' | 'goal' }) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { setDate } = useDesk()
  const { action, save } = useCalendar()
  const schedule = mode === 'event'
  const row = item instanceof Date ? undefined : item
  const date = item instanceof Date ? item : new Date(String(item.body.due))
  const title = mode === 'goal' ? zh ? '编辑目标' : 'Edit goal'
    : mode === 'todo' ? zh ? '编辑待办' : 'Edit to-do' : row ? zh ? '编辑日程' : 'Edit event' : zh ? '新建日程' : 'New event'
  const label = mode === 'goal' ? zh ? '目标内容' : 'Goal title'
    : mode === 'todo' ? zh ? '待办内容' : 'To-do title' : zh ? '日程内容' : 'Event title'
  const initialDue = Number.isFinite(+date) ? stamp(date) + 'T' + clock(date) : ''
  return <Dialog.Root open onOpenChange={open => { if (!open && !action.busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={[shared.dialog, shared.section, pane.calendarDialog].join(' ')}>
        <div className={shared.heading}><Dialog.Title>{title}</Dialog.Title>
          <Dialog.Close disabled={action.busy} aria-label={t('commands.close')} className={shared.button}><X size={15} /></Dialog.Close></div>
        <Dialog.Description className={shared.meta}>{zh ? '个人待办 · 设备时区' : 'Personal to-do · Device time zone'} · {Intl.DateTimeFormat().resolvedOptions().timeZone}</Dialog.Description>
        <form className={shared.form} onSubmit={event => {
          event.preventDefault()
          const fields = new FormData(event.currentTarget)
          const input = String(fields.get('time') ?? '')
          const due = input ? new Date(input) : null
          const text = String(fields.get('text')).trim()
          const savedTags = Array.isArray(row?.body.tags) ? row.body.tags : []
          const tags = schedule ? [...savedTags.filter(t => !String(t).startsWith('calendar-')), 'calendar-' + String(fields.get('category'))] : savedTags
          if (text && (due ? Number.isFinite(+due) : !schedule)) save({ ...row?.body, text, tags, due: due?.toISOString() ?? null }, row, () => {
            if (due && schedule) setDate(due)
            close()
          })
        }}>
          <Input name="text" required maxLength={2000} label={label} defaultValue={String(row?.body.text ?? '')} />
          {schedule && <label>{zh ? '分类' : 'Category'} <select name="category" defaultValue={kind(row)}>
            {types.map((v,i) => <option key={v} value={v}>{zh ? names[i] : v}</option>)}
          </select></label>}
          <Input name="time" required={schedule} type="datetime-local" label={zh ? '时间' : 'Time'} defaultValue={initialDue} />
          <ActionError error={action.error} />
          <button className={shared.primary} disabled={action.busy}>{t('memory.save')}</button>
        </form>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

export default function Planner({ calendar, original, studio }: { calendar: boolean; studio?: boolean; original: () => void }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { date, setDate, setInbox } = useDesk()
  const { key, save, action, user } = useCalendar()
  const [editing, edit] = useState<Date | RecordRow>()
  const [month, showMonth] = useState(!!studio && calendar)
  const first = month ? new Date(date.getFullYear(), date.getMonth(), 1) : date
  const start = shift(first, -(first.getDay() + 6) % 7)
  const endOfMonth = new Date(date.getFullYear(), date.getMonth() + 1, 0)
  const end = month ? shift(endOfMonth, 7 - (endOfMonth.getDay() + 6) % 7) : shift(start, 7)
  function step(delta: number) {
    if (!month) return setDate(shift(date, calendar ? delta * 7 : delta))
    const last = new Date(date.getFullYear(), date.getMonth() + delta + 1, 0)
    setDate(new Date(last.getFullYear(), last.getMonth(), Math.min(last.getDate(), date.getDate())))
  }
  const scope = 'user:' + user
  const list = useInfiniteQuery({
    queryKey: [...key, 'schedule', start.toISOString(), end.toISOString()], initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => responseData(await api.POST('/v1/records/query', {
      signal, body: { types: ['todo'], scope, descendants: false, limit: 200, cursor: pageParam,
        where: [{ path: ['due'], op: 'ge', value: shift(start, -1).toISOString() },
          { path: ['due'], op: 'lt', value: shift(end, 1).toISOString() }] },
    })),
    getNextPageParam: page => page.next_cursor ?? undefined, staleTime: 15000, refetchInterval: 60_000,
  })
  const rows = (list.data?.pages.flatMap(page => page.items) ?? [])
    .filter(row => row.type === 'todo' && row.owner_id === user && row.owner_kind === 'user' && row.scope_id === scope && typeof row.body.due === 'string')
    .map(row => ({ row, time: new Date(String(row.body.due)) })).filter(entry => entry.time >= start && entry.time < end)
    .sort((a, b) => +a.time - +b.time)
  const today = stamp(new Date())
  const dateKey = stamp(date)
  const days: Date[] = []
  for (let day = start; day < end; day = shift(day, 1)) days.push(day)
  const byDay = new Map<string, typeof rows>()
  for (const entry of rows) {
    const key = stamp(entry.time)
    const entries = byDay.get(key)
    if (entries) entries.push(entry)
    else byDay.set(key, [entry])
  }
  const selected = byDay.get(dateKey) ?? []
  const from = Math.min(8, ...rows.map(entry => entry.time.getHours()))
  const until = Math.max(22, ...rows.map(entry => entry.time.getHours()))
  function create(day: Date, hour = 9) { const next = shift(day, 0); next.setHours(hour); edit(next) }
  const label = (d: Date, options: Intl.DateTimeFormatOptions) => d.toLocaleDateString(i18n.language, options)
  return <div className={[s.planner, pane.pane, pane.calendar].join(' ')} data-calendar={studio && calendar || undefined}>
    <div className={s.bar}>
      {studio && calendar && <>
        <button aria-pressed={month} onClick={() => showMonth(true)}>{zh ? '月' : 'Month'}</button>
        <button aria-pressed={!month} onClick={() => showMonth(false)}>{zh ? '周' : 'Week'}</button>
      </>}
      <button aria-label={zh ? '上一个' : 'Previous'} onClick={() => step(-1)}><ChevronLeft /></button>
      <b>{calendar ? label(date, { year: 'numeric', month: 'short' }) : label(date, { month: 'short', day: 'numeric', weekday: 'short' })}</b>
      <button aria-label={zh ? '下一个' : 'Next'} onClick={() => step(1)}><ChevronRight /></button>
      <span />
      <button onClick={original}>{t(calendar ? 'panels.records' : 'm2.tasks')}</button>
      {calendar && <button onClick={() => setDate(new Date())}>{zh ? '今天' : 'Today'}</button>}
      <button className={s.add} onClick={() => create(date)}><Plus />{zh ? '日程' : 'Event'}</button>
    </div>
    <QueryStatus {...list} /><ActionError error={action.error} />
    {list.hasNextPage && <button className={shared.button} disabled={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()}>{t('panels.more')}</button>}
    {studio && calendar && <div className={s.legend}>{types.map((v,i) =>
      <small key={v} data-kind={v}>{zh ? names[i] : v}</small>)}</div>}
    <div className={pane.calendarBody + (calendar ? ' ' + pane.calendarSpacing : '')}>
      {month && <div className={s.month} data-month style={{ '--weeks': days.length / 7 } as CSSProperties}>
        {days.slice(0, 7).map(day => <small key={stamp(day)}>{label(day, { weekday: 'short' })}</small>)}
        {days.map(day => {
          const dayKey = stamp(day)
          const entries = byDay.get(dayKey) ?? []
          return <button key={dayKey} data-muted={date.getMonth() !== day.getMonth()}
            aria-label={entries.length ? dayKey + (zh ? ' · ' + entries.length + ' 项' : ' · ' + entries.length + ' events') : dayKey}
            aria-current={dayKey === today ? 'date' : undefined} aria-pressed={dayKey === dateKey} onClick={() => { setDate(day); setInbox(false) }}>
            <b data-today={dayKey === today}>{day.getDate()}</b>
            {entries.slice(0, 2).map(({ row, time }) => <span key={row.id} data-kind={kind(row)} title={String(row.body.text)}
              data-done={!!row.body.done}><time>{clock(time)}</time> {String(row.body.text)}</span>)}
            {entries.length > 2 && <small>+{entries.length - 2}</small>}
          </button>
        })}
      </div>}
      {calendar && !month && <div className={s.week} data-week role="region" aria-label={zh ? '每周日历' : 'Weekly calendar'} tabIndex={0}>
        <div className={pane.weekGrid}>
          <div className={s.days}><small />
            {days.map(day => <button key={stamp(day)} aria-current={stamp(day) === today ? 'date' : undefined}
              aria-pressed={stamp(day) === dateKey} data-today={stamp(day) === today}
              onClick={() => { setDate(day); setInbox(false) }}>{label(day, { weekday: 'short' })}<strong>{day.getDate()}</strong></button>)}
          </div>
          <div className={s.hours} style={{ gridTemplateRows: 'repeat(' + (until - from + 1) + ', minmax(40px,auto))' }}>
            {Array.from({ length: until - from + 1 }, (_, i) => from + i).map(hour => <div key={hour} className={s.hour}>
              <small>{hour}:00</small>
              {days.map(day => {
                const dayKey = stamp(day)
                const entries = byDay.get(dayKey)?.filter(entry => entry.time.getHours() === hour) ?? []
                return <div key={dayKey} data-selected={dayKey === dateKey}>
                  {entries.map(({ row, time }) => <button key={row.id} className={s.block} data-kind={kind(row)} data-done={!!row.body.done}
                    onClick={() => { setDate(day); edit(row) }}>{clock(time)}<br />{String(row.body.text)}</button>)}
                  {!entries.length && <button className={s.slot} aria-label={stamp(day) + ' ' + hour + ':00'} tabIndex={-1}
                    onClick={() => { setDate(day); create(day, hour) }}><Plus size={12} /></button>}
                </div>
              })}
            </div>)}
          </div>
        </div>
      </div>}
      {(month || !calendar || studio) && <div className={pane.dayDetails}>
        {calendar && <strong>{label(date, { month: 'short', day: 'numeric', weekday: 'short' })}</strong>}
        <div className={s.agenda}>
          {selected.map(({ row, time }) => <div className={pane.agendaRow} key={row.id} data-kind={kind(row)} data-done={!!row.body.done}>
            <button disabled={action.busy} aria-pressed={!!row.body.done} aria-label={zh ? '完成日程' : 'Complete event'}
              onClick={() => save({ ...row.body, done: !row.body.done }, row)}>{row.body.done ? <Check /> : <Circle />}</button>
            <button onClick={() => edit(row)}><time className={pane.eventTime}>{clock(time)}</time><strong>{String(row.body.text)}</strong><Pencil /></button>
          </div>)}
          {list.isSuccess && !selected.length && <button onClick={() => create(date)}><Plus />{zh ? '当天暂无日程，添加第一项' : 'Nothing scheduled. Add an event'}</button>}
        </div>
      </div>}
    </div>
    {editing && <Schedule item={editing} close={() => edit(undefined)} />}
  </div>
}
