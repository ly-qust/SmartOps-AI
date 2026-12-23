<script setup lang="ts">
import {ref,computed,watch,onBeforeUnmount,defineAsyncComponent} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {Refresh,Plus} from '@element-plus/icons-vue'
import {ElMessageBox} from 'element-plus'
import {useSession,ApiError,statuses,type Identity,type Point} from './api'
import {labels,collect,type Site,type History,type Incident,type Detail} from './sites'
import SiteSettings from './SiteSettings.vue'
import LogEvidence from './LogEvidence.vue'

const Trend=defineAsyncComponent(()=>import('./Trend.vue'))
const auth=useSession(),route=useRoute(),router=useRouter()
const alertView=computed(()=>route.name==='alerts')
const sites=ref<Site[]>([]),site=ref<Site>(),episodes=ref<Incident[]>([]),incident=ref<Incident>()
const detail=ref<Detail>(),history=ref<History>(),points=ref<Point[]>([])
const mode=ref<'create'|'grant'|'rule'|'mail'>(),note=ref(''),error=ref(''),busy=ref(false),saving=ref(false)
const host=ref(''),anchor=ref(0),cursor=ref(0),next=ref<number|null>(),cursors=ref<number[]>([])
const metric=ref('usage'),nic=ref(''),when=ref('')
const minutes=ref(60)
const devices=ref<string[]>([])
const lines=computed(()=>metric.value==='net'?[['接收','rx_bytes_s',nic.value],['发送','tx_bytes_s',nic.value]]:
  metric.value==='load'?[['1 分钟','load_1'],['5 分钟','load_5'],['15 分钟','load_15']]:
  [['CPU','cpu_pct'],['内存','mem_pct'],['根盘','fs_pct','/']])
const changed:Record<string,string>={binding:'绑定变化',filesystem:'根盘变化',capacity:'容量变化'}
const changes=computed(()=>points.value.filter(p=>p.changes?.length))
const zone=Intl.DateTimeFormat().resolvedOptions().timeZone
const date=(s?:string|null)=>s?new Date(s).toLocaleString('zh-CN',{hour12:false}):'—'
const link=(id:string)=>({path:'/sites',query:{id}})
const filterText=ref('')
const lastCheck=computed(()=>history.value?.items.at(-1))
const counts=computed(()=>['ok','fail','unknown'].map(k=>({state:k,count:sites.value.filter(s=>(s.stale?'unknown':s.state)===k).length})))
const currentHost=computed(()=>history.value?.hosts.find(h=>h.id===host.value))
let controller:AbortController|undefined
function clear(){
  sites.value=[];site.value=undefined;incident.value=undefined;episodes.value=[]
  detail.value=undefined;history.value=undefined;points.value=[];note.value='';mode.value=undefined;host.value=''
  nic.value='';metric.value='usage';devices.value=[];when.value=''
}
async function load(){
  controller?.abort()
  controller=new AbortController()
  const signal=controller.signal
  const get=<T,>(url:string)=>auth.api<T>(url,'GET',undefined,signal)
  busy.value=true;error.value=''
  try{
    const me=await get<Identity>('session')
    if(signal.aborted||!auth.user)return
    if(me.csrf!==auth.user.csrf||me.role!==auth.user.role){
      clear();auth.user=me;throw new Error('会话发生变化，请重新读取')
    }
    const all=await collect<Site>(p=>get(p),'probes')
    const list=alertView.value?await get<{items:Incident[];next_cursor:number|null}>('alerts'+(cursor.value?'?before='+cursor.value:'')):undefined
    let current=route.query.aid?list?.items.find(i=>String(i.id)===route.query.aid):list?.items[0]
    if(alertView.value&&route.query.aid&&!current){
      current=(await get<{items:Incident[]}>('alerts?aid='+encodeURIComponent(String(route.query.aid)))).items[0]
    }
    if(alertView.value&&route.query.aid&&!current)throw new ApiError(404,'告警不可用')
    const selected=alertView.value?all.find(p=>p.id===current?.pid):route.query.id?all.find(p=>p.id===route.query.id):all[0]
    if(signal.aborted)return
    if(current?.id!==incident.value?.id||selected?.id!==site.value?.id){
      clear();anchor.value=0
    }
    sites.value=all;site.value=selected;episodes.value=list?.items||[]
    if(mode.value==='rule'&&!selected?.rights.includes('configure'))mode.value=undefined
    next.value=list?.next_cursor;incident.value=current
    if(!selected)return
    const focus=anchor.value||(current?Date.parse(current.fired_at)+minutes.value*30000:Date.now())
    const stop=focus
    const query=new URLSearchParams({start:new Date(stop-minutes.value*60000).toISOString(),end:new Date(stop).toISOString()})
    const [timeline,record]=await Promise.all([get<History>('checks?pid='+selected.id+'&'+query),
      current?get<Detail>('alerts/'+current.id):Promise.resolve(undefined)])
    const selectedHost=timeline.hosts.find(h=>h.id===host.value)||timeline.hosts[0]
    if(selectedHost?.id!==host.value)nic.value=''
    if(nic.value)query.set('device',nic.value)
    const metrics=selectedHost?await get<{items:Point[];interfaces:string[]}>('hosts/'+selectedHost.id+'/metrics?'+query):undefined
    if(signal.aborted)return
    detail.value=record;history.value=timeline;host.value=selectedHost?.id||'';points.value=metrics?.items||[]
    devices.value=metrics?.interfaces||[]
  }catch(e){
    if(signal.aborted)return
    clear()
    error.value=e instanceof ApiError&&e.status===404?'网站接口或授权不可用，请核对后端版本及权限':(e as Error).message
  }finally{if(!signal.aborted)busy.value=false}
}
watch(alertView,()=>{filterText.value=''})
watch(()=>route.fullPath,()=>{clear();anchor.value=0;void load()},{immediate:true})
const timer=setInterval(()=>{if(!document.hidden&&!saving.value&&!busy.value)void load()},10000)
onBeforeUnmount(()=>{clearInterval(timer);controller?.abort()})
function shift(n:number){
  if(!history.value)return
  anchor.value=Date.parse(history.value.end)+n*minutes.value*60000
  history.value=undefined;points.value=[];void load()
}
function page(back:boolean){
  if(back) cursor.value=cursors.value.pop()||0
  else {cursors.value.push(cursor.value);cursor.value=next.value!}
  clear();if(route.query.aid)void router.replace('/alerts');else void load()
}
function saved(id:string){
  mode.value=undefined
  if(site.value?.id!==id)void router.push(link(id))
  else void load()
}
async function act(action:string){
  const id=incident.value?.id,content=note.value.trim()
  if(!content||!id||saving.value)return
  if(action==='close'){
    try{await ElMessageBox.confirm('网站仍将继续探测。只有连续成功达标才会判定恢复。','关闭本次人工处理',{confirmButtonText:'确认关闭',cancelButtonText:'取消'})}catch{return}
  }
  if(incident.value?.id!==id)return
  saving.value=true
  try{
    await auth.api('alerts/'+id+'/'+action,'POST',{note:content})
    note.value='';await load()
  }catch(e){clear();error.value=(e as Error).message}finally{saving.value=false}
}
</script>
<template>
<section class="sites">
<div class="titleRow"><div><h1>{{alertView?'告警中心':'网站监控'}}</h1>
<p>HTTP(S) · {{zone}}　每 10 秒刷新</p></div>
<div class="actions">
  <button class="secondary" :disabled="busy" @click="load"><Refresh/>{{busy?'读取中':'刷新'}}</button>
  <button v-if="!alertView&&auth.user?.role==='admin'" @click="mode='create'"><Plus/>添加网站</button>
</div></div>
<div v-if="error" class="dataWarning failure" role="alert">{{error}}<button @click="load">重试</button></div>
<template v-else>
<div class="summary">
  <div v-for="c in counts" :key="c.state" class="box"><span :class="c.state">●</span> 网站{{labels[c.state]}} <b>{{c.count}}</b></div>
  <router-link class="box" to="/alerts">活动故障 <b>{{sites.filter(s=>s.active_id).length}}</b></router-link>
</div>
<div class="columns">
<div class="box catalog">
<input aria-label="筛选当前列表" type="search" placeholder="按名称筛选本页" v-model.trim="filterText">
<h3>{{alertView?'事件记录':'授权网站'}}</h3>
<p v-if="busy&&!sites.length">正在加载…</p>
<p v-if="filterText && !(alertView?episodes:sites).some(row=>row.name.includes(filterText))">本页无匹配结果 <button class="secondary" @click="filterText=''">清空筛选</button></p>
<template v-if="alertView">
<router-link v-for="a in episodes.filter(a=>a.name.includes(filterText))" :key="a.id" :class="{chosen:a.id===incident?.id}" :to="{path:'/alerts',query:{aid:a.id}}">
 <b>{{a.name}} · #{{a.id}}</b><span :class="a.recovered_at?'ok':'fail'">{{a.recovered_at?'已恢复':'故障持续'}} · {{labels[a.handling]}}</span>
 <small>{{date(a.fired_at)}} · {{labels[a.level]}}</small>
</router-link>
<div class="actions"><button v-if="cursors.length" :disabled="busy" @click="page(true)">上一页</button><button v-if="next" :disabled="busy" @click="page(false)">下一页</button></div>
</template>
<template v-else>
<router-link v-for="s in sites.filter(s=>s.name.includes(filterText))" :key="s.id" :class="{chosen:s.id===site?.id}" :to="link(s.id)">
  <b>{{s.name}}</b><span :class="s.state">● {{labels[s.state]}} · {{s.location}}</span>
  <small>{{s.active_id?'活动故障 #'+s.active_id:'无活动故障'}} · {{s.rule.interval_s}} 秒</small>
</router-link>
</template>
</div>
<p v-if="!site" class="box">{{busy?'正在核对权限…':alertView?'暂无可见告警':'暂无可见网站，请由管理员登记并授权。'}}</p>
<div v-else class="stack">
<section v-if="incident&&detail" class="box">
<div class="titleRow"><h2>{{incident.name}} · #{{incident.id}}</h2>
 <b :class="incident.recovered_at?'ok':'fail'">{{incident.recovered_at?'已恢复':'故障持续'}} · {{labels[incident.handling]}}</b></div>
<p>{{labels[incident.level]}} · {{incident.location}} · 规则 v{{incident.version}}　<router-link :to="link(site.id)">查看网站</router-link></p>
<div class="facts">
<div>首次异常<b>{{date(incident.first_at)}}</b></div><div>触发<b>{{date(incident.fired_at)}}</b></div>
<div>恢复首点<b>{{date(incident.good_at)}}</b></div><div>确认恢复<b>{{date(incident.recovered_at)}}</b></div>
</div>
<div class="diagnose"><router-link :to="{name:'evidence',params:{aid:incident.id}}">本地诊断 · 联查证据 →</router-link>
<span>核对触发检查、主机负载与日志，向告警助手追问</span></div>
<h3>通知与人工处理</h3>
<p v-if="!detail.mail.length">本次事件未启用邮件</p>
<p v-for="m in detail.mail" :key="m.transition_name">{{labels[m.transition_name]}}邮件 · {{labels[m.state]}} · 尝试 {{m.attempts}} 次　{{m.reason?labels[m.reason]:''}}</p>
<div class="record" v-for="(e,i) in detail.events" :key="i"><small>{{date(e.occurred_at)}}</small><b>{{e.actor||'系统'}} · {{labels[e.action]}}</b><span>{{e.note}}</span></div>
<form v-if="incident.handling!=='closed'&&site.rights.some(a=>['ack','note','close'].includes(a))" class="formRow" @submit.prevent>
<input v-model="note" aria-label="处理说明" placeholder="处理说明或关闭原因，必填" maxlength="512">
<template v-for="a in ['ack','note','close']" :key="a">
<button v-if="site.rights.includes(a)&&(a!=='ack'||incident.handling==='open')" type="button" :class="{secondary:a!=='ack'}" :disabled="!note.trim()||saving" @click="act(a)">{{labels[a]}}</button>
</template></form>
</section>
<section v-else-if="!alertView" class="box">
<div class="titleRow"><h2>{{site.name}}</h2><b :class="site.state">● {{site.stale?'调度缺测':labels[site.state]}}</b></div>
<div v-if="lastCheck" class="readings">
  <span>窗口末次 HTTP<b>{{lastCheck.attempts.at(-1)?.status??'—'}}</b></span>
  <span>末次响应时间<b>{{lastCheck.attempts.at(-1)?.ms==null?'—':lastCheck.attempts.at(-1)?.ms+' ms'}}</b></span>
  <span>计划检查时间<b>{{date(lastCheck.scheduled_at)}}</b></span>
</div>
<p>{{site.location}} / {{site.endpoint}}　每 {{site.rule.interval_s}} 秒 · 超时 {{site.rule.timeout_s}} 秒 · 最多重试 {{site.rule.retries}} 次</p>
<p>正常码 {{site.rule.codes.join(' / ')}}　连续 {{site.rule.failures}} 次失败触发{{labels[site.rule.level]}}，连续 {{site.rule.successes}} 次成功恢复</p>
<p>规则 v{{site.version}} · 最近判定 {{date(site.last_at)}} · 连续 {{site.streak}} 次　邮件 {{site.mail_enabled?'已启用':'未启用'}}</p>
<p v-if="site.state==='fail'&&!site.active_id" class="fail">待触发 · 首次异常 {{date(site.since_at)}}</p>
<p v-if="site.state==='ok'&&site.active_id">待恢复 · 连续成功 {{site.streak}} / {{site.rule.successes}}</p>
<div class="formRow">
<button v-if="site.rights.includes('configure')" class="secondary" @click="mode='rule'">配置规则</button>
<template v-if="auth.user?.role==='admin'">
<button class="secondary" @click="mode='grant'">网站授权</button>
<button class="secondary" @click="mode='mail'">邮件通知</button></template>
<router-link v-if="site.active_id" :to="{path:'/alerts',query:{aid:site.active_id}}">活动故障 #{{site.active_id}} ›</router-link>
</div>
</section>
<template v-if="history">
<section class="box">
<div class="titleRow"><h3>同窗回看</h3><div class="actions">
<select aria-label="时窗" :disabled="busy" v-model.number="minutes" @change="anchor=0;load()"><option v-for="n in [5,15,60]" :key="n" :value="n">{{n}} 分钟</option></select>
<button class="secondary" :disabled="busy" @click="shift(-1)">前一窗</button>
<button class="secondary" :disabled="busy||Date.parse(history.end)>=Date.now()-1000" @click="shift(1)">后一窗</button>
<button class="secondary" @click="anchor=0;load()">{{incident?'触发时段':'最近时段'}}</button>
<button v-if="incident?.recovered_at" class="secondary" @click="anchor=Date.parse(incident.recovered_at)+minutes*30000;load()">恢复时段</button>
</div></div>
<p>{{date(history.start)}} 至 {{date(history.end)}} · {{zone}} · 不含结束时刻</p>
<form class="formRow" @submit.prevent="anchor=Date.parse(when)+minutes*60000;load()">
<input type="datetime-local" aria-label="回看起点" v-model="when" required>
<button class="secondary" :disabled="busy||!when">从此回看</button>
</form>
<div class="formRow" v-if="currentHost"><select aria-label="关联主机" v-model="host" :disabled="busy" @change="points=[];nic='';load()">
<option v-for="h in history.hosts" :key="h.id" :value="h.id">{{h.name}}</option></select>
<select aria-label="指标" v-model="metric"><option value="usage">资源使用率</option><option value="load">平均负载</option><option value="net">网卡速率</option></select>
<select v-if="metric==='net'" aria-label="网卡" v-model="nic" @change="points=[];load()">
  <option value="">选择网卡</option><option v-if="nic&&!devices.includes(nic)" :value="nic">{{nic}} · 缺失</option>
  <option v-for="d in devices" :key="d">{{d}}</option>
</select>
<span>当前心跳状态 · {{statuses[currentHost.status]}}</span><small>SmartOps Agent · 采集时间</small></div>
<p v-else>无可见关联主机</p>
<p v-if="metric==='net'&&!nic">请选择该时间段内的网卡</p>
<Trend v-else-if="points.length" :points="points" :start="history.start" :end="history.end" :lines="lines" :unit="metric==='usage'?'%':metric==='net'?' B/s':''"/>
<p v-else-if="currentHost">此时段无主机采样</p>
<p v-for="p in changes" :key="p.batch_id">{{date(p.sampled_at)}} · {{p.changes?.map(c=>changed[c]).join(' / ')}}</p>
</section>
<section class="box">
<h3>检查时间线 · {{history.items.length}} 条</h3>
<p v-if="history.gap_until" class="danger">前窗调度缺口延续至 {{date(history.gap_until)}}</p>
<p v-if="!history.items.length">此时段没有检查记录</p>
<div class="strip"><i v-for="r in history.items" :key="r.id" :class="r.decision" :title="date(r.scheduled_at)+' '+labels[r.decision]"></i></div>
<div class="scroll"><details v-for="r in [...history.items].reverse()" :key="r.id">
<summary>{{date(r.scheduled_at)}}　<b :class="r.decision">{{labels[r.decision]}}</b> · {{r.attempts.at(-1)?.status??labels[r.reason]??'—'}}　{{r.attempts.at(-1)?.ms??'—'}} ms
<span v-if="r.late">{{r.late==='history'?'迟到 · 仅历史':'超窗拒收'}}</span>
<span v-if="r.gap_count>1">缺测 {{r.gap_count}} 个时隙</span></summary>
<p v-if="r.incident_id && r.phase"><router-link :to="{path:'/alerts',query:{aid:r.incident_id}}">事件 #{{r.incident_id}} · {{labels[r.phase]}}</router-link></p>
<p>检查 #{{r.id}} · 规则 v{{r.version}} · {{labels[r.reason]}} · 接收 {{date(r.received_at)}}<template v-if="r.log_ref"> · 已核对上游 {{r.upstream_status??'无证据'}}</template></p>
<p v-for="(a,i) in r.attempts" :key="a.request_id">{{i+1===r.attempts.length?'最终':'尝试 '+(i+1)}} · {{labels[a.reason]}} · {{a.status??'—'}} · {{a.ms}} ms · {{a.request_id}}</p>
<LogEvidence v-if="history.source && r.final_request_id" :key="history.source.source+history.source.host_id+r.id" :source="history.source" :row="r"/>
</details></div>
</section>
</template>
</div>
</div>
</template>
<SiteSettings v-if="mode" :mode="mode" :site="mode==='create'?undefined:site" @close="mode=undefined" @saved="saved"/>
</section>
</template>
<style scoped>
.diagnose{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:16px 0;padding:12px;background:#2587cc12;border-radius:10px}
.diagnose a{padding:10px 14px;border-radius:7px;color:white;background:#1864b6;font-weight:600}
.sites{overflow-wrap:anywhere}
.summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.summary b{display:block;font-size:26px;margin-top:9px}
.stack,.catalog{display:grid;gap:14px;align-content:start;min-width:0}
.catalog{align-self:start}
.catalog a{display:grid;gap:7px;color:inherit;padding:14px;border:1px solid #8596aa42;border-radius:10px}
.catalog a.chosen{background:#3e86fb10;border-color:#408bf6}
.ok{color:#13977e}.fail{color:#db5336}.unknown{color:#91a2ba}
.strip{display:flex;gap:2px;margin:18px 0}
.strip i{height:15px;flex:1;border-radius:3px;background:#9cabc4;min-width:0}
.strip .ok{background:#13b790}.strip .fail{background:#ef6c54}
.scroll{max-height:390px;overflow:auto}
summary{cursor:pointer;padding:12px 0;border-top:1px solid #8596aa40}
@media(max-width:850px){.summary{grid-template-columns:repeat(2,minmax(0,1fr))}.catalog{max-height:260px;overflow:auto}.strip{gap:0}.catalog a{padding:9px}}
</style>
