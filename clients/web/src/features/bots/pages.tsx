import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, getRouteApi, useNavigate } from '@tanstack/react-router'
import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { botsQuery, m2Key } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import work from '../workbench/workbench.module.css'

const settingsRoute = getRouteApi('/workspace/m2/bots/$botId/settings')

export function CreateBotPage() {
  const { t } = useTranslation()
  return <div className={work.page}><Section title={t('m2.newBot')}><CreateBotForm /></Section></div>
}

export function CreateBotForm({ onCreated, project }: { onCreated?: (bot: Bot) => void; project?: string }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const navigate = useNavigate()
  const query = useQueryClient()
  const create = useAction()
  const attempt = useRef<{ payload: string; key: string } | null>(null)
  const [selected, setSelected] = useState('')
  const [name, setName] = useState('')
  const [fallback] = useState(() => 'bot-' + uuidv7().slice(-8))
  const [slug, setSlug] = useState<string | null>(null)
  const templates = useQuery(queryOptions({
    queryKey: [...m2Key(profile.user_id), 'templates'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/role-templates', { signal })),
  }))
  const template = templates.data?.find((role) => role.id === selected)
  const suggestedSlug = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
    .slice(0, 32).replace(/-$/, '') || (name.trim() ? fallback : '')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const body = {
      name: name.trim(), slug: slug ?? suggestedSlug, template: selected,
      ...(project ? { projects: [project] } : {}),
      instructions: String(form.get('instructions') ?? '').trim(),
      style: '',
    }
    if (!body.name || !body.slug || !body.template) return
    void create.action(async () => {
      const payload = JSON.stringify(body)
      if (attempt.current?.payload !== payload) attempt.current = { payload, key: uuidv7() }
      const bot = responseData(await api.POST('/v1/bots', {
        body, headers: { 'Idempotency-Key': attempt.current.key },
      }))
      void query.invalidateQueries({ queryKey: botsQuery(profile.user_id).queryKey })
      if (onCreated) {
        query.setQueryData(botsQuery(profile.user_id).queryKey, old => [bot, ...(old ?? []).filter(b => b.id !== bot.id)])
        onCreated(bot)
        return
      }
      await navigate({ to: '/bots/$botId/settings', params: { botId: bot.id } })
    })
  }

  return <>
      <QueryStatus {...templates} />
      <form onSubmit={submit} className={shared.form}>
        <label className={shared.field}>{t('m2.botSettings.role')}
          <select required value={selected} onChange={(event) => setSelected(event.target.value)}>
            <option value="" disabled>{t('m2.botSettings.chooseRole')}</option>
            {templates.data?.map((role) => <option key={role.role} value={role.id}>{role.name}</option>)}
          </select>
        </label>
        {template?.instructions && <p className={shared.meta}>{template.instructions}</p>}
        <Input label={t('m2.name')} value={name} maxLength={80} required
          onChange={(event) => setName(event.target.value)} />
        <Input label={t('m2.botSettings.slug')} value={slug ?? suggestedSlug} placeholder="research-bot"
          required maxLength={32} pattern="[a-z0-9](?:[a-z0-9\-]{0,30}[a-z0-9])?"
          onChange={(event) => setSlug(event.target.value)} />
        <label className={shared.field}>{t('m2.botSettings.instructions')}<textarea name="instructions" rows={4} maxLength={20_000} /></label>
        <ActionError error={create.error} />
        <div className={shared.actions}>
          <button className={shared.primary} disabled={create.busy || templates.isPending}>{t('m2.create')}</button>
          {!onCreated && <Link to="/">{t('m2.cancel')}</Link>}
        </div>
      </form>
  </>
}

export function BotForm({ bot, onSaved }: { bot: Bot; onSaved?: (bot: Bot) => void }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { openNew } = useWorkbench()
  const query = useQueryClient()
  const save = useAction()
  const [name, setName] = useState(bot.name)
  const [instructions, setInstructions] = useState(bot.instructions)
  const [color, setColor] = useState(bot.avatar_color)
  const [limit, setLimit] = useState(String(bot.max_concurrent_runs))
  const path = { bot_id: bot.id }

  function commit(updated: Bot) {
    query.setQueryData([...m2Key(profile.user_id), 'bot', bot.id], updated)
    query.setQueryData(botsQuery(profile.user_id).queryKey, old => old?.map(b => b.id === updated.id ? updated : b))
    void query.invalidateQueries({ queryKey: botsQuery(profile.user_id).queryKey })
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const maxRuns = Number(limit)
    if (!name.trim() || !Number.isInteger(maxRuns) || maxRuns < 1 || maxRuns > 10) return
    void save.action(async () => {
      const updated = responseData(await api.PATCH('/v1/bots/{bot_id}', {
        params: { path },
        body: { version: bot.version, name: name.trim(), instructions, avatar_color: color, max_concurrent_runs: maxRuns },
      }))
      commit(updated)
      setName(updated.name)
      setInstructions(updated.instructions)
      setColor(updated.avatar_color)
      setLimit(String(updated.max_concurrent_runs))
      onSaved?.(updated)
    })
  }

  const content = <>
    {!onSaved && <div className={work.buttonRow}>
      <BotAvatar bot={bot} large />
      <strong>{bot.name}</strong>
      <span className={work.meta}>{bot.role} · {t(`m2.botSettings.${bot.status}`)}</span>
    </div>}
    <form onSubmit={submit} className={shared.form}>
      <Input label={t('m2.name')} value={name} maxLength={80} required onChange={(event) => setName(event.target.value)} />
      <Input label={t('m2.botSettings.color')} type="color" value={color} onChange={(event) => setColor(event.target.value)} />
      <Input label={t('m2.botSettings.maxRuns')} type="number" min={1} max={10} value={limit} required
        onChange={(event) => setLimit(event.target.value)} />
      <label className={shared.field}>{t('m2.botSettings.instructions')}
        <textarea value={instructions} rows={5} maxLength={20_000} onChange={(event) => setInstructions(event.target.value)} />
      </label>
      <ActionError error={save.error} />
      <div className={shared.actions}>
        <button className={shared.primary} disabled={save.busy}>{t('m2.save')}</button>
        {bot.status !== 'degraded' && <button type="button" className={shared.button} disabled={save.busy} onClick={() => {
          void save.action(async () => {
            const endpoint = bot.status === 'paused' ? '/v1/bots/{bot_id}/resume' : '/v1/bots/{bot_id}/pause'
            commit(responseData(await api.POST(endpoint, { params: { path } })))
          })
        }}>{t(bot.status === 'paused' ? 'm2.botSettings.resume' : 'm2.botSettings.pause')}</button>}
        {!onSaved && <button type="button" className={shared.button} onClick={() => openNew(bot.id)}>{t('m2.newConversation')}</button>}
      </div>
    </form>
  </>
  return onSaved ? content : <Section title={t('m2.botSettings.edit')}>{content}</Section>
}

export function BotSettingsPage() {
  const { botId } = settingsRoute.useParams()
  const { profile } = useViewer()
  const result = useQuery(queryOptions({
    queryKey: [...m2Key(profile.user_id), 'bot', botId],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/bots/{bot_id}', {
      signal, params: { path: { bot_id: botId } },
    })),
  }))
  return <div className={work.page}>
    <QueryStatus {...result} />
    {result.data && <BotForm key={botId} bot={result.data} />}
  </div>
}
