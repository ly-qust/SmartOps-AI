import {expect,it} from 'vitest'
import {readDiagnosis} from '../src/diagnosticStream'

const scope={conversation:'c',turn:1,aid:2,host_id:'h'}
const event=(name:string,turn=1)=>'event: '+name+'\ndata: '+JSON.stringify({...scope,turn,payload:{text:'中文'}})+'\n\n'
function read(text:string,signal=new AbortController().signal){
  const body=new ReadableStream<Uint8Array>({start(c){
    for(const byte of new TextEncoder().encode(text))c.enqueue(Uint8Array.of(byte))
    c.close()
  }})
  return readDiagnosis(new Response(body,{headers:{'Content-Type':'text/event-stream'}}),scope,signal,()=>{})
}
it('跨字节分块后只接受有终止标记的本轮报告',async()=>{
  await expect(read(event('delta')+event('report')+event('done'))).resolves.toEqual({text:'中文'})
})
it.each([event('report'),event('done'),event('error'),event('report',2)+event('done'),
  event('report')+event('delta')+event('done'),'data: malformed\n\n'])('拒绝断流、错误与串轮 %s',async raw=>{
  await expect(read(raw)).rejects.toThrow()
})
it('取消后丢弃完整但迟到的报告',async()=>{
  await expect(read(event('report')+event('done'),AbortSignal.abort())).rejects.toThrow()
})

it('模型增量与本地事实分流，缺失结束帧不能采用结果',async()=>{
  const values:string[]=[]
  const decode=(body:string)=>readDiagnosis(new Response(body,{headers:{'Content-Type':'text/event-stream'}}),
    scope,new AbortController().signal,(kind,v)=>values.push(kind+v.text),true)
  await expect(read(event('model_delta'))).rejects.toThrow()
  await expect(decode(event('delta'))).rejects.toThrow()
  await expect(decode(event('model_delta')+event('report'))).rejects.toThrow()
  await expect(decode(event('model_delta')+event('report')+event('done'))).resolves.toEqual({text:'中文'})
  expect(values).toEqual(['model_delta中文','model_delta中文'])
})
