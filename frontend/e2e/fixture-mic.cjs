// 仅用于明确选择的隔离模拟。覆盖 getUserMedia，不打开真实麦克风。
const {expect}=require('@playwright/test')
module.exports=async function fixtureMic(page,pcm,free=false){
      if(!pcm)throw Error()
      await page.evaluate(data=>{
        navigator.mediaDevices.getUserMedia=async()=>{
          const ctx=new AudioContext()
          await ctx.resume()
          const bytes=Uint8Array.from(atob(data),v=>v.charCodeAt(0))
          const samples=new Int16Array(bytes.buffer)
          const source=ctx.createBufferSource()
          source.buffer=ctx.createBuffer(1,samples.length,16000)
          source.buffer.copyToChannel(Float32Array.from(samples,x=>x/32768),0)
          const dest=ctx.createMediaStreamDestination()
          source.connect(dest)
          source.start(ctx.currentTime+1.25)
          return dest.stream
        }
      },pcm)
      let created=0
      page.on('request',req=>{if(req.method()==='POST'&&req.url().endsWith('/commands'))created++})
      if(free){
        await page.getByLabel('运维问题').fill('听写测试')
        await page.getByRole('button',{name:'自由听写'}).click()
        await expect(page.getByLabel('运维问题')).toHaveValue(/^听写测试.+/,{timeout:22000})
        expect(created).toBe(0)
        console.log('Free dictation appended, no command submitted')
        return
      }
      await page.getByRole('button',{name:'Windows 离线输入'}).click()
      await expect(page.getByLabel('运维问题')).toHaveValue('列出所有进程',{timeout:14500})
      expect(created).toBe(0)
}
