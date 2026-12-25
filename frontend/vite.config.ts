import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const config = loadEnv(mode, '.', '')
  return {
    plugins: [react()],
    server: {
      proxy: {
        '/api': config.TWIGGY_DEV_API_URL ?? 'http://127.0.0.1:8000',
      },
    },
  }
})
