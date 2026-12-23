const fail=require('./safe.cjs')
const {chromium,expect}=require('@playwright/test')
const fs=require('node:fs')
const {X509Certificate,createHash}=require('node:crypto')
const {url,login,password,host,mode,pcm,free_pcm}=JSON.parse(fs.readFileSync(0,'utf8'))
const cert=new X509Certificate(fs.readFileSync('../.local/tls/server.pem'))
const pin=createHash('sha256').update(cert.publicKey.export({type:'spki',format:'der'})).digest('base64')
async function run(){
  if(!/^https:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error('loopback only')
  const browser=await chromium.launch({channel:'msedge',args:['--ignore-certificate-errors-spki-list='+pin]})
  try{
    const page=await browser.newPage({viewport:{width:1360,height:900}})
    page.setDefaultTimeout(8000)
    await page.route('**/*',r=>new URL(r.request().url()).origin===url?r.continue():r.abort())
    await page.goto(url+'/#/assistant')
    await page.getByLabel('账号').fill(login)
    await page.getByLabel('密码').fill(password)
    await page.getByRole('button',{name:'登录',exact:true}).click()
    await expect(page.locator('.commands select')).toHaveValue(host)
    if(mode==='product'){
      const button=name=>page.getByRole('button',{name,exact:true})
      const input=page.getByLabel('运维问题')
      await expect(page.locator('.commands')).toContainText('模拟模型')
      for(const [question,cmd] of [['这台机器开机多久了？','uptime'],['硬盘快满了没有','df -h'],
        ['帮忙查查剩余内存','free -h'],['有哪些服务端口在监听','ss -tuln'],['','ps -ef'],['听写','free -h']]){
        if(question==='听写'){
          await require('./fixture-mic.cjs')(page,free_pcm,true)
          await input.fill('可以帮忙看看这台机器还有多少内存吗')
        }else if(question)await input.fill(question)
        else await require('./fixture-mic.cjs')(page,pcm)
        const count=await page.locator('.commands article').count()
        await button('请模型理解').click()
        if(question==='听写'){
          await expect(button('同意本次发送')).toBeDisabled()
          await page.getByLabel('我已核对并允许本次发送以上听写文字').check()
        }
        await button('同意本次发送').click()
        await expect(page.locator('.proposal code')).toHaveText('/usr/bin/'+cmd)
        await expect(page.locator('.commands article')).toHaveCount(count)
        await button('确认执行').click()
        const article=page.locator('.commands article').first()
        await expect(article).toContainText('/usr/bin/'+cmd,{timeout:20000})
        await expect(article).toContainText('退出码 0')
        console.log(cmd==='ps -ef'?'Edge fixture WSL /usr/bin/ps -ef exit=0 rows=':'WSL '+cmd+' exit=0 rows=',await article.locator('tbody tr').count())
      }
      return
    }
    await expect(page.locator('.commands')).toContainText({qwen:'千问',fixture:'模拟模型',local:'本地规则'}[mode])
    if(mode==='local'){
      console.log('Chinese offline speech',await page.evaluate(async()=>{
        const SR=window.SpeechRecognition??window.webkitSpeechRecognition
        if(!SR?.available||!('processLocally' in SR.prototype))return 'unsupported'
        return SR.available({langs:['zh-CN'],processLocally:true}).catch(()=>'unavailable')
      }))
      await page.evaluate(()=>{
        class Delayed {
          get processLocally(){return true}
          static available(){return new Promise(resolve=>{window.releaseSpeech=resolve})}
          start(){window.startedSpeech=true}
        }
        window.SpeechRecognition=Delayed
      })
      await page.getByRole('button',{name:'中文语音'}).click()
      await page.getByRole('button',{name:'取消识别'}).click()
      await page.evaluate(()=>window.releaseSpeech('available'))
      expect(await page.evaluate(()=>!!window.startedSpeech)).toBe(false)
      await page.getByLabel('运维问题').fill('列出所有进程 | cat')
      await page.getByRole('button',{name:'确认发送'}).click()
      await expect(page.locator('.commands article')).toContainText('拒绝')
      await page.evaluate(()=>{
        navigator.mediaDevices.getUserMedia=async()=>{throw new DOMException('denied','NotAllowedError')}
      })
      await page.getByLabel('运维问题').fill('查看内存')
      await page.getByRole('button',{name:'Windows 离线输入'}).click()
      await expect(page.getByLabel('运维问题')).toHaveValue('')
      await expect(page.locator('.commands form')).toContainText('麦克风权限被拒绝')
      await require('./fixture-mic.cjs')(page,free_pcm,true)
      await require('./fixture-mic.cjs')(page,pcm)
      console.log('Synthetic zh-CN Windows offline recognition OK, no automatic submission')
    }else await page.getByLabel('运维问题').fill('列出所有进程')
    await page.getByRole('button',{name:'确认发送'}).click()
    const result=page.locator('.commands article').first()
    await expect(result).toContainText('退出码 0',{timeout:55000})
    await expect(result).toContainText('/usr/bin/ps -ef')
    console.log('Edge',mode,'WSL /usr/bin/ps -ef exit=0 rows=',await result.locator('tbody tr').count())
    await expect(result).toContainText(await page.evaluate(()=>Intl.DateTimeFormat().resolvedOptions().timeZone))
    for(const width of [1360,390]){
      await page.setViewportSize({width,height:900})
      if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw Error('horizontal overflow')
      if(process.env.SMARTOPS_KEEP_PREVIEWS==='1'&&mode==='local'){
        fs.mkdirSync('../output/previews/commands',{recursive:true})
        await page.screenshot({path:'../output/previews/commands/'+'ux-'+width+'.png',
          maskColor:'#dae5f1',mask:[page.locator('.commands select'),page.locator('.hostName'),page.locator('tbody'),page.locator('.avatar')]})
      }
    }
    if(mode==='local'){
      await page.getByLabel('运维问题').fill('有多少个进程？')
      await page.getByRole('button',{name:'确认发送'}).click()
      await expect(result).toContainText('上一轮返回')
      for(const [q,cmd,follow,answer] of [
        ['查看磁盘使用情况','df -h','最高使用率是多少？','最高使用率为'],
        ['内存呢？','free -h','还有多少可用内存？','可用内存为'],
        ['查看网络监听端口','ss -tuln','有多少个端口？','端口组合'],
        ['查看系统运行时间','uptime'],['再查一次','uptime']
      ]){
        await page.getByLabel('运维问题').fill(q)
        await page.getByRole('button',{name:'确认发送'}).click()
        await expect(result.locator('h2')).toHaveText(q)
        await expect(result).toContainText('退出码 0',{timeout:15000})
        await expect(result).toContainText('/usr/bin/'+cmd)
        console.log('WSL',cmd,'exit=0 rows=',await result.locator('tbody tr').count())
        if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw Error('horizontal overflow')
        if(follow){
          await page.getByLabel('运维问题').fill(follow)
          await page.getByRole('button',{name:'确认发送'}).click()
          await expect(result).toContainText(answer)
        }
      }
      for(const width of [1360,390]){
        await page.setViewportSize({width,height:720})
        await expect(page.locator('.console aside')).toHaveCount(1)
        const positions=await page.evaluate(()=>{
          const menu=document.querySelector('.console aside')
          // 新消息在底部，逆向列表滚向历史时 scrollTop 为负值。
          const messages=document.querySelector('.commands .messages')
          const input=document.querySelector('.commands .composer')
          const top=menu.getBoundingClientRect().top
          const composer=input.getBoundingClientRect().top
          messages.scrollTop=-messages.scrollHeight
          return [top,menu.getBoundingClientRect().top,messages.scrollTop,composer,
            input.getBoundingClientRect().top,input.getBoundingClientRect().bottom<=innerHeight]
        })
        expect(positions[0]).toBe(positions[1])
        expect(positions[2]).toBeLessThan(0)
        expect(positions[3]).toBe(positions[4])
        expect(positions[5]).toBe(true)
      }
      await page.goto(url+'/#/hosts/'+host)
      await page.getByRole('button',{name:'主机助手',exact:true}).click()
      const locked=page.locator('.commands select')
      await expect(locked).toHaveValue(host)
      await expect(locked).toBeDisabled()
      await expect(page.locator('.commands article')).toHaveCount(0)
      console.log('Host assistant scope and reset OK')
    }
  }finally{await browser.close()}
}
run().catch(fail)
