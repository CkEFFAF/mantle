import { createClient, type components, type Options } from '@mantle/sdk'

// Compiled against the installed tarball. No network requests.
export async function usage(options: Options) {
  const client = createClient(options)
  const profile: components['schemas']['AccountProfile'] = await client.me()
  const scope = 'user:' + profile.user_id
  const page = await client.tasks({ query: { scope, limit: 10 } })
  await client.remember({ body: { scope, content: 'test' }, idempotencyKey: 'job-1' })
  await client.recall({ body: { scopes: [scope], query: 'test' } })
  // @ts-expect-error writes without a key cannot be retried safely
  await client.createRecord({ body: { scope, type: 'metric', body: {} } })
  // @ts-expect-error device lookup requires a path ID
  await client.device()
  // @ts-expect-error browser-only task creation is unavailable
  await client.createTask()
  // @ts-expect-error an operation cannot redirect a bearer token elsewhere
  await client.me({ origin: 'https://elsewhere.example.test' })
  const path = { device_id: '01937fc9-2900-7000-8000-000000000001' }
  const events = await client.deviceEvents({ path })
  const next: string | null = events.next_cursor
  if (next !== null) await client.deviceEvents({ path, query: { after: next } })
  return page.length
}
