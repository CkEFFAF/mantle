import createClient from 'openapi-fetch'
import { v7 as uuidv7 } from 'uuid'
import type { paths } from './schema'

export const api = createClient<paths>({ credentials: 'same-origin' })

let csrf: string | null = null

export function setCsrf(value: string | null): void {
  csrf = value
}

api.use({
  onRequest({ request }) {
    if (request.method === 'GET' || request.method === 'HEAD' || request.method === 'OPTIONS') {
      return
    }
    if (csrf !== null) request.headers.set('X-CSRF-Token', csrf)
    if (!request.headers.has('Idempotency-Key')) {
      request.headers.set('Idempotency-Key', uuidv7())
    }
  },
  onResponse({ response }) {
    const renewed = response.headers.get('X-CSRF-Token')
    if (renewed !== null) setCsrf(renewed)
  },
})
