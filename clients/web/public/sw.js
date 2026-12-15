// A network-only shell. Never persist or replay requests, including authenticated HTML.
const shell = /^\/(?:workspace|inbox|library|tasks|actions|templates|devices(?:\/[\da-f-]+)?|(?:c|files|d)\/[\da-f-]+|p\/[^/]+)?\/?$/

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (request.method !== 'GET' || request.mode !== 'navigate' || request.destination !== 'document') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin || !shell.test(url.pathname)) return
  event.respondWith(fetch(request).catch(() => {
    const zh = self.navigator.language.startsWith('zh')
    const nonce = crypto.randomUUID()
    const title = zh ? '暂时无法连接 Mantle' : 'Cannot reach Mantle'
    const message = zh ? '请检查网络连接，然后重试。' : 'Check your internet connection and try again.'
    return new Response(`<!doctype html><html lang="${zh ? 'zh' : 'en'}"><meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1"><title>Mantle</title>
      <style nonce="${nonce}">
        body { margin: 0; min-height: 100vh; min-height: 100dvh; display: grid; place-items: center;
          color: #1e2a4a; background: #f6f8fd; font: 16px/1.6 system-ui, sans-serif; text-align: center; }
        main { padding: 24px; }
        h1 { font-size: 22px; margin: 12px 0 4px; }
        p { color: #566283; margin: 0 0 24px; }
        a { display: inline-block; padding: 10px 40px; background: #3e5cc9; color: white; font-weight: 600;
          border-radius: 12px; text-decoration: none; }
        @media (prefers-color-scheme: dark) {
          body { color: #e8ecfa; background: #0c1329; }
          p { color: #a9b4d6; }
        }
      </style>
      <main>
        <svg aria-hidden="true" width="72" height="72" viewBox="0 0 100 100">
          <path d="M8 78 C8 36 26 12 50 12 C74 12 92 36 92 78 C72 70 28 70 8 78 Z" fill="#3E5CC9"/>
          <path d="M33 56 V38 L50 53 L67 38 V56" fill="none" stroke="#fff" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
        <h1>${title}</h1><p>${message}</p><a href="">${zh ? '重试' : 'Retry'}</a></main></html>`, {
      status: 503,
      headers: {
        'Content-Type': 'text/html; charset=utf-8',
        'Content-Security-Policy': `default-src 'none'; style-src 'nonce-${nonce}'; frame-ancestors 'none'; base-uri 'none'`,
        'Cache-Control': 'no-store',
        'Referrer-Policy': 'no-referrer',
      },
    })
  }))
})

function notificationPath(value) {
  return typeof value === 'string' && /^\/approvals\?focus=[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(value) ? value : '/inbox'
}

self.addEventListener('push', (event) => {
  let payload
  try { payload = event.data?.json() } catch { return }
  if (typeof payload?.text !== 'string') return
  const path = notificationPath(payload.path)
  event.waitUntil(self.registration.showNotification('Mantle', {
    body: payload.text.slice(0, 512), data: { path },
  }))
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const path = notificationPath(event.notification.data?.path)
  event.waitUntil(self.clients.openWindow(new URL(path, self.location.origin).href))
})
