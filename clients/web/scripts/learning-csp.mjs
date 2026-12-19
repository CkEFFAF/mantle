// Rebuild only the inline script hash, never relax the study panel's sandbox.
import { createHash } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'

const path = new URL('../src/features/learning/learning.html', import.meta.url)
const html = (await readFile(path, 'utf8')).replace(/\r\n?/g, '\n')
const scripts = [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/gi)]
const directive = /script-src 'sha256-[a-zA-Z0-9+/]+=*'"/
if (scripts.length !== 1 || !scripts[0][0].startsWith('<script>') || !directive.test(html)) {
  throw Error('Expected a single inline study panel script and its CSP hash')
}
const hash = createHash('sha256').update(scripts[0][1], 'utf8').digest('base64')
const updated = html.replace(directive, `script-src 'sha256-${hash}'"`)
if (html !== updated) {
  if (!process.argv.includes('--write')) throw Error('Review learning.html, then run node scripts/learning-csp.mjs --write')
  await writeFile(path, updated, 'utf8')
}
console.log('Learning panel CSP matches the inline script')
