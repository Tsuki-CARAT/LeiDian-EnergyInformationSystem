import {defineConfig} from 'vite'
import vue from '@vitejs/plugin-vue'
import {fileURLToPath} from 'node:url'

const root=fileURLToPath(new URL('.',import.meta.url))
const mock=fileURLToPath(new URL('../model_training/mock/',import.meta.url))
const target='http://127.0.0.1:'+(process.env.REPLAY_PORT||'8765')
const proxy={'^/api/(chat|replay|capabilities|forecast)(/verification)?(\\?|$)':{target,changeOrigin:true}}
export default defineConfig({
 plugins:[vue()],
 server:{fs:{allow:[root,mock]},proxy},
 preview:{proxy}
})
