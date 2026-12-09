import { readFileSync } from 'node:fs'
import { gzipSync } from 'node:zlib'

const root = new URL('../dist/', import.meta.url)
const manifest = JSON.parse(readFileSync(new URL('.vite/manifest.json', root), 'utf8'))
const seen = new Set()
const files = new Set(['index.html'])

function include(key) {
  if (seen.has(key)) return
  seen.add(key)
  const entry = manifest[key]
  if (!entry) throw new Error(`Missing manifest entry ${key}`)
  files.add(entry.file)
  for (const file of [...(entry.css ?? []), ...(entry.assets ?? [])]) files.add(file)
  for (const chunk of entry.imports ?? []) include(chunk)
}

for (const [key, entry] of Object.entries(manifest)) {
  if (entry.isEntry) include(key)
}
const bytes = [...files].reduce(
  (total, file) => total + gzipSync(readFileSync(new URL(file, root))).byteLength,
  0,
)
const limit = 300_000
console.log(`Mantle Web initial shell: ${bytes} bytes gzip`)
if (bytes >= limit) throw new Error(`Initial shell exceeded the ${limit}-byte gzip budget`)
