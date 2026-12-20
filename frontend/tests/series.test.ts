import {test,expect} from 'vitest'
import {series, type Point, percent, rate} from '../src/api'

test('real zero and unavailable are different; insert a null inside a missing interval',()=>{
  const points=[0,15000,60000].map((t,i):Point=>({
    batch_id:String(i),quality:{},freshness:'fresh',received_at:new Date(100000+t).toISOString(),
    sampled_at:new Date(100000+t).toISOString(),interval_s:15,metrics:{cpu_pct:i===0?null:i===1?0:5},devices:[]
  }))
  expect(series(points,'cpu_pct')).toEqual([[100000,null],[115000,0],[130000,null],[160000,5]])
  expect(percent(null)).toBe('—')
  expect(rate(0)).toBe('0.0 B/s')
})

test('a missing device creates a gap even if another interface has traffic',()=>{
  const points=['ens33','eth1','ens33'].map((device_key,i):Point=>({
    batch_id:String(i),quality:{},freshness:'fresh',interval_s:15,metrics:{},
    sampled_at:new Date(100000+i*15000).toISOString(),received_at:new Date(101000+i*15000).toISOString(),
    devices:[{kind:'network',device_key,metrics:{rx_bytes_s:i*10},quality:{}}]
  }))
  expect(series(points,'rx_bytes_s','ens33')).toEqual([[100000,0],[115000,null],[130000,20]])
})

test('root replacement only breaks disk, a binding change breaks all series',()=>{
  const points=[[],['capacity'],['binding']].map((changes,i):Point=>({
    changes,batch_id:String(i),quality:{},freshness:'fresh',interval_s:15,metrics:{cpu_pct:1},
    sampled_at:new Date(100000+i*15000).toISOString(),received_at:new Date(101000+i*15000).toISOString(),
    devices:[{kind:'filesystem',device_key:'/',metrics:{fs_pct:50},quality:{}}]
  }))
  expect(series(points,'fs_pct','/').map(p=>p[1])).toEqual([50,null,50,null,50])
  expect(series(points,'cpu_pct').map(p=>p[1])).toEqual([1,1,null,1])
})
