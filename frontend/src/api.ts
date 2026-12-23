import { defineStore } from 'pinia'
import { ref } from 'vue'

export type Host = {
  id: string; name: string; scope: string; interval_s: number; hostname: string | null
  group_name:string;tags:string[];notes:string;archived_at:string|null
  expires_at:string|null;rotation_until:string|null;last_used_at:string|null
  os: string | null; agent_id: string | null; last_seen_at: string | null
  status: 'online' | 'unknown' | 'offline'
}
export type Numbers = Record<string, number | null>
export type Point = {
  changes?:string[]
  current_binding?:boolean; batch_id: string; sampled_at: string; received_at: string; interval_s: number
  freshness: 'fresh' | 'stale'; metrics: Numbers; quality: Record<string, string>
  details?: {quality?:Record<string,string>|null;cores:(number|null)[];blocks:Record<string,Numbers>;mounts:Record<string,Numbers>;ipv4:Record<string,string>
    processes:number|null;connections:number|null;cached_bytes:number|null;user_s:number|null;system_s:number|null;user_pct:number|null;system_pct:number|null}|null
  devices: Array<{kind:string; device_key:string; metrics: Numbers; quality:Record<string,string>}>
}
export const roleLabels = {admin:'管理员', operator:'运维人员', viewer:'只读观察者'} as const
export type Identity = {login:string;role:keyof typeof roleLabels;csrf:string;sites?:boolean}
export class ApiError extends Error {
  constructor(readonly status:number, message:string){ super(message) }
}
export const useSession = defineStore('session', () => {
  const user = ref<Identity | null>(null)
  async function api<T>(path:string, method='GET', body?:unknown, signal?:AbortSignal):Promise<T> {
    const timeout = AbortSignal.timeout(method==='POST' && (path.endsWith('/commands')||path.endsWith('/command-proposals')) ? 35000 : 8000)
    const res = await fetch('/api/v1/' + path, {
      method, mode:'same-origin', redirect:'error', signal: signal ? AbortSignal.any([signal, timeout]) : timeout, cache:'no-store',
      headers: {'Content-Type':'application/json', 'X-CSRF-Token':user.value?.csrf || ''},
      body: body === undefined ? undefined : JSON.stringify(body)
    })
    if (res.status === 401) user.value = null
    if (!res.ok) {
      const reasons:Record<number,string> = {
        401:'账号或密码错误，或登录已过期', 403:'操作被拒绝，请检查权限或会话状态',
        404:'主机不存在或无访问权限', 409:'名称重复或主机已绑定',
        422:'请检查输入格式与查询范围', 429:'请求过于频繁，请稍后重试',
        503:'数据库暂不可用，请检查系统状态',
      }
      const codes:Record<string,string>={login_taken:'账号已存在',rebind_for_interval:'请先撤销绑定，再调整采集周期并重新注册',expired:'凭证已过期，请撤销后重新注册',self_change:'不能修改自己的账号',
        binding_changed:'设备绑定已变化，请刷新后重新核对',admin_scope:'管理员已拥有全局读取权限',point_limit:'本次结果超出查询上限'}
      Object.assign(codes,{invalid_policy:'出口或邮件配置不可用，请检查私有配置',site_exists:'该网站名称或目标已登记',
        site_busy:'检查进行中或仍有活动故障，暂不能更改规则',already_handled:'处理状态已变化，请刷新',invalid_rights:'请核对账号角色和读取范围'})
      const code=await res.json().then(data=>data?.error?.code).catch(()=>undefined)
      Object.assign(codes,{center_disabled:'仅限默认本机控制台的 ops-local 管理员，终端指定模型时不可用',
        center_stale:'配置已变更，请重新加载',center_busy:'正在使用模型，请稍后再修改',reauth_failed:'管理员密码验证失败',
        center_storage:'本机密钥存储不可用，未应用更改',invalid_key:'密钥格式不符合要求',key_required:'请先填写 API Key'})
      Object.assign(codes,{model_scope:'请核对本次授权顺序、语音来源和诊断材料，未占用额度。',model_budget:'模型累计预算已用完',model_busy:'模型请求过于频繁，请稍后再试',
        unsafe_question:'仅支持不含地址、敏感字段和操作指令的中文只读问题',model_unavailable:'模型暂不可用，本次不会重试',
        model_denied:'未获模型调用权限',proposal_expired:'提议已失效或已使用',course_not_ready:'请在语音环节重新使用 Windows 离线输入，核对原句并在 60 秒内确认。',proposal_denied:'模型未返回有效的单项提议，已停止派发',read_only_scope:'仅允许白名单只读查询，已拒绝此操作'})
      throw new ApiError(res.status, codes[code] || reasons[res.status] || '请求失败，请检查服务连接')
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
    else if(last && (p.changes?.includes('binding') || (device==='/'&&p.changes?.length))) data.push([(last+at)/2,null])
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
