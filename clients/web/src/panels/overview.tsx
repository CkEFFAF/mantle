import { Link } from '@tanstack/react-router'
import { ArrowUpRight, Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useViewer } from '../features/auth/viewer'
import { WeeklyNotice } from '../features/memory/weekly'
import { BotAvatar } from '../features/workbench/layout'
import styles from '../features/layouts/layouts.module.css'
import type { PanelProps } from './contract'

export default function Overview({ workspace: ctx, panel }: PanelProps) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  return <div className={styles.overview}>
    <div className={styles.welcome}>
      <h2>{ctx.scope ? ctx.name : t('m2.welcome', { name: profile.username })}</h2>
      <button className={styles.primary} onClick={() => void panel.openSession({ agent: ctx.bot?.id })}><Plus size={15} />{t('m2.newConversation')}</button>
    </div>
    {!ctx.bots.length && <Link className={styles.entry} to="/bots/new"><Plus size={15} />{t('m2.newBot')}</Link>}
    {ctx.memory && <WeeklyNotice user={profile.user_id} />}
    {!!(ctx.scope || ctx.chats.length) && <><div className={styles.listTitle}><h3>{t('m2.conversations')}</h3><span>{ctx.chats.length}</span></div>
    {ctx.chats.length === 0 && <p>{t('m2.noConversations')}</p>}
    {ctx.chats.slice(0, 8).map((chat) => {
      const title = <><BotAvatar bot={ctx.bots.find((item) => chat.bot_ids.includes(item.id))} />
        <span>{chat.title || t('m2.unnamed')}</span><ArrowUpRight size={15} /></>
      return <button key={chat.id} className={styles.entry} onClick={() => panel.openPanel('chat:' + chat.id)}>{title}</button>
    })}</>}
    {!!(ctx.scope || ctx.bots.length) && <><div className={styles.listTitle}><h3>{t('m2.bots')}</h3>
      <Link to="/bots/new"><Plus size={14} />{t('m2.newBot')}</Link>
    </div>
    {ctx.bots.length === 0 && <p>{t('m2.noBots')}</p>}
    {ctx.bots.map((bot) => <Link className={styles.entry} key={bot.id} to="/bots/$botId/settings" params={{ botId: bot.id }}>
      <BotAvatar bot={bot} /><span>{bot.name}</span><small>{t('m2.botSettings.' + bot.status)}</small>
    </Link>)}</>}
  </div>
}
