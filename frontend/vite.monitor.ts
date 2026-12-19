import { defineConfig, type UserConfigFnObject } from 'vite'
import base from './vite.config.ts'

export default defineConfig(env => {
  const config = (base as UserConfigFnObject)(env)
  const proxy = config.server?.proxy
  if (proxy) proxy['/api/v1/'] = proxy['^/health/(live|ready)$']
  return config
})
