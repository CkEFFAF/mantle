import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkbench } from '../workbench/layout'
import { Start } from '../workbench/start'
import type { Context } from './panels'
import styles from './layouts.module.css'

const Importer = lazy(() => import('../imports/page').then(mod => ({ default: mod.ImportHome })))
const Triggers = lazy(() => import('../panels/page').then(mod => ({ default: mod.AutomationsPage })))
const Inbox = lazy(() => import('../inbox/page').then(mod => ({ default: mod.InboxPage })))

export const captions = { start: 'start.guide', imports: 'start.import', triggers: 'start.triggers', inbox: 'inbox.title' }
export type HomeView = keyof typeof captions

// Utility views do not add panel IDs to saved layouts or extension permissions.
export function HomeContent({ view, ctx, show }: { view: HomeView; ctx: Context; show: (view: HomeView) => void }) {
  const { openNew } = useWorkbench()
  const { t } = useTranslation()
  return <div className={styles.panel} data-panel={view === 'start' ? 'overview' : view} data-view={view}>
    <Suspense fallback={<p role="status">{t('loading')}</p>}>
      {view === 'start' && <Start bots={ctx.bots} chats={ctx.chats} memory={ctx.memory}
        create={() => openNew()} onImport={() => show('imports')} />}
      {view === 'imports' && <Importer />}
      {view === 'triggers' && <Triggers />}
      {view === 'inbox' && <Inbox />}
    </Suspense>
  </div>
}
