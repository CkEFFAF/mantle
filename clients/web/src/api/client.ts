import createClient from 'openapi-fetch'
import { v7 as uuidv7 } from 'uuid'
import type { paths } from './schema'

export const api = createClient<paths>({ credentials: 'same-origin', fetch: fetchWithCsrfRefresh })

let csrf: { token: string; userId: string | null } | null = null

export function setCsrf(value: string | null, userId = csrf?.userId ?? null): void {
  csrf = value === null ? null : { token: value, userId }
}

async function fetchWithCsrfRefresh(request: Request): Promise<Response> {
  const bound = csrf
  // Cloning a streaming multipart upload could buffer the entire archive for a retry.
  const upload = request.headers.get('Content-Type')?.startsWith('multipart/form-data')
  const canReplay = !upload && bound?.userId != null && request.headers.get('X-CSRF-Token') === bound.token
  const replay = canReplay ? request.clone() : null
  const result = await fetch(request)
  if (replay === null || bound === null || result.status !== 403
    || result.headers.get('X-Mantle-CSRF-Refresh') !== 'required') return result

  const session = await api.GET('/v1/auth/session', { signal: request.signal })
  if (session.data === undefined || csrf?.userId !== bound.userId) return result
  if (session.data.user_id !== bound.userId) {
    setCsrf(null)
    return result
  }
  setCsrf(session.data.csrf_token, session.data.user_id)
  const path = new URL(request.url).pathname
  if (session.data.csrf_token === bound.token
    || (session.data.mfa_pending && path !== '/v1/auth/mfa' && path !== '/v1/auth/logout')) return result
  replay.headers.set('X-CSRF-Token', session.data.csrf_token)
  return fetch(replay)
}

api.use({
  onRequest({ request }) {
    if (request.method === 'GET' || request.method === 'HEAD' || request.method === 'OPTIONS') {
      return
    }
    if (csrf !== null) request.headers.set('X-CSRF-Token', csrf.token)
    if (!request.headers.has('Idempotency-Key')) {
      request.headers.set('Idempotency-Key', uuidv7())
    }
  },
  onResponse({ response }) {
    const renewed = response.headers.get('X-CSRF-Token')
    if (renewed !== null) setCsrf(renewed)
  },
})
