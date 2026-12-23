<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { series, time, type Point } from './api'

use([LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])
const props = defineProps<{ points: Point[]; lines: string[][]; unit:string; start:string; end:string }>()
const container = ref<HTMLDivElement>()
let chart: ECharts
let observer: ResizeObserver
let theme: MutationObserver
function draw(){
  const dark=document.documentElement.classList.contains('darkMode')
  const label=dark?'#afc3de':'#51657e'
  chart.setOption({
    animation: false, color:dark?['#68a5ff','#49d5ba','#c99afa']:['#206bec','#16a18b','#9265d8'],
    legend: { left: 4, top:0, itemWidth:16, itemHeight:8, textStyle:{ color:label } },
    tooltip:{ trigger:'axis', renderMode:'richText', confine:true,
      valueFormatter:(value:unknown)=>{const v=Array.isArray(value)?value[value.length-1]:value;return typeof v==='number'&&Number.isFinite(v)?v.toLocaleString('zh-CN',{maximumFractionDigits:2})+props.unit:'—'} },
    grid: {left:10, right:26, top:42, bottom:6, containLabel:true},
    xAxis:{type:'time', min:Date.parse(props.start), max: Date.parse(props.end),
      splitNumber:5, axisLine:{show:false}, axisTick:{show:false},
      axisLabel:{color:'#798ba4',hideOverlap:true,formatter:(v:number)=>time(new Date(v).toISOString()).slice(0,5)}},
    yAxis:{type:'value',min:0,splitNumber:4,axisLabel:{color:'#798ba4',formatter:'{value}'+props.unit},
      splitLine:{lineStyle:{type:'dashed',color:dark?'#334962':'#e6edf3'}}},
    series:props.lines.map(([name,key,device])=>({
      name, type:'line', connectNulls:false, showSymbol:props.points.length<=15, symbolSize:4,
      lineStyle:{width:2}, areaStyle:{opacity:.09},
      data:series(props.points,key,device)
    }))
  },true)
}
onMounted(()=>{
  chart=init(container.value!)
  observer=new ResizeObserver(()=>chart.resize())
  observer.observe(container.value!)
  theme=new MutationObserver(draw)
  theme.observe(document.documentElement,{attributes:true,attributeFilter:['class']})
  draw()
})
watch(()=>[props.points,props.lines],draw)
onBeforeUnmount(()=>{ observer.disconnect();theme.disconnect(); chart.dispose() })
</script>
<template><div ref="container" class="trend" aria-label="采集时间序列"></div></template>
