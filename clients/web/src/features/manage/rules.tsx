import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import ui from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { botsQuery } from '../workbench/queries'
import type { Bot } from '../workbench/queries'
import s from './manage.module.css'

const events = {
  'task.done': 'normal', 'task.failed': 'high', 'task.waiting': 'high', 'message.question': 'high',
  'approval.requested': 'high', 'memory.question': 'normal', 'workflow.notice': 'normal', 'trigger.disabled': 'high',
}
const transports = ['in_app', 'digest', 'email', 'web_push', 'telegram', 'qq', 'webhook']
const minimum = ['normal', 'high', 'urgent']

function rules(value: unknown): Bot['notify'] {
  return value && typeof value === 'object' && !Array.isArray(value) ? { ...value } : {}
}

export default function Rules({ bot, items }: { bot: Bot; items: components['schemas']['Channel'][] }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const client = useQueryClient()
  const user = useViewer().profile.user_id
  const action = useAction()
  const [draft, update] = useState<{ version: number; notify: Bot['notify'] }>()
  const [saved, mark] = useState(false)
  const notify = draft?.notify ?? bot.notify ?? {}
  const visible = transports.filter(key => ['in_app', 'digest'].includes(key) || items.some(row => row.kind === key))
  function name(key: string) {
    return key === 'in_app' ? zh ? '站内' : 'In-app' : key === 'digest' ? zh ? '摘要' : 'Digest' : t('channels.' + key)
  }
  function change(event: string, priority: string, next?: string[]) {
    const updated = { ...notify }
    const rule = rules(updated[event])
    if (next) rule[priority] = next
    else Reflect.deleteProperty(rule, priority)
    if (Object.keys(rule).length) updated[event] = rule
    else Reflect.deleteProperty(updated, event)
    update({ version: draft?.version ?? bot.version, notify: updated })
    mark(false)
  }
  function submit() {
    if (!draft) return
    void action.action(async () => {
      const updated = responseData(await api.PATCH('/v1/bots/{bot_id}', {
        params: { path: { bot_id: bot.id } }, body: draft,
      }))
      client.setQueryData(botsQuery(user).queryKey, list => list?.map(row => row.id === bot.id ? updated : row))
      await client.invalidateQueries({ queryKey: botsQuery(user).queryKey })
      update(undefined)
      mark(true)
    })
  }
  return <section className={ui.section}>
    <div className={ui.heading}>
      <h2>{bot.name} · {zh ? '通知规则' : 'Notification rules'}</h2>
      <button className={ui.primary} onClick={submit} disabled={!draft || action.busy || draft.version !== bot.version}>
        {zh ? '保存规则' : 'Save rules'}</button>
    </div>
    <small className={ui.meta}>{zh ? '通道绑定由账号共享。开关只控制此 Bot，仍受免打扰、账号偏好和通道最低优先级限制。' :
      'Destinations belong to your account. Rules apply to this bot only, subject to quiet hours, preferences and priority thresholds.'}</small>
    <div className={s.table}><table>
      <thead><tr><th>{zh ? '事件' : 'Event'}</th>{visible.map(key => <th key={key}>{name(key)}</th>)}<th>{zh ? '规则' : 'Rule'}</th></tr></thead>
      <tbody>{Object.entries(events).map(([event, priority]) => {
        const raw = rules(notify[event])[priority]
        const allowed = Array.isArray(raw) ? raw.filter(v => typeof v === 'string') : transports
        const label = t('inbox.kind.' + event.replace('.', '_'))
        return <tr key={event}>
          <th>{label}<small>{t('inbox.priority.' + priority)}</small></th>
          {visible.map(key => {
            const available = key === 'digest' || key === 'in_app' || items.some(item =>
              item.kind === key && item.enabled && item.verified_at && minimum.indexOf(item.minimum) <= minimum.indexOf(priority))
            return <td key={key}><button className={s.toggle} role="switch" aria-label={label + ' · ' + name(key)}
              title={available ? name(key) : zh ? '请检查通道状态和优先级' : 'Check channel status and threshold'}
              disabled={action.busy || !available} aria-checked={available && allowed.includes(key)}
              onClick={() => change(event, priority, allowed.includes(key) ? allowed.filter(v => v !== key) : [...allowed, key])} /></td>
          })}
          <td><button className={s.reset} disabled={action.busy || !Array.isArray(raw)} onClick={() => change(event, priority)}>
            {Array.isArray(raw) ? zh ? '恢复默认' : 'Reset' : zh ? '跟随账号' : 'Default'}</button></td>
        </tr>
      })}</tbody></table></div>
    {draft && draft.version !== bot.version && <button className={ui.button} onClick={() => update(undefined)}>
      {zh ? 'Bot 已更新，放弃此草稿并载入最新规则' : 'Bot changed. Discard draft and reload'}</button>}
    <ActionError error={action.error} />
    {saved && <small className={ui.status} role="status">{zh ? '已保存' : 'Saved'}</small>}
  </section>
}
