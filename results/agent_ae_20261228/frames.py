from urllib.request import build_opener,ProxyHandler
import json
from pathlib import Path
p=Path(__file__).parent
client=build_opener(ProxyHandler({}))
def get(path):
 from urllib.error import HTTPError
 try:return client.open("http://127.0.0.1:8876/api/"+path,timeout=35)
 except HTTPError as e:return e
def save(name,data): (p/(name+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf8')
for product,head in [('1h_3h',2),('1h_24',1),('3h_8',1)]:
 args=f'product={product}&head={head}'
 for start in ([51,95] if product=='1h_3h' else [51]):
  with get(f'replay?day=2026-06-15&start={start}&speed=10&'+args) as response:
   events=[]
   for line in response:
    if line.startswith(b'data:'):
     a=json.loads(line[5:]);events.append(a)
     print(product,a.keys(),a['frame_time'],a['status'],a.get('forecast',{}).keys() if a.get('forecast') else '')
     if start!=95 or len(events)==2:break
   save('sse_'+product+'_'+str(start),events)
 for day,t in [('15','12:45'),('30','23:45')]:
  val=json.load(get(f'forecast/verification?time=2026-06-{day}T{t}&'+args))
  print(str(val)[:300]);save('verify_'+product+'_'+day,val)

