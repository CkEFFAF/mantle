import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { describeError } from '../api/errors'

export class ConfirmationCancelled extends Error {}

export function useAction() {
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { t } = useTranslation()

  async function action(run: () => Promise<void>) {
    if (running.current) return
    running.current = true
    setBusy(true)
    setError(null)
    try {
      await run()
    } catch (reason) {
      if (!(reason instanceof ConfirmationCancelled)) setError(describeError(reason, t))
    } finally {
      setBusy(false)
      running.current = false
    }
  }

  return { action, busy, error, setError }
}
