// W-00. Measure the entry HTML and each of its Studio assets as separate responses.
// Run after build.py. No deployment, remote request or third-party tooling needed.
import { readFileSync } from 'node:fs'
import { gzipSync } from 'node:zlib'

const root = new URL('./dist/', import.meta.url)
const html = readFileSync(new URL('index.html', root))
const files = new Map([['index.html', html]])
for (const [, path] of html.toString('utf8').matchAll(/\b(?:src|href)=["']\/studio\/([^"'?#]+)/gi)) {
  if (!/^[a-z0-9_-]+(?:\/[a-z0-9_-]+)*\.[a-z0-9]+$/i.test(path)) throw Error('Invalid Studio asset path')
  if (!files.has(path)) files.set(path, readFileSync(new URL(path, root)))
}
for (const file of ['boot.js', 'app.js', 'app.css']) {
  if (!files.has(file)) throw Error('Missing Studio entry file ' + file)
}

const limit = 300_000
let total = 0
for (const [path, data] of files) {
  const bytes = gzipSync(data, { level: 9 }).byteLength
  console.log(path, bytes)
  total += bytes
}
console.log('Studio initial shell (gzip -9): ' + total + ' bytes (target < ' + limit + ')')
if (total >= limit) process.exitCode = 1
