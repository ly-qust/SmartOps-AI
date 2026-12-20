<script setup lang="ts">
import {ref, computed, onMounted} from 'vue'
import {useRouter,useRoute} from 'vue-router'
import {Grid, Monitor, TrendCharts, CircleCheck, Expand, Fold, SwitchButton, Lock, User, Sunny, Moon} from '@element-plus/icons-vue'
import {roleLabels,useSession} from './api'
import {Bell,Connection} from '@element-plus/icons-vue'
const auth=useSession(), router=useRouter(), route=useRoute()
const login=ref(''), password=ref(''), error=ref(''), loading=ref(true), busy=ref(false)
const compact=ref(false)
const dark=ref(localStorage.getItem('smartops-theme')==='dark')
function theme(){
  document.documentElement.classList.toggle('darkMode',dark.value)
  localStorage.setItem('smartops-theme',dark.value?'dark':'light')
}
theme()
const nav=computed(()=>[
  {icon:Grid,label:'综合概览',to:'/',active:route.name==='overview'},
  {icon:Monitor,label:'主机管理',to:'/hosts',active:['hosts','detail'].includes(String(route.name))},
  ...(auth.user?.sites?[
    {icon:Connection,label:'网站监控',to:'/sites',active:route.name==='sites'},
    {icon:Bell,label:'告警中心',to:'/alerts',active:route.name==='alerts'}]:[]),
  {icon:TrendCharts,label:'实时监控',to:'/monitor'+(!route.query.archived&&route.params.id?'/'+route.params.id:''),active:route.name==='monitor'},
  ...(auth.user?.role==='admin'?[{icon:User,label:'用户与权限',to:'/access',active:route.name==='access'}]:[]),
  {icon:CircleCheck,label:'系统状态',to:'/status',active:route.name==='status'}])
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
  try{await auth.logout();error.value='';await router.replace('/')}
  catch{error.value='退出未确认，请检查连接并重试'}
}
</script>
<template>
<div class="console" :class="{compact}">
  <div v-if="loading" class="notice">正在验证会话…</div>
  <div v-else-if="!auth.user&&route.name==='status'">
    <router-link class="back" to="/">‹ 返回登录</router-link><router-view/>
  </div>
  <div v-else-if="!auth.user" class="login">
    <form class="box" @submit.prevent="signIn">
      <div class="brand"><span class="mark"><TrendCharts/></span>SmartOps <em>AI</em></div>
      <h1>登录运维平台</h1>
      <label>账号<input v-model="login" autocomplete="username" required maxlength="64"></label>
      <label>密码<input v-model="password" type="password" autocomplete="current-password" required maxlength="128"></label>
      <p role="alert" class="danger">{{error}}</p>
      <button :disabled="busy"><Lock/>{{busy?'正在登录':'登录'}}</button>
      <router-link to="/status">查看系统状态</router-link>
    </form>
  </div>
  <template v-else>
    <aside>
      <div class="brand"><span class="mark"><TrendCharts/></span><span class="word">SmartOps <em>AI</em></span></div>
      <nav><router-link v-for="n in nav" :key="n.label" :title="n.label" :aria-label="n.label" :class="{selected:n.active}" :to="n.to">
        <component :is="n.icon"/><span class="word">{{n.label}}</span>
      </router-link></nav>
      <div class="local"><Lock/><span class="word">本地开发环境</span></div>
    </aside>
    <div class="work">
      <div class="top"><button aria-label="切换菜单" @click="compact=!compact"><component :is="compact?Expand:Fold"/></button>
      <span>SmartOps AI　/　{{nav.find(n=>n.active)?.label}}</span>
      <button class="theme" aria-label="切换主题" @click="dark=!dark;theme()"><Sunny v-if="dark"/><Moon v-else/></button>
      <span class="avatar">{{auth.user.login[0].toUpperCase()}}</span>
      <span>{{roleLabels[auth.user.role] ?? '未知角色'}}</span>
      <button aria-label="退出登录" title="退出登录" @click="signOut"><SwitchButton/></button></div>
      <p role="alert" class="danger" v-if="error">{{error}}</p>
      <div class="content"><router-view/></div>
    </div>
  </template>
</div>
</template>
