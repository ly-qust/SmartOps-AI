<script setup lang="ts">
import {onMounted,ref,computed} from 'vue'
import {ElDialog} from 'element-plus'
import {useSession,type Host} from './api'
import {collect,labels,type Site,type Rule} from './sites'

const props=defineProps<{mode:'create'|'rule'|'grant'|'mail';site?:Site}>()
const emit=defineEmits<{close:[],saved:[id:string]}>()
const auth=useSession(),name=ref(''),endpoint=ref(''),channel=ref(props.site?.route||'')
const rule=ref<Rule>({...props.site?.rule||{interval_s:30,timeout_s:3,retries:1,failures:3,successes:2,codes:[200],level:'warning'}})
const codes=ref(rule.value.codes.join(',')),error=ref(''),busy=ref(false),ready=ref(false)
const opts=ref<{targets:{key:string;location:string;url:string}[];routes:string[]}>({targets:[],routes:[]})
const hosts=ref<Host[]>([]),links=ref<string[]>([])
type Account={id:number;login:string;role:string}
const users=ref<Account[]>([]),uid=ref(0),rights=ref<string[]>([]),grants=ref<Record<number,string[]>>({})
const actions=computed(()=>users.value.find(u=>u.id===uid.value)?.role==='operator'?['read','configure','ack','note','close']:['read'])
const base='probes/'+props.site?.id
function choose(){rights.value=[...(grants.value[uid.value]||[])].filter(a=>actions.value.includes(a))}
onMounted(async()=>{
  try{
    if(props.mode==='grant'){
      users.value=(await collect<Account>(p=>auth.api(p),'users')).filter(u=>u.role!=='admin')
      grants.value=await auth.api(base+'/grants')
      uid.value=users.value[0]?.id||0;choose()
    }else if(props.mode!=='rule'){
      opts.value=await auth.api('probes/options')
      if(props.mode==='create') hosts.value=await collect<Host>(p=>auth.api(p),'hosts')
    }
    ready.value=true
  }catch(e){error.value=(e as Error).message}
})
async function save(){
  if(busy.value)return
  busy.value=true;error.value=''
  try{
    let id=props.site?.id||''
    if(props.mode==='grant'){
      await auth.api(base+'/grants/'+uid.value,'PUT',{rights:rights.value.includes('read')?rights.value:[]})
    }else if(props.mode==='mail'){
      await auth.api(base+'/mail','PUT',{route:channel.value||null})
    }else{
      rule.value.codes=codes.value.split(/[,，]/).map(s=>Number(s.trim()))
      if(props.mode==='rule')await auth.api(base+'/rule','PUT',rule.value)
      else id=(await auth.api<{id:string}>('probes','POST',{name:name.value,endpoint:endpoint.value,
        route:channel.value||null,rule:rule.value,hosts:links.value})).id
    }
    emit('saved',id)
  }catch(e){error.value=(e as Error).message}finally{busy.value=false}
}
</script>
<template>
<el-dialog :model-value="true" :title="({create:'添加网站',rule:'配置规则',grant:'网站授权',mail:'邮件通知'})[mode]" width="min(560px,94vw)" top="5vh" @close="emit('close')">
  <p v-if="error" role="alert" class="danger">{{error}}</p>
  <p v-if="!ready&&!error">正在读取配置…</p>
  <form v-if="ready" class="siteForm" @submit.prevent="save">
    <strong v-if="site">{{site.name}} · {{site.location}}</strong>
    <template v-if="mode==='create'">
      <label>网站名称<input v-model.trim="name" required maxlength="80"></label>
      <label>授权目标与位置<select v-model="endpoint" required><option value="" disabled>选择已核准目标</option>
        <option v-for="t in opts.targets" :key="t.key" :value="t.key">{{t.location}} · {{t.url}}</option></select></label>
      <p v-if="!opts.targets.length">尚未登记目标。请在部署端配置 .local/sites.json，再重新打开。</p>
      <details><summary>关联主机（可选） · {{links.length}}</summary>
        <label v-for="h in hosts" :key="h.id" class="check"><input type="checkbox" v-model="links" :value="h.id">{{h.name}}</label>
      </details>
    </template>
    <template v-if="mode==='grant'">
      <label>账号<select aria-label="授权账号" v-model="uid" required @change="choose"><option v-for="u in users" :key="u.id" :value="u.id">{{u.login}}</option></select></label>
      <p v-if="!users.length">暂无非管理员账号</p>
      <label class="check" v-for="a in actions" :key="a"><input type="checkbox" v-model="rights" :value="a" :disabled="a!=='read'&&!rights.includes('read')">{{labels[a]}}</label>
      <p>取消读取将撤销此用户的全部网站权限。主机访问需要另行授权。</p>
    </template>
    <template v-if="mode==='rule'||mode==='create'">
      <div class="pair">
        <label>计划间隔（秒）<select v-model.number="rule.interval_s"><option v-for="n in [10,30,60,300]" :key="n">{{n}}</option></select></label>
        <label>级别<select v-model="rule.level"><option v-for="k in ['info','warning','critical']" :key="k" :value="k">{{labels[k]}}</option></select></label>
        <label>单次超时（秒）<input type="number" required min="1" max="15" v-model.number="rule.timeout_s"></label>
        <label>失败重试次数<input type="number" required min="0" max="2" v-model.number="rule.retries"></label>
        <label>连续失败触发<input type="number" required min="1" max="30" v-model.number="rule.failures"></label>
        <label>连续成功恢复<input type="number" required min="1" max="30" v-model.number="rule.successes"></label>
      </div>
      <label>正常状态码（2xx，逗号分隔）<input v-model="codes" required maxlength="127"></label>
      <p>总时限 {{rule.timeout_s*(1+rule.retries)+2}} 秒（含 2 秒调度余量），须小于间隔。保存后重新计数。</p>
    </template>
    <label v-if="mode==='create'||mode==='mail'">邮件接收范围<select v-model="channel"><option value="">不发邮件</option>
      <option v-for="r in opts.routes" :key="r">{{r}}</option></select>仅影响本网站后续故障与恢复通知。</label>
    <button :disabled="busy||(mode==='grant'&&!uid)||(mode==='create'&&!endpoint)">保存设置</button>
  </form>
</el-dialog>
</template>
<style>
.siteForm{display:grid;gap:12px;overflow-wrap:anywhere}
.siteForm .pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.siteForm .check{display:flex;align-items:center;gap:8px;margin:0}
.siteForm .check input{width:auto}
.siteForm label{min-width:0;margin:0}
.siteForm :is(input,select){width:100%;display:block}
.siteForm button{background:#1864d7!important;color:white}
</style>
