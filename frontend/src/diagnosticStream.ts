// POST 携带会话 CSRF。只解析本服务单行 JSON 事件，不自动重试或续传。
type Scope={conversation:string;turn:number;aid:number;host_id:string}
type Update={tool?:string;state?:string;text?:string}
export async function readDiagnosis<T>(res:Response,scope:Scope,signal:AbortSignal,
  update:(event:string,value:Update)=>void,model=false):Promise<T>{
  if(!res.ok||!res.body||res.headers.get('content-type')?.split(';')[0]!=='text/event-stream')
    throw Error('stream unavailable')
  const reader=res.body.getReader(),decoder=new TextDecoder('utf-8',{fatal:true})
  let buffer='',bytes=0,report:T|undefined
  try{
    while(true){
      const chunk=await reader.read()
      signal.throwIfAborted()
      if(chunk.done)throw Error('incomplete')
      bytes+=chunk.value.length
      if(bytes>131072)throw Error('too large')
      buffer+=decoder.decode(chunk.value,{stream:true})
      let end
      while((end=buffer.indexOf('\n\n'))>=0){
        signal.throwIfAborted()
        const match=/^event: (\w+)\ndata: (.+)$/.exec(buffer.slice(0,end))
        buffer=buffer.slice(end+2)
        if(!match)throw Error('frame')
        const [,event,json]=match, data=JSON.parse(json)
        if(Object.entries(scope).some(([k,v])=>data[k]!==v)||!data.payload)throw Error('scope')
        if(event==='done'&&report)return report
        if(report)throw Error('unexpected event')
        if(event==='report')report=data.payload
        else if(model?event==='model_delta'&&typeof data.payload.text==='string':['tool_start','tool_result','delta'].includes(event))update(event,data.payload)
        else throw Error('diagnosis failed')
      }
    }
  }finally{await reader.cancel().catch(()=>{})}
}
