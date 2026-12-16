import { Link } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { useViewer } from '../auth/viewer'
import styles from './workbench.module.css'

/** One row of tabs for everything under Settings. */
export function SettingsNavigation({ path }: { path: string }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const devices = /^\/(?:devices|network)(?:\/|$)/.test(path)
  return <nav aria-label={t('m2.settings')} className={styles.settingsTabs}>
    <Link to="/settings/security">{t('security.title')}</Link>
    <Link to="/devices" aria-current={devices ? 'page' : undefined}>{t('devices.title')}</Link>
    <Link to="/settings/providers">{t('m2.providers')}</Link>
    <Link to="/settings/models">{t('m2.models')}</Link>
    <Link to="/usage">{t('m2.usage')}</Link>
    {profile.is_admin && <Link to="/admin">{t('admin.title')}</Link>}
  </nav>
}
