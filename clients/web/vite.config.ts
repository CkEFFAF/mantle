import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'
import { pdfFrame } from './scripts/pdf-frame'

const gateway = process.env.MANTLE_WEB_GATEWAY ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), pdfFrame()],
  server: {
    host: '127.0.0.1',
    proxy: {
      '/v1': { target: gateway, ws: true },
      '/admin/v1': gateway,
    },
  },
  build: { manifest: true },
  test: { environment: 'jsdom', include: ['src/**/*.test.{ts,tsx}'] },
})
