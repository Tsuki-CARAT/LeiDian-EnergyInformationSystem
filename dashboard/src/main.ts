import {createApp} from 'vue'
import App from './App.vue'
import Atlas from './atlas/Atlas.vue'
import './styles/tokens.css'
import './styles/course.css'
import './atlas/atlas.css'

// The classic grid remains available explicitly for comparison.
const classic=new URLSearchParams(location.search).get('classic')==='1'
createApp(classic?App:Atlas).mount('#app')
