import { createHash } from 'node:crypto'
import { documentsFixture } from './document-fixtures'
import { sampleScroll } from './scroll-sample'
import { sampleShortcut } from './shortcut-sample'
import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import type { Page, WebSocketRoute } from '@playwright/test'
import type { components } from '../src/api/schema'
import { mappedPdf, redPixel, sampleNotebook, samplePdf, sampleSheet, scanPdf } from './viewer-fixtures'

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
    title, description: '', status: 'running', has_device_job: false, progress: { percent: 35 }, priority: 0,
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
      for (const { name } of request.channels) route.send(JSON.stringify({ op: 'subscribed', ch: name, seq: name === 'transfers' ? undefined : 'cursor-0' }))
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

async function installMemory(page: Page) {
  await installWorkspace(page)
  await page.route('**/v1/features', (route) => route.fulfill({ json: { workspace: true, memory: true } }))
  const seed: Schemas['MemoryReply'] = {
    ...base, id: id(61), owner_kind: 'user', owner_id: user, scope_id: `user:${user}`,
    kind: 'preference', content: 'Use a short summary before the detailed analysis.', summary: null,
    tier: 'confirmed', confidence: 1, importance: 0.6, trust: 'trusted', provenance: { kind: 'user' },
    status: 'active', episode_id: id(80), valid_until: null, last_used_at: now, use_count: 3, feedback: 0,
  }
  let rows: Schemas['MemoryReply'][] = [seed,
    { ...seed, id: id(62), kind: 'decision', scope_id: bot.scope_id, content: 'Evaluate Nebula on the validation split.', tier: 'observed' },
    { ...seed, id: id(63), kind: 'fact', content: 'The team meets on Tuesdays.', tier: 'tentative', trust: 'untrusted' },
    { ...seed, id: id(64), kind: 'procedure', content: 'Export the results as a CSV file.', tier: 'confirmed' },
  ]
  let pending = true
  let conflict = true
  const paths: string[] = []
  const piece = { id: seed.id, block: 'recalled', kind: 'preference', score: 0.865, tokens: 14 }
  await page.route('**/v1/runs/*/context', (route) => route.fulfill({
    json: { run_id: id(90), blocks: [piece], tokens: 38, created_at: now },
  }))
  await page.route('**/v1/episodes/*', (route) => route.fulfill({
    json: { id: id(80), summary: 'Report format', source_kind: 'conversation', messages: [
      { id: id(81), role: 'user', text: 'Start my reports with a summary.', trust: 'trusted', created_at: now },
      { id: id(82), role: 'bot', text: 'Unrelated content', trust: 'internal', created_at: now },
    ] },
  }))
  await page.route(/\/v1\/memory(?:\/|\?|$)/, async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    paths.push(path)
    const reply = (json: unknown, status = 200) => route.fulfill({ json, status })
    if (request.method() !== 'GET') expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (path === '/v1/memory/browse') {
      const input = request.postDataJSON() as Schemas['BrowseBody']
      expect(new URL(request.url()).search).toBe('')
      return reply({ items: rows.filter((item) => item.status === input.status
        && (!input.tier || item.tier === input.tier) && (!input.kind || item.kind === input.kind) && (!input.scope || input.scope === item.scope_id)
        && item.content.toLowerCase().includes(input.text.toLowerCase())), next_cursor: null })
    }
    if (path === '/v1/memory/questions') return reply(pending ? [{
      id: id(70), existing_memory_id: seed.id, existing_text: seed.content, proposed_text: 'Use a detailed outline.',
      action: 'supersede', episode_id: id(80), created_at: now,
    }] : [])
    if (path === `/v1/memory/questions/${id(70)}`) {
      expect(request.postDataJSON()).toEqual({ answer: 'keep_old' })
      pending = false
      return route.fulfill({ status: 204 })
    }
    if (path === `/v1/memory/lineage/${id(71)}/undo`) {
      expect(new URL(request.url()).searchParams.get('target')).toBe('change')
      rows = rows.filter((item) => item.id !== seed.id)
      return route.fulfill({ status: 204 })
    }
    if (path === '/v1/memory') {
      const input = request.postDataJSON() as Schemas['RememberBody']
      expect(request.headers()['idempotency-key']).toBeTruthy()
      rows.unshift({ ...seed, ...input, id: id(65) })
      return reply(rows[0], 201)
    }
    const item = rows.find((item) => path === `/v1/memory/${item.id}`)
    if (!item) return reply({ error: { code: 'not_found' } }, 404)
    if (request.method() === 'PATCH') {
      expect(request.postDataJSON()).toMatchObject({ version: item.version })
      if (conflict) {
        item.version++
        item.content = "Revised in another tab"
        conflict = false
        return reply({ error: { code: 'version_conflict' } }, 409)
      }
      item.content = (request.postDataJSON() as { content: string }).content
      item.version++
      return reply(item)
    }
    return reply({ ...item, latest_use: { ...piece, run_id: id(90), created_at: now }, lineage: [
      { id: id(71), memory_id: item.id, operation: 'add', actor: { kind: 'writer' }, episode_id: id(80), created_at: now,
        before: null, after: { version: 1, content: item.content }, evidence: [{ message_id: id(81) }] },
    ] })
  })
  return paths
}

test('memory panel shows cited evidence, context, scoped search and version conflicts', async ({ page }, testInfo) => {
  await installMemory(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/memory')
  const detail = page.getByRole('article', { name: 'Memory details' })
  await expect(detail.getByText(/Relevance 0.865/)).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('memory.png') })
  await detail.getByText('View source', { exact: false }).click()
  await expect(detail.getByText('Start my reports with a summary.')).toBeVisible()
  await expect(detail.getByText('Unrelated content')).toHaveCount(0)
  await detail.getByText('Inspect context').click()
  await expect(detail.getByText('38 tokens in this context')).toBeVisible()
  await page.getByLabel('Tier', { exact: true }).selectOption('tentative')
  await expect(page.getByRole('button', { name: /The team meets on Tuesdays.*Untrusted source/ })).toBeVisible()
  await page.getByLabel('Tier', { exact: true }).selectOption('')
  await page.getByPlaceholder('Search memories').fill('nebula')
  await expect(detail.getByRole('heading', { name: /Evaluate Nebula/ })).toBeVisible()
  await page.getByLabel('Scope', { exact: true }).selectOption(`user:${user}`)
  await expect(page.getByText('No matching memories.')).toBeVisible()
  await page.getByLabel('Scope', { exact: true }).selectOption('')
  await detail.getByRole('button', { name: 'Edit' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('textbox').fill('Keep my draft')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  await expect(dialog.getByRole('textbox')).toHaveValue('Keep my draft')
  await dialog.getByText('Cancel').click()
  await expect(page.getByText('No matching memories.')).toBeVisible()
  await page.getByPlaceholder('Search memories').fill('Revised')
  await detail.getByRole('button', { name: 'Edit' }).click()
  await dialog.getByRole('textbox').fill('Revised evaluation of Nebula in July.')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(detail.getByRole('heading', { name: 'Revised evaluation of Nebula in July.' })).toBeVisible()
  await page.getByRole('button', { name: /Review/ }).click()
  await page.getByText('Keep the current version').click()
  await expect(page.getByText('No changes need your review.')).toBeVisible()
  await page.getByRole('button', { name: 'All memories' }).click()
  await page.getByRole('button', { name: 'Clear search' }).click()
  await page.getByRole('button', { name: 'Add memory' }).click()
  await dialog.getByRole('textbox').fill('Always include references.')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(detail.getByRole('heading', { name: 'Always include references.' })).toBeVisible()
})

test('memory weekly digest respects the viewer preference and confirms undo on mobile', async ({ page }, testInfo) => {
  const paths = await installMemory(page)
  await page.setViewportSize({ width: 393, height: 852 })
  await page.goto('/')
  await page.getByRole('link', { name: 'Your weekly memory digest is ready' }).click()
  await expect(page.getByText('New active memories from the last seven days')).toBeVisible()
  await page.getByLabel('Show weekly reminders in this browser').uncheck()
  await expect(page.getByRole('link', { name: 'Memory', exact: true })).toBeInViewport()
  await page.screenshot({ path: testInfo.outputPath('memory-mobile.png') })
  const row = page.getByRole('listitem').filter({ hasText: 'Use a short summary' })
  await row.getByRole('button', { name: 'Undo', exact: true }).click()
  await page.getByRole('dialog').getByText('Cancel').click()
  expect(paths.some((path) => path.endsWith('/undo'))).toBe(false)
  await row.getByRole('button', { name: 'Undo', exact: true }).click()
  await page.getByRole('dialog').getByText('Confirm', { exact: true }).click()
  await expect(row).toHaveCount(0)
  await page.getByRole('button', { name: /Evaluate Nebula/ }).click()
  await expect(page.getByText('Why was this used?')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.getByRole('button', { name: 'Back to list' }).click()
  await page.reload()
  await expect(page.getByLabel('Show weekly reminders in this browser')).not.toBeChecked()
  await page.goto('/')
  await expect(page.getByRole('link', { name: 'Memory', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Your weekly memory digest is ready' })).toHaveCount(0)
})

test('memory evaluations add, run, export and remove personal cases', async ({ page }, testInfo) => {
  await installMemory(page)
  const question = 'How do I structure a report?'
  const cases: Schemas['EvaluationCase'][] = []
  const runs: Schemas['EvaluationStatus'][] = [{
    id: id(94), trigger: 'nightly', started_at: new Date(Date.now() - 3600000).toISOString(), ended_at: null,
    delayed: true, metrics: { hits: 0, positive: 0, negative: 0, false_hits: 0, independent: 0, independent_hits: 0 },
  }]
  await page.route(/\/v1\/evals\//, async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const reply = (json: unknown, status = 200) => route.fulfill({ json, status })
    expect(request.url()).not.toContain('report')
    if (request.method() === 'GET') {
      if (url.pathname.endsWith('/signals')) return reply({
        uses: 40, wrong: 1, questions: 30, questions_median: 1, contexts: 20, tokens_latest: 1200, tokens_median: 948,
      } satisfies Schemas['EvaluationSignals'])
      if (url.pathname.endsWith('/runs')) return reply(runs)
      return reply({ items: cases, before: null, owner_id: user })
    }
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    expect(request.headers()['idempotency-key']).toBeTruthy()
    if (request.method() === 'DELETE') {
      expect(url.pathname).toBe(`/v1/evals/cases/${id(95)}`)
      cases.length = 0
      return route.fulfill({ status: 204 })
    }
    if (url.pathname.endsWith('/runs')) {
      expect(request.postDataJSON()).toEqual({ suite: 'personal' })
      runs.unshift({ id: id(96), trigger: 'manual', started_at: now, ended_at: now, delayed: false,
        metrics: { hits: 1, positive: 1, negative: 0, false_hits: 0, independent: 1, independent_hits: 1 } })
      return reply({ id: id(96) }, 202)
    }
    expect(request.postDataJSON()).toEqual({ memory_id: id(61), query: question })
    cases.push({ id: id(95), memory_id: id(61), scope_id: `user:${user}`, query: question, created_at: now, created_from: 'user' })
    return reply({ id: id(95) }, 201)
  })
  await page.goto('/memory')
  await page.getByText('Add a recall test', { exact: true }).click()
  await page.getByLabel('Which question should bring up this memory?').fill(question)
  await page.getByRole('button', { name: 'Save test' }).click()
  await expect(page.getByText('Added to your evaluation cases.')).toBeVisible()
  await page.getByRole('button', { name: 'Evaluation', exact: true }).click()
  await expect(page).toHaveURL(/view=evaluation/)
  await expect(page.getByText(question)).toBeVisible()
  await expect(page.getByText('2.5%', { exact: true })).toBeVisible()
  await expect(page.getByText('948', { exact: true })).toBeVisible()
  await expect(page.getByText(/No result after 5 minutes/)).toBeVisible()
  await page.getByRole('button', { name: 'Refresh results' }).click()
  await page.getByRole('button', { name: 'Run evaluation' }).click()
  await expect(page.getByText('100%', { exact: true })).toBeVisible()
  await expect(page.getByText('Distinct queries still needed for assessment · 99')).toBeVisible()
  await expect(page.getByText('Met the 80% target')).toHaveCount(0)
  const confirm = page.getByRole('dialog').getByRole('button', { name: 'Confirm' })
  await page.getByRole('button', { name: 'Export JSON' }).click()
  const download = page.waitForEvent('download')
  await confirm.click()
  const file = await download
  expect(file.suggestedFilename()).toBe('mantle-personal-cases.json')
  const chunks: Buffer[] = []
  for await (const chunk of await file.createReadStream()) chunks.push(chunk as Buffer)
  expect(JSON.parse(Buffer.concat(chunks).toString())).toEqual(cases)
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('memory-evaluation.png') })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.getByRole('button', { name: 'Remove test' }).click()
  await confirm.click()
  await expect(page.getByText(question)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Run evaluation' })).toBeDisabled()
  await expect(page.getByText('100%', { exact: true })).toBeVisible()
})

test('memory remains unavailable on M2 servers', async ({ page }) => {
  await installWorkspace(page)
  await page.goto('/memory')
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('link', { name: 'Memory', exact: true })).toHaveCount(0)
})

test.describe('Chinese memory panel', () => {
  test.use({ locale: 'zh-CN' })
  test('memory review deep link and keyboard navigation', async ({ page }, testInfo) => {
    await installMemory(page)
    await page.goto('/memory/review')
    await expect(page.getByText('请确认是否修改这条记忆。')).toBeVisible()
    await page.getByRole('button', { name: '全部记忆' }).press('Enter')
    await expect(page.getByRole('heading', { name: '为何使用这条记忆？' })).toBeVisible()
    await expect(page.getByText('未经信任的来源', { exact: false })).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath('memory-zh.png') })
    await page.setViewportSize({ width: 360, height: 740 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.getByRole('button', { name: /The team meets on Tuesdays/ }).click()
    await expect(page.getByRole('button', { name: '返回列表' })).toBeVisible()
  })
})

test('import history requires verification and keeps the sample selection through undo', async ({ page }, testInfo) => {
  await installMemory(page)
  const project = `user:${user}/project:research`
  const stats = { conversations: 0, messages: 0, episodes: 0, documents: 0, memories: 0, extractive: 0 }
  const job: Schemas['ImportJob'] = {
    id: id(97), status: 'preview', version: 2, created_at: now, updated_at: now, stats,
    preview: {
      recipe: 'chatgpt', first: now, last: now, projects: ['lab'], estimated_seconds: 60,
      sample: ['Nebula report', 'Excluded thread'].map((title, i) => ({
        original_id: String(i), title, project: 'lab', at: now, messages: 2,
      })),
      totals: { ...stats, conversations: 2, messages: 4, skipped: { unknown_fields: 1 } },
    },
  }
  let verified = false
  await page.route('**/v1/scopes?**', (route) => route.fulfill({
    json: { items: [{ kind: 'project', status: 'active', id: project, title: 'Astronomy' }], next_cursor: null },
  }))
  await page.route('**/v1/auth/step-up', (route) => {
    verified = true
    return route.fulfill({ status: 204 })
  })
  await page.route(/\/v1\/imports(?:\/|\?|$)/, (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() !== 'GET') expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (url.pathname === '/v1/imports') {
      if (request.method() === 'GET') return route.fulfill({ json: [] })
      expect(verified).toBe(true)
      expect(request.headers()['content-type']).toMatch(/^multipart\/form-data; boundary=/)
      return route.fulfill({ status: 201, json: { job, duplicate: false } })
    }
    if (request.method() === 'DELETE') {
      expect(url.searchParams.get('version')).toBe(String(job.version))
      job.status = 'undone'
      job.version++
    } else if (request.method() === 'POST') {
      const options = { projects: { lab: project }, exclude: ['1'], since: '2024-01-01T00:00:00.000Z', until: null }
      expect(request.postDataJSON()).toEqual({ ...options, version: job.version })
      if (url.pathname.endsWith('/sample')) job.options = options
      else job.status = 'done'
      job.stats = { ...stats, conversations: 1, messages: 2, episodes: 1 }
      job.version++
    }
    return route.fulfill({ json: job })
  })
  await page.goto('/imports')
  await page.locator('input[type="file"]').setInputFiles({
    name: 'history.zip', mimeType: 'application/zip', buffer: Buffer.from('fixture'),
  })
  await page.getByRole('button', { name: 'Upload for preview' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.locator('input[type=password]').fill('fixture')
  await dialog.locator('input[type=password]').press('Enter')
  await expect(page.getByText('Nebula report')).toBeVisible()
  await page.getByRole('combobox', { name: /lab/ }).selectOption({ label: 'Astronomy' })
  await page.getByRole('checkbox', { name: /Excluded thread/ }).uncheck()
  await page.getByLabel('From', { exact: true }).fill('2024-01-01')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: testInfo.outputPath('imports-mobile.png'), fullPage: true })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.getByRole('button', { name: 'Try up to 20 conversations' }).click()
  await expect(page.getByRole('checkbox')).toHaveCount(0)
  await page.getByRole('button', { name: 'Import remaining data' }).click()
  await expect(page.getByText('Completed', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Remove imported data' }).click()
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Data removed', { exact: true })).toBeVisible()
})

test('Octopus source check binds a completed import and requires a personal confirmation', async ({ page }, testInfo) => {
  await installMemory(page)
  const jobId = id(89)
  const stats = { conversations: 1, messages: 2, episodes: 1, documents: 3, memories: 2, extractive: 0 }
  const job: Schemas['ImportJob'] = {
    id: jobId, status: 'done', version: 6, created_at: now, updated_at: now, stats,
    preview: { recipe: 'octopus', projects: [], first: now, last: now, estimated_seconds: 30, totals: stats, sample: [] },
  }
  const content = 'I prefer concise weekly reports.'
  const row = { original_id: 'atom-' + 'b'.repeat(64), content_sha256: 'a'.repeat(64) }
  const report = { format: 'mantle-octopus-review/v1', ...stats, namespaces: 1, shared_skipped: 1, other_store: 0,
    invalid: 0, redacted: 1, source_sha256: 'c'.repeat(64), manual: [{ ...row, action: 'user_edit' }] }
  let confirmed = false
  let checks = 0
  await page.route('**/v1/imports/' + jobId, (route) => route.fulfill({ json: job }))
  await page.route('**/v1/imports/' + jobId + '/octopus-review', (route) => {
    const request = route.request()
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    expect(request.postDataJSON()).toEqual({ source_sha256: report.source_sha256, candidates: [row] })
    checks++
    return route.fulfill({ json: confirmed ? [] : [{ original_id: row.original_id, memory_id: id(82), content, version: 3 }] })
  })
  await page.route('**/v1/memory/' + id(82), (route) => {
    expect(route.request().method()).toBe('PATCH')
    expect(route.request().postDataJSON()).toEqual({ content, version: 3 })
    confirmed = true
    return route.fulfill({ json: { tier: 'confirmed' } })
  })
  await page.goto('/imports/' + jobId)
  const input = page.getByLabel('Choose review file')
  const choose = (value: unknown) => input.setInputFiles({
    name: 'review.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(value)),
  })
  await choose({ ...report, manual: [...report.manual, ...report.manual] })
  await expect(page.getByRole('alert')).toContainText('valid Octopus review report')
  expect(checks).toBe(0)
  await choose(report)
  await expect(page.getByText(content, { exact: true })).toBeVisible()
  await expect(page.getByText(/fingerprint and preview counts match/)).toBeVisible()
  await page.setViewportSize({ width: 375, height: 812 })
  await page.screenshot({ path: testInfo.outputPath('octopus-mobile.png'), fullPage: true })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.getByRole('button', { name: 'Confirm as my own' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText(content)
  expect(confirmed).toBe(false)
  await dialog.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(page.getByText('Memory confirmed.')).toBeVisible()
  await expect(page.getByText(/No matching tentative memory/)).toBeVisible()
  expect(confirmed).toBe(true)
})


const labScope = 'user:' + user + '/project:vision'
async function installLayouts(page: Page) {
  const live = await installWorkspace(page)
  await page.route('**/v1/documents?**', (route) => route.fulfill({ json: { items: [], next_cursor: null } }))
  const rows: Schemas['LayoutReply'][] = []
  await page.route('**/v1/features', (route) => route.fulfill({ json: { workspace: true, layouts: true } }))
  await page.route('**/v1/scopes?**', (route) => route.fulfill({ json: {
    items: [{ kind: 'project', id: labScope, status: 'active', title: 'Vision' }], next_cursor: null,
  } }))
  await page.route('**/v1/bots', (route) => route.fulfill({ json: [{ ...bot, role: 'Lab', projects: [labScope] }] }))
  await page.route('**/v1/experiment-projects', (route) => route.fulfill({ json: [] }))
  await page.route('**/v1/experiments?**', (route) => route.fulfill({ json: { items: [], next_cursor: null } }))
  await page.route('**/v1/devices*', (route) => route.fulfill({ json: { items: [], next_cursor: null } }))
  await page.route('**/v1/layouts**', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() === 'GET') {
      return route.fulfill({ json: { items: rows.filter((row) => row.scope_id === url.searchParams.get('scope_id')), next_cursor: null } })
    }
    expect(request.headers()['idempotency-key']).toBeTruthy()
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    const index = rows.findIndex((row) => url.pathname.endsWith(row.id))
    if (request.method() === 'DELETE') {
      expect(url.searchParams.get('version')).toBe(String(rows[index]?.version))
      rows.splice(index, 1)
      return route.fulfill({ status: 204 })
    }
    const draft = request.postDataJSON() as Schemas['ReplaceLayout']
    const old = rows[index]
    if (old && draft.version !== old.version) return route.fulfill({ status: 409, json: { error: { code: 'version_conflict' } } })
    const row = { ...draft, updated_at: now, scope_id: draft.scope_id ?? null, id: old?.id ?? id(91 + rows.length), version: (old?.version ?? 0) + 1 }
    if (old) rows[index] = row
    else rows.push(row)
    return route.fulfill({ json: row, status: old ? 200 : 201 })
  })
  return { ...live, rows }
}

test('command palette mixes navigation and results and keeps actions local', async ({ page }, testInfo) => {
  await installLayouts(page)
  const terms: string[] = []
  await page.route('**/v1/search?**', (route) => {
    const params = new URL(route.request().url()).searchParams
    const q = params.get('q') ?? ''
    terms.push(q)
    expect(params.getAll('kinds')).toEqual(['record', 'message', 'file', 'task', 'bot', 'user'])
    return route.fulfill({ json: { partial: true, timed_out: ['file'], items: [
      { kind: 'message', id: question.id, title: 'Library planning', snippet: prompt, updated_at: now,
        scope_id: 'user:' + user, conversation_id: chatId },
      { kind: 'record', id: id(712), title: 'Library research', snippet: 'Project records', updated_at: now, scope_id: labScope },
    ] } })
  })
  await page.goto('/workspace')
  await expect(page.getByText(prompt)).toBeVisible()
  await page.keyboard.press('Control+k')
  const dialog = page.getByRole('dialog', { name: 'Global search' })
  const input = dialog.getByRole('combobox')
  await expect(input).toBeFocused()
  await input.fill('>new')
  await expect(dialog.getByRole('option')).toHaveCount(2)
  await input.press('ArrowDown')
  await expect(dialog.getByRole('option', { selected: true })).toHaveText('New bot')
  await input.press('ArrowUp')
  await input.press('Enter')
  await expect(page.getByRole('dialog', { name: 'New conversation' })).toBeVisible()
  await page.keyboard.press('Escape')
  expect(terms).toEqual([])
  await page.getByRole('button', { name: 'Global search' }).click()
  await input.fill('Library')
  await expect(dialog.getByRole('option')).toHaveCount(3)
  await expect(dialog.getByRole('status')).toContainText('Timed out in File')
  await page.screenshot({ path: testInfo.outputPath('command-palette.png') })
  await input.press('ArrowDown')
  await input.press('Enter')
  await expect(page).toHaveURL(new RegExp('/c/' + chatId + '.*focus=' + question.id))
  await expect(page.locator('[data-target=true]')).toContainText(prompt)
  expect(terms).toEqual(['Library'])
})

test('command palette scopes queries, ignores stale replies and opens a file by id', async ({ page }, testInfo) => {
  await installLayouts(page)
  const entry = { ...base, id: id(612), name: 'progress.md', scope_id: labScope, kind: 'file', parent_id: id(613),
    tags: [], current_version_id: id(614), deleted_at: null, url: null, provenance: {}, trust: 'untrusted' }
  const seen: string[][] = []
  let release = () => {}
  const hold = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/v1/search?**', async (route) => {
    const query = new URL(route.request().url()).searchParams
    const text = query.get('q')
    seen.push(query.getAll('kinds'))
    if (text === 'draft') await hold
    const kind = text === 'draft' ? 'task' : text === 'team' ? 'user' : 'file'
    const result = { kind, id: entry.id, title: kind === 'file' ? entry.name : text,
      scope_id: labScope, snippet: '', updated_at: now, path: kind === 'file' ? '/Notes/progress.md' : null }
    await route.fulfill({ json: { partial: false, items: [result] } })
  })
  await page.route('**/v1/library/**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/versions')) return route.fulfill({ json: { items: [], next_cursor: null } })
    expect(path).toBe('/v1/library/' + entry.id)
    return route.fulfill({ json: entry })
  })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/workspace')
  await page.getByRole('button', { name: 'Global search' }).click()
  const dialog = page.getByRole('dialog', { name: 'Global search' })
  const input = dialog.getByRole('combobox')
  await input.fill('#draft')
  await expect.poll(() => seen.length).toBe(1)
  await input.fill('@team')
  await expect(dialog.getByRole('option')).toContainText('team')
  release()
  await dialog.getByRole('option').click()
  await expect(dialog.getByText('Group member')).toBeVisible()
  await input.fill('/Notes/progress')
  await expect(dialog.getByRole('option')).toContainText('/Notes/progress.md')
  expect(seen).toEqual([['task'], ['bot', 'user'], ['file']])
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await page.screenshot({ path: testInfo.outputPath('command-palette-mobile.png') })
  await input.press('Enter')
  await expect(page.getByRole('heading', { name: entry.name })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Preview', exact: true })).toBeVisible()
  expect(page.url()).not.toContain('progress')
})

test('command palette rechecks read-only records and opens tasks outside the list', async ({ page }) => {
  await installLayouts(page)
  const shared = { id: id(713), title: 'Team agreement', scope_id: 'group:' + id(901), trust: 'untrusted',
    type: 'note', body: { text: 'Only members can read this' }, updated_at: now }
  const task = { ...base, id: id(714), title: 'Scheduled export', bot_id: botId, scope_id: 'user:' + user,
    conversation_id: chatId, description: 'Export all rows', progress: {}, status: 'queued', priority: 0 }
  let outcome = 'available'
  await page.route('**/v1/search?**', (route) => {
    const requested = new URL(route.request().url()).searchParams.getAll('kinds')
    const item = requested.includes('task') && requested.length === 1
      ? { ...task, kind: 'task' } : { ...shared, kind: 'record', record_type: 'note' }
    return route.fulfill({ json: { items: [{ ...item, body: undefined, snippet: '' }] } })
  })
  await page.route('**/v1/records/' + shared.id, (route) => {
    expect(route.request().method()).toBe('GET')
    if (outcome === 'revoked') return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
    return route.fulfill({ json: outcome === 'moved' ? { ...shared, scope_id: labScope } : shared })
  })
  await page.route('**/v1/tasks/' + task.id, (route) => route.fulfill({ json: task }))
  await page.goto('/workspace')
  await page.getByRole('button', { name: 'Global search' }).click()
  const dialog = page.getByRole('dialog', { name: 'Global search' })
  const input = dialog.getByRole('combobox')
  await input.fill('agreement')
  const record = dialog.getByRole('option', { name: /Team agreement/ })
  await expect(record).toContainText('Untrusted source')
  await record.click()
  await expect(dialog.getByText(shared.body.text)).toBeVisible()
  await expect(dialog.getByText(/Read-only record/)).toBeVisible()
  for (const state of ['moved', 'revoked']) {
    outcome = state
    await dialog.getByRole('button', { name: 'Back to list' }).click()
    await record.click()
    await expect(dialog.getByText(/no longer available/)).toBeVisible()
    await expect(dialog.getByText(shared.body.text)).toHaveCount(0)
  }
  await input.fill('#export')
  await dialog.getByRole('option', { name: /Scheduled export/ }).click()
  await expect(page).toHaveURL(new RegExp('/tasks.*focus=' + task.id))
  await expect(page.getByRole('heading', { name: task.title })).toBeVisible()
})

test('command palette opens a personal note in its original panel', async ({ page }) => {
  const { note } = await installPanels(page)
  await page.route('**/v1/search?**', (route) => route.fulfill({ json: { items: [{
    kind: 'record', id: note.id, title: note.title, record_type: 'note', snippet: '', trust: note.trust,
    scope_id: note.scope_id, updated_at: now,
  }] } }))
  await page.goto('/workspace')
  await page.getByRole('button', { name: 'Global search' }).click()
  await page.getByRole('combobox', { name: 'Global search' }).fill('Field notes')
  await page.getByRole('option', { name: /Field notes/ }).click()
  await expect(page.locator('article')).toContainText('Field notes')
  expect(decodeURIComponent(page.url())).toContain('/p/documents:' + note.id)
  await expect(page.locator('img[src="private.jpg"]')).toHaveCount(0)
})

test('command palette includes enabled memory and opens one mobile detail', async ({ page }) => {
  await installMemory(page)
  await page.route('**/v1/features', (route) => route.fulfill({ json: { workspace: true, layouts: true, memory: true } }))
  await page.route('**/v1/search?**', (route) => {
    expect(new URL(route.request().url()).searchParams.getAll('kinds')).toEqual([])
    return route.fulfill({ json: { items: [{ id: id(63), kind: 'memory', title: 'Tuesday',
      scope_id: 'user:' + user, updated_at: now, snippet: '', trust: 'untrusted' }] } })
  })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/tasks')
  await page.getByRole('button', { name: 'Global search' }).click()
  await page.getByRole('combobox', { name: 'Global search' }).fill('Tuesday')
  await page.getByRole('option', { name: /Tuesday/ }).click()
  await expect(page.getByRole('heading', { name: 'The team meets on Tuesdays.' })).toBeVisible()
  const back = page.getByRole('button', { name: 'Back to list' })
  await expect(back).toHaveCount(1)
  await back.click()
  await expect(page).toHaveURL(/\/memory$/)
})

test('command palette locates distant messages directly and rejects a neighboring row', async ({ page }) => {
  await installLayouts(page)
  const latest = Array.from({ length: 40 }, (_, i) => ({
    ...question, id: id(i + 900), content: [{ type: 'text', text: 'Recent message ' + i }],
  }))
  const old = { ...question, id: id(456), content: [{ type: 'text', text: 'First design decision' }] }
  const cursors: string[] = []
  await page.route('**/v1/conversations/' + chatId + '/messages?**', (route) => {
    const params = new URL(route.request().url()).searchParams
    const before = params.get('before')
    if (!before) return route.fulfill({ json: latest })
    cursors.push(before)
    expect(params.get('limit')).toBe('1')
    return route.fulfill({ json: [old] })
  })
  await page.goto('/c/' + chatId + '?focus=' + old.id)
  await expect(page.locator('[data-target=true]')).toContainText('First design decision')
  expect(cursors[0]).toBe(id(457))
  await page.goto('/c/' + chatId + '?focus=' + id(457))
  await expect(page.getByText('This item is no longer available.')).toBeVisible()
  await expect(page.getByText('First design decision')).toHaveCount(0)
  expect(cursors).toContain(id(458))
})

test('layouts split, merge, resize, save, restore, conflict and delete', async ({ page }, testInfo) => {
  const { rows, sockets } = await installLayouts(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.getByText(prompt)).toBeVisible()
  await expect.poll(() => sockets.some((s) => s.subscribed.some((item) => item.name === 'conversation:' + chatId))).toBeTruthy()
  const panes = page.locator('[data-panel]')
  const tab = (id: string) => page.locator('[data-tab="' + id + '"]')
  const separator = page.getByRole('separator', { name: 'Resize panels' })
  await expect(panes).toHaveCount(3)
  await expect(separator).toHaveCount(2)
  await page.screenshot({ path: testInfo.outputPath('layouts-desktop.png') })
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  const bar = separator.first()
  await bar.press('ArrowLeft')
  await expect(bar).toHaveAttribute('aria-valuenow', '53')
  const handle = await bar.boundingBox()
  if (!handle) throw new Error('Missing divider')
  await page.mouse.move(handle.x + 3, handle.y + 80)
  await page.mouse.down()
  await page.mouse.move(handle.x + 40, handle.y + 80, { steps: 6 })
  await page.mouse.up()
  await expect(bar).not.toHaveAttribute('aria-valuenow', '53')
  await tab('overview').getByRole('button', { name: 'Overview', exact: true }).dblclick()
  await expect(page.getByRole('button', { name: 'Restore' })).toBeVisible()
  await page.getByRole('button', { name: 'Restore' }).click()
  await tab('overview').dragTo(tab('tasks'))
  await expect(panes).toHaveCount(2)
  await tab('tasks').dragTo(page.locator('[data-panel=overview]'), { targetPosition: { x: 5, y: 80 } })
  await expect(panes).toHaveCount(3)
  await tab('usage').getByRole('button', { name: 'Close Usage' }).click()
  await page.getByRole('button', { name: 'Panels', exact: true }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Usage' }).click()
  await expect(page.getByText('OpenCode Go').first()).toBeVisible()
  const save = page.getByRole('button', { name: 'Save layout' })
  const dialog = page.getByRole('dialog')
  await save.click()
  await dialog.getByLabel('Layout name').fill('Writing')
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog).toBeHidden()
  expect(rows[0]?.name).toBe('Writing')
  await page.evaluate(() => localStorage.clear())
  await page.reload()
  await expect(page.locator('[data-panel=usage]')).toBeVisible()
  await expect(page.getByLabel('Switch layout')).toHaveValue(id(91))
  await save.click()
  await dialog.getByLabel('Layout name').fill('Focus')
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog).toBeHidden()
  expect(rows[0]?.version).toBe(2)
  const saved = rows[0]
  if (!saved) throw new Error('Missing saved layout')
  saved.version++
  await save.click()
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog.getByRole('alert')).toContainText('changed')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await page.reload()
  await page.getByRole('button', { name: 'Delete layout' }).click()
  await dialog.getByRole('button', { name: 'Delete layout' }).click()
  await expect(dialog).toBeHidden()
  expect(rows).toHaveLength(0)
})

test('tab menu pins, closes others and opens full screen; Mo opens resources and focus mode', async ({ page }, testInfo) => {
  await installLayouts(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.getByText(prompt)).toBeVisible()
  const panes = page.locator('[data-panel]')
  const tab = (id: string) => page.locator('[data-tab="' + id + '"]')
  await expect(panes).toHaveCount(3)
  await tab('tasks').getByRole('button', { name: 'Tasks', exact: true }).click({ button: 'right' })
  const menu = page.getByRole('menu', { name: 'Tab actions for Tasks' })
  await expect(menu.getByRole('menuitem').first()).toBeFocused()
  await menu.getByRole('menuitem', { name: 'Pin tab' }).click()
  await expect(menu).toBeHidden()
  await expect(tab('tasks')).toHaveAttribute('data-pinned', 'true')
  await expect(tab('tasks').getByRole('button', { name: 'Close Tasks' })).toHaveCount(0)
  await tab('usage').getByRole('button', { name: 'Usage', exact: true }).focus()
  await page.keyboard.press('Shift+F10')
  await expect(page.getByRole('menu', { name: 'Tab actions for Usage' }).getByRole('menuitem', { name: 'Close others' })).toBeDisabled()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
  await tab('tasks').getByRole('button', { name: 'Tasks', exact: true }).click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Close others' }).click()
  await expect(tab('usage')).toHaveCount(0)
  await tab('overview').getByRole('button', { name: 'Overview', exact: true }).click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Open full screen' }).click()
  await expect(panes).toHaveCount(1)
  await expect(page.getByRole('button', { name: 'Exit full screen (Esc)' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(panes).toHaveCount(3)

  await page.getByRole('button', { name: /^Mo: open shortcuts/ }).click()
  await page.getByRole('button', { name: 'Resources' }).click()
  const resources = page.getByRole('dialog', { name: 'Resources' })
  await expect(resources.getByText('DeepSeek Lab')).toBeVisible()
  await resources.getByRole('button', { name: 'Pin to top bar · Go Lab' }).click()
  await expect(page.locator('header').getByText('Go Lab')).toBeVisible()
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.screenshot({ path: testInfo.outputPath('mo-resources.png') })
  await page.keyboard.press('Escape')
  await expect(resources).toBeHidden()
  await page.getByRole('button', { name: 'Focus' }).click()
  await expect(page.getByRole('navigation', { name: 'Workspace', exact: true })).toBeHidden()
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('navigation', { name: 'Workspace', exact: true })).toBeVisible()
  await page.reload()
  await expect(tab('tasks')).toHaveAttribute('data-pinned', 'true')
  await expect(page.locator('header').getByText('Go Lab')).toBeVisible()
})

test('layouts project, bot, standalone links, restricted scope and mobile tabs', async ({ page }, testInfo) => {
  await installLayouts(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/workspace')
  await page.getByRole('link', { name: /Vision/ }).click()
  await expect(page.locator('[data-panel=experiments]')).toBeVisible()
  await expect(page.locator('[data-panel=experiments] h2')).toBeVisible()
  await expect(page.locator('[data-panel=devices] h1')).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('layouts-project.png') })
  const href = await page.getByRole('link', { name: 'Open Experiments separately' }).getAttribute('href')
  if (!href) throw new Error('Missing independent link')
  await page.goto(href)
  await expect(page.getByRole('navigation')).toHaveCount(0)
  await expect(page.getByText('Vision')).toBeVisible()
  await page.getByRole('link', { name: 'Open in Mantle' }).click()
  await expect(page.locator('[data-panel=experiments]')).toBeVisible()
  await page.locator('aside a').filter({ hasText: 'Researcher' }).last().click()
  await expect(page.getByText(prompt)).toBeVisible()
  await page.setViewportSize({ width: 393, height: 852 })
  await expect(page.locator('[data-panel]')).toHaveCount(1)
  await expect(page.getByRole('separator', { name: 'Resize panels' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Save layout' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Research planning', exact: true }).click()
  await expect(page.getByText(prompt)).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Message your bot or start a task' })).toBeInViewport()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.screenshot({ path: testInfo.outputPath('layouts-mobile.png') })
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(page.locator('[data-panel]')).toHaveCount(3)
  await page.goto('/p/tasks?scope=unknown')
  await expect(page.getByText(/panel is unavailable/)).toBeVisible()
  await expect(page.locator('[data-panel]')).toHaveCount(0)
  await page.goto('/p/memory')
  await expect(page.getByText(/panel is unavailable/)).toBeVisible()
  await page.goto('/p/chat:' + chatId + '?scope=' + encodeURIComponent(labScope))
  await expect(page.getByText(/panel is unavailable/)).toBeVisible()
  await expect(page.getByText(prompt)).toHaveCount(0)
})


test('layouts initializes a new account, follows nested projects and rechecks a default on return', async ({ page }) => {
  const { rows } = await installLayouts(page)
  const domain = 'user:' + user + '/domain:research'
  const nested = domain + '/project:nebula'
  let initialized = false
  await page.route('**/v1/scopes**', (route) => {
    const parent = new URL(route.request().url()).searchParams.get('parent')
    if (!parent) initialized = true
    if (!initialized) return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
    const items = parent === domain ? [{ id: nested, title: 'Nebula', kind: 'project', status: 'active' }]
      : [{ id: domain, kind: 'domain', status: 'active' }]
    return route.fulfill({ json: { items, next_cursor: null } })
  })
  await page.route('**/v1/conversations', (route) => route.fulfill({ json: [] }))
  await page.route('**/v1/bots', (route) => route.fulfill({ json: [] }))
  await page.goto('/workspace')
  await expect(page.getByRole('heading', { name: 'Welcome, Casey' })).toBeVisible()
  const scoped = page.waitForRequest((req) => {
    const url = new URL(req.url())
    return url.pathname === '/v1/tasks' && url.searchParams.get('scope') === nested
  })
  const project = page.getByRole('link', { name: 'Nebula' })
  await project.click()
  await scoped
  await expect(page.locator('[data-panel=overview]')).toBeVisible()
  await page.getByRole('link', { name: 'Personal workspace' }).click()
  await expect(page.getByRole('heading', { name: 'Welcome, Casey' })).toBeVisible()
  rows.push({ id: id(99), version: 1, updated_at: now, scope_id: nested,
    name: 'Other window', is_default: true, tree: { type: 'group', tabs: ['devices'], active: 'devices' } })
  await project.click()
  await expect(page.locator('[data-panel=devices]')).toBeVisible()
  await expect(page.getByLabel('Switch layout')).toHaveValue(id(99))
})

test('layouts opens an older chat once and keeps the workspace when the tab closes', async ({ page }) => {
  const { sockets } = await installLayouts(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.route('**/v1/conversations?**', (route) => route.fulfill({ json: chats.slice(1) }))
  await page.goto('/p/chat:' + chatId)
  await expect(page.getByText(prompt)).toBeVisible()
  await expect.poll(() => sockets.some((s) => s.subscribed.some((item) => item.name === 'conversation:' + chatId))).toBeTruthy()
  await page.getByRole('link', { name: 'Open in Mantle' }).click()
  await expect(page).toHaveURL(/\/workspace$/)
  await expect(page.getByText(prompt)).toBeVisible()
  await expect.poll(() => sockets.at(-1)?.subscribed.some((item) => item.name === 'conversation:' + otherId)).toBeTruthy()
  await page.getByRole('button', { name: 'Close Research planning' }).click()
  await expect(page.getByRole('heading', { name: 'Welcome, Casey' })).toBeVisible()
  await expect(page.getByText(/panel is unavailable/)).toHaveCount(0)
})

test.describe('Chinese layouts', () => {
  test.use({ locale: 'zh-CN' })
  test('layouts keyboard splitting and chat placement', async ({ page }, testInfo) => {
    await installLayouts(page)
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/workspace')
    await expect(page.getByText(prompt)).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath('layouts-zh.png') })
    await page.getByRole('button', { name: '布局偏好' }).click()
    await page.getByRole('dialog').getByRole('combobox').selectOption('hidden')
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: '最大化' }).first().click()
    await expect(page.locator('[data-panel]')).toHaveCount(1)
    await page.getByRole('button', { name: '还原' }).click()
    await page.locator('[data-tab=usage] button').first().click()
    await page.getByRole('region', { name: '用量', exact: true }).getByLabel('移动当前标签').selectOption('bottom')
    await expect(page.locator('[data-panel]')).toHaveCount(4)
  })
})

async function installPanels(page: Page) {
  const live = await installLayouts(page)
  const scope = 'user:' + user
  const note: Schemas['RecordReply'] = {
    ...base, id: id(200), type: 'note', title: 'Field notes', owner_kind: 'user', owner_id: user, scope_id: scope,
    schema_version: 1, body: { text: 'Field notes\n<img src="private.jpg">', tags: ['field'] },
    trust: 'untrusted', provenance: {}, created_by: {}, updated_by: {},
  }
  const todo: Schemas['RecordReply'] = {
    ...note, type: 'todo', title: 'Check calibration', id: id(201), body: { text: 'Check calibration', done: false }, trust: 'trusted',
  }
  const records = [note, todo]
  const reads: string[] = []
  const queries: { scope: string; descendants: boolean; text?: string; types: string[]; cursor?: string }[] = []
  const writes: string[] = []
  let rejectNext = false
  let failNext = false
  await page.route('**/v1/record-schemas', (route) => route.fulfill({ json: { note: {}, todo: {} } }))
  await page.route('**/v1/records**', (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/v1/records/query') {
      const query = request.postDataJSON() as typeof queries[number]
      queries.push(query)
      const matches = records.filter((row) => query.scope === row.scope_id && (!query.types.length || query.types.includes(row.type))
        && (!query.text || row.title.includes(query.text)))
      const offset = query.cursor ? 1 : 0
      return route.fulfill({ json: { items: matches.slice(offset, offset + 1), next_cursor: !offset && matches.length > 1 ? 'more' : null } })
    }
    const row = records.find((row) => path.endsWith(row.id))
    if (request.method() === 'GET') {
      reads.push(path)
      if (path.endsWith(id(204))) return route.fulfill({ json: { ...note, id: id(204), owner_id: otherId, title: 'Hidden record' } })
      if (path.endsWith(id(205))) return route.fulfill({ json: { ...note, id: id(205), scope_id: labScope, title: 'Hidden record' } })
      return row ? route.fulfill({ json: row }) : route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
    }
    const key = request.headers()['idempotency-key']
    if (!key || request.headers()['x-csrf-token'] !== 'fixture-csrf') return route.abort()
    writes.push(key)
    if (failNext) {
      failNext = false
      return route.fulfill({ status: 503, json: { error: { code: 'service_unavailable' } } })
    }
    const input = request.postDataJSON() as { version?: number; body: { text: string; tags?: string[] }; scope?: string; type?: string }
    const title = input.body.text.split('\n')[0] ?? ''
    if (row) {
      if (rejectNext || input.version !== row.version) {
        rejectNext = false
        Object.assign(row, { version: row.version + 1, body: { text: 'Other revision' }, title: 'Other revision' })
        return route.fulfill({ status: 409, json: { error: { code: 'version_conflict' } } })
      }
      Object.assign(row, { title, body: input.body, version: row.version + 1 })
      return route.fulfill({ json: row })
    }
    expect(input).toMatchObject({ scope, type: 'note' })
    const created = { ...note, title, id: id(202), body: input.body }
    records.push(created)
    return route.fulfill({ status: 201, json: { ...created, body: {} } })
  })
  const pins: string[] = []
  const ref = { id: id(210), scope, kind: 'record', target: note.id }
  await page.route('**/v1/refs', (route) => {
    expect(route.request().postDataJSON()).toEqual({ scope, kind: ref.kind, target: note.id })
    pins.push('ref')
    return route.fulfill({ json: ref })
  })
  await page.route('**/v1/pins**', (route) => {
    const request = route.request()
    if (request.method() === 'PUT') {
      expect(request.postDataJSON()).toMatchObject({ scope, ref_id: ref.id })
      pins.push('pin')
      return route.fulfill({ json: { ref } })
    }
    const url = new URL(request.url())
    expect(url.searchParams.get('scope')).toBe(scope)
    if (request.method() === 'DELETE') {
      expect(url.searchParams.get('ref_id')).toBe(ref.id)
      pins.push('unpin')
      return route.fulfill({ status: 204 })
    }
    return route.fulfill({ json: pins.at(-1) === 'pin' ? [{ ref }] : [] })
  })
  return { ...live, records, note, todo, pins, queries, writes, reads, scope,
    conflict: () => { rejectNext = true }, fail: () => { failNext = true } }
}

test('panel SDK filters, pages and opens records, confirms pins and only prepares a chat draft', async ({ page }) => {
  const { sends, pins, queries, note, scope } = await installPanels(page)
  await page.route('**/v1/conversations', (route) => route.request().method() === 'POST'
    ? route.fulfill({ json: chats[0] }) : route.fallback())
  await page.goto('/workspace')
  const strip = page.getByRole('group', { name: 'Quick panels' })
  await strip.getByRole('button', { name: 'Records' }).click()
  const table = page.getByRole('table')
  await expect(table.getByText('Untrusted source')).toBeVisible()
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(table.getByText('Check calibration')).toBeVisible()
  expect(queries.at(-1)).toMatchObject({ scope, cursor: 'more', descendants: false })
  await page.getByRole('combobox', { name: 'Type', exact: true }).selectOption('note')
  const input = page.getByRole('searchbox', { name: 'Search records' })
  await input.fill('Field')
  await input.press('Enter')
  await table.getByRole('button', { name: 'Field notes' }).click()
  expect(queries.at(-1)).toMatchObject({ scope, text: 'Field', types: ['note'] })
  const detail = page.locator('[data-panel="records:' + note.id + '"]')
  await expect(detail.getByText(/<img src=/)).toBeVisible()
  await expect(detail.locator('img')).toHaveCount(0)
  const dialog = page.getByRole('dialog')
  const confirm = dialog.getByRole('button', { name: 'Confirm', exact: true })
  await detail.getByRole('button', { name: 'Pin to context' }).click()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  expect(pins).toEqual([])
  await detail.getByRole('button', { name: 'Pin to context' }).click()
  await confirm.click()
  await detail.getByRole('button', { name: 'Unpin' }).click()
  await confirm.click()
  await expect(detail.getByRole('button', { name: 'Pin to context' })).toBeEnabled()
  expect(pins).toEqual(['ref', 'pin', 'unpin'])
  await detail.getByRole('button', { name: 'Start conversation' }).click()
  await confirm.click()
  const draft = dialog.getByLabel(/First message draft/)
  await expect(draft).toHaveValue(new RegExp(note.id))
  await draft.fill('Draft only')
  await dialog.getByLabel('Researcher').check()
  await dialog.getByRole('button', { name: 'Create', exact: true }).click()
  await expect(page.getByRole('textbox', { name: 'Message your bot or start a task' })).toHaveValue('Draft only')
  expect(sends).toEqual([])
})

test('panel SDK preserves notes across tabs, retries creation and handles edit conflicts', async ({ page }) => {
  const { note, fail, conflict, writes } = await installPanels(page)
  await page.goto('/workspace')
  const strip = page.getByRole('group', { name: 'Quick panels' })
  await strip.getByRole('button', { name: 'Documents' }).click()
  await page.getByRole('button', { name: 'New note' }).click()
  const text = page.getByRole('textbox', { name: 'Note text' })
  await text.fill('Calibration\nPrivate draft')
  await strip.getByRole('button', { name: 'Records' }).click()
  await expect(text).toBeHidden()
  await strip.getByRole('button', { name: 'Documents' }).click()
  await expect(text).toHaveValue('Calibration\nPrivate draft')
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain('Private draft')
  const save = page.getByRole('button', { name: 'Save note' })
  fail()
  await save.click()
  await expect(page.locator('[data-panel=documents] [role=alert]')).toBeVisible()
  await save.click()
  await expect(page.locator('[data-panel="documents:' + id(202) + '"] article')).toContainText('Private draft')
  expect(writes).toHaveLength(2)
  expect(writes[1]).toBe(writes[0])
  await page.goto('/p/documents:' + note.id)
  await page.getByRole('button', { name: 'Edit note' }).click()
  await text.fill('Updated field notes')
  await save.click()
  await expect(page.getByRole('article')).toContainText('Updated field notes')
  expect(note.body.tags).toEqual(['field'])
  await page.getByRole('button', { name: 'Edit note' }).click()
  await text.fill('Keep this locally')
  conflict()
  await save.click()
  await expect(page.getByText(/newer version exists/)).toBeVisible()
  await expect(text).toHaveValue('Keep this locally')
  await expect(save).toBeDisabled()
  await page.getByRole('button', { name: 'Load latest version' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(page.getByRole('article')).toHaveText('Other revision')
})

test('panel SDK rejects mismatched links and validates scope and trust before following focus events', async ({ page }) => {
  const { reads, scope, note, todo, sockets } = await installPanels(page)
  for (const key of ['documents:' + todo.id, 'records:' + id(204), 'documents:' + id(205), 'records:' + id(206)]) {
    await page.goto('/p/' + key)
    await expect(page.getByText(/panel is unavailable/)).toBeVisible()
    await expect(page.locator('[data-panel]')).toHaveCount(0)
    await expect(page.getByText('Hidden record')).toHaveCount(0)
  }
  await page.goto('/workspace')
  await expect(page.locator('[data-panel=overview]')).toBeVisible()
  await expect.poll(() => sockets.at(-1)?.subscribed.some(({ name }) => name === 'user')).toBe(true)
  const socket = sockets.at(-1)
  if (!socket) throw new Error('Missing workbench socket')
  reads.length = 0
  const send = (seq: string, record: string, scope_id = scope, trust = 'internal') =>
    socket.route.send(JSON.stringify({ seq, ch: 'user', type: 'ui.focus',
      data: { owner_kind: 'user', owner_id: user, scope_id, trust, payload: { record_id: record } },
    }))
  send('f1', todo.id, labScope)
  send('f2', todo.id, scope, 'untrusted')
  send('f3', id(204))
  send('f4', note.id)
  await expect(page.locator('[data-panel="documents:' + note.id + '"] article')).toContainText('Field notes')
  expect(reads).toContain('/v1/records/' + id(204))
  expect(reads).not.toContain('/v1/records/' + todo.id)
  await expect(page.getByText('Hidden record')).toHaveCount(0)
  await page.getByRole('button', { name: 'Save layout' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Layout name').fill('Read notes')
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog).toBeHidden()
  await page.evaluate(() => localStorage.clear())
  await page.reload()
  await expect(page.locator('[data-panel="documents:' + note.id + '"] article')).toContainText('Field notes')
})

test('panel SDK mobile file browser invokes only owned, online devices', async ({ page }, testInfo) => {
  await installLayouts(page)
  const owned = { id: id(301), name: 'Studio', status: 'online', revoked_at: null }
  const devices = [owned, { ...owned, id: id(302), name: 'Offline device', status: 'offline' },
    { id: id(303), name: 'Shared device', status: 'online' }, { ...owned, id: id(304), name: 'Revoked', revoked_at: now }]
  const operations: string[] = []
  await page.route('**/v1/devices**', (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/invoke')) {
      expect(path).toBe('/v1/devices/' + owned.id + '/invoke')
      const { op, args } = request.postDataJSON() as { op: string; args: { path?: string } }
      operations.push(op)
      if (op === 'system.info') return route.fulfill({ json: { ok: true, data: { allowed: ['/work'] } } })
      expect(args.path).toBe('/work')
      return route.fulfill({ json: { ok: true, data: { path: '/work',
        entries: [{ name: 'schedule.txt', kind: 'file', size: 1024, mtime: 1700000000 }] } } })
    }
    return route.fulfill({ json: devices.find((item) => path.endsWith(item.id)) ?? { items: devices, next_cursor: null } })
  })
  await page.setViewportSize({ width: 375, height: 812 })
  for (const key of [id(303), id(304)]) {
    await page.goto('/p/files:' + key)
    await expect(page.getByText(/panel is unavailable/)).toBeVisible()
  }
  await page.goto('/p/files')
  await expect(page.getByRole('button', { name: /Offline device/ })).toBeVisible()
  await expect(page.getByText(/Shared device|Revoked/)).toHaveCount(0)
  await page.getByRole('button', { name: /Offline device/ }).click()
  await expect(page.locator('[data-panel="files:' + id(302) + '"]')).toContainText(/offline/i)
  expect(operations).toEqual([])
  await page.getByRole('button', { name: 'Files', exact: true }).click()
  await page.getByRole('button', { name: /Studio/ }).click()
  await expect(page.getByText('schedule.txt', { exact: false })).toBeVisible()
  expect(operations).toEqual(['system.info', 'files.list'])
  await page.screenshot({ path: testInfo.outputPath('panels-files.png') })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
})

test.describe('Chinese panel SDK', () => {
  test.use({ locale: 'zh-CN' })
  test('documents and record table resize and retain accessible actions', async ({ page }, testInfo) => {
    const { note, todo } = await installPanels(page)
    note.title = '田野调查笔记'
    note.body.text = '田野调查笔记\n记录样本采集时间，核对测量数据。'
    todo.title = '检查仪器校准记录'
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/workspace')
    await page.getByRole('button', { name: '面板', exact: true }).click()
    await page.getByRole('dialog').getByRole('button', { name: '记录表格' }).click()
    await page.getByRole('button', { name: '加载更多' }).click()
    await expect(page.getByRole('table')).toContainText(todo.title)
    await page.screenshot({ path: testInfo.outputPath('panels-zh.png') })
    await page.getByRole('button', { name: note.title, exact: true }).click()
    await page.getByRole('button', { name: '打开文档' }).click()
    await expect(page.locator('[data-panel="documents:' + note.id + '"] article')).toContainText('样本')
    await page.setViewportSize({ width: 375, height: 812 })
    await page.goto('/p/documents:' + note.id)
    await expect(page.getByRole('article')).toContainText('样本')
    await page.screenshot({ path: testInfo.outputPath('panels-doc-zh.png') })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
    const scan = await new AxeBuilder({ page }).analyze()
    expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  })
})

test('library stays read-only on mobile, resumes lost replies and confirms desktop deletion and restore', async ({ page }) => {
  await installLayouts(page)
  const buffer = Buffer.from('sample')
  const row: Schemas['LibraryReply'] = {
    ...base, id: id(401), scope_id: 'user:' + user, kind: 'file', name: 'resume.txt', parent_id: null,
    tags: [], current_version_id: id(402), deleted_at: null, url: null, provenance: {}, trust: 'untrusted',
  }
  const session: Schemas['LibraryUploadReply'] = {
    id: id(400), scope_id: row.scope_id, name: row.name, size: buffer.length, part_size: 8 * 1024 * 1024,
    item_id: null, parent_id: null, completed_id: null, received: {}, expected_sha256: null, expires_at: resetAt,
  }
  const calls = { start: 0, put: 0, status: 0, complete: 0, remove: 0, restore: 0 }
  await page.route('**/v1/uploads**', (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET') {
      expect(path).toBe('/v1/uploads/' + session.id)
      calls.status++
      return route.fulfill({ json: session })
    }
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (path === '/v1/uploads') {
      expect(request.postDataJSON()).toMatchObject({ scope_id: row.scope_id, name: row.name, size: buffer.length })
      calls.start++
      return route.fulfill({ json: session })
    }
    if (request.method() === 'PUT') {
      expect(path).toBe('/v1/uploads/' + session.id + '/parts/1')
      expect(request.postDataBuffer()).toEqual(buffer)
      const digest = request.headers()['x-part-sha256'] ?? ''
      expect(digest).toBe('af2bdbe1aa9b6ec1e2ade1d694f41fc71a831d0268e9891562113d8a62add1bf')
      session.received['1'] = digest
      calls.put++
      return route.abort('connectionreset')
    }
    expect(path).toBe('/v1/uploads/' + session.id + '/complete')
    expect(request.headers()['idempotency-key']).toBeTruthy()
    session.completed_id = row.id
    calls.complete++
    if (calls.complete === 1) return route.abort('connectionreset')
    return route.fulfill({ json: row })
  })
  await page.route('**/v1/library**', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() === 'GET') {
      if (url.pathname.endsWith('/versions')) return route.fulfill({ json: { items: [], next_cursor: null } })
      const visible = session.completed_id && (url.searchParams.get('trash') === 'true') === !!row.deleted_at
      return route.fulfill({ json: { items: visible ? [row] : [], next_cursor: null } })
    }
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (request.method() === 'DELETE') {
      expect(url.searchParams.get('version')).toBe('1')
      calls.remove++
      row.deleted_at = now
      row.version++
      return route.fulfill({ status: 204 })
    }
    expect(url.pathname).toBe('/v1/library/' + row.id + '/restore')
    expect(request.postDataJSON()).toEqual({ version: 2 })
    calls.restore++
    row.deleted_at = null
    row.version++
    return route.fulfill({ json: row })
  })
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/library')
  const library = page.locator('[data-panel="library"]')
  await expect(library).toContainText('This folder is empty')
  await expect(library).toContainText('Files are read-only')
  await expect(library.locator('input[type=file]')).toHaveCount(0)
  await expect(library.getByRole('button', { name: /Upload|New folder|New link/ })).toHaveCount(0)
  expect(calls.start).toBe(0)
  await page.setViewportSize({ width: 1280, height: 850 })
  await library.locator('input[type=file]').setInputFiles({ name: row.name, mimeType: 'text/plain', buffer })
  const resume = library.getByRole('button', { name: 'Resume upload' })
  await expect(resume).toBeVisible()
  await page.setViewportSize({ width: 375, height: 812 })
  await library.getByRole('button', { name: 'Trash', exact: true }).click()
  await expect(library).toContainText('Trash is empty')
  await page.setViewportSize({ width: 1280, height: 850 })
  await expect(resume).toHaveCount(0)
  await library.getByRole('button', { name: 'Back to library' }).click()
  await library.locator('input[type=file]').setInputFiles({ name: row.name, mimeType: 'text/plain', buffer })
  await expect.poll(() => calls.complete).toBe(1)
  await resume.click()
  const manage = library.getByRole('button', { name: /Manage.*resume/ })
  await expect(manage).toBeVisible()
  expect(calls).toEqual({ start: 1, put: 1, status: 2, complete: 2, remove: 0, restore: 0 })
  await manage.click()
  const remove = library.getByRole('button', { name: 'Move to trash' })
  const dialog = page.getByRole('dialog')
  await remove.click()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  expect(calls.remove).toBe(0)
  await remove.click()
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(remove).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await expect(manage).toBeVisible()
  expect(calls.remove).toBe(0)
  await page.setViewportSize({ width: 1280, height: 850 })
  await remove.click()
  await dialog.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(manage).toHaveCount(0)
  await library.getByRole('button', { name: 'Trash', exact: true }).click()
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(library).toContainText(row.name)
  await expect(library.getByRole('button', { name: 'Restore', exact: true })).toHaveCount(0)
  await page.setViewportSize({ width: 1280, height: 850 })
  await library.getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(library).toContainText('Trash is empty')
  await library.getByRole('button', { name: 'Back to library' }).click()
  await expect(manage).toBeVisible()
  expect(calls.remove).toBe(1)
  expect(calls.restore).toBe(1)
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(manage).toBeVisible()
  await manage.click()
  await expect(remove).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
})

test('device files page, search and confirm a versioned edit without losing conflicting text', async ({ page }, testInfo) => {
  await installLayouts(page)
  const owned = { id: id(501), name: 'Studio', status: 'online', revoked_at: null }
  const file = { name: 'results.txt', kind: 'file', size: 10, mtime: 1700000000, path: '/work/results.txt' }
  const hash = 'a'.repeat(64)
  let writes = 0
  await page.route('**/v1/devices**', (route) => {
    const request = route.request()
    const { pathname, searchParams } = new URL(request.url())
    if (pathname.endsWith('/invoke')) {
      expect(request.postDataJSON().op).toBe('system.info')
      return route.fulfill({ json: { ok: true, data: { allowed: ['/work'], file_service: 'files.v2' } } })
    }
    if (pathname.endsWith('/files')) {
      expect(searchParams.get('path')).toBe('/work')
      if (searchParams.has('cursor')) {
        expect(searchParams.get('cursor')).toBe('notes')
        return route.fulfill({ json: { path: '/work', entries: [file], next_cursor: null, truncated: false } })
      }
      return route.fulfill({ json: { path: '/work', entries: [{ ...file, kind: 'dir', name: 'notes' }],
        next_cursor: 'notes', truncated: true } })
    }
    if (pathname.endsWith('/search')) {
      expect(request.postDataJSON()).toMatchObject({ root: '/work', mode: 'content', query: 'hello' })
      return route.fulfill({ json: { matches: [file], truncated: true, trust: 'untrusted' } })
    }
    if (pathname.endsWith('/stat')) {
      expect(searchParams.get('path')).toBe(file.path)
      expect(searchParams.get('hash')).toBe('true')
      return route.fulfill({ json: { ...file, version: '1:1', content_hash: hash, trust: 'untrusted' } })
    }
    if (pathname.endsWith('/content')) {
      expect(searchParams.get('path')).toBe(file.path)
      if (request.method() === 'GET') {
        expect(searchParams.get('version')).toBe('1:1')
        return route.fulfill({ body: Buffer.from('\uFEFFhello\r\n'), contentType: 'application/octet-stream',
          headers: { 'X-File-Version': '1:1', 'X-File-Size': String(file.size) } })
      }
      expect(request.method()).toBe('PUT')
      expect(searchParams.get('base_hash')).toBe(hash)
      expect(request.headers()['x-mantle-confirm']).toBe('files.write')
      expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
      expect(request.postDataBuffer()).toEqual(Buffer.from('\uFEFFupdated\r\n'))
      if (++writes === 1) return route.fulfill({ status: 409, json: { error: { code: 'version_conflict' } } })
      return route.fulfill({ json: { path: file.path, written: 12, content_hash: 'b'.repeat(64) } })
    }
    return route.fulfill({ json: pathname.endsWith(owned.id) ? owned : { items: [owned], next_cursor: null } })
  })
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/files/' + owned.id)
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(page.getByText('results.txt', { exact: false })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Load more' })).toHaveCount(0)
  await page.getByRole('combobox', { name: 'Search in' }).selectOption('content')
  await page.getByRole('searchbox').fill('hello')
  await page.getByRole('button', { name: 'Search files' }).click()
  await expect(page.getByText(/Partial results/)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  await page.screenshot({ path: testInfo.outputPath('device-files.png') })
  const dialog = page.getByRole('dialog')
  await expect(page.locator('input[type=file]')).toHaveCount(0)
  await page.getByRole('button', { name: /results.txt/ }).click()
  await expect(dialog).toContainText(hash)
  await expect(dialog.getByRole('button', { name: 'Edit text' })).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Read text' }).click()
  await expect(dialog.getByRole('textbox')).toHaveAttribute('readonly', '')
  await expect(dialog.getByRole('textbox')).toHaveValue('hello\n')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  expect(writes).toBe(0)
  await page.setViewportSize({ width: 1280, height: 850 })
  for (let attempt = 0; attempt <= 1; attempt++) {
    await page.getByRole('button', { name: /results.txt/ }).click()
    await expect(dialog).toContainText(hash)
    await dialog.getByRole('button', { name: 'Edit text' }).click()
    const text = dialog.getByRole('textbox')
    await expect(text).toHaveValue('hello\n')
    await text.fill('updated\n')
    await dialog.getByRole('button', { name: 'Save changes' }).click()
    expect(writes).toBe(attempt)
    if (attempt === 0) {
      await page.setViewportSize({ width: 375, height: 812 })
      await expect(dialog.getByRole('button', { name: 'Replace file' })).toHaveCount(0)
      await expect(text).toHaveAttribute('readonly', '')
      await expect(text).toHaveValue('updated\n')
      expect(writes).toBe(0)
      await page.setViewportSize({ width: 1280, height: 850 })
      await dialog.getByRole('button', { name: 'Save changes' }).click()
    }
    await dialog.getByRole('button', { name: 'Replace file' }).click()
    if (attempt === 0) {
      await expect(dialog.getByRole('alert')).toContainText('file changed')
      await expect(text).toHaveValue('updated\n')
      await expect(dialog.getByRole('button', { name: 'Save changes' })).toHaveCount(0)
      await page.screenshot({ path: testInfo.outputPath('device-conflict.png') })
      const scan = await new AxeBuilder({ page }).analyze()
      expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
      await page.keyboard.press('Escape')
      await dialog.getByRole('button', { name: 'Discard changes' }).click()
    }
    await expect(dialog).toHaveCount(0)
  }
  await expect(page.getByText('Changes saved to the device.')).toBeVisible()
  expect(writes).toBe(2)
})

test('device file sharing uses only read APIs within the granted folder', async ({ page }) => {
  await installLayouts(page)
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, layouts: true, network: true } }))
  const shared = { id: id(502), name: 'Shared studio', shared_by: id(99), permissions: { 'device.view': true, 'files.read': ['/reports'] }, status: 'online' }
  const invoked: string[] = []
  await page.route('**/v1/devices**', (route) => {
    const { pathname, searchParams } = new URL(route.request().url())
    if (pathname.endsWith('/capabilities')) return route.fulfill({ json: [] })
    if (pathname.endsWith('/invoke')) invoked.push('invoke')
    const file = { name: 'report.txt', kind: 'file', size: 0, mtime: 1700000000 }
    if (pathname.endsWith('/files')) {
      expect(searchParams.get('path')).toBe('/reports')
      return route.fulfill({ json: { path: '/reports', entries: [file], next_cursor: null, truncated: false } })
    }
    if (pathname.endsWith('/content')) {
      expect(route.request().method()).toBe('GET')
      return route.fulfill({ body: '', headers: { 'Content-Length': '0', 'X-File-Version': '1:1', 'X-File-Size': '0' } })
    }
    if (pathname.endsWith('/stat')) {
      expect(searchParams.get('path')).toBe('/reports/report.txt')
      return route.fulfill({ json: { ...file, version: '1:1', content_hash: 'f'.repeat(64) } })
    }
    return route.fulfill({ json: pathname.endsWith(shared.id) ? shared : { items: [], next_cursor: null } })
  })
  await page.goto('/devices/' + shared.id)
  await page.getByRole('button', { name: 'File details' }).click()
  await expect(page.getByLabel(/Replace with a local file/)).toHaveCount(0)
  await page.getByRole('button', { name: 'Read text' }).click()
  const content = page.getByRole('dialog').getByRole('textbox')
  await expect(content).toHaveValue('')
  await expect(content).not.toBeEditable()
  await expect(page.getByText(/Upload|Copy to…|Run a command/)).toHaveCount(0)
  await expect(page.getByText('Copy to personal library')).toHaveCount(0)
  expect(invoked).toEqual([])
})

async function viewerLibrary(page: Page, files: Record<string, Buffer>) {
  await installLayouts(page)
  const ranges: { name: string; start: number; end: number }[] = []
  const rows = Object.keys(files).map((name, n) => ({
    ...base, id: id(600 + n), scope_id: 'user:' + user, kind: 'file', name, parent_id: null,
    tags: [], current_version_id: id(700 + n), deleted_at: null, url: null, provenance: {}, trust: 'untrusted',
  }))
  const previous = id(812)
  await page.route('**/v1/library**', (route) => {
    const request = route.request()
    expect(request.method()).toBe('GET')
    const url = new URL(request.url())
    const row = rows.find((entry) => url.pathname.includes(entry.id))
    if (!row) return route.fulfill({ json: { items: rows, next_cursor: null } })
    if (url.pathname.endsWith('/versions')) return route.fulfill({ json: {
      items: [{ id: previous, item_id: row.id, size: 5, media_type: 'text/plain', author: {}, created_at: now }], next_cursor: null,
    } })
    const version = url.searchParams.get('version')
    expect([row.current_version_id, previous]).toContain(version)
    const content = version === previous ? Buffer.from('prior') : files[row.name]
    const match = /^bytes=(\d+)-(\d+)$/.exec(request.headers().range ?? '')
    if (!match || !content) throw new Error('Expected a versioned range')
    const start = Number(match[1])
    const end = Math.min(content.length, Number(match[2]) + 1)
    ranges.push({ name: row.name, start, end })
    if (start >= content.length) return route.fulfill({ status: 416, headers: { 'Content-Range': 'bytes */' + content.length }, json: {} })
    return route.fulfill({ status: 206, contentType: 'application/octet-stream',
      headers: { 'Content-Range': 'bytes ' + start + '-' + (end - 1) + '/' + content.length },
      body: content.subarray(start, end) })
  })
  await page.goto('/library')
  const dialog = page.getByRole('dialog')
  const open = async (name: string) => {
    await page.getByRole('button', { name: 'Preview “' + name + '”' }).click()
    await expect(dialog.getByRole('heading', { name, exact: true })).toBeVisible()
  }
  const close = async () => {
    await dialog.getByRole('button', { name: 'Close preview' }).click()
    await expect(dialog).toHaveCount(0)
  }
  return { open, close, dialog, ranges }
}

test('viewer pins library versions, pages UTF-8, highlights code and toggles Markdown', async ({ page }, testInfo) => {
  const { open, close, dialog, ranges } = await viewerLibrary(page, {
    'large.txt': Buffer.from('a'.repeat(65535) + '数据' + 'b'.repeat(140000)),
    'model.py': Buffer.from('def score(x):\n    return 3 * x'),
    'run.md': Buffer.from('# Trial results\n\n**Matched** 14 cases.\n\n![no](https://probe.invalid/image)\n\n<script>void 0</script>'),
    'empty.txt': Buffer.alloc(0), 'data.bin': Buffer.from([255, 0, 255]),
  })
  await open('large.txt')
  const pre = dialog.locator('pre')
  await expect(pre).toContainText('数')
  expect(ranges.every((range) => range.end <= 65539)).toBe(true)
  await dialog.getByRole('button', { name: 'Next page' }).click()
  await expect(pre).toContainText('据')
  expect(await pre.textContent().then((value) => value?.startsWith('据b'))).toBe(true)
  await close()
  await open('model.py')
  await expect(dialog.locator('.hljs-keyword').first()).toHaveText('def')
  await close()
  await open('run.md')
  await expect(dialog.getByRole('heading', { name: 'Trial results' })).toBeVisible()
  await expect(dialog.locator('script,img')).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('preview-reading.png') })
  await dialog.getByRole('button', { name: 'Source' }).click()
  await expect(pre).toContainText('# Trial results')
  await close()
  await open('empty.txt')
  await expect(dialog).toContainText('This file is empty')
  await close()
  await open('data.bin')
  await expect(dialog.getByRole('alert')).toContainText('UTF-8')
  await close()
  await page.getByRole('button', { name: /Manage.*large.txt/ }).click()
  await page.getByRole('button', { name: 'Preview “large.txt”' }).last().click()
  await expect(pre).toHaveText('prior')
})

test('viewer virtualizes CSV rows, filters TSV and switches read only XLSX sheets on mobile', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 375, height: 812 })
  const { open, close, dialog } = await viewerLibrary(page, {
    'runs.csv': Buffer.from(Array.from({ length: 10_000 }, (_, n) => 'Run ' + n + ',' + n + ',"Cell, ' + n + '"').join('\r\n')),
    'notes.tsv': Buffer.from('North\t4\nSouth\t20'),
    'trials.xlsx': sampleSheet(),
  })
  await open('runs.csv')
  await expect(dialog.getByText('Run 0', { exact: true })).toBeVisible()
  expect(await dialog.locator('tbody tr').count()).toBeLessThan(80)
  await sampleScroll(dialog.getByRole('region'), 'table-10000', testInfo)
  await dialog.getByRole('region').evaluate((node) => { node.scrollTop = node.scrollHeight })
  await expect(dialog.getByText('Run 9999')).toBeVisible()
  await dialog.getByRole('button', { name: 'Sort column B' }).dblclick()
  await expect(dialog.locator('tbody tr:not([aria-hidden]) td').first()).toHaveText('Run 9999')
  await page.screenshot({ path: testInfo.outputPath('preview-table.png') })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await close()
  await open('notes.tsv')
  await dialog.getByRole('searchbox').fill('south')
  await expect(dialog.getByRole('cell', { name: '20' })).toBeVisible()
  await expect(dialog.getByText('North')).toHaveCount(0)
  await close()
  await open('trials.xlsx')
  await expect(dialog.getByText('Summary data')).toBeVisible()
  await dialog.getByRole('combobox').selectOption({ label: 'Trials' })
  await expect(dialog.getByText('Trial 42')).toBeVisible()
  await expect(dialog.getByRole('cell', { name: '6', exact: true })).toBeVisible()
  await expect(dialog).not.toContainText('3+3')
})

test('viewer isolates notebook HTML and presents inert outputs', async ({ page }, testInfo) => {
  const outgoing: string[] = []
  await page.route('https://probe.invalid/**', (route) => { outgoing.push(route.request().url()); return route.abort() })
  const { open, dialog } = await viewerLibrary(page, { 'measurement.ipynb': sampleNotebook })
  await open('measurement.ipynb')
  await expect(dialog.getByRole('heading', { name: 'Measurement', exact: true })).toBeVisible()
  await expect(dialog).toContainText('observations: 42')
  await expect(dialog).toContainText('Interactive and executable outputs are hidden.')
  const frame = dialog.locator('iframe')
  await expect(frame).toHaveAttribute('sandbox', '')
  await expect(frame.contentFrame().getByText('safe value')).toBeVisible()
  await expect(frame.contentFrame().locator('script, img, a, iframe, form')).toHaveCount(0)
  expect(outgoing).toEqual([])
  await page.screenshot({ path: testInfo.outputPath('preview-notebook.png') })
})

test('office opens immutable previews and posts the editor credential only to its frame', async ({ page }, testInfo) => {
  const pdf = samplePdf()
  const { open, close, dialog, ranges } = await viewerLibrary(page, { 'report.docx': Buffer.from('source') })
  const versions: string[] = []
  const credential = 'synthetic-editor-grant'
  const expires = Date.now() + 1800000
  const action = 'https://office.example.test/browser/test/cool.html?WOPISrc='
    + encodeURIComponent('https://app.example.test/wopi/files/' + id(600))
  await page.route('**/v1/office', (route) => route.fulfill({ json: { editor: true, preview: true } }))
  await page.route('**/v1/library/**/office**', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname.endsWith('/content')) {
      expect(url.searchParams.get('version')).toBe(versions.at(-1))
      const match = /^bytes=(\d+)-(\d+)$/.exec(request.headers().range ?? '')
      if (!match) throw new Error('Missing PDF range')
      const start = Number(match[1])
      const end = Math.min(pdf.length, Number(match[2]) + 1)
      return route.fulfill({ status: 206, contentType: 'application/pdf', body: pdf.subarray(start, end),
        headers: { 'Content-Range': 'bytes ' + start + '-' + (end - 1) + '/' + pdf.length } })
    }
    if (url.pathname.endsWith('/preview')) {
      if (request.method() === 'POST') {
        versions.push(request.postDataJSON().version as string)
        return route.fulfill({ status: 202, json: { state: 'pending', size: null } })
      }
      expect(url.searchParams.get('version')).toBe(versions.at(-1))
      return route.fulfill({ json: { state: 'ready', size: pdf.length } })
    }
    expect(request.postDataJSON()).toEqual({ version: id(700), mode: 'edit' })
    return route.fulfill({ json: { action, access_token: credential, access_token_ttl: expires } })
  })
  await page.route('https://office.example.test/**', (route) => {
    const request = route.request()
    expect(request.url()).toBe(action)
    expect(request.method()).toBe('POST')
    const form = new URLSearchParams(request.postData() ?? '')
    expect(form.get('access_token')).toBe(credential)
    expect(form.get('access_token_ttl')).toBe(String(expires))
    return route.fulfill({ contentType: 'text/html', body: '<p>Online document</p>' })
  })
  await open('report.docx')
  await expect(dialog.getByRole('img', { name: 'PDF page 1' })).toBeVisible({ timeout: 15000 })
  await expect(dialog.getByRole('button', { name: 'Comments' })).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('office-preview.png') })
  await dialog.getByRole('button', { name: 'Edit online' }).click()
  await expect(page.frameLocator('iframe[title="Collabora editor"]').getByText('Online document')).toBeVisible()
  expect(page.url()).toMatch(/\/library$/)
  await expect(page.locator('form input[name="access_token"]')).toHaveCount(0)
  page.once('dialog', (question) => void question.accept())
  await close()
  let release = () => {}
  const hold = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/v1/library/**/versions**', async (route) => {
    await hold
    await route.fallback()
  })
  const history = page.getByRole('button', { name: /^Preview version of “report\.docx” from / })
  await page.getByRole('button', { name: /Manage.*report.docx/ }).click()
  await expect(page.getByRole('button', { name: 'Preview “report.docx”', exact: true })).toHaveCount(1)
  await expect(history).toHaveCount(0)
  release()
  await history.click()
  await expect(dialog.getByRole('img', { name: 'PDF page 1' })).toBeVisible({ timeout: 15000 })
  await expect(dialog.getByRole('button', { name: 'Edit online' })).toHaveCount(0)
  expect(versions).toEqual([id(700), id(812)])
  expect(ranges).toEqual([])
})

test('office rejects a same-host editor on another port before posting', async ({ page }) => {
  const { open, dialog } = await viewerLibrary(page, { 'plan.docx': Buffer.from('source') })
  const unsafe = new URL(page.url())
  unsafe.port = '9980'
  unsafe.pathname = '/browser/test/cool.html'
  let submitted = false
  await page.route(unsafe.href, (route) => {
    submitted = true
    return route.abort()
  })
  await page.route('**/v1/office', (route) => route.fulfill({ json: { editor: true, preview: false } }))
  await page.route('**/v1/library/**/office', (route) => route.fulfill({ json: {
    action: unsafe.href, access_token: 'synthetic', access_token_ttl: Date.now() + 1800000,
  } }))
  await open('plan.docx')
  await dialog.getByRole('button', { name: 'Edit online' }).click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  expect(submitted).toBe(false)
})

test('office keeps previews available after conversion errors and on small screens', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const { open, close, dialog, ranges } = await viewerLibrary(page, { 'deck.odp': Buffer.from('source') })
  await page.route('**/v1/office', (route) => route.fulfill({ json: { editor: true, preview: true } }))
  let attempts = 0
  await page.route('**/v1/library/**/office/preview', (route) => {
    expect(route.request().postDataJSON().retry).toBe(attempts > 0)
    attempts++
    return route.fulfill({ json: { state: 'failed', size: null } })
  })
  await open('deck.odp')
  await expect(dialog.getByRole('alert')).toContainText('Could not create a PDF')
  await expect(dialog.getByRole('button', { name: 'Edit online' })).toHaveCount(0)
  await dialog.getByRole('button', { name: /retry/i }).click()
  await expect.poll(() => attempts).toBe(2)
  await expect(dialog.getByRole('alert')).toBeVisible()
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  expect(ranges).toEqual([])
  await page.screenshot({ path: testInfo.outputPath('office-mobile.png') })
  await page.setViewportSize({ width: 1280, height: 850 })
  await expect(dialog.getByRole('button', { name: 'Edit online' })).toBeVisible()
  await close()
  attempts = 0
  await page.route('**/v1/office', (route) => route.fulfill({ json: { editor: false, preview: true } }))
  await open('deck.odp')
  await expect(dialog.getByRole('alert')).toContainText('Could not create a PDF')
  await expect(dialog.getByRole('button', { name: 'Edit online' })).toHaveCount(0)
  await dialog.getByRole('button', { name: /retry/i }).click()
  await expect.poll(() => attempts).toBe(2)
})

test('viewer reads PDF pages using local worker and displays raster images', async ({ page }, testInfo) => {
  const workers: string[] = []
  page.on('worker', (worker) => workers.push(worker.url()))
  const { open, close, dialog, ranges } = await viewerLibrary(page, {
    'colors.pdf': samplePdf(), 'pixel.png': redPixel,
  })
  await open('colors.pdf')
  const canvas = dialog.locator('canvas')
  const pixel = () => canvas.evaluate((node: HTMLCanvasElement) =>
    Array.from(node.getContext('2d')?.getImageData(20, 20, 1, 1).data ?? []))
  await expect(dialog.getByRole('img', { name: 'PDF page 1' })).toBeVisible({ timeout: 15000 })
  expect(await pixel()).toEqual([255, 0, 0, 255])
  await dialog.getByRole('button', { name: 'Next page' }).click()
  await expect.poll(pixel).toEqual([0, 0, 255, 255])
  await expect(dialog.locator('iframe')).toHaveAttribute('sandbox', 'allow-scripts')
  const frame = page.frames().find((entry) => entry.url().endsWith('/assets/pdf-frame.html'))
  expect(await frame?.evaluate(() => window.origin)).toBe('null')
  expect(workers.some((url) => url.startsWith('blob:null/'))).toBe(true)
  expect(ranges.length).toBeGreaterThan(1)
  expect(ranges.every((r) => r.end - r.start <= 65536)).toBe(true)
  await dialog.getByRole('button', { name: 'Zoom in' }).click()
  await expect(dialog).toContainText('125%')
  await page.screenshot({ path: testInfo.outputPath('preview-pdf.png') })
  await close()
  await open('pixel.png')
  await expect(dialog.getByRole('img', { name: 'pixel.png' })).toBeVisible()
  await expect(dialog).toContainText('1 × 1')
})

test('viewer reads Chinese PDFs with a local predefined character map', async ({ page }, testInfo) => {
  const warnings: string[] = []
  const requests: string[] = []
  page.on('console', (msg) => {
    if (/warning.*(cmap|font|resource)/i.test(msg.text())) warnings.push(msg.text())
  })
  page.on('request', (request) => {
    if (/\.(bcmap|ttf|pfb)(\?|$)/i.test(request.url())) requests.push(request.url())
  })
  const { open, dialog } = await viewerLibrary(page, { '中文.pdf': mappedPdf() })
  await open('中文.pdf')
  const canvas = dialog.getByRole('img', { name: 'PDF page 1' })
  await expect(canvas).toBeVisible({ timeout: 15000 })
  const ink = await canvas.evaluate((node: HTMLCanvasElement) => {
    const context = node.getContext('2d')
    return [12, 38, 64].map((x) => {
      const pixels = context?.getImageData(Math.floor(x * node.width / 160), 0, Math.floor(26 * node.width / 160), node.height)
      return pixels?.data.some((color, i) => i % 4 === 0 && color < 100)
    })
  })
  await page.screenshot({ path: testInfo.outputPath('preview-chinese.png') })
  expect(warnings).toEqual([])
  expect(requests).toEqual([])
  expect(ink).toEqual([true, true, true])
})

test('viewer reads scanned PDF images using bundled fax and JPEG 2000 decoders', async ({ page }, testInfo) => {
  const { open, dialog } = await viewerLibrary(page, { 'scan.pdf': scanPdf() })
  await open('scan.pdf')
  const canvas = dialog.getByRole('img', { name: 'PDF page 1' })
  await expect(canvas).toBeVisible({ timeout: 15000 })
  const samples = await canvas.evaluate((node: HTMLCanvasElement) => {
    const context = node.getContext('2d')
    return [1, 3, 5, 7].map((x) => context?.getImageData(x * node.width / 8, node.height / 2, 1, 1).data[0])
  })
  await page.screenshot({ path: testInfo.outputPath('preview-scan.png') })
  expect(samples).toEqual([0, 255, 0, 255])
})

test('viewer follows a rotating device log, pauses, resumes and hides revoked content', async ({ page }) => {
  await installLayouts(page)
  const owned = { id: id(830), name: 'Studio', status: 'online', revoked_at: null }
  const path = '/work/runner.log'
  let body = Buffer.from('start\n' + 'line\n'.repeat(16000) + 'old tail')
  let version = '1:1'
  let revoked = false
  const reads: number[] = []
  await page.route('**/v1/devices**', (route) => {
    const request = route.request()
    const { pathname, searchParams } = new URL(request.url())
    if (pathname.endsWith('/invoke')) {
      expect(request.postDataJSON().op).toBe('system.info')
      return route.fulfill({ json: { ok: true, data: { allowed: ['/work'], file_service: 'files.v2' } } })
    }
    expect(request.method()).toBe('GET')
    const row = { path, name: 'runner.log', kind: 'file', size: body.length, mtime: 1700000000 }
    if (pathname.endsWith('/files')) return route.fulfill({ json: { path: '/work', entries: [row], next_cursor: null, truncated: false } })
    if (pathname.endsWith('/stat')) {
      expect(searchParams.get('hash')).toBe('false')
      return route.fulfill({ json: { ...row, version, content_hash: null } })
    }
    if (pathname.endsWith('/content')) {
      if (revoked) return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
      if (version !== searchParams.get('version')) return route.fulfill({ status: 409, json: { error: { code: 'version_conflict' } } })
      const offset = Number(searchParams.get('offset'))
      const length = Number(searchParams.get('length'))
      expect(length).toBeLessThanOrEqual(65539)
      reads.push(offset)
      return route.fulfill({ body: body.subarray(offset, offset + length), contentType: 'application/octet-stream',
        headers: { 'X-File-Size': String(body.length), 'X-File-Version': version } })
    }
    return route.fulfill({ json: pathname.endsWith(owned.id) ? owned : { items: [owned], next_cursor: null } })
  })
  await page.goto('/files/' + owned.id)
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  const dialog = page.getByRole('dialog')
  const text = dialog.locator('pre')
  await expect(text).toContainText('start')
  await dialog.getByRole('button', { name: 'Follow log' }).click()
  await expect(text).toContainText('old tail')
  expect(reads.at(-1)).toBe(body.length - 65536)
  body = Buffer.from('restarted\n')
  version = '2:1'
  await expect(text).toHaveText('restarted')
  expect(reads.at(-1)).toBe(0)
  await dialog.getByRole('button', { name: 'Pause log' }).click()
  body = Buffer.from('restarted\nready\n')
  version = '2:2'
  await expect(dialog.getByText('Paused')).toBeVisible()
  await expect(text).not.toContainText('ready')
  await dialog.getByRole('button', { name: 'Follow log' }).click()
  await expect(text).toContainText('ready')
  revoked = true
  await expect(dialog.getByRole('alert')).toContainText('unavailable')
  await expect(text).toHaveCount(0)
})

test('viewer reports oversized rasters and PDF metadata without decoding or starting the sandbox', async ({ page }) => {
  const oversized = Buffer.from(redPixel)
  oversized.writeUInt32BE(20000, 16)
  const { open, close, dialog } = await viewerLibrary(page, {
    'wide.png': oversized,
    'large.pdf': Buffer.from('placeholder'),
    'long.md': Buffer.from('~~~js\n' + ' '.repeat(65530) + '# inside fence\n~~~'),
  })
  const loaded: string[] = []
  page.on('request', (request) => { if (request.url().includes('pdf-frame')) loaded.push(request.url()) })
  await page.route('**/v1/library/*/content?**', (route) => {
    if (!route.request().url().includes(id(601))) return route.fallback()
    return route.fulfill({ status: 206, body: Buffer.alloc(65536), headers: { 'Content-Range': 'bytes 0-65535/1073741824' } })
  })
  await open('wide.png')
  await expect(dialog.getByRole('alert')).toContainText('preview limit')
  await close()
  await open('large.pdf')
  await expect(dialog.getByRole('alert')).toContainText('preview limit')
  expect(loaded).toEqual([])
  await close()
  await open('long.md')
  await dialog.getByRole('button', { name: 'Next page' }).click()
  await expect(dialog.locator('pre')).toContainText('# inside fence')
  await expect(dialog.getByRole('heading', { name: 'inside fence' })).toHaveCount(0)
})

test('viewer reports a blocked PDF worker without falling back to application parsing', async ({ page }) => {
  await page.addInitScript(() => {
    if (location.pathname === '/assets/pdf-frame.html') {
      Object.defineProperty(window, 'Worker', { value: function BlockedWorker() { throw new Error('blocked') } })
    }
  })
  const { open, dialog, ranges } = await viewerLibrary(page, { 'restricted.pdf': samplePdf() })
  await open('restricted.pdf')
  await expect(dialog.getByRole('alert')).toContainText('Cannot read')
  await expect(dialog.locator('canvas,iframe')).toHaveCount(0)
  expect(ranges).toHaveLength(1)
})

test('collaborative Markdown survives disconnected editing and a reload before reconnecting', async ({ page }, testInfo) => {
  await installPanels(page)
  const room = await documentsFixture(page, id(842), user, 'markdown')
  await page.goto('/p/documents')
  await page.getByRole('button', { name: 'New document' }).click()
  await page.getByRole('textbox', { name: 'Document name' }).fill('Fieldwork')
  await page.getByRole('button', { name: 'New document' }).click()
  await expect(page).toHaveURL(new RegExp('/d/' + id(842)))
  const editor = page.getByRole('textbox', { name: 'Document body' })
  await editor.click()
  await page.keyboard.insertText('# Night observations')
  await expect.poll(room.text).toBe('# Night observations')
  await room.disconnect()
  await expect(page.getByRole('status')).toContainText('Offline')
  await page.keyboard.press('End')
  await page.keyboard.press('Enter')
  await page.keyboard.insertText('中文记录')
  await expect(editor).toContainText('中文记录')
  await expect(page.getByRole('button', { name: 'Save version' })).toBeDisabled()
  room.append(' · server')
  await page.reload()
  await expect(editor).toContainText('中文记录')
  await expect(page.getByRole('status')).toContainText('Offline')
  room.resume()
  await expect.poll(room.text, { timeout: 12000 }).toContain('中文记录')
  await expect(editor).toContainText('server')
  await page.getByRole('button', { name: 'Preview' }).click()
  await expect(page.getByRole('heading', { name: /Night observations/ })).toBeVisible()
  await page.getByRole('button', { name: 'Save version' }).click()
  await expect(page.getByText('Version saved to library')).toBeVisible()
  expect(room.saved()).toBe(1)
  await page.screenshot({ path: testInfo.outputPath('doc-markdown.png') })
  room.revoke()
  await expect(page.getByRole('alert')).toContainText('session has ended')
  await expect(page.getByText('中文记录')).toHaveCount(0)
})

test('collaborative rich text preserves formatting and adapts to mobile width', async ({ page }, testInfo) => {
  await installLayouts(page)
  const room = await documentsFixture(page, id(843), user, 'richtext')
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/d/' + id(843))
  const editor = page.getByRole('textbox', { name: 'Document body' })
  await editor.click()
  await page.keyboard.insertText('Experiment 42')
  await page.keyboard.press('Control+a')
  await page.getByRole('button', { name: 'Bold' }).click()
  await expect(editor.locator('strong')).toHaveText('Experiment 42')
  await expect.poll(room.xml).toContain('<strong>Experiment 42</strong>')
  await page.reload()
  await expect(editor.locator('strong')).toHaveText('Experiment 42')
  await expect(page.getByRole('status')).toContainText('Synced')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  await page.screenshot({ path: testInfo.outputPath('doc-mobile.png') })
})

test('collaborative draft survives an expired session without staying visible', async ({ page }) => {
  await installLayouts(page)
  const room = await documentsFixture(page, id(844), user, 'markdown')
  room.append('Original')
  await page.goto('/d/' + id(844))
  const editor = page.getByRole('textbox', { name: 'Document body' })
  await expect(editor).toContainText('Original')
  await room.disconnect()
  await expect(page.getByRole('status')).toContainText('Offline')
  await editor.click()
  await page.keyboard.press('End')
  await page.keyboard.insertText(' local draft')
  await expect(editor).toContainText('local draft')
  room.expire()
  await expect(page.getByRole('alert')).toContainText('session has ended')
  await expect(page.getByText('local draft')).toHaveCount(0)
  expect(room.text()).toBe('Original')
  await page.reload()
  await expect(editor).toContainText('Original local draft')
  await expect.poll(room.text).toBe('Original local draft')
})

for (const format of ['markdown', 'richtext'] as const) {
  test('comments capture and confirm a collaborative ' + format + ' suggestion', async ({ page }, testInfo) => {
    await installLayouts(page)
    const document = id(852)
    const room = await documentsFixture(page, document, user, format)
    if (format === 'richtext') await page.setViewportSize({ width: 375, height: 812 })
    let posted: Schemas['CreateComment'] | undefined
    let accepted = false
    await page.route('**/v1/comments**', (route) => {
      const request = route.request()
      if (request.method() === 'GET') {
        const anchor = posted?.anchor
        const items = anchor ? [{
          ...base, ...posted, id: id(858), author_kind: 'user', author_id: user, kind: 'suggestion',
          thread_root: null, anchor, start: 4, end: 6, distance: 0, trust: 'untrusted',
          status: accepted ? 'accepted' : 'open', can_accept: !accepted, bot_status: null, reconcile: false,
        }] : []
        return route.fulfill({ json: { items, revision: String(anchor?.kind === 'yjs' ? anchor.seq : 0), next_cursor: null } })
      }
      expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
      expect(request.headers()['idempotency-key']).toBeTruthy()
      if (request.url().endsWith('/accept')) {
        const anchor = posted?.anchor
        expect(request.postDataJSON()).toEqual({ start: 4, version: 1, revision: String(anchor?.kind === 'yjs' ? anchor.seq : 0) })
        accepted = true
      } else posted = request.postDataJSON()
      return route.fulfill({ json: { id: id(858), version: accepted ? 2 : 1, status: accepted ? 'accepted' : 'open' } })
    })
    await page.goto('/d/' + document)
    const editor = page.getByRole('textbox', { name: 'Document body' })
    await editor.click()
    await page.keyboard.insertText('🚲河边 雨量')
    await expect.poll(format === 'markdown' ? room.text : room.xml).toContain('雨量')
    await expect(page.getByRole('status')).toContainText('Synced')
    await page.keyboard.press('Control+End')
    await page.keyboard.press('Shift+ArrowLeft')
    await page.keyboard.press('Shift+ArrowLeft')
    await page.getByRole('button', { name: 'Comments', exact: true }).click()
    const panel = page.getByRole('complementary', { name: 'Comments' })
    await expect(panel.locator('blockquote')).toHaveText('雨量')
    await panel.getByLabel('Write a comment').fill('Clarify units')
    await panel.getByLabel('Suggest a change').check()
    await panel.getByLabel('Replace with').fill('降水量')
    await panel.getByRole('button', { name: 'Post' }).click()
    await expect(panel.locator('ins')).toHaveText('降水量')
    expect(posted).toMatchObject({ target: { document_id: document }, body: 'Clarify units',
      anchor: { kind: 'yjs', start: 4, quote: '雨量', start_rel: expect.any(String), end_rel: expect.any(String) } })
    await panel.getByRole('button', { name: 'Accept', exact: true }).click()
    expect(accepted).toBe(false)
    await expect(panel.getByRole('button', { name: 'Apply and save' })).toBeInViewport()
    await expect(editor).toContainText('雨量')
    expect(await page.evaluate(() => window.innerWidth >= window.document.documentElement.scrollWidth)).toBe(true)
    await page.screenshot({ path: testInfo.outputPath('comment-' + format + '.png') })
    await panel.getByRole('button', { name: 'Apply and save' }).click()
    await expect(panel.getByText('Accepted', { exact: true })).toBeVisible()
    expect(accepted).toBe(true)
  })
}

test('comments preserve file coordinates for text, table cells and normalized PDF selections', async ({ page }, testInfo) => {
  const { open, close, dialog } = await viewerLibrary(page, {
    'notes.txt': Buffer.from('🚲河边 雨量'), 't.csv': Buffer.from('North,Alpha\nWest,Beta'), 'sample.pdf': samplePdf(),
  })
  const posted: Schemas['CreateComment'][] = []
  await page.route('**/v1/comments**', (route) => {
    const request = route.request()
    if (request.method() === 'GET') return route.fulfill({ json: { items: [], revision: '1', next_cursor: null } })
    posted.push(request.postDataJSON())
    return route.fulfill({ status: 201, json: { id: id(865), version: 1, status: 'open' } })
  })
  const panel = dialog.getByRole('complementary', { name: 'Comments' })
  const toggle = dialog.getByRole('button', { name: 'Comments', exact: true })
  async function post(count: number) {
    await panel.getByLabel('Write a comment').fill('Review')
    await expect(panel.getByLabel('Suggest a change')).toHaveCount(count === 1 ? 1 : 0)
    await panel.getByRole('button', { name: 'Post' }).click()
    await expect.poll(() => posted.length).toBe(count)
    await expect(panel.getByLabel('Write a comment')).toHaveCount(0)
    await close()
  }
  await open('notes.txt')
  await dialog.locator('pre').evaluate((el) => {
    const range = document.createRange()
    const selection = window.getSelection()
    if (!selection || !el.firstChild) throw new Error('Missing preview text')
    range.setStart(el.firstChild, 5)
    range.setEnd(el.firstChild, 7)
    selection.removeAllRanges()
    selection.addRange(range)
  })
  await toggle.click()
  await expect(panel.locator('blockquote')).toHaveText('雨量')
  await post(1)
  expect(posted[0]).toMatchObject({ target: { library_item: id(600), version: id(700) },
    anchor: { kind: 'text', page: 0, start: 4, quote: '雨量' } })
  await open('t.csv')
  await dialog.getByText('North', { exact: true }).click()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowDown')
  await expect(dialog.getByText('Beta', { exact: true })).toBeFocused()
  await page.keyboard.press('Shift+Enter')
  await expect(dialog.getByText('Beta', { exact: true })).toHaveAccessibleDescription('Selected cell')
  await toggle.click()
  await expect(panel.locator('blockquote')).toContainText('A1 – B2')
  await post(2)
  expect(posted[1]?.anchor).toMatchObject({ kind: 'cells', row: 1, column: 1, end_row: 2, end_column: 2 })
  await open('sample.pdf')
  const canvas = dialog.locator('canvas')
  await expect(canvas).toBeVisible()
  await toggle.click()
  await expect(panel).toBeVisible()
  const bounds = await canvas.boundingBox()
  if (!bounds) throw new Error('Missing PDF canvas')
  await page.mouse.move(bounds.x + bounds.width * .2, bounds.y + bounds.height * .1)
  await page.mouse.down()
  await page.mouse.move(bounds.x + bounds.width * .6, bounds.y + bounds.height * .3)
  await page.mouse.up()
  await panel.getByRole('button', { name: 'Comment on selection' }).click()
  await expect(panel.locator('blockquote')).toHaveText('Page 1')
  await page.screenshot({ path: testInfo.outputPath('comment-pdf.png') })
  await post(3)
  expect(posted[2]?.anchor).toMatchObject({ kind: 'pdf', page: 1, x: expect.closeTo(.2, 2),
    y: expect.closeTo(.1, 2), width: expect.closeTo(.4, 2), height: expect.closeTo(.2, 2) })
})

async function installInbox(page: Page) {
  const live = await installLayouts(page)
  await page.route('**/v1/me', (route) => route.fulfill({ json: {
    user_id: user, username: 'Casey', is_admin: false, mfa_enabled: false, time_zone: 'Asia/Tokyo', email_verified_at: now,
  } }))
  await page.route('**/v1/features', (route) => route.fulfill({ json: { workspace: true, layouts: true, memory: true } }))
  function notice(n: number, kind: Schemas['NoticeKind'], source: Schemas['NoticeSource'], priority: Schemas['Priority'] = 'high'): Schemas['Notice'] {
    return {
      ...base, source, kind, priority, id: id(n), dedupe_key: null, read_at: null, snoozed_until: null,
      delivered: { in_app: priority !== 'low', digest: priority === 'low' },
      title: 'Fixture', body: '', link: 'https://example.invalid/untrusted', count: n === 901 ? 3 : 1,
    }
  }
  const entries = [
    notice(901, 'task.failed', { task_id: id(10), bot_id: botId }),
    notice(902, 'approval.requested', { approval_id: id(21), bot_id: botId }),
    notice(903, 'message.question', { message_id: question.id, conversation_id: chatId, bot_id: botId }),
    notice(904, 'memory.question', { question_id: id(22) }, 'normal'),
    notice(905, 'task.done', { task_id: id(11), bot_id: botId }, 'low'),
  ]
  const decisions: string[] = []
  const answers: string[] = []
  const loaded: string[] = []
  let stale = false
  let version = 0
  const prefs = { quiet_hours: { enabled: false, start: '22:00', end: '08:00', time_zone: 'UTC' },
    digest: { enabled: true }, channels: { in_app: true, minimum: 'normal' } }
  await page.route('**/v1/notifications**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname.endsWith('/action')) {
      loaded.push(url.pathname)
      if (stale) return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
      if (url.pathname.includes(id(902))) return route.fulfill({ json: { approval: {
        id: id(21), device_id: id(45), bot_id: botId, op: 'files.read', path: '/private/folder', detail: { description: '<untrusted>' },
      } } })
      if (url.pathname.includes(id(903))) return route.fulfill({ json: { question } })
      return route.fulfill({ json: { memory: { id: id(22), action: 'expire', created_at: now, existing_text: 'Private preference', proposed_text: null } } })
    }
    if (request.method() === 'GET') {
      const view = url.searchParams.get('view')
      const active = entries.filter((n) => !n.snoozed_until && n.delivered.in_app)
      const unread = active.filter((n) => !n.read_at)
      const results = view === 'unread' ? unread : view === 'later' ? entries.filter((n) => n.snoozed_until)
        : view === 'digest' ? entries.filter((n) => n.delivered.digest && !n.snoozed_until) : active
      const cursor = Number(url.searchParams.get('cursor'))
      const end = cursor + Math.min(4, Number(url.searchParams.get('limit')))
      return route.fulfill({ json: { items: results.slice(cursor, end), unread_count: unread.length,
        next_cursor: results.length > end ? String(end) : null } })
    }
    expect(request.headers()['idempotency-key']).toBeTruthy()
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (url.pathname.endsWith('/read')) {
      const { ids } = request.postDataJSON() as { ids: string[] }
      entries.forEach((n) => { if (ids.includes(n.id)) n.read_at = now })
    } else {
      const row = entries.find((n) => url.pathname.endsWith(n.id))
      if (!row) throw new Error('Unexpected inbox write')
      const data = request.postDataJSON() as Schemas['UpdateNotice']
      if (data.action === 'read' || data.action === 'unread') row.read_at = data.action === 'read' ? now : null
      else {
        if (data.action === 'snooze') row.read_at = null
        row.snoozed_until = data.snoozed_until ?? null
      }
    }
    return route.fulfill({ status: 204 })
  })
  await page.route('**/v1/notification-settings', async (route) => {
    const request = route.request()
    if (request.method() === 'PUT') {
      const data = request.postDataJSON() as Schemas['Preferences']
      if (data.version !== version) return route.fulfill({ status: 409, json: { error: { code: 'version_conflict' } } })
      expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
      Object.assign(prefs, data)
      version++
    }
    return route.fulfill({ json: { ...prefs, version } })
  })
  await page.route('**/v1/approvals/*/decide', (route) => {
    expect(route.request().url()).toContain(id(21))
    decisions.push((route.request().postDataJSON() as { decision: string }).decision)
    return route.fulfill({ json: { status: 'approved' } })
  })
  await page.route('**/v1/memory/questions/*', (route) => {
    expect(route.request().url()).toContain(id(22))
    answers.push((route.request().postDataJSON() as { answer: string }).answer)
    return route.fulfill({ status: 204 })
  })
  function refresh() {
    live.sockets.at(-1)?.route.send(JSON.stringify({ seq: 'n1', ch: 'notifications', type: 'notification.changed',
      data: { owner_kind: 'user', owner_id: user, payload: { user_id: user, reason: 'received' } },
    }))
  }
  return { ...live, loaded, decisions, answers, prefs, conflict: () => { version++ },
    expire() { stale = true; refresh() },
    workflow() {
      entries.unshift({ ...notice(907, 'workflow.notice', { workflow_step_id: id(27) }), body: 'Report <b>ready</b>' })
      refresh()
    },
    receive() { entries.push(notice(906, 'task.done', { task_id: id(12) }, 'normal')); refresh() },
  }
}

test('inbox groups notifications, restores reminders, refreshes over WS and reads only loaded rows', async ({ page }, testInfo) => {
  const live = await installInbox(page)
  await page.goto('/workspace')
  await page.getByRole('link', { name: 'Inbox 4 unread' }).click()
  await expect(page).toHaveURL(/\/inbox$/)
  await expect(page.getByText('3 merged notifications')).toBeVisible()
  expect(live.loaded).toEqual([])
  await expect(page.locator('main a[href^="https:"]')).toHaveCount(0)
  const entry = page.getByRole('article').filter({ hasText: 'Task failed' })
  await expect(entry.getByRole('link')).toHaveAttribute('href', '/tasks?focus=' + id(10))
  await page.screenshot({ path: testInfo.outputPath('inbox.png'), fullPage: true })
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.getByRole('combobox', { name: 'Group by' }).selectOption('source')
  await expect(page.getByRole('heading', { name: 'Researcher 3' })).toBeVisible()
  await entry.getByRole('button', { name: 'Snooze for 1 hour' }).click()
  await expect(entry).toHaveCount(0)
  await page.getByRole('button', { name: 'Later', exact: true }).click()
  await entry.getByRole('button', { name: 'Resume now' }).click()
  await expect(page.getByText('Nothing snoozed')).toBeVisible()
  await page.getByRole('button', { name: 'Digest', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Task completed' })).toBeVisible()
  await page.getByRole('button', { name: 'All', exact: true }).click()
  await entry.getByRole('button', { name: 'Mark as read' }).click()
  await entry.getByRole('button', { name: 'Mark as unread' }).click()
  await expect(page.getByRole('link', { name: 'Inbox 4 unread' })).toBeVisible()
  await expect.poll(() => live.sockets.at(-1)?.subscribed.some(({ name }) => name === 'notifications')).toBe(true)
  live.receive()
  await expect(page.getByRole('link', { name: 'Inbox 5 unread' })).toBeVisible()
  await page.getByRole('button', { name: 'Mark loaded as read' }).click()
  await expect(page.getByRole('link', { name: 'Inbox 1 unread' })).toBeVisible()
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(page.getByRole('article')).toHaveCount(5)
  await page.getByRole('button', { name: 'Unread', exact: true }).click()
  await expect(page.getByRole('article')).toHaveCount(1)
  await page.getByRole('button', { name: 'Mark loaded as read' }).click()
  await expect(page.getByText('No unread notifications')).toBeVisible()
})

test('workflow notices show literal text and only offer read and reminder actions', async ({ page }) => {
  const live = await installInbox(page)
  live.workflow()
  await page.goto('/inbox')
  const entry = page.getByRole('article').filter({ hasText: 'Workflow update' })
  await expect(entry.getByText('Report <b>ready</b>')).toBeVisible()
  await expect(entry.getByRole('button')).toHaveCount(2)
  await entry.getByRole('button', { name: 'Mark as read' }).click()
  await expect(entry.getByRole('button', { name: 'Mark as unread' })).toBeVisible()
  await expect(entry.getByRole('button', { name: 'Snooze for 1 hour' })).toBeVisible()
  expect(live.loaded).toEqual([])
})

test('inbox decisions use live details, one-time consent and original question endpoints', async ({ page }) => {
  const live = await installInbox(page)
  await page.goto('/inbox')
  const open = (title: string) => page.getByRole('article').filter({ hasText: title }).getByRole('button', { name: 'Review', exact: true }).click()
  await open('Device approval needed')
  await expect(page.getByText('/private/folder')).toBeVisible()
  await page.getByRole('button', { name: 'Allow once' }).click()
  expect(live.decisions).toEqual([])
  await page.getByRole('button', { name: 'Confirm one-time access' }).click()
  await expect.poll(() => live.decisions).toEqual(['once'])
  await open('Choose a task')
  await page.getByRole('button', { name: 'Measure latency' }).click()
  await expect.poll(() => live.chosen).toEqual(['measure'])
  await open('Review a memory conflict')
  await expect(page.getByText('Private preference')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Keep both' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Keep the current version' }).click()
  await expect.poll(() => live.answers).toEqual(['keep_old'])
  await page.reload()
  await open('Device approval needed')
  await expect(page.getByRole('button', { name: 'Deny' })).toBeVisible()
  live.expire()
  await expect(page.getByText('This request was handled or is no longer available.')).toBeVisible()
  await expect(page.getByText('/private/folder')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Deny' })).toHaveCount(0)
})

test.describe('Chinese mobile inbox', () => {
  test.use({ locale: 'zh-CN', viewport: { width: 375, height: 812 } })
  test('inbox keeps stale settings from overwriting a concurrent change', async ({ page }, testInfo) => {
    const live = await installInbox(page)
    await page.goto('/inbox')
    await page.getByRole('article').filter({ hasText: '设备操作等待审批' }).getByRole('button', { name: '处理', exact: true }).click()
    await expect(page.getByText('/private/folder')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await page.screenshot({ path: testInfo.outputPath('inbox-mobile-zh.png'), fullPage: true })
    await page.getByRole('button', { name: '拒绝' }).click()
    await expect.poll(() => live.decisions).toEqual(['deny'])
    await page.getByRole('button', { name: '通知设置' }).click()
    await page.getByRole('checkbox', { name: '开启免打扰' }).check()
    await expect(page.getByLabel('时区', { exact: true })).toHaveValue('Asia/Tokyo')
    live.conflict()
    await page.getByRole('button', { name: '保存设置' }).click()
    await page.getByRole('button', { name: '加载最新设置' }).click()
    await expect(page.getByRole('checkbox', { name: '开启免打扰' })).not.toBeChecked()
    await page.getByRole('checkbox', { name: '开启免打扰' }).check()
    await page.getByLabel('时区', { exact: true }).fill('Asia/Shanghai')
    await page.getByRole('combobox', { name: '最低提醒优先级' }).selectOption('high')
    await page.getByRole('button', { name: '保存设置' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect(live.prefs.quiet_hours).toMatchObject({ enabled: true, time_zone: 'Asia/Shanghai' })
    expect(live.prefs.channels.minimum).toBe('high')
  })
})

async function installActions(page: Page) {
  await installLayouts(page)
  const actions: Schemas['Action'][] = [
    { id: id(780), target_owner_id: user, target_id: id(101), actor: 'bot', actor_id: botId,
      action: 'record.update', scope_id: labScope, run_id: id(781), sensitive: false, created_at: now,
      undoable: true, before_version: 3, after_version: 4 },
    { id: id(782), target_owner_id: user, target_id: id(103), actor: 'user', actor_id: user, sensitive: false,
      action: 'file.write', scope_id: 'user:' + user, created_at: now, undoable: true, before_version: 1, after_version: 2 },
    { id: id(783), target_owner_id: user, target_id: id(104), actor: 'user', actor_id: user, sensitive: false,
      action: 'device.command', scope_id: 'user:' + user, created_at: now, undoable: false, before_version: 0, after_version: 0 },
    { id: id(784), target_owner_id: user, target_id: id(105), actor: 'writer', sensitive: false, action: 'memory.add',
      scope_id: 'user:' + user, created_at: now, undoable: true, before_version: 0, after_version: 1 },
  ]
  const writes: string[] = []
  await page.route('**/v1/records/' + id(101) + '/history', (route) => route.fulfill({ json: [
    { version: 5, title: 'Latest note', body: { text: 'Changes retained' } },
    { version: 4, title: 'Original note', body: { text: 'Previous edit' } },
  ] }))
  await page.route('**/v1/actions**', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const filter = url.searchParams
    if (request.method() === 'GET') {
      const visible = actions.filter((row) => (!filter.has('actor') || filter.get('actor') === row.actor)
        && (!filter.has('scope') || row.scope_id.startsWith(filter.get('scope') ?? '')))
      const start = filter.get('cursor') === 'older' ? 3 : 0
      return route.fulfill({ json: { items: visible.slice(start, start + 3), next_cursor: visible.length > start + 3 ? 'older' : null } })
    }
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    expect(request.headers()['idempotency-key']).toBeTruthy()
    const row = actions.find((entry) => url.pathname.endsWith('/' + entry.id + '/undo'))
    if (!row || !row.undoable || row.undone_at) throw new Error('Unexpected undo request')
    writes.push(row.action)
    if (row.action === 'record.update') return route.fulfill({ status: 409,
      json: { error: { code: 'version_conflict', details: { expected: 4, current: 5 } } } })
    row.undone_at = now
    return route.fulfill({ status: 204 })
  })
  return writes
}

test('action history filters, paginates and undoes one confirmed change', async ({ page }, testInfo) => {
  const writes = await installActions(page)
  await page.goto('/workspace')
  await page.getByRole('link', { name: 'History', exact: true }).click()
  await expect(page).toHaveURL(/\/actions$/)
  const log = page.getByRole('article')
  await expect(log).toHaveCount(3)
  await expect(log.filter({ hasText: 'Device command' }).getByRole('button', { name: 'Undo' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(log).toHaveCount(4)
  await page.screenshot({ path: testInfo.outputPath('history.png'), fullPage: true })
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  await page.getByRole('combobox', { name: 'Actor' }).selectOption('bot')
  await expect(log).toHaveCount(1)
  await expect(log).toContainText('Researcher')
  await page.getByRole('combobox', { name: 'Scope' }).selectOption(labScope)
  await page.getByRole('combobox', { name: 'Actor' }).selectOption('')
  await expect(log).toHaveCount(1)
  await page.getByRole('combobox', { name: 'Scope' }).selectOption('')
  const file = log.filter({ hasText: 'File updated' })
  await expect(file.getByRole('link')).toHaveAttribute('href', '/library?focus=' + id(103))
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(file).toContainText('Files are read-only')
  await expect(file.getByRole('button', { name: 'Undo' })).toHaveCount(0)
  await page.setViewportSize({ width: 1280, height: 850 })
  await file.getByRole('button', { name: 'Undo' }).click()
  await page.getByRole('button', { name: 'Cancel' }).click()
  expect(writes).toEqual([])
  await file.getByRole('button', { name: 'Undo' }).click()
  await page.getByRole('button', { name: 'Confirm undo' }).click()
  await expect(file.getByRole('status')).toHaveText('Undone')
  await expect(file.getByRole('button')).toHaveCount(0)
  expect(writes).toEqual(['file.write'])
})

test.describe('Chinese mobile action history', () => {
  test.use({ locale: 'zh-CN', viewport: { width: 375, height: 812 } })
  test('action history preserves the latest content on conflict', async ({ page }, testInfo) => {
    const writes = await installActions(page)
    await page.goto('/actions')
    const item = page.getByRole('article').filter({ hasText: '修改记录' })
    await item.getByRole('button', { name: '撤销' }).click()
    await page.getByRole('button', { name: '确认撤销' }).click()
    await expect(item.getByRole('alert')).toContainText('第 4 版更新到第 5 版')
    await item.getByRole('button', { name: '查看当前内容' }).click()
    await expect(item.locator('del')).toHaveText('Previous edit')
    await expect(item.locator('ins')).toHaveText('Changes retained')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()
    await page.screenshot({ path: testInfo.outputPath('history-zh.png'), fullPage: true })
    expect(writes).toEqual(['record.update'])
  })
})


test('template library keeps instantiated content on upgrade and supports independent copies', async ({ page }, testInfo) => {
  await installLayouts(page)
  const rows: Schemas['Template'][] = [
    { id: id(810), name: 'Desk', source: 'builtin', version: 1, kind: 'layout', body: { tree: { type: 'group', tabs: ['tasks', 'records'], active: 'tasks' } } },
    { id: id(811), name: 'Review', source: 'builtin', version: 1, kind: 'workflow', body: { steps: ['Read', 'Compare'] } },
  ]
  const copies: Schemas['Instance'][] = []
  await page.route('**/v1/template-instances**', (route) => route.fulfill({ json: {
    items: copies.map((entry) => ({ ...entry, latest: rows.find((item) => item.id === entry.template_id)?.version })), next_cursor: null,
  } }))
  await page.route('**/v1/templates**', (route) => {
    const request = route.request()
    const source = rows.at(-1)
    if (!source) throw new Error('Missing template')
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET') return route.fulfill({ json: path === '/v1/templates' ? { items: rows, next_cursor: null } : source })
    expect(request.headers()['idempotency-key']).toBeTruthy()
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (path.endsWith('/instantiate')) {
      expect(request.postDataJSON().version).toBe(source.version)
      copies.push({ kind: source.kind, name: source.name, body: source.body, version: source.version, template_id: source.id, id: id(830 + copies.length), latest: source.version, created_at: now })
      return route.fulfill({ status: 201, json: { id: copies.at(-1)?.id, version: source.version } })
    }
    const updated = request.method() === 'PUT'
    const row = { ...request.postDataJSON(), id: id(820), source: 'user', version: updated ? 2 : 1 }
    if (updated) rows.pop()
    rows.push(row)
    return route.fulfill({ status: updated ? 200 : 201, json: { id: row.id, version: row.version } })
  })
  await page.goto('/workspace')
  await page.getByRole('link', { name: 'Templates', exact: true }).click()
  await page.getByRole('button', { name: 'New template' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Name').fill('Lab prompt')
  await dialog.getByLabel('Prompt text').fill('Cite each source')
  await dialog.getByRole('button', { name: 'Save template' }).click()
  const row = page.getByRole('article').filter({ hasText: 'Lab prompt' })
  await row.getByRole('button', { name: 'Use template' }).click()
  await dialog.getByRole('button', { name: 'Create copy' }).click()
  await expect(row.getByRole('button', { name: 'Start a conversation' })).toBeVisible()
  await page.getByRole('button', { name: 'All templates' }).click()
  await row.getByRole('button', { name: 'Edit template' }).click()
  await dialog.getByLabel('Prompt text').fill('Summarise each source')
  await dialog.getByRole('button', { name: 'Save template' }).click()
  await expect(row).toContainText('Summarise each source')
  await page.screenshot({ path: testInfo.outputPath('templates.png'), fullPage: true })
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter((issue) => ['critical', 'serious'].includes(issue.impact ?? ''))).toEqual([])
  await page.getByRole('button', { name: 'My copies' }).click()
  await expect(row).toContainText('Version 2 available')
  await expect(row).toContainText('Cite each source')
  await row.getByRole('button', { name: 'Create from latest' }).click()
  await dialog.getByRole('button', { name: 'Create copy' }).click()
  await expect(row).toHaveCount(2)
  expect(copies.map((copy) => copy.body.text)).toEqual(['Cite each source', 'Summarise each source'])
})

test('workspace handoff restores a private layout and conversation presence is ephemeral', async ({ page }, testInfo) => {
  const live = await installLayouts(page)
  const packets: Schemas['Packet'][] = []
  await page.route('**/v1/devices?**', (route) => route.fulfill({ json: { items: [
    { id: id(822), name: 'Notebook', revoked_at: null }, { id: id(823), name: 'Shared', shared_by: user },
  ] } }))
  await page.route('**/v1/handoffs**', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { id: id(824), packet: packets.at(-1), created_at: now } })
    expect(route.request().headers()['idempotency-key']).toBeTruthy()
    expect(route.request().headers()['x-csrf-token']).toBe('fixture-csrf')
    const packet = route.request().postDataJSON() as Schemas['Packet']
    packets.push(packet)
    return route.fulfill({ status: 201, json: packet.to_bot ? { task_id: id(825) } : { link: '/workspace?handoff=' + id(824) } })
  })
  await page.goto('/workspace')
  await expect(page.getByText(prompt)).toBeVisible()
  await expect.poll(() => live.sockets.at(-1)?.subscribed.some(({ name }) => name === 'conversation:' + chatId)).toBe(true)
  live.sockets.at(-1)?.route.send(JSON.stringify({ ch: 'conversation:' + chatId, type: 'presence',
    users: [{ id: user, self: false, activity: 'typing', cursor: 17 }], bots: [{ id: botId, stage: 'generating' }] }))
  await expect(page.getByText(/Typing in another window/)).toBeVisible()
  await expect(page.getByText('Researcher · Generating')).toBeVisible()
  await page.getByRole('button', { name: 'Hand off work' }).first().click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Hand off to').selectOption('device')
  await dialog.getByRole('combobox', { name: 'My device' }).selectOption(id(822))
  await expect(dialog.getByRole('option', { name: 'Shared' })).toHaveCount(0)
  await dialog.getByLabel('Work summary').fill('Research handoff')
  await dialog.getByLabel('Next step').fill('Check the result')
  await page.screenshot({ path: testInfo.outputPath('handoff.png') })
  await dialog.getByRole('button', { name: 'Create handoff link' }).click()
  await dialog.getByRole('link').click()
  await expect(page).toHaveURL('/workspace?handoff=' + id(824))
  await expect(dialog).toContainText('Research handoff')
  expect(packets[0]?.layout?.tree).toBeTruthy()
  expect(packets[0]?.refs).toContainEqual({ kind: 'conversation', id: chatId })
  await dialog.getByRole('button', { name: 'Open layout' }).click()
  await expect(page.getByText(prompt)).toBeVisible()
  await page.goto('/c/' + chatId)
  await page.getByRole('button', { name: 'Hand off work' }).click()
  await dialog.getByRole('combobox', { name: 'Bot', exact: true }).selectOption(botId)
  await dialog.getByLabel('Work summary').fill('Research task')
  await dialog.getByLabel('Selected text (optional)').fill('Only this excerpt')
  await dialog.getByRole('button', { name: 'Create task' }).click()
  await expect(dialog.getByRole('link', { name: 'View task' })).toBeVisible()
  expect(packets[1]).toEqual({ summary: 'Research task', to_bot: botId,
    refs: [{ kind: 'conversation', id: chatId }, { kind: 'selection', text: 'Only this excerpt' }] })
})

test('editing a bot template keeps the pinned role until explicitly upgraded', async ({ page }) => {
  await installLayouts(page)
  let row: Schemas['Template'] = {
    id: id(850), kind: 'bot', name: 'Planning', version: 1, source: 'user',
    body: { role: 'general', version: 1, instructions: 'Collect evidence.' },
  }
  await page.route('**/v1/role-templates', (route) => route.fulfill({ json: [
    { id: 'general', version: 2, name: 'General' },
  ] }))
  await page.route('**/v1/templates**', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { items: [row], next_cursor: null } })
    expect(route.request().method()).toBe('PUT')
    const draft = route.request().postDataJSON()
    row = { ...row, name: draft.name, body: draft.body, version: row.version + 1 }
    return route.fulfill({ json: { id: row.id, version: row.version } })
  })
  await page.goto('/templates')
  const dialog = page.getByRole('dialog')
  for (const version of [1, 2]) {
    await page.getByRole('button', { name: 'Edit template' }).click()
    const role = dialog.getByRole('combobox')
    await expect(role.locator('option:checked')).toHaveText('General · v1')
    if (version === 2) await role.selectOption({ label: 'General · v2' })
    await dialog.getByLabel('Name').fill('Plan ' + version)
    await dialog.getByRole('button', { name: 'Save template' }).click()
    await expect(page.getByRole('heading', { name: 'Plan ' + version })).toBeVisible()
    expect(row.body.version).toBe(version)
  }
})

test.describe('mobile workbench', () => {
  test.use({ viewport: { width: 360, height: 800 }, hasTouch: true, isMobile: true, locale: 'en-US' })

  test('command palette follows repeated keyboard navigation between mobile tabs', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await installInbox(page)
    await page.goto('/')
    await expect(page.getByRole('link', { name: 'Research planning' })).toBeVisible()
    const palette = page.getByRole('dialog', { name: 'Global search' })
    const input = palette.getByRole('combobox')
    const current = page.locator('[data-mobile-tabs] a[aria-current=page]')
    const samples: { path: string; open: number; navigate: number }[] = []
    for (let i = 0; i < 30; i++) {
      const command = i % 2 === 0 ? 'Tasks' : 'Inbox'
      const path = command === 'Tasks' ? '/tasks' : '/inbox'
      const open = await sampleShortcut(page, 'open')
      await expect(input).toBeFocused()
      await expect(input).toHaveValue('')
      await input.fill(command)
      await expect(palette.getByRole('option', { selected: true })).toContainText(command)
      const navigate = await sampleShortcut(page, path)
      await expect(palette).toBeHidden()
      await expect(current).toHaveAttribute('href', path)
      samples.push({ path, open, navigate })
    }
    const p95 = (field: 'open' | 'navigate') =>
      samples.map((s) => s[field]).sort((a, b) => a - b)[Math.ceil(samples.length * 0.95) - 1]
    const metrics = { count: samples.length, openP95Ms: p95('open'), navigationP95Ms: p95('navigate') }
    await testInfo.attach('mobile-commands', {
      body: JSON.stringify({ ...metrics, samples }), contentType: 'application/json',
    })
    console.log(JSON.stringify({ name: 'mobile-commands', ...metrics }))
  })

  test('keeps chats, task controls, unread notices and devices within reach', async ({ page }, testInfo) => {
    await installInbox(page)
    const device = { id: id(504), name: 'Workshop'.repeat(12), shared_by: id(99), permissions: { 'device.view': true }, status: 'offline' }
    await page.route('**/v1/devices**', (route) => {
      const path = new URL(route.request().url()).pathname
      return route.fulfill({ json: path.endsWith('/capabilities') ? [] :
        path.endsWith(device.id) ? device : { items: [device], next_cursor: null } })
    })
    await page.goto('/')
    const tabs = page.locator('[data-mobile-tabs]')
    const links = tabs.getByRole('link')
    await expect(links).toHaveCount(4)
    await expect(links.nth(2)).toHaveAccessibleName('Inbox 4 unread')
    const check = async (active: number) => {
      await expect(links.nth(active)).toHaveAttribute('aria-current', 'page')
      await expect(tabs.locator('[aria-current=page]')).toHaveCount(1)
      for (const tab of await links.all()) await expect(tab).toBeInViewport({ ratio: 1 })
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    }
    await check(0)
    const chat = page.getByRole('link', { name: 'Research planning' })
    await expect(chat).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath('mobile-chats.png') })
    await chat.click()
    const composer = page.getByRole('textbox', { name: 'Message your bot or start a task' })
    await expect(composer).toBeInViewport()
    await check(0)
    await composer.fill('Unsent draft')
    await links.nth(1).click()
    const task = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Review sources' }) })
    await task.getByRole('button', { name: 'Pause', exact: true }).click()
    await expect(task.getByText('Paused', { exact: true })).toBeVisible()
    await task.getByRole('button', { name: 'Resume', exact: true }).click()
    await expect(task.getByText('Queued', { exact: true })).toBeVisible()
    await check(1)
    await links.nth(2).click()
    await expect(page.getByText('Device approval needed')).toBeVisible()
    await check(2)
    await links.nth(3).click()
    const deviceLink = page.getByRole('link', { name: device.name })
    await expect(deviceLink).toBeVisible()
    await check(3)
    await deviceLink.click()
    await expect(page.getByRole('heading', { level: 1, name: device.name })).toBeVisible()
    await check(3)
    await links.nth(0).click()
    await chat.click()
    await expect(composer).toHaveValue('Unsent draft')
    await check(0)
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Retry sending' })).toBeEnabled()
    const endpoint = '/v1/conversations/' + chatId + '/messages'
    let release!: () => void
    const deferred = new Promise<void>((resolve) => { release = resolve })
    await page.route('**' + endpoint, async (route) => {
      await deferred
      await route.fallback()
    }, { times: 1 })
    const sent = page.waitForRequest((request) => request.url().endsWith(endpoint) && request.method() === 'POST')
    const delivered = page.waitForResponse((reply) => reply.url().endsWith(endpoint) && reply.status() === 201)
    await page.getByRole('button', { name: 'Retry sending' }).click()
    await sent
    await links.nth(3).click()
    await expect(composer).toHaveCount(0)
    release()
    await delivered
    await links.nth(0).click()
    await chat.click()
    await expect(composer).toBeEmpty()
    await expect(page.getByText('Unsent draft', { exact: true })).toBeVisible()
    const scan = await new AxeBuilder({ page }).analyze()
    expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
  })

  test('installs only on request and preserves access to secondary pages', async ({ page }, testInfo) => {
    await installLayouts(page)
    await page.goto('/')
    const menu = page.getByRole('button', { name: 'More tools' })
    await expect(menu).toBeVisible()
    await expect(page.locator('link[rel=manifest]')).toHaveCount(1)
    const manifest = await page.request.get('/manifest.webmanifest')
    expect(await manifest.json()).toMatchObject({ name: 'Mantle', start_url: '/', display: 'standalone' })
    await menu.click()
    const dialog = page.getByRole('dialog', { name: 'More tools' })
    await expect(dialog).toContainText('Add to Home Screen')
    const offer = () => page.evaluate(() => {
      const event = Object.assign(new Event('beforeinstallprompt', { cancelable: true }), {
        prompt: async () => { document.body.dataset.prompts = String(Number(document.body.dataset.prompts ?? 0) + 1) },
      })
      return window.dispatchEvent(event)
    })
    expect(await offer()).toBe(false)
    const install = dialog.getByRole('button', { name: 'Install Mantle' })
    await expect(install).toBeVisible()
    await expect(page.locator('body')).not.toHaveAttribute('data-prompts')
    await page.screenshot({ path: testInfo.outputPath('mobile-menu.png') })
    await install.click()
    await expect(page.locator('body')).toHaveAttribute('data-prompts', '1')
    await expect(dialog).toContainText('Add to Home Screen')
    await expect(install).toHaveCount(0)
    await offer()
    await install.click()
    await page.evaluate(() => window.dispatchEvent(new Event('appinstalled')))
    await expect(dialog).toContainText('Mantle is installed')
    await expect(install).toHaveCount(0)
    await dialog.locator('a[href="/workspace"]').click()
    await expect(dialog).toHaveCount(0)
    await expect(page.locator('[data-panel]')).toHaveCount(1)
    await expect(page.getByRole('button', { name: 'Save layout' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Global search' })).toBeVisible()
    await menu.click()
    await dialog.locator('a[href="/library"]').click()
    await expect(page).toHaveURL(/\/library$/)
    await expect(page.locator('[data-mobile-tabs] a')).toHaveCount(4)
  })
})

test('the worker serves an offline retry only for shell navigations and never caches user data', async ({ page, context }) => {
  await installLayouts(page)
  await page.goto('/inbox')
  await expect(page.locator('link[rel=manifest]')).toHaveCount(1)
  // Dev mode doesn't register workers on a developer's origin. Use this test's isolated context.
  await page.evaluate(async () => {
    await navigator.serviceWorker.register('/sw.js', { scope: '/' })
    await navigator.serviceWorker.ready
  })
  await page.reload()
  await expect(page.locator('[data-mantle-workspace]')).toBeVisible()
  expect(await page.evaluate(() => !!navigator.serviceWorker.controller)).toBe(true)
  await page.unrouteAll({ behavior: 'wait' })
  await context.route('**/v1/notifications', (route) => route.fulfill({ status: 401, body: 'Sign in' }))
  await context.route('**/workspace', (route) => {
    if (route.request().serviceWorker()) return route.abort('internetdisconnected')
    return route.continue()
  })
  const denied = await page.evaluate(async () => {
    const reply = await fetch('/v1/notifications')
    return [reply.status, await reply.text()]
  })
  expect(denied).toEqual([401, 'Sign in'])
  const response = await page.goto('/workspace')
  expect(response?.fromServiceWorker()).toBe(true)
  expect(response?.status()).toBe(503)
  expect(response?.headers()['cache-control']).toBe('no-store')
  await expect(page.getByRole('link', { name: 'Retry' })).toHaveCSS('background-color', 'rgb(62, 92, 201)')
  await expect(page.getByRole('link', { name: 'Retry' })).toBeVisible()
  expect(await page.evaluate(() => caches.keys())).toEqual([])
  await context.route('**/workspace', (route) => route.fulfill({ status: 403, body: 'Forbidden' }))
  await page.getByRole('link', { name: 'Retry' }).click()
  await expect(page.locator('body')).toHaveText('Forbidden')
})

test('narrowing a device upload aborts the transfer before commit', async ({ page }) => {
  await installLayouts(page)
  const owned = { id: id(301), name: 'Studio', status: 'online', revoked_at: null }
  const modes: string[] = []
  await page.route('**/v1/devices**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (!path.endsWith('/invoke')) {
      return route.fulfill({ json: path.endsWith(owned.id) ? owned : { items: [owned], next_cursor: null } })
    }
    const { op, args } = request.postDataJSON() as { op: string; args: { mode: string } }
    if (op === 'system.info') return route.fulfill({ json: { ok: true, data: { allowed: ['/work'] } } })
    if (op === 'files.list') return route.fulfill({ json: { ok: true, data: { path: '/work', entries: [] } } })
    expect(op).toBe('files.write')
    modes.push(args.mode)
    if (args.mode === 'stage') await page.setViewportSize({ width: 375, height: 812 })
    return route.fulfill({ json: { ok: true, data: {} } })
  })
  await page.goto('/files/' + owned.id)
  await page.locator('input[type=file]').setInputFiles({ name: 'draft.txt', mimeType: 'text/plain', buffer: Buffer.from('test') })
  await expect.poll(() => modes).toEqual(['stage', 'abort'])
  await expect(page.locator('input[type=file]')).toHaveCount(0)
})

test('account changes on refocus rebind mobile tabs without the previous draft', async ({ page }) => {
  await page.clock.install()
  await installLayouts(page)
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/c/' + chatId)
  const input = page.getByRole('textbox', { name: 'Message your bot or start a task' })
  await input.fill('Private draft')
  const next = id(3001)
  let refreshes = 0
  await page.route('**/v1/auth/session', (route) => {
    refreshes++
    return route.fulfill({ json: { csrf_token: 'new-session', user_id: next, mfa_pending: false } })
  })
  await page.route('**/v1/me', (route) => route.fulfill({ json: {
    user_id: next, username: 'Morgan', is_admin: false, mfa_enabled: false, time_zone: 'UTC', email_verified_at: now,
  } }))
  await page.clock.fastForward(31_000)
  await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
  await expect.poll(() => refreshes).toBeGreaterThan(0)
  await expect(input).toHaveValue('')
  await page.getByRole('button', { name: 'More tools' }).click()
  await expect(page.getByRole('dialog')).toContainText('Morgan')
})

test('a paused library transfer cannot follow a search result into another project', async ({ page }) => {
  await installLayouts(page)
  const item = { ...base, id: id(609), name: 'result.md', scope_id: labScope, kind: 'file', parent_id: null,
    tags: [], current_version_id: id(610), deleted_at: null, url: null, provenance: {}, trust: 'untrusted' }
  const starts: string[] = []
  await page.route('**/v1/library?**', (route) => route.fulfill({ json: { items: [], next_cursor: null } }))
  await page.route('**/v1/library/**', (route) => route.fulfill({ json: route.request().url().includes('/versions')
    ? { items: [], next_cursor: null } : item }))
  await page.route('**/v1/uploads', (route) => {
    starts.push((route.request().postDataJSON() as { scope_id: string }).scope_id)
    return route.abort('connectionreset')
  })
  await page.route('**/v1/search?**', (route) => route.fulfill({ json: { partial: false, items: [
    { id: item.id, kind: 'file', title: item.name, scope_id: labScope, path: '/result.md', snippet: '', updated_at: now },
  ] } }))
  await page.goto('/library')
  await page.locator('input[type=file]').setInputFiles({ name: 'private.txt', mimeType: 'text/plain', buffer: Buffer.from('test') })
  const resume = page.getByRole('button', { name: 'Resume upload' })
  await expect(resume).toBeVisible()
  await page.setViewportSize({ width: 375, height: 812 })
  await page.getByRole('button', { name: 'Global search' }).click()
  const search = page.getByRole('dialog', { name: 'Global search' })
  await search.getByRole('combobox').fill('/result')
  await search.getByRole('option').click()
  await expect(page.getByRole('heading', { name: item.name })).toBeVisible()
  await page.getByRole('link', { name: 'Back to list' }).click()
  await expect(page.locator('[data-panel=library]')).toContainText('Vision')
  await page.setViewportSize({ width: 1280, height: 850 })
  await expect(page.getByRole('button', { name: 'Upload file' })).toBeVisible()
  await expect(resume).toHaveCount(0)
  await expect(page.getByText('private.txt')).toHaveCount(0)
  expect(starts).toEqual(['user:' + user])
})

test('long mobile conversations virtualize rows and refresh both replies when the parent changes', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const { messages, sockets } = await installLayouts(page)
  const channel = 'conversation:' + chatId
  // Model an already-loaded history in one response. Pagination is exercised separately.
  messages.length = 0
  for (let i = 0; i < 10_000; i++) {
    messages.push({ ...question, id: id(10_000 + i), content: [{ type: 'text', text: 'Journal entry ' + i }],
      reply_to: i === 9_999 ? id(10_000) : null })
  }
  const first = messages[0]
  if (!first) throw new Error('Missing fixture parent')
  await page.goto('/c/' + chatId)
  const feed = page.locator('div[tabindex="0"][aria-label="Conversations"]')
  const parent = feed.locator('[data-index="0"]')
  const latest = feed.locator('[data-index="9999"]')
  await expect(latest).toBeInViewport()
  await expect(latest.locator('blockquote')).toHaveText('Journal entry 0')
  await sampleScroll(feed, 'chat-10000', testInfo)
  expect(await feed.locator('[data-index]').count()).toBeLessThan(80)
  await feed.evaluate((el) => { el.scrollTop = 0 })
  await expect(parent).toBeInViewport()
  await parent.getByRole('button', { name: /Reply to message/ }).click()
  await expect(page.getByText('Replying to Journal entry 0')).toBeVisible()
  await page.getByRole('button', { name: 'Jump to latest' }).click()
  await expect(latest).toBeInViewport()
  await expect(parent).toHaveCount(0)
  const socket = sockets.find((ws) => ws.subscribed.some((item) => item.name === channel))
  if (!socket) throw new Error('No conversation subscription')
  first.content = [{ type: 'text', text: 'Updated parent' }]
  socket.route.send(JSON.stringify({ op: 'resync', ch: channel }))
  await expect(latest.locator('blockquote')).toHaveText('Updated parent')
  await expect(page.getByText('Replying to Updated parent')).toBeVisible()
  first.status = 'redacted'
  socket.route.send(JSON.stringify({ op: 'resync', ch: channel }))
  await expect(latest.locator('blockquote')).toHaveText('Replying to')
  await expect(page.getByText(/Updated parent/)).toHaveCount(0)
  await feed.evaluate((el) => { el.scrollTop = 0 })
  await expect(parent).toContainText('Deleted message')
  await expect(parent.getByRole('button', { name: /Reply to message/ })).toHaveCount(0)
  expect(await feed.locator('[data-index]').count()).toBeLessThan(80)
})

test('M5 approvals show sources and require deliberate consent on mobile', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await installInbox(page)
  await page.route('**/v1/features', (route) => route.fulfill({ json: { workspace: true, layouts: true, approvals: true } }))
  const request = {
    id: id(944), device_id: null, bot_id: botId, op: 'tool.execute', op_class: 'permission', path: 'project:paper',
    action: { class: 'memory.write', operation: 'memory.remember', irreversible: false, scope: 'project:paper' },
    summary: 'Remember a delivery preference', tainted_by: ['email:message-7'], detail: {}, expires_at: '2030-04-08T10:30:00Z',
    status: 'pending', created_at: now, task_id: id(11), decided_at: null, remember: false, message_id: null,
  } satisfies Schemas['ApprovalReply']
  const rows: Schemas['ApprovalReply'][] = [request, { ...request, id: id(945), tainted_by: [], summary: 'Save a project note' }]
  const decisions: string[] = []
  await page.route('**/v1/approvals**', async (route) => {
    const req = route.request()
    if (req.method() === 'GET') return route.fulfill({ json: rows })
    const next = rows.shift()
    if (!next) throw new Error('Unexpected duplicate approval')
    const decision = req.url().split('/').pop() ?? ''
    expect(req.url()).toContain(next.id)
    expect(req.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (decision === 'approve') expect(req.postDataJSON()).toEqual({ remember: false })
    decisions.push(decision)
    return route.fulfill({ json: { ...next, status: decision === 'approve' ? 'approved' : 'denied' } })
  })
  await page.goto('/inbox')
  await page.getByRole('link', { name: 'Pending approvals' }).click()
  await expect(page).toHaveURL(/\/approvals$/)
  const first = page.getByRole('article').filter({ hasText: 'Remember a delivery preference' })
  await expect(first.getByText('email:message-7')).toBeVisible()
  await expect(first.getByText('Expires')).toBeVisible()
  await first.getByRole('button', { name: 'Allow…' }).click()
  await expect(first.getByRole('checkbox')).toHaveCount(0)
  expect(decisions).toEqual([])
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  await page.screenshot({ path: testInfo.outputPath('m5-approvals.png') })
  await first.getByRole('button', { name: 'Confirm one-time access' }).click()
  await expect(first).toHaveCount(0)
  const second = page.getByRole('article').filter({ hasText: 'Save a project note' })
  await second.getByRole('button', { name: 'Allow…' }).click()
  await second.getByRole('checkbox').check()
  await expect(second.getByRole('button', { name: 'Verify and save rule' })).toBeVisible()
  await second.getByRole('button', { name: 'Cancel' }).click()
  await second.getByRole('button', { name: 'Deny' }).click()
  await expect(page.getByText('No approvals pending')).toBeVisible()
  expect(decisions).toEqual(['approve', 'deny'])
})

test('numbered approval replies ask on ambiguity and apply only the chosen request', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await installInbox(page)
  await page.route('**/v1/features', (route) => route.fulfill({ json: { workspace: true, layouts: true, approvals: true } }))
  const rows: Schemas['ApprovalReply'][] = [961, 962].map((n) => ({
    id: id(n), device_id: null, bot_id: botId, op: 'tool.execute', op_class: 'permission',
    path: 'project:paper', action: { class: 'memory.write', operation: 'memory.remember' },
    summary: n === 961 ? 'Remember the deadline' : 'Save a note', tainted_by: [], detail: {},
    expires_at: '2030-04-08T10:30:00Z', status: 'pending', created_at: now, task_id: id(11),
    decided_at: null, remember: false, message_id: null,
  }))
  const attempts: string[] = []
  await page.route('**/v1/approvals**', (route) => {
    const request = route.request()
    if (request.method() === 'GET') return route.fulfill({ json: rows })
    expect(request.url()).toMatch(/\/approvals\/reply$/)
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    const body = request.postDataJSON() as Schemas['ApprovalText']
    attempts.push(body.text)
    if (body.text === 'Deny') {
      expect(body.approval_ids).toEqual([id(962)])
      rows.shift()
      return route.fulfill({ status: 409, json: { error: { code: 'state_conflict' } } })
    }
    expect(body.approval_ids).toEqual([id(961), id(962)])
    if (body.text === 'yes') return route.fulfill({ json: { result: 'clarify', approval_id: null } })
    rows.shift()
    return route.fulfill({ json: { result: 'approved', approval_id: id(961) } })
  })
  await page.goto('/approvals')
  await page.getByText('Reply in words').click()
  const input = page.getByLabel('Approval reply')
  const submit = page.getByRole('button', { name: 'Submit reply' })
  await expect(submit).toBeDisabled()
  await input.fill('yes')
  await submit.click()
  await expect(page.getByText(/Nothing changed/)).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(2)
  await expect(page.getByRole('heading', { name: '#1 · Researcher' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '#2 · Researcher' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  await page.screenshot({ path: testInfo.outputPath('approval-reply.png'), fullPage: true })
  await input.fill('Approve only the first one')
  await submit.click()
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.getByText('Save a note')).toBeVisible()
  await expect(page.getByText('Remember the deadline')).toHaveCount(0)
  await page.getByText('Reply in words').click()
  await input.fill('Deny')
  await submit.click()
  await expect(page.getByText('No approvals pending')).toBeVisible()
  await expect(page.getByText(/Your reply was not applied/)).toBeVisible()
  expect(attempts).toEqual(['yes', 'Approve only the first one', 'Deny'])
})

test('a chat approval reply stays bound to the bot question and avoids ordinary messaging', async ({ page }) => {
  await installInbox(page)
  await page.route('**/v1/features', (route) => route.fulfill({ json: { workspace: true, layouts: true, approvals: true } }))
  const card: Message = { ...question, content: [{ type: 'choice', question_id: id(963), prompt: 'Publish report?',
    options: [{ id: 'once', label: 'Allow once' }, { id: 'deny', label: 'Deny' }], answered: null }] }
  await page.route('**/v1/conversations/' + chatId + '/messages?**', (route) => route.fulfill({ json: [card] }))
  const replies: string[] = []
  await page.route('**/v1/approvals/reply', (route) => {
    const body = route.request().postDataJSON() as Schemas['ApprovalText']
    expect(body).toEqual({ approval_ids: [id(963)], message_id: card.id, text: 'Deny' })
    replies.push(body.text)
    card.content = card.content.map((item) => ({ ...item, answered: 'deny' }))
    return route.fulfill({ json: { result: 'denied', approval_id: id(963) } })
  })
  await page.goto('/c/' + chatId)
  await page.getByText('Reply in words').click()
  await page.getByLabel('Approval reply').fill('Deny')
  await page.getByRole('button', { name: 'Submit reply' }).click()
  await expect(page.getByText('Reply in words')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Allow once/ })).toBeDisabled()
  expect(replies).toEqual(['Deny'])
})

async function installAutomations(page: Page) {
  const { sockets } = await installWorkspace(page)
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, approvals: true } }))
  const row: Schemas['TriggerReply'] = {
    ...base, id: id(984), name: 'Weekday digest', bot_id: botId, enabled: true, kind: 'schedule',
    spec: { cron: '30 8 * * mon-fri', timezone: 'Asia/Shanghai' },
    task_template: { title: 'Prepare digest', description: 'Summarize yesterday', priority: 1 },
    failure_streak: 0, fire_count: 1, last_result: 'done', last_fired_at: now, next_fire_at: resetAt,
  }
  const task: Schemas['PanelTask'] = {
    id: id(11), bot_id: botId, title: 'Collect evidence', status: 'running', progress: { percent: 25 },
    waiting_on: null, waiting_reason: null, model: 'Research model', device: 'Laptop', conversation_id: chatId, version: 1,
  }
  const panels: Schemas['Panel'][] = (['tasks', 'questions', 'triggers', 'records', 'files', 'usage', 'devices', 'custom'] as const)
    .map(panel => ({ panel, config: { visible: ['tasks', 'questions', 'triggers', 'usage'].includes(panel), record_type: panel === 'custom' ? 'todo' : null } }))
  const sidebar: Schemas['Sidebar'] = {
    bot_id: botId, revision_id: 'a'.repeat(64), layout: { panels }, tasks: [task], triggers: [row], approvals: [],
    questions: [{ id: id(983), conversation_id: chatId, prompt: 'Which scope?', options: [{ id: 'local', label: 'Project only' }] }],
    records: [], files: [], devices: [], custom: [], usage: { requests: 21, tokens: 20001, limits: [] },
  }
  await page.route('**/v1/bots/*/sidebar', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: sidebar })
    const body = route.request().postDataJSON() as Schemas['PanelUpdate']
    expect(route.request().headers()['x-csrf-token']).toBe('fixture-csrf')
    if (body.revision_id !== sidebar.revision_id) return route.fulfill({ status: 409, json: { error: { code: 'state_conflict' } } })
    sidebar.layout.panels = body.panels
    sidebar.revision_id = 'b'.repeat(64)
    return route.fulfill({ json: sidebar.layout })
  })
  await page.route('**/v1/messages/*/choose', route => {
    expect(route.request().postDataJSON()).toEqual({ option_id: 'local' })
    sidebar.questions = []
    return route.fulfill({ status: 204 })
  })
  await page.route('**/v1/tasks/*/pause', route => {
    task.status = 'paused'
    return route.fulfill({ json: task })
  })
  const requests: Schemas['TriggerDefinition'][] = []
  const triggers = [row]
  const history: Schemas['FireReply'][] = []
  await page.route('**/v1/triggers**', route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (req.method() !== 'GET') expect(req.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (path.endsWith('/fires')) return route.fulfill({ json: history })
    if (path.endsWith('/fire')) {
      expect(req.headers()['idempotency-key']).toBeTruthy()
      history.push({ trigger_id: row.id, fired_at: now, outcome: 'queued', task_id: task.id })
      return route.fulfill({ json: history[0] })
    }
    if (req.method() === 'POST') {
      const input = req.postDataJSON() as Schemas['TriggerDefinition']
      requests.push(input)
      return route.fulfill({ status: 201, json: { ...row, ...input, id: id(988), webhook_secret: input.kind === 'webhook' ? 'one-time-fixture' : null } })
    }
    if (req.method() === 'DELETE') {
      expect(new URL(req.url()).searchParams.get('version')).toBe(String(row.version))
      triggers.pop()
      return route.fulfill({ status: 204 })
    }
    if (req.method() === 'PATCH') {
      const body = req.postDataJSON() as Schemas['TriggerChanges']
      expect(body.version).toBe(row.version)
      expect(body).not.toHaveProperty('spec')
      Object.assign(row, body, { version: row.version + 1 })
    }
    return route.fulfill({ json: path.endsWith('/triggers') ? triggers : row })
  })
  return { sockets, sidebar, task, requests }
}

test('M5 sidebar follows bot events, pauses, answers and protects concurrent layout edits', async ({ page }) => {
  const { sockets, sidebar, task } = await installAutomations(page)
  await page.goto('/c/' + chatId)
  const channel = 'sidebar:' + botId
  await expect(page.getByText('Laptop · Research model')).toBeVisible()
  await expect.poll(() => sockets.some(s => s.subscribed.some(c => c.name === channel))).toBe(true)
  task.progress = { percent: 85 }
  sockets.at(-1)?.route.send(JSON.stringify({ ch: channel, seq: 'cursor-1', type: 'task.updated', data: { payload: { bot_id: botId } } }))
  await expect(page.getByText('85%')).toBeVisible()
  await page.getByRole('button', { name: 'Pause', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Resume' })).toBeVisible()
  await page.getByRole('button', { name: 'Project only' }).click()
  await expect(page.getByText('Which scope?')).toHaveCount(0)
  const customize = page.getByRole('button', { name: 'Customize sidebar' })
  await customize.click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: 'Move up Triggers' }).click()
  await dialog.getByRole('checkbox', { name: 'Task progress' }).uncheck()
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Collect evidence')).toHaveCount(0)
  expect(sidebar.layout.panels[1]?.panel).toBe('triggers')
  await customize.click()
  sidebar.revision_id = 'c'.repeat(64)
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByRole('alert')).toContainText('Settings changed')
  await expect(dialog.getByRole('button', { name: 'Save' })).toBeDisabled()
})

test('M5 automation management uses versioned edits, manual runs and a mobile friendly history', async ({ page }, testInfo) => {
  await installAutomations(page)
  await page.goto('/automations?bot=' + botId)
  await expect(page.getByText('Weekday digest', { exact: true })).toBeVisible()
  await expect(page.getByText('Collect evidence')).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('automations.png') })
  await page.getByRole('button', { name: 'Disable Weekday digest' }).click()
  await expect(page.getByRole('button', { name: 'Run now' })).toBeDisabled()
  await page.getByRole('button', { name: 'Enable Weekday digest' }).click()
  await page.getByRole('button', { name: 'Run now' }).click()
  await expect(page.getByRole('article').getByRole('status')).toContainText('Queued')
  await page.getByText('Weekday digest', { exact: true }).click()
  await expect(page.getByText('Prepare digest')).toBeVisible()
  await page.getByRole('button', { name: 'Edit trigger' }).click()
  await page.getByLabel('Trigger name').fill('Morning digest')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('heading', { name: 'Morning digest' })).toBeVisible()
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(page.locator('a[href*="focus="]')).toHaveAttribute('href', /tasks/)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  await page.screenshot({ path: testInfo.outputPath('detail-mobile.png') })
  await page.getByRole('button', { name: 'Delete trigger' }).click()
  await page.getByRole('button', { name: 'Delete trigger' }).click()
  await expect(page.getByText(/No triggers yet/)).toBeVisible()
})

test('M5 trigger creation sends only relevant fields and dismisses the webhook address', async ({ page }) => {
  const { requests } = await installAutomations(page)
  await page.goto('/automations')
  for (const kind of ['absence', 'event', 'manual', 'schedule', 'webhook']) {
    await page.getByRole('button', { name: 'New trigger' }).click()
    await page.getByLabel('Trigger name').fill('Example')
    await page.getByLabel('Trigger type').selectOption(kind)
    if (kind === 'absence' || kind === 'event') await page.getByLabel('Event type').fill('run.ended')
    await page.getByLabel('Task title').fill('Check results')
    await page.getByRole('button', { name: 'Save' }).click()
    if (kind === 'webhook') {
      await expect(page.getByText(/one-time-fixture/)).toBeVisible()
      await page.getByRole('button', { name: 'Close', exact: true }).click()
      await expect(page.getByText(/one-time-fixture/)).toHaveCount(0)
    }
    await expect(page.getByRole('button', { name: 'New trigger' })).toBeVisible()
    const created = requests.at(-1)
    expect(created?.kind).toBe(kind)
    const keys = kind === 'event' ? ['condition', 'event_type'] : kind === 'schedule' ? ['catch_up', 'cron', 'timezone']
      : kind === 'absence' ? ['catch_up', 'condition', 'cron', 'event_type', 'timezone', 'window_seconds'] : []
    expect(Object.keys(created?.spec ?? {}).sort()).toEqual(keys)
  }
})

test('M5 sidebar retrieves a specific approval outside the account list and asks before deciding', async ({ page }) => {
  const { sidebar } = await installAutomations(page)
  const request = {
    id: id(990), device_id: null, bot_id: botId, op: 'tool.execute', op_class: 'permission', path: 'project:paper',
    action: { class: 'memory.write', operation: 'memory.remember', irreversible: false, scope: 'project:paper' },
    summary: 'Review mapping', tainted_by: ['email:message-1'], detail: {}, expires_at: '2030-04-08T10:30:00Z',
    status: 'pending', created_at: now, task_id: id(11), decided_at: null, remember: false, message_id: null,
  } satisfies Schemas['ApprovalReply']
  sidebar.approvals.push({ id: request.id, op: request.op, task_id: request.task_id })
  let decisions = 0
  await page.route('**/v1/approvals**', route => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET') {
      expect(url.searchParams.get('approval_id')).toBe(request.id)
      expect(url.searchParams.get('status')).toBe('pending')
      return route.fulfill({ json: sidebar.approvals.length ? [request] : [] })
    }
    expect(url.pathname).toBe('/v1/approvals/' + request.id + '/approve')
    expect(req.postDataJSON()).toEqual({ remember: false })
    expect(req.headers()['x-csrf-token']).toBe('fixture-csrf')
    decisions++
    sidebar.approvals = []
    return route.fulfill({ json: { ...request, status: 'approved' } })
  })
  await page.goto('/approvals?focus=' + request.id)
  await expect(page.getByText('Review mapping')).toBeVisible()
  expect(decisions).toBe(0)
  await page.goto('/automations')
  await expect(page.getByText('Review mapping')).toHaveCount(0)
  const review = page.getByRole('button', { name: /Review approval/ })
  await review.click()
  await expect(page.getByText('Review mapping')).toBeVisible()
  await expect(page.getByText('email:message-1')).toBeVisible()
  await page.getByRole('button', { name: 'Allow…' }).click()
  expect(decisions).toBe(0)
  await page.getByRole('button', { name: 'Confirm one-time access' }).click()
  await expect(review).toHaveCount(0)
  expect(decisions).toBe(1)
})

test('M5 channels verify privately, pause, schedule a digest and remove on mobile', async ({ page }, info) => {
  await installInbox(page)
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, layouts: true, approvals: true } }))
  const items: Schemas['Channel'][] = []
  const calls: string[] = []
  let schedule: Schemas['Schedule'] | null = null
  await page.route('**/v1/notification-channels**', route => {
    const req = route.request()
    const path = new URL(req.url()).pathname.split('/').pop()
    if (req.method() === 'GET') return route.fulfill({ json: { items, schedule, application_key: null, relay: false, smtp: true } })
    if (path === 'activity') return route.fulfill({ body: 'null', contentType: 'application/json' })
    calls.push(req.method() + ' ' + path)
    if (path === 'schedule') {
      schedule = req.postDataJSON()
      return route.fulfill({ json: schedule })
    }
    if (req.method() === 'DELETE') {
      expect(req.url()).toContain('version=3')
      items.pop()
      return route.fulfill({ status: 204 })
    }
    if (path === 'notification-channels') {
      expect(req.postDataJSON().destination).toEqual({ address: 'test@example.org' })
      items.push({ id: id(1200), name: 'Personal', kind: 'email', minimum: 'normal', enabled: false, verified_at: null,
        version: 1, requested_at: now, last_result: 'sent', last_attempt: now })
    } else if (path === 'verify') {
      expect(req.postDataJSON().code).toBe('01234567')
      Object.assign(items[0] ?? {}, { enabled: true, verified_at: now, version: 2 })
    } else {
      expect(req.postDataJSON()).toEqual({ enabled: false, minimum: 'normal', version: 2 })
      Object.assign(items[0] ?? {}, { enabled: false, version: 3 })
    }
    return route.fulfill({ json: items[0] })
  })
  await page.goto('/inbox')
  await page.getByRole('link', { name: 'Notification channels' }).click()
  await page.getByLabel('Channel name').fill('Personal')
  await page.getByLabel('Email', { exact: true }).fill('test@example.org')
  await page.getByRole('button', { name: 'Send code' }).click()
  await expect(page.getByLabel('8-digit code')).toBeVisible()
  await expect(page.getByLabel('Email', { exact: true })).toHaveValue('')
  await page.screenshot({ path: info.outputPath('channels.png') })
  await page.getByLabel('8-digit code').fill('01234567')
  await page.getByRole('button', { name: 'Verify and enable' }).click()
  await page.getByRole('button', { name: 'Pause', exact: true }).click()
  await expect(page.getByText('Paused', { exact: true })).toBeVisible()
  await page.getByLabel('Delivery hour').fill('9')
  await page.getByRole('heading', { name: 'Daily digest' }).locator('..').getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Digest schedule saved')).toBeVisible()
  expect(schedule).toMatchObject({ hour: 9, zone: 'Asia/Tokyo', away_hours: 6 })
  await page.setViewportSize({ width: 375, height: 812 })
  await page.getByRole('button', { name: 'Remove', exact: true }).click()
  await page.getByRole('button', { name: 'Confirm removal' }).click()
  await expect(page.getByText('No external channels yet.', { exact: false })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  expect(calls).toHaveLength(5)
})

test('M5 workflow import rejects whole files, invalidates stale previews and runs only after an explicit start', async ({ page }, info) => {
  await installAutomations(page)
  const workflowId = id(1401)
  const runId = id(1402)
  const graph = { nodes: [{ id: 'n2', kind: 'wait', seconds: 3 }, { id: 'n3', kind: 'notify', text: 'Ready for review' }] }
  const definition = { name: 'Morning check', graph, enabled: true }
  const row = { id: workflowId, version: 1, created_at: now, updated_at: now, source: 'import', ...definition }
  let saved = 0
  let started = 0
  let cancelled = 0
  let checked = ''
  let firstKey: string | undefined
  await page.route('**/v1/workflows**', async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (req.method() === 'GET') return route.fulfill({ json: path.endsWith(workflowId) ? row : saved ? [row] : [] })
    const body = req.postDataJSON()
    if (path.endsWith('/import')) {
      checked = body.source
      if (checked === 'unsupported') return route.fulfill({ json: { definition: null, digest: null, issues: [
        { at: 'jobs[1].steps[1]', code: 'unsupported' }, { at: 'jobs[1].steps[2]', code: 'expression' },
      ] } })
      return route.fulfill({ json: { definition, issues: [], digest: 'a'.repeat(64) } })
    }
    expect(req.headers()['idempotency-key']).toBeTruthy()
    if (path.endsWith('/confirm')) {
      expect(body.digest).toBe('a'.repeat(64))
      expect(body.source).toBe(checked)
      expect(body.format).toBe('n8n')
      const key = req.headers()['idempotency-key']
      if (!firstKey) {
        firstKey = key
        saved++
        return route.abort('failed')
      }
      expect(key).toBe(firstKey)
      return route.fulfill({ status: 201, json: { id: workflowId, version: 1 } })
    }
    expect(path).toBe('/v1/workflows/' + workflowId + '/runs')
    expect(body).toEqual({ inputs: {}, version: 1 })
    started++
    return route.fulfill({ status: 201, json: { id: runId } })
  })
  await page.route('**/v1/workflow-runs/**', route => {
    if (route.request().method() === 'POST') cancelled++
    return route.fulfill({ json: { id: runId, workflow_id: workflowId, status: cancelled ? 'cancelled' : 'waiting',
      ended_at: cancelled ? now : null, steps: [{ id: id(1403), node_id: 'n2', status: 'waiting' }] } })
  })
  await page.goto('/automations')
  await page.getByRole('link', { name: 'Workflows', exact: true }).click()
  await page.getByRole('button', { name: 'Import workflow' }).click()
  const text = page.getByLabel('Workflow source')
  const check = page.getByRole('button', { name: 'Check and preview' })
  const save = page.getByRole('button', { name: 'Confirm and save' })
  await text.fill('unsupported')
  await check.click()
  await expect(page.getByText('jobs[1].steps[1]')).toBeVisible()
  await expect(page.getByText('jobs[1].steps[2]')).toBeVisible()
  await expect(save).toHaveCount(0)
  await text.fill('first draft')
  await check.click()
  await expect(save).toBeVisible()
  await text.fill('')
  await expect(save).toHaveCount(0)
  await page.getByLabel('Source format').selectOption('n8n')
  await page.getByRole('button', { name: 'Use example' }).click()
  await check.click()
  await expect(page.getByText('Ready for review', { exact: true })).toBeVisible()
  expect(saved).toBe(0)
  expect(started).toBe(0)
  await page.screenshot({ path: info.outputPath('workflow.png'), fullPage: true })
  await page.setViewportSize({ width: 375, height: 812 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  await save.click()
  await expect(page.getByRole('alert').last()).toBeVisible()
  await page.getByRole('button', { name: 'Close import' }).click()
  await page.getByRole('button', { name: 'Import workflow' }).click()
  await page.getByLabel('Source format').selectOption('n8n')
  await page.getByRole('button', { name: 'Use example' }).click()
  await check.click()
  await save.click()
  await expect(page.getByRole('heading', { name: 'Morning check' })).toBeVisible()
  expect(saved).toBe(1)
  expect(started).toBe(0)
  await page.getByRole('button', { name: 'Start workflow' }).click()
  await expect(page.getByText('n2', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Cancel run' }).click()
  await expect(page.getByText('Cancelled', { exact: true })).toBeVisible()
  expect(started).toBe(1)
  expect(cancelled).toBe(1)
})

test('M5 workflow deep links do not request data when automations are disabled', async ({ page }) => {
  await installWorkspace(page)
  let calls = 0
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, approvals: false } }))
  await page.route('**/v1/workflows**', route => { calls++; return route.abort() })
  for (const path of ['/automations/workflows', '/automations/workflows/' + id(1401)]) {
    await page.goto(path)
    await expect(page.getByRole('main').getByRole('link', { name: 'Tasks', exact: true }).nth(1)).toBeVisible()
    await expect(page.getByRole('button', { name: /Import workflow|Start workflow/ })).toHaveCount(0)
  }
  expect(calls).toBe(0)
})

test('M6 device network shows actual hops and adds an owner link without sending credentials', async ({ page }, testInfo) => {
  await installWorkspace(page)
  const source = id(810)
  const target = id(811)
  const graph: Schemas['GraphView'] = {
    devices: [
      { id: source, name: 'Studio', online: true, relay: true, path: [source] },
      { id: target, name: 'Lab GPU', online: true, relay: false, path: [source, target] },
    ],
    links: [],
  }
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, network: true } }))
  await page.route('**/v1/devices/graph', route => route.fulfill({ json: graph }))
  await page.route('**/v1/devices/*/links', route => {
    expect(route.request().postDataJSON()).toEqual({ alias: 'research', kind: 'ssh', to_device: target })
    const link = { id: id(812), from_device: source, to_device: target, alias: 'research', created_at: now,
      status: 'online' as const, last_probe_at: now, rtt_ms: 5, bandwidth_mbps: 12.45, kind: 'ssh' }
    graph.links.push(link)
    return route.fulfill({ status: 201, json: link })
  })
  await page.goto('/network')
  await expect(page.getByText('Mantle → Studio →')).toBeVisible()
  await page.locator('select[name=target]').selectOption(target)
  await page.locator('input[name=alias]').fill('research')
  await page.locator('form button[type=submit]').click()
  await expect(page.getByText('research ·', { exact: false })).toBeVisible()
  await expect(page.getByText(/5\.0 ms · 12\.45 Mbit\/s/)).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('m6-network.png') })
})

async function deviceLibraryFixture(page: Page, data: Buffer) {
  await installLayouts(page)
  const device = { id: id(895), name: 'Studio', status: 'online', revoked_at: null }
  const file = { name: 'result.bin', kind: 'file', path: '/work/result.bin', size: data.length, mtime: 1700000000 }
  const digest = createHash('sha256').update(data).digest('hex')
  const version = '1:2:' + data.length + ':1700000000000000000:0'
  const session = { id: id(896), name: file.name, scope_id: 'user:' + user, size: data.length, expected_sha256: digest,
    item_id: null, parent_id: null, part_size: 8388608, received: {} as Record<string, string>, completed_id: null as string | null }
  const state = { lost: false, lostBegin: false, quota: false, timeout: false, keys: [] as string[], changed: false, deny: false, hold: false, network: true, stats: 0, cancelled: 0, begun: 0,
    completed: 0, reads: [] as number[], writes: [] as number[] }
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, layouts: true, network: state.network } }))
  await page.route('**/v1/transfers**', route => {
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: { items: [] } })
  })
  await page.route('**/v1/devices**', route => {
    const { pathname, searchParams } = new URL(route.request().url())
    if (pathname.endsWith('/invoke')) return route.fulfill({ json: { ok: true, data: { allowed: ['/work'], file_service: 'files.v2' } } })
    if (pathname.endsWith('/files')) return route.fulfill({ json: { path: '/work', entries: [file], next_cursor: null } })
    if (pathname.endsWith('/files/stat')) {
      state.stats++
      expect(searchParams.get('path')).toBe(file.path)
      expect(searchParams.get('hash')).toBe('true')
      if (state.deny) return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
      if (state.timeout) return route.fulfill({ status: 504, json: { error: { code: 'device_unavailable' } } })
      return route.fulfill({ json: { ...file, version, content_hash: digest } })
    }
    if (pathname.endsWith('/files/content')) {
      expect(searchParams.get('path')).toBe(file.path)
      expect(searchParams.get('version')).toBe(version)
      const offset = Number(searchParams.get('offset'))
      const length = Number(searchParams.get('length'))
      state.reads.push(offset)
      if (state.hold) return
      return route.fulfill({ contentType: 'application/octet-stream', body: data.subarray(offset, offset + length),
        headers: { 'X-File-Version': state.changed ? '1:2:' + data.length + ':1700000000000000001:0' : version, 'X-File-Size': String(data.length) } })
    }
    return route.fulfill({ json: pathname.endsWith(device.id) ? device : { items: [device], next_cursor: null } })
  })
  await page.route('**/v1/uploads**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const root = '/v1/uploads/' + session.id
    if (request.method() === 'GET') {
      expect(path).toBe(root)
      return route.fulfill({ json: session })
    }
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    if (path === '/v1/uploads') {
      const key = request.headers()['idempotency-key']
      if (!key) throw new Error('Missing creation key')
      if (!state.keys.includes(key)) state.begun++
      state.keys.push(key)
      if (state.quota) return route.fulfill({ status: 413, json: { error: { code: 'quota_exceeded' } } })
      if (state.lostBegin && state.keys.length === 1) return route.abort('connectionreset')
      expect(request.postDataJSON()).toEqual({ scope_id: session.scope_id, name: file.name,
        parent_id: null, size: data.length, expected_sha256: digest })
      return route.fulfill({ json: session })
    }
    if (request.method() === 'DELETE') {
      expect(path).toBe(root)
      state.cancelled++
      return route.fulfill({ status: 204 })
    }
    if (request.method() === 'PUT') {
      const part = Number(path.split('/').at(-1))
      expect(path).toBe(root + '/parts/' + part)
      const expected = createHash('sha256').update(data.subarray((part - 1) * session.part_size, part * session.part_size)).digest('hex')
      expect(request.headers()['x-part-sha256']).toBe(expected)
      const body = request.postDataBuffer()
      if (!body) throw new Error('Missing library part')
      expect(createHash('sha256').update(body).digest('hex')).toBe(expected)
      session.received[String(part)] = expected
      state.writes.push(part)
      if (state.lost && state.writes.length === 1) return route.abort('connectionreset')
      return route.fulfill({ json: { number: part, sha256: expected } })
    }
    expect(path).toBe(root + '/complete')
    state.completed++
    session.completed_id = id(897)
    return route.fulfill({ json: { ...base, id: session.completed_id, name: file.name, scope_id: session.scope_id, trust: 'untrusted' } })
  })
  const open = async () => {
    await page.goto('/files/' + device.id)
    await page.getByRole('button', { name: 'Copy to…' }).click()
  }
  return { state, open, choose: page.getByRole('checkbox', { name: 'Copy to personal library' }),
    save: page.getByRole('button', { name: 'Save to library', exact: true }),
    link: page.getByRole('link', { name: 'Open saved file' }) }
}

test('M6 device library copy resumes verified parts after a lost reply and reload', async ({ page }) => {
  const range = 2 * 1024 * 1024
  const bytes = Buffer.concat([1, 2, 3, 4].map(value => Buffer.alloc(range, value)).concat(Buffer.from('tail')))
  const { state, open, choose, save, link } = await deviceLibraryFixture(page, bytes)
  state.lost = true
  await open()
  await choose.check()
  await expect(page.locator('input[name=overwrite]')).toHaveCount(0)
  await save.click()
  await expect(page.getByRole('button', { name: 'Resume', exact: true })).toBeVisible()
  expect(state.completed).toBe(0)
  expect((await page.evaluate(() => JSON.stringify(sessionStorage)))).not.toContain('result.bin')
  await open()
  await choose.check()
  await save.click()
  await expect(link).toHaveAttribute('href', '/library?focus=' + id(897))
  expect(state.reads.sort((a, b) => a - b)).toEqual([0, range, 2 * range, 3 * range, 4 * range])
  expect(state.writes).toEqual([1, 2])
  expect(state).toMatchObject({ stats: 2, begun: 1, completed: 1 })
})

test('M6 device library copy retries creation with the same key after a lost reply', async ({ page }) => {
  const { state, open, choose, save, link } = await deviceLibraryFixture(page, Buffer.from('sample'))
  state.lostBegin = true
  await open()
  await choose.check()
  await save.click()
  await expect.poll(() => state.keys.length).toBe(1)
  await expect(save).toBeEnabled()
  await open()
  await choose.check()
  await save.click()
  await expect(link).toBeVisible()
  expect(state.keys[0]).toBe(state.keys[1])
  expect(state).toMatchObject({ begun: 1, completed: 1, writes: [1] })
})

test('M6 device library copy retries a definite quota rejection and stops when switching to mobile', async ({ page }) => {
  const { state, open, choose, save } = await deviceLibraryFixture(page, Buffer.from('sample'))
  state.quota = true
  await open()
  await choose.check()
  await save.click()
  await expect(page.getByText('Your library storage limit has been reached.')).toBeVisible()
  state.quota = false
  state.hold = true
  await save.click()
  await expect.poll(() => state.reads.length).toBe(1)
  expect(state.keys[0]).not.toBe(state.keys[1])
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(choose).toHaveCount(0)
  await expect(save).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Copy to…' })).toHaveCount(0)
  await page.setViewportSize({ width: 1280, height: 720 })
  await expect(page.getByRole('button', { name: 'Copy to…' })).toBeVisible()
  expect(state.writes).toEqual([])
  expect(state.completed).toBe(0)
})

test('M6 device library copy stops on denied access and changed versions, then allows cancellation', async ({ page }) => {
  const { state, open, choose, save } = await deviceLibraryFixture(page, Buffer.from('sample'))
  state.deny = true
  await open()
  await choose.check()
  await save.click()
  await expect.poll(() => state.stats).toBe(1)
  await expect(save).toBeEnabled()
  expect(state.begun).toBe(0)
  state.deny = false
  state.changed = true
  await save.click()
  const cancel = page.getByRole('button', { name: 'Cancel', exact: true })
  await expect(cancel).toBeVisible()
  expect(state.writes).toEqual([])
  expect(state.completed).toBe(0)
  state.deny = true
  await page.getByRole('button', { name: 'Resume', exact: true }).click()
  await expect.poll(() => state.stats).toBe(3)
  await cancel.click()
  state.deny = false
  await expect(save).toBeEnabled()
  expect(state.cancelled).toBe(1)
  state.changed = false
  state.hold = true
  await save.click()
  await expect.poll(() => state.reads.length).toBe(2)
  await page.getByRole('button', { name: 'Pause', exact: true }).click()
  state.hold = false
  await page.getByRole('button', { name: 'Resume', exact: true }).click()
  await expect.poll(() => state.completed).toBe(1)
  expect(state.begun).toBe(2)
})

test('M6 device library copy checks feature availability and verifies empty files without reading bytes', async ({ page }) => {
  const { state, open, choose, save, link } = await deviceLibraryFixture(page, Buffer.alloc(0))
  state.network = false
  await open()
  await expect(choose).toHaveCount(0)
  state.network = true
  await open()
  await choose.check()
  state.timeout = true
  await save.click()
  await expect(page.getByText(/did not finish checking the file in 60 seconds/)).toBeVisible()
  expect(state.begun).toBe(0)
  state.timeout = false
  await save.click()
  await expect(link).toBeVisible()
  expect(state).toMatchObject({ reads: [], writes: [], begun: 1, completed: 1 })
})

for (const policy of ['fail', 'rename', 'overwrite'] as const) {
  test(`M6 verified file transfer can pause, resume and cancel from the files panel (${policy})`, async ({ page }, testInfo) => {
    const live = await installLayouts(page)
    await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, layouts: true, network: true } }))
    const source = { id: id(882), name: 'Studio', status: 'online', revoked_at: null }
    const target = { ...source, id: id(883), name: 'Lab' }
    const file = { name: 'report.csv', kind: 'file', path: '/work/report.csv', size: 1048576, mtime: 1700000000 }
    await page.route('**/v1/devices**', route => {
      const url = new URL(route.request().url())
      if (url.pathname.endsWith('/invoke')) return route.fulfill({ json: { ok: true, data: { allowed: ['/work'], file_service: 'files.v2' } } })
      if (url.pathname.endsWith('/files')) return route.fulfill({ json: { path: '/work', entries: [file], next_cursor: null } })
      return route.fulfill({ json: url.pathname.endsWith(source.id) ? source : { items: [source, target], next_cursor: null } })
    })
    const transfer = { id: id(884), source_device: source.id, dest_device: target.id, source_path: file.path,
      dest_path: policy === 'rename' ? '/work/report (1).csv' : '/work/report.csv', status: 'running', size: 1048576, bytes_done: 524288, updated_at: now }
    let created = false
    const actions: string[] = []
    await page.route('**/v1/transfers**', route => {
      const request = route.request()
      if (request.method() === 'GET') return route.fulfill({ json: { items: created ? [transfer] : [] } })
      const op = request.url().split('/').pop() ?? ''
      actions.push(op)
      if (op === 'transfers') {
        expect(request.postDataJSON()).toMatchObject({ from_device: source.id, to_device: target.id, on_conflict: policy })
        created = true
      }
      transfer.status = op === 'pause' ? 'paused' : op === 'cancel' ? 'cancelled' : 'running'
      return route.fulfill({ json: transfer, status: op === 'transfers' ? 202 : 200 })
    })
    await page.goto('/files/' + source.id)
    await page.getByRole('button', { name: 'Copy to…' }).click()
    await page.locator('select[name=to_device]').selectOption(target.id)
    await page.locator('input[name=track]').check()
    const conflict = page.locator('select[name=conflict]')
    await expect(conflict).toHaveValue('fail')
    if (policy !== 'fail') await conflict.selectOption(policy)
    await page.getByRole('button', { name: 'Copy', exact: true }).click()
    await expect(page.getByRole('progressbar', { name: transfer.dest_path })).toHaveAttribute('value', '50')
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    await expect(page.getByText('Paused', { exact: true })).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath('m6-transfers.png') })
    if (policy === 'rename') {
      // Paused rows only poll every 30 s. Progress must come from a refreshed HTTP snapshot.
      const updates = () => live.sockets.filter(s => s.subscribed.some(c => c.name === 'transfers'))
      await expect.poll(() => updates().length).toBeGreaterThan(0)
      const initial = updates()
      const latest = initial.at(-1)
      if (!latest) throw new Error('Missing transfer subscription')
      expect(latest.subscribed.some(c => c.name === 'user')).toBe(true)
      const progress = page.getByRole('progressbar', { name: transfer.dest_path })
      transfer.bytes_done = 786432
      latest.route.send(JSON.stringify({ ch: 'transfers', type: 'transfer.progress',
        data: { payload: { bytes_done: 0 } }, seq: 'ignore-this' }))
      await expect(progress).toHaveAttribute('value', '75')
      await latest.route.close()
      transfer.bytes_done = 917504
      await expect.poll(() => updates().length).toBeGreaterThan(initial.length)
      expect(updates().at(-1)?.subscribed.find(c => c.name === 'transfers')?.cursor).toBeUndefined()
      await expect(progress).toHaveAttribute('value', '87')

      // The old cookie was replaced by step-up. Recheck before resubscribing with the new one.
      const rejoined = updates()
      let checks = 0
      await page.route('**/v1/auth/session', route => {
        checks++
        return route.fulfill({ json: { csrf_token: 'fixture-new', user_id: user, mfa_pending: false } })
      })
      await rejoined.at(-1)?.route.close({ code: 4401 })
      transfer.bytes_done = 983040
      await expect.poll(() => checks).toBeGreaterThan(0)
      await expect.poll(() => updates().length).toBeGreaterThan(rejoined.length)
      await expect(progress).toHaveAttribute('value', '93')
    }
    await page.getByRole('button', { name: 'Resume', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Pause', exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(page.getByText('Cancelled', { exact: true })).toBeVisible()
    expect(actions).toEqual(['transfers', 'pause', 'resume', 'cancel'])
    if (policy === 'rename') {
      await page.route('**/v1/auth/session', route => route.fulfill({ status: 401, json: { error: { code: 'unauthenticated' } } }))
      const latest = live.sockets.filter(s => s.subscribed.some(c => c.name === 'transfers')).at(-1)
      await latest?.route.close({ code: 4401 })
      await expect(page).toHaveURL(/\/login/)
      await expect(page.getByRole('progressbar', { name: transfer.dest_path })).toHaveCount(0)
    }
  })
}

test('M6 standalone transfers refresh after reconnect and hide paths on denied reads', async ({ page }) => {
  const live = await installWorkspace(page)
  const device = { id: id(887), name: 'Lab', status: 'offline', revoked_at: null, labels: [],
    certificate_expires_at: now, client_version: '0.1', protocol_version: 4, inventory: {}, last_seen_at: now }
  // Earlier gateways have both features without the mixed library queue.
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, network: true, layouts: true } }))
  await page.route('**/v1/devices/' + device.id, route => route.fulfill({ json: device }))
  const item = { id: id(888), source_device: device.id, dest_device: id(889), source_path: '/work/draft',
    dest_path: '/work/result', status: 'paused', size: 1024, bytes_done: 256, updated_at: now }
  let denied = false
  await page.route('**/v1/transfers', route => denied
    ? route.fulfill({ status: 401, json: { error: { code: 'unauthenticated' } } })
    : route.fulfill({ json: { items: [item] } }))
  await page.goto('/devices/' + device.id)
  const progress = page.getByRole('progressbar', { name: item.dest_path })
  await expect(progress).toHaveAttribute('value', '25')
  const connected = () => live.sockets.filter(s => s.subscribed.some(c => c.name === 'transfers'))
  await expect.poll(() => connected().length).toBeGreaterThan(0)
  const initial = connected()
  item.bytes_done = 512
  await initial.at(-1)?.route.close()
  await expect.poll(() => connected().length).toBeGreaterThan(initial.length)
  await expect(progress).toHaveAttribute('value', '50')
  denied = true
  connected().at(-1)?.route.send(JSON.stringify({ ch: 'transfers', type: 'transfer.progress' }))
  await expect(progress).toHaveCount(0)
  await expect(page.getByText(item.dest_path, { exact: false })).toHaveCount(0)
})

test('M6 keeps the winning run when accepting a late result as reference', async ({ page }) => {
  await installWorkspace(page)
  const run = { id: id(859), device_id: id(860), attempt: 1, status: 'failed', started_at: now, summary: 'Lease expired' }
  const late = { dispatch_id: id(861), device_id: run.device_id, step: 1, epoch: 3, exit_code: 0, timed_out: false, received_at: now }
  let accepted = 0
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, network: true } }))
  await page.route('**/v1/tasks/*/runs', route => route.fulfill({ json: [run] }))
  const path = '**/v1/runs/' + run.id + '/late-results'
  await page.route(path, route => route.fulfill({ json: [{ ...late, adopted_at: accepted ? now : null }] }))
  await page.route(path + '/' + late.dispatch_id + '/adopt', route => {
    expect(route.request().method()).toBe('POST')
    expect(route.request().headers()['x-csrf-token']).toBe('fixture-csrf')
    accepted += 1
    return route.fulfill({ status: 204 })
  })
  await page.goto('/tasks')
  await page.getByRole('button', { name: 'Run history' }).first().click()
  await expect(page.getByText('Step 2 · Lease 3 · Exit 0')).toBeVisible()
  await page.getByRole('button', { name: 'Accept as reference' }).click()
  await expect(page.getByText('Accepted', { exact: true })).toBeVisible()
  await expect(page.getByText('Lease expired', { exact: true })).toBeVisible()
  expect(accepted).toBe(1)
})

test('M6 guest sandbox requires consent and hides output after the grant is withdrawn', async ({ page }) => {
  await installWorkspace(page)
  const deviceId = id(862)
  const device = { id: deviceId, name: 'Shared workstation', shared_by: id(99), permissions: { 'device.view': true, exec: true }, status: 'online' }
  let revoked = false
  let count = 0
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, network: true } }))
  const root = '**/v1/devices/' + deviceId
  await page.route(root, route => route.fulfill({ json: { ...device, permissions: { ...device.permissions, exec: !revoked } } }))
  await page.route(root + '/capabilities', route => route.fulfill({ json: [] }))
  await page.route(root + '/guest-jobs', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [{ job_id: id(865), grantee_id: user, stage: 'finished', ts: now }] })
    count += 1
    expect(route.request().headers()['x-csrf-token']).toBe('fixture-csrf')
    expect(route.request().postDataJSON()).toEqual({ input: 'sample', timeout_s: 60, confirmed: true })
    if (count === 2) {
      revoked = true
      return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
    }
    return route.fulfill({ json: { exit_code: 0, output: '<b>guest text</b>' } })
  })
  await page.goto('/devices/' + deviceId)
  const run = page.getByRole('button', { name: 'Run guest job' })
  const consent = page.getByLabel('Send this input to the shared device')
  await expect(run).toBeDisabled()
  await consent.check()
  await page.getByLabel('Job input').fill('sample')
  await expect(run).toBeDisabled()
  await consent.check()
  await run.click()
  await expect(page.getByText('<b>guest text</b>', { exact: true })).toBeVisible()
  await expect(consent).not.toBeChecked()
  await page.getByText('Guest job history', { exact: true }).click()
  await expect(page.getByText(/Finished ·/).first()).toBeVisible()
  await consent.check()
  await run.click()
  await expect.poll(() => count).toBe(2)
  await expect(page.getByText('<b>guest text</b>')).not.toBeVisible()
  await page.reload()
  await expect(page.getByText('Shared workstation', { exact: true }).first()).toBeVisible()
  await expect(run).toHaveCount(0)
})

test('M6 owner saves a verified patch to their personal library without applying it', async ({ page }) => {
  await installWorkspace(page)
  const device = { id: id(875), name: 'Studio', status: 'online', labels: [], revoked_at: null,
    client_version: '0.1.3', protocol_version: 4, certificate_expires_at: resetAt }
  const root = '**/v1/devices/' + device.id
  const session = id(876)
  const tag = session.replaceAll('-', '')
  const digest = 'af2bdbe1aa9b6ec1e2ade1d694f41fc71a831d0268e9891562113d8a62add1bf'
  const patch = Buffer.from('sample')
  const name = 'mantle-' + tag + '.patch'
  const uploaded = id(880)
  const scope = 'user:' + user
  const calls: string[] = []
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, network: true, layouts: true } }))
  await page.route(root, route => route.fulfill({ json: device }))
  await page.route(root + '/inventory', route => route.fulfill({ json: { updated_at: now, excluded: [], data: {} } }))
  await page.route(root + '/capabilities', route => route.fulfill({ json: [] }))
  await page.route(root + '/events**', route => route.fulfill({ json: { items: [], next_cursor: null } }))
  await page.route(root + '/grants', route => route.fulfill({ json: [] }))
  await page.route(root + '/agents', route => route.fulfill({ json: {
    items: [{ id: id(877), adapter: 'Editor', available: true, tier: 'acp' }],
    sessions: [{ id: session, install_id: id(877), status: 'done', started_at: now, usage: {},
      workspace: { patch: tag + '.patch', patch_sha256: digest } },
    { id: id(878), install_id: id(877), status: 'done', started_at: now, usage: {}, workspace: { patch: 'unverified.patch' } }],
  } }))
  await page.route(root + '/agents/sessions/' + session + '/patch', route => {
    const request = route.request()
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
    calls.push('read')
    return route.fulfill({ contentType: 'application/octet-stream', body: calls.length === 1 ? Buffer.from('changed') : patch })
  })
  await page.route('**/v1/uploads**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/v1/uploads') {
      expect(request.postDataJSON()).toMatchObject({ scope_id: scope, parent_id: null, name, size: patch.length, expected_sha256: digest })
      calls.push('begin')
      return route.fulfill({ json: { id: id(879), scope_id: scope, name, size: patch.length, part_size: 8388608, received: {}, expected_sha256: digest } })
    }
    if (request.method() === 'PUT') {
      expect(request.postDataBuffer()).toEqual(patch)
      expect(request.headers()['x-part-sha256']).toBe(digest)
      calls.push('write')
      return route.fulfill({ json: { sha256: digest } })
    }
    expect(path).toBe('/v1/uploads/' + id(879) + '/complete')
    calls.push('complete')
    return route.fulfill({ json: { ...base, id: uploaded, name, scope_id: scope, trust: 'untrusted' } })
  })
  await page.goto('/devices/' + device.id)
  const save = page.getByRole('button', { name: 'Save patch to personal library' })
  await expect(save).toHaveCount(1)
  await save.click()
  await expect.poll(() => calls.length).toBe(1)
  await expect(save).toBeEnabled()
  expect(calls).toEqual(['read'])
  await save.click()
  await expect(page.getByRole('link', { name: 'Open saved patch' })).toHaveAttribute('href', '/library?focus=' + uploaded)
  expect(calls).toEqual(['read', 'read', 'begin', 'write', 'complete'])
})

test('M6 enrolls a new relay target without a secret in either terminal command', async ({ page }, testInfo) => {
  await installWorkspace(page)
  const source = id(910)
  const link = id(911)
  const target = id(912)
  const token = 'only-for-the-enrollment-dialog'
  const graph: Schemas['GraphView'] = {
    devices: [{ id: source, name: 'Studio', online: true, relay: true, path: [source] }], links: [],
  }
  let verified = false
  await page.route('**/v1/features', route => route.fulfill({ json: { workspace: true, network: true } }))
  await page.route('**/v1/devices/graph', route => route.fulfill({ json: graph }))
  await page.route('**/v1/auth/step-up', route => {
    verified = true
    return route.fulfill({ status: 204 })
  })
  await page.route('**/v1/devices/*/links', route => {
    expect(route.request().postDataJSON()).toEqual({ alias: 'gpu2', kind: 'ssh', to_device: null })
    graph.links.push({ id: link, from_device: source, to_device: null, kind: 'ssh', alias: 'gpu2',
      status: 'pending', last_probe_at: null, created_at: now, rtt_ms: null, bandwidth_mbps: null })
    return route.fulfill({ status: 201, json: graph.links[0] })
  })
  await page.route(`**/v1/devices/${source}/links/${link}/enrollment`, route => {
    expect(verified).toBe(true)
    expect(route.request().headers()['x-csrf-token']).toBe('fixture-csrf')
    expect(route.request().postData()).toBeNull()
    return route.fulfill({ status: 201, json: { server: 'https://example.test:9443', token,
      port: 18003, expires_at: new Date(Date.now() + 900_000).toISOString() } })
  })
  await page.goto('/network')
  await page.locator('select[name=target]').selectOption('new')
  await page.locator('input[name=alias]').fill('gpu2')
  await page.locator('form button[type=submit]').click()
  await expect(page.getByRole('button', { name: 'Connect', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Enroll new device' }).click()
  await expect(page.locator('code')).toHaveText(`mantle device relay prepare gpu2 --link ${link}`)
  await page.getByRole('button', { name: 'Start enrollment' }).click()
  const credential = page.locator('input[name=credential]')
  await credential.fill('synthetic-confirmation')
  await credential.press('Enter')
  await expect(page.locator('code')).toHaveText(`mantle device enroll --server "https://example.test:9443" --via ${source} --via-port 18003`)
  await expect(page.getByText(token)).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('m6-enrollment.png') })
  await page.getByRole('button', { name: 'Show token' }).click()
  await expect(page.getByText(token)).toBeVisible()
  expect(page.url()).not.toContain(token)
  const pending = graph.links[0]
  if (!pending) throw new Error('Expected a reserved SSH link')
  pending.to_device = target
  graph.devices.push({ id: target, name: 'GPU2', online: false, relay: false, path: [] })
  await page.getByRole('button', { name: 'Check enrollment' }).click()
  await expect(page.getByText(token)).toHaveCount(0)
  await expect(page.locator('code')).toContainText(`mantle device relay allow gpu2 --target ${target}`)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Connect', exact: true })).toBeEnabled()
})
