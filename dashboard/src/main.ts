import {createApp} from 'vue'
import App from './App.vue'
import Atlas from './atlas/Atlas.vue'
import './styles/tokens.css'
import './styles/course.css'
import './atlas/atlas.css'

// Keep the previous grid inspector available without making it the landing page.
const classic=['#classic','#classic-ask'].includes(location.hash)
createApp(classic?App:Atlas).mount('#app')
