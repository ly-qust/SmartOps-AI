<script setup lang="ts">
import {computed,ref,onMounted} from 'vue'
import {Lock,Connection,Key} from '@element-plus/icons-vue'
import {useSession,type Host} from './api'

type Options={enabled:boolean;persistent:boolean;diagnosis:boolean;transcript:boolean;limit:number}
type Status={revision:string;configured:boolean;damaged:boolean;options:Options|null;used:number;reserve:number;model:string;base_url:string}
const session=useSession(), status=ref<Status>(), busy=ref(false), message=ref(''), error=ref('')
const key=ref<HTMLInputElement>(), password=ref<HTMLInputElement>(), dialog=ref<HTMLDialogElement>()
const action=ref<'save'|'clear'|'test'>('save'), target=ref(''), hosts=ref<Host[]>([])
const defaults=():Options=>({enabled:false,persistent:false,transcript:false,diagnosis:false,limit:4})
const draft=ref(defaults())
const remaining=computed(()=>Math.max(0,draft.value.limit-(status.value?.used??0)))
function cost(n:number){return '¥'+(n*(status.value?.reserve??0)/1e7).toFixed(7)}
function sync(data:Status){
  status.value=data
  draft.value={...data.options??defaults()}
  if(!data.options)draft.value.limit=Math.min(7,data.used+1)
}
async function load(){
  busy.value=true;message.value='';error.value=''
  if(key.value)key.value.value=''
  try{sync(await session.api<Status>('model-center'))}
  catch(e){error.value=(e as Error).message}
  finally{busy.value=false}
}
onMounted(load)
function check(){
  error.value='';message.value=''
  const value=key.value?.value??''
  if((value||!status.value?.configured)&&!/^[A-Za-z0-9._-]{12,256}$/.test(value))
    error.value='请填写有效格式的北京 API Key，检查是否包含多余空格。'
  else if(draft.value.enabled&&(!remaining.value||status.value!.used<3))
    error.value='历史预占异常或已达累计上限，请核对预算。'
  else message.value='本地格式和额度检查通过，尚未验证密钥或连接。'
  return !error.value
}
async function open(which:typeof action.value){
  if(which==='save'&&!check())return
  error.value='';message.value='';action.value=which
  if(which==='test'){
    busy.value=true
    try{
      hosts.value=(await session.api<{items:Host[]}>('hosts?limit=100&cursor=0')).items.filter(h=>h.agent_id)
      if(!hosts.value.length)throw Error('缺少已授权并绑定 Agent 的主机。')
      target.value=hosts.value[0].id
    }catch(e){error.value=(e as Error).message;return}
    finally{busy.value=false}
  }
  dialog.value?.showModal()
}
function cancel(){
  if(password.value)password.value.value=''
  dialog.value?.close()
}
async function apply(){
  if(!status.value||busy.value)return
  busy.value=true
  try{
    if(action.value==='test'){
      cancel()
      const result=await session.api<{matched:boolean;remaining:number}>('hosts/'+target.value+'/command-proposals','POST',
        {question:'这台机器开机多久了？',consent:true,connection_test:status.value.revision})
      status.value.used=status.value.options!.limit-result.remaining
      message.value=result.matched?'连接成功，模型正确选择运行时间工具，未执行命令。':'模型已响应，工具选择不匹配，未执行命令。'
    }else{
      const body={action:action.value,revision:status.value.revision,password:password.value!.value,
        ...action.value==='save'?{options:draft.value,key:key.value?.value||undefined}:{}}
      cancel()
      if(key.value)key.value.value=''
      sync(await session.api<Status>('model-center','POST',body))
      message.value=action.value==='clear'?'已清除密钥并切回本地模式。':'配置已生效，未发起模型请求。'
    }
  }catch(e){
    const reason=(e as Error).message
    try{sync(await session.api<Status>('model-center'))}catch{status.value=undefined}
    error.value=reason+'。请核对已保存状态及额度。'
  }finally{busy.value=false}
}
</script>

<template>
<section class="models">
  <header class="titleRow">
    <div><h1>模型配置</h1><p>管理运维助手的模型连接、数据范围与费用</p></div>
    <button class="secondary" :disabled="busy" @click="load">重新加载</button>
  </header>
  <p v-if="error" role="alert">{{error}}</p>
  <p v-if="message" role="status">{{message}}</p>
  <p v-if="busy">正在处理…</p>
  <template v-if="status">
    <p v-if="status.damaged" role="alert">无法解密已有配置，已停用模型。请检查 Windows 账号，或清除后重新配置。</p>
    <div class="modelGrid">
      <div class="box">
        <h2><Connection/>千问 AI 平台 <small>{{status.configured?'已配置':'待配置'}}</small></h2>
        <div class="row"><span>接入区域</span><b>华北 2 · 北京</b></div>
        <div class="row"><span>模型版本</span><code>{{status.model}}</code></div>
        <div class="row"><span>Base URL</span><code>{{status.base_url}}</code></div>
        <p>仅允许已审核的北京接口。若浏览器提示连接不安全，请勿输入密钥。</p>
        <label class="field"><b>API Key</b>
          <input type="password" ref="key" autocomplete="new-password" spellcheck="false" maxlength="256" :disabled="busy"
            :placeholder="status.configured?'已配置，留空沿用，输入新密钥替换':'请输入北京地域密钥'">
        </label>
        <label class="field"><b>保存方式</b>
          <select v-model="draft.persistent"><option :value="false">仅本次运行 · 内存</option><option :value="true">Windows 本机加密 · DPAPI</option></select>
        </label>
        <p>{{draft.persistent?'同一 Windows 用户重启控制台时恢复配置。':'停止后端后失效。保存时会移除此前的本机密文。'}}</p>
        <h3>使用范围</h3>
        <label><input type="checkbox" v-model="draft.enabled">启用千问工具选择</label>
        <label><input type="checkbox" :disabled="!draft.enabled" v-model="draft.transcript">允许逐次授权发送听写文字</label>
        <label><input type="checkbox" :disabled="!draft.enabled" v-model="draft.diagnosis">允许逐次预览授权的故障诊断</label>
        <p>录音留在本机。命令执行仍需确认，并受主机权限和白名单限制。</p>
      </div>
      <div class="side">
        <div class="box">
          <h2><Lock/>调用预算</h2>
          <div class="row"><span>累计已预占</span><b>{{status.used}} 次 · {{cost(status.used)}}</b></div>
          <label class="row">累计调用上限<select v-model="draft.limit"><option v-for="n in [4,5,6,7]" :key="n" :value="n">{{n}} 次</option></select></label>
          <div class="row"><span>对应费用上限</span><b>{{cost(draft.limit)}}</b></div>
          <div class="quota">可新增 {{remaining}} 次 · {{cost(remaining)}}</div>
          <p>按每次 {{cost(1)}} 预占。失败不返还，换密钥和重启不重置，以供应商实际账单为准。</p>
        </div>
        <div class="box">
          <h2><Key/>当前生效</h2>
          <p>{{status.options?.enabled?'千问工具选择':'本地规则'}} · {{!status.configured?'无密钥':status.options?.persistent?'本机加密':'仅内存'}}</p>
          <button class="secondary" :disabled="busy||!status.options?.enabled||status.used>=status.options.limit" @click="open('test')">测试连接 · 占用 1 次</button>
          <router-link to="/assistant">打开运维助手 →</router-link>
        </div>
      </div>
    </div>
    <div class="footer">
      <button class="secondary remove" v-if="status.configured||status.damaged" :disabled="busy" @click="open('clear')">清除密钥</button>
      <button class="secondary" :disabled="busy" @click="check">本地检查</button>
      <button :disabled="busy" @click="open('save')">保存配置</button>
    </div>
    <dialog ref="dialog" @cancel="cancel" aria-labelledby="modal-title">
      <h2 id="modal-title">{{action==='test'?'确认付费测试':action==='clear'?'清除本机密钥':'确认保存配置'}}</h2>
      <template v-if="action==='test'">
        <p>使用已保存的密钥。发送固定问题「这台机器开机多久了？」、系统提示和授权工具定义。预占 {{cost(1)}}，不执行命令。</p>
        <label>权限范围<select v-model="target"><option v-for="h in hosts" :key="h.id" :value="h.id">{{h.name}}</option></select></label>
      </template>
      <template v-else>
        <p>{{action==='clear'?'移除本机密钥并停用模型。不会注销供应商密钥。':'保存立即生效，旧提议失效。此操作不调用模型。'}}</p>
        <label class="field">管理员登录密码<input type="password" ref="password" maxlength="128" autocomplete="off" @keydown.enter.prevent="apply"></label>
      </template>
      <div class="footer"><button class="secondary" @click="cancel">取消</button>
        <button :disabled="busy" @click="apply">{{action==='test'?'同意本次付费测试':action==='clear'?'确认清除':'确认保存'}}</button></div>
    </dialog>
  </template>
</section>
</template>

<style scoped>
.models{min-width:0;line-height:1.55;overflow-wrap:anywhere}
.modelGrid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(300px,1fr);gap:18px}
.models .box,.side,.field,dialog[open]{display:grid;align-content:start;gap:14px;min-width:0}
.models h2,.models label:not(.field),.row,.footer{display:flex;align-items:center;gap:10px}
.models h2{margin-bottom:6px}.models h3{border-top:1px solid var(--line);padding-top:18px}
.models h2 svg{color:var(--accent)}.models small{margin-left:auto;font-weight:400;font-size:inherit}
.modelGrid>.box>.row{display:grid;grid-template-columns:clamp(96px,9vw,160px) minmax(0,1fr);align-items:start}
.row{justify-content:space-between;flex-wrap:wrap}.row span{color:var(--sub)}
.models code{font:inherit;font-variant-numeric:tabular-nums;color:var(--ink)}.field{gap:6px}.models input[type=checkbox]{min-height:16px;width:16px;margin:0;accent-color:var(--accent)}
.quota,.models [role]{padding:12px;border-radius:8px;background:var(--tint);color:var(--accent)}
.models [role]{margin-bottom:16px}.models [role=alert]{color:var(--bad)}
.footer{justify-content:flex-end;margin-top:16px;flex-wrap:wrap}.models button.remove{margin-right:auto;color:var(--bad)}
dialog{background:var(--paper);color:var(--ink);border:1px solid var(--line);border-radius:14px;width:min(420px,94vw)}
dialog::backdrop{background:#0b172962}
@media(max-width:1150px){.modelGrid>.box>.row{grid-template-columns:1fr;gap:2px}}
@media(max-width:960px){.modelGrid{grid-template-columns:1fr}.models .titleRow{flex-wrap:wrap}}
</style>
