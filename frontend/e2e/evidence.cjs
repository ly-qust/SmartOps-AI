const fail=require('./safe.cjs')
// 只由隔离套件通过标准输入传入一次性会话资料。
const {chromium,expect}=require('@playwright/test')
const fs=require('node:fs')
const {X509Certificate,createHash}=require('node:crypto')
const {url,login,password,host,other,memory}=JSON.parse(fs.readFileSync(0,'utf8'))
const cert=new X509Certificate(fs.readFileSync('../.local/tls/server.pem'))
const pin=createHash('sha256').update(cert.publicKey.export({type:'spki',format:'der'})).digest('base64')

async function run(){
  if(!/^https:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error('loopback only')
  const browser=await chromium.launch({channel:'msedge',args:['--ignore-certificate-errors-spki-list='+pin]})
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1000},timezoneId:'Asia/Shanghai'})
    const button=name=>page.getByRole('button',{name,exact:true})
    const requests=[],errors=[]
    page.on('pageerror',e=>errors.push(e.name))
    page.on('request',r=>{if(r.url().includes('/evidence?'))requests.push(r.url())})
    page.setDefaultTimeout(7000)
    await page.goto(url)
    await page.getByLabel('账号').fill(login)
    await page.getByLabel('密码').fill(password)
    await button('登录').click()
    await page.getByRole('link',{name:'告警中心'}).click()
    await page.getByText('本地诊断 · 联查证据 →').click()
    const panel=page.locator('.diagnostic'),select=page.getByLabel('诊断主机')
    if(!other){
      await expect(panel).toContainText('触发前最近采样')
      await expect(panel).toContainText('CPU 0.00%')
      await expect(panel).toContainText('读取时已过期')
      await expect(panel).toContainText('不确定候选关联')
      await expect(panel).not.toContainText('上游 503')
      await expect(select).toHaveCount(0)
      expect(requests).toHaveLength(1)
      expect(new URL(requests[0]).searchParams.get('host_id')).toBe(host)
      expect(errors).toEqual([])
      return
    }
    await expect(select).toBeVisible()
    expect(requests).toHaveLength(0)
    await select.selectOption(host)
    await expect(panel).toContainText('唯一匹配')
    await expect(panel).toContainText('模型未启用')
    await expect(panel).toContainText('503')
    await expect(panel).toContainText(memory.toFixed(2)+'%')
    await expect(panel).toContainText('CPU 预热')
    await expect(panel).toContainText('无法判断当时负载')
    for(const width of [1440,390]){
      await page.setViewportSize({width,height:width===390?844:1000})
      await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
      if(process.env.SMARTOPS_KEEP_PREVIEWS==='1'){
        fs.mkdirSync('../output/previews/evidence',{recursive:true})
        await panel.screenshot({path:'../output/previews/evidence/local-'+width+'.png'})
      }
    }
    for(const [name,expected] of [['回查告警','首次异常'],['检查 #1','最终尝试'],['回查日志','唯一匹配'],
                                  ['回查采样','采样批次'],['回查范围','未查询应用日志']]){
      await button(name).first().click()
      const dialog=page.getByRole('dialog')
      await expect(dialog).toContainText(expected)
      if(name==='回查日志')await expect(dialog).toContainText('核对访问日志')
      await dialog.getByText('关闭',{exact:true}).click()
    }
    expect(requests.filter(r=>r.includes('ref='))).toHaveLength(5)
    await select.selectOption(other)
    await expect(panel).toContainText('窗内无采样')
    await expect(panel).toContainText('无可用的授权入口来源')
    await expect(panel).not.toContainText('唯一匹配')
    await select.selectOption(host)
    await expect(panel).toContainText('唯一匹配')
    await page.route('**/evidence?*ref=*',r=>r.fulfill({status:404,body:'{}'}),{times:1})
    await button('回查日志').click()
    await expect(panel).toContainText('证据不可用')
    await expect(panel).not.toContainText('唯一匹配')
    await button('重试').click()
    await expect(select).toBeVisible()
    expect(errors).toEqual([])
  }finally{await browser.close()}
}
run().catch(fail)
