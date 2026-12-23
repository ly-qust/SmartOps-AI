// 录音仅保存在浏览器内存。截去首尾静音后仍受五秒或十二秒、16 kHz 单声道限制。
export class CaptureError extends Error {}
export function prepare(samples:Float32Array,extended=false){
  let peak=0,start=-1,end=0,blocks=0
  const rms:number[]=[]
  for(let i=0;i<samples.length;i+=320){
    let sum=0
    for(let j=i;j<Math.min(samples.length,i+320);j++){
      peak=Math.max(peak,Math.abs(samples[j]))
      sum+=samples[j]**2
    }
    rms.push(Math.sqrt(sum/320))
  }
  // 持续底噪会让整个录音都被当成说话。仅在有清晰语音对比时上调分段阈值。
  const floor=[...rms].sort((a,b)=>a-b)[Math.floor(rms.length*.2)]??0
  const threshold=Math.max(.005,Math.max(...rms)>floor*3?floor*2:0)
  for(let i=0;i<samples.length;i+=320){
    if(rms[i/320]>threshold){
      if(start===-1)start=i
      end=i+320
      blocks++
    }
  }
  if(peak<.001)throw new CaptureError('录音静音，请检查输入设备或麦克风静音开关。')
  if(start<0||blocks<6)throw new CaptureError('有效声音太短或音量太低，请靠近麦克风重试。')
  const clip=samples.subarray(Math.max(0,start-3200),end+4800)
  const limit=extended?192000:80000
  if(clip.length>limit)throw new CaptureError(extended?'语音超过 12 秒，请分段听写。':'有效声音超过五秒，请减少背景噪声，说完即点击完成录音。')
  const gain=Math.min(6,.85/peak)
  // 快速按下完成时仍留出句尾静音，避免识别器在发音中途遇到 EOF。
  const tail=Math.max(0,end+4800-samples.length)
  const pcm=new DataView(new ArrayBuffer(Math.min(limit,clip.length+tail)*2))
  clip.forEach((x,i)=>pcm.setInt16(2*i,Math.round(x*gain*32767),true))
  let data=''
  for(const b of new Uint8Array(pcm.buffer))data+=String.fromCharCode(b)
  return {pcm:btoa(data),duration:(clip.length/16000).toFixed(1),peak:Math.round(peak*100)}
}

export async function capture(signal:AbortSignal,device:string,
  ready:(stop:()=>void)=>void,meter:(remaining:number,level:number)=>void,extended=false){
  if(location.protocol!=='https:'||location.hostname!=='127.0.0.1'||!isSecureContext)
    throw new CaptureError('请使用本机 HTTPS 入口。')
  const stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,
    autoGainControl:true,noiseSuppression:true,...(device?{deviceId:{exact:device}}:{})}})
  const close=()=>stream.getTracks().forEach(t=>t.stop())
  const chunks:Blob[]=[]
  let ctx:AudioContext|undefined
  try{
    signal.throwIfAborted()
    ctx=new AudioContext()
    if(ctx.state==='suspended')await ctx.resume()
    signal.throwIfAborted()
    const analyser=ctx.createAnalyser()
    ctx.createMediaStreamSource(stream).connect(analyser)
    const data=new Float32Array(analyser.fftSize)
    const recorder=new MediaRecorder(stream)
    await new Promise<void>((resolve,reject)=>{
      const finish=()=>{if(recorder.state==='recording')recorder.stop()}
      const abort=()=>{finish();reject(new CaptureError('已取消'))}
      const started=performance.now()
      const seconds=extended?12:7
      const timer=setTimeout(finish,seconds*1000)
      const progress=setInterval(()=>{
        analyser.getFloatTimeDomainData(data)
        const rms=Math.sqrt(data.reduce((a,x)=>a+x*x,0)/data.length)
        meter(Math.max(0,Math.ceil(seconds-(performance.now()-started)/1000)),Math.min(100,Math.round(rms*800)))
      },120)
      const cleanup=()=>{
        clearTimeout(timer);clearInterval(progress)
        signal.removeEventListener('abort',abort)
      }
      signal.addEventListener('abort',abort,{once:true})
      recorder.ondataavailable=e=>chunks.push(e.data)
      recorder.onerror=()=>{cleanup();reject(new CaptureError('录音失败，请检查设备是否断开。'))}
      recorder.onstop=()=>{cleanup();resolve()}
      try{recorder.start();ready(finish)}catch(e){cleanup();reject(e)}
    })
  }finally{close();await ctx?.close()}
  signal.throwIfAborted()
  const context=new OfflineAudioContext(1,1,16000)
  const raw=await new Blob(chunks).arrayBuffer()
  const buffer=await context.decodeAudioData(raw).catch(()=>{throw new CaptureError('无法解码浏览器录音，请检查音频格式。')})
  if(buffer.sampleRate!==16000||buffer.length<2400)throw new CaptureError('录音太短或采样率不符。')
  return prepare(buffer.getChannelData(0),extended)
}
