import { defineConfig, loadEnv, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

// index.html usa %VITE_API_URL% en la CSP (en local apunta al backend). En
// producción no está definido y Vite lo dejaba literal: el navegador marcaba la
// regla como inválida en cada página. Sin valor, se quita.
function apiUrlInCsp(apiUrl: string): Plugin {
  return {
    name: 'api-url-in-csp',
    transformIndexHtml: {
      order: 'pre',
      handler: (html) => html.split('%VITE_API_URL%').join(apiUrl),
    },
  }
}

export default defineConfig(({ mode }) => ({
  plugins: [react(), apiUrlInCsp(loadEnv(mode, process.cwd(), 'VITE_').VITE_API_URL ?? '')],
  cacheDir: '/tmp/vite-cache',
  build: {
    sourcemap: false,
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://backend:8000',
        changeOrigin: true,
      },
      '/widget': {
        target: 'http://backend:8000',
        changeOrigin: true,
      },
    },
  },
}))
