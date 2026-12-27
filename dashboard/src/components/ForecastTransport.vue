<script setup lang="ts">
import {beijing} from '../course'
import type {useFrozen} from '../useFrozen'
const props=defineProps<{source:ReturnType<typeof useFrozen>}>()
const {busy,index,times,select,playing,toggle,speed}=props.source
</script>
<template>
 <button :disabled="index===0" @click="select(index-1)">◀ 上一帧</button>
 <button class="primary" :disabled="times.length<2||busy&&!playing" @click="toggle">{{playing?'暂停':'▶ 播放'}}</button>
 <button :disabled="index>=times.length-1" @click="select(index+1)">下一帧 ▶</button>
 <div class="timeline">
  <input type="range" min="0" :max="times.length-1" :value="index" aria-label="起报帧" @input="select(Number(($event.target as HTMLInputElement).value))"/>
  <div><small v-for="t in [times[0],times.at(-1)!]">{{beijing(t).slice(5,16)}}</small></div>
 </div>
 <b>{{index+1}} / {{times.length}}</b>
 <select aria-label="播放速度" v-model.number="speed"><option v-for="v in [.5,1,2,4]" :value="v">{{v}} 倍速</option></select>
 <span role="status">{{busy?'正在读取冻结帧，暂时显示上一帧…':'冻结预测已加载'}}</span>
 <button class="minor" :disabled="busy" @click="select(index)">重新读取</button>
</template>
