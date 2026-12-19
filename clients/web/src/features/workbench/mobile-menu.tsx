import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { Link, useRouterState } from '@tanstack/react-router'
import { GitBranch, BookOpen, Download, Ellipsis, FlaskConical, FolderOpen,
  History, Search, FolderPlus, LayoutGrid, LogOut, PanelsTopLeft, Settings2, Workflow, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { requestInstall, useInstallStatus } from '../../app/pwa'
import { useWorkbench } from './layout'
import { CompanionSwitch } from '../surfaces/tools'
import { InspectButton } from '../selector/button'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useSignOut, useViewer } from '../auth/viewer'
import styles from './mobile.module.css'

export function MobileMenu({ shortcuts = false }: { shortcuts?: boolean }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { profile } = useViewer()
  const { search, settings } = useWorkbench()
  const logout = useAction()
  const signOut = useSignOut()
  const features = useQuery(workspaceFeatures)
  const install = useInstallStatus()
  const [open, show] = useState(false)
  const href = useRouterState({ select: ({ location }) => location.href })
  useEffect(() => show(false), [href])
  return <Dialog.Root open={open} onOpenChange={show}>
    <Dialog.Trigger className={styles.trigger} aria-label={t('mobile.more')}><Ellipsis /></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={styles.sheet}>
        <header>
          <div>
            <Dialog.Title>{t('mobile.more')}</Dialog.Title>
            <Dialog.Description>{profile.username}</Dialog.Description>
          </div>
          <Dialog.Close aria-label={t('workspace.cancel')}><X /></Dialog.Close>
        </header>
        <nav onClick={(event) => { if (event.target instanceof Element && event.target.closest('a')) show(false) }}>
          <Link to="/workspace"><LayoutGrid />{t('layouts.workspace')}</Link>
          {shortcuts && <button aria-label={t('commands.title')} aria-keyshortcuts="Control+k Meta+k" onClick={() => { show(false); search() }}>
            <Search />{t('commands.title')} · Ctrl K</button>}
          <Link to="/workspace" search={{ view: 'welcome' }}><PanelsTopLeft />{zh ? '重新选择工作面' : 'Choose workspace layout'}</Link>
          <Link to="/workspace" search={{ view: 'create' }}><FolderPlus />{zh ? '新建项目' : 'Create project'}</Link>
          {import.meta.env.DEV && <Link to="/workspace" search={{ view: 'example' }}><BookOpen />{zh ? '示例工作面' : 'Examples'}</Link>}
          <Link to="/workspace" search={{ tool: 'git' }}><GitBranch />{t('tools.git')}</Link>
          <Link to="/library"><FolderOpen />{t('library.title')}</Link>
          <Link to="/templates"><PanelsTopLeft />{t('continuity.nav')}</Link>
          <Link to="/actions"><History />{t('actions.nav')}</Link>
          <Link to="/experiments"><FlaskConical />{t('experiments.nav')}</Link>
          {features.data?.memory && <Link to="/memory"><BookOpen />{t('memory.nav')}</Link>}
          {features.data?.approvals && <Link to="/automations"><Workflow />{t('auto.title')}</Link>}
          <button onClick={() => { show(false); settings.open() }}><Settings2 />{t('m2.settings')}</button>
          <CompanionSwitch rail />
          <button disabled={logout.busy} onClick={() => void logout.action(signOut)}><LogOut />{t('auth.logout')}</button>
        </nav>
        <Dialog.Close asChild><span><InspectButton /></span></Dialog.Close>
        <ActionError error={logout.error} />
        {install === 'ready'
          ? <button className={styles.install} onClick={() => void requestInstall()}><Download />{t('mobile.install')}</button>
          : <p role="status">{t('mobile.' + install)}</p>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
