<script setup lang="ts">
import {computed,onUnmounted,ref,watch} from 'vue'
import {Cpu} from '@element-plus/icons-vue'
import {percent} from './api'
import {rankProcesses,processStates,serviceState,type ProcessRow,type ServiceRow,type Topic,type Snapshot} from './runtime'

const props=defineProps<{load:(topic:Topic,signal:AbortSignal)=>Promise<Snapshot>;canReadLog?:(kind:string,target:string)=>boolean}>()
const emit=defineEmits<{logs:[kind:string,target:string,at:string]}>()
const busy=ref(false),error=ref(''),topic=ref<Topic>('processes'),snapshot=ref<Snapshot>()
const search=ref(''),state=ref(''),metric=ref<'cpu'|'rss'>('cpu'),limit=ref(0),page=ref(1),expanded=ref('')
const rows=computed(()=>rankProcesses((snapshot.value?.items||[]) as ProcessRow[],search.value,state.value,metric.value,limit.value))
const services=computed(()=>snapshot.value?.items as ServiceRow[]||[])
const current=computed(()=>rows.value.slice((page.value-1)*10,page.value*10))
const date=(s?:string|null)=>s?new Date(s).toLocaleString('zh-CN',{hour12:false}):'—'
const quality={valid:'—',warmup:'预热',reset:'计数重置',exited:'—'}
const errors:Record<string,string>={restricted:'来源受限，请检查读取权限与本机登记范围。',unsupported:'这台主机不支持 systemd 服务查询。',limit:'已达到扫描上限，未能生成完整快照。',unavailable:'读取器无法获取状态，请检查本机服务。'}
watch([search,state,metric,limit],()=>{page.value=1})
const controller=new AbortController()
let timer:number|undefined
function clear(){
  window.clearTimeout(timer)
  snapshot.value=undefined
  expanded.value=''
  error.value=''
  page.value=1
}
onUnmounted(()=>{controller.abort();clear()})
async function query(kind:Topic){
  if(busy.value)return
  clear()
  topic.value=kind
  busy.value=true
  try{
    const result=await props.load(kind,controller.signal)
    if(controller.signal.aborted)return
    if(result.status!=='ok'){
      error.value=errors[result.status]||'读取失败，请重试。'
      return
    }
    snapshot.value=result
    timer=window.setTimeout(()=>{clear();error.value='快照已过期，请重新查询。'},60000)
  }catch(e){error.value=(e as Error).message}
  finally{busy.value=false}
}
</script>

<template>
<section class="box runtime">
  <div class="titleRow">
    <div><h3><Cpu/>进程与系统服务</h3>
      <p v-if="snapshot">{{topic==='processes'?'进程快照':'服务快照'}} · {{date(snapshot.observed_at)}}</p>
      <p v-else>按需读取 · 仅显示已登记资源</p>
    </div>
    <div class="tools">
      <button v-for="kind in (['processes','services'] as const)" :key="kind" :disabled="busy"
        :class="{secondary:kind!==topic}" @click="query(kind)">{{busy&&topic===kind?'等待读取器…':kind==='processes'?'查询进程':'查询服务'}}</button>
    </div>
  </div>
  <p v-if="error" role="alert" class="danger">{{error}}</p>
  <template v-if="snapshot&&topic==='processes'">
    <div class="tools filters">
      <input v-model="search" placeholder="名称或 PID" aria-label="名称或 PID" maxlength="32"/>
      <select v-model="state" aria-label="进程状态"><option value="">全部状态</option>
        <option v-for="(label,key) in processStates" :key="key" :value="key">{{label}}</option>
      </select>
      <select v-model="metric" aria-label="排行指标"><option value="cpu">CPU 降序</option><option value="rss">常驻内存降序</option></select>
      <select v-model="limit" aria-label="排行范围"><option :value="0">全部可见</option>
        <option v-for="n in [5,10,20,50]" :key="n" :value="n">前 {{n}} 名</option>
      </select>
    </div>
    <p v-if="snapshot.truncated" class="danger">数量超限，只显示 CPU 和常驻内存各前 90 个实例的并集。搜索仅覆盖这些实例。</p>
    <div class="process head"><span>名称 / PID</span><span>创建时间</span><span>状态</span><span>CPU</span><span>常驻内存 / 主机占比</span></div>
    <div class="process instance" v-for="r in current" :key="r.pid+'-'+r.started">
      <div><b>{{r.name}}</b> · {{r.pid}}</div>
      <div><small>创建 </small>{{date(r.started)}}</div>
      <div>{{processStates[r.state]||r.state}}</div>
      <div><small>CPU </small>{{r.cpu==null?quality[r.quality]:percent(r.cpu)}}</div>
      <div><small>常驻内存 </small>{{r.rss==null?'—':(r.rss/1048576).toFixed(1)+' MiB'}} / {{percent(r.memory_pct)}}</div>
    </div>
    <p v-if="!current.length">{{snapshot.items.length?'没有符合条件的进程':'当前未发现匹配的可见进程'}}</p>
    <div class="foot tools"><p>单核为 100% · 首次无差分显示预热 · 前 N 名只含有效读数</p>
      <span>{{rows.length}} 个实例 · 第 {{page}} 页</span>
      <button v-if="rows.length>10" class="secondary" :disabled="page===1" @click="page--">上一页</button>
      <button v-if="rows.length>10" class="secondary" :disabled="page*10>=rows.length" @click="page++">下一页</button>
    </div>
  </template>
  <template v-if="snapshot&&topic==='services'">
    <article v-for="r in services" :key="r.name">
      <div class="unit"><b>{{r.name}}</b>
        <div><strong :class="r.active==='failed'?'danger':r.active==='active'?'online':''">{{serviceState(r)}}</strong>
          <p v-if="r.active">{{r.active}} / {{r.sub}}</p></div>
        <div>执行结果<p>{{r.result||'—'}}</p></div><div>最近变更<p>{{date(r.changed)}}</p></div>
        <button v-if="r.availability==='ok'" class="secondary" :aria-expanded="expanded===r.name" @click="expanded=expanded===r.name?'':r.name">{{expanded===r.name?'收起诊断':'查看诊断'}}</button>
      </div>
      <div v-if="expanded===r.name" class="diagnosis">
        <b>{{r.active==='failed'?'失败原因':'最近执行结果'}} · {{r.result||'暂无证据'}}</b>
        <p>主进程退出时间 {{date(r.exit_at)}}　{{r.exit_code===1?'退出码':r.exit_code?'信号':'退出状态'}} {{r.exit_status??'—'}}</p>
        <p v-if="r.active==='failed'">进入失败状态 {{date(r.changed)}}</p>
        <button v-if="canReadLog?.('service',r.name)" class="secondary"
          @click="emit('logs','service',r.name,r.active==='failed'?(r.changed||r.exit_at||snapshot.observed_at):snapshot.observed_at)">查看服务日志</button>
      </div>
    </article>
    <p>只反映采样时刻的状态。历史故障原因仍需结合同一时段的日志确认。</p>
  </template>
</section>
</template>

<style scoped>
.runtime{overflow-wrap:anywhere}
h3,.tools{display:flex;gap:9px;align-items:center;flex-wrap:wrap}
h3 svg{width:20px;color:var(--blue)}
.runtime .titleRow{margin-bottom:5px}
.runtime p,.head{font-size:13px;margin:5px 0}
.filters,article,.instance,.foot{border-top:1px solid #8196b330;padding:12px 0}
.filters,.foot{margin-top:12px}
.process,.unit{display:grid;grid-template-columns:1.1fr 1.4fr 1fr .8fr 1.5fr;align-items:center;gap:10px}
.unit{grid-template-columns:1.6fr 1fr 1fr 1.3fr auto}
.foot p{margin-right:auto}
.diagnosis{padding:14px;background:#4777c00c;border-radius:9px;margin-top:10px}
.process small{display:none}
@media(max-width:1000px){
  .process,.unit{grid-template-columns:repeat(2,minmax(0,1fr))}
  .process small{display:inline}
  .head{display:none}
  .process>div:last-child,.unit>b{grid-column:1/-1}
  .tools input{width:100%}
}
</style>
