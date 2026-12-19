import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, Input } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { icons, useRefresh } from './triggers'
import type { Schema } from './triggers'
import styles from './panels.module.css'

type Kind = Schema['TriggerKind']
const field = (form: FormData, name: string) => String(form.get(name) ?? '').trim()

function configuration(form: FormData, kind: Kind) {
  if (kind === 'webhook' || kind === 'manual') return undefined
  const spec: Partial<Schema['TriggerSpec']> = {}
  if (kind === 'schedule' || kind === 'absence') {
    const catchUp = field(form, 'catch_up')
    spec.cron = field(form, 'cron')
    spec.timezone = field(form, 'timezone')
    spec.catch_up = catchUp === 'none' || catchUp === 'all' ? catchUp : 'last'
  }
  if (kind === 'event' || kind === 'absence') {
    spec.event_type = field(form, 'event_type')
    spec.condition = field(form, 'condition')
  }
  if (kind === 'absence') spec.window_seconds = Number(field(form, 'window_seconds'))
  // The generated schema marks defaults as required. The server rejects fields from other kinds.
  return spec as Schema['TriggerSpec']
}

export function Editor({ bot, initial, preset, close }: { bot: string; preset?: Kind; initial?: Schema['TriggerReply']; close: () => void }) {
  const { t } = useTranslation()
  const state = useAction()
  const verify = useStepUp()
  const refresh = useRefresh()
  const [original] = useState(initial)
  const [kind, choose] = useState<Kind>(original?.kind ?? preset ?? 'schedule')
  const [hook, reveal] = useState<string>()
  const key = useRef<string | undefined>(undefined)
  const spec = original?.spec ?? {}
  const task = original?.task_template
  const changed = initial?.version !== original?.version
  const zone = original ? 'UTC' : Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const name = field(form, 'name')
    const task_template = { title: field(form, 'title'), description: String(form.get('description')), priority: Number(field(form, 'priority')) }
    const options = configuration(form, kind)
    void state.action(async () => {
      if (original) {
        const body: Schema['TriggerChanges'] = { version: original.version }
        if (name !== original.name) body.name = name
        if (task?.title !== task_template.title || task.description !== task_template.description || task.priority !== task_template.priority) {
          body.task_template = task_template
        }
        const defaults = { timezone: 'UTC', catch_up: 'last', condition: 'true', ...spec }
        if (options && Object.entries(options).some(([k, v]) => Reflect.get(defaults, k) !== v)) body.spec = options
        if (Object.keys(body).length > 1) {
          try {
            await verify(async headers => responseData(await api.PATCH('/v1/triggers/{trigger_id}', {
              params: { path: { trigger_id: original.id } }, body, headers,
            })))
          } finally { refresh() }
        }
      } else {
        key.current ??= uuidv7()
        const created = await verify(async headers => responseData(await api.POST('/v1/triggers', {
          headers, body: { bot_id: bot, kind, name, spec: options, task_template, enabled: form.has('enabled') },
        })), false, key.current)
        refresh()
        if (kind === 'webhook') {
          reveal(created.webhook_secret ? '/v1/hooks/' + created.id + '/' + created.webhook_secret : '')
          return
        }
      }
      close()
    })
  }

  if (hook !== undefined) return <section className={shared.section}>
    <h2>{t('auto.webhook')}</h2>
    <p>{t(hook ? 'auto.once' : 'auto.lost')}</p>
    {hook && <code dir="ltr" className={styles.secret}>{window.location.origin + hook}</code>}
    <button className={shared.button} onClick={close}>{t('auto.close')}</button>
  </section>

  return <form className={shared.form} onSubmit={save} onChange={() => { key.current = undefined }}>
    <fieldset className={styles.editor} disabled={state.busy}>
      <legend>{t(original ? 'auto.edit' : 'auto.create')}</legend>
      <Input label={t('auto.name')} name="name" defaultValue={original?.name} required maxLength={120} />
      <label>{t('auto.type')}
        <select disabled={!!original} value={kind} onChange={e => choose(e.target.value as Kind)}>
          {Object.keys(icons).map(k => <option value={k} key={k}>{t('auto.kind.' + k)}</option>)}
        </select>
      </label>
      {(kind === 'schedule' || kind === 'absence') && <>
        <Input label={t('auto.cron')} name="cron" defaultValue={String(spec.cron ?? '0 9 * * *')} maxLength={128} required />
        <Input label={t('auto.zone')} name="timezone" defaultValue={String(spec.timezone ?? zone)} required maxLength={96} />
        <label>{t('auto.catchUp')}
          <select name="catch_up" defaultValue={String(spec.catch_up ?? 'last')}>
            {['none', 'last', 'all'].map(k => <option value={k} key={k}>{t('auto.catch.' + k)}</option>)}
          </select>
        </label>
      </>}
      {(kind === 'event' || kind === 'absence') && <>
        <Input label={t('auto.event')} name="event_type" placeholder="run.ended" defaultValue={String(spec.event_type ?? '')} required maxLength={96} />
        <Input label={t('auto.condition')} name="condition" defaultValue={String(spec.condition ?? 'true')} maxLength={512} required />
      </>}
      {kind === 'absence' && <Input label={t('auto.window')} name="window_seconds" type="number" required min={1} max={2678400}
        defaultValue={Number(spec.window_seconds ?? 86400)} />}
      <Input label={t('auto.task')} name="title" defaultValue={task?.title} maxLength={200} required />
      <label className={styles.wide}>{t('auto.description')}
        <textarea name="description" rows={3} defaultValue={task?.description} maxLength={8000} />
      </label>
      <Input label={t('auto.priority')} name="priority" type="number" min={-100} max={100} defaultValue={task?.priority ?? 0} required />
      {!original && <label className={shared.checkbox}><input name="enabled" type="checkbox" defaultChecked />{t('auto.start')}</label>}
      {changed && <p role="alert" className={styles.wide}>{t('auto.changed')}</p>}
      <div className={shared.actions}>
        <button className={shared.primary} disabled={changed}>{t('m2.save')}</button>
        <button className={shared.button} type="button" onClick={close}>{t('inbox.cancel')}</button>
      </div>
    </fieldset>
    <ActionError error={state.error} />
  </form>
}
