import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const defaultDist = fileURLToPath(new URL('../dist/', import.meta.url))

export function fulfillLearningAsset(route, dist = defaultDist) {
  const { pathname } = new URL(route.request().url())
  const path = /^\/studio\/(learning-surface-[a-f0-9]{10}\.js|(?:group-chat|chat-asks|chat-files|chat-markdown|chat-own|side-tools|desk|desk-windows|right-click|agent-quota|agent-quota-view|files-panel|remote)\.(?:js|css)|bots-page\.js|office\.js|(?:pdfjs|xterm)-[\w.-]+\/[\w.\/-]+)$/.exec(pathname)
  if (!path) return null
  return route.fulfill({
    body: readFileSync(join(dist, path[1])),
    contentType: path[1].endsWith('.css') ? 'text/css' : 'application/javascript',
  })
}
