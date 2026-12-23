import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowUpRight, Download, Inbox, ListChecks, LoaderCircle, LogOut, PanelsTopLeft, PawPrint, Settings2, ShieldCheck, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { ReactNode } from 'react'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { requestInstall, useInstallStatus } from '../../app/pwa'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { workspaceFeatures } from '../auth/features'
import { useSignOut, useViewer, viewerKey } from '../auth/viewer'
import { TaskCard } from '../tasks/page'
import { cardsQuery, ProviderCards, useUsageZone } from '../usage/cards'
import { tasksQuery } from '../workbench/queries'
import { useUnread } from '../workbench/mobile-tabs'
import { useWorkbench } from '../workbench/layout'
import styles from './surfaces.module.css'

function Popup({ title, trigger, children, avatar = false, labelledByContent = false }: {
  title: string; trigger: ReactNode; children: ReactNode; avatar?: boolean; labelledByContent?: boolean
}) {
  const { t } = useTranslation()
  return <Dialog.Root>
    <Dialog.Trigger className={avatar ? styles.avatar : styles.tool} aria-label={labelledByContent ? undefined : title} title={title}>{trigger}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className={styles.mask} />
      <Dialog.Content className={styles.popup} aria-describedby={undefined} data-profile={avatar || undefined}>
        <header className={styles.line}>
          <Dialog.Title>{title}</Dialog.Title>
          <Dialog.Close aria-label={t('commands.close')} className={styles.small}><X size={16} /></Dialog.Close>
        </header>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

export function CompanionSwitch({ rail = false }: { rail?: boolean }) {
  const { companion } = useWorkbench()
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  return <Dialog.Close asChild><button type="button" className={rail ? undefined : styles.row} onClick={companion.toggle}>
    <PawPrint size={16} />{companion.prefs.hidden ? zh ? '显示桌面助手' : 'Show assistant' : zh ? '隐藏桌面助手' : 'Hide assistant'}
  </button></Dialog.Close>
}

export function ProfileButton({ welcome = false }: { welcome?: boolean }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const { settings } = useWorkbench()
  const logout = useAction()
  const signOut = useSignOut()
  const install = useInstallStatus()
  return <Popup avatar title={profile.username + ' · ' + t('m2.account')} trigger={Array.from(profile.username)[0]?.toUpperCase()}>
    {!welcome && <><CompanionSwitch />
    <Dialog.Close asChild><Link className={styles.row} to="/workspace" search={{ view: 'welcome' }}>
      <PanelsTopLeft size={16} />{i18n.language.startsWith('zh') ? '重新选择工作面' : 'Choose workspace layout'}
    </Link></Dialog.Close></>}
    {(install === 'ready' || install === 'pending') && <button type="button" className={styles.row}
      disabled={install === 'pending'} onClick={() => void requestInstall()}><Download size={16} />{t('mobile.install')}</button>}
    <Dialog.Close asChild><button className={styles.row} onClick={() => settings.open({ view: 'security' })}>
      <Settings2 size={16} />{t('security.title')}</button></Dialog.Close>
    <button type="button" className={styles.row} disabled={logout.busy} onClick={() => void logout.action(signOut)}>
      <LogOut size={16} />{t('auth.logout')}
    </button>
    <ActionError error={logout.error} />
  </Popup>
}

function ProviderButton() {
  const { profile } = useViewer()
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { settings } = useWorkbench()
  const zone = useUsageZone()
  const cards = useQuery(cardsQuery(profile.user_id, zone))
  const go = cards.data?.find(card => card.kind === 'opencode_go')
  const window = go?.windows.find(item => item.kind === 'rolling_5h')
  const value = window?.percent_used
  const percent = value != null && Number.isFinite(+value) ? Math.max(0, Math.min(100, +value)) : undefined
  const deep = cards.data?.find(card => card.kind === 'deepseek')
  if (!go && !deep) return null
  const label = [deep && ('DeepSeek · ' + t('m2.meter.' + deep.period)),
    go && (go.label + ' · ' + t('m2.meter.rolling_5h') + ' · ' + (percent === undefined ? '—' : Math.round(percent) + '%'))]
    .filter(Boolean).join(' / ') || t('m2.meter.providerCards')
  const band = deep && (zh ? deep.period === 'peak' ? '峰' : deep.period === 'off_peak' ? '谷' : '平' : t('m2.meter.' + deep.period))
  const amount = !go ? '' : percent === undefined ? '—' : Math.round(percent) + '%'
  return <Popup title={label} labelledByContent={!!(go || deep)} trigger={<>
    {deep && <span className={styles.tariff} data-period={deep.period}>
      <span aria-hidden="true">{deep.period === 'peak' ? '▲' : deep.period === 'off_peak' ? '▼' : '●'}</span>{band}
    </span>}
    {go && <span className={styles.goPill} data-level={percent === undefined ? undefined : percent >= 90 ? 'danger' : percent >= 75 ? 'warn' : 'ok'}>
      <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true" fill="none" strokeWidth="3.4">
        <circle cx="10" cy="10" r="8" stroke="color-mix(in srgb, currentColor 25%, transparent)" />
        {percent !== undefined && <circle cx="10" cy="10" r="8" stroke="currentColor" pathLength="100" strokeLinecap="round"
          strokeDasharray={percent + ' 100'} transform="rotate(-90 10 10)" />}
      </svg><b>Go</b>{amount}</span>}
  </>}>
    <ProviderCards />
    <Dialog.Close asChild><button className={styles.row} onClick={() => settings.open({ view: 'usage' })}>
      {t('m2.usage')}<ArrowUpRight size={15} /></button></Dialog.Close>
  </Popup>
}

export function usePending(user: string, enabled: boolean) {
  return useQuery({
    queryKey: [...viewerKey(user), 'approvals', 'pending'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/approvals', {
      signal, params: { query: { status: 'pending', limit: 200 } },
    })), enabled, retry: false, refetchInterval: 30_000,
  })
}

export function LiveTools() {
  const { profile } = useViewer()
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = profile.user_id
  const features = useQuery(workspaceFeatures)
  const tasks = useQuery({ ...tasksQuery(user), refetchInterval: 30_000 })
  const active = tasks.data?.filter(task => ['queued', 'waiting', 'running', 'paused'].includes(task.status))
  const running = active?.some(task => task.status === 'running')
  const approvals = usePending(user, !!features.data?.approvals)
  const title = zh ? '后台任务' : 'Background tasks'
  const count = active?.length ?? 0
  const pending = approvals.data?.length ?? 0
  const unread = useUnread(user).data ?? 0
  const { companion } = useWorkbench()
  const notifications = t('inbox.title') + ' · ' + t('inbox.unread', { count: unread })
  return <div className={styles.tools}>
    <ProviderButton />
    {count > 0 && <Popup title={title + ' · ' + count} trigger={<>
      {running ? <LoaderCircle className={styles.spin} size={17} /> : <ListChecks size={17} />}
      {count}
    </>}>
      <QueryStatus {...tasks} />
      {active?.map(task => <TaskCard key={task.id} task={task} compact />)}
      <Link to="/tasks" className={styles.row}>{zh ? '查看所有任务' : 'All tasks'}<ArrowUpRight size={15} /></Link>
    </Popup>}
    {features.data?.approvals && pending > 0 && <button className={styles.tool} onClick={() => companion.open(undefined, 'approvals')}
      title={t('inbox.approvals')} aria-label={t('inbox.approvals') + ' · ' + pending}><ShieldCheck size={16} />{pending}</button>}
    {unread > 0 && <button className={styles.tool} onClick={() => companion.open(undefined, 'notifications')}
      title={notifications} aria-label={notifications}><Inbox size={15} />{unread}</button>}
  </div>
}
