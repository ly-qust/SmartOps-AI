import { createHash, X509Certificate } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { test, expect, type Page } from '@playwright/test'
import type { Point } from '../src/api'

const local = process.env.SMARTOPS_LAB_DIR || '../.local/'
const leaf = new X509Certificate(readFileSync('../.local/tls/server.pem'))
const pin = createHash('sha256')
  .update(leaf.publicKey.export({type:'spki',format:'der'})).digest('base64')
test.use({channel:'msedge',launchOptions:{args:['--ignore-certificate-errors-spki-list='+pin]}})
async function login(page: Page) {
  const url=process.env.SMARTOPS_TEST_URL
  test.skip(!url, 'Run the private live_lab with an enrolled host')
  if(!url || !/^https:\/\/127\.0\.0\.1:\d+$/.test(url)) throw new Error('loopback only')
  const credentials=JSON.parse(readFileSync(local+'db/lab-admin.json','utf8'))
  await page.setViewportSize({width:1440,height:1120})
  await page.goto(url)
  await page.getByLabel('账号').fill(credentials.login)
  await page.getByLabel('密码').fill(credentials.password)
  await page.getByRole('button',{name:'登录'}).click()
}

test('real login, dashboard, host details, persistent history and logout', async ({page})=>{
  test.skip(!!process.env.SMARTOPS_VM_PHASE, 'Use the selected VM test for a multi-host lab')
  await login(page)
  await expect(page.locator('.stat')).toHaveCount(4)
  await expect(page.locator('canvas')).toHaveCount(3)
  await page.waitForTimeout(600)
  await page.screenshot({path:local+'m13-dashboard.png',fullPage:true})
  await page.getByRole('link',{name:'主机管理'}).click()
  await page.locator('.hostList a').first().click()
  await expect(page.getByRole('heading',{name:'主机详情'})).toBeVisible()
  await page.getByRole('link',{name:'实时监控'}).click()
  await page.getByRole('button',{name:'60 分钟'}).click()
  await expect(page.getByRole('button',{name:'刷新'})).toBeEnabled()
  const after=page.waitForResponse(r=>r.url().includes('/metrics?')&&r.ok())
  await page.reload()
  const body=await (await after).json()
  expect(body.items.length).toBeGreaterThan(0)
  if(process.env.SMARTOPS_EXPECT_BATCH){
    expect(body.items.map((p:Point)=>p.batch_id)).toEqual([process.env.SMARTOPS_EXPECT_BATCH])
    await expect(page.locator('.stat strong').first()).toHaveText('21.5%')
  }
  await expect(page.locator('canvas')).toHaveCount(3)
  await page.setViewportSize({width:390,height:850})
  await page.waitForTimeout(600)
  expect(await page.evaluate(()=>document.body.scrollWidth)).toBeLessThanOrEqual(390)
  await page.screenshot({path:local+'m13-mobile.png',fullPage:true})
  await page.getByRole('button',{name:'退出登录'}).click()
  await expect(page.getByLabel('账号')).toBeVisible()
})

test('independent VM via Vite, host switch, history, freshness and logout', async ({ page }) => {
  const phase = process.env.SMARTOPS_VM_PHASE
  test.skip(!phase, 'Requires an authorized VM run')
  if (phase !== 'online' && phase !== 'offline') throw new Error('Unknown VM phase')
  test.setTimeout(75_000)
  await login(page)
  const hosts = page.getByLabel('切换主机')
  await hosts.selectOption({ label: 'Ubuntu-VM' })
  const id = await hosts.inputValue()
  await expect(page.locator('.hostBar h3')).toContainText('Ubuntu-VM')
  await expect(page.locator('.hostBar')).toContainText('VM · Linux')
  await expect(page.locator('.hostBar')).toContainText(phase === 'online' ? '在线' : '离线')
  await expect(page.locator('.hostBar')).toContainText(phase === 'online' ? '最新' : '陈旧')
  const history = () => page.waitForResponse(r => r.ok() &&
    r.url().includes('/hosts/' + id + '/metrics?'))
  const read = history()
  const current = page.waitForResponse(r => r.ok() &&
    r.url().endsWith('/hosts/' + id + '/metrics/latest'))
  await page.reload()
  const items: Point[] = (await (await read).json()).items
  const currentPoint: Point = await (await current).json()
  expect(items.length).toBeGreaterThanOrEqual(2)
  expect(new Set(items.map(p => p.batch_id)).size).toBe(items.length)
  expect(items.some(p => p.batch_id === currentPoint.batch_id)).toBeTruthy()
  const latest = items.at(-1)!
  expect(latest.freshness).toBe(phase === 'online' ? 'fresh' : 'stale')
  expect(latest.devices.some(d => d.kind === 'filesystem' && d.device_key === '/')).toBeTruthy()
  await expect(page.locator('.hostBar h3')).toContainText('Ubuntu-VM')
  await expect(page.locator('canvas')).toHaveCount(3)
  await expect(page.getByLabel('选择网卡')).toHaveValue('ens33')
  const disk = currentPoint.devices.find(d => d.kind === 'filesystem' && d.device_key === '/')
  const readings = [currentPoint.metrics.cpu_pct, currentPoint.metrics.mem_pct, disk?.metrics.fs_pct]
  for (const [index, value] of readings.entries()) {
    expect(typeof value).toBe('number')
    await expect(page.locator('.stat strong').nth(index)).toHaveText(value!.toFixed(1) + '%')
  }
  if (phase === 'online') {
    // Sampling and polling are independent, so allow a second refresh at the boundary.
    let updated = false
    for (let i = 0; i < 2 && !updated; i++) {
      const points: Point[] = (await (await history()).json()).items
      expect(points.some(p => p.batch_id === latest.batch_id)).toBeTruthy()
      updated = points.at(-1)!.sampled_at > latest.sampled_at
    }
    expect(updated).toBeTruthy()
    await expect(page.locator('.hostBar')).toContainText('最新')
  } else {
    await expect(page.getByText('数据已陈旧', {exact:false})).toBeVisible()
  }
  await expect(page.getByRole('button',{name:'刷新'})).toBeEnabled()
  await page.screenshot({path:local+'m13-vm-'+phase+'.png', fullPage:true})
  await page.setViewportSize({width:390,height:850})
  await expect.poll(() => page.evaluate(() => document.body.scrollWidth)).toBeLessThanOrEqual(390)
  await page.waitForTimeout(400)
  await page.screenshot({path:local+'m13-vm-'+phase+'-mobile.png', fullPage:true})
  await page.getByRole('button',{name:'退出登录'}).click()
  await expect(page.getByLabel('账号')).toBeVisible()
})
