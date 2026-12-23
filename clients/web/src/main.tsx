import '@fontsource/fredoka/latin-600.css'
import './design/base.css'
import './i18n'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { setNonce } from 'get-nonce'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { router } from './app/router'
import { initializeTheme } from './ui/theme'

initializeTheme()

const styleNonce = document.querySelector<HTMLMetaElement>('meta[name="mantle-style-nonce"]')?.nonce
if (styleNonce) setNonce(styleNonce)

const mount = document.getElementById('root')
if (mount === null) throw new Error('Missing Mantle app root')
const queryClient = new QueryClient()

createRoot(mount).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
)
