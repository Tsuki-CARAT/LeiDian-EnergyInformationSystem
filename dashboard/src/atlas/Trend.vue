<script setup lang="ts">
import {computed,ref} from 'vue'
import {time,format} from './data'
const p=defineProps<{values:number[][];start:number}>()
const selected=ref(-1)
const high=computed(()=>Math.max(4,Math.ceil(Math.max(...p.values.flat())/4)*4))
function path(k:number){
 const pts=p.values.map((v,i)=>[40+290*i/Math.max(1,p.values.length-1),144-130*v[k]/high.value])
 return pts.reduce((s,[x,y],i)=>{if(!i)return 'M'+x+' '+y
 const [u,v]=pts[i-1],mid=(u+x)/2
 return s+' C'+mid+' '+v+' '+mid+' '+y+' '+x+' '+y},'')
}
function locate(e:MouseEvent){
 const r=(e.currentTarget as SVGElement).getBoundingClientRect()
 selected.value=Math.max(0,Math.min(p.values.length-1,Math.round(((e.clientX-r.left)*336/r.width-40)/290*(p.values.length-1))))
}
</script>
<template>
<svg class="lineChart" viewBox="0 0 336 178" @mousemove="locate" @mouseleave="selected=-1">
 <g v-for="i in [0,1,2,3,4]"><path :d="'M40 '+(14+i*32.5)+'h290'" stroke="#2c3b50" stroke-dasharray="4 4"/><text x="31" :y="19+i*32.5" text-anchor="end">{{high*(4-i)/4}}</text></g>
 <g v-for="(color,k) in ['#ffc66e','#54e6e0']">
  <defs><linearGradient :id="'curve'+k" x2="0" y2="1"><stop :stop-color="color" stop-opacity=".33"/><stop offset="1" :stop-color="color" stop-opacity=".01"/></linearGradient></defs>
  <path :d="path(k)+' L330 144H40Z'" :fill="'url(#curve'+k+')'"/>
  <path :d="path(k)" fill="none" :stroke="color" stroke-width="2.6"/>
  <circle :cx="values.length===1?40:330" :cy="144-130*values.at(-1)![k]/high" r="4" :fill="color"/>
 </g>
 <text v-for="i in [0,1,2,3,4]" v-show="values.length>4||i===0" :x="40+72.5*i" y="170" :text-anchor="i===4?'end':'middle'">{{time(start+Math.round(i*(values.length-1)/4))}}</text>
 <g v-if="selected>=0&&values[selected]"><rect x="41" y="4" width="285" height="29" fill="#091322" rx="6"/><text x="50" y="24" style="fill:white">{{time(start+selected)}}　正 {{format(values[selected][0])}}　负 {{format(values[selected][1])}}</text></g>
</svg>
</template>
