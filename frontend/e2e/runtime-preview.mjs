// 验证独立组件。仅在内存打包，页面离线加载，不访问业务 API。
import {build} from 'vite'
import vue from '@vitejs/plugin-vue'
import {chromium,expect} from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const data=JSON.parse(fs.readFileSync(0,'utf8'))
const input=path.resolve('runtime-preview.ts')
const bundle=await build({
  configFile:false,logLevel:'error',
  plugins:[vue(),{name:'runtime-preview',resolveId(id){if(id===input)return input},load(id){
    if(id===input)return "import {createApp} from 'vue';import View from './src/Runtime.vue';import './src/console.css';createApp(View,{load:async kind=>window.snapshot[kind]}).mount('#root')"
  }}],
  build:{write:false,cssCodeSplit:false,rollupOptions:{input,output:{format:'iife'}}}
})
const js=bundle.output.find(file=>file.type==='chunk').code
const css=bundle.output.find(file=>file.fileName.endsWith('.css')).source
const browser=await chromium.launch({headless:true,channel:'msedge'})
try{
  const page=await browser.newPage({timezoneId:'Asia/Shanghai',offline:true})
  await page.setContent('<html lang="zh"><body style="padding:16px"><div class="console"><div id="root"></div></div></body></html>')
  await page.evaluate(value=>{window.snapshot=value},data)
  await page.addStyleTag({content:css})
  await page.addScriptTag({content:js})
  const panel=page.locator('.runtime')
  const click=name=>page.getByRole('button',{name,exact:true}).click()
  page.setDefaultTimeout(4000)
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:950})
    await click('查询进程')
    await expect(panel.locator('.instance')).toHaveCount(1)
    await expect(panel).toContainText(String(data.processes.items[0].pid))
    await panel.getByLabel('名称或 PID').fill('none')
    await expect(panel).toContainText('没有符合条件')
    await panel.getByLabel('名称或 PID').fill('')
    if(await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1))throw Error('process overflow')
    await panel.screenshot({path:'../output/previews/runtime-component/processes-'+width+'.png'})
    await click('查询服务')
    await expect(panel).toContainText('未安装')
    await click('查看诊断')
    await expect(panel).toContainText('active / running')
    if(await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1))throw Error('service overflow')
    await panel.screenshot({path:'../output/previews/runtime-component/services-'+width+'.png'})
  }
}finally{await browser.close()}
