import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import type { Provider } from '../providers/queries'
import { m2Key } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import work from '../workbench/workbench.module.css'
import { cardsKey, decimal, useUsageZone } from './cards'
import styles from './usage.module.css'

type Limit = components['schemas']['LimitReply']
type Body = components['schemas']['LimitBody']
type Target = keyof components['schemas']['Target']
const periods = ['day', 'week', 'month', 'task'] as const satisfies Body['period'][]
const actions = ['warn', 'ask', 'pause', 'switch'] as const satisfies Body['action'][]
const units = ['usd', 'cny', 'tokens', 'requests'] as const satisfies Body['unit'][]
const targets = ['account', 'bot', 'project', 'model'] as const satisfies Target[]
const limitsQuery = (user: string, zone: string) => queryOptions({
  queryKey: [...m2Key(user), 'usage-limits', zone],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/usage/limits', {
    params: { query: { tz: zone } }, signal,
  })),
})

interface LimitOptions {
  accounts: Provider[]
  bots: Bot[]
}

function LimitForm({ limit, accounts, bots, onClose }: LimitOptions & { limit?: Limit; onClose: () => void }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const zone = useUsageZone()
  const save = useAction()
  const [target, setTarget] = useState<Target | ''>(targets.find((key) => limit?.target[key] !== undefined) ?? '')
  const [value, setValue] = useState(target ? limit?.target[target] ?? '' : '')
  const [unit, setUnit] = useState<Body['unit']>(limit?.unit ?? 'usd')
  const [action, setAction] = useState<Body['action']>(limit?.action ?? 'warn')
  const options = target === 'account' ? accounts.map(({ id, label }) => ({ id, label })) : bots.map(({ id, name }) => ({ id, label: name }))

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const body: Body = {
      label: String(data.get('label')).trim(),
      amount: String(data.get('amount')),
      unit, action, period: data.get('period') as Body['period'],
      target: target ? { [target]: value.trim() } : {},
      switch_profile: action === 'switch' ? String(data.get('profile')).trim() : null,
    }
    void save.action(async () => {
      if (limit) {
        responseData(await api.PUT('/v1/usage/limits/{limit_id}', {
          params: { path: { limit_id: limit.id } }, body: { ...body, version: limit.version },
        }))
      } else {
        responseData(await api.POST('/v1/usage/limits', { body }))
      }
      await Promise.all([
        query.invalidateQueries({ queryKey: limitsQuery(profile.user_id, zone).queryKey }),
        query.invalidateQueries({ queryKey: cardsKey(profile.user_id, zone) }),
      ])
      onClose()
    })
  }

  return <form className={shared.form} onSubmit={submit}>
    <Input label={t('m2.name')} name="label" defaultValue={limit?.label} required maxLength={80} />
    <div className={shared.fieldRow}>
      <Input label={t('m2.meter.amount')} name="amount" defaultValue={limit?.amount}
        type="number" min="0.000001" step="0.000001" required />
      <label className={shared.field}>{t('m2.meter.unit')}<select value={unit} onChange={(event) => setUnit(event.target.value as Body['unit'])}>
        {units.map((entry) => <option key={entry} value={entry}>{entry === 'usd' || entry === 'cny' ? entry.toUpperCase() : t(`m2.meter.${entry}`)}</option>)}
      </select></label>
      <label className={shared.field}>{t('m2.meter.limitPeriod')}<select name="period" defaultValue={limit?.period ?? 'day'}>
        {periods.map((entry) => <option key={entry} value={entry}>{t(`m2.meter.periods.${entry}`)}</option>)}
      </select></label>
    </div>
    <div className={shared.fieldRow}>
      <label className={shared.field}>{t('m2.meter.scope')}<select value={target}
        onChange={(event) => { setTarget(event.target.value as Target | ''); setValue('') }}>
        <option value="">{t('m2.meter.allUsage')}</option>
        {targets.map((entry) => <option key={entry} value={entry}>{t(`m2.meter.${entry}`)}</option>)}
      </select></label>
      {(target === 'account' || target === 'bot') && <label className={shared.field}>{t(`m2.meter.${target}`)}<select
        required value={value} onChange={(event) => setValue(event.target.value)}>
        <option value="">{t('m2.meter.selectScope')}</option>
        {value && !options.some((entry) => entry.id === value) && <option value={value}>{value}</option>}
        {options.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
      </select></label>}
      {(target === 'project' || target === 'model') && <Input label={t(`m2.meter.${target}`)} maxLength={256}
        value={value} required onChange={(event) => setValue(event.target.value)} />}
    </div>
    <div className={shared.fieldRow}>
      <label className={shared.field}>{t('m2.meter.onLimit')}<select value={action}
        onChange={(event) => setAction(event.target.value as Body['action'])}>
        {actions.map((entry) => <option key={entry} value={entry}>{t(`m2.meter.actions.${entry}`)}</option>)}
      </select></label>
      {action === 'switch' && <Input label={t('m2.provider.profile')} name="profile"
        pattern="[a-z][a-z0-9_\-]{0,63}" defaultValue={limit?.switch_profile ?? 'fast'} required />}
    </div>
    <ActionError error={save.error} />
    <div className={work.buttonRow}>
      <button className={shared.primary} disabled={save.busy}>{t('m2.save')}</button>
      <button className={shared.button} type="button" disabled={save.busy} onClick={onClose}>{t('m2.cancel')}</button>
    </div>
  </form>
}

export function UsageLimits({ accounts, bots }: LimitOptions) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const zone = useUsageZone()
  const limits = useQuery(limitsQuery(profile.user_id, zone))
  const remove = useAction()
  const [edit, setEdit] = useState<'new' | Limit | null>(null)
  const [confirm, setConfirm] = useState<string | null>(null)
  const labels = new Map([...accounts.map(({ id, label }) => [id, label] as const), ...bots.map(({ id, name }) => [id, name] as const)])

  function deleteLimit(id: string) {
    void remove.action(async () => {
      requireOk(await api.DELETE('/v1/usage/limits/{limit_id}', { params: { path: { limit_id: id } } }))
      await Promise.all([
        query.invalidateQueries({ queryKey: limitsQuery(profile.user_id, zone).queryKey }),
        query.invalidateQueries({ queryKey: cardsKey(profile.user_id, zone) }),
      ])
      setConfirm(null)
    })
  }

  return <Section title={t('m2.meter.limits')} actions={!edit &&
    <button type="button" className={shared.button} onClick={() => setEdit('new')}>{t('m2.meter.addLimit')}</button>}>
    <QueryStatus {...limits} />
    {!edit && limits.data?.length === 0 && <p className={work.meta}>{t('m2.meter.noLimits')}</p>}
    {edit && <LimitForm key={edit === 'new' ? edit : edit.id} limit={edit === 'new' ? undefined : edit}
      accounts={accounts} bots={bots} onClose={() => setEdit(null)} />}
    <ul className={styles.limits}>{limits.data?.map((limit) => {
      const scope = targets.find((key) => limit.target[key] !== undefined)
      const scopeId = (scope && limit.target[scope]) || ''
      const unit = limit.unit === 'usd' || limit.unit === 'cny' ? limit.unit.toUpperCase() : t(`m2.meter.${limit.unit}`)
      const amount = `${decimal(limit.amount, i18n.language)} ${unit}`
      return <li key={limit.id} className={styles.limit} data-state={limit.state ?? undefined}>
        <div className={styles.line}><strong>{limit.label}</strong>
          <span>{limit.spent === null ? amount : `${decimal(limit.spent, i18n.language)} / ${amount}`}</span></div>
        <p className={work.meta}>
          {scope ? `${t(`m2.meter.${scope}`)} · ${labels.get(scopeId) ?? scopeId}` : t('m2.meter.allUsage')}
          {' · '}{t(`m2.meter.periods.${limit.period}`)}{' · '}{t(`m2.meter.actions.${limit.action}`)}
          {limit.state && <> · {t(`m2.meter.states.${limit.state}`)}</>}
        </p>
        <div className={work.buttonRow}>
          <button className={shared.button} type="button" onClick={() => setEdit(limit)} disabled={edit !== null}>{t('m2.edit')}</button>
          {confirm === limit.id ? <>
            <span>{t('m2.meter.confirmRemoveLimit')}</span>
            <button className={shared.button} type="button" onClick={() => deleteLimit(limit.id)} disabled={remove.busy}>{t('m2.task.confirmAction')}</button>
            <button className={shared.button} type="button" onClick={() => setConfirm(null)} disabled={remove.busy}>{t('m2.cancel')}</button>
          </> : <button className={shared.button} type="button" onClick={() => { remove.setError(null); setConfirm(limit.id) }}
            disabled={remove.busy || edit !== null}>{t('m2.meter.removeLimit')}</button>}
        </div>
        {confirm === limit.id && <ActionError error={remove.error} />}
      </li>
    })}</ul>
  </Section>
}
