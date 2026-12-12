import * as Dialog from '@radix-ui/react-dialog'
import { Eye, FileText, X } from 'lucide-react'
import { Component, lazy, Suspense, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { PreviewTarget } from './source'
import ui from './viewer.module.css'

const Viewer = lazy(() => import('./viewer'))

export class Boundary extends Component<{ children: ReactNode; fallback: ReactNode }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? this.props.fallback : this.props.children }
}

export function PreviewButton({ target, compact, className }: {
  target: PreviewTarget; compact?: boolean; className?: string
}) {
  const { t } = useTranslation()
  const [opened, setOpened] = useState<PreviewTarget | null>(null)
  const [attempt, retry] = useState(0)
  const label = t('viewer.open', { name: target.name })
  return <Dialog.Root open={!!opened} onOpenChange={(open) => setOpened(open ? target : null)}>
    <Dialog.Trigger asChild>
      <button type="button" aria-label={compact ? label : t('viewer.preview')} aria-description={target.name} title={label} className={className}>
        {compact ? <Eye size={17} /> : t('viewer.preview')}
      </button>
    </Dialog.Trigger>
    {opened && <Dialog.Portal>
      <Dialog.Overlay className={ui.overlay} />
      <Dialog.Content className={ui.dialog}>
        <div className={ui.heading}>
          <span className={ui.glyph}><FileText size={22} /></span>
          <div>
            <Dialog.Title title={opened.name}>{opened.name}</Dialog.Title>
            <Dialog.Description>{t('device' in opened ? 'viewer.device' : 'viewer.library')}</Dialog.Description>
          </div>
          <Dialog.Close className={ui.close} aria-label={t('viewer.close')}><X size={18} /></Dialog.Close>
        </div>
        <Boundary key={attempt} fallback={<div className={ui.status} role="alert">{t('viewer.invalid')}
          <button onClick={() => retry((value) => value + 1)}>{t('retry')}</button></div>}>
          <Suspense fallback={<p className={ui.status} role="status">{t('viewer.loading')}</p>}>
            <Viewer target={opened} reload={() => retry((value) => value + 1)} />
          </Suspense>
        </Boundary>
      </Dialog.Content>
    </Dialog.Portal>}
  </Dialog.Root>
}
