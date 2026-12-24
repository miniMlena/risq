import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const quantum = {target: 'http://127.0.0.1:8001', changeOrigin: true}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: '127.0.0.1',
    port: 3000,
    strictPort: true,
    proxy: {
      '/quantum/': {...quantum, rewrite: path => path.replace(/^\/quantum/, '')},
      '^/(curves-ui\\.(css|js)|assistant\\.js|assistant-drawer\\.css|ui-shell\\.js|t1\\.png|favicon\\.ico)$': quantum,
      '/api/v1/': quantum,
      '/api/': {target: 'http://127.0.0.1:8000', changeOrigin: true},
    },
  },
  preview: {port: 3000, host: '127.0.0.1'},
})
