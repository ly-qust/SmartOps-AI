import {it,expect} from 'vitest'
import {prepare} from '../src/localAudio'

it('拒绝静音、低音量和过长录音',()=>{
  expect(()=>prepare(new Float32Array(32000))).toThrow('静音')
  expect(()=>prepare(new Float32Array(32000).fill(.002))).toThrow('音量')
  expect(()=>prepare(new Float32Array(100000).fill(.2))).toThrow('五秒')
})
it('晚开口时去掉前后静音，输出仍为有界的小端 PCM',()=>{
  const samples=new Float32Array(112000)
  samples.fill(.08,70000,85000)
  const result=prepare(samples)
  const raw=atob(result.pcm)
  expect(raw.length).toBeLessThan(50000)
  expect(raw.length%2).toBe(0)
  expect(result.peak).toBe(8)
})

it('持续底噪不挤占五秒上限，手动结束也保留句尾静音',()=>{
  const samples=new Float32Array(112000).fill(.009)
  samples.fill(.09,96000)
  const raw=atob(prepare(samples).pcm)
  expect(raw.length).toBe(2*(3200+16000+4800))
  expect(raw.endsWith(String.fromCharCode(0).repeat(9600))).toBe(true)
})

it('仅神经听写支持 12 秒有效音频，超长拒绝',()=>{
  expect(atob(prepare(new Float32Array(192000).fill(.1),true).pcm).length).toBe(384000)
  expect(()=>prepare(new Float32Array(192320).fill(.1),true)).toThrow('12 秒')
})
