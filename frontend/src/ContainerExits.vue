<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {ApiError,useSession} from './api'

type EventRow={container_id:string;at:string;ns:string;exit_code:number|null;verdict:'unexpected'|'planned'|'unknown'
  operation:string|null;operation_at:string|null;plan_start:string|null;plan_stop:string|null}
type Feed={status:'ok'|'stale'|'unavailable'|'restricted'|'partial'|'unknown';sampled_at:string|null;items:EventRow[];more:boolean}
const props=defineProps<{host:string;canReadLog:(kind:string,id:string)=>boolean}>()
const emit=defineEmits<{logs:[kind:string,id:string,at:string]}>()
const auth=useSession(), controller=new AbortController()
const feed=ref<Feed>(),busy=ref(false),error=ref(''),filter=ref(''),selected=ref('')
const labels={unexpected:'异常退出',planned:'计划内停止',unknown:'意图未知'}
const health={ok:'已接收观测',partial:'观测不完整',restricted:'读取受限',stale:'观测已过期',unavailable:'来源不可用',unknown:'尚无观测'}
const operations:Record<string,string>={kill:'发送信号',start:'启动',restart:'重启',pause:'暂停',unpause:'解除暂停',stop:'停止'}
const visible=computed(()=>feed.value?.items.filter(e=>!filter.value||e.verdict===filter.value)||[])
const key=(e:EventRow)=>e.container_id+':'+e.ns
const time=(s:string|null)=>s?new Date(s).toLocaleString('zh-CN',{hour12:false}):'未知'
let timer:number|undefined
async function refresh(){
  if(busy.value)return
  busy.value=true
  window.clearTimeout(timer)
  try{
    feed.value=await auth.api<Feed>('hosts/'+props.host+'/container-exits','GET',undefined,controller.signal)
    error.value=''
  }catch(e){
    feed.value=undefined
    selected.value=''
    error.value=e instanceof ApiError&&e.status===403?'未登记退出监测或没有读取权限。':(e as Error).message
  }finally{
    busy.value=false
    if(!controller.signal.aborted&&feed.value)timer=window.setTimeout(refresh,15000)
  }
}
onMounted(refresh)
onUnmounted(()=>{controller.abort();window.clearTimeout(timer)})
</script>

<template>
<section class="box exits">
  <div class="bar"><h3>容器退出告警</h3>
    <button class="secondary" :disabled="busy" @click="refresh">{{busy?'读取中…':'刷新退出事件'}}</button>
  </div>
  <p v-if="error" role="status">{{error}}</p>
  <template v-if="feed">
    <p :class="{danger:feed.status!=='ok'}">{{health[feed.status]}} · 最近采集 {{time(feed.sampled_at)}} · 本地时间</p>
    <div class="bar">
      <strong>最近 {{feed.items.length}} 条中有 {{feed.items.filter(e=>e.verdict==='unexpected').length}} 条警告</strong>
      <select v-model="filter" aria-label="退出分类"><option value="">全部分类</option>
        <option v-for="(text,k) in labels" :key="k" :value="k">{{text}}</option></select>
    </div>
    <p v-if="feed.more">只展示最近 50 条记录。</p>
    <p v-if="!visible.length">暂无匹配的退出记录，不能据此判断容器运行正常。</p>
    <article v-for="row in visible" :key="key(row)">
      <div class="bar">
        <b :class="{danger:row.verdict==='unexpected'}">{{row.verdict==='unexpected'?'警告 · ':''}}{{labels[row.verdict]}}</b>
        <time>{{time(row.at)}}</time><code>{{row.container_id.slice(0,12)}}</code>
        <span>退出码 {{row.exit_code??'未知'}}</span>
        <button class="secondary" @click="selected=selected===key(row)?'':key(row)">{{selected===key(row)?'收起事件':'查看退出事件'}}</button>
      </div>
      <div v-if="selected===key(row)" class="evidence">
        <p>容器 ID　<code>{{row.container_id}}</code></p>
        <p>退出时间戳（纳秒）　{{row.ns}}</p>
        <p>最近观测操作　{{row.operation?operations[row.operation]:'未知'}}<span v-if="row.operation_at"> · {{time(row.operation_at)}}</span></p>
        <p v-if="row.plan_start">计划停止窗口　{{time(row.plan_start)}} 至 {{time(row.plan_stop)}}</p>
        <p v-else>{{row.verdict==='unexpected'?'登记要求持续运行，退出时未命中计划停止窗口。':'缺少持续运行或计划停止依据。'}}</p>
        <p>操作与退出码仅供排查，不能证明故障原因或当前状态。</p>
        <button v-if="canReadLog('container',row.container_id)" @click="emit('logs','container',row.container_id,row.at)">查看退出时段日志</button>
        <p v-else>该实例暂无可用日志入口。</p>
      </div>
    </article>
  </template>
</section>
</template>

<style scoped>
.exits{overflow-wrap:anywhere}
.exits .bar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.exits h3{margin:0}
.exits p,.bar{font-size:13px}
.exits article{margin-top:14px;border-top:1px solid #8196b333;padding-top:12px}
.evidence{border-left:3px solid var(--blue);padding-left:13px}
.exits code{white-space:normal}
@media(max-width:600px){.exits article .bar{display:grid;grid-template-columns:1fr}.exits .bar{gap:8px}}
</style>
