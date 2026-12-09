import { describe, expect, it } from 'vitest'
import { errorCode } from './errors'

describe('gateway error envelopes', () => {
  it('extracts codes and tolerates missing envelopes', () => {
    expect(errorCode({ error: { code: 'step_up_required' } })).toBe('step_up_required')
    expect(errorCode({ error: { code: 422 } })).toBeUndefined()
    expect(errorCode(null)).toBeUndefined()
  })
})
