import type {Host} from './api'
export type Rule={interval_s:number;timeout_s:number;retries:number;failures:number;successes:number;codes:number[];level:string}
export type Site={id:string;name:string;endpoint:string;location:string;state:string;active_id:number|null;stale:boolean;version:number;since_at:string|null;
  last_at:string|null;streak:number;rule:Rule;rights:string[];mail_enabled:boolean;route:string|null}
export type Incident={id:number;pid:string;name:string;location:string;level:string;version:number;handling:string;
  first_at:string;fired_at:string;good_at:string|null;recovered_at:string|null}
export type History={source?:{source:string;host_id:string}|null;gap_until:string|null;items:{id:number;log_ref?:string|null;version:number;scheduled_at:string;received_at:string|null;decision:string;reason:string;
  incident_id?:number|null;phase?:string|null;gap_count:number;late:string|null;final_request_id:string|null;upstream_status:number|null;
  attempts:{request_id:string;status:number|null;ms:number;reason:string}[]}[];hosts:Host[];start:string;end:string}
export type Detail={events:{actor:string|null;action:string;occurred_at:string;note:string|null}[];
  mail:{transition_name:string;attempts:number;state:string;reason:string|null}[]}
export const labels:Record<string,string>={
  first:'首次异常',good:'恢复首点',during:'事件期间',
  ok:'正常',fail:'异常',unknown:'未知',pending:'等待中',open:'待确认',acked:'已确认',closed:'人工已关闭',
  info:'提示',warning:'警告',critical:'严重',ack:'确认',note:'备注',close:'人工关闭',configure:'配置规则',read:'读取',
  fired:'触发',recovered:'恢复',sending:'发送中',accepted:'渠道已接受',retry:'等待重试',failed:'投递失败',
  missing:'调度缺测',policy:'出口拒绝',tls:'证书或握手失败',timeout:'超时',dns:'域名解析失败',connection:'连接失败',
  protocol:'响应不合规',http_status:'状态码异常',redirect:'重定向未跟随',policy_changed:'收件策略已变更',
  worker_lost:'发送进程中断',smtp_refused:'邮件渠道拒绝',connect:'邮件连接失败',lost_reply:'回执未知'
}
export async function collect<T>(get:(path:string)=>Promise<{items:T[];next_cursor:number|null}>,path:string){
  let cursor=0
  const result:T[]=[]
  do{
    const page=await get(path+'?cursor='+cursor)
    result.push(...page.items)
    cursor=page.next_cursor||0
  }while(cursor)
  return result
}
