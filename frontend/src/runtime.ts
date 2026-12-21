import {ApiError,useSession} from './api'

export type Topic='processes'|'services'
export type Snapshot={status:string;observed_at:string;truncated?:boolean;items:ProcessRow[]|ServiceRow[]}

export async function loadSnapshot(host:string,topic:Topic,signal:AbortSignal):Promise<Snapshot>{
  const auth=useSession()
  const path='hosts/'+host+'/'+topic
  try{
    const {read_id}=await auth.api<{read_id:string}>(path,'POST',{},signal)
    const until=Date.now()+42000
    while(!signal.aborted && Date.now()<until){
      await new Promise(resolve=>setTimeout(resolve,900))
      const data=await auth.api<Snapshot & {state:string}>(path+'/'+read_id,'GET',undefined,signal)
      if(data.state==='succeeded')return data
      if(!['queued','running'].includes(data.state))break
    }
    throw Error('未取得有效快照，请检查读取器或重新查询。')
  }catch(e){
    if(e instanceof ApiError && e.status===403)throw Error('该主机未登记此来源或当前账号无读取权限。')
    throw e
  }
}

export type ProcessRow = {
  name:string;pid:number;started:string;state:string;cpu:number|null;rss:number|null
  memory_pct:number|null;quality:'valid'|'warmup'|'reset'|'exited'
}
export type ServiceRow = {
  name:string;availability:'ok'|'missing'|'unavailable';load?:string;active?:string;sub?:string
  changed?:string|null;result?:string|null;exit_at?:string|null;exit_code?:number|null;exit_status?:number|null
}
export const processStates:Record<string,string>={
  R:'运行', S:'睡眠', D:'不可中断睡眠', T:'暂停', t:'跟踪暂停', Z:'僵尸', X:'终止', I:'空闲', exited:'已退出'
}
export function rankProcesses(rows:ProcessRow[],query:string,state:string,metric:'cpu'|'rss',top:number){
  const key=query.trim().toLowerCase()
  const visible=rows.filter(r=>(!state||state===r.state)&&(r.name.toLowerCase().includes(key)||String(r.pid)===key))
  visible.sort((a,b)=>(b[metric]??-1)-(a[metric]??-1)||a.pid-b.pid||a.started.localeCompare(b.started))
  return top?visible.filter(r=>r[metric]!=null).slice(0,top):visible
}
export function serviceState(row:ServiceRow){
  if(row.availability==='missing')return '未安装'
  if(row.availability!=='ok')return '无法读取'
  if(row.load==='masked')return '已屏蔽'
  const states:Record<string,string>={active:'活动',inactive:'未运行',failed:'失败',activating:'启动中',deactivating:'停止中',reloading:'重新加载中'}
  return states[row.active||'']||row.active||'未知'
}
