import type { components } from '../../api/schema'

export type Hit = components['schemas']['SearchHit']
export type Kind = Hit['kind']
export const commands = ['newConversation', 'newBot', 'workspace', 'library', 'documents', 'records', 'tasks', 'inbox', 'actions', 'templates',
  'memory', 'devices', 'usage', 'experiments', 'settings', 'createProject', 'examples', 'automation',
  'workflows', 'network', 'importHistory', 'providers', 'models', 'channels', 'git', 'research', 'learning', 'daily', 'experimentSetup', 'importMaterial', 'connectors', 'admin', 'inspect', 'agents', 'preferences'] as const
export type Command = (typeof commands)[number]
export type Names = Record<Command, string>
const actions = new Set<Command>(['newConversation', 'newBot', 'createProject', 'experimentSetup', 'importMaterial'])
const modes: Record<string, Kind[]> = { '@': ['bot', 'user'], '#': ['task'], '/': ['file'] }
export const prefixes = ['>', '@', '#', '/'] as const

function fold(value: string) { return value.normalize('NFKC').toLowerCase().trim() }

export function parse(input: string) {
  const value = input.trimStart()
  const prefix = prefixes.find((key) => value.startsWith(key)) ?? ''
  const text = value.slice(prefix.length).trim()
  return { prefix, text, kinds: modes[prefix], remote: prefix !== '>' && !!text }
}

export function local(input: string, names: Names, memory: boolean): Command[] {
  const { prefix, text } = parse(input)
  if (prefix && prefix !== '>') return []
  const term = fold(text)
  return commands.filter((key) => {
    if (key === 'memory' && !memory) return false
    if (prefix === '>' && !actions.has(key)) return false
    return fold(names[key]).includes(term) || key.toLowerCase().includes(term)
  }).sort((a, b) => Number(fold(names[b]).startsWith(term)) - Number(fold(names[a]).startsWith(term)))
}

export function nextIndex(index: number, size: number, key: string) {
  if (!size || key === 'Home') return 0
  if (key === 'End') return size - 1
  return (index + (key === 'ArrowUp' ? size - 1 : 1)) % size
}
