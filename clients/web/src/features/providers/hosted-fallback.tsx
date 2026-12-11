import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus, Section } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { hostedFallbackQuery } from './queries'
import type { Provider } from './queries'

type HostedBinding = components['schemas']['HostedBinding']

function targetKey(target: HostedBinding | null): string {
  return target === null ? '' : `${target.account_id}|${target.model}`
}

export function HostedFallback({ accounts }: { accounts: Provider[] }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const cache = useQueryClient()
  const options = hostedFallbackQuery(profile.user_id)
  const setting = useQuery(options)
  const save = useAction()
  const [draft, setDraft] = useState<{ value: string; version: number } | null>(null)
  if (setting.data?.available === false) return null

  const found = setting.data
  const current = targetKey(found?.selection ?? null)
  const value = draft?.value ?? current
  const selected = found?.candidates.find((item) => targetKey(item) === value)
  const stale = draft !== null && draft.version !== found?.version
  const currency = new Intl.NumberFormat(i18n.language, {
    style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 6,
  })
  const format = (micros: number) => currency.format(micros / 1_000_000)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (draft === null || stale || (value !== '' && !selected)) return
    void save.action(async () => {
      const reply = await api.PUT('/v1/routing/background/hosted-fallback', {
        body: { version: draft.version, selection: selected ?? null },
      })
      if (reply.response.status === 409) void setting.refetch()
      const saved = responseData(reply)
      await cache.cancelQueries({ queryKey: options.queryKey })
      cache.setQueryData(options.queryKey, (latest) => (
        latest && latest.version > saved.version ? latest : saved
      ))
      setDraft(null)
      await cache.invalidateQueries({ queryKey: options.queryKey })
    })
  }

  return <Section title={t('m2.provider.hostedFallback')}>
    <QueryStatus {...setting} />
    {found && <form className={shared.form} onSubmit={submit}>
      <p className={shared.meta}>{t('m2.provider.hostedNotice')}</p>
      <p className={shared.meta}>{t('m2.provider.hostedSpend', {
        spent: format(found.used_or_reserved_microusd), limit: format(found.daily_limit_microusd),
      })}</p>
      {!found.candidates.length && <p className={shared.meta}>{t('m2.provider.hostedNoModel')}</p>}
      <label className={shared.field}>{t('m2.provider.hostedModel')}
        <select value={value} disabled={save.busy} onChange={(event) => {
          setDraft({ value: event.target.value, version: found.version })
          save.setError(null)
        }}>
          <option value="">{t('m2.provider.hostedOff')}</option>
          {value !== '' && !selected && <option value={value} disabled>
            {t('m2.provider.hostedUnavailable')} · {found.selection?.model ?? value.split('|')[1]}
          </option>}
          {found.candidates.map((item) => <option key={targetKey(item)} value={targetKey(item)}>
            {item.model} · {accounts.find((account) => account.id === item.account_id)?.label ?? 'OpenAI'}
          </option>)}
        </select>
      </label>
      <ActionError error={save.error} />
      {draft && <div className={shared.actions}>
        <button className={shared.primary} disabled={save.busy || stale || value === current || (value !== '' && !selected)}>
          {t('m2.save')}
        </button>
        <button type="button" className={shared.button} disabled={save.busy} onClick={() => {
          setDraft(null)
          save.setError(null)
        }}>{t('m2.cancel')}</button>
      </div>}
    </form>}
  </Section>
}
