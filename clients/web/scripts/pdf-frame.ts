import { buildSync } from 'esbuild'
import { createHash } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Plugin } from 'vite'

// This document must not inherit the application's origin or Vite's development client.
export function pdfFrame(): Plugin {
  let assets: Map<string, string> | undefined
  function bundle() {
    if (assets) return assets
    const root = dirname(createRequire(import.meta.url).resolve('pdfjs-dist/package.json'))
    const read = (name: string) => readFileSync(join(root, name), 'utf8')
    const resources: Record<string, string> = {}
    const licenses = [read('LICENSE')]
    for (const folder of ['cmaps', 'standard_fonts', 'wasm']) {
      for (const name of readdirSync(join(root, folder))) {
        if (name.startsWith('LICENSE')) licenses.push(read(folder + '/' + name))
        else if (/\.(bcmap|ttf|pfb)$/.test(name)) {
          resources[name] = readFileSync(join(root, folder, name)).toString('base64')
        }
      }
    }
    // A blob worker cannot resolve PDF.js's variable dynamic import. Statically link
    // its two JS image decoders without granting network or WebAssembly access.
    const worker = read('build/pdf.worker.mjs')
    const modulePath = '`${WasmImage.#wasmUrl}${this._noWasmFilename}`'
    const start = worker.indexOf('import(')
    const end = worker.indexOf(modulePath + ')', start)
    if (start < 0 || end < start || worker.indexOf('import(', start + 1) !== -1) {
      throw new Error('Review PDF.js image decoder imports before updating the sandbox')
    }
    const source = [
      "import * as fax from './wasm/jbig2_nowasm_fallback.js'",
      "import * as jpx from './wasm/openjpeg_nowasm_fallback.js'",
      'const decoders = { "jbig2_nowasm_fallback.js": fax, "openjpeg_nowasm_fallback.js": jpx }',
      worker.slice(0, start) + 'decoders[this._noWasmFilename]' + worker.slice(end + modulePath.length + 1),
    ].join('\n')
    const workerScript = buildSync({
      stdin: { contents: source, resolveDir: root }, bundle: true, platform: 'browser',
      format: 'iife', target: 'es2022', minify: true, write: false, define: { 'import.meta.url': 'location.href' },
    }).outputFiles[0]?.text
    if (!workerScript) throw new Error('Missing PDF worker')
    const js = buildSync({
      entryPoints: [fileURLToPath(new URL('../src/features/viewers/pdf-frame.ts', import.meta.url))],
      bundle: true, platform: 'browser', format: 'iife', target: 'es2022', minify: true, write: false,
      define: {
        PDF_WORKER_MODULE: JSON.stringify(workerScript),
        PDF_RESOURCES: JSON.stringify(resources),
        'import.meta.url': 'location.href',
      },
    }).outputFiles[0]?.text
    if (!js) throw new Error('Missing PDF renderer')
    const script = 'pdf-frame-' + createHash('sha256').update(js).digest('hex').slice(0, 16) + '.js'
    const html = '<!doctype html><html><head><meta charset="utf-8">'
      + '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'self\'; '
      + 'worker-src blob:; base-uri \'none\'; form-action \'none\'">'
      + '<title>PDF</title><script defer src="./' + script + '"></script></head><body></body></html>'
    assets = new Map([['pdf-frame.html', html], [script, js], ['pdf-licenses.txt', licenses.join('\n\n')]])
    return assets
  }
  return {
    name: 'mantle-pdf-frame',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (!req.url?.startsWith('/assets/pdf-')) return next()
        const path = req.url.slice('/assets/'.length)
        const asset = bundle().get(path)
        if (!asset) return next()
        res.setHeader('Content-Type', path.endsWith('.html') ? 'text/html' : path.endsWith('.js') ? 'text/javascript' : 'text/plain')
        res.end(asset)
      })
    },
    generateBundle() {
      for (const [name, source] of bundle()) this.emitFile({ type: 'asset', fileName: 'assets/' + name, source })
    },
  }
}
