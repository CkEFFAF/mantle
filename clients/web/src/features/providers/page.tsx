import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { Fragment, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, formatTime } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { m2Key } from '../workbench/queries'
import work from '../workbench/workbench.module.css'
import { ProviderNavigation } from './navigation'
import { totalsQuery } from '../usage/page'
import { money } from '../usage/cards'
import { adapters, modelsQuery, providerNames, providerQuery, routingQuery } from './queries'
import type { Adapter, Provider } from './queries'
import styles from './providers.module.css'

function useProviderRefresh() {
  const { profile } = useViewer()
  const query = useQueryClient()
  return () => {
    for (const name of ['providers', 'models', 'usage-cards']) {
      void query.invalidateQueries({ queryKey: [...m2Key(profile.user_id), name] })
    }
  }
}

function ProviderForm({ account, close }: { account?: Provider; close: () => void }) {
  const { t } = useTranslation()
  const confirm = useStepUp()
  const refresh = useProviderRefresh()
  const job = useAction()
  const key = useRef<string | undefined>(undefined)
  const [adapter, setAdapter] = useState<Adapter>(account?.adapter ?? 'openai_compat')

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const label = String(form.get('label') ?? '').trim()
    const credential = String(form.get('credential') ?? '').trim()
    const baseUrl = String(form.get('baseUrl') ?? '').trim()
    if (!label || (!account && !credential)) return
    void job.action(async () => {
      key.current ??= uuidv7()
      await confirm(async (headers) => {
        if (account) {
          responseData(await api.PATCH('/v1/providers/{account_id}', {
            params: { path: { account_id: account.id } }, headers,
            body: { version: account.version, label, base_url: baseUrl || undefined, credential: credential || undefined },
          }))
        } else {
          responseData(await api.POST('/v1/providers', {
            headers, body: { adapter, label, credential, base_url: baseUrl || null, note: '' },
          }))
        }
      }, false, key.current)
      refresh()
      close()
    })
  }

  return <form onSubmit={save} onInput={() => { key.current = undefined }} className={shared.form}>
    {!account && <label className={shared.field}>{t('m2.provider.adapter')}
      <select value={adapter} onChange={(event) => {
        setAdapter(adapters.find((value) => value === event.target.value) ?? 'openai_compat')
      }}>
        {adapters.map((value) => <option key={value} value={value}>{providerNames[value]}</option>)}
      </select>
    </label>}
    <Input name="label" label={t('m2.provider.label')} defaultValue={account?.label} maxLength={80} required />
    <Input name="baseUrl" label={t('m2.provider.baseUrl')} type="url" defaultValue={account?.base_url ?? ''}
      required={adapter === 'openai_compat'} placeholder="https://api.example.com/v1" maxLength={2083} />
    <Input name="credential" label={t(account ? 'm2.provider.newCredential' : 'm2.provider.credential')}
      type="password" autoComplete="new-password" required={!account} minLength={8} maxLength={512} />
    <ActionError error={job.error} />
    <div className={shared.actions}>
      <button className={shared.primary} disabled={job.busy}>{t('m2.save')}</button>
      <button className={shared.button} type="button" disabled={job.busy} onClick={close}>{t('m2.cancel')}</button>
    </div>
  </form>
}

function ProviderRow({ account }: { account: Provider }) {
  const { t, i18n } = useTranslation()
  const confirm = useStepUp()
  const refresh = useProviderRefresh()
  const action = useAction()
  const [edit, setEdit] = useState(false)
  const [remove, setRemove] = useState(false)
  const [result, setResult] = useState<Awaited<ReturnType<typeof testAccount>> | null>(null)
  const path = { account_id: account.id }

  function testAccount() {
    return confirm(async (headers) => responseData(await api.POST('/v1/providers/{account_id}/test', {
      params: { path }, headers,
    })))
  }

  return <article className={styles.provider}>
    <div className={styles.providerHead}>
      <div><h3>{account.label}</h3><p>{providerNames[account.adapter]} · <code>{account.masked_hint}</code></p></div>
      <span className={styles.state} data-status={account.status}>{t(`m2.provider.${account.status}`)}</span>
    </div>
    {account.base_url && <p className={shared.meta}>{account.base_url}</p>}
    {account.last_checked_at && <p className={work.meta}>{t('m2.meter.updates', { time: formatTime(account.last_checked_at, i18n.language) })}</p>}
    {account.kind === 'user' && <div className={work.buttonRow + ' ' + styles.operations}>
      <button type="button" className={shared.button} disabled={action.busy} onClick={() => {
        void action.action(async () => { setResult(await testAccount()); refresh() })
      }}>{t('m2.provider.test')}</button>
      <button type="button" className={shared.button} disabled={action.busy} aria-expanded={edit}
        onClick={() => setEdit(!edit)}>{t('m2.provider.edit')}</button>
      <button type="button" className={shared.danger} disabled={action.busy} aria-expanded={remove}
        onClick={() => setRemove(!remove)}>{t('m2.provider.remove')}</button>
    </div>}
    {result && <div role="status" className={work.meta}>
      {t(result.status === 'ok' ? 'm2.provider.tested' : `m2.provider.${result.status}`)}
      {result.models.length > 0 && <ul className={styles.modelResult}>{result.models.map((model) => <li key={model}>{model}</li>)}</ul>}
    </div>}
    {remove && <div className={work.buttonRow}>
      <span>{t('m2.provider.confirmRemove')}</span>
      <button type="button" className={shared.danger} disabled={action.busy} onClick={() => {
        void action.action(async () => {
          await confirm(async (headers) => requireOk(await api.DELETE('/v1/providers/{account_id}', {
            params: { path }, headers,
          })))
          setRemove(false)
          refresh()
        })
      }}>{t('m2.task.confirmAction')}</button>
    </div>}
    <ActionError error={action.error} />
    {edit && <ProviderForm account={account} close={() => setEdit(false)} />}
  </article>
}

function Accounts({ accounts }: { accounts: Provider[] }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const models = useQuery(modelsQuery(user))
  const totals = useQuery(totalsQuery(user, 'provider', 30))
  const routes = useQuery(routingQuery(user))
  const [open, show] = useState<string>()
  return <>
    <div className={styles.accounts}>
      <table>
        <thead><tr>{(zh ? ['供应商', '状态', '已启用模型', '近 30 天费用', '操作']
          : ['Provider', 'Status', 'Enabled models', '30-day cost', 'Actions']).map(name => <th key={name}>{name}</th>)}</tr></thead>
        <tbody>{accounts.map(account => {
          const usage = totals.data?.items.find(row => row.key === account.id)
          const cost = Object.entries(usage?.cost ?? {}).map(([currency, amount]) => money(amount, currency, i18n.language))
          const expanded = open === account.id
          return <Fragment key={account.id}>
            <tr>
              <td><strong>{account.label}</strong>
                {account.label !== providerNames[account.adapter] && <small>{providerNames[account.adapter]}</small>}</td>
              <td><span className={styles.state} data-status={account.status}>{t('m2.provider.' + account.status)}</span></td>
              <td data-label={zh ? '已启用模型' : 'Enabled models'}>{models.data?.filter(row => row.enabled && row.account_id === account.id).length ?? '—'}</td>
              <td data-label={zh ? '近 30 天费用' : '30-day cost'}>{cost.join(' · ') || '—'}</td>
              <td><button className={shared.button} aria-expanded={expanded} onClick={() => show(expanded ? undefined : account.id)}>
                {expanded ? zh ? '收起' : 'Collapse' : zh ? '管理' : 'Manage'}</button></td>
            </tr>
            {expanded && <tr><td colSpan={5}><ProviderRow account={account} /></td></tr>}
          </Fragment>
        })}</tbody>
      </table>
    </div>
    <QueryStatus {...models} /><QueryStatus {...totals} />
    <h3 className={styles.preferred}>{zh ? '首选模型' : 'First choice by profile'}</h3>
    <QueryStatus {...routes} />
    {routes.data && <div className={styles.defaults}>
      {Object.entries(zh ? { chat: '聊天与 Bot', reasoning: '推理', fast: '快速响应', summarize: '摘要' }
        : { chat: 'Chat & bots', reasoning: 'Reasoning', fast: 'Fast', summarize: 'Summary' }).map(([name, label]) => {
        const route = routes.data.find(row => row.profile === name)?.bindings[0]
        const account = accounts.find(row => row.id === route?.account_id)
        return <div key={name}>{label}<strong>{route ? [route.model, account?.label].filter(Boolean).join(' · ')
          : zh ? '自动路由' : 'Automatic'}</strong></div>
      })}
    </div>}
  </>
}

export function ProvidersPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const accounts = useQuery(providerQuery(profile.user_id))
  const [add, setAdd] = useState(false)
  return <div className={work.page + ' ' + styles.services}>
    {!embedded && <ProviderNavigation />}
    <Section title={embedded ? (i18n.language.startsWith('zh') ? '已接入服务' : 'Connected services') : t('m2.providers')} actions={
        <button type="button" className={shared.primary} aria-expanded={add} onClick={() => setAdd(!add)}>
          <Plus size={15} /> {t('m2.provider.add')}
        </button>
    }>
      {add && <ProviderForm close={() => setAdd(false)} />}
      <QueryStatus {...accounts} />
      {accounts.data?.length === 0 && <p className={work.meta}>{t('m2.provider.empty')}</p>}
      {embedded && accounts.data?.length ? <Accounts accounts={accounts.data} />
        : <div className={styles.grid}>{accounts.data?.map((account) => <ProviderRow key={account.id} account={account} />)}</div>}
    </Section>
  </div>
}
