import { defineStore } from 'pinia'
import { ref } from 'vue'

export type Host = {
  id: string; name: string; scope: string; interval_s: number; hostname: string | null
  os: string | null; agent_id: string | null; last_seen_at: string | null
  status: 'online' | 'unknown' | 'offline'
}
export type Numbers = Record<string, number | null>
export type Point = {
  batch_id: string; sampled_at: string; received_at: string; interval_s: number
  freshness: 'fresh' | 'stale'; metrics: Numbers; quality: Record<string, string>
  devices: Array<{kind:string; device_key:string; metrics: Numbers; quality:Record<string,string>}>
}
type Identity = {login:string;role:string;csrf:string}
export class ApiError extends Error {
  constructor(readonly status:number, message:string){ super(message) }
}
export const useSession = defineStore('session', () => {
  const user = ref<Identity | null>(null)
  async function api<T>(path:string, method='GET', body?:unknown, signal?:AbortSignal):Promise<T> {
    const timeout = AbortSignal.timeout(8000)
    const res = await fetch('/api/v1/' + path, {
      method, signal: signal ? AbortSignal.any([signal, timeout]) : timeout, cache:'no-store',
      headers: {'Content-Type':'application/json', 'X-CSRF-Token':user.value?.csrf || ''},
      body: body === undefined ? undefined : JSON.stringify(body)
    })
    if (res.status === 401) user.value = null
    if (!res.ok) {
      const reasons:Record<number,string> = {
        401:'账号或密码错误，或登录已过期', 403:'操作被拒绝，请重新登录',
        404:'主机不存在或无访问权限', 409:'名称重复或主机已绑定',
        422:'请检查输入格式与查询范围', 429:'请求过于频繁，请稍后重试',
        503:'数据库暂不可用，请检查系统状态',
      }
      throw new ApiError(res.status, reasons[res.status] || '请求失败，请检查服务连接')
    }
    return res.status === 204 ? undefined as T : res.json()
  }
  async function authenticate(body?:{login:string;password:string}) {
    user.value = await api<Identity>('session',body ? 'POST':'GET',body)
  }
  async function logout() {
    await api('session','DELETE')
    user.value = null
  }
  return {user, api, authenticate, logout}
})

export function series(points:Point[], key:string, device?:string) {
  const data: Array<[number,number|null]> = []
  let last = 0
  for(const p of points) {
    const at = Date.parse(p.sampled_at)
    if(last && at-last > p.interval_s*1500) data.push([last + p.interval_s*1000, null])
    const metrics = device ? p.devices.find(d=>d.device_key===device)?.metrics : p.metrics
    data.push([at,metrics?.[key] ?? null])
    last = at
  }
  return data
}

export const time = (s?:string|null) => s ? new Date(s).toLocaleTimeString('zh-CN',{hour12:false}) : '—'
export const percent = (n?:number|null) => n == null ? '—' : n.toFixed(1)+'%'
export const capacity = (n?:number|null) => n == null ? '—' : (n/1073741824).toFixed(2)+' GiB'
export const rate = (n?:number|null) => n == null ? '—' : n<1024 ? n.toFixed(1)+' B/s' : (n/1024).toFixed(1)+' KiB/s'
export const statuses = {online:'在线',offline:'离线',unknown:'未知'}
