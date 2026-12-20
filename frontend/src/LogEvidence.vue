<script setup lang="ts">
import {ref,onBeforeUnmount} from 'vue'
import {useSession} from './api'
import type {History} from './sites'

const props=defineProps<{source:NonNullable<History['source']>,row:History['items'][number]}>()
const session=useSession()
type Receipt={state:string;outcome:string|null;matches:string[];at:string|null;upstream:number|null;check_id:number}
const receipt=ref<Receipt>(),id=ref(''),pending=ref(false),error=ref('')
const labels:Record<string,string>={
  queued:'等待 Agent 领取',running:'正在核对日志',unique:'唯一匹配',candidate:'不确定候选关联',
  conflict:'标识冲突，无法确认',empty:'未命中',no_response:'无响应，不推断状态',
  rotated:'读取期间文件轮转',truncated:'读取范围不完整',timeout:'读取超时',restricted:'无文件读取权或来源不符',
  unavailable:'来源不可用',invalid:'日志格式不符合白名单',failed:'读取失败',cancelled:'已取消',expired:'请求已过期'
}
const date=(s:string)=>new Date(s).toLocaleString('zh-CN',{hour12:false})
let generation=0
onBeforeUnmount(()=>{generation++})
async function query(){
  const version=++generation
  pending.value=true;error.value='';receipt.value=undefined;id.value=''
  try{
    const job=await session.api<{read_id:string}>(`hosts/${props.source.host_id}/read-requests`,'POST',
      {source:props.source.source,check_id:props.row.id})
    if(version!==generation)return
    id.value=job.read_id
    for(let i=0;i<45;i++){
      const r=await session.api<Receipt>('read-requests/'+job.read_id)
      if(version!==generation)return
      if(r.check_id!==props.row.id)throw Error('检查记录不符')
      receipt.value=r
      if(!['queued','running'].includes(r.state))return
      await new Promise(resolve=>setTimeout(resolve,1000))
      if(version!==generation)return
    }
    throw Error('等待超时，请重新核对')
  }catch(e){if(version===generation){receipt.value=undefined;error.value=(e as Error).message}}
  finally{if(version===generation)pending.value=false}
}
async function cancel(){
  generation++
  receipt.value=undefined
  try{
    await session.api('read-requests/'+id.value+'/cancel','POST',{})
    error.value='已停止查看'
  }catch{error.value='取消未确认，请核对连接'}
  finally{pending.value=false}
}
</script>
<template>
<section class="evidence">
  <div class="titleRow"><strong>访问日志 · {{source.source}}</strong>
    <button v-if="!pending" class="secondary" @click="query">核对访问日志</button>
    <button v-else class="secondary" :disabled="!id" @click="cancel">取消读取</button>
  </div>
  <p v-if="error" role="alert">{{error}}</p>
  <p v-else-if="pending">{{labels[receipt?.state||'queued']}}</p>
  <template v-else-if="receipt">
    <p v-if="!receipt.matches.length">{{labels[receipt.outcome||receipt.state]}}</p>
    <p v-for="(m,i) in receipt.matches" :key="i">{{i+1===receipt.matches.length?'最终尝试':'尝试 '+(i+1)}} · {{labels[m]}}</p>
    <p v-if="receipt.at">入口时间 {{date(receipt.at)}} · 响应 {{row.attempts.at(-1)?.status}} · 上游 {{receipt.upstream??'无证据'}}</p>
    <small v-else>没有可确认的最终记录，不据此判断上游。</small>
  </template>
  <small v-else>{{row.log_ref?'已有唯一匹配记录，可重新核对':'仅核对该时隙的请求标识和响应码'}}</small>
</section>
</template>
<style scoped>
.evidence{padding:14px;margin:10px 0 18px;border:1px solid #448aff44;background:#448aff09;border-radius:10px;overflow-wrap:anywhere}
.evidence p{margin:8px 0}
</style>
