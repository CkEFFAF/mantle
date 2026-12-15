import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { Link, useRouterState } from '@tanstack/react-router'
import { Blocks, BookOpen, Cable, ChartNoAxesColumn, Download, Ellipsis, FlaskConical, FolderOpen,
  History, LayoutGrid, LogOut, PanelsTopLeft, Settings2, Shield, Workflow, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { requestInstall, useInstallStatus } from '../../app/pwa'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useSignOut, useViewer } from '../auth/viewer'
import styles from './mobile.module.css'

export function MobileMenu() {
  const { t } = useTranslation()
  const { profile } = useViewer()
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
          <Link to="/library"><FolderOpen />{t('library.title')}</Link>
          <Link to="/templates"><PanelsTopLeft />{t('continuity.nav')}</Link>
          <Link to="/actions"><History />{t('actions.nav')}</Link>
          <Link to="/experiments"><FlaskConical />{t('experiments.nav')}</Link>
          {features.data?.memory && <Link to="/memory"><BookOpen />{t('memory.nav')}</Link>}
          {features.data?.approvals && <Link to="/automations"><Workflow />{t('auto.title')}</Link>}
          <Link to="/usage"><ChartNoAxesColumn />{t('m2.usage')}</Link>
          <Link to="/settings/providers"><Cable />{t('m2.providers')}</Link>
          <Link to="/settings/models"><Blocks />{t('m2.models')}</Link>
          <Link to="/settings/security"><Settings2 />{t('m2.settings')}</Link>
          {profile.is_admin && <Link to="/admin"><Shield />{t('admin.title')}</Link>}
          <button disabled={logout.busy} onClick={() => void logout.action(signOut)}><LogOut />{t('auth.logout')}</button>
        </nav>
        <ActionError error={logout.error} />
        {install === 'ready'
          ? <button className={styles.install} onClick={() => void requestInstall()}><Download />{t('mobile.install')}</button>
          : <p role="status">{t('mobile.' + install)}</p>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
