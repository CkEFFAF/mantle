import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { BookOpen, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { workspaceFeatures } from '../auth/features'
import { memoryKey } from './data'
import styles from './memory.module.css'

// Store only the viewer's display choice, never personal content or queries.
function useWeeklySetting(user: string) {
  const key = `mantle:memory:weekly:${user}`
  const [value, setValue] = useState(() => {
    try { return localStorage.getItem(key) } catch { return null }
  })
  function change(next: string) {
    setValue(next)
    try { localStorage.setItem(key, next) } catch { /* session-only choice */ }
  }
  return { value, change }
}

export function WeeklySetting({ user }: { user: string }) {
  const { t } = useTranslation()
  const { value, change } = useWeeklySetting(user)
  return <label className={styles.preference}>
    <input type="checkbox" checked={value !== 'off'} onChange={(event) => change(event.target.checked ? 'on' : 'off')} />
    {t('memory.notify')}
  </label>
}

export function WeeklyNotice({ user }: { user: string }) {
  const { t } = useTranslation()
  const features = useQuery(workspaceFeatures)
  const { value, change } = useWeeklySetting(user)
  const date = new Date()
  date.setDate(date.getDate() - (date.getDay() + 6) % 7)
  const week = date.toDateString()
  const enabled = !!features.data?.memory && value !== 'off' && value !== week
  const notice = useQuery({
    queryKey: [...memoryKey(user), 'digest', week],
    queryFn: async ({ signal }) => {
      const page = responseData(await api.POST('/v1/memory/browse', {
        body: { text: '', weekly: true, status: 'active', limit: 1 }, signal,
      }))
      return page.items.length > 0
    },
    enabled, gcTime: 0, retry: false,
  })
  if (!enabled || !notice.data || notice.isError) return null
  return <div className={styles.notice}>
    <Link to="/memory" search={{ view: 'weekly' }}><BookOpen />{t('memory.notice')}</Link>
    <button aria-label={t('memory.dismiss')} onClick={() => change(week)}><X /></button>
  </div>
}
