import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: { '/api/v1': { target: 'http://127.0.0.1:8000', changeOrigin: true, ws: true } },
  },
  test: { environment: 'jsdom' },
})
