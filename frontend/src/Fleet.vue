<script setup lang="ts">
import {computed,defineAsyncComponent,ref,watch} from 'vue'
import {useSession,percent,time,type Point} from './api'
const Trend=defineAsyncComponent(()=>import('./Trend.vue'))
type Key='cpu'|'disk'|'mem'
type Rank={id:string;name:string;scope:string;sampled_at:string}&Record<Key,number|null>
type Result={start:string;end:string;items:Point[];ranks:Rank[];events:{name:string;public_id:string;action:string;occurred_at:string}[]}
const props=defineProps<{tick:string}>(),auth=useSession()
const result=ref<Result>(),error=ref(''),metric=ref<Key>('cpu'),expanded=ref(false)
const actions:Record<string,string>={'host.create':'创建主机','host.edit':'编辑资产','agent.bind':'绑定设备','agent.rotate':'轮换凭证','agent.revoke':'撤销凭证',
  'agent.online':'首次心跳','agent.recovered':'心跳恢复','agent.timeout':'心跳超时（推算）'}
const ranking=computed(()=>(result.value?.ranks||[]).filter(h=>h[metric.value]!=null)
  .sort((a,b)=>b[metric.value]!-a[metric.value]!).slice(0,5))
watch(()=>props.tick,async(t,_,cleanup)=>{
  if(!t)return
  const controller=new AbortController()
  cleanup(()=>controller.abort())
  try{
    const data=await auth.api<Result>('resources','GET',undefined,controller.signal)
    if(!controller.signal.aborted){result.value=data;error.value=''}
  }catch(e){if(!controller.signal.aborted){result.value=undefined;error.value=(e as Error).message}}
},{immediate:true})
</script>
<template>
<p v-if="error" role="alert" class="notice danger">总体数据读取失败 · {{error}}，请刷新重试</p>
<section v-else-if="result" class="charts fleet">
  <div class="box">
    <div class="titleRow"><h3>资源排名 <small>最近有效样本 · 前 5</small></h3>
      <select v-model="metric" aria-label="排名指标"><option value="cpu">CPU</option><option value="mem">内存</option><option value="disk">根分区</option></select>
    </div>
    <p v-if="!ranking.length">近三个采集周期暂无可用读数</p>
    <router-link class="rank" v-for="r in ranking" :key="r.id" :to="'/monitor/'+r.id">
      <strong>{{r.name}} · {{r.scope}}</strong><meter min="0" max="100" :value="r[metric]??0"/><b>{{percent(r[metric])}}</b><small>{{time(r.sampled_at)}}</small>
    </router-link>
    <button class="secondary" :aria-expanded="expanded" @click="expanded=!expanded">{{expanded?'收起趋势':'总体趋势 · 15 分钟'}}</button>
  </div>
  <div class="box"><h3>近期主机事件</h3>
    <p v-if="!result.events.length">暂无可见事件</p>
    <router-link class="event" v-for="(e,i) in result.events.slice(0,5)" :key="i" :to="'/hosts/'+e.public_id">
      <small>{{new Date(e.occurred_at).toLocaleString()}}</small><span>{{actions[e.action]}}</span><b>{{e.name}}</b>
    </router-link>
  </div>
  <template v-if="expanded">
    <div class="box"><h3>使用率 · 每分钟各主机最后一帧</h3><p>CPU 按主机平均，内存和根分区按容量加权。缺测留空。</p>
      <Trend :start="result.start" :end="result.end" :points="result.items" :lines="[['CPU','cpu'],['内存','mem'],['根分区','disk']]" unit="%"/></div>
    <div class="box"><h3>网络合计 · 单一候选网卡</h3><p>排除常见虚拟接口及多候选主机。本分钟纳入 {{result.items.at(-1)?.metrics.net_hosts}} 台。</p>
      <Trend :start="result.start" :end="result.end" :points="result.items" :lines="[['接收','rx'],['发送','tx']]" unit=" B/s"/></div>
  </template>
</section>
<p v-else class="notice">正在读取总体数据…</p>
</template>
