// @vitest-environment jsdom
import {createApp,nextTick} from 'vue'
import {expect,test,vi} from 'vitest'
import ContainerExits from '../src/ContainerExits.vue'

const api=vi.hoisted(()=>vi.fn())
vi.mock('../src/api',()=>({useSession:()=>({api}),ApiError:class extends Error{}}))

test('退出意图由服务端判定，受限或读取失败时不显示旧证据',async()=>{
  const root=document.createElement('div')
  const at='2026-12-20T10:00:00Z'
  const sample={container_id:'a'.repeat(64),at,operation:null,operation_at:null}
  api.mockResolvedValueOnce({status:'stale',sampled_at:at,items:[
    {...sample,ns:'1',exit_code:137,verdict:'planned',plan_start:at,plan_stop:'2026-12-20T10:05:00Z'},
    {...sample,ns:'2',exit_code:0,verdict:'unknown'}
  ]}).mockRejectedValueOnce(new Error('授权已变更'))
  const app=createApp(ContainerExits,{host:'lab',canReadLog:()=>false})
  app.mount(root)
  try{
    await nextTick()
    await nextTick()
    expect(root.textContent).toContain('观测已过期')
    expect(root.textContent).toContain('0 条警告')
    expect(root.textContent).toContain('意图未知')
    expect(root.textContent).toContain('退出码 0')
    root.querySelector('article button')?.dispatchEvent(new Event('click'))
    await nextTick()
    expect(root.textContent).toContain('计划停止窗口')
    expect(root.textContent).toContain('暂无可用日志入口')
    root.querySelector('button')?.click()
    await nextTick()
    await nextTick()
    expect(root.textContent).toContain('授权已变更')
    expect(root.querySelectorAll('article')).toHaveLength(0)
  }finally{app.unmount()}
})
