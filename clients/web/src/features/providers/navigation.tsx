import { Link } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import styles from './providers.module.css'

export function ProviderNavigation() {
  const { t } = useTranslation()
  return <nav aria-label={t('m2.models')} className={styles.navigation}>
    <Link to="/settings/providers">{t('m2.providers')}</Link>
    <Link to="/settings/models">{t('m2.models')}</Link>
    <Link to="/usage">{t('m2.usage')}</Link>
  </nav>
}
