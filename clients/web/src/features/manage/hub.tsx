import { useQuery } from '@tanstack/react-query'
import { useNavigate, useSearch } from '@tanstack/react-router'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { scopeName } from '../memory/data'
import type { Scope } from '../memory/data'
import type { View } from '../memory/page'
import { botsQuery, projectOptions } from '../workbench/queries'
import styles from './manage.module.css'

const Memory = lazy(() => import('../memory/page'))
const Channels = lazy(() => import('../inbox/channels'))
const Connectors = lazy(() => import('./connectors'))
type Mode = 'memory' | 'channels' | 'connectors'

export function MemoryPage() {
  const navigate = useNavigate({ from: '/memory' })
  const { view = 'all', focus } = useSearch({ from: '/workspace/m2/memory' })
  return <Hub route={{ view, focus, change: key => void navigate({ search: key === 'all' ? {} : { view: key } }) }} />
}

export function InboxTools() {
  const { tab } = useSearch({ from: '/workspace/m2/inbox' })
  return <Hub initial={tab} />
}

type Route = { focus?: string; view: View; change: (key: View) => void }

export default function Hub({ initial = 'memory', scope, route }: { initial?: Mode; scope?: string; route?: Route }) {
  const user = useViewer().profile.user_id
  const bots = useQuery(botsQuery(user))
  const [selected, select] = useState(scope ?? '')
  const bot = bots.data?.find(row => row.scope_id === selected)
  const selection = { bot, members: bots.data ?? [], select }
  return <div className={styles.hub}>
    <QueryStatus {...bots} />
    {bots.data && <Suspense>
      {initial === 'memory' && <Memories {...selection} scope={selected} route={route} />}
      {initial === 'channels' && <Channels {...selection} />}
      {initial === 'connectors' && <Connectors {...selection} />}
    </Suspense>}
  </div>
}

function Memories({ scope, route, members, select }: {
  scope: string; route?: Route; members: import('../workbench/queries').Bot[]; select: (scope: string) => void
}) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const projects = useQuery(projectOptions(user))
  const [local, change] = useState<View>('all')
  const tabs = route ?? { view: local, change }
  const personal = { id: 'user:' + user, name: t('memory.personal') }
  const shared = (projects.data ?? []).map(entry => ({
    id: entry.id, name: entry.title || scopeName(entry.id, []),
    members: members.filter(b => b.projects.includes(entry.id)),
  }))
  const privateScopes = members.map(bot => ({ id: bot.scope_id, name: bot.name, bot }))
  const scopes: Scope[] = [personal, ...shared, ...privateScopes]
  return <>
    <QueryStatus {...projects} />
    <Memory {...tabs} scope={scope} scopes={scopes} choose={select} />
  </>
}
