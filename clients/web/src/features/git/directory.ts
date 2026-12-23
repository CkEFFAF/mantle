import type { PromiseFsClient } from 'isomorphic-git'

const missing = () => Object.assign(new Error('Missing Git data'), { code: 'ENOENT' })
const deny = async () => { throw Object.assign(new Error('Read only'), { code: 'EROFS' }) }

// The worker only receives the .git directory. No access to working files, config or hooks.
export function directory(root: FileSystemDirectoryHandle): PromiseFsClient {
  const folders = new Map<string, FileSystemDirectoryHandle>([['', root]])
  let read = 0
  function parts(path: string) {
    if (!path?.startsWith('/.git/')) throw missing()
    const name = path.slice(6).replace(/\/$/, '')
    if (!/^(?:HEAD|shallow|packed-refs|refs\/heads(?:\/.*)?|objects\/(?:[0-9a-f]{2}\/[0-9a-f]{38}|pack(?:\/pack-[0-9a-f]{40}\.(?:pack|idx))?))$/.test(name)) throw missing()
    const result = name.split('/')
    if (result.some(key => !key || key === '.' || key === '..' || key.includes('\\'))) throw missing()
    return result
  }
  async function folder(keys: string[]) {
    let dir = root
    let path = ''
    for (const key of keys) {
      path += '/' + key
      dir = folders.get(path) ?? await dir.getDirectoryHandle(key).catch(() => { throw missing() })
      folders.set(path, dir)
    }
    return dir
  }
  async function file(path: string) {
    const keys = parts(path)
    const name = keys.pop()
    if (!name) throw missing()
    const dir = await folder(keys)
    return (await dir.getFileHandle(name).catch(() => { throw missing() })).getFile()
  }
  async function stat(path: string) {
    const keys = parts(path)
    const dir = await folder(keys).catch(() => null)
    if (!dir) await file(path)
    return { isDirectory: () => !!dir, isFile: () => !dir, isSymbolicLink: () => false }
  }
  return { promises: {
    async readFile(path: string, encoding?: string | { encoding?: string }) {
      const entry = await file(path)
      read += entry.size
      if (entry.size > 128 * 1024 ** 2 || read > 384 * 1024 ** 2) throw new Error('Repository too large')
      return (typeof encoding === 'string' ? encoding : encoding?.encoding) === 'utf8'
        ? entry.text() : new Uint8Array(await entry.arrayBuffer())
    },
    async readdir(path: string) {
      const dir = await folder(parts(path))
      const entries: string[] = []
      for await (const name of (dir as FileSystemDirectoryHandle & { keys(): AsyncIterable<string> }).keys()) {
        if (entries.length >= 10000) throw new Error('Too many entries')
        entries.push(name)
      }
      return entries
    },
    stat, lstat: stat, writeFile: deny, mkdir: deny, unlink: deny, rmdir: deny, symlink: deny, readlink: deny,
  } }
}
