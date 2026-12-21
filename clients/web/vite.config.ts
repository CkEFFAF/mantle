import { readFile } from 'node:fs'
import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'
import { pdfFrame } from './scripts/pdf-frame'

const gateway = process.env.MANTLE_WEB_GATEWAY ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), pdfFrame(), {
    name: 'serve-sandbox-documents',
    apply: 'serve',
    configureServer(server) {
      // Keep Vite's HMR preamble out of the hash-locked iframe document.
      const documents = new Set([
        '/src/features/learning/learning.html',
        '/src/features/surfaces/example.html',
        '/src/features/surfaces/workbench.html',
      ])
      server.middlewares.use((request, response, next) => {
        const file = request.url?.split('?')[0]
        if (request.method !== 'GET' || !file || !documents.has(file) ||
          !request.headers.accept?.includes('text/html')) return next()
        readFile(resolve(server.config.root, file.slice(1)), (error, data) => {
          if (error) return next(error)
          response.setHeader('Content-Type', 'text/html;charset=utf-8')
          response.setHeader('Cache-Control', 'no-store')
          response.end(data)
        })
      })
    },
  }],
  // The Git worker opens after the user picks a folder. Prebundle its imports so
  // dependency discovery on first use cannot reload the page and lose that handle.
  optimizeDeps: { include: ['buffer', 'diff', 'isomorphic-git'] },
  server: {
    host: '127.0.0.1',
    proxy: {
      '/v1': { target: gateway, ws: true },
      '/admin/v1': gateway,
    },
  },
  build: {
    manifest: true,
    rollupOptions: {
      output: {
        // Keep individual icons and small shared helpers off the critical request path.
        manualChunks(id) {
          if (id.includes('/node_modules/lucide-react/')) return 'icons'
        },
        experimentalMinChunkSize: 12 * 1024,
      },
    },
  },
  test: { environment: 'jsdom', include: ['src/**/*.test.{ts,tsx}'] },
})
