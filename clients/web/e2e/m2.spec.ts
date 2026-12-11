import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import type { Page, WebSocketRoute } from '@playwright/test'
import type { components } from '../src/api/schema'

type Schemas = components['schemas']
type Message = Schemas['MessageReply']
type Subscription = { name: string; cursor?: string }
const id = (n: number) => `01937fc9-2900-7000-8000-${String(n).padStart(12, '0')}`
const user = id(1)
const botId = id(2)
const chatId = id(3)
const otherId = id(4)
const accountId = id(5)
const goId = id(6)
const model = 'fixture/research-model'
const now = new Date().toISOString()
const resetAt = new Date(Date.now() + 3_600_000).toISOString()
const base = { version: 1, created_at: now, updated_at: now }
const bot: Schemas['BotReply'] = {
  ...base, id: botId, slug: 'researcher', name: 'Researcher', avatar_color: '#4371cb', role: 'general',
  instructions: '', scope_id: `user:${user}/agent:researcher`, projects: [], publishes: [], sidebar: ['tasks'],
  permission_mode: {}, notify: {}, model_profiles: {}, tools: [], max_concurrent_runs: 3, night_policy: 'normal', status: 'active',
}
const chats: Schemas['ConversationReply'][] = [
  { ...base, id: chatId, kind: 'direct', scope_id: `user:${user}`, title: 'Research planning', bot_ids: [botId], archived_at: null, last_message_at: now },
  { ...base, id: otherId, kind: 'direct', scope_id: `user:${user}`, title: 'Notes', bot_ids: [botId], archived_at: null, last_message_at: null },
]
const prompt = 'Which task should I update?'
const question: Message = {
  id: id(20), conversation_id: chatId, thread_id: null, author_kind: 'bot', author_id: botId, role: 'assistant',
  task_id: null, run_id: null, reply_to: null, status: 'complete', trust: 'internal', created_at: now, edited_at: null,
  content: [{ type: 'choice', prompt, answered: null, options: [
    { id: 'sources', label: 'Review sources' }, { id: 'measure', label: 'Measure latency' }, { id: 'report', label: 'Write report' },
  ] }],
}
const accounts: Schemas['AccountReply'][] = [
  { ...base, id: accountId, adapter: 'deepseek', label: 'DeepSeek Lab', kind: 'user', allowed: {}, base_url: null, status: 'ok', masked_hint: '…A001', last_checked_at: now },
  { ...base, id: goId, adapter: 'opencode_go', label: 'Go Lab', kind: 'user', allowed: {}, base_url: null, status: 'ok', masked_hint: '…A002', last_checked_at: now },
]
const budget = { spent: '1.20', budget: '10', percent: '12', source: 'mantle' } as const
const cards: (Schemas['DeepSeekCard'] | Schemas['OpenCodeGoCard'])[] = [
  {
    kind: 'deepseek', account_id: accountId, label: 'DeepSeek Lab', period: 'off_peak', next_switch_at: resetAt,
    next_switch_in_s: 3600, hours: Array.from({ length: 24 }, (_, hour) => hour < 8 ? 'off_peak' : 'peak'),
    balances: [{ currency: 'cny', total: '50', granted: '10', topped_up: '40', observed_at: now }],
    spend: { day: budget, week: budget, month: budget }, days_left: '12.5',
  },
  {
    kind: 'opencode_go', account_id: goId, label: 'Go Lab', time_of_day_pricing: 'none', extra_usage: false, daily: budget, by_model: [],
    windows: [{ kind: 'rolling_5h', percent_used: '38', status: 'ok', resets_at: resetAt, resets_in_s: 3600, observed_at: now }],
  },
]

async function installWorkspace(page: Page) {
  const messages = [structuredClone(question)]
  const tasks: Schemas['TaskReply'][] = ['Review sources', 'Measure latency', 'Write report'].map((title, index) => ({
    ...base, id: id(10 + index), bot_id: botId, scope_id: `user:${user}`, conversation_id: chatId,
    title, description: '', status: 'running', progress: { percent: 35 }, priority: 0,
    waiting_on: null, waiting_reason: null, parent_id: null,
  }))
  const sends: { key: string | undefined; text: string }[] = []
  const sockets: { route: WebSocketRoute; subscribed: Subscription[] }[] = []
  const chosen: string[] = []
  const limits: Schemas['LimitReply'][] = []
  const toggles: string[] = []
  let modelEnabled = true
  let chatAvailable = true
  await page.routeWebSocket('**/v1/ws', (route) => {
    const entry = { route, subscribed: [] as Subscription[] }
    sockets.push(entry)
    route.onMessage((data) => {
      if (typeof data !== 'string') return
      const request = JSON.parse(data) as { op: string; channels: Subscription[] }
      if (request.op !== 'subscribe') return
      entry.subscribed.push(...request.channels)
      for (const { name } of request.channels) route.send(JSON.stringify({ op: 'subscribed', ch: name, seq: 'cursor-0' }))
    })
  })
  await page.route('**/v1/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    const method = request.method()
    const reply = (json: unknown, status = 200) => route.fulfill({ status, json })
    if (path === '/v1/health') return reply({ status: 'ok' })
    if (path === '/v1/features') return reply({ workspace: true })
    if (path === '/v1/auth/config') return reply({ bootstrap_required: false, registration_mode: 'open', mail_enabled: false, mfa_methods: ['totp'] })
    if (path === '/v1/auth/session') return reply({ csrf_token: 'fixture-csrf', user_id: user, mfa_pending: false })
    if (path === '/v1/me') return reply({
      user_id: user, email: 'casey@example.test', username: 'Casey', is_admin: false, mfa_enabled: false, time_zone: 'UTC', locale: null, email_verified_at: now,
    })
    if (path === '/v1/me/mfa') return reply({ setup_required: false, totp_enabled: false, passkeys: [] })
    if (path === '/v1/bots') return reply([bot])
    if (path === '/v1/conversations') return reply(chatAvailable ? chats : chats.filter(({ id }) => id !== chatId))
    if (!chatAvailable && path.startsWith(`/v1/conversations/${chatId}`)) return reply({ error: { code: 'not_found' } }, 404)
    if (path === '/v1/scopes') return reply({ items: [], next_cursor: null })
    if (path.endsWith('/summaries')) return reply([])
    if (path === `/v1/conversations/${otherId}/messages`) return reply([])
    if (path === `/v1/conversations/${chatId}/messages`) {
      if (method === 'GET') return reply(messages)
      const sent = (request.postDataJSON() as { content: { type: string; text: string }[] }).content[0]
      const text = sent?.text ?? ''
      sends.push({ key: request.headers()['idempotency-key'], text })
      if (sends.length === 1) return reply({ error: { code: 'service_unavailable' } }, 503)
      const accepted: Message = { ...question, id: id(22), author_kind: 'user', author_id: user, role: 'user', content: [{ type: 'text', text }] }
      messages.push(accepted)
      return reply(accepted, 201)
    }
    if (path.startsWith('/v1/conversations/')) return reply(chats.find((chat) => path.endsWith(chat.id)))
    if (path === `/v1/messages/${question.id}/choose`) {
      const { option_id: option } = request.postDataJSON() as { option_id: string }
      chosen.push(option)
      const choice = messages[0]?.content[0]
      if (choice) choice.answered = option
      return reply({ accepted: true }, 202)
    }
    if (path === '/v1/tasks') {
      return reply(tasks.filter((entry) => ['conversation', 'bot', 'status'].every((key) => {
        const wanted = url.searchParams.get(key)
        const actual = key === 'bot' ? entry.bot_id : key === 'conversation' ? entry.conversation_id : entry.status
        return wanted === null || wanted === actual
      })))
    }
    if (path.endsWith('/pause') || path.endsWith('/resume')) {
      const task = tasks.find((entry) => path.includes(entry.id))
      if (task) task.status = path.endsWith('/pause') ? 'paused' : 'queued'
      return reply(task)
    }
    if (path.endsWith('/runs')) return reply([])
    if (path === '/v1/providers') return reply(accounts)
    if (path === '/v1/routing') return reply([])
    if (path === '/v1/routing/background/hosted-fallback') return reply({
      available: false, selection: null, version: 0, candidates: [],
      daily_limit_microusd: 500_000, used_or_reserved_microusd: 0,
    })
    if (path === '/v1/models') return reply([{ account_id: accountId, adapter: 'deepseek', model, info: { tools: true }, enabled: modelEnabled }])
    if (path.startsWith('/v1/models/') && method === 'PATCH') {
      toggles.push(decodeURIComponent(path))
      modelEnabled = (request.postDataJSON() as { enabled: boolean }).enabled
      return route.fulfill({ status: 204 })
    }
    if (path === '/v1/usage/cards') return reply(cards)
    if (path === '/v1/usage/windows/refresh') return reply([])
    if (path === '/v1/usage') return reply({ start: now, end: resetAt, group_by: url.searchParams.get('group_by'),
      source: 'mantle', items: [{ key: url.searchParams.get('group_by') === 'model' ? model : null,
        input_tokens: 120, cached_tokens: 12, output_tokens: 55, reasoning_tokens: 10, requests: 3, errors: 1, cost: { cny: '1.20', usd: '0.08' } }] })
    if (path === '/v1/usage/limits') {
      if (method === 'GET') return reply(limits)
      const input = request.postDataJSON() as Pick<Schemas['LimitReply'], 'label' | 'target' | 'period' | 'amount' | 'unit' | 'action'>
      const limit: Schemas['LimitReply'] = {
        ...input, id: id(30), switch_profile: null, version: 1, spent: '0', state: 'ok', period_start: now, period_end: resetAt, updated_at: now,
      }
      limits.push(limit)
      return reply(limit, 201)
    }
    return reply({ error: { code: 'not_found' } }, 404)
  })
  return { messages, chosen, sends, sockets, toggles, revokeChat: () => { chatAvailable = false } }
}

test('retries one message, restores a draft, resumes the event stream, and updates three tasks', async ({ page }, testInfo) => {
  const { messages, chosen, sends, sockets, revokeChat } = await installWorkspace(page)
  const channel = `conversation:${chatId}`
  const composer = page.getByRole('textbox', { name: 'Message your bot or start a task' })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Welcome, Casey' })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('workspace-overview.png') })
  const conversations = page.getByRole('complementary', { name: 'Conversations' })
  await conversations.getByRole('link', { name: 'Research planning' }).click()
  await expect(page.getByText(prompt)).toBeVisible()
  await expect(page.getByRole('article').filter({ has: page.getByRole('heading', { name: /Review sources|Measure latency|Write report/ }) })).toHaveCount(3)
  await composer.fill('Unfinished research note')
  await conversations.getByRole('link', { name: 'Notes' }).click()
  await expect(composer).toBeEmpty()
  await conversations.getByRole('link', { name: 'Research planning' }).click()
  await expect(composer).toHaveValue('Unfinished research note')
  await composer.fill('@res')
  await expect(page.getByRole('option', { name: /Researcher/i })).toBeVisible()
  await composer.press('Enter')
  await expect(composer).toHaveValue('@researcher ')
  await composer.fill('@researcher Prepare the outline')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Retry sending' })).toBeEnabled()
  await expect(composer).toHaveValue('@researcher Prepare the outline')
  await page.getByRole('button', { name: 'Retry sending' }).click()
  await expect(page.getByText('@researcher Prepare the outline', { exact: true })).toBeVisible()
  await expect(composer).toBeEmpty()
  expect(sends).toHaveLength(2)
  expect(sends[0]?.key).toMatch(/^[\da-f]{8}-[\da-f]{4}-7[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/)
  expect(sends[1]).toEqual(sends[0])

  const streaming: Message = { ...question, id: id(23), status: 'streaming', content: [{ type: 'text', text: '✅' }] }
  messages.push(streaming)
  await expect.poll(() => sockets.some((socket) => socket.subscribed.some(({ name }) => name === channel))).toBe(true)
  const connection = sockets.filter((socket) => socket.subscribed.some(({ name }) => name === channel)).at(-1)
  if (!connection) throw new Error('Workspace did not connect its event stream')
  connection.route.send(JSON.stringify({ ch: channel, seq: 'cursor-1', type: 'message.created', data: { payload: { message_id: streaming.id } } }))
  await expect(page.locator(`[data-message-id="${streaming.id}"]`)).toContainText('✅')
  connection.route.send(JSON.stringify({
    ch: channel, seq: 'cursor-2', type: 'message.delta', data: { payload: { message_id: streaming.id, start: 1, end: 8 }, delta: ' Ready.' },
  }))
  await expect(page.getByText('✅ Ready.', { exact: true })).toBeVisible()
  await connection.route.close({ code: 1012 })
  const hasCursor = (socket: typeof connection) => socket.subscribed.some(({ name, cursor }) => name === channel && cursor === 'cursor-2')
  await expect.poll(() => sockets.some(hasCursor)).toBe(true)
  const recovered = sockets.filter(hasCursor).at(-1)
  if (!recovered) throw new Error('Workspace did not reconnect its event stream')
  streaming.content = [{ type: 'text', text: '✅ Ready after reconnect.' }]
  streaming.status = 'complete'
  recovered.route.send(JSON.stringify({ op: 'resync', ch: channel }))
  await expect(page.getByText('✅ Ready after reconnect.')).toBeVisible()
  await page.getByRole('button', { name: 'Measure latency', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Measure latency Selected' })).toBeDisabled()
  expect(chosen).toEqual(['measure'])
  const task = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Review sources' }) })
  await task.getByRole('button', { name: 'Pause', exact: true }).click()
  await expect(task.getByText('Paused', { exact: true })).toBeVisible()
  await task.getByRole('button', { name: 'Resume', exact: true }).click()
  await expect(task.getByText('Queued', { exact: true })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('workspace-conversation.png') })
  revokeChat()
  recovered.route.send(JSON.stringify({ op: 'revoked', ch: channel }))
  await expect(page.getByRole('heading', { name: 'Welcome, Casey' })).toBeVisible()
  await expect(page.getByText('✅ Ready after reconnect.')).toHaveCount(0)
  await expect(conversations.getByRole('link', { name: 'Research planning' })).toHaveCount(0)
})

test('displays provider quotas and updates models and usage limits', async ({ page }, testInfo) => {
  const { toggles } = await installWorkspace(page)
  await page.goto('/settings/providers')
  await expect(page.getByRole('heading', { name: 'DeepSeek Lab' })).toBeVisible()
  await page.getByRole('navigation', { name: 'Models' }).getByRole('link', { name: 'Models' }).click()
  const modelToggle = page.getByRole('checkbox', { name: `Enabled · ${model} · DeepSeek Lab` })
  await expect(modelToggle).toBeChecked()
  await modelToggle.click()
  await expect(modelToggle).not.toBeChecked()
  expect(toggles).toEqual([`/v1/models/${accountId}/${model}`])
  await page.getByRole('navigation', { name: 'Models' }).getByRole('link', { name: 'Usage' }).click()
  await expect(page.getByRole('heading', { name: 'Provider quotas' })).toBeVisible()
  await expect(page.getByRole('progressbar', { name: 'Rolling 5 hours' })).toHaveAttribute('value', '38')
  await expect(page.getByText('50 CNY', { exact: true })).toBeVisible()
  await expect(page.getByRole('list', { name: /Today in/ }).getByRole('listitem')).toHaveCount(24)
  await page.getByLabel('Group by').selectOption('model')
  await expect(page.getByRole('rowheader', { name: model })).toBeVisible()
  await expect(page.getByText('0.08 USD', { exact: true })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('workspace-usage.png'), fullPage: true })
  await page.getByRole('button', { name: 'Add limit' }).click()
  await page.getByLabel('Name', { exact: true }).fill('Daily model budget')
  await page.getByLabel('Limit amount').fill('15')
  await page.getByRole('combobox', { name: 'Scope', exact: true }).selectOption('account')
  await page.getByRole('combobox', { name: 'Account', exact: true }).selectOption(accountId)
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Daily model budget', { exact: true })).toBeVisible()
})

test('requires an explicit save to turn hosted fallback on and off', async ({ page }) => {
  await installWorkspace(page)
  const target = { account_id: id(91), model: 'fixture-openai-snapshot' }
  const settings: Schemas['HostedSettingsReply'] = {
    available: true, selection: null, version: 0, candidates: [target],
    daily_limit_microusd: 500_000, used_or_reserved_microusd: 125_000,
  }
  const writes: Schemas['HostedSettingsBody'][] = []
  await page.route('**/v1/routing/background/hosted-fallback', async (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON() as Schemas['HostedSettingsBody']
      expect(route.request().headers()['x-csrf-token']).toBe('fixture-csrf')
      expect(body.version).toBe(settings.version)
      writes.push(body)
      settings.selection = body.selection
      settings.version += 1
    }
    await route.fulfill({ json: settings })
  })

  await page.goto('/settings/models')
  const section = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Hosted fallback' }) })
  const picker = section.getByRole('combobox', { name: 'Fallback model' })
  const save = section.getByRole('button', { name: 'Save', exact: true })
  await expect(picker).toHaveValue('')
  await expect(section.getByText(/\$0\.125 of \$0\.50/)).toBeVisible()
  await picker.selectOption(`${target.account_id}|${target.model}`)
  expect(writes).toEqual([])
  await save.click()
  await expect(save).toHaveCount(0)
  await page.reload()
  await expect(picker).toHaveValue(`${target.account_id}|${target.model}`)
  await picker.selectOption('')
  await save.click()
  await expect(save).toHaveCount(0)
  await page.reload()
  await expect(picker).toHaveValue('')
  expect(writes).toEqual([{ version: 0, selection: target }, { version: 1, selection: null }])
})

test('mobile conversation fits the viewport and passes serious accessibility checks', async ({ page }, testInfo) => {
  await installWorkspace(page)
  await page.setViewportSize({ width: 393, height: 852 })
  await page.goto(`/c/${chatId}`)
  await expect(page.getByText(prompt)).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Message your bot or start a task' })).toBeInViewport()
  await expect(page.getByRole('navigation', { name: 'Workspace' }).getByRole('link', { name: 'Tasks' })).toBeInViewport()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.screenshot({ path: testInfo.outputPath('workspace-mobile.png') })
})
