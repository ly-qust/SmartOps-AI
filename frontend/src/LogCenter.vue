<script setup lang="ts">
import {onMounted,onUnmounted,ref,watch} from 'vue'
import {Document} from '@element-plus/icons-vue'
import {ApiError,useSession} from './api'

type Source={source:string;kind:'linux'|'container'|'service';target:string}
type Line={at:string;level:string;message:string;position:number}
type Page={state:string;status:string;partial:boolean;has_more:boolean;items:Line[]}
const props=defineProps<{host:string}>()
const auth=useSession(), path='hosts/'+props.host+'/logs'
const panel=ref<HTMLElement>(),sources=ref<Source[]>([]),chosen=ref('')
const level=ref(''),keyword=ref(''),order=ref('desc'),limit=ref(20)
const start=ref(''),stop=ref(''),loading=ref(true),busy=ref(false),error=ref('')
const page=ref<Page>(),pageNo=ref(0),after=ref('')
const kinds={linux:'Linux',container:'容器',service:'系统服务'}
const errors:Record<string,string>={
  restricted:'日志来源受限，请核对本机授权。',rotated:'文件已轮转或内容已改变，请重新查询。',
  timeout:'读取超时，请缩短查询范围后重试。',unavailable:'日志副本不可用，请检查来源。',
  truncated:'内容不完整或单行超限，请检查日志副本。',invalid:'日志格式不符合登记要求，请检查副本。'
}
const levels=['debug','info','warning','error','critical']
const controller=new AbortController()
const signal=controller.signal
let expiration:number|undefined
function local(ms:number){
  const date=new Date(ms)
  return new Date(ms-date.getTimezoneOffset()*60000).toISOString().slice(0,19)
}
function windowAt(at?:string){
  const end=at?Math.min(Date.now(),Date.parse(at)+300000):Date.now()
  stop.value=local(end)
  start.value=local(end-600000)
}
function clear(){
  window.clearTimeout(expiration)
  after.value=''
  page.value=undefined
  pageNo.value=0
  error.value=''
}
function fail(e:unknown){
  if(e instanceof ApiError && e.status===403){
    sources.value=[]
    return '无可读来源，请检查日志授权或主机绑定。'
  }
  if(e instanceof ApiError && e.status===409)return '分页凭据失效，请重新查询。'
  return (e as Error).message
}
async function discover(){
  loading.value=true
  clear()
  try{
    const result=await auth.api<{sources:Source[]}>(path,'GET',undefined,signal)
    if(signal.aborted)return
    sources.value=result.sources
    chosen.value=sources.value[0]?.source||''
    windowAt()
  }catch(e){error.value=fail(e)}
  finally{loading.value=false}
}
onMounted(discover)
onUnmounted(()=>{controller.abort();clear()})
watch([start,stop,chosen,order,level,keyword,limit],clear,{flush:'sync'})
async function query(next=false){
  if(busy.value||!chosen.value)return
  const from=Date.parse(start.value),to=Date.parse(stop.value)
  if(!(to>from&&to-from<=600000)){error.value='请选择不超过 10 分钟的有效时间窗。';return}
  const body=next?{after:after.value}:{source:chosen.value,start:new Date(from).toISOString(),
    stop:new Date(to).toISOString(),level:level.value,keyword:keyword.value.trim(),order:order.value,limit:limit.value}
  const n=next?pageNo.value+1:1
  clear()
  busy.value=true
  try{
    const {read_id}=await auth.api<{read_id:string}>(path,'POST',body,signal)
    const deadline=Date.now()+42000
    while(!signal.aborted&&Date.now()<deadline){
      await new Promise(resolve=>setTimeout(resolve,850))
      const data=await auth.api<Page>(path+'/'+read_id,'GET',undefined,signal)
      if(signal.aborted)return
      if(['queued','running'].includes(data.state))continue
      if(data.state!=='succeeded')break
      if(data.status!=='ok'){error.value=errors[data.status]||'读取失败，请重试。';return}
      page.value=data
      pageNo.value=n
      after.value=data.has_more?read_id:''
      expiration=window.setTimeout(()=>{clear();error.value='片段已过期，请重新查询。'},60000)
      return
    }
    error.value='任务已失效，请检查读取器后重新查询。'
  }catch(e){error.value=fail(e)}
  finally{busy.value=false}
}
function match(kind:string,target:string){
  return sources.value.find(s=>s.kind===kind&&s.target===target)
}
function open(kind:string,target:string,at?:string|null){
  const source=match(kind,target)
  if(!source||busy.value)return
  chosen.value=source.source
  keyword.value=''
  level.value=''
  order.value='desc'
  windowAt(at||undefined)
  panel.value?.scrollIntoView({block:'start'})
  void query()
}
defineExpose({open,canRead:(kind:string,target:string)=>!busy.value&&!!match(kind,target)})
</script>

<template>
<section ref="panel" class="box logCenter">
  <div class="titleRow">
    <div><h3><Document/>日志中心</h3><p>本地时间 · 最多 10 分钟 · 双端脱敏</p></div>
    <span v-if="sources.length">{{sources.length}} 个授权来源</span>
  </div>
  <p v-if="loading">读取来源…</p>
  <template v-else-if="sources.length">
    <form @submit.prevent="query()">
      <fieldset :disabled="busy">
        <label>日志来源<select v-model="chosen" aria-label="日志来源"><option v-for="s in sources" :key="s.source" :value="s.source">{{kinds[s.kind]}} · {{s.source}}</option></select></label>
        <label>开始时间<input type="datetime-local" step="1" required v-model="start"/></label>
        <label>结束时间<input type="datetime-local" step="1" required v-model="stop"/></label>
        <label>级别<select v-model="level"><option value="">全部级别</option><option v-for="l in levels" :key="l">{{l}}</option></select></label>
        <label>字面关键词<input type="search" placeholder="仅搜索脱敏内容" maxlength="64" v-model="keyword"/></label>
        <label>时间顺序<select v-model="order"><option value="desc">最新在前</option><option value="asc">最早在前</option></select></label>
        <label>每页行数<select v-model="limit"><option v-for="n in [10,20,50]" :key="n" :value="n">{{n}}</option></select></label>
        <div class="buttons"><button type="button" class="secondary" @click="windowAt()">最近 10 分钟</button>
          <button type="submit">{{busy?'等待读取器…':'查询日志'}}</button></div>
      </fieldset>
    </form>
    <p class="target">目标　{{sources.find(s=>s.source===chosen)?.target}}</p>
  </template>
  <p v-if="error" role="alert" :class="{danger:sources.length}">{{error}}</p>
  <button v-if="!loading&&!sources.length" class="secondary" @click="discover">重新获取日志来源</button>
  <template v-if="page">
    <p v-if="page.partial" class="danger">读取范围已截断，较早记录可能遗漏，仅展示文件尾部匹配结果。</p>
    <p v-if="!page.items.length">本次读取范围内无匹配行</p>
    <div v-for="row in page.items" :key="row.position" class="logline">
      <time>{{new Date(row.at).toLocaleString('zh-CN',{hour12:false})}}</time>
      <b :class="row.level">{{row.level}}</b><code>{{row.message}}</code>
    </div>
    <div class="footer"><span>第 {{pageNo}} 页 · {{page.items.length}} 行</span>
      <button v-if="after" class="secondary" @click="query(true)">下一页</button>
      <span v-else>已到末页</span></div>
  </template>
</section>
</template>

<style scoped>
.logCenter{scroll-margin-top:80px;overflow-wrap:anywhere}
.logCenter h3,.buttons,.footer{display:flex;align-items:center;gap:9px;flex-wrap:wrap}
h3 svg{width:19px;color:var(--blue)}
.logCenter .titleRow,.logCenter p{margin:4px 0 10px}
fieldset{margin:0;padding:0;border:0;min-width:0;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;align-items:end}
label{font-size:13px;min-width:0}
input,select{display:block;width:100%;margin-top:6px;min-width:0}
.target,time,.footer{font-size:13px}
.logCenter .target{margin:14px 0}
.logline{display:grid;grid-template-columns:165px 85px minmax(0,1fr);padding:10px 0;border-top:1px solid #8196b333;align-items:baseline}
code{white-space:pre-wrap;font-size:13px;line-height:1.55}
.error,.critical{color:#db4757}.warning{color:#bb740d}.info{color:var(--blue)}
.footer{justify-content:space-between;margin-top:12px}
@media(max-width:1250px){fieldset{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:720px){fieldset{grid-template-columns:1fr}.logline{grid-template-columns:1fr auto;gap:6px}.logline code{grid-column:1/-1}}
</style>
