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
function draw(){
  chart.setOption({
    animation: false, color:['#206bec','#16a18b','#9265d8'],
    legend: { left: 4, top:0, itemWidth:16, itemHeight:8, textStyle:{ color:'#51657e' } },
    tooltip:{ trigger:'axis', renderMode:'richText', confine:true },
    grid: {left:10, right:26, top:42, bottom:6, containLabel:true},
    xAxis:{type:'time', min:Date.parse(props.start), max: Date.parse(props.end),
      splitNumber:5, axisLine:{show:false}, axisTick:{show:false},
      axisLabel:{color:'#798ba4',hideOverlap:true,formatter:(v:number)=>time(new Date(v).toISOString()).slice(0,5)}},
    yAxis:{type:'value',min:0,splitNumber:4,axisLabel:{color:'#798ba4',formatter:'{value}'+props.unit},
      splitLine:{lineStyle:{type:'dashed',color:'#e6edf3'}}},
    series:props.lines.map(([name,key,device])=>({
      name, type:'line', connectNulls:false, showSymbol:props.points.length<5, symbolSize:6,
      lineStyle:{width:2}, areaStyle:{opacity:.055},
      data:series(props.points,key,device)
    }))
  },true)
}
onMounted(()=>{
  chart=init(container.value!)
  observer=new ResizeObserver(()=>chart.resize())
  observer.observe(container.value!)
  draw()
})
watch(()=>[props.points,props.lines],draw)
onBeforeUnmount(()=>{ observer.disconnect(); chart.dispose() })
</script>
<template><div ref="container" class="trend" aria-label="采集时间序列"></div></template>
