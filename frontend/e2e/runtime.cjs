// 仅回环临时服务，证书公钥限定为项目测试证书。
const {chromium,expect}=require('@playwright/test')
const fs=require('node:fs')
const {X509Certificate,createHash}=require('node:crypto')
const {url,login,password,host}=JSON.parse(fs.readFileSync(0,'utf8'))
const cert=new X509Certificate(fs.readFileSync('../.local/tls/server.pem'))
const pin=createHash('sha256').update(cert.publicKey.export({type:'spki',format:'der'})).digest('base64')
async function run(){
  if(!/^https:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error('loopback only')
  const browser=await chromium.launch({headless:true,channel:'msedge',args:['--ignore-certificate-errors-spki-list='+pin]})
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1050},timezoneId:'Asia/Shanghai'})
    const panel=page.locator('.runtime')
    const button=name=>page.getByRole('button',{name,exact:true})
    page.setDefaultTimeout(9000)
    await page.goto(url+'/#/hosts/'+host)
    await page.getByLabel('账号').fill(login)
    await page.getByLabel('密码').fill(password)
    await button('登录').click()
    await button('查询进程').click()
    await expect(panel.locator('.instance')).toContainText('smartops-lab',{timeout:15000})
    const item=panel.locator('.instance').first()
    const pid=(await item.innerText()).match(/smartops-lab\s*·\s*(\d+)/)[1]
    await panel.getByLabel('名称或 PID').fill('no-match')
    await expect(panel).toContainText('没有符合条件')
    await panel.getByLabel('名称或 PID').fill(pid)
    await panel.getByLabel('排行指标').selectOption('rss')
    await panel.getByLabel('排行范围').selectOption('5')
    await expect(item).toContainText('MiB')
    async function capture(label){
      for(const width of [1440,390]){
        await page.setViewportSize({width,height:1100})
        await expect(panel).toBeVisible()
        if(await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1||el.getBoundingClientRect().right>innerWidth+1))throw Error('overflow')
        if(process.env.SMARTOPS_KEEP_PREVIEWS!=='1')await panel.screenshot({path:'../output/previews/runtime/'+label+'-'+width+'.png'})
      }
    }
    await capture('processes')
    await button('查询服务').click()
    await expect(panel).toContainText('active / running',{timeout:14000})
    await expect(panel).toContainText('未安装')
    await button('查看诊断').click()
    await expect(panel).toContainText('最近执行结果')
    await capture('services')
    await expect(panel.locator('.instance')).toHaveCount(0)
    process.stdout.write(pid)
  }finally{await browser.close()}
}
run().catch(e=>{console.error(e.name,e.message.slice(0,190));process.exitCode=1})
