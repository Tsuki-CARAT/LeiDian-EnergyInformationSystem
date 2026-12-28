$ErrorActionPreference='Stop'
Push-Location (Resolve-Path "$PSScriptRoot/../..")
try {
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;$OutputEncoding=[Console]::OutputEncoding;$env:PYTHONUTF8='1';$env:LIGHTNING_AGENT_PLANNER='rule';$env:LIGHTNING_DATA_SOURCE='local';$env:LIGHTNING_DATA_DIR='02_原始数据';$env:LIGHTNING_FORECAST_DIR=(Resolve-Path 'results/forecast_history/june-2026').Path;$v='.\.venv\Scripts\python.exe'; $d='results/agent_ae_retest_20261228';function readfile($p){Get-Content -Encoding utf8 $p};
$env:LIGHTNING_DASHBOARD='1'
@'
import uvicorn,threading,time,subprocess,sys
from realtime.replay_gateway import app
from fastapi.staticfiles import StaticFiles
app.mount("/assets",StaticFiles(directory="dashboard/dist/assets"))
import realtime.replay_gateway as gateway,asyncio
source=gateway.observation_replay_events
async def end_transport(*args,**kwargs):
 async for event in source(*args,**kwargs):
  yield event
  if args[3]==51:
   await asyncio.sleep(5)
   return
gateway.observation_replay_events=end_transport
s=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=18876,log_level='error'))
t=threading.Thread(target=s.run,daemon=True);t.start()
while t.is_alive() and not s.started:time.sleep(.1)
assert s.started
try:sys.exit(subprocess.run(['node','screen.cjs'],cwd='results/agent_ae_retest_20261228',timeout=275).returncode)
finally:s.should_exit=True;t.join(4)
'@ | & $v -
} finally {Pop-Location}