<script setup lang="ts">
import {onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {capture,CaptureError} from './localAudio'
import {Microphone,CopyDocument,Monitor,Plus,Clock,ArrowUp,Lock,Connection,Histogram,Cpu,Timer,Warning,Files,Right,QuestionFilled} from '@element-plus/icons-vue'
import {useSession,ApiError,type Host} from './api'

const prompts:Record<string,string>={
  '/usr/bin/ps -ef':'列出所有进程','/usr/bin/df -h':'查看磁盘使用情况',
  '/usr/bin/free -h':'查看内存使用情况','/usr/bin/ss -tuln':'查看网络监听端口','/usr/bin/uptime':'查看系统运行时间'
}
const icons=[Files,Histogram,Cpu,Connection,Timer]
const input=ref<HTMLInputElement>()
const historyMenu=ref<HTMLDetailsElement>()
const shortcuts=ref<HTMLDetailsElement>()
const messages=ref<HTMLElement>()
function closeMenus(event:MouseEvent){
  if(!(event.target instanceof Node))return
  for(const menu of [historyMenu.value,shortcuts.value]){
    if(menu && !menu.contains(event.target))menu.open=false
  }
}
function suggest(text:string){
  if(shortcuts.value)shortcuts.value.open=false
  dictated.value=false
  question.value=text
  input.value?.focus()
}
// 新消息置于最下方。仅在新增问答时定位，不打断阅读旧结果。
watch(()=>turns.value[0],()=>{if(messages.value)messages.value.scrollTop=0},{flush:'post'})
const capacity={total:'总量',used:'已用',available:'可用'}
const columns:Record<string,Record<string,string>>={
  '/usr/bin/ps -ef':{pid:'进程号 PID',ppid:'父进程号 PPID'},
  '/usr/bin/df -h':{root:'挂载点',...capacity,percent:'已用 %'},
  '/usr/bin/free -h':capacity,'/usr/bin/ss -tuln':{protocol:'协议',port:'端口'},
  '/usr/bin/uptime':{minutes:'运行分钟',load1:'1 分钟负载',load5:'5 分钟负载',load15:'15 分钟负载'}
}
type Result={read_id:string;state:string;status:string;host_id:string;command:string;started:string;ended:string;
  exit_code:number|null;items:Record<string,string|number|boolean>[];truncated:boolean}
type Turn={question:string;note:string;result?:Result}
const copyState=ref('')
async function copyRows(result:Result){
  try{
    const fields=Object.keys(columns[result.command])
    const rows=result.items.map(row=>fields.map(k=>k==='root'?(row[k]?'根分区':'其他'):row[k]).join('\t'))
    await navigator.clipboard.writeText([Object.values(columns[result.command]).join('\t'),...rows].join('\n'))
    copyState.value='已复制脱敏结果'
  }catch{copyState.value='复制被拒绝，请手动选择表格。'}
}
function duration(r:Result){
  const ms=Date.parse(r.ended)-Date.parse(r.started)
  return Number.isFinite(ms)&&ms>=0?ms+' ms':'未知'
}
function locate(i:number){if(historyMenu.value)historyMenu.value.open=false;document.getElementById('reply-'+i)?.scrollIntoView({block:'center'})}
const zone=Intl.DateTimeFormat().resolvedOptions().timeZone
const localTime=(s:string)=>new Date(s).toLocaleString('zh-CN',{hour12:false})
const props=defineProps<{fixedHost?:string}>()
const session=useSession(), hosts=ref<Host[]>([]), target=ref(''), question=ref('')
const mode=ref<'local'|'fixture'|'qwen'|'loading'>('loading'), turns=ref<Turn[]>([])
const busy=ref(false), notice=ref(''), listening=ref(false), used=ref(false)
const hasSense=ref(false),useSense=ref(false)
const dictation=ref(false),dictated=ref(false)
const offline=ref(false),level=ref(0),remaining=ref(0),finishRecording=ref<()=>void>()
const course=ref('')
type VoiceTool={id:string;text:string}
type Proposal={ticket:string;host_id:string;command:string;remaining:number}
type Draft={host:string;text:string;outgoing:string;voice?:string;transcript:boolean;approved:boolean;proposal?:Proposal}
const provider=ref(''),spoken=ref(false),tools=ref<Record<string,VoiceTool>>({})
const allowTranscript=ref(false)
const draft=ref<Draft>()
watch(question,()=>{draft.value=undefined},{flush:'sync'})
const devices=ref<MediaDeviceInfo[]>([]),device=ref(''),audioInfo=ref('')
const lifetime=new AbortController()
let pending:AbortController|undefined, speech:any, generation=0
onMounted(async()=>{
  try{
    const info=await session.api<{mode:typeof mode.value;host:string|null;offline_voice?:boolean;dictation?:boolean;sensevoice?:boolean;course?:string;provider?:string;allow_transcript?:boolean;voice_tools?:Record<string,VoiceTool>}>('assistant/command-mode','GET',undefined,lifetime.signal)
    mode.value=info.mode
    course.value=info.course??''
    allowTranscript.value=info.allow_transcript===true
    provider.value=info.provider??'';tools.value=info.voice_tools??{}
    offline.value=!!info.offline_voice&&location.hostname==='127.0.0.1'&&location.protocol==='https:'
    dictation.value=offline.value&&!!info.dictation
    hasSense.value=useSense.value=dictation.value&&!!info.sensevoice
    let cursor=0
    do{
      const page=await session.api<{items:Host[];next_cursor:number|null}>('hosts?limit=100&cursor='+cursor,'GET',undefined,lifetime.signal)
      hosts.value.push(...page.items.filter(h=>h.agent_id && (!props.fixedHost||props.fixedHost===h.id) && (!info.host||h.id===info.host)))
      cursor=page.next_cursor??0
    }while(cursor)
    if(hosts.value.length===1)target.value=hosts.value[0].id
    if(!hosts.value.length)notice.value='当前没有可见且已绑定 Agent 的主机。'
  }catch{notice.value='主机加载失败，请刷新重试。'}
})
function discard(){
  const d=draft.value,p=d?.proposal
  draft.value=undefined
  if(d&&p)void session.api('hosts/'+d.host+'/command-confirmations','POST',
    {ticket:p.ticket,command:p.command,confirm:false}).catch(()=>{notice.value='已关闭提议，服务端撤销未确认，最迟 60 秒过期。'})
}
function reset(){
  if(historyMenu.value)historyMenu.value.open=false
  discard();copyState.value='';spoken.value=false;dictated.value=false
  pending?.abort(); stopVoice(); audioInfo.value=''; turns.value=[]; notice.value=''; question.value=''
}
onBeforeUnmount(()=>{lifetime.abort();void cancelJob();reset()})
function stopVoice(){
  if(listening.value)notice.value='已取消，本次录音不会提交。'
  generation++
  finishRecording.value=undefined
  listening.value=false
  speech?.abort()
  speech=undefined
}
async function voice(windows=false,free=false){
  if(mode.value!=='local'||(!target.value&&!free)||listening.value)return
  const host=target.value, token=++generation
  const active=()=>generation===token&&!lifetime.signal.aborted&&mode.value==='local'&&host===target.value
  notice.value=''
  const SR=(window as any).SpeechRecognition??(window as any).webkitSpeechRecognition
  if(!free){question.value='';dictated.value=false}
  spoken.value=true
  listening.value=true
  try{
    if(windows&&offline.value){
      if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder)throw Error()
      const controller=new AbortController()
      speech=controller
      audioInfo.value=''
      notice.value='等待麦克风权限，请在浏览器中允许。'
      const neural=free&&useSense.value
      const {pcm,duration,peak}=await capture(controller.signal,device.value,stop=>{
        if(!active())return
        finishRecording.value=stop;remaining.value=neural?12:7;level.value=0
        notice.value=free?'正在听写，请自然说话，说完点完成录音。':'正在录音，请说出快捷问题。'
        void navigator.mediaDevices.enumerateDevices().then(items=>{
          if(active())devices.value=items.filter(d=>d.kind==='audioinput'&&d.deviceId)
        }).catch(()=>{})
      },(left,volume)=>{if(active()){remaining.value=left;level.value=volume}},neural)
      if(!active())return
      finishRecording.value=undefined
      audioInfo.value='已采集 · '+duration+' 秒 · 峰值 '+peak+'% · 16 kHz 单声道 PCM'
      if(!active())return
      notice.value=neural?'SenseVoice 正在本机识别…':'Windows 正在本机识别…'
      const reply=await session.api<{text:string|null;reason?:string;review?:boolean}>('assistant/local-speech','POST',free?{pcm,dictation:true,sensevoice:neural}:{pcm},controller.signal)
      if(!active())return
      stopVoice()
      if(free){
        if(!reply.text){notice.value='没有听清，请靠近麦克风重试。已保留原有内容。';return}
        if((question.value+reply.text).length>160){notice.value='草稿超过 160 字，请先精简后再听写。';return}
        dictated.value=true
        question.value+=reply.text
        notice.value=(reply.review?'部分文字可能有误。':'')+(allowTranscript.value?'请核对文字。选择「请模型理解」后可预览并授权本次发送。':'请核对或编辑，确认后仅在本地查询。')
        input.value?.focus()
        return
      }
      if(reply.text)question.value=reply.text
      notice.value=reply.text?'请核对或修改识别文字，确认后再发送。':reply.reason==='weak'?'识别置信度不足，未填入文字。请放慢语速重试。':'中文引擎未匹配到快捷问题，请按按钮上的原句重试。'
      return
    }
    if(!isSecureContext||!SR?.available||!('processLocally' in SR.prototype)||
      await SR.available({langs:['zh-CN'],processLocally:true})!=='available')throw Error()
    if(!active())return
    speech=new SR()
    speech.processLocally=true
    if(speech.processLocally!==true)throw Error()
    speech.lang='zh-CN'
    speech.onresult=(e:any)=>{
      if(!active())return
      const text=e.results[0][0].transcript
      if(text.length>64){notice.value='识别文字过长，请重新输入。';return}
      question.value=text
      notice.value='请核对或修改识别文字，确认后再发送。'
    }
    speech.onerror=()=>{if(active())notice.value='未识别到语音或麦克风权限被拒绝。'}
    speech.onend=()=>{if(active()){if(!notice.value)notice.value='浏览器未返回文字，请改用 Windows 离线输入或键盘。';generation++;speech=undefined;listening.value=false}}
    speech.start()
  }catch(error){
    if(active()){
      stopVoice()
      if(error instanceof DOMException&&['OverconstrainedError','NotFoundError'].includes(error.name)&&device.value){
        device.value=''
        devices.value=[]
        notice.value='所选麦克风不可用，已切回默认设备，请重新录音。'
        return
      }
      notice.value=error instanceof ApiError&&error.status===409?'请等待语音环节开始。':error instanceof CaptureError?error.message:
        error instanceof ApiError&&error.status===429?'识别器忙，请稍后重试。':
        error instanceof ApiError&&error.status===503?(free&&useSense.value?'SenseVoice 不可用或超时，可在使用说明中切换到 Windows 听写。':'Windows 中文识别器不可用或超时，请检查离线语言组件。'):
        error instanceof DOMException&&error.name==='NotFoundError'?'找不到麦克风。':
        error instanceof DOMException&&error.name==='NotReadableError'?'麦克风无法读取，可能被其他应用占用。':
        error instanceof DOMException&&error.name==='NotAllowedError'?'麦克风权限被拒绝，可改用文字。':
        windows?'Windows 离线识别失败，请检查麦克风和本机识别器。':
        offline.value?'浏览器中文离线识别不可用，请选择 Windows 离线输入。':'本机中文离线识别不可用，请使用文字输入。未启用云端识别。'
    }
  }
}
const jobPath=ref(''), cancelling=ref(false)
async function cancelJob(){
  if(!jobPath.value)return
  const path=jobPath.value
  const turn=turns.value[0]
  jobPath.value=''
  cancelling.value=true
  pending?.abort()
  try{
    const result=await session.api<{state:string}>(path+'/cancel','POST',{})
    turn.note=result.state==='cancelled'?'已取消任务。已领取的命令可能继续运行，迟到结果将被拒收。':'任务已结束 · '+result.state
  }catch{turn.note='停止等待，任务取消未确认。'}
  finally{cancelling.value=false}
}
function preview(){
  if(!provider.value||busy.value||listening.value||!target.value)return
  const text=question.value.trim()
  if(!text)return
  if(['再查一次','还有多少可用','还剩多少','有多少个端口','有多少个进程','最高使用率是多少'].includes(text.replace(/[？?。]$/u,''))){
    notice.value='这句追问需要上次结果，请点本地查询。'
    return
  }
  const cmd=Object.keys(prompts).find(k=>prompts[k]===text.replace(/[？?。]$/u,''))
  const voice=cmd&&!dictated.value?tools.value[cmd]:undefined
  const transcript=dictated.value||(spoken.value&&!voice)
  if(transcript&&!allowTranscript.value){
    notice.value='未启用听写文字外发，请使用本地查询。'
    return
  }
  notice.value=''
  draft.value={host:target.value,text,transcript,approved:false,outgoing:voice?.text??text,voice:voice?.id}
}
async function propose(){
  const d=draft.value
  if(!d||(d.transcript&&(!allowTranscript.value||!d.approved))||busy.value||d.proposal||target.value!==d.host)return
  busy.value=true
  pending=new AbortController()
  const signal=pending.signal
  try{
    const proposal=await session.api<Proposal>('hosts/'+d.host+'/command-proposals','POST',
      d.transcript?{transcript:d.outgoing,transcript_consent:true,consent:true}:
      d.voice?{voice_intent:d.voice,consent:true}:{question:d.outgoing,consent:true},signal)
    if(signal.aborted||draft.value!==d)return
    if(proposal.host_id!==d.host||!Object.hasOwn(prompts,proposal.command))throw Error('提议无效')
    d.proposal=proposal
    await new Promise(resolve=>setTimeout(resolve,500))
  }catch(e){
    if(!signal.aborted){
      draft.value=undefined
      notice.value=(e as Error).message+'。未执行命令，可改用本地查询。'
    }
  }finally{busy.value=false}
}
async function confirmProposal(){
  const d=draft.value,p=d?.proposal
  if(!d||!p||busy.value||target.value!==d.host)return
  draft.value=undefined;question.value='';spoken.value=false;dictated.value=false;busy.value=true
  turns.value.unshift({question:d.text,note:'正在复核提议与主机权限…'})
  turns.value.splice(6)
  const turn=turns.value[0], path='hosts/'+d.host+'/commands'
  pending=new AbortController()
  const signal=pending.signal
  try{
    const job=await session.api<{read_id:string}>('hosts/'+d.host+'/command-confirmations','POST',
      {ticket:p.ticket,command:p.command,confirm:true},signal)
    await poll(job,path,signal,d.host,turn,false)
    if(turn.result)turn.note=provider.value+' 提议 · Agent 实际执行 · '+turn.note
  }catch(e){if(!signal.aborted)turn.note=e instanceof ApiError?e.message:'无法确认执行状态，请勿重复提交。'}
  finally{jobPath.value='';busy.value=false}
}
async function poll(job:{read_id:string},path:string,signal:AbortSignal,host:string,turn:Turn,model:boolean){
    signal.throwIfAborted()
    jobPath.value=path+'/'+job.read_id
    for(let i=0;i<42;i++){
      signal.throwIfAborted()
      const result=await session.api<Result>(path+'/'+job.read_id,'GET',undefined,signal)
      signal.throwIfAborted()
      if(result.state==='succeeded'){
        if(result.host_id!==host)throw Error('目标绑定发生变化')
        turn.result=result
        turn.note=result.status==='ok'?'已返回 '+result.items.length+' 条记录'+(result.truncated?'，部分记录被跳过或截断。':'。'):'命令未成功 · '+result.status
        return
      }
      if(!['queued','running'].includes(result.state))throw Error('任务已结束 · '+result.state)
      turn.note=(model?'list_processes 已通过校验 · ':'')+(result.state==='queued'?'等待 Agent 领取…':'Agent 正在执行…')
      await new Promise(r=>setTimeout(r,1000))
      signal.throwIfAborted()
    }
    turn.note='等待超时，请检查读取器。'
}
async function send(){
  if(draft.value)return
  if(!target.value||busy.value||cancelling.value||listening.value||!question.value.trim()||used.value)return
  if((dictated.value||provider.value)&&question.value.trim().length>64){
    notice.value='本地查询限 64 字，请缩短问题或选择快捷项。'
    return
  }
  const text=question.value.trim(),host=target.value,model=mode.value!=='local'
  // 仅对完整问句归类。明确说出资源名称时不借用另一类任务的结果。
  const phrase=text.replace(/[？?。]$/u,'')
  const memory=['还有多少可用内存','可用内存还有多少','内存还剩多少','内存还剩多少可用','剩余内存是多少'].includes(phrase)
  const disk=['磁盘还剩多少空间','还有多少可用磁盘空间'].includes(phrase)
  const required=memory?'/usr/bin/free -h':disk?'/usr/bin/df -h':''
  const previous=turns.value.find(t=>t.result?.status==='ok'&&(!required||t.result.command===required))?.result
  notice.value='';question.value='';spoken.value=false;dictated.value=false
  turns.value.unshift({question:text,note:model?'核验权限与模型提议…':'核验主机权限与只读范围…'})
  turns.value.splice(6)
  const turn=turns.value[0]
  const path='hosts/'+host+'/commands'
  pending=new AbortController()
  const signal=pending.signal
  busy.value=true
  try{
    const follow=required||['还剩多少','还有多少可用空间','还剩多少可用','还剩多少可用空间'].includes(phrase)?'还有多少可用':phrase
    if(!model && previous && ['有多少个进程','有多少个端口','还有多少可用','最高使用率是多少'].includes(follow)){
      const prior=await session.api<Result>(path+'/'+previous.read_id,'GET',undefined,signal)
      if(prior.state!=='succeeded'||prior.status!=='ok'||prior.host_id!==host||prior.command!==previous.command)
        throw Error('上次结果已不可用，请重新查询。')
      const {command,items}=prior
      if((follow==='有多少个进程'&&command==='/usr/bin/ps -ef')||
        (follow==='有多少个端口'&&command==='/usr/bin/ss -tuln')){
        turn.note='上一轮返回 '+items.length+(follow==='有多少个端口'?' 个协议与端口组合':' 条进程记录')
      }else if(follow==='还有多少可用'&&command==='/usr/bin/free -h'){
        turn.note='上次查询时，可用内存为 '+items[0].available
      }else if(follow==='还有多少可用'&&command==='/usr/bin/df -h'){
        const root=items.find(row=>row.root)
        turn.note=root?'上次查询时，根分区可用空间为 '+root.available:'未返回根分区信息'
      }else if(follow==='最高使用率是多少'&&command==='/usr/bin/df -h'){
        turn.note='已返回的分区中，最高使用率为 '+Math.max(...items.map(row=>Number(row.percent)))+'%'
      }else{turn.note='上一次成功查询的类型与问题不符。';return}
      turn.note+=prior.truncated?'，结果不完整。':'。'
      return
    }
    if(!model&&!previous&&['还有多少可用','再查一次','有多少个进程','有多少个端口','最高使用率是多少'].includes(follow)&&!required){
      turn.note='请先选择要查询的资源，例如“查看内存使用情况”。'
      return
    }
    const intent=!model&&previous&&follow==='再查一次'?prompts[previous.command]:text
    if(model)used.value=true
    const job=await session.api<{read_id:string}>(path,'POST',{question:intent,model},signal)
    await poll(job,path,signal,host,turn,model)
  }catch(e){if(!signal.aborted)turn.note=(e as Error).message}
  finally{jobPath.value='';busy.value=false}
}
</script>
<template>
<section @click="closeMenus" class="commands" :class="{embedded:fixedHost, chatting:turns.length}">
  <div class="assistantBar">
    <h1>运维助手</h1>
    <span class="sourceMode"><Lock v-if="mode==='local'&&!provider&&!course"/>{{provider||course||(mode==='qwen'?'千问 · 单次实验':mode==='fixture'?'模拟模型 · 隔离实验':mode==='loading'?'正在连接':'本地规则 · 不外发')}}</span>
    <div class="chatTools" v-if="mode==='local'">
      <details ref="historyMenu" class="turnMenu" v-if="turns.length" @keydown.esc="historyMenu!.open=false">
        <summary><Clock/>本次会话</summary>
        <div class="turnList"><strong>当前主机 · 最近 6 轮</strong>
          <button type="button" class="secondary" v-for="(t,i) in turns" :key="i" @click="locate(i)">{{t.question}}</button>
          <small>换机、新建会话或离开页面后清空</small>
        </div>
      </details>
      <button type="button" class="secondary" :disabled="busy||listening" @click="reset"><Plus/>新建会话</button>
    </div>
  </div>
  <div class="thread">
    <div v-if="!turns.length&&!fixedHost" class="welcome">
      <svg class="pulseMark" viewBox="0 0 80 68" aria-hidden="true">
        <path d="M14 30H4m62 0h10M13 41H8m59 0h5" stroke="currentColor" stroke-linecap="round" stroke-width="3"/>
        <rect x="15" y="7" width="50" height="50" rx="16" fill="currentColor"/>
        <path d="M24 33h8l5-12 7 22 5-10h7" fill="none" stroke="white" stroke-linejoin="round" stroke-linecap="round" stroke-width="3.6"/>
        <circle cx="62" cy="11" r="7" fill="#30c6ad" stroke="var(--paper)" stroke-width="3"/>
      </svg>
      <h2>今天想检查什么？</h2>
      <p>选择目标主机，输入问题或使用语音查询。</p>
    </div>
    <div v-if="turns.length" class="messages" ref="messages">
  <p role="status" v-if="copyState">{{copyState}}</p>
  <article v-for="(turn,i) in turns" :id="'reply-'+i" :key="turn.result?.read_id||i" class="reply">
    <h2>{{turn.question}}</h2>
    <div class="answerBody">
    <p role="status"><span class="answerIcon"><Monitor/></span>{{turn.note}}</p>
    <template v-if="turn.result">
      <span class="hostName">{{hosts.find(h=>h.id===turn.result?.host_id)?.name}}</span> · <code>{{turn.result.command}}</code> · 退出码 {{turn.result.exit_code??'未知'}}
      <details :open="i===0"><summary>执行详情 · {{duration(turn.result)}} · {{turn.result.items.length}} 条</summary>
      <p>{{localTime(turn.result.started)}} → {{localTime(turn.result.ended)}} · {{zone}}</p>
      <div class="rows" v-if="turn.result.items.length"><table>
        <thead><tr><th v-for="(label,k) in columns[turn.result.command]" :key="k">{{label}}</th></tr></thead>
        <tbody><tr v-for="(row,index) in turn.result.items" :key="index">
          <td v-for="(_,k) in columns[turn.result.command]" :key="k">{{k==='root'?(row[k]?'根分区':'其他'):row[k]}}</td>
        </tr></tbody>
      </table></div>
      <button type="button" class="secondary" @click="copyRows(turn.result)"><CopyDocument/>复制脱敏结果</button>
      </details>
    </template>
    </div>
  </article>
    </div>
    <form class="composer" @submit.prevent="send">
    <label class="targetHost"><Monitor/>目标主机 <select v-model="target" :disabled="busy||listening||!!fixedHost" @change="reset">
      <option value="">请选择主机</option><option v-for="h in hosts" :key="h.id" :value="h.id">{{h.name}}</option>
    </select></label>
    <label v-if="offline&&devices.length">麦克风 <select v-model="device" :disabled="listening||busy"><option value="">系统默认</option>
      <option v-for="(d,i) in devices" :key="d.deviceId" :value="d.deviceId">{{d.label||'输入设备 '+(i+1)}}</option>
    </select></label>
    <p role="status" v-if="notice">{{notice}}</p>
    <div v-if="finishRecording" class="actions"><meter min="0" max="100" :value="level" aria-label="麦克风音量"/> 输入电平 {{level}}% · 剩余 {{remaining}} 秒
      <button type="button" @click="finishRecording()">完成录音</button></div>
    <p v-if="audioInfo">{{audioInfo}}</p>
    <input ref="input" v-model="question" aria-label="运维问题" @input="!question&&(spoken=false)" :placeholder="provider?'例如，帮我看看这台机器开机多久了':turns.length?'继续追问，或输入新的查询…':'例如，查看内存使用情况…'" :maxlength="provider||dictated?160:64" :disabled="busy||listening||used||!!draft">
    <details v-if="turns.length&&mode==='local'&&!draft" ref="shortcuts" class="moreQueries">
      <summary>快捷查询</summary>
      <button v-for="q in prompts" :key="q" type="button" class="secondary" :disabled="busy||listening" @click="suggest(q)">{{q}}</button>
    </details>
    <div class="actions sendBar">
      <button v-if="listening" class="secondary" type="button" @click="stopVoice">取消识别</button>
      <template v-else-if="mode==='local'">
        <button v-if="dictation" class="secondary dictate" :title="useSense?'SenseVoice 本机听写 · 最长 12 秒':'Windows 系统听写'" type="button" :disabled="busy||!!draft" @click="voice(true,true)"><Microphone/>自由听写<span v-if="useSense" class="longVoice"> · SenseVoice</span></button>
        <button v-if="offline" class="secondary" type="button" :disabled="busy||!target||!!draft" :aria-label="dictation?'Windows 离线输入 · 快捷口令':'Windows 离线输入'" @click="voice(true)">{{dictation?'快捷口令':'Windows 离线输入'}}</button>
        <button class="secondary" type="button" :disabled="busy||!target||!!draft" :aria-label="offline?'浏览器离线中文语音':'中文语音'" @click="voice()">{{offline?'浏览器离线':'中文语音'}}<span v-if="offline" class="longVoice">中文语音</span></button>
      </template>
      <button v-if="busy" type="button" @click="cancelJob" :disabled="!jobPath">取消任务</button>
      <template v-else-if="!draft">
        <button :disabled="!target||!question.trim()||listening||used||cancelling"><ArrowUp/>{{provider?'本地查询':'确认发送'}}</button>
        <button v-if="provider&&(!dictated||allowTranscript)" type="button" :disabled="!target||!question.trim()||listening||cancelling" @click="preview">请模型理解</button>
      </template>
    </div>
    <div v-if="draft" class="proposal">
      <strong>{{hosts.find(h=>h.id===draft?.host)?.name}} · {{provider}}</strong>
      <template v-if="!draft.proposal">
        <p>只发送当前问题、固定提示与可用工具定义，不含历史。请核对下方文字，勿包含业务数据或凭据。每次请求占用一次额度，不发送主机标识、录音或命令结果。</p>
        <blockquote>{{draft.outgoing}}</blockquote>
        <p v-if="provider.startsWith('千问')">本次预占 0.0125952 元。模型只提议工具，需再次确认才会执行。</p>
        <label v-if="draft.transcript" class="transcriptConsent"><input v-model="draft.approved" type="checkbox" :disabled="busy">我已核对并允许本次发送以上听写文字</label>
        <button type="button" :disabled="busy||(draft.transcript&&!draft.approved)" @click="propose">{{busy?'等待模型提议…':'同意本次发送'}}</button>
      </template>
      <template v-else>
        <p>{{draft.text}}</p>
        <p>建议执行 <code>{{draft.proposal.command}}</code> · 尚未执行 · 剩余 {{draft.proposal.remaining}} 次</p>
        <button type="button" :disabled="busy" @click="confirmProposal">确认执行</button>
        <small> 60 秒内有效</small>
      </template>
      <button type="button" class="secondary" :disabled="busy" @click="discard">放弃</button>
    </div>
  </form>

    <div class="suggestions" v-if="!turns.length&&!draft">
      <button v-for="(q,idx) in mode==='local'?Object.values(prompts):['列出所有进程']" :key="q" class="secondary" type="button" :aria-label="q" :disabled="busy||used||listening||mode==='loading'" @click="suggest(q)">
        <component :is="icons[idx]"/><span>{{q}}<code>{{Object.keys(prompts)[idx]?.slice(9)}}</code></span><Right/>
      </button>
      <router-link v-if="mode==='local'&&!fixedHost" to="/alerts"><Warning/><span>网站故障诊断<small>从告警联查证据</small></span><Right/></router-link>
    </div>
    <div class="chatFoot">
      <router-link v-if="mode==='local'&&turns.length&&!fixedHost" to="/alerts">网站故障诊断 →</router-link>
      <span v-else>仅执行已授权的只读命令</span>
    <details class="guide"><summary><QuestionFilled/>使用说明与数据范围</summary>
    <p v-if="mode==='local'">仅查询已授权的 Linux 主机。可追问“还有多少可用？”或“有多少个进程？”，发送“再查一次”将重新执行上次成功的命令。保留最近六轮，切换主机即清空。</p>
    <p v-else>查询 Linux 进程清单，仅显示进程号和父进程号。主机切换后清空本页会话。</p>
    <p v-if="mode==='qwen'">确认发送将使用一次预算，仅提交固定合成问题“列出所有进程。”、系统提示和工具定义。结果仅在本地显示。</p>
    <p v-if="course" id="course-hint">仅发送预设合成题。命令结果、语音和识别文字留在本机。自动验证期间请勿操作。</p>
    <label v-if="hasSense"><input type="checkbox" v-model="useSense" :disabled="listening||busy"> 使用 SenseVoice 离线听写（关闭后使用 Windows 系统听写）</label>
    <p v-if="offline"><template v-if="dictation">自由听写可说任意中文短句，多次录音会追加文字。录音只留在本机。{{allowTranscript?"听写文字经单次授权才发送给模型。":"自由听写文字仅在本机处理。"}}能听写的内容不一定能执行。</template>Windows 快捷口令支持快捷问题和“再查一次”。<template v-if="provider">也可以说“开机多久了”“磁盘快满了吗”“还有多少可用内存”。页面会显示对应的标准问题。</template>看到录音提示后再说话，{{useSense?"SenseVoice 每次最多 12 秒，快捷口令限 5 秒。":"Windows 语句限 5 秒。"}}说完点“完成录音”。快捷口令和浏览器识别会清空输入，音频只在本机处理。识别后请核对文字。</p>
    </details>
    </div>
  </div>
</section>
</template>
<style scoped>
.actions{display:flex;gap:9px;flex-wrap:wrap;margin-top:12px}.actions button:last-child{margin-left:auto}
.transcriptConsent{display:flex;align-items:center;gap:8px;margin:12px 0}.transcriptConsent input{width:16px;height:16px;flex:none}
.proposal{padding:16px;background:#4385ff12;border-radius:12px;overflow-wrap:anywhere}.proposal button{margin:4px}
input:not([type=checkbox]){width:100%;padding:13px}select{max-width:75%}.rows{max-height:340px;overflow:auto}
table{width:100%;text-align:left}th,td{padding:8px;border-bottom:1px solid #8398ae44}
code{color:var(--blue);font-size:15px}p{line-height:1.6}h2{font-size:17px}

.commands{display:flex;flex-direction:column;min-width:0;color:var(--ink);gap:12px}
.commands:not(.embedded){min-height:calc(100dvh - 104px)}
.commands.chatting:not(.embedded){height:calc(100dvh - 104px)}
.assistantBar,.chatTools,.sourceMode,.targetHost,.chatFoot,.turnMenu summary,.guide summary{
  display:flex;align-items:center;gap:9px;flex-wrap:wrap
}
.assistantBar{gap:14px}
.assistantBar h1{margin:0;font-size:21px}
.sourceMode{font-size:12px;padding:5px 10px;background:var(--paper);border:1px solid var(--line);border-radius:18px;gap:5px;color:var(--sub)}
.commands .sourceMode svg,.commands .chatTools svg,.commands .guide svg{width:15px;height:15px}
.chatTools{margin-left:auto;position:relative}
.commands summary{cursor:pointer}
.turnList{position:absolute;right:0;top:100%;z-index:3;width:min(310px,80vw);padding:14px;background:var(--paper);border:1px solid var(--line);box-shadow:0 10px 32px #11254517;display:grid;gap:7px;border-radius:12px}
.commands .turnList button.secondary{text-align:left;justify-content:flex-start;white-space:normal;overflow-wrap:anywhere}
.thread{width:min(100%,860px);margin:auto;min-height:0;display:grid;gap:18px;grid-template-columns:minmax(0,1fr)}
.welcome{text-align:center;margin-bottom:10px}
.commands .welcome .pulseMark{width:78px;height:68px;color:#2465db}
.welcome h2{font-size:clamp(24px,2vw,32px);margin:10px 0;letter-spacing:-.04em}
.composer{background:var(--paper);padding:16px 18px 13px;border-radius:18px;border:1px solid color-mix(in srgb,var(--accent) 22%,var(--line));box-shadow:0 6px 24px #1d47760c,0 2px 4px #1b42640a;min-width:0}
.composer:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px #2878ff14}
.targetHost{color:var(--sub);font-size:13px;gap:6px}
.commands .targetHost select{background:var(--base);border:0;color:var(--ink);font-weight:600;min-height:31px;max-width:min(64%,380px)}
.commands .composer input[aria-label]{padding:12px 2px;background:none;border:none;outline:none;box-shadow:none;font-size:16px;min-height:68px;color:var(--ink)}
.commands .sendBar{border-top:1px solid var(--line);padding-top:11px;margin-top:0;gap:6px}
.commands .sendBar button.secondary{border-color:transparent;background:transparent;color:var(--sub);font-size:13px;padding-inline:7px}
.commands .sendBar button.secondary:hover{background:var(--tint);color:var(--accent)}
.commands .sendBar button:last-child{border-radius:10px}
.suggestions{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.commands .suggestions :is(button.secondary,a){display:flex;align-items:center;justify-content:flex-start;text-align:left;gap:12px;background:var(--paper);border:1px solid var(--line);color:var(--ink);font-size:14px;font-weight:550;border-radius:12px;padding:17px 14px;transition:border-color .15s}
.commands .suggestions :is(button.secondary,a):hover{border-color:var(--accent);color:var(--accent)}
.commands .suggestions svg:first-child{width:37px;height:37px;padding:8px;border-radius:10px;color:var(--accent);background:var(--tint)}
.commands .suggestions :nth-child(2) svg:first-child,.commands .suggestions :nth-child(5) svg:first-child{color:var(--good);background:#16af9217}
.commands .suggestions :nth-child(3) svg:first-child{color:#9474ea;background:#9462ee17}
.commands .suggestions a svg:first-child{color:#da8431;background:#f59d2517}
.commands .suggestions svg:last-child{margin-left:auto;width:14px;color:var(--sub)}
.commands .suggestions :is(code,small){display:block;margin-top:5px;color:var(--sub);font-weight:400;font-size:12px}
.chatFoot{color:var(--sub);font-size:12px;justify-content:space-between}
.commands .guide summary{color:var(--sub);font-size:12px;gap:5px}
.guide[open]{width:100%;line-height:1.7}
.chatting .thread{flex:1;grid-template-rows:minmax(130px,1fr) auto auto;gap:10px}
.messages{display:flex;flex-direction:column-reverse;overflow:auto;scroll-padding:12px;padding:0 8px}
.messages>*{flex:none}
.commands .reply{margin-bottom:12px;line-height:1.8}
.commands .reply h2{background:#215dc9;color:white;margin-bottom:12px}
.answerBody{padding:14px 18px;background:var(--paper);border:1px solid var(--line);border-radius:3px 14px 14px}
.commands .answerBody p[role]{display:flex;align-items:center;gap:10px;margin:0 0 8px}
.answerIcon{display:inline-flex;padding:5px;border-radius:8px;background:var(--tint);color:var(--accent)}
.commands .sendBar .secondary:has(.longVoice){gap:0}
.commands .sendBar .secondary svg{margin-right:5px}
.moreQueries{margin-bottom:5px}
.commands .moreQueries button.secondary{margin:3px;font-size:12px}
.chatting:has(.moreQueries[open]){height:auto!important}
.chatting:has(.moreQueries[open]) .messages{max-height:45dvh}
.commands .reply summary{color:var(--accent)}
.commands .reply th{background:var(--base)}
.chatting .composer input[aria-label]{min-height:48px}
.chatting:has(.guide[open]),.chatting:has(.proposal){height:auto!important}
.chatting:has(.guide[open]) .messages,.chatting:has(.proposal) .messages,.embedded .messages{max-height:45dvh}
.embedded .suggestions{grid-template-columns:repeat(2,minmax(0,1fr))}
@media(max-width:1080px){
 .commands .suggestions :is(button.secondary,a){gap:8px;padding:12px 10px;font-size:13px}
 .commands .suggestions svg:last-child{display:none}
}
@media(max-width:850px){
 .commands:not(.embedded){min-height:calc(100dvh - 84px)}
 .commands.chatting:not(.embedded){height:calc(100dvh - 84px)}
 .assistantBar{gap:6px}.assistantBar h1{font-size:17px}.sourceMode{font-size:11px;padding:4px 6px}
 .commands .chatTools button.secondary{padding:5px 7px;font-size:12px}
 .thread{gap:12px}.composer{padding:12px}.welcome{margin-block:12px}
 .commands .welcome .pulseMark{height:50px}.welcome p{font-size:13px}
 .commands .sendBar button:not(.el-button){font-size:12px;padding:6px}
 .commands .sendBar svg{width:15px;height:15px}
 .chatFoot{gap:3px}.messages{padding:0}
}
@media(max-width:680px){
 .suggestions{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
 .commands .suggestions svg:first-child{width:27px;height:27px;padding:5px}
 .commands .suggestions :is(button.secondary,a){font-size:12px;padding:12px 7px;gap:6px}
 .commands .suggestions :is(code,small){font-size:11px}
 .longVoice{display:none}.commands .sendBar button.secondary{padding:4px}
 .sendBar button.secondary:nth-child(2) svg{display:none}
}
@media(max-width:345px){
 .commands .suggestions svg:first-child{display:none}
 .commands .sendBar button:last-child svg{display:none}
}
.commands .sendBar button.secondary.dictate{color:var(--accent);background:var(--tint);font-weight:600}
@media(max-width:680px){
 .commands .sendBar{gap:3px}
 .commands .sendBar button:not(.el-button){font-size:12px;padding-inline:4px;gap:1px}
 .commands .sendBar button:last-child svg{display:none}
}
</style>
