import {expect,test} from 'vitest'
import {rankProcesses,serviceState,type ProcessRow} from '../src/runtime'

test('同 PID 不同实例、预热、零与缺失',()=>{
  const a:ProcessRow={pid:5,name:'worker',started:'a',cpu:null,state:'exited',rss:null,memory_pct:null,quality:'exited'}
  const rows=[a,{...a,started:'b',state:'S',cpu:0,rss:30},{...a,pid:6,state:'R',cpu:230,rss:2}]
  expect(rankProcesses(rows,'5','','cpu',0).map(r=>r.started)).toEqual(['b','a'])
  expect(rankProcesses(rows,'WORK','','cpu',1)[0].pid).toBe(6)
  expect(rankProcesses(rows,'','','rss',5).map(r=>r.pid)).toEqual([5,6])
  expect(rankProcesses(rows,'','exited','cpu',1)).toEqual([])
  expect(rows[0]).toEqual(a)
})
test('区分服务不可用、未安装、未运行和失败',()=>{
  const base={name:'demo.service',availability:'ok' as const}
  expect(serviceState({...base,availability:'missing'})).toBe('未安装')
  expect(serviceState({...base,availability:'unavailable'})).toBe('无法读取')
  expect(serviceState({...base,active:'inactive'})).toBe('未运行')
  expect(serviceState({...base,active:'failed'})).toBe('失败')
})
