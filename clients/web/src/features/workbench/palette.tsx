import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import {
  Activity, ArrowDown, ArrowUp, ArrowUpRight, BookOpen, Bot, ChartNoAxesColumn, CornerDownLeft,
  File, FileText, FlaskConical, Folder, History, Inbox, Laptop, LayoutGrid, MessageCircle, MessageSquarePlus,
  Search, Settings2, Table2, User, UserPlus, X,
} from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { commandsEn, commandsZh } from '../../i18n/commands'
import { useViewer } from '../auth/viewer'
import { botsQuery, projectOptions } from './queries'
import { local, nextIndex, parse, prefixes } from './commands'
import type { Command, Hit } from './commands'
import styles from './palette.module.css'

const icons = {
  workspace: LayoutGrid, library: Folder, documents: FileText, records: Table2, tasks: Activity, inbox: Inbox, actions: History, templates: Table2,
  devices: Laptop, usage: ChartNoAxesColumn, experiments: FlaskConical, settings: Settings2,
  newConversation: MessageSquarePlus, newBot: UserPlus, file: File, record: Table2,
  memory: BookOpen, task: Activity, bot: Bot, user: User, message: MessageCircle,
}

type Result = { command: Command } | { hit: Hit }
type Props = { close: () => void; newChat: () => void; memory: boolean }

function RecordPreview({ hit, back }: { hit: Hit; back: () => void }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const record = useQuery({
    queryKey: ['palette-record', user, hit.scope_id, hit.id],
    gcTime: 0, retry: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/records/{record_id}', {
      params: { path: { record_id: hit.id } }, signal,
    })),
  })
  const row = record.data
  const visible = record.isFetchedAfterMount && record.isSuccess && row?.id === hit.id && row.scope_id === hit.scope_id
  return <section className={styles.preview}>
    <button onClick={back}>{t('commands.back')}</button>
    {visible ? <>
      <h2 dir="auto">{row.title}</h2>
      <small>{t('commands.readOnly')}{row.trust === 'untrusted' && ' · ' + t('panels.untrusted')}</small>
      <dl>{Object.entries(row.body).map(([key, value]) => <div key={key}>
        <dt>{key}</dt>
        <dd dir="auto">{typeof value === 'string' ? value : JSON.stringify(value, null, 2)}</dd>
      </div>)}</dl>
    </> : <p role="status">{t(record.isFetching ? 'commands.searching' : 'commands.missing')}</p>}
  </section>
}

export default function Palette({ close, newChat, memory }: Props) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const navigate = useNavigate()
  const client = useQueryClient()
  const [value, setValue] = useState('')
  const [index, select] = useState(0)
  const [settled, settle] = useState('')
  const [selected, show] = useState<Hit>()
  const [copied, markCopied] = useState(false)
  const field = useRef<HTMLInputElement>(null)
  const list = useId()
  const { prefix, text, kinds: scoped, remote } = parse(value)
  const kinds: Hit['kind'][] | undefined = scoped ?? (memory ? undefined : ['record', 'message', 'file', 'task', 'bot', 'user'])
  const names = (i18n.language.startsWith('zh') ? commandsZh : commandsEn).name
  const pending = remote && value !== settled
  useEffect(() => {
    if (!remote) return
    const timer = window.setTimeout(() => settle(value), 160)
    return () => window.clearTimeout(timer)
  }, [value, remote])
  const search = useQuery({
    queryKey: ['palette', profile.user_id, prefix, text, memory],
    enabled: remote && !pending, gcTime: 0, retry: false, refetchOnWindowFocus: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/search', {
      signal, params: { query: { q: text, kinds, limit: 24 } },
    })),
  })
  const shortcuts = local(value, names, memory)
  const data = remote && !pending && !search.isError ? search.data : undefined
  const hits = (data?.items ?? []).filter((item) => memory || item.kind !== 'memory')
  const results: Result[] = [...shortcuts.map((command) => ({ command })), ...hits.map((hit) => ({ hit }))]
  const current = Math.min(index, Math.max(0, results.length - 1))
  const busy = pending || (remote && search.isFetching)
  const option = list + '-' + current
  useEffect(() => { document.getElementById(option)?.scrollIntoView({ block: 'nearest' }) }, [option])
  function update(input: string) {
    setValue(input); select(0); show(undefined); markCopied(false)
    if (input !== settled) settle('')
  }

  function go(result: Result | undefined) {
    if (!result) return
    if ('command' in result) {
      close()
      switch (result.command) {
        case 'newConversation': newChat(); break
        case 'newBot': void navigate({ to: '/bots/new' }); break
        case 'documents':
        case 'records': void navigate({ to: '/p/$panel', params: { panel: result.command } }); break
        case 'settings': void navigate({ to: '/settings/security' }); break
        case 'workspace': void navigate({ to: '/workspace' }); break
        case 'library': void navigate({ to: '/library' }); break
        case 'devices': void navigate({ to: '/devices' }); break
        case 'memory': void navigate({ to: '/memory' }); break
        case 'usage': void navigate({ to: '/usage' }); break
        case 'experiments': void navigate({ to: '/experiments' }); break
        case 'inbox': void navigate({ to: '/inbox' }); break
        case 'templates': void navigate({ to: '/templates' }); break
        case 'actions': void navigate({ to: '/actions' }); break
        case 'tasks': void navigate({ to: '/tasks' }); break
      }
      return
    }
    const { hit } = result
    const focus = hit.id
    const scope = hit.scope_id === 'user:' + profile.user_id ? undefined : hit.scope_id
    // A readable record need not belong to a mountable personal workspace.
    // Reauthorize such hits by ID and never grant them editing capabilities.
    if (hit.kind === 'user' || (hit.kind === 'record' && scope &&
      !client.getQueryData(projectOptions(profile.user_id).queryKey)?.some((project) => project.id === scope) &&
      !client.getQueryData(botsQuery(profile.user_id).queryKey)?.some((bot) => bot.scope_id === scope))) {
      show(hit)
      return
    }
    close()
    switch (hit.kind) {
      case 'bot': void navigate({ to: '/bots/$botId/settings', params: { botId: focus } }); break
      case 'task': void navigate({ to: '/tasks', search: { focus } }); break
      case 'file': void navigate({ to: '/library', search: { scope, focus } }); break
      case 'record': void navigate({ to: '/p/$panel', params: {
        panel: (hit.record_type === 'note' ? 'documents:' : 'records:') + focus,
      }, search: { scope } }); break
      case 'memory': void navigate({ to: '/memory', search: { focus } }); break
      case 'message':
        if (hit.conversation_id) void navigate({ to: '/c/$conversationId', params: { conversationId: hit.conversation_id }, search: { focus } })
        break
    }
  }

  function back() {
    show(undefined); markCopied(false); field.current?.focus()
  }

  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || selected) return
    if (['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) {
      event.preventDefault()
      select(nextIndex(current, results.length, event.key))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      go(results[current])
    }
  }

  return <Dialog.Root open onOpenChange={(open) => { if (!open) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={styles.overlay} />
      <Dialog.Content className={styles.modal} onOpenAutoFocus={(event) => { event.preventDefault(); field.current?.focus() }}>
        <Dialog.Title className={styles.sr}>{t('commands.title')}</Dialog.Title>
        <Dialog.Description className={styles.sr}>{t('commands.hint')}</Dialog.Description>
        <div className={styles.input}>
          <Search size={21} />
          <input ref={field} aria-label={t('commands.title')} role="combobox" autoComplete="off"
            aria-expanded={!selected} aria-controls={selected ? undefined : list} aria-autocomplete="list"
            aria-activedescendant={!selected && results.length ? option : undefined}
            placeholder={t('commands.placeholder')} maxLength={500} value={value}
            onChange={(event) => update(event.target.value)} onKeyDown={onKey} />
          <Dialog.Close aria-label={t('commands.close')}><X size={18} /></Dialog.Close>
        </div>
        <div className={styles.filters} role="group" aria-label={t('commands.shortcuts')}>
          {prefixes.map((key) => <button key={key} aria-pressed={key === prefix}
            onClick={() => { update((key === prefix ? '' : key) + text); field.current?.focus() }}>
            <kbd>{key}</kbd>{t('commands.prefix.' + key)}
          </button>)}
        </div>
        {selected?.kind === 'record' ? <RecordPreview key={selected.id} hit={selected} back={back} /> :
          selected ? <div className={styles.person}>
          <User size={30} /><strong>@{selected.title}</strong>
          <span>{t(selected.id === profile.user_id ? 'commands.self' : 'commands.member')}</span>
          <button onClick={back}>{t('commands.back')}</button>
          {navigator.clipboard && <button onClick={() => {
            void navigator.clipboard.writeText(selected.title).then(() => markCopied(true)).catch(() => markCopied(false))
          }}>{t(copied ? 'commands.copied' : 'commands.copy')}</button>}
        </div> : <>
          <div className={styles.list} id={list} role="listbox" aria-label={t('commands.results')} aria-busy={busy}>
            {results.map((result, i) => {
              const hit = 'hit' in result ? result.hit : undefined
              const Icon = 'hit' in result ? icons[result.hit.kind] : icons[result.command]
              const title = 'hit' in result ? result.hit.title : names[result.command]
              const detail = hit?.path ?? (hit?.snippet === title ? undefined : hit?.snippet)
              return <div id={list + '-' + i} role="option" aria-selected={i === current} className={styles.row}
                key={'hit' in result ? result.hit.kind + result.hit.id : result.command}
                onPointerMove={() => select(i)} onClick={() => go(result)}>
                <span className={styles.icon}><Icon size={17} /></span>
                <span className={styles.caption}><strong dir="auto">{title || detail}</strong>
                  {title && detail && <small dir="auto">{detail}</small>}</span>
                <span className={styles.kind}>{hit ? t('commands.kind.' + hit.kind) : <ArrowUpRight size={15} />}
                  {hit?.trust === 'untrusted' && <small>{t('panels.untrusted')}</small>}</span>
              </div>
            })}
          </div>
          <div role="status" className={styles.notice}>
            {busy ? t('commands.searching') : remote && search.isError ? t('commands.unavailable')
              : data?.partial ? t('commands.partial', { kinds: data.timed_out?.map((kind) => t('commands.kind.' + kind)).join(', ') })
              : !results.length ? t(text ? 'commands.noMatch' : 'commands.prompt') : ''}
          </div>
        </>}
        <footer className={styles.footer}><ArrowUp size={13} /><ArrowDown size={13} />{t('commands.move')}
          <CornerDownLeft size={14} />{t('commands.enter')}<kbd>Esc</kbd>{t('commands.close')}</footer>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
