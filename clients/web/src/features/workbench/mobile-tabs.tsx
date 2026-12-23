import { useQuery } from '@tanstack/react-query'
import { Link, useRouterState } from '@tanstack/react-router'
import { Inbox, Laptop, ListChecks, MessagesSquare } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { m2Key } from './queries'
import styles from './mobile.module.css'

export function useUnread(user: string) {
  return useQuery({
    queryKey: [...m2Key(user), 'inbox', 'badge'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/notifications', {
      params: { query: { view: 'unread', limit: 1 } }, signal,
    })).unread_count,
    retry: false,
    refetchInterval: 30_000,
  })
}

export function InboxLink({ user, compact = false }: { user: string; compact?: boolean }) {
  const { t } = useTranslation()
  const unread = useUnread(user)
  const count = unread.data ?? 0
  return <Link to="/inbox" title={t('inbox.title')} aria-label={compact ? t('inbox.title') + ' ' + (unread.isError ? '—' : unread.data == null ? '…' : t('inbox.unread', { count })) : undefined} className={styles.inboxLink}>
    <Inbox />{compact ? unread.isError ? '—' : unread.data ?? '…' : t('inbox.title')}
    {!compact && count > 0 && <span aria-label={t('inbox.unread', { count })} role="img">{count > 99 ? '99+' : count}</span>}
  </Link>
}

export function MobileTabs({ user }: { user: string }) {
  const { t } = useTranslation()
  const chat = useRouterState({ select: ({ location }) => location.pathname.startsWith('/c/') })
  return <nav className={styles.tabs} data-mobile-tabs aria-label={t('workspace.navigation')}>
    <Link to="/" activeOptions={{ exact: true }} aria-current={chat ? 'page' : undefined}>
      <MessagesSquare />{t('mobile.chats')}
    </Link>
    <Link to="/tasks"><ListChecks />{t('m2.tasks')}</Link>
    <InboxLink user={user} />
    <Link to="/devices"><Laptop />{t('m2.device')}</Link>
  </nav>
}
