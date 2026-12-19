import { createHash, X509Certificate } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { test, expect } from '@playwright/test'

// A dedicated, temporary browser accepts only the development server's public key.
// deploy/check_tls.py separately exercises trust chain, hostname and rejection.
const leaf = new X509Certificate(readFileSync('../.local/tls/server.pem'))
const pin = createHash('sha256')
  .update(leaf.publicKey.export({ type: 'spki', format: 'der' })).digest('base64')
test.use({
  channel: 'msedge',
  launchOptions: { args: ['--ignore-certificate-errors-spki-list=' + pin] },
})

for (const width of [1280, 390]) {
  test('live HTTPS checks and refresh at ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 860 })
    await page.goto((process.env.SMARTOPS_TEST_URL || 'https://127.0.0.1:15173') + '/#/status')
    await expect(page.getByRole('status')).toContainText('开发环境已就绪')
    await page.getByRole('button', { name: '重新检查' }).click()
    await expect(page.locator('tbody tr')).toHaveCount(2)
    expect(await page.evaluate(() => document.body.scrollWidth)).toBeLessThanOrEqual(width)
    await page.screenshot({ path: (process.env.SMARTOPS_LAB_DIR || '../.local/')+'health-' + width + '.png', fullPage: true })
  })
}
