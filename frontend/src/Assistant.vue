<script setup lang="ts">
import {ref,onBeforeUnmount,onMounted} from 'vue'
import {readDiagnosis} from './diagnosticStream'
import {useSession} from './api'

type Settings={enabled:boolean;model:string;purpose:string;key_ref:string;timeout_s:number;max_tools:number;
  cost_limit:number;source:string|null;senders:string[]}
type Policy={enabled:boolean;revision:string;settings?:Settings;available_source?:string;loopback:boolean;key_set?:boolean;
  local_profile?:boolean;profile?:{provider:string;base_url:string;model_id:string}}
type Fact={ref:string;text:string}
type Brief={question:string;topic:string;evidence:string[]}
type ModelPreview={provider:string;refs:string[];brief:Brief;with_metrics:Brief|null}
type Context={question:string;excerpt:string}
type Analysis={context:Context;text:string;citations:number[];model:string;prompt:number;completion:number;remaining:number}
type Answer={analysis?:ModelPreview;generated_at:string;ticket:string|null;count:number;elapsed_ms:number;focus:string;routing:string;route_ms:number|null;
  trace:{tool:string;state:string;at:string;ms:number;call_id:string;version:number;start:string;end:string;refs:string[]}[];
  report:{facts:Fact[];possible:string[];unknown:string[];actions:string[]}}
type Preview={checksum:string;seconds:number;payload:{model:string;revision:string;source:string;start:string;end:string;
  purpose:string;retention:string;alert:number;check:number;ref:string;status:number;match:string;at:string|null;upstream:number|null}}

const props=defineProps<{aid:number;host:string}>()
const emit=defineEmits<{verify:[ref:string]}>()
const session=useSession(),controller=new AbortController()
const policy=ref<Policy>(),draft=ref<Settings>(),editing=ref(false),names=ref('')
const question=ref('这次告警有哪些可核实的原因？'),answer=ref<Answer>(),preview=ref<Preview>()
const routeText=ref(false)
const busy=ref(false),error=ref(''),notice=ref('')
const tools:Record<string,string>={get_alerts:'告警',get_service_checks:'检查',get_metrics_history:'主机指标',get_logs:'入口日志'}
const states:Record<string,string>={ok:'已读取',empty:'空结果',timeout:'超时',denied:'拒绝',budget_exhausted:'已达上限',truncated:'已截断',failed:'失败'}
const focus:Record<string,string>={incident:'告警排查',compare:'前后采样对比',recovery:'恢复核实',resources:'资源核对',entry:'入口核对',change:'变更已拒绝'}
let timer:ReturnType<typeof setTimeout>|undefined
const api=<T,>(url:string,method='GET',body?:unknown)=>session.api<T>('ai/'+url,method,body,controller.signal)
function discard(){
  clearTimeout(timer)
  preview.value=undefined
  if(answer.value)answer.value.ticket=null
}
async function run(fn:()=>Promise<void>,msg:string){
  if(busy.value)return
  busy.value=true;error.value='';notice.value=''
  try{await fn()}catch{
    discard()
    error.value=msg
  }finally{busy.value=false}
}
async function read(){
  routeText.value=false
  policy.value=await api<Policy>('policy')
  const config=policy.value.settings
  if(config){draft.value={...config};names.value=config.senders.join(', ')}
}
const history=ref<{question:string;summary:string}[]>([])
const streaming=ref(false),steps=ref<string[]>([]),lines=ref<string[]>([])
const includeMetrics=ref(false),expanded=ref(false),includeHistory=ref(false),thinking=ref(false),attempted=ref(false)
const prior=ref<Context[]>([]),partial=ref(''),analysis=ref<Analysis>()
function clearAnalysis(){
  includeMetrics.value=false;expanded.value=false;includeHistory.value=false;attempted.value=false
  partial.value='';analysis.value=undefined
}
async function analyze(){
  const item=answer.value?.analysis
  if(!item||!expanded.value||busy.value||attempted.value||!policy.value)return
  const scope={conversation:cid,turn,aid:props.aid,host_id:props.host}
  const historyQuestions=includeHistory.value?[...prior.value]:[]
  const pending=new AbortController()
  active=pending
  busy.value=thinking.value=attempted.value=true
  notice.value=error.value=partial.value=''
  const signal=AbortSignal.any([pending.signal,controller.signal,AbortSignal.timeout(39000)])
  try{
    const res=await fetch('/api/v1/ai/conversations/'+cid+'/turns/'+turn+'/analysis',{
      method:'POST',mode:'same-origin',signal,cache:'no-store',redirect:'error',
      headers:{'Content-Type':'application/json','X-CSRF-Token':session.user?.csrf||''},
      body:JSON.stringify({aid:props.aid,host_id:props.host,revision:policy.value.revision,
        brief:includeMetrics.value&&item.with_metrics?item.with_metrics:item.brief,history:historyQuestions,consent:true})
    })
    if(res.status===401)session.user=null
    if(!res.ok){
      const code=await res.json().then(v=>v?.error?.code).catch(()=>undefined)
      if(code==='model_busy'){attempted.value=false;notice.value='模型忙，请稍后再确认。';return}
      const reasons:Record<string,string>={model_scope:'请核对本次授权顺序、语音来源和诊断材料，未占用额度。',model_budget:'模型累计额度不足。',stale_preview:'预览已失效，请重新诊断。'}
      error.value=reasons[code]??'授权或模型配置发生变化，请重新加载策略。'
      return
    }
    const result=await readDiagnosis<Analysis>(res,scope,signal,(_,v)=>{partial.value+=v.text},true)
    signal.throwIfAborted()
    if(result.text!==partial.value||!result.citations.length||
        result.citations.some(i=>!Number.isInteger(i)||!item.refs[i-1]))throw Error()
    analysis.value=result
    prior.value=[...historyQuestions,result.context].slice(-2)
    expanded.value=false
  }catch{
    notice.value=pending.signal.aborted?'已取消模型分析。':'模型响应中断、引用无效或授权发生变化。'
    notice.value+=' 未采用片段，已发出的请求可能计费，本地报告保留。'
    prior.value=[]
  }finally{
    busy.value=thinking.value=false;partial.value='';active=undefined
  }
}
let cid=crypto.randomUUID(),turn=0,active:AbortController|undefined
function release(){
  prior.value=[];clearAnalysis()
  const old=cid
  if(turn)void session.api('ai/conversations/'+old,'DELETE').catch(()=>{})
  cid=crypto.randomUUID();turn=0
}
function reset(){
  release();discard();history.value=[];answer.value=undefined;steps.value=[];lines.value=[]
  question.value='这次告警有哪些可核实的原因？';routeText.value=false;notice.value='';error.value=''
}
function cancel(){
  if(!active)return
  active.abort()
  void session.api('ai/conversations/'+cid+'/turns/'+turn+(thinking.value?'/analysis/cancel':'/cancel'),'POST',{}).catch(()=>{})
}
function reload(){
  reset()
  discard();answer.value=undefined;editing.value=false
  void run(read,'策略不可用，可继续下方本地联查。')
}
onMounted(reload)
onBeforeUnmount(()=>{active?.abort();controller.abort();release();discard()})
function save(){
  if(!draft.value||!policy.value)return
  const settings={...draft.value,senders:names.value.split(/[,，\s]+/).filter(Boolean)}
  settings.source=settings.senders.length?policy.value.available_source||null:null
  reset()
  void run(async()=>{
    await api('policy','PUT',{settings,revision:policy.value!.revision})
    await read()
    editing.value=false;notice.value='策略已更新，旧的待确认请求已失效。'
  },'保存未确认，请重新加载策略并核对账号、来源与版本。')
}
async function ask(){
  if(busy.value||!policy.value||!question.value.trim())return
  discard();answer.value=undefined;clearAnalysis()
  const text=question.value.trim(),route_text=routeText.value
  routeText.value=false
  const scope={conversation:cid,turn:++turn,aid:props.aid,host_id:props.host}
  const pending=new AbortController()
  active=pending
  const signal=AbortSignal.any([pending.signal,controller.signal,AbortSignal.timeout(15000)])
  busy.value=streaming.value=true
  steps.value=[];lines.value=[];notice.value=error.value=''
  let summary=''
  try{
    const res=await fetch('/api/v1/ai/conversations/'+cid+'/turns',{
      method:'POST',mode:'same-origin',signal,cache:'no-store',redirect:'error',
      headers:{'Content-Type':'application/json','X-CSRF-Token':session.user?.csrf||''},
      body:JSON.stringify({turn,aid:props.aid,host_id:props.host,question:text,revision:policy.value.revision,route_text})
    })
    if(res.status===401)session.user=null
    const result=await readDiagnosis<Answer>(res,scope,signal,(event,value)=>{
      if(event==='delta')lines.value.push(value.text||'')
      else if(event==='tool_start')steps.value.push((tools[value.tool!]||'工具')+' · 查询中')
      else steps.value.splice(-1,1,(tools[value.tool!]||'工具')+' · '+(states[value.state!]||'未完成'))
    })
    signal.throwIfAborted()
    if(!result.report||!Array.isArray(result.trace)||!Array.isArray(result.report.facts)||
       ![result.report.possible,result.report.actions,result.report.unknown].every(v=>Array.isArray(v)&&v.every(t=>typeof t==='string'))||
       result.report.facts.some(f=>typeof f?.ref!=='string'||typeof f?.text!=='string'))throw Error()
    answer.value=result
    if(result.ticket)timer=setTimeout(expire,120000)
    summary=focus[result.focus]+' · '+result.report.facts.length+' 项事实 · '+result.report.actions.join(' ')
  }catch{
    answer.value=undefined
    release()
    if(pending.signal.aborted)notice.value=summary='已取消诊断，未采用未完成的报告。'
    else{
      history.value=[]
      error.value=summary='诊断中断或授权已变化，请重新加载策略或使用下方本地联查。'
    }
  }finally{
    history.value.unshift({question:text,summary})
    history.value.splice(6)
    steps.value=[];lines.value=[];active=undefined
    busy.value=streaming.value=false
  }
}
function expire(){discard();notice.value='确认已过期，未处理日志。其他证据仍可回查。'}
function show(){
  const ticket=answer.value?.ticket
  if(!ticket)return
  void run(async()=>{
    const result=await api<Preview>('questions/'+ticket+'/preview','POST',{})
    if(controller.signal.aborted||ticket!==answer.value?.ticket)return
    preview.value=result
    clearTimeout(timer);timer=setTimeout(expire,result.seconds*1000)
  },'日志预览不可用或授权已变化，可继续查看其他证据。')
}
function decide(agree:boolean){
  const part=preview.value,ticket=answer.value?.ticket
  if(!part||!ticket)return
  discard()
  void run(async()=>{
    const reply=await api<{state:string;fact?:Fact}>('questions/'+ticket+'/decision','POST',{agree,checksum:part.checksum})
    if(reply.fact&&reply.fact.ref===part.payload.ref)answer.value?.report.facts.push(reply.fact)
    notice.value=reply.state==='declined'?'已拒绝，本次日志未交给适配器。':'已在本机处理一次，没有网络外发。'
  },'未能确认处理结果，不会自动重试。请重新核实权限与证据。')
}
</script>

<template>
<section class="box assistant" aria-label="告警诊断会话">
<div class="titleRow"><h2>告警助手 <small>本地诊断免费，模型分析单独确认</small></h2>
<button class="secondary" v-if="draft" :disabled="busy" @click="editing=!editing">{{editing?'收起配置':'模型配置'}}</button></div>
<form v-if="editing&&draft" @submit.prevent="save" class="settings">
<label><input type="checkbox" v-model="draft.enabled"> 启用离线单问</label>
<p>本地报告和日志仅由 offline-v1 处理。下方策略适用于本实例的授权用户。部署者另行启用千问后，指定账号可在本地报告中逐次预览并确认模型分析。日志不会发送给千问。</p>
<p v-if="policy?.profile">部署侧供应商 {{policy.profile.provider}} · {{policy.profile.base_url}} · {{policy.profile.model_id}} · 密钥{{policy.key_set?'已配置':'未配置'}}。仅允许本机回环协议验证。</p>
<div class="row">
<label>单问时限（秒） <input type="number" min="1" max="5" required v-model.number="draft.timeout_s"></label>
<label>工具上限 <input type="number" min="1" max="6" required v-model.number="draft.max_tools"></label>
<label>工具选择 <select v-model="draft.key_ref"><option value="none">离线规则（无需密钥）</option><option value="deployment:incident" :disabled="!policy?.local_profile||!policy?.key_set">本机 Function Calling（部署侧密钥）</option></select></label>
</div>
<p>日志使用权 · {{policy?.available_source||'未登记来源'}}。仅演练外发审批，另需来源读取权。留空禁止使用日志。</p>
<label>授权账号（逗号分隔） <input type="text" v-model="names" maxlength="3300" placeholder="默认不授权"></label>
<p>保存后{{draft.enabled?'启用':'停用'}}单问，日志授权给 {{names.trim()||'无人'}}，所有旧确认失效。</p>
<button :disabled="busy">保存策略</button>
</form>
<div v-if="error" role="alert">{{error}} <button class="secondary" :disabled="busy" @click="reload">重新加载策略</button></div>
<p role="status" v-if="notice">{{notice}}</p>
<p v-if="!policy?.enabled&&!editing">单问未启用。无需密钥，可直接使用下方证据联查。</p>
<form v-if="policy?.enabled&&!editing" @submit.prevent="ask">
<p>当前告警 · 最近六轮 · 每轮重新取证。可用“下一步呢”继续上次排查方向。</p>
<div class="row">
<button type="button" class="secondary" v-for="q in ['告警恢复了吗','CPU 和内存呢','对比告警前后负载','核对入口日志','下一步呢']" :key="q" :disabled="busy" @click="question=q">{{q}}</button>
<button type="button" class="secondary" :disabled="busy" @click="reset">新建会话</button>
</div>
<label v-if="policy.loopback"><input type="checkbox" v-model="routeText"> 本次仅将问题文字交给本机 HTTPS 协议测试服务选择工具，不含主机信息和证据</label>
<div class="row"><input class="question" aria-label="诊断问题" type="text" required :disabled="busy" maxlength="360" v-model="question">
<button v-if="streaming" type="button" @click="cancel">取消诊断</button>
<button v-else :disabled="busy||!question.trim()">开始诊断</button></div></form>
<div v-if="streaming" role="status">
<div class="steps"><span v-for="(step,i) in steps" :key="i">{{step}}</span></div>
<p v-for="(line,i) in lines" :key="i">{{line}}</p>
</div>
<p v-else-if="busy">正在核对策略与证据…</p>
<details v-if="history.length&&!editing" class="history"><summary>会话记录 · {{history.length}} 轮</summary>
<p v-for="(item,i) in history" :key="i"><b>{{item.question}}</b><br>{{item.summary}}</p></details>
<article v-if="answer&&!editing">
<h3>{{focus[answer.focus]}} · 诊断报告 <small>本地规则</small></h3>
<section v-if="answer.analysis" class="consent model-analysis">
  <div class="row"><strong>{{answer.analysis.provider}} · 辅助分析</strong>
    <button v-if="!attempted" type="button" :disabled="busy" @click="expanded=!expanded">{{expanded?'收起外发预览':'预览模型分析'}}</button>
    <button v-if="thinking" type="button" @click="cancel">取消模型分析</button>
  </div>
  <template v-if="expanded&&!attempted">
    <p>将发送本轮问题原文、排查方向、基础证据、已勾选的内容和固定诊断提示。系统不自动附带主机标识、时间、日志或命令结果。若问题含敏感信息，请放弃发送。</p>
    <div>本轮问题 · {{answer.analysis.brief.question}}（{{answer.analysis.brief.topic}}）</div>
    <p v-for="e in answer.analysis.brief.evidence" :key="e">{{e}}</p>
    <template v-if="answer.analysis.with_metrics">
      <label><input type="checkbox" v-model="includeMetrics"> 同时发送以下 CPU 和内存快照</label>
      <p v-for="e in answer.analysis.with_metrics.evidence.slice(answer.analysis.brief.evidence.length)" :key="e">{{e}}</p>
    </template>
    <template v-if="prior.length">
      <label><input type="checkbox" v-model="includeHistory"> 附上以下历史问题和回答摘录，帮助理解追问</label>
      <ol><li v-for="(q,i) in prior" :key="i">{{q.question}}<br>{{q.excerpt}}</li></ol>
    </template>
    <p>预览自本地报告生成起 120 秒内有效。确认将占用一次共享额度。取消不能撤回已发送的内容。</p>
    <button type="button" :disabled="busy" @click="analyze">同意本次模型分析</button>
  </template>
  <p v-if="thinking" role="status">生成中 · 片段尚未核验</p>
  <div v-if="thinking||analysis" class="model-text">{{analysis?.text??partial}}</div>
  <template v-if="analysis">
    <p>引用编号已匹配，结论需人工复核 · 输入 {{analysis.prompt}} / 输出 {{analysis.completion}} tokens · 剩余 {{analysis.remaining}} 次</p>
    <button v-for="n in analysis.citations" :key="n" class="secondary" type="button" @click="emit('verify',answer!.analysis!.refs[n-1])">回查 E{{n}}</button>
  </template>
</section><p>{{history[0]?.question}} · {{new Date(answer.generated_at).toLocaleString()}}</p>
<p v-if="answer.route_ms!==null">{{answer.routing==='loopback'?'本机 Function Calling 协议验证':'工具选择失败，已降级'}} · {{answer.route_ms}} ms · 报告由本地规则生成</p>
<details v-if="answer.trace.length"><summary>查看调用范围与结果 · {{answer.trace.length}} 次调用</summary>
<div class="steps"><span v-for="t in answer.trace" :class="{problem:!['ok','empty'].includes(t.state)}"  :key="t.call_id" :title="t.tool+' v'+t.version+' · '+t.at">
{{tools[t.tool]||'未知工具'}} · {{states[t.state]}} · {{t.ms}} ms</span></div>

<p v-for="t in answer.trace" :key="t.call_id">{{t.tool}} v{{t.version}} · {{t.at}} · {{t.start}} 至 {{t.end}} · {{states[t.state]}} · {{t.refs.join('、')||'无公开引用'}}</p></details>
<p>申请 {{answer.count}} 次 · 本地 {{answer.elapsed_ms}} ms · {{answer.report.facts.length?'引用字段已核对，推断待人工复核':'没有可核对的引用'}}</p>
<div class="columnsAI"><div><h4>已核实事实与范围</h4>
<p v-if="!answer.report.facts.length">未采用业务证据。</p>
<div class="fact" v-for="(f,i) in answer.report.facts" :key="f.ref">
<button class="secondary" :disabled="busy" @click="emit('verify',f.ref)">证据 {{i+1}}</button><span>{{f.text}}</span></div></div>
<div><h4>可能原因</h4><p>{{answer.report.possible.join(' ')||'依据不足，不作归因。'}}</p>
<h4>未验证项</h4><p v-for="g in answer.report.unknown" :key="g">{{g}}</p>
<p v-if="!answer.report.unknown.length">未验证应用根因。</p>
<h4>人工下一步</h4><p v-for="a in answer.report.actions" :key="a">{{a}}</p></div></div>
<div v-if="answer.ticket" class="consent">
<b>日志尚未交给适配器</b>
<p>仅在确认后交给本机规则处理一次。不确认也可使用上述报告。</p>
<button v-if="!preview" class="secondary" :disabled="busy" @click="show">预览脱敏片段</button>
<template v-else>
<p>接收方 {{preview.payload.model}} · 仅本机 · 网站告警诊断 · 仅本次内存处理，审计保留摘要</p>
<p>来源 {{preview.payload.source}} · {{preview.payload.start}} 至 {{preview.payload.end}} · 检查 #{{preview.payload.check}}</p>
<details open><summary>实际载荷及摘要</summary><pre>{{JSON.stringify(preview.payload,null,2)}}</pre><small>{{preview.checksum}}</small></details>
<div class="row"><button class="secondary" :disabled="busy" @click="decide(false)">拒绝使用日志</button>
<button :disabled="busy" @click="decide(true)">仅同意本次离线处理</button></div>
</template></div>
</article>
</section>
</template>

<style scoped>
.assistant{overflow-wrap:anywhere}
.model-text{white-space:pre-wrap;line-height:1.75;margin:12px 0}
.model-analysis{margin-bottom:16px}
h3 small{font-weight:400;font-size:13px}
.titleRow,.row,.steps,.fact{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.titleRow{margin-bottom:0;justify-content:space-between}
h2,h3,h4{margin:10px 0}h2 small{font-weight:400;font-size:13px}
.settings,.consent{border:1px solid #4383d455;border-radius:10px;padding:16px;margin-top:12px;background:#4383d408}
.question,.fact span{flex:1;min-width:180px}
.columnsAI{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:25px}
.steps span{border-radius:6px;padding:6px 9px;background:#168e7917}
.fact{padding:9px 0;border-top:1px solid #8492a733}
input,select{max-width:100%}input[type=checkbox]{width:16px;height:16px;vertical-align:middle}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}
details{margin-bottom:12px}
@media(max-width:850px){.columnsAI{grid-template-columns:1fr;gap:0}.row label{max-width:100%}.fact{align-items:flex-start}.question{width:100%}}
</style>
