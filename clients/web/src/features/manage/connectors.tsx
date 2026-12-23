import { useQuery } from '@tanstack/react-query'
import { Cable, Copy } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import ui from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { TriggerList } from '../panels/page'
import { useWorkbench } from '../workbench/layout'
import type { Bot } from '../workbench/queries'
import s from './manage.module.css'

export type Selection = { bot?: Bot; members: Bot[]; select: (scope: string) => void }

export function Pick({ members, select }: Selection) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const { openTool } = useWorkbench()
  return <div className={ui.actions}>{members.length ? <>
    <span>{zh ? '选择要设置的 Bot' : 'Choose a bot'}</span>
    {members.map(row => <button className={ui.button} key={row.id} onClick={() => select(row.scope_id)}>{row.name}</button>)}
  </> : <button className={ui.button} onClick={() => openTool({ view: 'create' })}>{zh ? '创建 Bot' : 'Create bot'}</button>}</div>
}

export default function Connectors(props: Selection) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { settings } = useWorkbench()
  const features = useQuery(workspaceFeatures)
  const [copied, mark] = useState(false)
  const endpoint = window.location.origin + '/v1/mcp'
  return <section className={s.connect}>
    <div className={ui.columns}>
      <section className={ui.section}>
        <h2><Cable size={16} /> MCP · Streamable HTTP</h2>
        <span>{zh ? '实例需启用 M7。在客户端使用个人访问令牌连接 Mantle。' : 'Requires M7. Connect a client using a personal access token.'}</span>
        <code>{endpoint}</code>
        <div className={ui.actions}>
          <button className={ui.button} onClick={() => void navigator.clipboard?.writeText(endpoint).then(() => mark(true)).catch(() => mark(false))}>
            <Copy size={14} />{copied ? zh ? '已复制' : 'Copied' : zh ? '复制地址' : 'Copy URL'}</button>
          <button className={ui.button} onClick={() => settings.open({ view: 'security' })}>
            {zh ? '管理令牌' : 'Manage tokens'}</button>
        </div>
      </section>
      <section className={ui.section}>
        <h2>{zh ? '外部服务' : 'External services'}</h2>
        <p>{zh ? '通过已绑定的通知渠道，将事件发送到外部服务。' : 'Deliver events to linked notification destinations.'}</p>
        <button className={ui.button} onClick={() => settings.open({ view: 'channels' })}>{t('channels.title')}</button>
      </section>
    </div>
    {features.data?.approvals && <>
      <div className={ui.actions}>
        <strong>{zh ? 'Webhook 触发的 Bot' : 'Webhook target bot'}</strong>
        {props.members.length ? <select aria-label={zh ? '目标 Bot' : 'Target bot'} value={props.bot?.scope_id ?? ''}
          onChange={event => props.select(event.target.value)}>
          <option value="">{zh ? '选择 Bot' : 'Select a bot'}</option>
          {props.members.map(bot => <option key={bot.id} value={bot.scope_id}>{bot.name}</option>)}
        </select> : <Pick {...props} />}
      </div>
      {props.bot && <TriggerList key={props.bot.id} bot={props.bot} webhooks />}
    </>}
  </section>
}
