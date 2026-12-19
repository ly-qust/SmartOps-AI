import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { createRouter, createWebHashHistory } from 'vue-router'
import Console from './Console.vue'
const Dashboard = () => import('./Dashboard.vue')
import Health from './App.vue'
import 'element-plus/theme-chalk/el-dialog.css'
import 'element-plus/theme-chalk/el-overlay.css'
import 'element-plus/theme-chalk/el-message-box.css'
import 'element-plus/theme-chalk/el-button.css'
import 'element-plus/theme-chalk/base.css'
import './console.css'

const router = createRouter({ history: createWebHashHistory(), routes: [
  { path: '/', name: 'overview', component: Dashboard },
  { path: '/hosts', name: 'hosts', component: Dashboard },
  { path: '/hosts/:id', name: 'detail', component: Dashboard },
  { path: '/monitor/:id?', name: 'monitor', component: Dashboard },
  { path: '/status', name: 'status', component: Health },
  { path: '/:catchAll(.*)', redirect: '/' },
] })
createApp(Console).use(createPinia()).use(router).mount('#app')
