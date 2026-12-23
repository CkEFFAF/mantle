import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import work from '../workbench/workbench.module.css'
import { HostedFallback } from './hosted-fallback'
import { ProviderNavigation } from './navigation'
import { adapters, hostedFallbackQuery, modelsQuery, providerNames, providerQuery, routingQuery } from './queries'
import type { ChatAdapter, Model, Provider } from './queries'
import styles from './providers.module.css'

type Binding = components['schemas']['BindingBody-Input']
type Conditions = components['schemas']['BindingConditions-Input']
type BindingDraft = Binding & { key: string }
const profiles = ['chat', 'reasoning', 'fast', 'vision', 'long-context', 'summarize', 'distill', 'classify']
const capabilities = ['tools', 'json', 'vision', 'reasoning'] as const
const identity = (model: { account_id: string; model: string }) => `${model.account_id}|${model.model}`

function CatalogForm({ close }: { close: () => void }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const confirm = useStepUp()
  const save = useAction()
  const [adapter, setAdapter] = useState<ChatAdapter>(adapters[0])
  const [hosted, setHosted] = useState(false)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const model = String(form.get('model')).trim()
    const body = {
      tools: form.has('tools'), json: form.has('json'), vision: form.has('vision'), reasoning: form.has('reasoning'),
      ...(adapter === 'openai' ? { hosted_fallback: hosted ? {
        context_tokens: Number(form.get('context_tokens')),
        input_usd: String(form.get('input_usd')),
        output_usd: String(form.get('output_usd')),
      } : null } : {}),
    }
    void save.action(async () => {
      await confirm(async (headers) => requireOk(await api.PUT('/admin/v1/models/{adapter}/{model}', {
        params: { path: { adapter, model } }, headers, body,
      })))
      await query.invalidateQueries({ queryKey: modelsQuery(profile.user_id).queryKey })
      await query.invalidateQueries({ queryKey: hostedFallbackQuery(profile.user_id).queryKey })
      close()
    })
  }

  return <form className={shared.form} onSubmit={submit}>
    <label className={shared.field}>{t('m2.provider.adapter')}<select name="adapter" value={adapter}
      onChange={(event) => setAdapter(event.target.value as ChatAdapter)} required>
      {adapters.map((adapter) => <option key={adapter} value={adapter}>{providerNames[adapter]}</option>)}
    </select></label>
    <Input label={t('m2.provider.modelId')} name="model" maxLength={128} required pattern="[A-Za-z0-9_.:@\/\-]+" />
    <fieldset className={styles.binding}>
      <legend>{t('m2.provider.capabilities')}</legend>
      <div className={work.buttonRow}>{capabilities.map((capability) => <label className={shared.checkbox} key={capability}>
        <input type="checkbox" name={capability} />{t('m2.provider.flags.' + capability)}
      </label>)}</div>
    </fieldset>
    {adapter === 'openai' && <fieldset className={styles.binding}>
      <legend>{t('m2.provider.hostedPricing')}</legend>
      <label className={shared.checkbox}>
        <input type="checkbox" checked={hosted} onChange={(event) => setHosted(event.target.checked)} />
        {t('m2.provider.hostedCertified')}
      </label>
      {!hosted && <p className={shared.meta}>{t('m2.provider.hostedUncertifyHint')}</p>}
      {hosted && <>
        <p className={shared.meta}>{t('m2.provider.hostedPricingHint')}</p>
        <div className={shared.fieldRow}>
          <Input name="context_tokens" label={t('m2.provider.hostedContext')} type="number" min={1} max={2_000_000} required />
          <Input name="input_usd" label={t('m2.provider.hostedInput')} type="number" min={0.000001} max={1000} step={0.000001} required />
          <Input name="output_usd" label={t('m2.provider.hostedOutput')} type="number" min={0.000001} max={1000} step={0.000001} required />
        </div>
      </>}
    </fieldset>}
    <ActionError error={save.error} />
    <div className={work.buttonRow}>
      <button className={shared.primary} disabled={save.busy}>{t('m2.save')}</button>
      <button type="button" className={shared.button} disabled={save.busy} onClick={close}>{t('m2.cancel')}</button>
    </div>
  </form>
}

function ModelRow({ model, account }: { model: Model; account?: Provider }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const state = useAction()
  function toggle() {
    void state.action(async () => {
      requireOk(await api.PATCH('/v1/models/{account_id}/{model}', {
        params: { path: { account_id: model.account_id, model: model.model } }, body: { enabled: !model.enabled },
      }))
      await query.invalidateQueries({ queryKey: modelsQuery(profile.user_id).queryKey })
      await query.invalidateQueries({ queryKey: hostedFallbackQuery(profile.user_id).queryKey })
    })
  }
  return <tr>
    <td><span className={styles.modelName}>{model.model}</span><ActionError error={state.error} /></td>
    <td>{account?.label ?? providerNames[model.adapter]}</td>
    <td>{capabilities.filter((name) => model.info[name] === true).map(name => t('m2.provider.flags.' + name)).join(' · ') || '—'}</td>
    <td><input type="checkbox" checked={model.enabled} disabled={state.busy} onChange={toggle}
      aria-label={`${t('m2.provider.enabled')} · ${model.model} · ${account?.label ?? providerNames[model.adapter]}`} /></td>
  </tr>
}

function RoutingProfiles({ models, accounts }: { models: Model[]; accounts: Provider[] }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const stored = useQuery(routingQuery(profile.user_id))
  const save = useAction()
  const [name, setName] = useState('chat')
  const [choice, setChoice] = useState('')
  const [drafts, setDrafts] = useState<Record<string, { version: number | null; bindings: BindingDraft[] }>>({})
  const current = stored.data?.find((row) => row.profile === name)
  const draft = drafts[name]
  const version = draft ? draft.version : current?.version ?? null
  const fallback = current?.bindings.map((binding, position) => ({ ...binding, key: `${identity(binding)}:${position}` })) ?? []
  const bindings = draft?.bindings ?? fallback
  const choices = [...new Set([...profiles, ...(stored.data?.map((row) => row.profile) ?? [])])]
  const byModel = new Map(models.map((model) => [identity(model), model]))
  const existing = new Set(bindings.map(identity))
  const enabled = models.filter((model) => model.enabled && !existing.has(identity(model)))
  const selected = enabled.find((model) => identity(model) === choice)

  function mutate(next: BindingDraft[]) {
    setDrafts((values) => ({ ...values, [name]: { version, bindings: next } }))
  }

  function discard() {
    setDrafts(({ [name]: removed, ...values }) => { void removed; return values })
  }

  function patch(key: string, change: Partial<Conditions>) {
    mutate(bindings.map((binding) => binding.key === key
      ? { ...binding, conditions: { avoid_peak: false, ...binding.conditions, ...change } }
      : binding))
  }

  function move(index: number, step: number) {
    const next = bindings.slice()
    const first = next[index]
    const second = next[index + step]
    if (!first || !second) return
    next[index] = second
    next[index + step] = first
    mutate(next)
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!bindings.length) return
    void save.action(async () => {
      const outgoing = bindings.map(({ account_id, model, conditions }) => ({ account_id, model, conditions }))
      responseData(await api.PUT('/v1/routing/{profile}', {
        params: { path: { profile: name } },
        body: { bindings: outgoing, version },
      }))
      await query.invalidateQueries({ queryKey: routingQuery(profile.user_id).queryKey })
      discard()
    })
  }

  function defaults() {
    void save.action(async () => {
      requireOk(await api.DELETE('/v1/routing/{profile}', { params: { path: { profile: name } } }))
      await query.invalidateQueries({ queryKey: routingQuery(profile.user_id).queryKey })
      discard()
    })
  }

  return <Section title={t('m2.provider.routing')} actions={
    <label className={shared.field + ' ' + styles.profile}>
      <select aria-label={t('m2.provider.profile')} value={name} disabled={save.busy}
        onChange={(event) => { setName(event.target.value); setChoice(''); save.setError(null) }}>
        {choices.map((value) => <option value={value} key={value}>{value}</option>)}
      </select>
    </label>
  }>
    <QueryStatus {...stored} />
    <form className={shared.form} onSubmit={submit}>
      {!bindings.length && <p className={work.meta}>{t('m2.provider.defaultRouting')}</p>}
      {bindings.map((binding, index) => {
        const model = byModel.get(identity(binding))
        const label = accounts.find((account) => account.id === binding.account_id)?.label ?? model?.adapter ?? binding.account_id
        const title = `${index + 1}. ${binding.model} · ${label}`
        return <fieldset key={binding.key} aria-label={title} className={styles.route} disabled={save.busy}>
          <div className={styles.routeHead}>
            <strong>{index + 1}. {binding.model} <span>{label}</span></strong>
            <div className={styles.order}>
              <button type="button" disabled={index === 0} title={t('m2.provider.moveUp')}
                aria-label={t('m2.provider.moveUp')} onClick={() => move(index, -1)}><ArrowUp size={15} /></button>
              <button type="button" disabled={index === bindings.length - 1} title={t('m2.provider.moveDown')}
                aria-label={t('m2.provider.moveDown')} onClick={() => move(index, 1)}><ArrowDown size={15} /></button>
              <button type="button" title={t('m2.provider.removeBinding')} aria-label={t('m2.provider.removeBinding')}
                onClick={() => mutate(bindings.filter((item) => item.key !== binding.key))}><Trash2 size={15} /></button>
            </div>
          </div>
          <div className={shared.fieldRow + ' ' + styles.conditions}>
            <Input label={t('m2.provider.maxCost')} type="number" min="0.000001" step="0.000001"
              value={binding.conditions?.max_cost_per_call ?? ''} onChange={(event) => patch(binding.key, { max_cost_per_call: event.target.value || null })} />
            <Input label={t('m2.provider.minQuota')} type="number" min={0} max={100} step="0.01"
              value={binding.conditions?.min_quota_headroom ?? ''} onChange={(event) => patch(binding.key, { min_quota_headroom: event.target.value || null })} />
            <label className={shared.checkbox}><input type="checkbox" checked={binding.conditions?.avoid_peak ?? false}
              onChange={(event) => patch(binding.key, { avoid_peak: event.target.checked })} />{t('m2.provider.avoidPeak')}</label>
          </div>
          <div className={styles.flags}>
            <span>{t('m2.provider.required')}</span>
            {capabilities.map((capability) => <label className={shared.checkbox} key={capability}>
              <input type="checkbox" checked={binding.conditions?.capabilities?.includes(capability) ?? false}
                onChange={(event) => patch(binding.key, {
                  capabilities: event.target.checked ? [...binding.conditions?.capabilities ?? [], capability]
                    : (binding.conditions?.capabilities ?? []).filter((item) => item !== capability),
                })} />{t('m2.provider.flags.' + capability)}
            </label>)}
          </div>
        </fieldset>
      })}
      <ActionError error={save.error} />
      <div className={styles.routeFooter}>
        {enabled.length > 0 && <div className={shared.fieldAction}>
          <select aria-label={t('m2.provider.selectModel')} value={selected ? choice : ''} disabled={save.busy}
            onChange={(event) => setChoice(event.target.value)}>
            <option value="">{t('m2.provider.selectModel')}</option>
            {enabled.map((model) => <option value={identity(model)} key={identity(model)}>
              {model.model} · {accounts.find((account) => account.id === model.account_id)?.label ?? model.adapter}
            </option>)}
          </select>
          <button type="button" className={shared.button} disabled={!selected || save.busy || bindings.length >= 32} onClick={() => {
            if (selected) mutate([...bindings, { account_id: selected.account_id, model: selected.model, key: choice }])
            setChoice('')
          }}><Plus size={14} />{t('m2.provider.addBinding')}</button>
        </div>}
        <div className={work.buttonRow}>
          {current && <button type="button" className={shared.button} disabled={save.busy}
            onClick={defaults}>{t('m2.provider.clearProfile')}</button>}
          {drafts[name] && <button type="button" className={shared.button} disabled={save.busy}
            onClick={discard}>{t('m2.cancel')}</button>}
          <button className={shared.primary} disabled={save.busy || !bindings.length || drafts[name] === undefined}>{t('m2.save')}</button>
        </div>
      </div>
    </form>
  </Section>
}

export function ModelsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const accounts = useQuery(providerQuery(profile.user_id))
  const models = useQuery(modelsQuery(profile.user_id))
  const [account, setAccount] = useState('')
  const [search, setSearch] = useState('')
  const [register, setRegister] = useState(false)
  const filtered = models.data?.filter((row) => (!account || row.account_id === account)
    && row.model.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))
  return <div className={work.page + ' ' + styles.services}>
    {!embedded && <ProviderNavigation />}
    <Section title={t('m2.provider.catalogue')} actions={profile.is_admin && !register &&
      <button type="button" className={shared.button} onClick={() => setRegister(true)}><Plus size={14} />{t('m2.provider.registerModel')}</button>
    }>
      <QueryStatus {...accounts} />
      <QueryStatus {...models} />
      {profile.is_admin && register && <CatalogForm close={() => setRegister(false)} />}
      <div className={shared.fieldRow}>
        <label className={shared.field}>{t('m2.providers')}<select value={account} onChange={(event) => setAccount(event.target.value)}>
          <option value="">{t('m2.provider.accounts')}</option>
          {accounts.data?.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
        </select></label>
        <Input label={t('m2.models')} type="search" value={search} onChange={(event) => setSearch(event.target.value)} />
      </div>
      {filtered?.length === 0 && <p className={work.meta}>{t(models.data?.length ? 'm2.provider.noModels' : 'm2.provider.none')}</p>}
      {Boolean(filtered?.length) && <div className={styles.tableWrap}><table className={styles.table}>
        <thead><tr><th>{t('m2.models')}</th><th>{t('m2.providers')}</th><th>{t('m2.provider.capabilities')}</th><th>{t('m2.provider.enabled')}</th></tr></thead>
        <tbody>{filtered?.map((row) => <ModelRow key={identity(row)} model={row}
          account={accounts.data?.find((entry) => entry.id === row.account_id)} />)}</tbody>
      </table></div>}
    </Section>
    {models.data && <RoutingProfiles models={models.data} accounts={accounts.data ?? []} />}
    <HostedFallback accounts={accounts.data ?? []} />
  </div>
}
