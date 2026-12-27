import {createApp} from 'vue'
import App from './App.vue'
import Atlas from './atlas/Atlas.vue'
import './styles/tokens.css'
import './styles/course.css'
import './atlas/atlas.css'

// Keep the merged PR #16 dashboard as the stable default while Atlas is reviewed.
// Open /#atlas to inspect the upgraded map workbench.
createApp(location.hash==='#atlas'?Atlas:App).mount('#app')
