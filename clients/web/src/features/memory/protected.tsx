import * as Dialog from '@radix-ui/react-dialog'
import { useInfiniteQuery } from '@tanstack/react-query'
import { LockKeyhole, Plus, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { formatDate, memoryKey, useMemoryAction } from './data'
import styles from './memory.module.css'

type Category = components['schemas']['SensitiveCategory']
const names = { health: '健康', financial: '财务', identity: '证件', third_party: '他人信息', location: '位置', other: '其他' }
type Mode = { kind: 'list' } | { kind: 'new'; key: string } | { kind: 'view' | 'forget'; id: string; category: Category }
  | { kind: 'revealed'; category: Category; text: string }

function ProtectedPanel({ user, close }: { user: string; close: () => void }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const label = (value: Category) => zh ? names[value] : value.replace('_', ' ')
  const confirm = useStepUp()
  const state = useMemoryAction(user)
  const [mode, setMode] = useState<Mode>({ kind: 'list' })
  const items = useInfiniteQuery({
    queryKey: [...memoryKey(user), 'protected'], initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam: cursor, signal }) => responseData(await api.GET('/v1/memory/protected', {
      params: { query: { cursor, limit: 40 } }, signal,
    })),
    getNextPageParam: page => page.next_cursor ?? undefined, retry: false, gcTime: 0,
  })
  function list() {
    state.setError(null)
    setMode({ kind: 'list' })
  }
  useEffect(() => {
    const hide = () => { if (document.hidden) close() }
    document.addEventListener('visibilitychange', hide)
    window.addEventListener('pagehide', close)
    return () => {
      document.removeEventListener('visibilitychange', hide)
      window.removeEventListener('pagehide', close)
    }
  }, [close])
  function decide(decision: 'approve' | 'reject') {
    if (mode.kind !== 'view') return
    const params = { path: { memory_id: mode.id } }
    if (decision === 'reject') {
      state.run(async () => requireOk(await api.POST('/v1/memory/protected/{memory_id}/access', { params, body: { decision } })), list)
      return
    }
    state.run(async () => {
      const result = await confirm(async headers => responseData(await api.POST('/v1/memory/protected/{memory_id}/access',
        { headers, params, body: { decision } })))
      if (!document.hidden) setMode({ kind: 'revealed', category: mode.category, text: result.content })
    })
  }
  const rows = items.data?.pages.flatMap(page => page.items) ?? []
  return <Dialog.Content className={shared.section + ' ' + shared.dialog + ' ' + styles.protected}>
    <div className={styles.spread}>
      <Dialog.Title>{zh ? '敏感记忆' : 'Sensitive memories'}</Dialog.Title>
      <Dialog.Close className={styles.control} aria-label={zh ? '关闭' : 'Close'}><X size={16} /></Dialog.Close>
    </div>
    <Dialog.Description className={shared.meta}>{zh
      ? '仅限本人。每次查看都需要确认，列表隐藏正文。这里保存的内容不参与自动召回、共享和普通导出。'
      : 'Only you can view these entries. Confirm each read. Content is excluded from automatic recall, sharing and regular exports.'}</Dialog.Description>
    <ActionError error={state.error} />
    {mode.kind === 'list' && <>
      <button type="button" className={shared.primary} disabled={state.busy}
        onClick={() => setMode({ kind: 'new', key: uuidv7() })}><Plus size={15} />{zh ? '新增敏感记忆' : 'Add sensitive memory'}</button>
      <QueryStatus {...items} isError={items.isError && !items.isFetchNextPageError} />
      {items.isSuccess && !rows.length && <p className={shared.meta}>{zh ? '还没有手动标记的敏感记忆。' : 'No manually marked entries yet.'}</p>}
      {rows.map(({ id, category, created_at }) => <div className={styles.secureRow} key={id}>
        <div><b>{label(category)}</b><small>{formatDate(created_at, i18n.language)}</small></div>
        <div className={styles.actions}>
          <button className={shared.button} disabled={state.busy} onClick={() => setMode({ kind: 'view', id, category })}>{zh ? '查看' : 'View'}</button>
          <button className={styles.danger} disabled={state.busy} onClick={() => setMode({ kind: 'forget', id, category })}>{zh ? '忘记' : 'Forget'}</button>
        </div>
      </div>)}
      {items.hasNextPage && <button type="button" className={styles.more} disabled={items.isFetching}
        onClick={() => void items.fetchNextPage()}>{t(items.isFetchNextPageError ? 'retry' : 'memory.more')}</button>}
    </>}
    {mode.kind === 'new' && <form autoComplete="off" className={shared.form} onSubmit={event => {
      event.preventDefault()
      const data = new FormData(event.currentTarget)
      const category = data.get('category') as Category
      const content = String(data.get('content')).trim()
      if (!content) return
      state.run(() => confirm(async headers => requireOk(await api.POST('/v1/memory/protected',
        { headers, body: { category, content } })), false, mode.key), list)
    }}>
      <label>{zh ? '敏感类别' : 'Sensitive category'}
        <select name="category" required disabled={state.busy} onChange={() => setMode({ kind: 'new', key: uuidv7() })}>
          {(Object.keys(names) as Category[]).map(key => <option key={key} value={key}>{label(key)}</option>)}
        </select>
      </label>
      <label>{t('memory.content')}<textarea name="content" rows={4} required maxLength={3000} spellCheck={false}
        disabled={state.busy} onChange={e => {
          e.target.setCustomValidity(e.target.value.trim() ? '' : zh ? '请输入内容' : 'Enter text')
          setMode({ kind: 'new', key: uuidv7() })
        }} /></label>
      <div className={shared.actions}><button type="button" className={shared.button} disabled={state.busy} onClick={list}>{t('m2.cancel')}</button>
        <button type="submit" className={shared.primary} disabled={state.busy}>{zh ? '确认保存' : 'Save entry'}</button></div>
    </form>}
    {mode.kind === 'view' && <>
      <p>{zh ? '允许本次查看「' + label(mode.category) + '」的正文吗？选择会记入审计。' : 'Allow this read of ' + label(mode.category) + '? Your decision will be logged.'}</p>
      <div className={shared.actions}>
        <button className={shared.button} disabled={state.busy} onClick={() => decide('reject')}>{zh ? '拒绝' : 'Deny'}</button>
        <button className={shared.primary} disabled={state.busy} onClick={() => decide('approve')}>{zh ? '仅允许这次' : 'Allow once'}</button>
      </div>
    </>}
    {mode.kind === 'revealed' && <>
      <b>{label(mode.category)}</b>
      <p className={styles.revealed}>{mode.text}</p>
      <button className={shared.button} onClick={list}>{zh ? '隐藏正文' : 'Hide content'}</button>
    </>}
    {mode.kind === 'forget' && <>
      <p>{zh ? '永久忘记这条「' + label(mode.category) + '」记忆？此操作无法撤销。' : 'Permanently forget this entry? This cannot be undone.'}</p>
      <div className={shared.actions}>
        <button className={shared.button} disabled={state.busy} onClick={list}>{t('m2.cancel')}</button>
        <button className={shared.danger} disabled={state.busy} onClick={() => state.run(() =>
          confirm(async headers => requireOk(await api.DELETE('/v1/memory/protected/{memory_id}', { headers, params: { path: { memory_id: mode.id } } }))), list)}>
          {zh ? '确认忘记' : 'Forget permanently'}
        </button>
      </div>
    </>}
  </Dialog.Content>
}

export function ProtectedMemory({ user }: { user: string }) {
  const [open, setOpen] = useState(false)
  const { i18n } = useTranslation()
  return <Dialog.Root open={open} onOpenChange={setOpen}>
    <Dialog.Trigger className={styles.control}><LockKeyhole />{i18n.language.startsWith('zh') ? '敏感记忆' : 'Sensitive memories'}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <ProtectedPanel user={user} close={() => setOpen(false)} />
    </Dialog.Portal>
  </Dialog.Root>
}
