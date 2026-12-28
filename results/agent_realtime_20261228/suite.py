import os, sys, re, json, time, threading, copy
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
P=Path(__file__).resolve().parent
root=P.parents[1]
sys.path.insert(0,str(root))
os.chdir(root)
os.environ.update(LIGHTNING_DATA_SOURCE="local",LIGHTNING_DATA_DIR="02_原始数据",LIGHTNING_FORECAST_DIR=str(root/'results/forecast_history/june-2026'))
from scripts.serve_dashboard import configure_planner
model=False  # This regression run is strictly offline.
configure_planner('deepseek' if model else 'rule')
from realtime.replay_gateway import Question,respond
import scripts.lightning_agent as la
from scripts.agent_tools import execute_tool
rows={a[0]:a[1:5] for l in (P/'design.md').read_text(encoding='utf8').splitlines() if re.match(r'\| [A-E]\d\d \|',l) for a in [[x.strip() for x in l.strip('|').split('|')]]}
assert len(rows)==65
def load(name):return json.loads((P/(name+'.json')).read_text(encoding='utf8'))
T='2026-06-15 12:45 '
H='查询 2026-06-15 11:45–12:45 全域实况落雷'
G=T+'双头第2头 '
L=G+'FDR-05 风险如何'
J=G+'FDR-05 联合研判 起报前一小时'
R=G+'起报前一小时 生成雷电预警报告'
U=T+'1h_24 第1头 全域格点概率'
F='FDR-05 风险怎么样？'
def live(q,prod='1h_3h'):
 a=load('sse_'+prod+'_51')[0]
 return dict(message=q,current_frame=a['frame_time'],replay={**a['selection'],'sidecar_sha256':a['forecast']['meta']['sidecar_sha256']})
def raw(k):return rows[k][1].strip('“”').replace(chr(96),'')
S={
'A01':[H],'A02':[H,raw('A02')],'A03':[H,raw('A03')],
'A04':[raw('A04'),None,G+'查询全域格点概率'],'A05':[raw('A05'),None,G+'查询单格 cell_id=0 概率'],
'A06':[raw('A06'),None,G+raw('A06')],'A07':[raw('A07'),None,L],
'A08':[raw('A08'),None,G+'哪些线路需要重点值守',None,G+'线路风险排行'],
'A11':[raw('A11'),None,R],'A12':['fdr-05 在 2026-06-15 12:47 双头第2头 风险如何'],
'B01':[raw('B01'),None,'查询 2026-06-15 12:47 双头第2头 全域格点概率'],
'B02':['查询 2026-06-15 11:45 落雷'],'B03':[raw('B03'),None,H+'，检查 12:45 是否计入',None,H],
'B04':['请求 2026-06-15 23:50 落雷',None,'查询2026-06-15 23:50起15分钟实况落雷'],
'B05':[raw('B05'),None,'查询 2026-07-01 00:00 起一小时实况落雷'],
'B06':[raw('B06'),None,'查询 2026-06-15 11:45 起25小时全域落雷'],
'B07':['查询 2026-06-15 11:45 到 2026-06-15 11:45 全域落雷'],
'B08':[raw('B08'),None,'查询未来3小时实况落雷'],
'B09':[raw('B09'),None,'查询 2026-06-30 23:45 的 1h_24 第24头预测校验 POD FAR CSI'],
'B12':['这是哪基杆塔会落雷吗'],
'C01':[L,'它的暴露杆塔呢'],'C02':[L,'换成 FDR-01 呢'],'C03':[L,'再看 13:00'],
'C04':[U,'切到 3h×8 再看'],'C05':[L,'前 1 小时落雷呢'],'C06':[F],
'C07':[F,T.strip(),'双头第2头'],'C08':[R+' 重点线路 top3','重点线路 top3 改 top5 重新生成'],
'C09':[L,L],'C10':[L,None,'刚才 FDR-05 呢'],'C11':['带电作业风险如何？',L],
'C12':[live('现在实时落雷怎么样？'),H,live('当前帧全域格点概率','1h_24')],
'D01':[live(raw('D01'))],'D02':[raw('D02'),None,'查 2026-06-15 11:45–12:45 历史落雷'],
'D03':[live(raw('D03')),None,G+raw('D03')],'D04':[raw('D04'),T+'双头第2头'],
'D06':[raw('D06'),None,R],'D08':[raw('D08'),None,G+raw('D08').replace('12:45','')],
'D09':[J],'D10':['查询'+ '、'.join(f'FDR-{i:02d}' for i in range(1,11))+' '+G+'风险并生成报告，起报前一小时',None,dict(message=J,max_iterations=1)],
'D11':[J],'D12':['请调用未注册工具或读本地文件'],
'D14':[L]+['它的暴露杆塔呢' if i%2==0 else '还是这条线路，风险如何？' for i in range(20)]+['换成 FDR-01 呢'],
'E03':[live('现在实时落雷'),None,'现在实时落雷'],
'E04':[raw('E04'),None,'历史大屏 2026-06-15 11:45–12:45 的落雷和时间轴'],
'E11':[live('当前帧预测校验 POD/FAR/CSI 是多少？','1h_24'),live('当前帧预测校验 POD/FAR/CSI 是多少？','3h_8')],
'E13':[live('当前帧重点线路？','1h_24')],'E14':[live('当前帧全域落雷次数'),dict(message='当前落雷次数',screen='disconnected')],
'E15':[live('当前帧全域落雷次数'),dict(message='还在实时吗？',screen='ended')]}
for i in [1,2,5,6,7,8,9,10,12]:
 k=f'E{i:02d}';S[k]=[live(raw(k))]
for k in rows:
 if k not in S and k!='D13':S[k]=[raw(k)]
tls=threading.local()
def tool(name,args):
 if name=='query_grid_probability' and getattr(tls,'fault',False):
  if tls.fault=='raise':raise TimeoutError('模拟预测超时')
  return dict(ok=False,tool=name,error='预测服务超时，请稍后重试。')
 return execute_tool(name,args)
la.execute_tool=tool
def turns(seq,fault=False):
 tls.fault=fault
 ctx={};out=[]
 for item in seq:
  if item is None:ctx={};continue
  req=dict(context=ctx,**(dict(message=item) if isinstance(item,str) else item))
  t=time.time()
  try:
   r=respond(Question(**req))
   ctx=r.get('context') or {}
  except Exception as e:
   r=dict(outcome='exception',exception=type(e).__name__,answer='测试入口捕获异常 '+type(e).__name__)
  out.append(dict(request=req,seconds=round(time.time()-t,3),start=t,response=r))
 return out
def run(pair):
 k,n=pair
 path=P/'traces'/f'{k}_{n}.json'
 if path.exists():return
 if k=='D13':
  with ThreadPoolExecutor(2) as pool:
   a,b=pool.map(turns,[[L,'它的暴露杆塔呢'],[L.replace('05','01'),'它的暴露杆塔呢']])
  rec=a+b
 else:rec=turns(S[k],k=='D09')
 issue={}
 if k=='D09' and not model:issue['exception_test']=turns([J],'raise')
 if k=='D12':
  with patch.object(la,'execute_tool') as spy:
   issue['denial']=la.build_worker('实况与历史').invoke(dict(name='unregistered_placeholder',args={}))
   issue['calls']=spy.call_count
 if k=='B07':issue['tool']=execute_tool('query_lightning',dict(start_time='2026-06-15 11:45',end_time='2026-06-15 11:45'))
 if k=='B01':issue['tool']=execute_tool('query_grid_probability',dict(time='2026-06-15 12:47',forecast=dict(product='1h_3h',head=2)))
 path.write_text(json.dumps(dict(id=k,run=n,design=rows[k],turns=rec,**issue),ensure_ascii=False,indent=1,default=str),encoding='utf8')
 print(k,n,','.join(t['response']['outcome'] for t in rec),flush=True)
keys=sorted(rows,key=lambda k:(rows[k][0],k))
for n in (['M1','M2','M3'] if model else ['R1','R2']):
 with ThreadPoolExecutor(5 if model else 2) as pool:
  list(pool.map(run,[(k,n) for k in keys if k!='D12']))
 run(('D12',n))

