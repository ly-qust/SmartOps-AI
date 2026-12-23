<script setup lang="ts">
import {computed,ref,watch,onBeforeUnmount,nextTick} from 'vue'
import {useRoute} from 'vue-router'
import {useSession} from './api'
import {labels,type History} from './sites'
import LogEvidence from './LogEvidence.vue'
import Assistant from './Assistant.vue'

type Context={id:number;name:string;location:string;version:number;fired:string;first:string;recovered:string|null;
  start:string;end:string;hosts:{name:string;id:string}[]}
type Check=History['items'][number]&{ref:string;log:null|{ref:string;outcome:string;upstream:number|null;at:string|null}}
type Sample={ref:string;at:string;batch:string;stale:boolean;interval:number;cpu:number|null;memory:number|null;cpu_quality:string;memory_quality:string}
type Packet=Context&{host_id:string;source:string|null;at:string;verified:string|null;near:string|null;checks:Check[];samples:Sample[];
  checks_limited:boolean;samples_limited:boolean}

const route=useRoute(),session=useSession()
const ctx=ref<Context>(),data=ref<Packet>(),busy=ref(false),error=ref(''),dialog=ref<HTMLDialogElement>()
const selected=ref('')
const zone=Intl.DateTimeFormat().resolvedOptions().timeZone
const date=(s:string)=>new Date(s).toLocaleString('zh-CN',{hour12:false})
const quality:Record<string,string>={warmup:'预热',missing:'缺测',unsupported:'不支持',reset:'重置',denied:'无权'}
const outcomes:Record<string,string>={unique:'唯一匹配',candidate:'不确定候选关联',conflict:'标识冲突',empty:'未命中',
  no_response:'无响应',rotated:'日志轮转',truncated:'读取不完整',timeout:'读取超时',restricted:'来源受限',invalid:'格式不符',unavailable:'不可用'}
const percent=(v:number|null,q:string)=>v===null?quality[q]||'缺测':v.toFixed(2)+'%'
const source=computed(()=>data.value?.source?{host_id:data.value.host_id,source:data.value.source}:undefined)
const check=computed(()=>data.value?.checks.find(c=>c.ref===data.value?.verified||c.log?.ref===data.value?.verified))
const sample=computed(()=>data.value?.samples.find(p=>p.ref===data.value?.verified))
const missing=computed(()=>data.value?.samples.filter(p=>p.cpu===null||p.memory===null).length)
const near=computed(()=>data.value?.samples.find(p=>p.ref===data.value?.near))
const host=computed(()=>ctx.value?.hosts.find(h=>h.id===data.value?.host_id))
let controller:AbortController|undefined
// 切换主机、路由或回查失败都清掉旧数据。回查不用页面缓存拼接详情。
async function load(id='',citation=''){
  if(!citation)selected.value=''
  controller?.abort()
  controller=new AbortController()
  const signal=controller.signal
  const path='alerts/'+route.params.aid+'/evidence'
  busy.value=true;error.value='';data.value=undefined;dialog.value?.close()
  try{
    if(!id){
      ctx.value=undefined
      const context=await session.api<Context>(path,'GET',undefined,signal)
      if(signal.aborted)return
      ctx.value=context
      if(context.hosts.length!==1)return
      id=context.hosts[0].id
    }
    const params=new URLSearchParams({host_id:id})
    if(citation)params.set('ref',citation)
    const result=await session.api<Packet>(path+'?'+params,'GET',undefined,signal)
    if(signal.aborted)return
    if(result.host_id!==id||result.verified!==(citation||null))throw Error()
    ctx.value=result;data.value=result;selected.value=id
    if(citation){
      await nextTick()
      if(!signal.aborted)dialog.value?.showModal()
    }
  }catch{
    if(!signal.aborted){
      ctx.value=undefined
      error.value='证据不可用或授权已变化，请重新读取告警范围。'
    }
  }finally{if(!signal.aborted)busy.value=false}
}
watch(()=>route.params.aid,()=>void load(),{immediate:true})
onBeforeUnmount(()=>controller?.abort())
function verify(key:string){if(data.value)void load(data.value.host_id,key)}
</script>

<template>
<main class="diagnostic">
<div class="titleRow"><div>
<router-link :to="{path:'/alerts',query:{aid:route.params.aid}}">‹ 返回告警 #{{route.params.aid}}</router-link>
<h1>本地诊断</h1></div>
<button class="secondary" :disabled="busy" @click="load(data?.host_id)">刷新证据</button></div>
<div v-if="error" class="dataWarning failure" role="alert">{{error}}<button @click="load()">重试</button></div>
<section v-if="ctx" class="box context">
<div class="titleRow"><h2>{{ctx.name}} · #{{ctx.id}}</h2><span class="badge">外部模型未启用 · 仅本地查证</span></div>
<p>{{ctx.location}}　·　规则 v{{ctx.version}}　·　触发于 {{date(ctx.fired)}}</p>
<p>{{date(ctx.start)}} 至 {{date(ctx.end)}}　{{zone}} · 不含结束时刻</p>
<small v-if="data&&Date.parse(data.at)<Date.parse(ctx.end)">窗口尚未结束，仅展示读取时已有的记录。可稍后刷新。</small>
<small v-if="Date.parse(ctx.first)<Date.parse(ctx.start)">首次异常早于本窗口，完整历史请返回告警页回看。</small>
<div class="titleRow">
<label v-if="ctx.hosts.length>1">关联主机　
<select aria-label="诊断主机" :disabled="busy" :value="data?.host_id||''" @change="load(($event.target as HTMLSelectElement).value)">
<option disabled value="">请选择一台主机</option>
<option v-for="h in ctx.hosts" :key="h.id" :value="h.id">{{h.name}}</option></select></label>
<b v-else-if="ctx.hosts.length">{{ctx.hosts[0].name}}</b>
<span v-else>无可见关联主机。请核对网站绑定和主机读取权限，未查询证据。</span>
<button v-if="data" class="secondary" @click="verify('alert:'+ctx.id)">回查告警</button></div>
</section>
<p v-if="busy" role="status">正在核对授权和记录…</p>
<Assistant v-if="ctx&&selected" v-show="!!data" :key="ctx.id+selected" :aid="ctx.id" :host="selected" @verify="verify"/>
<template v-if="data">
<div class="grid">
<section class="box"><h3>E1　故障段检查 · {{data.checks.length}} 条</h3>
<p>仅含同位置、同版规则下本次事件的检查。</p>
<p v-if="!data.checks.length">窗内没有对应检查，无法判断响应。</p>
<p v-if="data.checks_limited">仅展示最早 200 条。</p>
<div class="rows">
<div class="line" v-for="r in data.checks" :key="r.ref">
<div><b :class="{bad:r.decision==='fail'}">{{labels[r.decision]}} · {{r.attempts.at(-1)?.status??labels[r.reason]??'无响应'}}</b>
<small>{{date(r.scheduled_at)}} · {{r.attempts.length}} 次尝试</small>
<small v-if="r.late||r.gap_count>1">迟到或存在调度缺口</small></div>
<button class="secondary" @click="verify(r.ref)">检查 #{{r.id}}</button></div></div>
</section>
<section class="box"><h3>E2　访问日志</h3>
<p v-if="!source">无可用的授权入口来源，无法确认上游状态。</p>
<template v-else>
<p>{{source.source}} · 仅唯一匹配可确认同一请求。</p>
<p v-if="!data.checks.length">没有可关联的检查。</p>
<div class="rows">
<div v-for="r in data.checks" :key="r.ref" class="line">
<div>检查 #{{r.id}} · {{r.log?outcomes[r.log.outcome]||'未验证':'未核对'}}
<small v-if="r.log?.outcome==='unique'">上游 {{r.log.upstream??'无证据'}}</small></div>
<button class="secondary" @click="verify(r.log?.ref||r.ref)">{{r.log?'回查日志':'查看检查'}}</button>
</div></div></template></section>
<section class="box"><h3>E3　主机采样 · {{data.samples.length}} 点</h3>
<p v-if="!data.samples.length">窗内无采样，无法判断 CPU 和内存负载。</p>
<template v-else>
<p v-if="!near" class="caution">触发时及此前 3 个采样周期内未找到采样，无法判断当时负载。</p>
<p v-else>触发前最近采样（含触发时刻）· CPU {{percent(near.cpu,near.cpu_quality)}} · 内存 {{percent(near.memory,near.memory_quality)}}</p>
<p>{{missing}} 点指标不全。仅反映采样时刻，不能排除间隙峰值。</p>
<p v-if="data.samples_limited">仅展示最早 1000 点。</p>
<div class="rows">
<div class="line" v-for="p in data.samples" :key="p.ref">
<div><b>CPU {{percent(p.cpu,p.cpu_quality)}}　内存 {{percent(p.memory,p.memory_quality)}}</b>
<small>{{date(p.at)}} · {{p.stale?'读取时已过期':'读取时未过期'}}</small></div>
<button class="secondary" @click="verify(p.ref)">回查采样</button></div></div></template></section>
<section class="box"><h3>E4　证据范围</h3>
<p>{{host?.name}} · 仅核对所选主机与网站的时间关联。</p>
<p>未查应用日志。检查失败或同时出现资源峰值，均不足以确认应用根因。</p>
<div class="line"><small>读取于 {{date(data.at)}}</small>
<button class="secondary" @click="verify('scope:'+data.id+':'+data.host_id)">回查范围</button></div>
</section></div>
<dialog ref="dialog" aria-label="证据回查">
<div class="titleRow"><h2>证据回查</h2><button class="secondary" @click="dialog?.close()">关闭</button></div>
<p>{{data.name}} · {{host?.name}} · {{zone}}</p>
<template v-if="check">
<h3>检查 #{{check.id}} · {{date(check.scheduled_at)}}</h3>
<p>{{labels[check.decision]}} · {{labels[check.reason]||check.reason}} · {{data.location}}</p>
<p v-for="(a,i) in check.attempts" :key="a.request_id">{{i===check.attempts.length-1?'最终尝试':'尝试 '+(i+1)}} · {{a.status??labels[a.reason]}} · {{a.ms}} ms<small>{{a.request_id}}</small></p>
<p v-if="check.log">{{outcomes[check.log.outcome]||'未验证'}}<template v-if="check.log.at"> · {{date(check.log.at)}} · 上游 {{check.log.upstream??'无证据'}}</template></p>
<LogEvidence v-if="source&&check.final_request_id" :source="source" :row="check"/>
</template>
<template v-else-if="sample"><h3>{{date(sample.at)}} · 每 {{sample.interval}} 秒</h3>
<p>CPU {{percent(sample.cpu,sample.cpu_quality)}} · 内存 {{percent(sample.memory,sample.memory_quality)}}</p>
<p>采样批次 {{sample.batch}}</p><p v-if="sample.stale">读取时已过期，不代表实时负载。</p></template>
<template v-else-if="data.verified?.startsWith('alert:')"><h3>告警 #{{data.id}} · 规则 v{{data.version}}</h3>
<p>首次异常 {{date(data.first)}}</p><p>触发 {{date(data.fired)}}</p>
<p>{{data.recovered?'确认恢复 '+date(data.recovered):'尚未确认恢复'}}</p></template>
<template v-else><h3>检查与采样范围</h3><p>{{date(data.start)}} 至 {{date(data.end)}} · 不含结束时刻</p>
<p>探测位置 {{data.location}} · 访问日志 {{data.source||'无可用授权来源'}}</p>
<p>未查询应用日志，未向模型发送数据。</p></template>
</dialog>
</template>
</main>
</template>

<style scoped>
.diagnostic{display:grid;gap:16px;overflow-wrap:anywhere;min-width:0}
.diagnostic .titleRow{margin-bottom:6px}
.context small{margin:6px 0 14px}
.caution{border-left:3px solid #de922b;padding:8px 12px;background:#de922b10}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.context{border-left:4px solid var(--blue)}
h1,h2,h3{margin:5px 0 10px}
.badge{padding:6px 12px;border-radius:18px;background:#12857516;color:#118572}
.rows{max-height:315px;overflow:auto}
.line{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:13px 0;border-top:1px solid #8190a633}
.line button{flex-shrink:0}
small{display:block;opacity:.8;margin-top:5px;font-size:13px}
.bad{color:#dc582c}
dialog{width:min(520px,94vw);border:0;border-radius:14px;padding:22px;color:inherit;background-color:white;overflow-wrap:anywhere}
.darkMode .badge{color:#61dcc9}
.darkMode dialog{background-color:#192d44}
dialog::backdrop{background:#0b234977}
@media(max-width:900px){.grid{grid-template-columns:1fr}.line{flex-wrap:wrap}.diagnostic{grid-template-columns:minmax(0,1fr)}select{max-width:100%}}
</style>
