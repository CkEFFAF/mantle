import { queryOptions } from '@tanstack/react-query'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { m2Key } from '../workbench/queries'

export type Provider = components['schemas']['AccountReply']
export type Model = components['schemas']['ModelReply']
export type Adapter = components['schemas']['Adapter']
export const adapters = ['openai_compat', 'openai', 'deepseek', 'opencode_go', 'anthropic'] as const satisfies Adapter[]
export type ChatAdapter = (typeof adapters)[number]
export const providerNames: Record<Adapter, string> = {
  openai_compat: 'OpenAI-compatible', openai: 'OpenAI', deepseek: 'DeepSeek',
  opencode_go: 'OpenCode Go', anthropic: 'Anthropic', cloudflare: 'Cloudflare',
}

export const providerQuery = (user: string) => queryOptions({
  queryKey: [...m2Key(user), 'providers'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/providers', { signal })),
})

export const modelsQuery = (user: string) => queryOptions({
  queryKey: [...m2Key(user), 'models'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/models', { signal })),
})

export const routingQuery = (user: string) => queryOptions({
  queryKey: [...m2Key(user), 'routing'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/routing', { signal })),
})

export const hostedFallbackQuery = (user: string) => queryOptions({
  queryKey: [...m2Key(user), 'routing', 'hosted-fallback'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/routing/background/hosted-fallback', { signal })),
  refetchInterval: (query) => query.state.data?.available ? 60_000 : false,
})
