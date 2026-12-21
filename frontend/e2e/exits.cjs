// 仅回环临时服务，证书公钥限定为项目测试证书。
const {chromium,expect}=require('@playwright/test')
const fs=require('node:fs')
const {X509Certificate,createHash}=require('node:crypto')
const {url,login,password,host,cid,at}=JSON.parse(fs.readFileSync(0,'utf8'))
const cert=new X509Certificate(fs.readFileSync('../.local/tls/server.pem'))
const pin=createHash('sha256').update(cert.publicKey.export({type:'spki',format:'der'})).digest('base64')
async function run(){
  if(!/^https:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error('loopback only')
  const browser=await chromium.launch({headless:true,channel:'msedge',args:['--ignore-certificate-errors-spki-list='+pin]})
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1050},timezoneId:'Asia/Shanghai'})
    const panel=page.locator('.exits')
    const button=name=>page.getByRole('button',{name,exact:true})
    page.setDefaultTimeout(9000)
    await page.goto(url+'/#/hosts/'+host)
    await page.getByLabel('账号').fill(login)
    await page.getByLabel('密码').fill(password)
    await button('登录').click()
    await expect(panel.locator('article')).toHaveCount(1)
    await expect(panel).toContainText('警告 · 异常退出')
    await expect(panel).toContainText('退出码 2')
    await panel.getByLabel('退出分类').selectOption('planned')
    await expect(panel.locator('article')).toHaveCount(0)
    await panel.getByLabel('退出分类').selectOption('unexpected')
    await button('查看退出事件').click()
    await expect(panel).toContainText(cid)
    await expect(panel).toContainText('启动')
    await expect(button('查看退出时段日志')).toBeVisible()
    async function capture(label){
      for(const width of [1440,390]){
        await page.setViewportSize({width,height:1100})
        await expect(panel).toBeVisible()
        if(await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1||el.getBoundingClientRect().right>innerWidth+1))throw Error('overflow')
        await panel.screenshot({maskColor:"#cbd5e1",mask:[panel.locator('code')],path:'../output/previews/exits/'+label+'-'+width+'.png'})
      }
    }


    await capture('alert')
    const sent=page.waitForRequest(r=>r.method()==='POST'&&r.url().endsWith('/hosts/'+host+'/logs'))
    await button('查看退出时段日志').click()
    const query=(await sent).postDataJSON()
    if(query.source!=='lab'||Date.parse(query.start)>Date.parse(at)||Date.parse(at)>=Date.parse(query.stop))throw Error('window')
    const logs=page.locator('.logCenter')
    await expect(logs).toContainText(cid)
    await expect(logs).toContainText('Exit lab: missing input')
  }finally{await browser.close()}
}
run().catch(e=>{console.error(e.name,e.message.slice(0,190));process.exitCode=1})
