import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useMobile } from '../../ui/mobile'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { WeeklyNotice } from '../memory/weekly'
import { TaskPanel } from '../tasks/page'
import { ProviderCards } from '../usage/cards'
import { botsQuery } from './queries'
import styles from './workbench.module.css'

/** The overview: what is running and what is left of each provider. Conversations and bots
 * are in the sidebar, and a new conversation starts from the top bar. */
export function HomeWorkspace() {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const bots = useQuery(botsQuery(profile.user_id))
  const features = useQuery(workspaceFeatures)
  if (useMobile() && features.data?.layouts) return <WeeklyNotice user={profile.user_id} />
  return <div className={styles.home}>
    <header className={styles.greeting}>
      <h2>{t('m2.welcome', { name: profile.username })}</h2>
      {bots.data?.length === 0 && <Link to="/bots/new" className={styles.firstBot}>
        <Plus size={15} />{t('m2.newBot')}
      </Link>}
    </header>
    <WeeklyNotice user={profile.user_id} />
    <div className={styles.content}>
      <TaskPanel compact />
      <div className={styles.columns}><ProviderCards compact /></div>
    </div>
  </div>
}
