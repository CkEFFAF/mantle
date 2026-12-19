import { Activity, BookOpen, ChartNoAxesColumn, FileText, FlaskConical, FolderOpen, Laptop, LayoutGrid, LibraryBig, MessageCircle, Table2 } from 'lucide-react'
import { lazy } from 'react'
import { createRegistry } from './contract'
import type { PanelDefinition, PanelProps } from './contract'
import styles from '../features/layouts/layouts.module.css'

const Chat = lazy(() => import('../features/conversations/page').then((mod) => ({ default: mod.ConversationView })))
const Tasks = lazy(() => import('../features/tasks/page').then((mod) => ({ default: mod.TasksPage })))
const TaskCard = lazy(() => import('../features/tasks/page').then((mod) => ({ default: mod.TaskPanel })))
const Experiments = lazy(() => import('../features/experiments/page').then((mod) => ({ default: mod.ExperimentsPage })))
const Usage = lazy(() => import('../features/usage/page').then((mod) => ({ default: mod.UsagePage })))
const UsageCard = lazy(() => import('../features/usage/cards').then((mod) => ({ default: mod.ProviderCards })))
const Devices = lazy(() => import('../features/devices/pages').then((mod) => ({ default: mod.DeviceListPage })))
const Memory = lazy(() => import('../features/manage/hub'))
const standard = ['docked', 'full'] as const
const all = ['glance', ...standard] as const

function TaskView({ panel: { scope, size }, workspace }: PanelProps) {
  const project = scope.kind === 'project' ? scope.id : undefined
  return size === 'glance' || (!workspace.scope && !workspace.chats.length) ? <TaskCard compact filter={{ bot: scope.agent, scope: project }} />
    : <Tasks initialBot={scope.agent} scope={project} />
}

const definitions: PanelDefinition[] = [
  {
    id: 'overview', title: 'layouts.overview', icon: LayoutGrid, params: 'none', sizes: standard,
    capabilities: ['open', 'session'], quick: true, component: lazy(() => import('./overview')),
  },
  {
    id: 'tasks', title: 'layouts.tasks', icon: Activity, params: 'none', sizes: all,
    capabilities: [], quick: true, component: TaskView,
  },
  {
    id: 'experiments', title: 'layouts.experiments', icon: FlaskConical, params: 'none', sizes: standard,
    capabilities: [], quick: true,
    component: ({ panel: { scope } }) => <Experiments initialProject={scope.kind === 'project' ? scope.id.split(':').at(-1) : undefined} />,
  },
  {
    id: 'memory', title: 'layouts.memory', icon: BookOpen, params: 'none', sizes: standard, feature: 'memory',
    capabilities: ['memory.read', 'pin'], quick: true, component: ({ workspace }) => <Memory scope={workspace.scope} />,
  },
  {
    id: 'devices', title: 'layouts.devices', icon: Laptop, params: 'none', sizes: standard,
    capabilities: ['devices.read'], quick: true, component: () => <div className={styles.devices}><Devices /></div>,
  },
  {
    id: 'library', title: 'library.title', icon: LibraryBig, params: 'none', sizes: standard,
    capabilities: ['library.read', 'library.write', 'events'], quick: true, component: lazy(() => import('./library')),
  },
  {
    id: 'files', title: 'panels.files', icon: FolderOpen, params: 'optional-uuid', sizes: standard,
    capabilities: ['devices.read', 'files', 'open'], quick: true, component: lazy(() => import('./files')),
  },
  {
    id: 'documents', title: 'panels.documents', icon: FileText, params: 'optional-uuid', sizes: standard,
    capabilities: ['records.read', 'notes.write', 'library.read', 'library.write', 'events', 'session', 'pin', 'open'], quick: true,
    component: lazy(() => import('./documents')),
  },
  {
    id: 'records', title: 'panels.records', icon: Table2, params: 'optional-uuid', sizes: standard,
    capabilities: ['records.read', 'events', 'session', 'pin', 'open'], quick: true,
    component: lazy(() => import('./records')),
  },
  {
    id: 'usage', title: 'layouts.usage', icon: ChartNoAxesColumn, params: 'none', sizes: all,
    capabilities: [], quick: true, component: ({ panel, workspace }) => panel.size !== 'full' || (!workspace.scope && !workspace.chats.length) ? <UsageCard compact /> : <Usage />,
  },
  {
    id: 'chat', title: 'm2.conversations', icon: MessageCircle, params: 'uuid', sizes: standard,
    capabilities: [], component: ({ panel }) => panel.params.id ? <Chat docked id={panel.params.id} /> : null,
  },
]

export const panelRegistry = createRegistry(definitions)
export const fixedPanels = panelRegistry.entries.filter((entry) => entry.params !== 'uuid').map((entry) => entry.id)
export const quickPanels = panelRegistry.entries.filter((entry) => entry.quick).map((entry) => entry.id)
