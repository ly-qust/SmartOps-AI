// @vitest-environment jsdom
import {createApp,nextTick} from 'vue'
import {expect,test} from 'vitest'
import Runtime from '../src/Runtime.vue'

test('分页时不混合两类证据，切换失败清除旧值，诊断保留零退出码',async()=>{
  const root=document.createElement('div')
  const observed_at=new Date().toISOString()
  let calls=0
  const app=createApp(Runtime,{load:async()=>{
    calls++
    if(calls===1)return {status:'ok',observed_at,items:Array.from({length:12},(_,i)=>({
      name:'worker',pid:i+1,started:observed_at,cpu:i,state:'S',rss:2048,memory_pct:1,quality:'valid'}))}
    if(calls===2)return {status:'unsupported',items:[],observed_at}
    return {status:'ok',observed_at,items:[{name:'demo.service',availability:'ok',active:'inactive',
      load:'loaded',exit_code:1,exit_status:0,sub:'dead',result:'success'}]}
  }})
  const click=async(name:string)=>{
    const button=Array.from(root.querySelectorAll('button')).find(b=>b.textContent?.trim()===name)
    expect(button).toBeTruthy()
    button!.click()
    await Promise.resolve()
    await nextTick()
  }
  app.mount(root)
  try{
    await click('查询进程')
    expect(root.querySelectorAll('.instance')).toHaveLength(10)
    await click('下一页')
    expect(root.querySelectorAll('.instance')).toHaveLength(2)
    await click('查询服务')
    expect(root.querySelectorAll('.instance')).toHaveLength(0)
    expect(root.textContent).toContain('不支持 systemd')
    await click('查询服务')
    await click('查看诊断')
    expect(root.textContent).toContain('退出码 0')
    expect(root.querySelector('.unit')?.textContent).toContain('未运行')
  }finally{app.unmount()}
})
