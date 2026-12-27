<script setup lang="ts">
defineProps<{name:string}>()
const paths:Record<string,string>={
 bolt:'M14 2 4 14h7l-1 8 10-12h-7z',
 live:'M2 12h5l3-8 4 16 3-8h5',
 history:'M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l4 2',
 predict:'M3 19V5M3 19h18M6 14l5-5 4 3 6-7M16 5h5v5',
 ask:'M12 2v4M4 8h16v12H4zM2 12v4M22 12v4M9 12v2M15 12v2M9 17h6',
 layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
 grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
 plus:'M5 12h14M12 5v14',minus:'M5 12h14',close:'M5 5l14 14M5 19 19 5',
 play:'M7 4l13 8-13 8z',pause:'M7 5h3v14H7zM14 5h3v14h-3z',
 prev:'M5 5v14M19 5 9 12l10 7z',next:'M19 5v14M5 5l10 7-10 7z',
 calendar:'M3 5h18v16H3zM3 10h18M7 3v4M17 3v4M7 14h2M13 14h3M7 17h2',
 tune:'M3 6h4M11 6h10M3 12h10M17 12h4M3 18h6M13 18h8M7 4h4v4H7zM13 10h4v4h-4zM9 16h4v4H9z',
 reset:'M12 2v5M12 17v5M2 12h5M17 12h5M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 12h.1',
 info:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v6M12 7v.5',
 expand:'M3 9V3h6M15 3h6v6M3 15v6h6M15 21h6v-6',
 shrink:'M9 3v6H3M21 9h-6V3M3 15h6v6M15 21v-6h6',
 down:'m6 9 6 6 6-6',back:'m15 5-7 7 7 7',forward:'m9 5 7 7-7 7',
 pin:'M20 10q0 5-8 12Q4 15 4 10a8 8 0 1 1 16 0M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
 pulse:'M4 17a9 9 0 1 1 16 0M8 15a5 5 0 1 1 8 0M12 11v10',
 sort:'M3 6h15M3 12h10M3 18h6M18 11v10m-3-3 3 3 3-3',
 download:'M12 3v12M7 10l5 5 5-5M4 16v5h16v-5',
 tower:'M5 21 12 3l7 18M4 9h16M2 14h20M8 20l8-6M16 20l-8-6',
 range:'M3 19h18M5 15v-4M10 15V5M15 15V8M20 15v-3',
}
</script>
<template><svg class="ico" viewBox="0 0 24 24" :fill="['play','pause','next','prev'].includes(name)?'currentColor':'none'" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="paths[name]"/></svg></template>
