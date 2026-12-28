/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  // Same origin in development, as the Vercel rewrite gives in production, so session cookies just work.
  server: { proxy: { '/api': 'http://localhost:8000', '/v1': 'http://localhost:8000' } },
  // Every time in the app is UTC. Tested somewhere that isn't, or a local time would slip through on a UTC machine.
  test: { environment: 'jsdom', env: { TZ: 'Asia/Karachi' } },
})
