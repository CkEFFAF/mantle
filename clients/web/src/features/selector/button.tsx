import { MousePointerSquareDashed } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useWorkbench } from '../workbench/layout'
import styles from './selector.module.css'

export function InspectButton() {
  const { t } = useTranslation()
  const { inspect } = useWorkbench()
  return <button type="button" aria-label={t('tools.select')} title={t('tools.select')}
    className={styles.trigger} onClick={inspect}><MousePointerSquareDashed size={17} /></button>
}
