import {createApp} from 'vue'
import App from './App.vue'
import Atlas from './atlas/Atlas.vue'
import './styles/tokens.css'
import './styles/course.css'
import './atlas/atlas.css'

createApp(location.hash==='#atlas'?Atlas:App).mount('#app')
