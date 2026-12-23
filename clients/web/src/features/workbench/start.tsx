import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Check, ChevronRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { useViewer } from '../auth/viewer'
import { deviceList } from '../devices/list'
import { providerQuery } from '../providers/queries'
import { m2Key } from './queries'
import type { Bot, Conversation } from './queries'
import styles from './start.module.css'

function Step({ done, label, detail }: { done?: boolean; label: string; detail: string }) {
  const { t } = useTranslation()
  return <>
    <span className={styles.symbol} data-done={done}>
      {done === true ? <Check size={15} strokeWidth={2.5} aria-label={t('start.completed')} />
        : done === false ? t('start.pending') : '…'}
    </span>
    <span className={styles.text}><strong>{label}</strong><small>{detail}</small></span>
    {done === false ? <span className={styles.begin}>{t('start.begin')}</span> : <ChevronRight size={15} />}
  </>
}

export function Start({ bots, chats, memory, create, onImport }: {
  bots: Bot[]; chats: Conversation[]; memory: boolean; create: () => void; onImport?: () => void
}) {
  const { profile } = useViewer()
  const { t } = useTranslation()
  const user = profile.user_id
  const accounts = useQuery(providerQuery(user))
  const devices = useInfiniteQuery({ ...deviceList(user), refetchInterval: 30_000 })
  const jobs = useQuery({
    queryKey: [...m2Key(user), 'imports'], gcTime: 0, enabled: memory, retry: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/imports', { signal })),
  })
  const own = devices.data?.pages.flatMap(page => page.items)
    .filter(item => 'revoked_at' in item && item.revoked_at === null)
  const device = own?.find(item => item.status === 'online') ?? own?.[0]
  const provider = accounts.data?.find(item => item.status === 'ok')
  const paired = devices.isSuccess && (device || !devices.hasNextPage) ? !!device : undefined
  const linked = accounts.isSuccess ? !!provider : undefined
  const imported = jobs.isSuccess ? jobs.data.some(job => job.status === 'done') : undefined
  const bot = bots[0]
  const flags = [true, paired, linked, memory ? imported : !!chats.length, !!bot]
  const done = flags.filter(Boolean).length
  const status = devices.isPending || accounts.isPending || (memory && jobs.isPending) ? t('loading') : t('start.check')
  const knowledge = <Step done={imported} label={t(imported ? 'start.imported' : 'start.knowledge')}
    detail={imported === undefined ? status : t('start.knowledgeHint')} />
  return <div className={styles.start}>
    <header><h2>{t('m2.welcome', { name: profile.username })}</h2>
      <span>{flags.includes(undefined) ? status : t('start.done', { done, total: flags.length })}</span>
    </header>
    <progress max={flags.length} value={flags.includes(undefined) ? undefined : done} aria-label={t('start.guide')} />
    <div className={styles.items}>
      <Link to="/settings/security"><Step done label={t('start.account')} detail={t('start.security')} /></Link>
      <Link to="/devices">
        <Step done={paired}
          label={t(paired ? device?.status === 'online' ? 'start.connected' : 'start.deviceReady' : 'start.device')}
          detail={paired === undefined ? status : device ? device.name + ' · ' + t('devices.status.' + device.status) : t('start.linkDevice')} />
      </Link>
      <Link to="/settings/providers">
        <Step done={linked} label={t(linked ? 'start.providerOk' : 'start.provider')}
          detail={linked === undefined ? status : provider?.label ?? t('start.linkProvider')} />
      </Link>
      {memory && (onImport ? <button type="button" onClick={onImport}>{knowledge}</button> : <Link to="/imports">{knowledge}</Link>)}
      {bot ? <Link to="/bots/$botId/settings" params={{ botId: bot.id }}>
        <Step done label={t('start.botOk')} detail={bot.name} />
      </Link> : <Link to="/bots/new"><Step done={false} label={t('start.bot')} detail={t('start.setupBot')} /></Link>}
      {!memory && <button type="button" onClick={create}>
        <Step done={!!chats.length} label={t(chats.length ? 'start.chatted' : 'start.conversation')}
          detail={chats.length ? t('start.chat') : t('start.first')} />
      </button>}
    </div>
    <p>{t('start.shortcut')}</p>
  </div>
}
