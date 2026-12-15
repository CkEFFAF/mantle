/** Wire rules shared by the generated operations. */
export type Options = { origin: string; token: string; fetch?: typeof fetch }

type Spec = {
  method: 'GET' | 'POST'
  path: string
  query: string[]
  required: string[]
  body: boolean
  write: boolean
}

type Input = {
  signal?: AbortSignal
  path?: Record<string, string>
  query?: Record<string, unknown>
  body?: unknown
  idempotencyKey?: string
}

export class MantleError extends Error {
  constructor(readonly status: number, readonly code: string) {
    super('Mantle request failed (' + status + ', ' + code + ')')
    this.name = 'MantleError'
  }
}

function server(origin: string) {
  let url: URL
  try {
    url = new URL(origin)
  } catch {
    throw new TypeError('Invalid Mantle origin')
  }
  const local = url.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
  if ((!local && url.protocol !== 'https:') || url.username || url.password
    || (origin !== url.origin && origin !== url.origin + '/')) {
    throw new TypeError('Use an HTTPS origin or local loopback HTTP origin')
  }
  return url.origin
}

const EVENTS = '/v1/devices/{device_id}/events'

function cursor(value: unknown): string {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0) return String(value)
  if (typeof value === 'string' && /^(0|[1-9][0-9]{0,18})$/.test(value) && BigInt(value) <= 2n ** 63n - 1n) {
    return value
  }
  throw new TypeError('Invalid device event cursor')
}

function eventPage(text: string) {
  // Only convert page and item fields. A provenance object may itself have a numeric id.
  const numbers = new WeakMap<object, string>()
  const page = JSON.parse(text, function (this: object, key, value, context?: { source?: string }) {
    if ((key === 'id' || key === 'next_cursor') && typeof value === 'number' && context?.source) {
      numbers.set(this, context.source)
    }
    return value
  })
  if (!Array.isArray(page.items)) throw new TypeError('Invalid device event page')
  for (const item of page.items) item.id = cursor(numbers.get(item) ?? item.id)
  if (page.next_cursor !== null) page.next_cursor = cursor(numbers.get(page) ?? page.next_cursor)
  return page
}

function destination(origin: string, spec: Spec, { path, query }: Input) {
  const target = spec.path.replace(/\{(\w+)\}/g, (_, key: string) => {
    const id = path?.[key]
    if (typeof id !== 'string' || !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(id)) {
      throw new TypeError('Expected a UUID path parameter')
    }
    return id
  })
  const url = new URL(target, origin)
  if (url.origin !== origin || !url.pathname.startsWith('/v1/')) throw new TypeError('Invalid route')
  for (const key of spec.required) {
    if (query?.[key] == null) throw new TypeError('Missing query parameter')
  }
  for (const [key, entry] of Object.entries(query ?? {})) {
    if (!spec.query.includes(key)) throw new TypeError('Unexpected query parameter')
    if (entry == null) continue
    if (spec.path === EVENTS && key === 'after') {
      url.searchParams.set(key, cursor(entry))
      continue
    }
    for (const value of Array.isArray(entry) ? entry : [entry]) {
      if (typeof value !== 'string' && typeof value !== 'boolean' && !Number.isFinite(value)) {
        throw new TypeError('Invalid query parameter')
      }
      url.searchParams.append(key, String(value))
    }
  }
  return url
}

export function transport({ origin, token, fetch: send = globalThis.fetch }: Options, codes: string[]) {
  const base = server(origin)
  if (typeof token !== 'string' || !/^mtl_pat_[A-Z2-7]{8}_[A-Z2-7]{52}$/.test(token)) {
    throw new TypeError('Expected a Mantle personal access token')
  }

  return async function request<T>(spec: Spec, input: Input): Promise<T> {
    const url = destination(base, spec, input)
    const headers = new Headers({ Accept: 'application/json', Authorization: 'Bearer ' + token })
    if (spec.write) {
      const key = input.idempotencyKey
      if (typeof key !== 'string' || !/^[!-~]{1,128}$/.test(key) || key.includes(',')) {
        throw new TypeError('Expected an Idempotency-Key')
      }
      headers.set('Idempotency-Key', key)
    }
    let body: string | undefined
    if (spec.body) {
      if (!input.body || typeof input.body !== 'object' || Array.isArray(input.body)) {
        throw new TypeError('Expected a JSON object body')
      }
      try {
        body = JSON.stringify(input.body)
      } catch {
        throw new TypeError('Invalid JSON body')
      }
      headers.set('Content-Type', 'application/json')
    }
    const { signal } = input
    let response: Response
    try {
      response = await send(new Request(url, {
        method: spec.method, headers, body, signal,
        redirect: 'error', credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer',
      }))
    } catch {
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
      throw new MantleError(0, 'network_error')
    }
    // Errors expose only status and known codes. Do not forward remote messages or payloads.
    let result: unknown
    try {
      result = response.ok && spec.path === EVENTS ? eventPage(await response.text()) : await response.json()
    } catch {
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
      throw new MantleError(response.status, response.ok ? 'invalid_response' : 'http_error')
    }
    if (!response.ok) {
      const code = (result as { error?: { code?: unknown } } | null)?.error?.code
      throw new MantleError(response.status, typeof code === 'string' && codes.includes(code) ? code : 'http_error')
    }
    return result as T
  }
}
