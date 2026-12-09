import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import '../../i18n'
import { Slider } from './slider'

type FixtureResponse = { response: { status: number }; data?: object; error?: object }
const post = vi.hoisted(() => vi.fn<(path: string) => Promise<FixtureResponse>>())
vi.mock('../../api/client', () => ({ api: { POST: post } }))

const drawImage = vi.fn()
beforeEach(() => {
  post.mockResolvedValueOnce({
    response: { status: 200 },
    data: { id: 'fixture-puzzle', background_png: 'fixture', piece_png: 'fixture', width: 44, y: 15 },
  })
  class FixtureImage {
    naturalWidth = 250
    naturalHeight = 120
    onload?: () => void
    set src(_value: string) { queueMicrotask(() => this.onload?.()) }
  }
  vi.stubGlobal('Image', FixtureImage)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D)
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  drawImage.mockClear()
  post.mockReset()
})

test('records the manual input trace and associates it with the displayed puzzle', async () => {
  const onProof = vi.fn()
  render(<Slider email="" mailEnabled={false} onProof={onProof} />)
  const range = await screen.findByRole('slider')
  expect(range.getAttribute('max')).toBe('206')
  let now = 1_000
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  fireEvent.pointerDown(range)
  for (const x of [5, 11, 21, 34, 45, 51, 56]) {
    now += 55
    fireEvent.change(range, { target: { value: String(x) } })
  }
  expect(onProof).toHaveBeenLastCalledWith({
    challenge_id: 'fixture-puzzle',
    x: 56,
    trace: [
      { x: 0, t_ms: 0 }, { x: 5, t_ms: 55 }, { x: 11, t_ms: 110 },
      { x: 21, t_ms: 165 }, { x: 34, t_ms: 220 }, { x: 45, t_ms: 275 },
      { x: 51, t_ms: 330 }, { x: 56, t_ms: 385 },
    ],
  })
  expect(drawImage).toHaveBeenCalled()
})

test('keeps the current puzzle available when the email quota is reached', async () => {
  post.mockResolvedValueOnce({ response: { status: 429 }, error: { error: { code: 'rate_limited' } } })
  render(<Slider email="fixture@example.test" mailEnabled onProof={vi.fn()} />)
  const range = await screen.findByRole<HTMLInputElement>('slider')
  fireEvent.click(screen.getByRole('button', { name: 'Send an email code' }))
  await screen.findByRole('alert')
  expect(screen.getByRole('slider')).toBe(range)
  expect(range.disabled).toBe(false)
  expect(post).toHaveBeenCalledTimes(2)
})
