<script setup lang="ts">
import {computed,defineAsyncComponent,ref,watch} from 'vue'
import {useSession,percent,time,type Point} from './api'
const Trend=defineAsyncComponent(()=>import('./Trend.vue'))
import {Monitor,Connection,Bell,CircleCheck as ActivityIcon} from '@element-plus/icons-vue'
import {collect,labels,type Site,type Incident} from './sites'
type Key='cpu'|'disk'|'mem'
type Rank={id:string;name:string;scope:string;sampled_at:string}&Record<Key,number|null>
type Result={start:string;end:string;items:Point[];ranks:Rank[];events:{name:string;public_id:string;action:string;occurred_at:string}[]}
const props=defineProps<{tick:string;counts:{total:number;online:number;offline:number;unknown:number}}>(),auth=useSession()
const result=ref<Result>(),error=ref(''),metric=ref<Key>('cpu'),expanded=ref(true)
const websites=ref<Site[]>(),alerts=ref<Incident[]>(),siteError=ref(false)
const healthy=computed(()=>websites.value?.filter(s=>!s.stale&&s.state==='ok').length)
watch(()=>props.tick,async(_,__,cleanup)=>{
  if(!auth.user?.sites)return
  const c=new AbortController()
  cleanup(()=>c.abort())
  try{
    const sites=await collect<Site>(p=>auth.api(p,'GET',undefined,c.signal),'probes')
    const list=await auth.api<{items:Incident[]}>('alerts','GET',undefined,c.signal)
    if(!c.signal.aborted){websites.value=sites;alerts.value=list.items.slice(0,5);siteError.value=false}
  }catch{if(!c.signal.aborted){websites.value=undefined;alerts.value=undefined;siteError.value=true}}
},{immediate:true})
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
<div class="summaryBar box">
  <router-link to="/hosts"><Monitor/><span>授权主机<strong>{{counts.total}}</strong></span><small>{{counts.unknown}} 未知</small></router-link>
  <router-link to="/monitor"><ActivityIcon/><span>在线主机<strong>{{counts.online}}</strong></span><small>{{counts.offline}} 离线</small></router-link>
  <template v-if="auth.user?.sites">
    <router-link to="/sites"><Connection/><span>当前正常网站<strong>{{healthy??'—'}} <i>/ {{websites?.length??'—'}}</i></strong></span><small>不含缺测</small></router-link>
    <router-link to="/alerts"><Bell/><span>活动故障<strong>{{websites?.filter(s=>s.active_id).length??'—'}}</strong></span><small>告警中心 ›</small></router-link>
  </template>
</div>
<p v-if="siteError" role="alert">网站与告警读取失败，请刷新重试。</p>
<section class="incidentList box" v-if="alerts">
  <div class="titleRow"><h3>最近告警 <small v-if="alerts.length">本组 {{alerts.filter(a=>a.handling==='open').length}} 条待确认</small></h3><router-link to="/alerts">全部事件 →</router-link></div>
  <p v-if="!alerts.length">暂无可见告警</p>
  <div v-for="a in alerts" :key="a.id" class="episode">
    <router-link :to="'/alerts?aid='+a.id">{{a.name}} · #{{a.id}}</router-link>
    <span :class="a.recovered_at?'online':'offline'">{{a.recovered_at?'已恢复':'故障持续'}}</span>
    <span>{{labels[a.level]}} · {{labels[a.handling]}}</span>
    <time>{{new Date(a.fired_at).toLocaleString('zh-CN',{hour12:false})}}</time>
    <router-link :to="'/alerts/'+a.id+'/evidence'">诊断 →</router-link>
  </div>
</section>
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
    <div class="box graph"><h3>资源使用率 <small>近 15 分钟</small></h3><p>CPU 按主机平均，内存和根分区按容量加权。缺测留空。</p>
      <Trend :start="result.start" :end="result.end" :points="result.items" :lines="[['CPU','cpu'],['内存','mem'],['根分区','disk']]" unit="%"/></div>
    <div class="box graph"><h3>网络吞吐 <small>近 15 分钟</small></h3><p>排除常见虚拟接口及多候选主机。本分钟纳入 {{result.items.at(-1)?.metrics.net_hosts}} 台。</p>
      <p v-if="!result.items.some(p=>p.metrics.rx!=null||p.metrics.tx!=null)" class="netEmpty">本时段无可汇总的网卡样本。<router-link to="/monitor">查看单机网卡 →</router-link></p>
      <Trend v-else :start="result.start" :end="result.end" :points="result.items" :lines="[['接收','rx'],['发送','tx']]" unit=" B/s"/></div>
  </template>
</section>
<p v-else class="notice">正在读取总体数据…</p>
</template>
