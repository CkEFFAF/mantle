import { useQuery } from '@tanstack/react-query'
import { Link, Navigate } from '@tanstack/react-router'
import { ArrowUpRight, Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useMobile } from '../../ui/mobile'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { WeeklyNotice } from '../memory/weekly'
import { prefersLive } from '../surfaces/preference'
import { TaskPanel } from '../tasks/page'
import { ProviderCards } from '../usage/cards'
import { Start } from './start'
import { BotAvatar, useWorkbench } from './layout'
import { botsQuery, conversationList } from './queries'
import styles from './workbench.module.css'

export function HomeWorkspace() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { openNew } = useWorkbench()
  const recent = useQuery(conversationList(profile.user_id))
  const bots = useQuery(botsQuery(profile.user_id))
  const features = useQuery(workspaceFeatures)
  const mobile = useMobile() && features.data?.layouts
  if (mobile && !prefersLive(profile.user_id) && !recent.data?.length && !bots.data?.length) {
    if (recent.data && bots.data) return <Navigate to="/workspace" replace />
    return <><QueryStatus {...recent} /><QueryStatus {...bots} /></>
  }
  if (mobile) return <>
    <WeeklyNotice user={profile.user_id} />
    {recent.data?.length === 0 && bots.data &&
      <Start bots={bots.data} chats={recent.data} memory={!!features.data?.memory} create={() => openNew()} />}
  </>
  return <div className={styles.content}>
    <section className={styles.panel}>
      <div className={styles.overviewHero}>
        <h1>{t('m2.welcome', { name: profile.username })}</h1>
        <button type="button" className={shared.primary} onClick={() => openNew()}>{t('m2.start')}</button>
      </div>
      <WeeklyNotice user={profile.user_id} />
      <div className={styles.panelBody}>
        <h2>{t('m2.latest')}</h2>
        <QueryStatus {...recent} />
        {recent.data?.length === 0 && <p className={styles.empty}>{t('m2.noConversations')}</p>}
        <ul className={styles.overviewLinks}>
          {recent.data?.slice(0, 8).map((conversation) => <li key={conversation.id}>
            <Link to="/c/$conversationId" params={{ conversationId: conversation.id }}>
              <BotAvatar bot={bots.data?.find((bot) => bot.id === conversation.bot_ids[0])} />
              {conversation.title ?? t('m2.unnamed')}<ArrowUpRight size={14} />
            </Link>
          </li>)}
        </ul>
      </div>
      {bots.data?.length === 0 && <div className={styles.panelBody}>
        <Link to="/bots/new"><Plus size={15} />{t('m2.newBot')}</Link>
      </div>}
    </section>
    <div className={styles.columns}>
      <TaskPanel compact />
      <ProviderCards compact />
    </div>
  </div>
}
