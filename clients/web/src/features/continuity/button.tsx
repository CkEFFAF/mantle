import { useQuery } from '@tanstack/react-query'
import { Send } from 'lucide-react'
import { lazy, Suspense, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { workspaceFeatures } from '../auth/features'
import type { Tree } from '../layouts/tree'

const Form = lazy(() => import('./handoff'))
export type Work = {
  source?: { kind: 'conversation' | 'task' | 'file'; id: string; name: string }
  scope?: string
  tree?: Tree | null
}

export function HandoffButton({ className, labelled, ...work }: Work & { className?: string; labelled?: boolean }) {
  const { t } = useTranslation()
  const features = useQuery(workspaceFeatures)
  const [selected, show] = useState<string>()
  const selection = useRef('')
  if (!features.data?.layouts) return null
  return <>
    <button type="button" className={className} aria-label={t('continuity.handoff')} title={t('continuity.handoff')}
      onPointerDown={() => { selection.current = window.getSelection()?.toString().trim().slice(0, 4000) ?? '' }}
      onClick={() => { show(selection.current); selection.current = '' }}>
      <Send size={16} />{labelled && t('continuity.handoff')}
    </button>
    {selected !== undefined && <Suspense fallback={null}>
      <Form {...work} selection={selected} close={() => show(undefined)} />
    </Suspense>}
  </>
}
