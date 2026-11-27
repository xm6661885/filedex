import { defineConfig } from 'vite'
import preact from '@preact/preset-vite'

const backend = process.env.FILEDEX_BACKEND || 'http://[::1]:8768'

export default defineConfig({
  plugins: [preact()],
  build: { outDir: 'dist', assetsDir: 'assets', sourcemap: false },
  server: { host: '::', proxy: { '/api': backend } },
})
