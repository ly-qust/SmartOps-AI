import { test, expect, type Page } from '@playwright/test'
import { resolve } from 'node:path'

test.use({channel:'msedge', viewport:{width:1360,height:940}, timezoneId:'Asia/Shanghai'})
const instant=Date.parse('2026-12-19T02:15:00Z')
const stamp=(seconds:number)=>new Date(instant-seconds*1000).toISOString()

// Browser-only fixtures. No credentials, live endpoints or listening ports.
async function setup(page:Page,placeholder=false){
  page.on('pageerror',e=>{throw e})

  const state={missing:false, placeholder, stale:false, failure:0, empty:false, cpu:24, device:'', slow:false,
    role:'viewer', visible:['a','b']}
  const hosts=['a','b'].map(id=>({id,name:'演示主机 '+id.toUpperCase()+' · 测试数据',scope:'vm',
    interval_s:15,os:'Linux',status:'online',last_seen_at:stamp(1)}))
  function point(i:number){
    const age=(state.stale?126:6)+15*i
    const net=(name:string,bytes:number)=>({kind:'network',device_key:name,quality:{},
      metrics:{rx_bytes:bytes,rx_bytes_s:i?320+80*Math.sin(i):0,tx_bytes_s:130+40*Math.cos(i)}})
    const absent=(device_key:string)=>({kind:'network',device_key,
      metrics:{rx_bytes:null,tx_bytes:null,rx_bytes_s:null,tx_bytes_s:null},
      quality:{rx_bytes:'missing',tx_bytes:'missing',rx_bytes_s:'missing',tx_bytes_s:'missing'}})
    const devices=[...(state.placeholder?[absent('unavailable')]:
      [net('eth1',100),!i&&state.missing?absent('ens33'):net('ens33',500)]),
      {kind:'filesystem',device_key:'/',quality:{},metrics:{fs_pct:45,fs_free_bytes:55*2**30,fs_total_bytes:100*2**30}}]
    return {batch_id:String(i),sampled_at:stamp(age),received_at:stamp(age-1),interval_s:15,
      freshness:age>45?'stale':'fresh',devices,quality:{},metrics:{
        cpu_pct:state.cpu+Math.round(8*Math.sin(i)),cpu_count:4,mem_pct:57+2*Math.sin(i/3),
        mem_total_bytes:8*2**30,mem_available_bytes:3.44*2**30,load_1:0.6+0.2*Math.cos(i),load_5:0.46,load_15:0.34}}
  }

  await page.clock.setFixedTime(new Date(instant))
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url())
    if(url.origin!=='https://monitor.invalid') return route.abort()
    const path=url.pathname
    if(path==='/' || /^\/assets\/[\w.-]+$/.test(path))
      return route.fulfill({path:resolve('dist',path==='/'?'index.html':path.slice(1))})
    const reply=(json:unknown)=>route.fulfill({json})
    if(path.endsWith('/session')) return reply({login:'viewer',role:state.role})
    if(path.endsWith('/overview')) return reply({total:state.visible.length,online:state.visible.length,offline:0,unknown:0})
    if(path.endsWith('/hosts')) return reply({items:hosts.filter(h=>state.visible.includes(h.id)),next_cursor:null})
    if(path.endsWith('/latest')) return reply(point(0))
    if(path.endsWith('/metrics')){
      state.device=url.searchParams.get('device')!
      if(state.slow) return // held until canceled by a new selection or request timeout
      if(state.failure===-1) return route.abort('internetdisconnected')
      if(state.failure) return route.fulfill({status:state.failure,json:{}})
      const start=url.searchParams.get('start')!,end=url.searchParams.get('end')!
      const items=state.empty?[]:Array.from({length:60},(_,i)=>point(59-i))
        .filter(p=>p.sampled_at>=start && p.sampled_at<end).map(p=>({...p,
          devices:p.devices.filter(d=>d.kind==='filesystem'||d.device_key===state.device)}))
      return reply({start,end,items})
    }
    const host=hosts.find(h=>path.endsWith('/hosts/'+h.id))
    return host ? reply(host) : route.abort()
  })
  await page.goto('https://monitor.invalid/#/monitor/a')
  await expect(page.locator('canvas')).toHaveCount(placeholder?2:3)
  return state
}
async function refresh(page:Page,name='刷新'){
  await page.getByRole('button',{name,exact:true}).click()
  await expect(page.getByRole('button',{name:'刷新',exact:true})).toBeEnabled()
}
async function capture(page:Page,file:string){
  // Inspect the plotted area, not just canvas dimensions or legend pixels.
  await expect.poll(()=>page.locator('canvas').evaluateAll(nodes=>nodes.filter(node=>{
    const c=node as HTMLCanvasElement
    const pixels=c.getContext('2d')!.getImageData(c.width*.55,60,c.width*.15,130).data
    return pixels.some((v,i)=>i%4===3 && v>180 && pixels[i-1]-pixels[i-3]>100)
  }).length)).toBe(3)

  expect(await page.evaluate(()=>document.body.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width)
  await page.screenshot({fullPage:true,path:'../output/previews/m1-final/states/'+file+'.png'})
}

test('permission changes take precedence over cached history',async({page})=>{
  const s=await setup(page)
  s.failure=503
  s.visible=['a']
  await refresh(page)
  await expect(page.getByLabel('切换主机').locator('option')).toHaveCount(1)
  await expect(page.locator('.stat')).toHaveCount(4)
  s.visible=[]
  await refresh(page)
  await expect(page.locator('.stat')).toHaveCount(0)
  await expect(page.locator('.hostBar')).toHaveCount(0)
  s.visible=['a'];s.failure=0;s.role='admin'
  await refresh(page)
  await page.getByRole('link',{name:'主机管理'}).click()
  await expect(page.getByRole('button',{name:'添加主机'})).toBeVisible()
  await page.getByRole('button',{name:'添加主机'}).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  s.role='operator'
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await expect(page.locator('.top')).toContainText('运维人员')
  await expect(page.getByRole('dialog')).toBeHidden()
  await expect(page.getByRole('button',{name:'添加主机'})).toHaveCount(0)
})

test('Agent placeholder never becomes a pinned interface',async({page})=>{
  const s=await setup(page,true)
  await expect(page.getByLabel('选择网卡')).toBeDisabled()
  await expect(page.getByRole('status')).toContainText('没有网卡数据')
  s.placeholder=false
  await refresh(page)
  await expect(page.getByLabel('选择网卡')).toHaveValue('ens33')
})

test('missing NIC retains its identity, recovers, and permits explicit switching',async({page})=>{
  const s=await setup(page),select=page.getByLabel('选择网卡')
  await expect(select).toHaveValue('ens33')
  s.missing=true
  await refresh(page)
  expect(s.device).toBe('ens33')
  await expect(select).toHaveValue('ens33')
  await expect(page.locator('.netTitle')).toContainText('接收 —')
  await expect(page.getByRole('status')).toContainText('未发现网卡 ens33')
  await capture(page,'missing')
  s.placeholder=true
  await refresh(page)
  await expect(select).toHaveValue('ens33')
  await expect(select).toBeDisabled()
  await expect(page.getByRole('status')).toContainText('未发现网卡 ens33')
  s.placeholder=false
  s.missing=false
  await refresh(page)
  await expect(page.locator('.netTitle')).toContainText('接收 0.0 B/s')
  await expect(page.getByRole('status')).toHaveCount(0)
  s.missing=true;s.empty=true
  await refresh(page)
  await select.selectOption('eth1')
  await expect(select).toHaveValue('eth1')
  s.missing=false;s.empty=false
  await refresh(page)
  await expect(select).toHaveValue('eth1')
  expect(s.device).toBe('eth1')
})

test('failed range and network requests preserve the last complete view and retry recovers',async({page})=>{
  const s=await setup(page)
  s.cpu=88;s.failure=503
  await page.clock.setFixedTime(new Date(instant+5000))
  await refresh(page,'5 分钟')
  await expect(page.getByRole('alert')).toContainText('10:15:00')
  await expect(page.locator('.stat').first()).toContainText('24.0%')
  await expect(page.locator('.trendHead .secondary')).toHaveCount(2)
  await expect(page.getByText('15 分钟',{exact:true})).not.toHaveClass(/secondary/)
  await expect(page.locator('canvas')).toHaveCount(3)
  await expect(page.locator('.hostBar')).toContainText('陈旧')
  await capture(page,'failure')
  s.failure=-1
  await page.getByLabel('选择网卡').selectOption('eth1')
  await expect(page.getByRole('alert')).toContainText('连接中断')
  await expect(page.getByLabel('选择网卡')).toHaveValue('ens33')
  await expect(page.getByRole('alert')).toContainText('10:15:00')
  s.failure=0
  await refresh(page,'重试')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.locator('.stat').first()).toContainText('88.0%')
  await expect(page.locator('.hostBar')).toContainText('最新')
  await capture(page,'recovered')
})

test('age independent of refresh, desktop and mobile',async({page})=>{
  const s=await setup(page)
  await page.clock.setFixedTime(new Date(instant+39000))
  await refresh(page)
  await expect(page.locator('.hostBar')).toContainText('最新')
  await page.clock.setFixedTime(new Date(instant+40000))
  await expect(page.getByRole('status')).toContainText('数据已陈旧')
  s.stale=true
  await refresh(page)
  await expect(page.getByRole('status')).toContainText('45 秒')
  await capture(page,'stale')
  await page.setViewportSize({width:390,height:844})
  await capture(page,'mobile')
})

test('a stalled history request times out without discarding the view',async({page})=>{
  const s=await setup(page)
  s.slow=true
  await page.getByRole('button',{name:'刷新'}).click()
  await expect(page.getByRole('alert')).toContainText('刷新失败',{timeout:11000})
  await expect(page.locator('.stat').first()).toContainText('24.0%')
  s.slow=false
  await refresh(page,'重试')
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('host changes discard pending results and access errors clear restricted data',async({page})=>{
  const s=await setup(page)
  s.slow=true
  await page.getByLabel('选择网卡').selectOption('eth1')
  await expect.poll(()=>s.device).toBe('eth1')
  s.slow=false;s.failure=503
  await page.getByLabel('切换主机').selectOption('b')
  await expect(page.getByRole('alert')).toContainText('读取失败')
  await expect(page.locator('.stat')).toHaveCount(0)
  await expect(page.getByRole('alert')).not.toContainText('上次成功')
  for(const code of [403,404,401]){
    s.failure=0
    await refresh(page,'重试')
    await expect(page.locator('.hostBar')).toContainText('演示主机 B')
    s.failure=code
    await page.getByRole('button',{name:'刷新'}).click()
    await expect(page.locator('.hostBar')).toHaveCount(0)
    await expect(page.locator('canvas')).toHaveCount(0)
  }
  await expect(page.getByLabel('账号')).toBeVisible()
})
