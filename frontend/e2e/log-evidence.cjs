const fail=require('./safe.cjs')
// 独立 HTTPS 站点，凭证只走父进程管道。
const {chromium,expect}=require('@playwright/test')
const fs=require('node:fs')
const {X509Certificate,createHash}=require('node:crypto')
const {url,login,password}=JSON.parse(fs.readFileSync(0,'utf8'))
const cert=new X509Certificate(fs.readFileSync('../.local/tls/server.pem'))
const pin=createHash('sha256').update(cert.publicKey.export({type:'spki',format:'der'})).digest('base64')
async function run(){
  if(!/^https:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error('loopback only')
  const handsOn=process.env.SMARTOPS_HANDS_ON==='1'
  const browser=await chromium.launch({headless:!handsOn,channel:'msedge',args:['--ignore-certificate-errors-spki-list='+pin]})
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1350},timezoneId:'Asia/Shanghai'})
    const button=name=>page.getByRole('button',{name,exact:true})
    page.setDefaultTimeout(9000)
    await page.goto(url)
    await page.getByLabel('账号').fill(login)
    await page.getByLabel('密码').fill(password)
    await button('登录').click()
    await page.getByRole('link',{name:'告警中心'}).click()
    await expect(page.locator('.catalog')).toContainText('入口关联演练')
    if(handsOn){
      console.log('请手动展开检查并核对访问日志。关闭此标签页结束，最长 10 分钟。')
      await page.waitForEvent('close',{timeout:600000}).catch(err=>{
        if(err.name!=='TimeoutError')throw err
      })
      return
    }
    const rows=page.locator('.scroll details')
    await expect(rows).toHaveCount(3)
    for(const [i,label,name] of [[2,'最终尝试 · 唯一匹配','exact'],[1,'不确定候选关联','candidate'],[0,'上游 200','normal']]){
      const row=rows.nth(i)
      await row.locator('summary').click()
      await expect(row).toContainText(['事件 #1 · 恢复','事件 #1 · 事件期间','事件 #1 · 触发'][i])
      await row.getByRole('button',{name:'核对访问日志'}).click()
      await expect(row.locator('.evidence')).toContainText(label,{timeout:17000})
      if(i===2){
        await expect(row).toContainText('上游 503')
        await expect(row).toContainText('无响应，不推断状态')
      }
      if(i===1)await expect(row).toContainText('没有可确认的最终记录')
      await row.locator('.evidence').scrollIntoViewIfNeeded()
      await page.evaluate(()=>window.scrollTo(0,0))
      await page.screenshot({path:'../output/previews/log-evidence/'+name+'.png',fullPage:true})
      await row.locator('summary').click()
    }
    await page.reload()
    await expect(rows).toHaveCount(3)
    await rows.last().locator('summary').click()
    await expect(rows.last()).toContainText('已有唯一匹配记录')
    await rows.last().getByRole('link',{name:'事件 #1 · 触发'}).click()
    await expect(page).toHaveURL(/alerts\?aid=1/)
    await page.getByRole('button',{name:'用户菜单'}).click()
    await button('退出登录').click()
    await expect(button('登录')).toBeVisible()
    await page.context().close()
  }finally{await browser.close()}
}
run().catch(fail)
