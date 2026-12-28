<script setup lang="ts">
import {computed,reactive} from 'vue'
import {groupedFrames,longWindow,stampOf,type Group,type Slot} from '../observationBins'
import {colors,pct} from '../course'
import {reportRisk,type Report} from '../report'

type Risk={line_id:string;risk_score:number;risk_level:string;exposed_towers:number;tower_count:number}
const groups=reactive<Record<number,Group>>({})
type Data=Partial<Risk>&Pick<Report,'evidence'>&{
 start_time?:string;end_time?:string;valid_start?:string;valid_end?:string
 frames?:Slot[];total_strokes?:number;rank?:Risk[];top_line?:Risk;level_distribution?:Record<string,number>
 prob_mean?:number;top_cells?:{cell_id:number;probability:number}[]
}
const props=defineProps<{steps:{tool:string;args:{line_id?:string;top_n?:number};result:{ok:boolean;data?:Data}}[]}>()
const panels=computed(()=>props.steps.flatMap(({tool,args,result},idx)=>{
 const d=result.data
 if(!result.ok||!d)return []
 const raw=tool==='query_lightning'?d.frames??[]:[]
 const long=longWindow(d.start_time,d.end_time)&&raw.every(f=>stampOf(f))
 const group=long?groups[idx]??(raw.length>384?'day':'hour'):'quarter'
 const frames=groupedFrames(raw,group)
 const peak=Math.max(1,...frames.map(f=>f.count))
 const split=frames.length>0&&frames.every(f=>Number.isFinite(f.positive)&&Number.isFinite(f.negative)&&Number(f.positive)+Number(f.negative)===f.count)
 const cells=tool==='query_grid_probability'?(d.top_cells??[]).slice(0,args.top_n??5):[]
 const focus=tool==='build_report'?reportRisk(d):null
 const lines:Risk[]=tool==='rank_risk_lines'?d.rank??[]:focus?[focus]:tool==='assess_line_risk'&&d.line_id?[d as Risk]:[]
 if(!frames.length&&!lines.length&&!cells.length)return []
 const lineTotal=Object.values(d.level_distribution??{}).reduce((sum,n)=>sum+n,0)
 return [{idx,d,frames,long,group,peak,split,cells,lines,lineTotal,scope:args.line_id||'全域'}]
}))
const slotTime=(f:Slot)=>(f.time??f.frame_time??'').slice(11,16)
function clock(time:string){
 const full=time.slice(11,19)
 return full.length===8&&full.endsWith(':00')?full.slice(0,5):full
}
function period(start:string,end:string,dated=longWindow(start,end)){
 if(dated)return start.slice(5,10)+' '+clock(start)+' – '+end.slice(5,10)+' '+clock(end)
 return clock(start)+' – '+(end.slice(0,10)===start.slice(0,10)?'':'次日 ')+clock(end)
}
function windowLabel(start:string,end:string){
 const minutes=(Date.parse(end)-Date.parse(start))/60000
 const amount=minutes%60===0?minutes/60+' 小时':Number.isInteger(minutes)?minutes+' 分钟':''
 return period(start,end)+(amount?'　'+amount:'')
}
function binLabel(f:Slot,i:number,d:Data,frames:Slot[]){
 const first=f.frame_time??f.time
 if(!first||!d.start_time||!d.end_time)return slotTime(f)
 const end=frames[i+1]?stampOf(frames[i+1]):d.end_time
 return period(i===0?d.start_time:first,end,longWindow(d.start_time,d.end_time))
}
</script>

<template>
<section v-if="panels.length" class="plots" :class="{triple:panels.length===3}" aria-label="工具结果图表">
 <figure v-for="v of panels" :key="v.idx">
  <template v-if="v.frames.length">
   <figcaption>落雷频次 · {{v.scope}} <strong>{{v.d.total_strokes}} 次</strong></figcaption>
   <div v-if="v.d.start_time&&v.d.end_time" class="time-range">
    <span>{{windowLabel(v.d.start_time,v.d.end_time)}}</span><span v-if="!v.long">{{v.frames.length}} 段 · 15 分钟分组</span>
    <label v-else>{{v.frames.length}} 段 · <select :aria-label="v.scope+'落雷分组'" :value="v.group" @change="groups[v.idx]=($event.target as HTMLSelectElement).value as Group">
     <option value="day">按日</option><option value="hour">按小时</option><option value="quarter">每 15 分钟</option>
    </select></label>
   </div>
   <div class="scroll-bins"><div class="columns" :style="v.long?{minWidth:v.frames.length*10+'px'}:{}">
    <div v-for="(f,i) in v.frames" :key="i" :title="binLabel(f,i,v.d,v.frames)+'　'+f.count+' 次'+(v.split?'　正闪 '+f.positive+' / 负闪 '+f.negative:'')">
     <small v-if="v.frames.length<=20" :class="{dense:v.frames.length>12}">{{f.count}}</small>
     <i class="neg" :style="{height:pct(f.count/v.peak)}"><i v-if="v.split&&f.count" class="pos" :style="{height:pct(f.positive!/f.count)}"/></i>
    </div>
   </div></div>
   <div class="axis"><span>{{v.long?v.d.start_time?.slice(5,10)+' ':''}}{{v.d.start_time?clock(v.d.start_time):slotTime(v.frames[0])}}</span><span v-if="v.split"><span class="gold">● 正闪</span>　<span class="ice">● 负闪</span></span><span v-else>每帧次数</span><span>{{v.long?v.d.end_time?.slice(5,10)+' ':''}}{{v.d.end_time?clock(v.d.end_time):slotTime(v.frames.at(-1)!)}}</span></div>
  </template>
  <div v-if="v.d.valid_start&&v.d.valid_end" class="time-range">预测时段　{{windowLabel(v.d.valid_start,v.d.valid_end)}}</div>
  <template v-if="v.lines.length">
   <figcaption>{{v.d.top_line?(v.d.line_id?'报告线路':'全网首位线路'):v.d.rank&&v.lineTotal>v.lines.length?'线路风险分 · 前 '+v.lines.length+' 条':'线路风险分'}} <small>暴露 / 总杆塔</small></figcaption>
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
   <figcaption>格点概率{{v.cells.length>1?' · 前 '+v.cells.length+' 个':''}} <small v-if="v.d.prob_mean!=null">均值 {{pct(v.d.prob_mean)}}</small></figcaption>
   <div v-for="c in v.cells" :key="c.cell_id" class="cell-row">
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
.time-range{display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px;font-size:15px;color:#9bc4df;margin-bottom:10px}
.scroll-bins{overflow-x:auto;scrollbar-color:#477391 #0b2237}
.time-range select{border:1px solid #426987;border-radius:5px;color:#cfedfc;background:#112e48;padding:2px 5px;font:inherit}
.columns{container-type:inline-size;display:flex;align-items:end;height:103px;background:repeating-linear-gradient(to top,#33547377 0 1px,transparent 1px 25%);padding-top:22px}
.columns>div{flex:1;min-width:0;display:flex;height:100%;align-items:center;justify-content:flex-end;flex-direction:column}
.columns small,.columns i{flex-shrink:0}
.columns small,#atlas .columns small{font-size:14px;font-variant-numeric:tabular-nums}
@container (width < 560px){.columns small.dense{display:none}}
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
