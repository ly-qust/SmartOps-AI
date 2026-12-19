// @vitest-environment jsdom
import { createApp, nextTick } from 'vue'
import { describe, expect, it, vi, afterEach } from 'vitest'
import App from '../src/App.vue'
import { check } from '../src/health'

afterEach(() => vi.unstubAllGlobals())

describe('health checks', () => {
  it('rejects unexpected success bodies and connection failures', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(Response.json({ status: 'alive' }))
      .mockRejectedValueOnce(new Error('offline')))
    expect(await check('ready')).toBe('error')
    expect(await check('live')).toBe('error')
  })

  it('allows retry after a dependency failure and keeps previous results', async () => {
    const root = document.createElement('div')
    const mock = vi.fn()
      .mockResolvedValueOnce(Response.json({ status: 'alive' }))
      .mockResolvedValueOnce(Response.json({ status: 'unavailable' }, { status: 503 }))
      .mockResolvedValueOnce(Response.json({ status: 'alive' }))
      .mockResolvedValueOnce(Response.json({ status: 'ready' }))
    vi.stubGlobal('fetch', mock)
    const app = createApp(App)
    app.mount(root)
    await nextTick()
    const button = root.querySelector('button')!
    expect(button.disabled).toBe(true)
    await vi.waitFor(() => expect(root.textContent).toContain('数据库尚未就绪'))
    button.click()
    await vi.waitFor(() => expect(root.textContent).toContain('开发环境已就绪'))
    expect(root.querySelectorAll('tbody tr')).toHaveLength(2)
    expect(mock).toHaveBeenCalledTimes(4)
    app.unmount()
  })
})
