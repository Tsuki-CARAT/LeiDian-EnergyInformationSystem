<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import MarkdownIt from 'markdown-it'

type Source={title:string,detail:string,sources:string[],pdf?:string,page?:number}
const props=defineProps<{body:string,citations:Record<string,Source>}>()
const md=new MarkdownIt({html:false,breaks:true}).disable(['image','link','autolink'])
const text=md.renderer.rules.text!
md.renderer.rules.text=(tokens,i,options,env,renderer)=>{
 const source=text(tokens,i,options,env,renderer)
 const grouped=source.replace(/((?:\[[EKM]\d{1,3}\]\s*){2,})/g,(raw)=>{
  const keys=[...raw.matchAll(/\[([EKM]\d{1,3})\]/g)].map(m=>m[1])
  if(!keys.every(key=>env[key]))return raw
  const label=md.utils.escapeHtml(keys.join(' · ')+' '+keys.map(key=>env[key].title).join('；'))
  return '<sup><button type="button" class="source-marker source-group" data-cite="'+keys.join(',')+'" aria-label="'+label+'">'+keys.join(' · ')+'</button></sup>'
 })
 return grouped.replace(/\[([EKM]\d{1,3})\]/g,(raw,key)=>{
  const item=env[key]
  if(!item)return raw
  const label=md.utils.escapeHtml(key+' '+item.title+'。'+item.detail)
  return '<sup><button type="button" class="source-marker" data-cite="'+key+'" aria-label="'+label+'">'+key+'</button></sup>'
 })
}
const html=computed(()=>md.render(props.body,props.citations))
const active=ref(''),activeKeys=ref<string[]>([]),panel=ref<HTMLElement>(),anchor=ref<HTMLElement>()
const info=computed(()=>props.citations[active.value])
const infos=computed(()=>activeKeys.value.map(key=>({key,item:props.citations[key]})).filter(x=>x.item))
const style=ref({left:'0px',top:'0px'})
let timer:number|undefined
function close(){clearTimeout(timer);active.value='';activeKeys.value=[];anchor.value=undefined}
function leave(){
 if(!active.value)return
 clearTimeout(timer)
 timer=window.setTimeout(close,320)
}
function stay(){clearTimeout(timer)}
function position(){
 if(!anchor.value||!panel.value)return
 const a=anchor.value.getBoundingClientRect(),b=panel.value.getBoundingClientRect()
 if(a.bottom<0||a.top>innerHeight)return close()
 const left=Math.max(10,Math.min(innerWidth-b.width-10,a.left+a.width/2-b.width/2))
 const y=a.bottom+b.height+10<innerHeight?a.bottom+6:a.top-b.height-6
 style.value={left:left+'px',top:Math.max(8,y)+'px'}
}
function follow(e:KeyboardEvent){
 if(e.key==='Enter'&&active.value&&e.target===anchor.value&&pdf.value){
  e.preventDefault()
  panel.value?.querySelector('a')?.focus()
 }
}
function show(event:Event){
 const el=(event.target as HTMLElement).closest<HTMLElement>('[data-cite]')
 if(!el)return
 stay()
 const keys=(el.dataset.cite||'').split(',').filter(key=>props.citations[key])
 active.value=keys[0]||''
 activeKeys.value=keys
 anchor.value=el
 nextTick(position)
}
function outside(e:Event){
 if(!panel.value?.contains(e.target as Node)&&!anchor.value?.contains(e.target as Node))close()
}
function escape(e:KeyboardEvent){if(e.key==='Escape'&&active.value){anchor.value?.focus();close()}}
const pdf=computed(()=>{
 const item=info.value
 return item?.pdf&&/^[A-Z]+-\d+$/.test(item.pdf)&&Number.isInteger(item.page)
  ?'/api/knowledge/'+item.pdf+'#page='+item.page:''
})
watch(()=>props.body,close)
onMounted(()=>{
 window.addEventListener('resize',position)
 window.addEventListener('scroll',position,true)
 document.addEventListener('pointerdown',outside)
 document.addEventListener('keydown',escape)
})
onBeforeUnmount(()=>{
 close()
 window.removeEventListener('resize',position)
 window.removeEventListener('scroll',position,true)
 document.removeEventListener('pointerdown',outside)
 document.removeEventListener('keydown',escape)
})
</script>
<template>
 <div class="reply" :class="{cited:Object.keys(citations).length}">
 <div @keydown="follow" @mouseover="show" @mouseout="leave" @click="show" @focusin="show" @focusout="leave" v-html="html"/>
 <Teleport to="body">
  <aside v-if="info" ref="panel" class="source-panel" :style="style" aria-label="引用详情" @mouseenter="stay" @mouseleave="leave" @focusin="stay" @focusout="leave">
   <header><b>{{activeKeys.join(' · ')}}</b><strong>引用来源</strong><button type="button" aria-label="关闭引用" @click="close">×</button></header>
   <section v-for="entry in infos" :key="entry.key" class="source-entry">
    <h4>{{entry.key}} · {{entry.item.title}}</h4>
    <p>{{entry.item.detail}}</p>
    <div v-for="file in entry.item.sources" :key="file">{{file}}</div>
    <a v-if="entry.item.pdf && Number.isInteger(entry.item.page)" :href="'/api/knowledge/'+entry.item.pdf+'#page='+entry.item.page" target="_blank" rel="noopener">查看本地原文 · PDF 第 {{entry.item.page}} 页 ↗</a>
   </section>
  </aside>
 </Teleport>
 </div>
</template>
<style scoped>
.reply.cited :deep(p strong:first-child:not(:only-child)){color:#93e3fa}
.reply.cited :deep(h3){border-left:3px solid #3ed7c9;padding-left:10px}
.reply :deep(sup){line-height:1;vertical-align:middle}
#atlas .reply :deep(button.source-marker),.reply :deep(.source-marker){
 height:auto;min-height:0;line-height:1.3;
 display:inline-flex;align-items:center;justify-content:center;margin:0 2px;padding:1px 4px;min-width:22px;
 border:1px solid #4ad4d666;border-radius:5px;background:#128d9530;color:#7de5e1;
 font:600 14px/1.25 Arial,sans-serif;cursor:pointer;white-space:nowrap
}
.reply :deep(.source-marker:hover),.reply :deep(.source-marker:focus-visible){color:#061d2e;background:#81f4df;outline:2px solid #54d9cb55}
.source-panel{position:fixed;z-index:11000;width:min(360px,calc(100vw - 20px));max-height:min(420px,65vh);overflow:auto;box-sizing:border-box;
 padding:15px 17px;background:#10283d;border:1px solid #38657e;border-radius:12px;box-shadow:0 12px 36px #020b18a8;
 color:#edf7ff;font:14px/1.6 "Microsoft YaHei",sans-serif;white-space:normal;overflow-wrap:anywhere}
.source-panel header b{flex:none;white-space:nowrap}
.source-panel header{display:flex;gap:9px;align-items:flex-start}
.source-panel b,.source-panel a{color:#74ebda}
.source-panel button{color:#bfd6eb;border:0;background:transparent;margin-left:auto;cursor:pointer;font-size:19px;padding:0 4px}
.source-panel p{color:#cee1ef;margin:8px 0}
.source-entry{border-top:1px solid #294a60;margin-top:10px;padding-top:7px}
.source-entry h4{margin:0;color:#74ebda;font-size:14px}
.source-panel div{color:#9cbad1;font:12px/1.65 ui-monospace,monospace}
.source-panel a{display:block;padding-top:9px}
</style>
