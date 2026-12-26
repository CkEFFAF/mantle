import { expect, test } from '@playwright/test'
import type { Page, WebSocket } from '@playwright/test'
import type { components } from '../src/api/schema'
import type { Task } from '../src/features/workbench/queries'

type Schemas = components['schemas']
const password = 'synthetic riverbank sunset and spruce trees'
const tasks = ['Review the inventory', 'Compare the samples', 'Check the timeline', 'Write the appendix'] as const
const ambiguous = 'Can you update that?'
const archive = 'Summarize the archive'

const taskCard = (page: Page, title: string) => page.getByRole('article').filter({
  has: page.getByRole('heading', { name: title, exact: true }),
})

async function createBot(page: Page, bot: string) {
  await page.getByRole('link', { name: 'Create bot', exact: true }).click()
  await page.getByRole('combobox', { name: 'Role template', exact: true }).selectOption('general')
  await page.getByLabel('Name', { exact: true }).fill(bot)
  await page.getByRole('button', { name: 'Create', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Bot settings' })).toBeVisible()
}

async function newChat(page: Page, bot: string, title: string, participant?: string) {
  await createBot(page, bot)
  await page.getByRole('button', { name: 'New conversation', exact: true }).last().click()
  const dialog = page.getByRole('dialog', { name: 'New conversation' })
  await dialog.getByLabel('Title (optional)').fill(title)
  await expect(dialog.getByRole('checkbox', { name: bot, exact: true })).toBeChecked()
  if (participant) await dialog.getByRole('checkbox', { name: participant, exact: true }).check()
  const lead = await dialog.getByRole('checkbox', { name: bot, exact: true }).inputValue()
  await dialog.getByRole('button', { name: 'Create', exact: true }).click()
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
  return lead
}

async function send(page: Page, text: string) {
  const input = page.getByRole('textbox', { name: 'Message your bot or start a task' })
  await input.fill(text)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(input).toBeEmpty()
}

test('journey 7 routes, queues and cancels tasks without blocking another bot, and reconciles usage', async ({ page }, testInfo) => {
  const browserErrors: string[] = []
  const sockets: WebSocket[] = []
  page.on('websocket', (socket) => sockets.push(socket))
  page.on('pageerror', (error) => browserErrors.push(error.message))
  page.on('console', (event) => {
    if (/content security policy/i.test(event.text())) browserErrors.push(event.text())
  })
  await page.goto('/login')
  await page.getByLabel('Username or email').fill('m2_journey')
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Welcome, m2_journey' })).toBeVisible()
  await expect(page.getByText('Live', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Providers', exact: true }).click()
  await page.getByRole('button', { name: 'Add provider' }).click()
  await page.getByRole('combobox', { name: 'Adapter' }).selectOption('opencode_go')
  await page.getByLabel('Display name').fill('Fixture provider')
  await page.getByLabel('API credential').fill('synthetic-m2-provider')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  const stepUp = page.getByRole('dialog', { name: 'Verify your identity' })
  await stepUp.getByLabel('Password', { exact: true }).fill(password)
  await stepUp.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Fixture provider' })).toBeVisible()
  await page.getByRole('button', { name: 'Test connection' }).click()
  await expect(page.getByText('Connection verified', { exact: false })).toBeVisible()

  // A single bot treats new messages as steering while it works. A second participant
  // lets the classifier distinguish new tasks from replies and ask for clarification.
  await createBot(page, 'Review Observer')
  const reviewer = await newChat(page, 'Field Reviewer', 'Field review', 'Review Observer')
  const chatPath = new URL(page.url()).pathname
  const chatId = chatPath.split('/').at(-1)
  if (!chatId) throw new Error('The new conversation has no ID')
  for (const title of tasks.slice(0, 3)) {
    await send(page, title)
    await expect(taskCard(page, title).getByText('Running', { exact: true })).toBeVisible()
  }
  await send(page, ambiguous)
  const clarification = page.getByRole('article').filter({
    hasText: 'Is this about one of my tasks, or something new?',
  })
  for (const task of tasks.slice(0, 3)) {
    await expect(clarification.getByRole('button', { name: task, exact: true })).toBeVisible()
  }
  await clarification.getByRole('button', { name: tasks[1], exact: true }).click()
  await expect(clarification.getByRole('button', { name: /Compare the samples.*Selected/ })).toBeDisabled()
  const listed = await page.request.get('/v1/tasks', { params: { conversation: chatId } })
  expect(listed.ok()).toBe(true)
  const candidates = await listed.json() as Task[]
  const selectedTask = candidates.find((task) => task.title === tasks[1])
  expect(selectedTask).toBeDefined()
  expect(candidates).toHaveLength(3)
  for (const task of candidates) expect(task.bot_id).toBe(reviewer)
  const fetched = await page.request.get(`/v1/conversations/${chatId}/messages`)
  expect(fetched.ok()).toBe(true)
  const messages = await fetched.json() as Schemas['MessageReply'][]
  const assigned = messages.find((message) => message.content.some((block) => block.text === ambiguous))
  expect(assigned?.task_id).toBe(selectedTask?.id)

  await send(page, tasks[3])
  await expect(taskCard(page, tasks[3]).getByText('Queued', { exact: true })).toBeVisible()
  await taskCard(page, tasks[2]).getByRole('button', { name: 'Cancel task', exact: true }).click()
  await taskCard(page, tasks[2]).getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(taskCard(page, tasks[2]).getByText('Cancelled', { exact: true })).toBeVisible()
  for (const title of [tasks[0], tasks[1], tasks[3]]) {
    await expect(taskCard(page, title).getByText('Running', { exact: true })).toBeVisible()
  }

  await newChat(page, 'Archive Reader', 'Archive review')
  await send(page, archive)
  await expect(page.getByText(`Verified response for ${archive}.`, { exact: true })).toBeVisible()
  await expect(taskCard(page, archive).getByText('Done', { exact: true })).toBeVisible()
  await page.getByRole('complementary', { name: 'Conversations' }).getByRole('link', { name: 'Field review', exact: true }).click()
  await expect(taskCard(page, tasks[0]).getByText('Running', { exact: true })).toBeVisible()
  const released = await page.request.post('/fixture/release')
  expect(released.ok()).toBe(true)
  for (const title of [tasks[0], tasks[1], tasks[3]]) {
    await expect(taskCard(page, title).getByText('Done', { exact: true })).toBeVisible()
  }
  await expect(taskCard(page, tasks[2]).getByText('Cancelled', { exact: true })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('journey-7-resolved.png') })

  const report = await page.request.get('/fixture/usage-report')
  expect(report.ok()).toBe(true)
  const expected = await report.json() as Record<string, string | number>
  const totals = await page.request.get('/v1/usage', { params: { group_by: 'model' } })
  expect(totals.ok()).toBe(true)
  const usage = await totals.json() as Schemas['UsageReply']
  const item = usage.items.find((row) => row.key === 'fixture-research-model')
  for (const counter of ['requests', 'input_tokens', 'cached_tokens', 'output_tokens', 'reasoning_tokens'] as const) {
    expect(item?.[counter], counter).toBe(expected[counter])
  }
  const charged = Number(expected.usd)
  expect(charged).toBeGreaterThan(0)
  const relativeError = Math.abs(Number(item?.cost.usd) - charged) / charged
  expect(relativeError).toBeLessThanOrEqual(0.02)
  await testInfo.attach('usage-reconciliation', {
    body: JSON.stringify({ provider: expected, mantle: item, relativeError }, null, 2),
    contentType: 'application/json',
  })
  expect(browserErrors).toEqual([])
  const disconnected = Promise.all(sockets.filter((socket) => !socket.isClosed()).map((socket) => socket.waitForEvent('close')))
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Sign in', exact: true })).toBeVisible()
  await disconnected
})
