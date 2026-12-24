import { svelte } from '@sveltejs/vite-plugin-svelte'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  base: './', // works at the top of a domain and in a folder, as on GitHub Pages
  plugins: [svelte()],
  build: { target: 'es2022', chunkSizeWarningLimit: 10000 }, // the score renderer alone is 9 MB
  server: { proxy: { '/api': 'http://127.0.0.1:8091' } },
  test: { environment: 'jsdom', include: ['test/**/*.test.ts'] },
})
