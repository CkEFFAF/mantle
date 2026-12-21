import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const defaultDist = fileURLToPath(new URL('../dist/', import.meta.url))

export function fulfillLearningAsset(route, dist = defaultDist) {
  const { pathname } = new URL(route.request().url())
  const path = /^\/studio\/(learning-surface-[a-f0-9]{10}\.js)$/.exec(pathname)
  if (!path) return null
  return route.fulfill({
    body: readFileSync(join(dist, path[1])),
    contentType: 'application/javascript',
  })
}
