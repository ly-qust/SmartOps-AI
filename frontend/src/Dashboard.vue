<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Cpu, Coin, DataLine, Refresh, Plus, Upload, Download, Monitor, Timer } from '@element-plus/icons-vue'
import { ElDialog, ElMessageBox } from 'element-plus'
import { ApiError, useSession, statuses, capacity, percent, rate, time, type Host, type Point, type Identity } from './api'
import Asset from './Asset.vue'
import ContainerExits from './ContainerExits.vue'
import Containers from './Containers.vue'
import Runtime from './Runtime.vue'
import LogCenter from './LogCenter.vue'
import {loadSnapshot} from './runtime'
import Fleet from './Fleet.vue'
const CommandAssistant=defineAsyncComponent(()=>import('./CommandAssistant.vue'))
const sections=computed(()=>host.value?.agent_id&&!host.value.archived_at&&!refreshError.value?
  [['exits','退出事件'],['containers','容器'],['runtime','进程与服务'],['asset','资产信息']]:[['asset','资产信息']])
function jump(id:string){document.getElementById(id)?.scrollIntoView({block:'start'})}
const drawerHost=ref('')
const Trend = defineAsyncComponent(() => import('./Trend.vue'))

const auth = useSession(), route = useRoute(), router = useRouter()
watch(()=>route.fullPath,()=>{drawerHost.value=''})
const logCenter=ref<InstanceType<typeof LogCenter>>()
const canReadLog=(kind:string,target:string)=>!!logCenter.value?.canRead(kind,target)
function openLog(kind:string,target:string,at?:string|null){logCenter.value?.open(kind,target,at)}
const hosts = ref<Host[]>([]), host = ref<Host>(), latest = ref<Point>()
const overview = ref({total:0,online:0,offline:0,unknown:0})
const history = ref<{items:Point[],start:string,end:string}>()
const minutes = ref(15), network = ref(''), busy = ref(true), error = ref('')
const list = computed(()=>route.name==='hosts')
const archived=computed(()=>route.query.archived==='1' && (list.value||route.name==='detail'))
const search=ref(''), state=ref(''),group=ref('')
const groups=computed(()=>[...new Set(hosts.value.map(h=>h.group_name).filter(Boolean))])
const order=ref("default")
const filtered=computed(()=>hosts.value.filter(h=>
  (!state.value||h.status===state.value)&&(!group.value||h.group_name===group.value)&&
  [h.name,h.hostname,h.group_name,h.notes,...(h.tags||[])].join(' ').toLowerCase().includes(search.value.trim().toLowerCase())).sort((a,b)=>order.value==='name'?a.name.localeCompare(b.name,'zh-CN'):
    order.value==='heartbeat'?(b.last_seen_at||'').localeCompare(a.last_seen_at||''):0))
const selected = computed(()=>String(route.params.id || route.query.host || ''))
const disk = computed(()=>latest.value?.devices.find(d=>d.kind==='filesystem'))
function interfaces(point?:Point){
  // Disappeared devices and the Agent's placeholder have no counters.
  // Warmup/reset may lack rates, but counters (including zero) identify a real NIC.
  return point?.devices.filter(d=>d.kind==='network' &&
    (d.metrics.rx_bytes!=null || d.metrics.tx_bytes!=null)) || []
}
const nics = computed(()=>interfaces(latest.value))
const nic = computed(()=>nics.value.find(d=>d.device_key===network.value))
const metric = computed(()=>latest.value?.metrics)
const lastSuccess = ref(''), refreshError = ref('')
const now = ref(Date.now())
const localTime = (s:string)=>new Date(s).toLocaleString('zh-CN',{hour12:false})
const expired = computed(()=>latest.value && (latest.value.freshness==='stale' ||
  now.value-Date.parse(latest.value.sampled_at)>3000*latest.value.interval_s))
const fresh = computed(()=> !latest.value ? '缺失' : latest.value.current_binding===false ? '历史绑定' : refreshError.value || expired.value ? '陈旧' : '最新')
const reasons:Record<string,string> = {missing:'缺失',reset:'计数重置',warmup:'首次采样',denied:'权限不足',unsupported:'不支持'}
const reportedNic = computed(()=>latest.value?.devices.find(d=>d.kind==='network' &&
  d.device_key===(network.value || 'unavailable')))
const quality = computed(()=>[...new Set([latest.value,disk.value,reportedNic.value].flatMap(x=>Object.values(x?.quality || {})).map(k=>reasons[k]).filter(Boolean))])
const adding = ref(false), ticket = ref(''), formError=ref(''), submitting=ref(false)
const name = ref(''), scope=ref('vm'), interval = ref(15)
let current:AbortController | undefined
let timer:number, clock:number
function clearHost(){
  host.value=undefined; latest.value=undefined; history.value=undefined
  network.value=''; lastSuccess.value=''; ticket.value=''
}
function changeNetwork(event:Event){
  const select=event.target as HTMLSelectElement
  const target=select.value
  select.value=network.value
  void refresh(false,target)
}
async function refresh(reset=false, device=network.value, duration=minutes.value){
  current?.abort()
  const controller = new AbortController()
  current=controller
  const {signal} = controller
  if(reset){hosts.value=[];state.value=group.value=search.value='';clearHost();device='';refreshError.value='';error.value=''}
  busy.value=true
  const get = <T,>(path:string)=>auth.api<T>(path,'GET',undefined,signal)
  try{
    // 账号或角色已变时，先丢弃旧身份的指标和管理弹窗，再请求新范围。
    const user=await get<Identity>('session')
    if(signal.aborted || !auth.user) return
    if(user.role!==auth.user.role || user.csrf!==auth.user.csrf || user.login!==auth.user.login){
      clearHost();hosts.value=[];overview.value={total:0,online:0,offline:0,unknown:0}
      device='';adding.value=false;error.value='';refreshError.value=''
      auth.user=user
    }
    const base='hosts?limit=100'+(archived.value?'&archived=true':'')
    const first=await get<{items:Host[],next_cursor:number|null}>(base)
    const all=first.items
    let cursor=first.next_cursor
    while(cursor){
      const next=await get<typeof first>(base+'&cursor='+cursor)
      all.push(...next.items); cursor=next.next_cursor
    }
    if(signal.aborted) return
    const id=selected.value || host.value?.id || all[0]?.id
    // 已确认不可见的主机立即移除，后续统计或历史请求失败也不能恢复旧名单。
    if(!list.value && id && !all.some(h=>h.id===id)) throw new ApiError(404,'主机不存在或无访问权限')
    hosts.value=all
    const counts=await get<typeof overview.value>('overview')
    if(signal.aborted) return
    if(!id || list.value || route.name==='overview'){
      lastSuccess.value=new Date().toISOString()
      overview.value=counts;refreshError.value=''
      return
    }
    const path='hosts/'+encodeURIComponent(id)
    const info=await get<Host>(path)
    const sample=await get<Point|{freshness:'missing'}>(path+'/metrics/latest')
    const point=sample.freshness==='missing'?undefined:sample
    const devices=interfaces(point)
    // Only choose a default before the first selection on this host.
    const key=device || devices.sort((a,b)=>(b.metrics.rx_bytes??0)-(a.metrics.rx_bytes??0))[0]?.device_key || ''
    const end=Date.now()
    const query=new URLSearchParams({start:new Date(end-duration*60000).toISOString(),end:new Date(end).toISOString(),device:key||'unavailable'})
    const trend=await get<NonNullable<typeof history.value>>(path+'/metrics?'+query)
    if(signal.aborted) return
    overview.value=counts
    host.value=info; latest.value=point; history.value=trend; network.value=key
    minutes.value=duration;now.value=Date.now();lastSuccess.value=new Date(now.value).toISOString()
    refreshError.value=''
  }catch(e){
    if(signal.aborted) return
    if(e instanceof ApiError && [401,403,404].includes(e.status)){
      clearHost();hosts.value=[];overview.value={total:0,online:0,offline:0,unknown:0}
    }
    refreshError.value=e instanceof ApiError ? e.message : '连接中断、超时或响应异常，请检查网络和服务'
  }finally{if(!signal.aborted) busy.value=false}
}
function poll(){if(!document.hidden&&!busy.value) void refresh()}
watch(()=>route.fullPath,()=>refresh(true),{immediate:true})
onMounted(()=>{
  timer=window.setInterval(poll,15000)
  clock=window.setInterval(()=>{now.value=Date.now()},1000)
  document.addEventListener('visibilitychange',poll)
})
onBeforeUnmount(()=>{current?.abort();clearInterval(timer);clearInterval(clock);document.removeEventListener('visibilitychange',poll)})
async function create(){
  if(submitting.value) return
  submitting.value=true
  try{
    const result=await auth.api<{id:string}>('hosts','POST',{name:name.value.trim(),scope:scope.value,interval_s:interval.value})
    name.value='';adding.value=false;await router.push('/hosts/'+result.id)
  }catch(e){formError.value=(e as Error).message}finally{submitting.value=false}
}
async function enroll(){
  submitting.value=true
  const id=host.value!.id, session=auth.user
  try{
    const result=await auth.api<{enrollment:string}>('hosts/'+id+'/enrollments','POST')
    if(auth.user===session && host.value?.id===id) ticket.value=result.enrollment
  }
  catch(e){error.value=(e as Error).message}finally{submitting.value=false}
}
async function revoke(){
  const item=host.value!
  try{await ElMessageBox.confirm('撤销后，该主机的 Agent 将无法继续上报。','撤销 '+item.name+' 的凭证',{confirmButtonText:'确认撤销',cancelButtonText:'取消'})}
  catch{return}
  try{await auth.api('agents/'+item.agent_id+'/revoke','POST');await refresh()}
  catch(e){error.value=(e as Error).message}
}
</script>
<template>
<div class="titleRow">
  <div><h1>{{list?'主机管理':route.name==='overview'?'运维工作台':route.name==='monitor'?'实时监控':'主机详情'}}</h1>
    <span v-if="route.name==='overview'" class="muted">{{lastSuccess?'更新于 '+localTime(lastSuccess)+' · 15 秒自动刷新':'正在同步授权资源'}}</span>
    <span v-else-if="refreshError" class="muted">主机统计暂不可用</span>
    <span v-else class="muted">{{overview.total}} 台主机　·　{{overview.online}} 在线　·　{{overview.offline}} 离线　·　{{overview.unknown}} 未知</span></div>
  <div class="actions">
    <select aria-label="切换主机" v-if="hosts.length&&!list&&!archived&&route.name!=='overview'" :value="selected||host?.id||hosts[0]?.id" @change="router.push({name:'monitor',params:{id:($event.target as HTMLSelectElement).value}})">
      <option v-for="h in hosts" :key="h.id" :value="h.id">{{h.name}}</option>
    </select>
    <router-link class="ai-link" v-if="route.name==='overview'" to="/assistant">进入运维助手 ↗</router-link>
    <button class="secondary" :disabled="busy" @click="refresh()"><Refresh/>{{busy?'更新中':'刷新'}}</button>
    <button v-if="auth.user?.role==='admin'&&!archived&&(list||!hosts.length)" @click="adding=true;formError=''"><Plus/>添加主机</button>
  </div>
</div>
<Fleet v-if="route.name==='overview'&&!refreshError&&lastSuccess" :counts="overview" :key="auth.user?.csrf" :tick="lastSuccess"/>
<div v-if="list" class="formRow filters">
  <input type="search" v-model="search" aria-label="搜索主机" placeholder="名称、主机名、标签或备注">
  <select v-model="order" aria-label="主机排序"><option value="default">默认排序</option><option value="name">名称升序</option><option value="heartbeat">最近心跳优先</option></select>
  <select v-model="group" aria-label="筛选分组"><option value="">全部分组</option><option v-for="g in groups" :key="g">{{g}}</option></select>
  <select v-if="!archived" v-model="state" aria-label="筛选状态"><option value="">全部状态</option><option v-for="(s,k) in statuses" :key="k" :value="k">{{s}}</option></select>
  <router-link :to="archived?'/hosts':'/hosts?archived=1'">{{archived?'返回活动主机':'查看归档'}}</router-link>
</div>
<div v-if="error" class="notice danger" role="alert">{{error}} <button @click="error=''">关闭</button></div>
<div v-if="refreshError" class="dataWarning failure" role="alert">
  <div><strong>{{lastSuccess?'刷新失败':'读取失败'}} · {{refreshError}}</strong>
    <div v-if="lastSuccess">上次成功刷新 {{localTime(lastSuccess)}}（本地时间）。保留原选择与历史数据，当前状态未知。</div>
  </div>
  <button :disabled="busy" @click="refresh()">重试</button>
</div>
<div v-if="busy&&!hosts.length" class="notice">正在读取授权主机…</div>
<div v-else-if="!hosts.length&&!refreshError" class="notice">暂无可见主机</div>
<div v-else-if="list && !refreshError" class="box hostList">
  <h3>{{archived?'已归档':'活动主机'}} · {{filtered.length}}</h3>
  <div class="hostColumns"><span></span><span>主机 / 分组</span><span>环境</span><span>状态</span><span>采集间隔</span><span>上次心跳</span><span>操作</span></div>
  <p v-if="!filtered.length">没有匹配的主机</p>
  <router-link v-for="h in filtered" :key="h.id" :to="'/hosts/'+h.id+(archived?'?archived=1':'')">
    <Monitor/><div><strong>{{h.name}}</strong><p>{{h.group_name||'未分组'}} · {{h.tags?.join(' / ')||'无标签'}}</p></div><span>{{h.scope.toUpperCase()}}</span>
    <span :class="h.status">{{archived?'已归档':statuses[h.status]}}</span><span>{{h.interval_s}} 秒</span>
    <span>{{time(h.last_seen_at)}}</span><span>查看详情 ›</span>
  </router-link>
</div>
<template v-else-if="host&&route.name!=='overview'">
  <section class="box hostBar">
    <div class="server"><Monitor/></div>
    <div><h3>{{host.name}} <span :class="refreshError?'unknown':host.status">{{host.archived_at?'已归档':refreshError?'状态未知':statuses[host.status]}}</span></h3>
    <p>{{host.scope.toUpperCase()}} · {{host.os||(host.archived_at?'绑定已解除':'等待注册')}}<template v-if="route.name==='detail'"> · {{host.hostname||'—'}}</template></p></div>
    <div class="pushed"><p>最近采集 / 接收</p><strong>{{time(latest?.sampled_at)}} / {{time(latest?.received_at)}}</strong></div>
    <div><p>质量 · {{host.interval_s}}s</p><strong :class="fresh==='最新'?'online':'offline'">{{fresh}}</strong></div>
    <button class="secondary" v-if="host.agent_id&&!host.archived_at&&!refreshError" @click="drawerHost=host.id">主机助手</button>
    <router-link v-if="route.name!=='detail'" :to="'/hosts/'+host.id">主机详情 ›</router-link>
    <template v-else-if="auth.user?.role==='admin'&&!host.archived_at"><button v-if="!host.agent_id" :disabled="submitting" @click="enroll">签发注册码</button>
    <button v-else class="secondary danger" @click="revoke">撤销凭证</button></template>
  </section>
  <ElDialog v-if="drawerHost===host.id&&host.agent_id&&!host.archived_at&&!refreshError"
    :model-value="true" title="主机助手" width="min(760px,96vw)" @close="drawerHost=''">
    <CommandAssistant :key="host.id" :fixed-host="host.id"/>
  </ElDialog>
  <div v-if="route.name==='detail'" class="notice">主机 UUID　{{host.id}}　 ·　最近心跳 {{time(host.last_seen_at)}}　 ·　运行 {{metric?.uptime_s==null?'—':Math.floor(metric.uptime_s/3600)+' 小时'}}</div>
  <div class="jump" v-if="route.name==='detail'">
    <router-link v-if="!host.archived_at" :to="'/monitor/'+host.id">实时监控 ↗</router-link>
    <button v-for="part in sections" :key="part[0]" class="secondary" @click="jump(part[0])">{{part[1]}}</button>
  </div>
  <div id="exits"></div>
  <ContainerExits v-if="route.name==='detail' && host.agent_id && !host.archived_at && !refreshError"
    :key="'exits-'+host.id+host.agent_id+auth.user?.csrf" :host="host.id" :can-read-log="canReadLog" @logs="openLog"/>
  <div id="containers"></div>
  <Containers v-if="route.name==='detail' && host.agent_id && !host.archived_at && !refreshError"
    :key="host.id+host.agent_id+auth.user?.csrf" :host="host" :can-read-log="canReadLog" @logs="openLog"/>
  <div id="runtime"></div>
  <Runtime v-if="route.name==='detail' && host.agent_id && !host.archived_at && !refreshError"
    :key="'runtime-'+host.id+host.agent_id+auth.user?.csrf" :load="loadSnapshot.bind(null,host.id)" :can-read-log="canReadLog" @logs="openLog"/>
  <LogCenter v-if="route.name==='detail' && host.agent_id && !host.archived_at && !refreshError"
    :key="'logs-'+host.id+host.agent_id+auth.user?.csrf" ref="logCenter" :host="host.id"/>
  <div id="asset"></div>
  <Asset v-if="route.name==='detail'" :key="host.id+auth.user?.csrf" :host="host" :point="latest" :failed="!!refreshError" @changed="refresh()"/>
  <div v-if="!latest" class="notice">{{host.archived_at?'归档前没有历史采样':host.agent_id?'已绑定，等待首次采样':'暂无采样，请先注册并运行 Agent。'}}</div>
  <template v-else>
    <div v-if="expired" class="dataWarning" role="status">
      <div><strong>数据已陈旧 · 仅供历史参考</strong>
        <div>最近采集于 {{localTime(latest.sampled_at)}}（本地时间），已超过 3 个采集周期（{{3*latest.interval_s}} 秒）。请检查 Agent 上报及设备时钟。</div>
      </div>
    </div>
    <p v-if="quality.length" class="notice danger">{{quality.join(' · ')}}</p>
    <div class="cards">
      <div class="box stat"><h3><Cpu/>CPU 使用率</h3><strong>{{percent(metric?.cpu_pct)}}</strong><p>{{metric?.cpu_count??'—'}} 个逻辑核心</p></div>
      <div class="box stat"><h3><DataLine/>内存使用率</h3><strong>{{percent(metric?.mem_pct)}}</strong><p>可用 {{capacity(metric?.mem_available_bytes)}} / {{capacity(metric?.mem_total_bytes)}}</p></div>
      <div class="box stat"><h3><Coin/>根分区使用率</h3><strong>{{percent(disk?.metrics.fs_pct)}}</strong><p>可用 {{capacity(disk?.metrics.fs_free_bytes)}} / {{capacity(disk?.metrics.fs_total_bytes)}}</p></div>
      <div class="box stat"><h3><Timer/>系统负载</h3><strong>{{metric?.load_1?.toFixed(2)??'—'}}</strong><p>5 分钟 {{metric?.load_5?.toFixed(2)??'—'}}　15 分钟 {{metric?.load_15?.toFixed(2)??'—'}}</p></div>
    </div>
    <div class="trendHead"><h2>资源趋势</h2>
      <div class="actions"><button v-for="m in [5,15,60]" :key="m" :class="m===minutes?'':'secondary'" @click="refresh(false,network,m)">{{m}} 分钟</button></div>
    </div>
    <div v-if="!history?.items.length" class="notice">所选时段暂无采样</div>
    <div class="charts">
      <template v-if="history?.items.length">
      <div class="box"><h3>资源使用率</h3><Trend :points="history.items" :start="history.start" :end="history.end" :lines="[['CPU','cpu_pct'],['内存','mem_pct'],['根分区','fs_pct','/']]" unit="%"/></div>
      <div class="box"><h3>平均负载</h3><Trend :points="history.items" :start="history.start" :end="history.end" :lines="[['1 分钟','load_1'],['5 分钟','load_5'],['15 分钟','load_15']]" unit=""/></div>
      </template>
      <div class="box full"><div class="netTitle"><h3>网络吞吐</h3>
        <span><Download/>接收 {{rate(nic?.metrics.rx_bytes_s)}}</span>
        <span><Upload/>发送 {{rate(nic?.metrics.tx_bytes_s)}}</span>
        <select aria-label="选择网卡" :value="network" :disabled="!nics.length" @change="changeNetwork">
          <option v-if="!nic" :value="network" disabled>{{network||'暂无网卡'}}</option>
          <option v-for="d in nics" :key="d.device_key">{{d.device_key}}</option>
        </select></div>
        <div v-if="!nic" class="dataWarning" role="status">
          {{network?'本次采样未发现网卡 '+network+'，已保留选择。等待恢复或手动切换网卡。':'本次采样没有网卡数据。'}}
        </div>
        <Trend v-if="network && history?.items.length" :points="history.items" :start="history.start" :end="history.end" :lines="[['接收','rx_bytes_s',network],['发送','tx_bytes_s',network]]" unit=" B/s"/>
      </div>
    </div>
  </template>
</template>
<el-dialog v-model="adding" title="添加主机" width="min(420px, 92vw)">
  <form @submit.prevent="create"><label>主机名称<input v-model="name" required maxlength="80"></label>
    <label>采集范围<select v-model="scope"><option value="vm">独立虚拟机</option><option value="linux">Linux</option><option value="wsl2">WSL2</option><option value="container">容器</option></select></label>
    <label>采集周期<select v-model.number="interval"><option v-for="s in [5,15,30,60]" :key="s" :value="s">{{s}} 秒</option></select></label>
    <p class="danger">{{formError}}</p><button :disabled="submitting">创建主机</button></form>
</el-dialog>
<el-dialog :model-value="!!ticket" @close="ticket=''" destroy-on-close title="一次性注册码" width="min(470px, 92vw)">
  <p>仅显示本次，10 分钟内有效。请通过安全通道交给对应 Agent。</p><code class="ticket">{{ticket}}</code>
</el-dialog>
</template>
