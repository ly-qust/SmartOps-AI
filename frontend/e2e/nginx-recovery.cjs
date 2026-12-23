const fail=require('./safe.cjs')
// 仅供 isolated_nginx.py 调用。凭证通过匿名管道传入，不写入浏览器追踪。
const {chromium, expect} = require('@playwright/test')
const {readFileSync, writeFileSync, unlinkSync} = require('node:fs')
const {createHash, X509Certificate} = require('node:crypto')
const {login,password,url,marker} = JSON.parse(readFileSync(0,'utf8'))
const leaf = new X509Certificate(readFileSync('../.local/tls/server.pem'))
const pin = createHash('sha256').update(leaf.publicKey.export({type:'spki',format:'der'})).digest('base64')

async function verify() {
  if (!/^https:\/\/127\.0\.0\.1:\d+$/.test(url)) throw Error('loopback only')
  const browser = await chromium.launch({channel:'msedge',args:['--ignore-certificate-errors-spki-list='+pin]})
  try {
    const page = await browser.newPage({viewport:{width:1440,height:1100},timezoneId:'Asia/Shanghai'})
    page.setDefaultTimeout(6000)
    const button = name => page.getByRole('button',{name,exact:true})
    const go = name => page.getByRole('link',{name,exact:true}).click()
    const shot = async name => {
      await page.waitForTimeout(350)
      await page.screenshot({path:'../output/previews/m2-recovery/'+name+'.png',fullPage:true})
    }
    const rows = page.locator('.scroll summary')
    const failures = rows.filter({hasText:'· 503'})
    async function waitForData(check) {
      await expect.poll(async()=>{
        if (await check()) return true
        if (await button('刷新').isVisible()) await button('刷新').click()
        return false
      },{timeout:105000,intervals:[700,1600,3200]}).toBe(true)
    }
    await page.goto(url)
    await page.getByLabel('账号').fill(login)
    await page.getByLabel('密码').fill(password)
    await button('登录').click()
    await go('网站监控')
    await waitForData(async()=>await rows.filter({hasText:'· 200'}).count()>0)
    writeFileSync(marker,'maintenance',{flag:'wx'})
    console.log('baseline 200, maintenance enabled')
    await waitForData(async()=>await failures.count()>=3)
    await failures.first().click()
    await expect(page.locator('details[open]')).toContainText('尝试 1')
    await shot('fault')
    await go('告警中心')
    const state = page.locator('.catalog')
    await waitForData(async()=>await page.getByText(/触发邮件.*渠道已接受/).isVisible())
    await expect(state).toContainText('故障持续 · 待确认')
    for (const [action,note] of [['确认','已接手入口故障'],['备注','隔离入口连续返回 503，保留检查记录'],['人工关闭','演练处理结束，等待独立检查确认恢复']]) {
      await page.getByLabel('处理说明').fill(note)
      await button(action).click()
      if (action==='人工关闭') await button('确认关闭').click()
      await expect(page.getByText(note,{exact:true})).toBeVisible()
    }
    await expect(failures).toHaveCount(3)
    await waitForData(async()=>await failures.count()>=4)
    await expect(state).toContainText('故障持续 · 人工已关闭')
    await shot('closed')
    unlinkSync(marker)
    console.log('closed while failing, proxy restored')
    await waitForData(async()=>await rows.first().innerText().then(s=>s.includes('· 200')))
    await expect(state).toContainText('故障持续')
    await waitForData(async()=>await page.getByText(/恢复邮件.*渠道已接受/).isVisible())
    await expect(state).toContainText('已恢复 · 人工已关闭')
    await shot('recovered')
    await page.getByLabel('时窗').selectOption('5')
    await button('前一窗').click()
    await expect(page.getByText('此时段没有检查记录')).toBeVisible()
    await button('恢复时段').click()
    await expect(failures.first()).toBeVisible()
    await button('触发时段').click()
    await expect(failures.first()).toBeVisible()
    await failures.first().click()
    await expect(page.locator('details[open]')).toContainText('最终')
    await shot('history')
    await page.getByRole('button',{name:'用户菜单'}).click()
    await button('退出登录').click()
    await expect(button('登录')).toBeVisible()
    await page.context().close()
  } finally {
    await browser.close()
  }
}
verify().catch(fail)
