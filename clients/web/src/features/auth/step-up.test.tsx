import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import '../../i18n'
import { ConfirmationCancelled } from '../../ui/use-action'
import { StepUpProvider, useStepUp } from './step-up'

const post = vi.hoisted(() => vi.fn<(path: string, input: object) => Promise<{ response: Response }>>())
vi.mock('../../api/client', () => ({ api: { POST: post } }))

afterEach(() => {
  cleanup()
  post.mockReset()
})

function renderAction(write: (headers: { 'Idempotency-Key': string }) => Promise<void>, rejected: (error: unknown) => void) {
  function Action() {
    const confirm = useStepUp()
    return <button type="button" onClick={() => { void confirm(write).catch(rejected) }}>Perform action</button>
  }
  render(<QueryClientProvider client={new QueryClient()}>
    <StepUpProvider><Action /></StepUpProvider>
  </QueryClientProvider>)
  fireEvent.click(screen.getByRole('button', { name: 'Perform action' }))
}

test('confirms the credential then retries the same request once', async () => {
  post.mockResolvedValue({ response: new Response(null, { status: 204 }) })
  const write = vi.fn<(headers: { 'Idempotency-Key': string }) => Promise<void>>()
    .mockRejectedValueOnce({ error: { code: 'step_up_required' } })
    .mockResolvedValueOnce(undefined)
  const rejected = vi.fn()
  renderAction(write, rejected)
  await screen.findByRole('dialog', { name: 'Verify your identity' })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'test fixture password' } })
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))

  await waitFor(() => expect(write).toHaveBeenCalledTimes(2))
  expect(post).toHaveBeenCalledWith('/v1/auth/step-up', { body: { password: 'test fixture password' } })
  expect(write.mock.calls[0]?.[0]).toEqual(write.mock.calls[1]?.[0])
  expect(rejected).not.toHaveBeenCalled()
})

test('cancelling confirmation does not retry the request', async () => {
  const write = vi.fn<() => Promise<void>>().mockRejectedValue({ error: { code: 'step_up_required' } })
  const rejected = vi.fn()
  renderAction(write, rejected)
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(rejected).toHaveBeenCalledWith(expect.any(ConfirmationCancelled)))
  expect(write).toHaveBeenCalledTimes(1)
  expect(post).not.toHaveBeenCalled()
})
