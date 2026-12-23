import './buffer'
import type { Change, Reply, Request } from './data'
import { directory } from './directory'
import { importPatch, repository } from './repository'

let repo: ReturnType<typeof repository> | undefined
let changes: Change[] = []
let imported: ReturnType<typeof importPatch> | undefined

async function execute(request: Request): Promise<Reply> {
  if (request.type === 'patch') {
    if (request.file.size > 2 * 1024 ** 2) throw new Error('Diff too large')
    imported = importPatch(await request.file.text())
    return { type: 'files', files: imported.files, limited: imported.limited }
  }
  if (request.type === 'open') {
    repo = repository(directory(request.dir))
    return repo.history()
  }
  if (request.type === 'file' && imported) return { type: 'diff', patch: imported.patches[request.index] ?? null }
  if (!repo) throw new Error('No repository')
  if (request.type === 'branch') return repo.history(request.branch)
  if (request.type === 'commit') {
    const result = await repo.changes(request.oid, request.parent)
    changes = result.files
    return { type: 'files', ...result }
  }
  const entry = changes[request.index]
  return { type: 'diff', patch: entry ? await repo.diff(entry) : null }
}

// Serialize requests so rapid selections cannot reuse another commit's file list.
let pending = Promise.resolve()
self.onmessage = ({ data }: MessageEvent<{ id: number; request: Request }>) => {
  pending = pending.then(async () => {
    const reply: Reply = await execute(data.request).catch(() => ({ type: 'error' as const }))
    self.postMessage({ id: data.id, reply })
  })
}
