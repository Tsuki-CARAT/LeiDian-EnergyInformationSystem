<script setup lang="ts">
import {computed} from 'vue'
import {colors,pct} from '../course'

type Risk={line_id:string;risk_score:number;risk_level:string;exposed_towers:number;tower_count:number}
type Slot={time?:string;frame_time?:string;count:number;positive?:number;negative?:number}
type Data=Partial<Risk>&{
 frames?:Slot[];total_strokes?:number;rank?:Risk[];top_line?:Risk
 prob_mean?:number;top_cells?:{cell_id:number;probability:number}[]
}
const props=defineProps<{steps:{tool:string;args:{line_id?:string};result:{ok:boolean;data?:Data}}[]}>()
const panels=computed(()=>props.steps.flatMap(({tool,args,result},idx)=>{
 const d=result.data
 if(!result.ok||!d)return []
 const frames=tool==='query_lightning'?d.frames??[]:[]
 const peak=Math.max(1,...frames.map(f=>f.count))
 const split=frames.length>0&&frames.every(f=>Number.isFinite(f.positive)&&Number.isFinite(f.negative)&&Number(f.positive)+Number(f.negative)===f.count)
 const cells=tool==='query_grid_probability'?d.top_cells??[]:[]
 const lines=tool==='rank_risk_lines'?d.rank??[]:d.top_line?[d.top_line]:tool==='assess_line_risk'&&d.line_id?[d as Risk]:[]
 if(!frames.length&&!lines.length&&!cells.length)return []
 return [{idx,d,frames,peak,split,cells,lines,scope:args.line_id||'全域'}]
}))
const slotTime=(f:Slot)=>(f.time??f.frame_time??'').slice(11,16)
</script>

<template>
<section v-if="panels.length" class="plots" :class="{triple:panels.length===3}" aria-label="工具结果图表">
 <figure v-for="v of panels" :key="v.idx">
  <template v-if="v.frames.length">
   <figcaption>落雷频次 · {{v.scope}} <strong>{{v.d.total_strokes}} 次</strong></figcaption>
   <div class="columns">
    <div v-for="(f,i) in v.frames" :key="i" :title="slotTime(f)+'　'+f.count+' 次'+(v.split?'　正闪 '+f.positive+' / 负闪 '+f.negative:'')">
     <small v-if="v.frames.length<=8">{{f.count}}</small>
     <i class="neg" :style="{height:pct(f.count/v.peak)}"><i v-if="v.split&&f.count" class="pos" :style="{height:pct(f.positive!/f.count)}"/></i>
    </div>
   </div>
   <div class="axis"><span>{{slotTime(v.frames[0])}}</span><span v-if="v.split"><span class="gold">● 正闪</span>　<span class="ice">● 负闪</span></span><span v-else>每帧次数</span><span>{{slotTime(v.frames.at(-1)!)}}</span></div>
  </template>
  <template v-if="v.lines.length">
   <figcaption>{{v.d.top_line?'报告首位线路':'线路风险分'}} <small>暴露 / 总杆塔</small></figcaption>
   <div v-for="r in v.lines" :key="r.line_id" class="bar-row">
    <div class="axis"><span>{{r.line_id}}</span><strong :style="{color:colors[r.risk_level]}">{{r.risk_level}} · {{r.risk_score.toFixed(4)}}</strong><span>{{r.exposed_towers}} / {{r.tower_count}}</span></div>
    <i class="track"><i :style="{width:pct(r.risk_score),background:colors[r.risk_level]}"/></i>
    <div v-if="v.lines.length===1&&r.tower_count>0" class="exposure">
     <span :style="{background:'conic-gradient(#5fe7dd '+pct(r.exposed_towers/r.tower_count)+',#24445a 0)'}"></span>
     杆塔暴露占比　<strong>{{pct(r.exposed_towers/r.tower_count)}}</strong>
    </div>
   </div>
  </template>
  <template v-if="v.cells.length">
   <figcaption>格点概率 <small v-if="v.d.prob_mean!=null">均值 {{pct(v.d.prob_mean)}}</small></figcaption>
   <div v-for="c in v.cells.slice(0,5)" :key="c.cell_id" class="cell-row">
    <span>#{{c.cell_id}}</span><i class="track"><i :style="{width:pct(c.probability)}"/></i><strong>{{pct(c.probability)}}</strong>
   </div>
  </template>
 </figure>
</section>
</template>
<style scoped>
.plots{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px;margin:16px 0 10px;font-size:15px;line-height:1.4;color:#bdd5ea}
.triple{grid-template-columns:1fr 1.3fr 1fr}
figure{margin:0;padding:15px 16px;background:linear-gradient(135deg,#0a2036,#081a30);border:1px solid #305370;border-radius:10px;min-width:0}
figcaption,.axis,.exposure{display:flex;justify-content:space-between;align-items:center;gap:5px}
figcaption{font-size:16px;font-weight:600;color:white;margin-bottom:12px}
strong,.ice{color:#71defc}
.gold{color:#ffcc76}
.columns{display:flex;align-items:end;height:103px;background:repeating-linear-gradient(to top,#33547377 0 1px,transparent 1px 25%);padding-top:22px}
.columns>div{flex:1;min-width:0;display:flex;height:100%;align-items:center;justify-content:flex-end;flex-direction:column}
.columns small,.columns i{flex-shrink:0}
.columns>div:hover{background:#33567380}
.neg{width:75%;max-width:46px;background:linear-gradient(#53dfff,#3083d6);border-radius:3px 3px 0 0;overflow:hidden}
.pos{display:block;background:#ffcc76}
.axis{margin-top:7px;flex-wrap:wrap}
.track{display:block;height:7px;background:#23425d;border-radius:5px;overflow:hidden;margin:5px 0}
.track i{display:block;height:100%;background:linear-gradient(90deg,#268ee5,#68efda);border-radius:inherit}
.cell-row{display:grid;grid-template-columns:55px 1fr 55px;gap:6px;align-items:center;text-align:right;margin-top:5px}
.cell-row span{text-align:left}
.exposure{justify-content:center;margin-top:17px}
.exposure span{width:57px;height:57px;border-radius:50%;mask:radial-gradient(circle,transparent 48%,black 50%);margin-right:8px}
</style>
