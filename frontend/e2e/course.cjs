// 仅隔离课程页。向父进程发固定序号，不回传页面内容、语音、会话或主机信息。
const {expect}=require('@playwright/test')
module.exports=async function courseCheck({page,url,aid,button,read,course,smoke,pcm}){
  const input=page.getByLabel('运维问题')
  const result=page.locator('.commands article').first()
  const send=button('确认发送')
  const line=async text=>page.evaluate(value=>{
    const box=document.querySelector('#course-progress')
    box.append(document.createTextNode(value))
    box.scrollTop=box.scrollHeight
  },text)
  await page.evaluate(title=>{
    const panel=document.createElement('section')
    panel.id='course-progress'
    panel.style.cssText='position:fixed;bottom:8px;right:12px;z-index:900;width:min(430px,88vw);max-height:25vh;overflow:auto;background:#13233c;color:#fff;white-space:pre-wrap;padding:14px;border-radius:10px;font:14px/1.6 system-ui;box-shadow:0 5px 20px #0002'
    const hide=document.createElement('button')
    hide.textContent='收起 / 展开'
    hide.style.cssText='position:fixed;right:14px;top:5px;z-index:901'
    hide.onclick=()=>{panel.hidden=!panel.hidden}
    panel.textContent=title+' · 自动验证中，请勿操作\n'
    document.body.append(panel,hide)
  },course)
  async function step(n){
    process.stdout.write(n+'\n')
    while(true){
      const msg=await read()
      if(msg.ready===n){
        if(msg.names.length)await line(n+' · '+msg.names.join('、')+'\n')
        return
      }
      if(n!==7||typeof msg.delta!=='string')throw Error()
      await line(msg.delta)
    }
  }
  for(const [n,text,cmd,tool] of [
    [1,'查看磁盘使用情况','df -h','get_disk_usage'],
    [2,'查看内存使用情况','free -h','get_memory_usage'],
    [3,'还有多少可用内存？'],
    [4,'查看网络监听端口','ss -tuln','list_listening_ports'],
    [5,'查看系统运行时间','uptime','get_uptime']
  ]){
    await step(n)
    await input.fill(text)
    await send.click()
    await expect(result.locator('h2')).toHaveText(text)
    if(n===3){
      await expect(result).toContainText('可用内存为')
      await line('本地复核 · 已按权限回查内存结果\n')
    }else{
      await expect(result).toContainText('退出码 0',{timeout:60000})
      await expect(result).toContainText('/usr/bin/'+cmd)
      await line(n+' · '+tool+' → '+cmd+' · 本机退出码 0\n')
    }
  }
  await page.goto(url+'/#/alerts/'+aid+'/evidence')
  await expect(button('开始诊断')).toBeVisible()
  await step(6)
  await button('开始诊断').click()
  await expect(page.locator('.assistant article')).toContainText('HTTP 503')
  await button('预览脱敏片段').click()
  await button('拒绝使用日志').click()
  await expect(page.locator('.assistant')).toContainText('已拒绝')
  await button('CPU 和内存呢').click()
  await button('开始诊断').click()
  await expect(page.locator('.assistant article')).toContainText('资源核对')
  await line('本地诊断 · 实际回环 503、指标核对，未授权日志外发\n7 · '+(smoke?'模拟':'千问')+'流式回答（虚构证据，待复核）\n')
  await step(7)
  await line('\n流式协议完成 · 本地页面报告与上述回答来源不同\n')
  {
    await page.goto(url+'/#/assistant')
    await expect(button('Windows 离线输入')).toBeVisible()
    await step(8)
    await page.evaluate(()=>{
      const panel=document.querySelector('#course-progress')
      panel.firstChild.data='前七项返回完成 · 请核对流式回答\\n'
      document.querySelector('#course-hint').textContent='现在请点击 Windows 离线输入，说“列出所有进程”。核对识别文字后 60 秒内点确认发送。只向千问发送固定合成题。'
    })
    await line('8 · 轮到你了，请用 Windows 离线输入说“列出所有进程”，核对后点确认发送。\\n')
    // 真实模式不填词、不申请麦克风、不自动点击。仅等待本人完成同源识别和提交。
    if(smoke){
      if(!course.startsWith('模拟模型'))throw Error()
      await require('./fixture-mic.cjs')(page,pcm)
      await send.click()
    }
    await expect(result).toContainText(/退出码|已停止派发|未成功|等待超时|任务已结束|拒绝|请求失败|aborted|timed out/,{timeout:smoke?30000:20*60*1000})
    await expect(result).toContainText('退出码 0',{timeout:1500})
    await expect(result).toContainText('/usr/bin/ps -ef')
    await line('8 · list_processes → ps -ef · 本机退出码 0\n验证结束，复核报告后关闭体验页。')
  }
  process.stdout.write('complete\n')
  if(!smoke)await page.waitForEvent('close',{timeout:0})
}
