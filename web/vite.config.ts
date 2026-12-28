/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  // Same origin in development, as the Vercel rewrite gives in production, so session cookies just work.
  server: { proxy: { '/api': 'http://localhost:8000', '/v1': 'http://localhost:8000' } },
  test: { environment: 'jsdom' },
})
