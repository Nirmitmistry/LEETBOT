import process from 'node:process'
import { defineConfig, loadEnv } from 'vite'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command, mode }) => {
  if (command === 'build') {
    const { VITE_API_URL } = loadEnv(mode, process.cwd(), 'VITE_')
    const apiUrl = URL.parse(VITE_API_URL?.trim() ?? '')
    const allowedProtocols = process.env.VERCEL ? ['https:'] : ['https:', 'http:']
    if (!apiUrl || !allowedProtocols.includes(apiUrl.protocol) ||
        apiUrl.username || apiUrl.password || apiUrl.search || apiUrl.hash) {
      throw new Error('Set VITE_API_URL to the backend URL before building. Vercel requires HTTPS.')
    }
  }

  return {
    plugins: [react(), tailwindcss()],
    server: {
      proxy: {
        '/api': {
          target: 'http://localhost:8000',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
      },
    },
  }
})
