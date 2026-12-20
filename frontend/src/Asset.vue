<script setup lang="ts">
import {computed,ref} from 'vue'
import {ElMessageBox,ElDialog} from 'element-plus'
import {useRouter} from 'vue-router'
import {useSession,capacity,percent,rate,type Host,type Point} from './api'

const props=defineProps<{host:Host;point?:Point;failed:boolean}>()
const emit=defineEmits<{changed:[]}>()
const auth=useSession(),router=useRouter()
const editing=ref(false),busy=ref(false),error=ref(''),rotation=ref('')
const info=computed(()=>props.point?.details)
const status=computed(()=>{
  const h=props.host
  if(h.archived_at)return '已归档 · 历史只读'
  if(props.failed)return '读取失败 · 接入状态未知'
  if(!h.agent_id)return '未绑定'
  if(h.expires_at && Date.parse(h.expires_at)<Date.now())return '凭证过期'
  if(!h.last_seen_at)return '已绑定 · 等待心跳'
  if(h.status==='offline')return '心跳超时'
  if(!props.point||!props.point.current_binding)return '已在线 · 等待当前绑定采样'
  return props.point.freshness==='stale'?'最近采样已陈旧':'已接收采样'
})
const form=ref({name:'',group_name:'',tags:'',notes:'',interval_s:15})
function edit(){
  const h=props.host
  form.value={name:h.name,group_name:h.group_name||'',tags:(h.tags||[]).join(', '),notes:h.notes||'',interval_s:h.interval_s}
  editing.value=true;error.value=''
}
async function perform(fn:()=>Promise<void>){
  if(busy.value)return
  busy.value=true;error.value=''
  try{await fn();emit('changed')}catch(e){error.value=(e as Error).message}finally{busy.value=false}
}
function save(){
  return perform(async()=>{
    await auth.api('hosts/'+props.host.id,'PATCH',{...form.value,tags:form.value.tags.split(/[,，]/).map(t=>t.trim()).filter(Boolean)})
    editing.value=false
  })
}
async function archive(){
  const h=props.host
  try{await ElMessageBox.confirm('归档会撤销设备绑定和未使用的注册码，从监控与排名中移除。保留原读取授权和历史。独立网站探测仍会运行，关联主机仅供历史回查。','归档 '+h.name,{confirmButtonText:'确认归档',cancelButtonText:'取消'})}catch{return}
  await perform(async()=>{await auth.api('hosts/'+h.id+'/archive','POST');await router.replace('/hosts?archived=1')})
}
async function rotate(){
  const id=props.host.agent_id
  try{await ElMessageBox.confirm('新轮换码将替代旧轮换码。设备使用原身份兑换成功后旧令牌立即失效。','申请凭证轮换',{confirmButtonText:'签发轮换码',cancelButtonText:'取消'})}catch{return}
  await perform(async()=>{
    const result=await auth.api<{ticket:string}>('agents/'+id+'/rotation','POST')
    if(id===props.host.agent_id && auth.user?.role==='admin') rotation.value=result.ticket
  })
}
const decimal=(n?:number|null)=>n==null?'—':n.toFixed(2)
const fields:Record<string,string>={cores:'逻辑核心',blocks:'块设备',ipv4:'地址',cached_bytes:'缓存',processes:'进程',connections:'连接'}
const reasons:Record<string,string>={denied:'权限不足',missing:'未取得读数',unsupported:'系统不支持',truncated:'仅显示部分设备'}
const date=(t:string|null)=>t?new Date(t).toLocaleString():'—'
</script>
<template>
<section class="box asset">
  <div class="titleRow">
    <h3>资产与接入 <small>{{status}}</small></h3>
    <div v-if="auth.user?.role==='admin'&&!host.archived_at" class="actions">
      <button class="secondary" :disabled="busy" @click="edit">编辑资产</button>
      <button v-if="host.agent_id" class="secondary" :disabled="busy" @click="rotate">轮换凭证</button>
      <button class="secondary danger" :disabled="busy" @click="archive">归档主机</button>
    </div>
  </div>
  <p v-if="error&&!editing" role="alert" class="danger">{{error}}</p>
  <div class="facts">
    <div>所属分组<b>{{host.group_name||'未分组'}}</b></div>
    <div>标签<b>{{host.tags?.join(' · ')||'—'}}</b></div>
    <div>可见 IPv4<b>{{Object.values(info?.ipv4||{}).join(' · ')||'—'}}</b></div>
    <div>清单采集时间<b>{{date(point?.sampled_at||null)}}</b></div>
    <div>凭证有效期<b>{{date(host.expires_at)}}</b></div>
    <div>最近成功心跳<b>{{date(host.last_used_at)}}</b></div>
    <div>待兑换轮换码截止<b>{{date(host.rotation_until)}}</b></div>
    <div>绑定 ID<b>{{host.agent_id||'—'}}</b></div>
  </div>
  <p>备注　{{host.notes||'—'}}</p>
  <p v-if="point?.current_binding===false" class="danger">下方读数来自历史绑定，不能代表当前设备。</p>
</section>
<section v-if="point" class="box asset">
  <h3>设备明细 <small>{{point.freshness==='stale'?'历史样本':'按采集时刻'}} · — 表示不可用</small></h3>
  <p v-if="!info">本批未提供扩展清单</p>
  <p v-for="(reason,key) in info?.quality" :key="key" class="danger">{{fields[key]||key}} · {{reasons[reason]||reason}}</p>
  <div class="facts">
    <div>用户态（累计秒 / 占比）<b>{{decimal(info?.user_s)}} / {{percent(info?.user_pct)}}</b></div>
    <div>内核态（累计秒 / 占比）<b>{{decimal(info?.system_s)}} / {{percent(info?.system_pct)}}</b></div>
    <div>内存缓存<b>{{capacity(info?.cached_bytes)}}</b></div>
    <div>Swap 使用 / 总量<b>{{capacity(point.metrics.swap_used_bytes)}} / {{capacity(point.metrics.swap_total_bytes)}} · {{percent(point.metrics.swap_pct)}}</b></div>
    <div>可见进程 / 网络连接<b>{{info?.processes??'—'}} / {{info?.connections??'—'}}</b></div>
  </div>
  <details v-if="info"><summary>逻辑核心 · {{info.cores.length}}</summary>
    <div class="facts"><div v-for="(v,i) in info.cores" :key="i">CPU {{i}}<b>{{percent(v)}}</b></div></div>
  </details>
  <details><summary>网卡累计与速率</summary>
    <div class="record" v-for="d in point.devices.filter(d=>d.kind==='network')" :key="d.device_key">
      <b>{{d.device_key}}</b><span>收 {{d.metrics.rx_bytes??'—'}} B · {{rate(d.metrics.rx_bytes_s)}}</span>
      <span>发 {{d.metrics.tx_bytes??'—'}} B · {{rate(d.metrics.tx_bytes_s)}}</span></div>
  </details>
  <details><summary>文件系统与块设备</summary>
    <p>可用容量按普通用户计算，保留块会影响占比。首次采集、计数回退或没有操作时，部分差值或耗时不可用。</p>
    <div class="record" v-for="d in point.devices.filter(d=>d.kind==='filesystem')" :key="d.device_key">
      <b>{{d.device_key}}</b>已用 {{capacity(d.metrics.fs_used_bytes)}} · 可用 {{capacity(d.metrics.fs_free_bytes)}} · {{percent(d.metrics.fs_pct)}}</div>
    <div class="record" v-for="(m,name) in info?.mounts" :key="name"><b>{{name}}</b>总量 {{capacity(m.total)}} · 已用 {{capacity(m.used)}} · 可用 {{capacity(m.free)}} · {{percent(m.pct)}}</div>
    <div class="record" v-for="(d,name) in info?.blocks" :key="name">
      <b>{{name}}</b><span>读 / 写 {{rate(d.read_bytes)}} / {{rate(d.write_bytes)}}</span>
      <span>IOPS {{decimal(d.read_count)}} / {{decimal(d.write_count)}}</span>
      <span>平均耗时 {{decimal(d.read_ms)}} / {{decimal(d.write_ms)}} ms</span></div>
  </details>
</section>
<el-dialog v-model="editing" title="编辑资产" width="min(480px,94vw)">
<form @submit.prevent="save">
<label>主机名称<input required v-model.trim="form.name" maxlength="80"></label>
<label>分组<input v-model.trim="form.group_name" maxlength="64" placeholder="填写分组名称，留空移出分组"></label>
<label>标签<input v-model="form.tags" placeholder="逗号分隔，最多 16 个"></label>
<label>备注<input v-model="form.notes" maxlength="512" placeholder="不要填写密码或令牌"></label>
<label>采集周期（绑定后需重新注册才能调整）<select v-model.number="form.interval_s" :disabled="!!host.agent_id">
<option v-for="n in [5,15,30,60]" :key="n" :value="n">{{n}} 秒</option></select></label>
<p class="danger">{{error}}</p><button :disabled="busy">保存资产</button>
</form></el-dialog>
<el-dialog :model-value="!!rotation" title="一次性轮换码" width="min(460px,94vw)" destroy-on-close @close="rotation=''">
<p>请在 10 分钟内通过安全渠道交给原设备。下次启动时使用 --rotate-stdin 从标准输入兑换。</p>
<code class="ticket">{{rotation}}</code></el-dialog>
</template>
