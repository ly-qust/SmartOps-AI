<script setup lang="ts">
import {ref,onMounted,onBeforeUnmount} from 'vue'
import {useSession,roleLabels,type Identity} from './api'
import {ElMessageBox} from 'element-plus'

type Account={id:number;login:string;enabled:boolean;role:Identity['role'];current:boolean}
type Grant={id:string;name:string;archived:boolean;enabled:boolean}
type EventRow={id:number;actor:string|null;actor_type:string;subject:string|null;host:string|null;action:string;result:string;occurred_at:string}
type Page<T>={items:T[];next_cursor:number|null}
const auth=useSession()
const account=ref<Account>(), users=ref<Account[]>([]), grants=ref<Grant[]>([]), events=ref<EventRow[]>([])
const login=ref(''), password=ref(''), role=ref<Identity['role']>('viewer')
const busy=ref(false), error=ref(''), info=ref(''), tab=ref<'users'|'audit'>('users')
const next=ref<number|null>(null)
const labels:Record<string,string>={'grant.allow':'授予读取','grant.withdraw':'撤回读取','user.create':'创建账号',
'user.update':'更新账号','host.create':'创建主机','host.edit':'更新资产','host.archive':'归档主机',
'agent.bind':'绑定设备','agent.revoke':'撤销设备','agent.rotate':'轮换凭证','rotation.issue':'申请轮换',
'agent.online':'首次心跳','agent.recovered':'心跳恢复',
'enrollment.issue':'签发注册码',login:'登录',logout:'退出'}
const controller=new AbortController()
let timer:number
onBeforeUnmount(()=>{controller.abort();clearInterval(timer)})
async function all<T>(path:string){
  const items:T[]=[]
  let cursor=0
  do {
    const page:Page<T>=await auth.api(path+'?cursor='+cursor,'GET',undefined,controller.signal)
    items.push(...page.items)
    cursor=page.next_cursor||0
  }while(cursor)
  return items
}
async function execute(job:()=>Promise<void>){
  if(busy.value) return
  busy.value=true;error.value='';info.value=''
  try{
    const identity=await auth.api<Identity>('session','GET',undefined,controller.signal)
    if(identity.role!=='admin'||identity.csrf!==auth.user?.csrf){
      auth.user=identity
      clear()
      throw new Error('身份已变更，请重新进入。')
    }
    await job()
  }catch(e){
    clear()
    error.value=(e as Error).message
  }finally{busy.value=false}
}
function clear(){
  users.value=[];grants.value=[];events.value=[];account.value=undefined;next.value=null;password.value=''
}
async function show(u:Account){
  account.value={...u};grants.value=[]
  if(u.role!=='admin') grants.value=await all<Grant>('users/'+u.id+'/grants')
}
async function loadUsers(id=account.value?.id){
  users.value=await all<Account>('users')
  const selected=users.value.find(u=>u.id===id)??users.value.find(u=>!u.current)??users.value[0]
  if(selected) await show(selected)
}
async function audit(before:number|null){
  const page=await auth.api<Page<EventRow>>('audit'+(before?'?before='+before:''),'GET',undefined,controller.signal)
  events.value=before?[...events.value,...page.items]:page.items
  next.value=page.next_cursor
}
function refresh(){
  void execute(()=>tab.value==='users'?loadUsers():audit(null))
}
function go(to:'users'|'audit'){
  clear();tab.value=to;refresh()
}
onMounted(()=>{
  refresh()
  // 管理页仅周期复核身份，不覆盖正在编辑的内容。
  timer=window.setInterval(async()=>{
    if(busy.value || document.hidden || auth.user?.role!=='admin')return
    try{
      const u=await auth.api<Identity>('session','GET',undefined,controller.signal)
      if(u.role!=='admin'||u.csrf!==auth.user?.csrf){clear();auth.user=u}
    }catch{if(!controller.signal.aborted){clear();error.value='身份校验失败，请重新加载'}}
  },15000)
})
async function create(){
  await execute(async()=>{
    const result=await auth.api<{id:number}>('users','POST',{login:login.value,password:password.value,role:role.value})
    password.value='';login.value='';role.value='viewer'
    await loadUsers(result.id);info.value='账号已创建'
  })
}
async function update(){
  const u=account.value!
  try{await ElMessageBox.confirm('修改将注销该用户全部会话。管理员可访问全部主机，其他角色按已有直接授权读取。', '更新 '+u.login,{confirmButtonText:'保存并注销会话',cancelButtonText:'取消'})}catch{return}
  await execute(async()=>{
    await auth.api('users/'+u.id,'PATCH',{role:u.role,enabled:u.enabled})
    await loadUsers(u.id);info.value='账号已更新'
  })
}
async function change(g:Grant){
  const u=account.value!
  try{await ElMessageBox.confirm(u.login+' · '+g.name+'（含历史指标）',g.enabled?'撤回读取权限':'授予读取权限',{confirmButtonText:'确认',cancelButtonText:'取消'})}catch{return}
  await execute(async()=>{
    await auth.api('users/'+u.id+'/grants/'+g.id,'PUT',{enabled:!g.enabled})
    await loadUsers(u.id);info.value='主机授权已更新'
  })
}
</script>
<template>
<div class="titleRow"><div><h1>用户与权限</h1><p>管理登录身份、主机可见范围和操作记录</p></div>
<div class="actions" v-if="auth.user?.role==='admin'">
<button :disabled="busy" :class="{secondary:tab!=='users'}" @click="go('users')">账号与授权</button>
<button :disabled="busy" :class="{secondary:tab!=='audit'}" @click="go('audit')">操作审计</button>
<button :disabled="busy" class="secondary" @click="refresh">刷新</button></div></div>
<p v-if="auth.user?.role!=='admin'" class="notice">仅管理员可访问</p>
<template v-else>
<div v-if="error" role="alert" class="dataWarning failure">{{error}}<button @click="refresh">重新加载</button></div>
<p v-if="busy" role="status">正在处理…</p><p v-if="info" role="status" class="online">{{info}}</p>
<fieldset v-if="tab==='users'" :disabled="busy" class="manage">
<form class="box formRow" @submit.prevent="create">
<h3>创建账号</h3>
<input aria-label="新账号" placeholder="账号" v-model.trim="login" autocomplete="off" pattern="[a-zA-Z0-9_.\-]{1,64}" required>
<input aria-label="初始密码" placeholder="初始密码，至少 14 个字符" type="password" autocomplete="new-password" v-model="password" minlength="14" maxlength="128" required>
<select aria-label="新用户角色" v-model="role"><option v-for="(name,key) in roleLabels" :key="key" :value="key">{{name}}</option></select>
<button>创建用户</button></form>
<div class="columns">
<section class="box"><h3>账号 · {{users.length}}</h3>
<button v-for="u in users" :key="u.id" class="userRow" :class="{secondary:account?.id!==u.id}" @click="execute(()=>show(u))">
{{u.login}}{{u.current?'（我）':''}}<small>{{u.enabled?roleLabels[u.role]:'已停用'}}</small></button></section>
<section v-if="account" class="box"><h3>{{account.login}}</h3>
<div class="formRow" v-if="!account.current">
<select v-model="account.role" aria-label="修改角色"><option v-for="(name,key) in roleLabels" :key="key" :value="key">{{name}}</option></select>
<label><input type="checkbox" v-model="account.enabled"> 启用账号</label><button @click="update">保存设置</button></div>
<p v-else>不能修改自己的管理身份</p>
<h3>主机读取范围</h3>
<p v-if="users.find(u=>u.id===account?.id)?.role==='admin'">当前管理员可查看全部主机</p>
<p v-else-if="!grants.length">暂无主机</p>
<div class="record" v-for="g in grants" :key="g.id"><span>{{g.name}} {{g.archived?'· 已归档':''}}</span>
<button :class="{secondary:g.enabled}" @click="change(g)">{{g.enabled?'撤回授权':'授予读取'}}</button></div>
</section>
</div>
</fieldset>
<section v-else class="box"><h3>近期操作 · 不含常规快照</h3>
<p v-if="!busy&&!events.length">暂无记录</p>
<div class="record" v-for="e in events" :key="e.id">
<time>{{new Date(e.occurred_at).toLocaleString()}}</time>
<span>{{e.actor||e.actor_type}} → {{e.subject||e.host||'平台'}} {{e.subject&&e.host?'· '+e.host:''}}</span>
<b>{{labels[e.action]||e.action}}</b><span>{{e.result}}</span>
</div>
<button v-if="next" :disabled="busy" @click="execute(()=>audit(next))">查看更多</button></section>
</template>
</template>
