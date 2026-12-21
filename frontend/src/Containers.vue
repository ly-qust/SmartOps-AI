<script setup lang="ts">
import {computed, onUnmounted, ref} from 'vue'
import {Box, Refresh} from '@element-plus/icons-vue'
import {ApiError, percent, useSession, type Host} from './api'

type Sample = {at:string;cpu:number|null;memory:number|null;rx:number|null;tx:number|null}
type Item = {
  id:string; name:string; image:string; digest:string; state:string; started:string|null; finished:string|null
  exit_code:number|null; ports:string[]; networks:string[]; mounts:string[]; memory_limit:number|null
  cpu_limit:number|null; sample:Sample|null
}
type Result = {state:string;status:string;items:Item[];sampled_at:string}
const props=defineProps<{host:Host;canReadLog?:(kind:string,target:string)=>boolean}>()
const emit=defineEmits<{logs:[kind:string,target:string,at:string]}>()
const auth=useSession(), busy=ref(false), result=ref<Result>(), error=ref('')
const search=ref(''), filter=ref(''), expanded=ref('')
const labels:Record<string,string>={running:'运行中',stopped:'已停止（零码）',abnormal:'非零退出',dead:'失效',unknown:'退出码未知',created:'已创建',paused:'已暂停',removing:'移除中',restarting:'重启中'}
const kind=(c:Item)=>c.state==='exited'?(c.exit_code==null?'unknown':c.exit_code===0?'stopped':'abnormal'):c.state
const visible=computed(()=>result.value?.items.filter(c=>
  (!filter.value||filter.value===kind(c))&&c.name.toLowerCase().includes(search.value.trim().toLowerCase()))??[])
const date=(s:string|null)=>s?new Date(s).toLocaleString('zh-CN',{hour12:false}):'—'
function bytes(n:number|null|undefined){
  if(n==null)return '—'
  const i=Math.min(4,Math.floor(Math.log2(Math.max(n,1))/10))
  return (n/1024**i).toFixed(i?1:0)+' '+['B','KiB','MiB','GiB','TiB'][i]
}
function duration(c:Item){
  if(!c.started || !result.value || (!c.finished && !['running','paused'].includes(c.state)))return '—'
  const s=Math.floor((Date.parse(c.finished||result.value.sampled_at)-Date.parse(c.started))/1000)
  return s<0?'—':s<60?s+' 秒':s<3600?Math.floor(s/60)+' 分钟':Math.floor(s/3600)+' 小时 '+Math.floor(s%3600/60)+' 分'
}
const controller=new AbortController()
let expiry:number|undefined
function clear(){
  result.value=undefined
  expanded.value=''
  window.clearTimeout(expiry)
}
onUnmounted(()=>{controller.abort();clear()})
async function refresh(){
  if(busy.value)return
  clear()
  busy.value=true
  error.value=''
  const path='hosts/'+props.host.id+'/containers'
  const signal=controller.signal
  try{
    const read=await auth.api<{read_id:string}>(path,'POST',{},signal)
    const until=Date.now()+42000
    while(Date.now()<until&&!signal.aborted){
      await new Promise(resolve=>setTimeout(resolve,900))
      const data=await auth.api<Result>(path+'/'+read.read_id,'GET',undefined,signal)
      if(signal.aborted)return
      if(['queued','running'].includes(data.state))continue
      if(data.state!=='succeeded')break
      if(data.status!=='ok'){
        error.value=data.status==='restricted'?'容器来源受限，请核对读取权限。':data.status==='stale'?'快照陈旧，请检查导出器。':'Docker 来源不可用，请检查读取器。'
        return
      }
      result.value=data
      expiry=window.setTimeout(()=>{clear();error.value='快照已过期，请重新查询。'},60000)
      return
    }
    error.value='未取得有效快照，请检查读取器或重新查询。'
  }catch(e){
    error.value=e instanceof ApiError && e.status===403?'该主机未配置容器来源或当前账号无权读取。':(e as Error).message
  }finally{busy.value=false}
}
</script>

<template>
<section class="box containers">
  <div class="titleRow">
    <div><h3><Box/>Docker 容器</h3>
      <p>{{result?host.name+' · 快照 '+date(result.sampled_at):'只读查询 · 仅显示已授权的容器'}}</p>
    </div>
    <button :disabled="busy" @click="refresh"><Refresh/>{{busy?'等待读取器…':result?'刷新快照':error?'重新查询':'查询容器'}}</button>
  </div>
  <p v-if="error" role="alert" class="danger">{{error}}</p>
  <template v-if="result">
    <p v-if="result.items.some(c=>c.state==='exited'||c.state==='dead')">快照只显示退出状态，是否计划内停止请核对退出事件。</p>
    <div class="tools">
      <input v-model="search" aria-label="容器名称" placeholder="搜索容器名称" maxlength="128"/>
      <select v-model="filter" aria-label="容器状态"><option value="">全部状态</option>
        <option v-for="(name,key) in labels" :key="key" :value="key">{{name}}</option>
      </select>
      <strong>显示 {{visible.length}} / {{result.items.length}}</strong>
    </div>
    <p v-if="!visible.length">{{result.items.length?'没有符合条件的容器':'已授权范围内未找到容器'}}</p>
    <article v-for="c in visible" :key="c.id">
      <div class="summary">
        <div><b>{{c.name}}</b><small>{{c.image}}</small><code>{{c.id.slice(0,12)}}</code></div>
        <div><b :class="kind(c)==='running'?'online':kind(c)==='abnormal'?'danger':''">{{labels[kind(c)]}}</b><small>运行 {{duration(c)}}</small></div>
        <div><small>CPU</small><b>{{percent(c.sample?.cpu)}}</b></div>
        <div><small>内存</small><b>{{bytes(c.sample?.memory)}}</b></div>
        <div><small>网络收 / 发</small><b>{{bytes(c.sample?.rx)}} / {{bytes(c.sample?.tx)}}</b></div>
        <button class="secondary" :aria-expanded="expanded===c.id" @click="expanded=expanded===c.id?'':c.id">{{expanded===c.id?'收起':'查看详情'}}</button>
      </div>
      <p>端口　{{c.ports.join(' · ')||'未报告映射'}}</p>
      <div v-if="expanded===c.id" class="details">
        <div><small>容器 ID</small><code>{{c.id}}</code></div>
        <div><small>镜像摘要</small><code>{{c.digest}}</code></div>
        <div><small>网络</small>{{c.networks.join(' · ')||'—'}}</div>
        <div><small>挂载类型 / 容器内路径 / 权限</small>{{c.mounts.join(' · ')||'—'}}</div>
        <div><small>CPU / 内存限制</small>{{c.cpu_limit==null?'未设配额':c.cpu_limit+' 核'}} / {{c.memory_limit==null?'未设上限':bytes(c.memory_limit)}}</div>
        <div><small>资源采样</small>{{c.sample?date(c.sample.at):'无有效读数'}}</div>
        <div><small>最近启动</small>{{date(c.started)}}</div>
        <div><small>退出时间 / 退出码</small>{{date(c.finished)}} / {{c.exit_code??'—'}}</div>
        <div v-if="canReadLog?.('container',c.id)"><button class="secondary"
          @click="emit('logs','container',c.id,c.finished||result.sampled_at)">查看容器日志</button></div>
      </div>
    </article>
    <p>CPU 以单核为 100% · 内存含缓存 · 网络为接口累计字节 · — 表示无读数</p>
  </template>
</section>
</template>

<style scoped>
.containers{overflow-wrap:anywhere}
.containers h3,.tools{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.containers svg{width:19px;height:19px}
.containers h3 svg{color:var(--blue)}
.containers p,.containers small{display:block;margin:5px 0;font-size:13px}
.containers .titleRow{margin-bottom:4px}
.tools,article{margin-top:14px;padding-top:14px;border-top:1px solid #8196b333}
.tools strong{margin-left:auto}
.summary,.details{display:grid;align-items:center;gap:14px;grid-template-columns:1.5fr 1fr .7fr .9fr 1.3fr auto}
.details{background:#4777c00c;padding:16px;border-radius:10px;margin-top:14px;grid-template-columns:repeat(2,minmax(0,1fr))}
.containers code{font-size:12px}
@media(max-width:1050px){.summary{grid-template-columns:repeat(2,minmax(0,1fr))}.details{grid-template-columns:1fr}.tools input{width:100%}}
</style>
