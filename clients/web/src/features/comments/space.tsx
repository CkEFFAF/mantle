import { MessageSquareText } from 'lucide-react'
import { lazy, Suspense, useContext, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ReviewContext } from './anchor'
import type { Anchor, SelectionPort, Target } from './anchor'
import ui from './comments.module.css'
import { Loading } from '../../ui/workspace'

const Panel = lazy(() => import('./panel'))

export function CommentToggle() {
  const { t } = useTranslation()
  const value = useContext(ReviewContext)
  if (!value) return null
  return <button type="button" aria-label={t('comments.title')} aria-expanded={value.opened}
    title={t('comments.title')} disabled={value.disabled && !value.opened}
    onMouseDown={(e) => e.preventDefault()} onClick={value.toggle}>
    <MessageSquareText size={17} /><span className={ui.toggle}>{t('comments.title')}</span>
  </button>
}

type Props = { target: Target; children: ReactNode; seq?: number; disabled?: boolean; scope?: string;
  hint?: 'hint' | 'pdfHint' | 'tableHint'; committed?: () => void }

export default function ReviewSpace({ target, seq, children, disabled = false, scope, hint = 'hint', committed }: Props) {
  const [opened, show] = useState(false)
  const [initial, choose] = useState<Anchor | null>(null)
  const port = useRef<SelectionPort | null>(null)
  function capture() {
    const anchor = port.current?.capture() ?? null
    if (!opened && anchor?.kind === 'pdf') return null
    if (anchor && 'quote' in anchor && Array.from(anchor.quote).length > 2048) return null
    return anchor?.kind === 'yjs' ? { ...anchor, seq: seq ?? 0 } : anchor
  }
  const close = () => { show(false); choose(null) }
  const toggle = () => { if (opened) close(); else { choose(capture()); show(true) } }
  return <ReviewContext.Provider value={{ opened, toggle, port, disabled }}>
    <div className={ui.space}>
      <div className={ui.work}>{children}</div>
      {opened && <Suspense fallback={<Loading />}>
        <Panel {...{ target, seq, scope, initial, disabled, port, capture, close, hint, committed }} />
      </Suspense>}
    </div>
  </ReviewContext.Provider>
}
