const fail=require('./safe.cjs')
const {chromium,expect}=require('@playwright/test')
const {createHash,X509Certificate}=require('node:crypto')
const fs=require('node:fs')
async function run(){
  const lines=require('node:readline').createInterface({input:process.stdin,crlfDelay:Infinity})[Symbol.asyncIterator]()
  const read=async()=>JSON.parse((await lines.next()).value)
  const {url,login,password,host,aid,smoke,course,pcm,product}=await read()
  if(!/^https:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error()
  const cert=new X509Certificate(fs.readFileSync('../.local/tls/server.pem'))
  const pin=createHash('sha256').update(cert.publicKey.export({type:'spki',format:'der'})).digest('base64')
  const browser=await chromium.launch({channel:'msedge',headless:smoke,args:['--ignore-certificate-errors-spki-list='+pin]})
  try{
    const ctx=await browser.newContext({serviceWorkers:'block'})
    await ctx.route('**/*',r=>new URL(r.request().url()).origin===url?r.continue():r.abort())
    const page=await ctx.newPage()
    page.setDefaultTimeout(8000)
    await page.goto(url+'/#/assistant')
    await page.getByLabel('账号').fill(login)
    await page.getByLabel('密码').fill(password)
    const button=name=>page.getByRole('button',{name,exact:true})
    await button('登录').click()
    await expect(page.locator('.commands select')).toHaveValue(host)
    if(product){
      await expect(page.locator('.commands')).toContainText('千问')
      await page.waitForEvent('close',{timeout:0})
      return
    }
    if(course){
      await expect(page.locator('.commands')).toContainText(course)
      await require('./course.cjs')({page,url,aid,button,read,course,smoke,pcm})
      process.stdin.unref()
      return
    }
    await expect(page.locator('.commands')).toContainText('本地规则')
    if(!smoke){
      await page.waitForEvent('close',{timeout:0})
      return
    }
    await button('列出所有进程').click()
    await button('确认发送').click()
    await expect(page.locator('.commands article')).toContainText('退出码 0',{timeout:25000})
    await page.goto(url+'/#/alerts/'+aid+'/evidence')
    await button('开始诊断').click()
    await expect(page.locator('.assistant article')).toContainText('HTTP 503')
    await button('预览脱敏片段').click()
    await button('拒绝使用日志').click()
    await expect(page.locator('.assistant')).toContainText('已拒绝')
    await button('CPU 和内存呢').click()
    await button('开始诊断').click()
    await expect(page.locator('.assistant article')).toContainText('资源核对')
    await button('下一步呢').click()
    await button('开始诊断').click()
    await expect(page.locator('.assistant')).toContainText('会话记录 · 3 轮')
    await expect(page.locator('.assistant article')).toContainText('资源核对')
    await expect.poll(async()=>page.evaluate(async id=>{
      const res=await fetch('/api/v1/alerts?aid='+id)
      return !!(await res.json()).items[0].recovered_at
    },aid),{timeout:50000,intervals:[1500]}).toBe(true)
    await button('对比告警前后负载').click()
    await button('开始诊断').click()
    await expect(page.locator('.assistant article')).toContainText('触发后 ·')
    await expect(page.locator('.assistant article')).toContainText('触发前或同时 ·')
    await button('告警恢复了吗').click()
    await button('开始诊断').click()
    await expect(page.locator('.assistant article')).toContainText('已确认恢复于')
    await expect(page.locator('.assistant article')).toContainText('申请 1 次')
  }finally{await browser.close()}
}
run().catch(fail)
