<script setup lang="ts">
import {ref, computed, onMounted, watch} from 'vue'
import {useRouter,useRoute} from 'vue-router'
import {Grid, Monitor, TrendCharts, CircleCheck, Expand, Fold, SwitchButton, Lock, User, Sunny, Moon} from '@element-plus/icons-vue'
import {roleLabels,useSession} from './api'
import {Setting,Bell,Connection,ChatDotRound} from '@element-plus/icons-vue'
const auth=useSession(), router=useRouter(), route=useRoute()
const login=ref(''), password=ref(''), error=ref(''), loading=ref(true), busy=ref(false)
const compact=ref(localStorage.getItem('smartops-nav')==='compact')
const menu=ref(false),account=ref(false)
function toggle(){
  if(matchMedia('(max-width:850px)').matches){menu.value=!menu.value;return}
  compact.value=!compact.value
  localStorage.setItem('smartops-nav',compact.value?'compact':'full')
}
const dark=ref(localStorage.getItem('smartops-theme')==='dark')
function theme(){
  document.documentElement.classList.toggle('darkMode',dark.value)
  localStorage.setItem('smartops-theme',dark.value?'dark':'light')
}
theme()
const nav=computed(()=>[
  {icon:Grid,label:'综合概览',to:'/',active:route.name==='overview'},
  {icon:Monitor,label:'主机管理',to:'/hosts',active:['hosts','detail'].includes(String(route.name))},
  {icon:TrendCharts,label:'实时监控',to:'/monitor'+(!route.query.archived&&['detail','monitor'].includes(String(route.name))&&route.params.id?'/'+route.params.id:''),active:route.name==='monitor'},
  ...(auth.user?.sites?[
    {icon:Connection,label:'网站监控',to:'/sites',active:route.name==='sites'},
    {icon:Bell,label:'告警中心',to:'/alerts',active:['alerts','evidence'].includes(String(route.name))}]:[]),
  {icon:ChatDotRound,label:'运维助手',to:'/assistant',active:route.name==='assistant'},
  ...(auth.user?.role==='admin'?[{icon:User,label:'用户与权限',to:'/access',active:route.name==='access'}]:[]),
  ...(auth.user?.role==='admin'&&auth.user.login==='ops-local'?[{icon:Setting,label:'模型配置',to:'/models',active:route.name==='models'}]:[]),
  {icon:CircleCheck,label:'系统状态',to:'/status',active:route.name==='status'}])
const section=computed(()=>nav.value.find(n=>n.active))
watch(()=>route.fullPath,()=>{menu.value=false;account.value=false;window.scrollTo(0,0)})
watch(section,n=>{document.title=(auth.user?n?.label||'运维工作台':'登录')+' · SmartOps AI'},{immediate:true})
onMounted(async()=>{
  try{await auth.authenticate()}catch(e){error.value=(e as Error).message.includes('登录已过期')?'':(e as Error).message}
  finally{loading.value=false}
})
async function signIn(){
  busy.value=true
  try{await auth.authenticate({login:login.value,password:password.value}); error.value=''}
  catch(e){error.value=(e as Error).message}finally{password.value='';busy.value=false}
}
async function signOut(){
  account.value=false;menu.value=false;login.value=''
  try{await auth.logout();error.value='';await router.replace('/')}
  catch{error.value='退出未确认，请检查连接并重试'}
}
</script>
<template>
<div class="console" :class="{compact,menu}" @keydown.esc="menu=false;account=false" @click="account=false">
  <div v-if="loading" class="notice">正在验证会话…</div>
  <div v-else-if="!auth.user&&route.name==='status'">
    <router-link class="back" to="/">‹ 返回登录</router-link><router-view/>
  </div>
  <div v-else-if="!auth.user" class="login">
    <section class="intro">
      <strong>SmartOps <i>AI</i></strong>
      <svg class="topology" viewBox="0 0 520 235" aria-hidden="true">
        <defs><pattern id="dots" width="16" height="16" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#396083"/></pattern></defs>
        <rect width="520" height="235" fill="url(#dots)"/>
        <g fill="none" stroke="#447695" stroke-width="2"><path v-for="y in [38,118,198]" :key="y" :d="'M60 '+y+' H130 Q150 '+y+' 150 118 H370 Q370 '+y+' 390 '+y+' H460'"/></g>
        <g v-for="x in [52,468]" :key="x"><rect v-for="y in [21,101,181]" :key="y" :x="x-24" :y="y" width="48" height="34" rx="8" fill="#183550" stroke="#45769c"/><path v-for="y in [38,118,198]" :key="'l'+y" :d="'M'+(x-12)+' '+y+'h23'" stroke="#61e6ce" stroke-dasharray="4 4" stroke-width="4"/></g>
        <circle cx="260" cy="118" r="64" fill="#112b46" stroke="#345a76"/><circle cx="260" cy="118" r="48" fill="#5be0c4"/>
        <path d="M228 118h16l10-24 13 47 10-23h15" stroke="#10263c" stroke-width="6" fill="none" stroke-linejoin="round"/>
      </svg>
      <h2>从监控到诊断</h2><p>掌握主机与网站状态，沿告警追踪故障证据。</p>
    </section>
    <form class="box" @submit.prevent="signIn">
      <div class="brand"><span class="mark"><TrendCharts/></span>SmartOps <em>AI</em></div>
      <h1>登录运维平台</h1>
      <label>账号<input v-model="login" autocomplete="username" required maxlength="64"></label>
      <label>密码<input v-model="password" type="password" autocomplete="current-password" required maxlength="128"></label>
      <p role="alert" class="danger">{{error}}</p>
      <button :disabled="busy"><Lock/>{{busy?'正在登录':'登录'}}</button>
      <details class="help"><summary>如何获取账号？</summary><p>请联系部署管理员。本机持久环境请先停止控制台，再在项目目录运行 .\deploy\portal.ps1 -Init 为 ops-local 设置密码，然后启动控制台。没有默认密码。</p></details>
      <router-link to="/status">查看系统状态</router-link>
    </form>
  </div>
  <template v-else>
    <div v-if="menu" class="scrim" @click="menu=false"></div>
    <aside>
      <div class="brand"><span class="mark"><TrendCharts/></span><span class="word">SmartOps <em>AI</em></span></div>
      <nav><template v-for="n in nav" :key="n.label">
        <small v-if="['综合概览','运维助手','用户与权限'].includes(n.label)" class="word">{{n.label==='综合概览'?'监控中心':n.label==='运维助手'?'智能运维':'系统管理'}}</small>
        <router-link @click="menu=false" :title="n.label" :aria-label="n.label" :class="{selected:n.active}" :to="n.to">
        <component :is="n.icon"/><span class="word">{{n.label}}</span>
      </router-link></template></nav>
      <div class="local"><Lock/><span class="word">本地控制台</span></div>
    </aside>
    <div class="work">
      <div class="top"><button aria-label="切换菜单" @click="toggle"><component :is="compact?Expand:Fold"/></button>
      <div class="crumb"><router-link to="/">工作台</router-link>　/　<router-link v-if="section && ['detail','evidence'].includes(String(route.name))" :to="section.to">{{section.label}}</router-link><span v-else>{{section?.label}}</span>{{route.name==='evidence'?'　/　诊断':route.name==='detail'?'　/　详情':''}}</div>
      <button class="theme" aria-label="切换主题" @click="dark=!dark;theme()"><Sunny v-if="dark"/><Moon v-else/></button>
      <router-link class="bell" v-if="auth.user.sites" aria-label="打开告警" to="/alerts"><Bell/></router-link>
      <button aria-label="用户菜单" :aria-expanded="account" @click.stop="account=!account"><span class="avatar">{{auth.user.login[0].toUpperCase()}}</span><span class="userName">{{auth.user.login}} · {{roleLabels[auth.user.role]}} ⌄</span></button>
      <div v-if="account" class="box userMenu"><b>{{auth.user.login}}</b><p>{{roleLabels[auth.user.role]}}</p>
        <router-link v-if="auth.user.role==='admin'" to="/access">用户与权限</router-link>
        <button aria-label="退出登录" title="退出登录" @click="signOut"><SwitchButton/>退出登录</button></div></div>
      <p role="alert" class="danger" v-if="error">{{error}}</p>
      <div class="content"><router-view/></div>
    </div>
  </template>
</div>
</template>
