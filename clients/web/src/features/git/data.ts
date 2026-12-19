import type { StructuredPatch } from 'diff'

export type Commit = { oid: string; parents: string[]; message: string; author: string; time: number }
export type Change = { path: string; from?: string; to?: string; kind: 'A' | 'M' | 'D'; binary?: boolean }
export type Patch = Pick<StructuredPatch, 'hunks'> | null
export type Request =
  | { type: 'open'; dir: FileSystemDirectoryHandle }
  | { type: 'branch'; branch: string }
  | { type: 'commit'; oid: string; parent?: string }
  | { type: 'file'; index: number }
  | { type: 'patch'; file: File }
export type Reply =
  | { type: 'history'; commits: Commit[]; branches: string[]; branch: string }
  | { type: 'files'; files: Change[]; limited: boolean }
  | { type: 'diff'; patch: Patch }
  | { type: 'error' }

// Every open lane tracks one pending parent. Joining an existing lane marks a merge.
export function graph(commits: Commit[]) {
  const lanes: string[] = []
  return commits.map(commit => {
    if (!lanes.includes(commit.oid)) lanes.push(commit.oid)
    const lane = lanes.indexOf(commit.oid)
    const before = lanes.slice()
    lanes.splice(lane, 1)
    const newParents = commit.parents.filter(parent => !lanes.includes(parent))
    lanes.splice(lane, 0, ...newParents)
    const edges = before.flatMap((oid, from) => (oid === commit.oid ? commit.parents : [oid])
      .map(parent => ({ from, to: lanes.indexOf(parent) })))
    return { lane, edges, width: Math.max(before.length, lanes.length) }
  })
}
