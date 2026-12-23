import { useQueryClient } from '@tanstack/react-query'
import { useViewer } from '../auth/viewer'
import { experimentsKey } from '../experiments/queries'
import * as Dialog from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import type { Destination } from './tab'
import styles from './manage.module.css'
import { Loading } from '../../ui/workspace'

const Inbox = lazy(() => import('../inbox/page').then(mod => ({ default: mod.InboxPage })))
const Experiment = lazy(() => import('../companion/quick-experiment').then(mod => ({ default: mod.ExperimentSetup })))
const Create = lazy(() => import('../bots/pages').then(mod => ({ default: mod.CreateBotForm })))
export type ActionTool = { view: 'inbox' | 'create' | 'experiment'; scope?: string }
export type Tool = Destination | ActionTool

export default function ToolDialog({ tool, close }: { tool: ActionTool; close: () => void }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const client = useQueryClient()
  const user = useViewer().profile.user_id
  const labels = { inbox: t('inbox.title'), experiment: zh ? '新建实验' : 'Set up experiment', create: t('m2.newBot') }
  const view = tool.view
  return <Dialog.Root open onOpenChange={value => { if (!value) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className={styles.scrim} />
      <Dialog.Content className={styles.window} data-view={view} aria-describedby={undefined}>
        <header><Dialog.Title>{labels[view]}</Dialog.Title>
          <Dialog.Close aria-label={t('commands.close')}><X size={17} /></Dialog.Close>
        </header>
        <div className={styles.contents}>
          <Suspense fallback={<Loading />}>
            {view === 'inbox' && <Inbox embedded />}
            {view === 'experiment' && <Experiment refresh={() => {
              void client.invalidateQueries({ queryKey: experimentsKey(user) })
              close()
            }} />}
            {view === 'create' && <Create project={tool.scope} onCreated={close} />}
          </Suspense>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
