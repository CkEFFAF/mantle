import { ArrowLeft, ArrowRight, Minus, Plus, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { describeError, errorCode } from '../../api/errors'
import { PreviewError } from './source'
import ui from './viewer.module.css'

export function Failure({ error, retry }: { error: unknown; retry: () => void }) {
  const { t } = useTranslation()
  const code = errorCode(error)
  const message = error instanceof PreviewError ? t('viewer.' + error.reason)
    : code === 'version_conflict' ? t('viewer.changed') : code ? describeError(error, t) : t('viewer.invalid')
  return <div className={ui.status}><span role="alert">{message}</span>
    <button onClick={retry}><RotateCcw size={14} />{t('retry')}</button>
  </div>
}

export function Pager({ index, count, change }: { index: number; count: number; change: (page: number) => void }) {
  const { t } = useTranslation()
  return <div className={ui.controls}>
    <button aria-label={t('viewer.previous')} disabled={!index} onClick={() => change(index - 1)}><ArrowLeft size={16} /></button>
    <span aria-live="polite">{t('viewer.page', { page: index + 1, total: count })}</span>
    <button aria-label={t('viewer.next')} disabled={index + 1 >= count} onClick={() => change(index + 1)}><ArrowRight size={16} /></button>
  </div>
}

export function Zoom({ scale, change }: { scale: number; change: (scale: number) => void }) {
  const { t } = useTranslation()
  return <div className={ui.controls}>
    <button aria-label={t('viewer.smaller')} disabled={scale <= 50} onClick={() => change(scale - 25)}><Minus size={16} /></button>
    <button aria-label={t('viewer.reset')} onClick={() => change(100)}>{scale}%</button>
    <button aria-label={t('viewer.larger')} disabled={scale >= 300} onClick={() => change(scale + 25)}><Plus size={16} /></button>
  </div>
}

export type DisplayProps = { bytes: Uint8Array<ArrayBuffer>; name: string; retry: () => void }

export const transient = {
  retry: false, gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false, refetchOnReconnect: false,
} as const
