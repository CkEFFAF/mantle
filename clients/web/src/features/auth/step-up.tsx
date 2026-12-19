import * as Dialog from '@radix-ui/react-dialog'
import { useQueryClient } from '@tanstack/react-query'
import { createContext, use, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { errorCode } from '../../api/errors'
import { ConfirmationCancelled, useAction } from '../../ui/use-action'
import { ActionError, Input } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { browserSession } from './session'

type WriteHeaders = { 'Idempotency-Key': string }
type Confirm = <T>(write: (headers: WriteHeaders) => Promise<T>, always?: boolean, idempotencyKey?: string) => Promise<T>
type Request = { resolve: () => void; reject: (reason: Error) => void }
const stepUp = createContext<Confirm | null>(null)

export function useStepUp(): Confirm {
  const confirm = use(stepUp)
  if (confirm === null) throw new Error('Step-up provider missing')
  return confirm
}

export function StepUpProvider({ children }: { children: ReactNode }) {
  const { t } = useTranslation()
  const query = useQueryClient()
  const pending = useRef<Request | null>(null)
  const [open, setOpen] = useState(false)
  const [code, setCode] = useState(false)
  const opener = useRef<HTMLElement | null>(null)
  const { action, busy, error, setError } = useAction()

  useEffect(() => () => {
    pending.current?.reject(new ConfirmationCancelled())
    pending.current = null
  }, [])

  function requestConfirmation() {
    if (pending.current !== null) throw new ConfirmationCancelled()
    return new Promise<void>((resolve, reject) => {
      const focused = document.activeElement
      const active = focused instanceof HTMLElement ? focused : null
      pending.current = { resolve, reject }
      opener.current = active
      setError(null)
      setCode(false)
      setOpen(true)
    })
  }

  const confirm: Confirm = async (write, always = false, idempotencyKey = uuidv7()) => {
    const headers = { 'Idempotency-Key': idempotencyKey }
    if (always) {
      await requestConfirmation()
      return write(headers)
    }
    try {
      return await write(headers)
    } catch (reason) {
      if (errorCode(reason) !== 'step_up_required') throw reason
    }
    await requestConfirmation()
    return write(headers)
  }

  return (
    <stepUp.Provider value={confirm}>
      {children}
      <Dialog.Root open={open} onOpenChange={(visible) => {
        if (visible || busy) return
        const request = pending.current
        pending.current = null
        setOpen(false)
        request?.reject(new ConfirmationCancelled())
      }}>
        <Dialog.Portal>
          <Dialog.Overlay data-step-up="" className={styles.overlay} />
          <Dialog.Content data-step-up="" className={styles.section + ' ' + styles.dialog}
            onCloseAutoFocus={(event) => { event.preventDefault(); opener.current?.focus() }}>
            <Dialog.Title>{t('auth.verifyIdentity')}</Dialog.Title>
            <Dialog.Description className={styles.meta}>{t('workspace.stepUp')}</Dialog.Description>
            <form className={styles.form} onSubmit={(event) => {
              event.preventDefault()
              const value = String(new FormData(event.currentTarget).get('credential') ?? '')
              void action(async () => {
                await query.cancelQueries({ queryKey: browserSession.queryKey })
                const result = await api.POST('/v1/auth/step-up', {
                  body: code ? { code: value.trim() } : { password: value },
                })
                if (!result.response.ok) throw result.error
                void query.invalidateQueries({ queryKey: ['viewer'], predicate: (entry) => entry.queryKey[2] === 'sessions' })
                const request = pending.current
                pending.current = null
                setOpen(false)
                request?.resolve()
              })
            }}>
              <Input key={String(code)} label={t(code ? 'auth.optionalFactor' : 'auth.password')} name="credential"
                type={code ? 'text' : 'password'} autoComplete={code ? 'one-time-code' : 'current-password'} required />
              <button type="button" disabled={busy} className={styles.button} onClick={() => { setError(null); setCode(!code) }}>
                {t(code ? 'workspace.usePassword' : 'workspace.useCode')}
              </button>
              <ActionError error={error} />
              <div className={styles.actions}>
                <button className={styles.primary} disabled={busy}>{t('auth.confirm')}</button>
                <Dialog.Close type="button" disabled={busy} className={styles.button}>{t('workspace.cancel')}</Dialog.Close>
              </div>
            </form>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </stepUp.Provider>
  )
}
