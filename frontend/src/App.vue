<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { check, type Check, type Result } from './health'

type Run = { at: string; live: Result; ready: Result }
const checks: { id: Check; label: string; description: string }[] = [
  { id: 'live', label: 'API 服务', description: '验证 FastAPI 能否响应请求' },
  { id: 'ready', label: '数据库与迁移', description: '核对 MySQL 实例身份、迁移版本和归档表' },
]
const labels = { ok: '通过', unavailable: '未就绪', error: '检查失败' }
const busy = ref(false)
const history = ref<Run[]>([])
const latest = computed<Run | undefined>(() => history.value[0])
const passed = computed(() => checks.filter(c => latest.value?.[c.id] === 'ok').length)
const state = computed(() => busy.value ? 'waiting' : passed.value === 2 ? 'ok' : 'error')
const summary = computed(() => {
  if (busy.value) return '正在检查开发环境'
  if (latest.value?.live !== 'ok') return 'API 服务检查失败'
  if (latest.value?.ready === 'unavailable') return '数据库尚未就绪'
  return passed.value === 2 ? '开发环境已就绪' : '就绪检查失败'
})
async function refresh() {
  if (busy.value) return
  busy.value = true
  const [live, ready] = await Promise.all([check('live'), check('ready')])
  const at = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  history.value = [{ at, live, ready }, ...history.value].slice(0, 5)
  busy.value = false
}
onMounted(refresh)
</script>

<template>
  <header>
    <div class="wrap bar">
      <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
        <rect width="34" height="34" rx="10" fill="#44dfbd"/>
        <path d="M5 18h6l4-10 5 18 3-8h6" fill="none" stroke="#0e2738" stroke-width="3" stroke-linejoin="round"/>
      </svg>
      <strong>SmartOps <span>AI</span></strong>
      <small>本地开发</small>
    </div>
  </header>
  <main class="wrap">
    <div class="heading">
      <h1>环境检查</h1>
      <button @click="refresh" :disabled="busy">
        <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
          <path d="M17 8A7.3 7.3 0 1 0 16 14M17 3v5h-5"/>
        </svg>{{ busy ? '检查中' : '重新检查' }}
      </button>
    </div>

    <section class="panel" aria-label="检查结果">
      <div class="summary" :class="state" role="status">
        <svg class="ring" viewBox="0 0 72 72" aria-hidden="true">
          <circle cx="36" cy="36" r="31" stroke="currentColor" stroke-width="5" fill="none" opacity=".16"/>
          <circle cx="36" cy="36" r="31" stroke="currentColor" stroke-width="5" fill="none"
            transform="rotate(-90 36 36)" pathLength="100" :stroke-dasharray="(busy ? 0 : passed * 50) + ' 100'"/>
          <text x="36" y="42" fill="currentColor" text-anchor="middle">{{ busy ? '…' : passed + '/2' }}</text>
        </svg>
        <div>
          <h2>{{ summary }}</h2>
          <p v-if="busy">正在请求服务状态</p>
          <p v-else-if="state === 'ok'">两项检查均通过 · {{ latest?.at }}</p>
          <p v-else>请检查后端进程、证书和数据库迁移，然后重试。</p>
        </div>
      </div>
      <div v-for="c in checks" :key="c.id" class="item">
        <div><h3>{{ c.label }}</h3><p>{{ c.description }}</p></div>
        <code>/health/{{ c.id }}</code>
        <b :class="busy || !latest ? 'waiting' : latest[c.id]">
          {{ busy || !latest ? '检查中' : labels[latest[c.id]] }}
        </b>
      </div>
    </section>
    <div class="heading history">
      <h2>本次会话记录</h2><p>最近 5 次</p>
    </div>
    <section class="panel" aria-label="检查历史">
      <p class="empty" v-if="!history.length">等待首次检查完成</p>
      <table v-else>
        <thead><tr><th>本地时间</th><th>API 服务</th><th>数据库与迁移</th></tr></thead>
        <tbody>
          <tr v-for="(run, index) in history" :key="index">
            <td>{{ run.at }}</td>
            <td v-for="c in checks" :key="c.id" :class="run[c.id]">{{ labels[run[c.id]] }}</td>
          </tr>
        </tbody>
      </table>
    </section>
    <footer>此页只检查平台依赖，主机在线状态请查看综合概览。</footer>
  </main>
</template>
<style scoped src="./style.css"></style>
