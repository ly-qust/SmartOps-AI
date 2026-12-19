import { readFileSync } from 'node:fs'
import { Agent } from 'node:https'
import { fileURLToPath } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

function devServer() {
  const tls = (file: string) => readFileSync(fileURLToPath(new URL('../.local/tls/' + file, import.meta.url)))
  return {
    host: '127.0.0.1',
    port: 15173,
    strictPort: true,
    cors: false,
    https: { key: tls('server.key'), cert: tls('server.pem') },
    proxy: {
      '^/health/(live|ready)$': {
        target: 'https://127.0.0.1:18000',
        changeOrigin: true,
        secure: true,
        agent: new Agent({ ca: tls('ca.pem') }),
      },
    },
  }
}

export default defineConfig(({ command }) => ({
  plugins: [vue()],
  server: command === 'serve' && !process.env.VITEST ? devServer() : undefined,
}))
