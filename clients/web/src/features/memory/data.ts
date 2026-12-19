import { infiniteQueryOptions, queryOptions, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { errorCode } from '../../api/errors'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import type { Bot } from '../workbench/queries'
import { m2Key } from '../workbench/queries'

type Schema = components['schemas']
export type Memory = Schema['MemoryReply']
export type Detail = Schema['MemoryDetail']
export type Line = Schema['LineageEntry']
export type Question = Schema['MemoryQuestion']
export type Filters = Omit<Schema['BrowseBody'], 'cursor' | 'limit'>
export type Undo = { target: 'change' | 'episode' | 'import'; id: string }
export type Scope = { id: string; name: string; members?: Bot[]; bot?: Bot }
export type Group = Schema['GroupReply']
export const kinds: Memory['kind'][] = ['fact', 'preference', 'decision', 'procedure', 'result', 'todo', 'profile']
export const tiers: Memory['tier'][] = ['confirmed', 'observed', 'tentative']
export const statuses: Memory['status'][] = ['active', 'archived', 'superseded', 'expired', 'deleted']
export const memoryKey = (user: string) => [...m2Key(user), 'memory'] as const

export function memoryList(user: string, filters: Filters) {
  return infiniteQueryOptions({
    queryKey: [...memoryKey(user), 'browse', filters],
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam, signal }) => {
      const group = filters.scope?.startsWith('group:') ? filters.scope : undefined
      if (group) return responseData(await api.GET('/v1/memory', {
        params: { query: { scope: group, limit: 40, cursor: pageParam, status: 'active' } }, signal,
      }))
      return responseData(await api.POST('/v1/memory/browse', {
        body: { ...filters, cursor: pageParam, limit: 40 }, signal,
      }))
    },
    getNextPageParam: (last) => last.next_cursor,
    gcTime: 0,
  })
}

export const memoryGroups = (user: string) => queryOptions({
  queryKey: [...memoryKey(user), 'groups'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/groups', { signal })),
  retry: false,
})

export const groupMembers = (user: string, group?: Group) => queryOptions({
  queryKey: [...memoryKey(user), 'group-members', group?.id],
  enabled: !!group,
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/groups/{group_id}/members', {
    params: { path: { group_id: group?.id ?? '' } }, signal,
  })),
  retry: false,
})

export const questionsQuery = (user: string) => queryOptions({
  queryKey: [...memoryKey(user), 'questions'],
  refetchInterval: 30_000,
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/memory/questions', {
    params: { query: { limit: 50 } }, signal,
  })),
  gcTime: 0,
})

export async function readDetail(id: string, signal?: AbortSignal) {
  return responseData(await api.GET('/v1/memory/{memory_id}', {
    params: { path: { memory_id: id }, query: { include_deleted: true } }, signal,
  }))
}

export function useMemoryAction(user: string) {
  const client = useQueryClient()
  const state = useAction()
  const [notice, setNotice] = useState('')
  const { t } = useTranslation()
  function run(work: () => Promise<unknown>, onSuccess?: () => void) {
    void state.action(async () => {
      setNotice('')
      const refresh = () => client.invalidateQueries({ queryKey: memoryKey(user) })
      try {
        await work()
      } catch (error) {
        if (['state_conflict', 'version_conflict', 'not_found'].includes(errorCode(error) ?? '')) {
          await refresh()
        }
        throw error
      }
      await refresh()
      setNotice(t('memory.saved'))
      onSuccess?.()
    })
  }
  return { ...state, run, notice }
}

export async function answer(user: string, question: Question, choice: Schema['MemoryAnswer'],
  client: ReturnType<typeof useQueryClient>) {
  requireOk(await api.POST('/v1/memory/questions/{question_id}', {
    params: { path: { question_id: question.id } }, body: { answer: choice },
  }))
  await client.invalidateQueries({ queryKey: [...m2Key(user), 'messages'] })
}

export async function feedback(item: Memory, signal: Schema['Signal']) {
  requireOk(await api.POST('/v1/memory/{memory_id}/feedback', {
    params: { path: { memory_id: item.id } }, body: { signal, version: item.version },
  }))
}

export async function undo({ target, id }: Undo) {
  requireOk(await api.POST('/v1/memory/lineage/{lineage_id}/undo', {
    params: { path: { lineage_id: id }, query: { target } },
  }))
}

function matches(line: Line, row: Memory) {
  if (line.memory_id === row.id) return line.after.version === row.version
  const replacement = line.after.replacement
  return typeof replacement === 'object' && replacement !== null && 'id' in replacement
    && 'version' in replacement && replacement.id === row.id && replacement.version === row.version
}

export function undoOptions(line: Line, row: Memory): Undo[] {
  if (line.undone_by || line.operation === 'undo') return []
  const options: Undo[] = []
  if (matches(line, row)) options.push({ target: 'change', id: line.id })
  const episode = line.episode_id ?? line.actor.episode_id
  if (typeof episode === 'string') options.push({ target: 'episode', id: episode })
  if (line.actor.kind === 'import' && typeof line.actor.import_job_id === 'string') {
    options.push({ target: 'import', id: line.actor.import_job_id })
  }
  return options
}

// Never undo an unseen revision when the digest is stale.
export async function undoWeekly(row: Memory) {
  const current = await readDetail(row.id)
  const change = current.lineage.find((line) => line.operation !== 'undo' && !line.undone_by && matches(line, row))
  if (current.version !== row.version || !change) throw { error: { code: 'version_conflict' } }
  await undo({ target: 'change', id: change.id })
}

export function formatDate(value: string, language: string, short = false) {
  return new Intl.DateTimeFormat(language, short ? { month: 'short', day: 'numeric' }
    : { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
}

export function scopeName(scope: string, options: Scope[]) {
  return options.find((entry) => entry.id === scope)?.name ?? scope.split('/').at(-1) ?? scope
}
