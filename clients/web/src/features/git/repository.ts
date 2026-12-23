import { parsePatch, structuredPatch } from 'diff'
import { currentBranch, listBranches, log, readBlob, TREE, walk } from 'isomorphic-git'
import type { FsClient } from 'isomorphic-git'
import type { Change, Commit, Patch, Reply } from './data'

const maxText = 512 * 1024

export function importPatch(text: string) {
  if (text.length > 2 * 1024 ** 2) throw new Error('Diff too large')
  const patches = parsePatch(text)
  if (!patches.length || !patches.some(p => p.hunks.length)) throw new Error('Not a unified diff')
  const files = patches.slice(0, 500).map((p): Change => {
    const removed = p.newFileName === '/dev/null'
    const name = removed ? p.oldFileName : p.newFileName
    return { path: name?.replace(/^[ab]\//, '') || 'diff', kind: removed ? 'D' : p.oldFileName === '/dev/null' ? 'A' : 'M' }
  })
  return { files, patches, limited: patches.length > files.length }
}

export function repository(fs: FsClient) {
  const repo = { fs, gitdir: '/.git', dir: '/', cache: {} }
  async function history(branch?: string): Promise<Reply> {
    const branches = await listBranches(repo)
    const selected = branch || await currentBranch(repo) || ''
    if (selected && !branches.includes(selected)) throw new Error('Unknown branch')
    const entries = await log({ ...repo, ref: selected ? 'refs/heads/' + selected : 'HEAD', depth: 100 })
    const commits: Commit[] = entries.map(({ oid, commit }) => ({
      oid, message: commit.message.trim().slice(0, 2000), author: commit.author.name.slice(0, 120),
      time: commit.author.timestamp * 1000, parents: commit.parent,
    }))
    return { type: 'history', commits, branches, branch: selected }
  }

  async function changes(oid: string, parent?: string) {
    const files: Change[] = []
    let limited = false
    await walk({
      ...repo, trees: parent ? [TREE({ ref: oid }), TREE({ ref: parent })] : [TREE({ ref: oid })],
      map: async (path, [current, old]) => {
        if (path === '.') return
        if (files.length >= 500) { limited = true; return null }
        const to = await current?.oid()
        const from = await old?.oid()
        if (from === to && await current?.mode() === await old?.mode()) return null
        const a = await old?.type()
        const b = await current?.type()
        if (b === 'tree' || a === 'tree') {
          if ((!a || a === 'tree') && (!b || b === 'tree')) return
        }
        if (files.length >= 500) { limited = true; return null }
        files.push({ path, from, to, kind: !from ? 'A' : !to ? 'D' : 'M',
          binary: (!!a && a !== 'blob') || (!!b && b !== 'blob') })
      },
    })
    return { files: files.sort((a, b) => a.path.localeCompare(b.path)), limited }
  }

  async function content(oid?: string) {
    if (!oid) return ''
    const { blob } = await readBlob({ ...repo, oid })
    if (blob.length > maxText || blob.includes(0)) return null
    try { return new TextDecoder('utf8', { fatal: true }).decode(blob) } catch { return null }
  }
  async function diff(change: Change): Promise<Patch> {
    if (change.binary) return null
    const before = await content(change.from)
    const after = await content(change.to)
    if (before === null || after === null) return null
    return structuredPatch(change.path, change.path, before, after, '', '', { context: 3, timeout: 1200, maxEditLength: 5000 }) ?? null
  }
  return { history, changes, diff }
}
