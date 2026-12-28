"""Offline event-by-event comparison against the June CSV and tower cells."""
from pathlib import Path
import sys,os,json,csv,collections,math,statistics
p=Path(__file__).resolve().parent
root=p.parents[1]
sys.path.insert(0,str(root))
os.chdir(root)
os.environ.update(LIGHTNING_AGENT_PLANNER='rule',LIGHTNING_DATA_SOURCE='local',LIGHTNING_DATA_DIR='02_原始数据',LIGHTNING_FORECAST_DIR=str(root/'results/forecast_history/june-2026'))
from realtime.replay_gateway import Question,respond

def table(file):
 with open('02_原始数据/'+file+'.csv',encoding='utf-8-sig') as f:yield from csv.DictReader(f)
def save(path,obj):path.write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf8')
def read(path):return json.loads(path.read_text(encoding='utf8'))
def iso(t):return '2026-06-15T'+t+':00+08:00'
towers={int(t['cell_id']) for t in table('towers') if t['line_id']=='FDR-05' and t['in_grid']=='1'}
events=sorted([(t['time'],int(t['cell_id']),float(t['current_ka'])) for t in table('lightning_points_202606') if t['in_grid']=='1' and t['time'].startswith('2026-06-15 ')],key=lambda a:a[0])
def segment(at):
 first=int(at[:2])*60+int(at[3:])
 return [e for e in events if first<=int(e[0][11:13])*60+int(e[0][14:16])<first+15]
out=p/'realtime';out.mkdir(exist_ok=True)
items=[]
def check(q,*,at='12:45',source=None,state='following',prev=None,line=False,limit=5,sign=None,page=1,size=None,order='time',detail_sign=None,outcome='answered',word=None,status=False):
 request=dict(message=q,context=prev['context'] if prev else {},current_frame=iso(at) if at else None,screen=state)
 r=respond(Question(**request))
 checks={}
 def expect(test,title):checks[title]=bool(test)
 expect(r['outcome']==outcome and not r['model_attempts'],'答复状态及离线模式')
 if word:expect(word in r['answer'],'提示')
 desc=r['answer'].splitlines()[1][:90] if len(r['answer'].splitlines())>1 else r['answer'][:90]
 if outcome=='answered' and not status:
  t=r['trace'][0] if r['trace'] else {}
  d=t.get('result',{}).get('data',{})
  if source is None:source=at
  e=[x for x in segment(source) if (not line or x[1] in towers) and (not sign or (x[2]>0 if sign=='正闪' else x[2]<0))]
  c=collections.Counter(z[1] for z in e)
  pos=[z[2] for z in e if z[2]>0];neg=[-z[2] for z in e if z[2]<0]
  expect(t.get('tool')=='query_lightning' and d.get('start_time')==iso(source) and d.get('line_id')==('FDR-05' if line else None),'时间与范围')
  expect(d.get('total_strokes')==len(e) and d.get('active_cells')==len(c) and d.get('positive')==len(pos) and d.get('negative')==len(neg),'总数、活跃格及极性')
  expect(d.get('positive_peak_ka')==max(pos,default=None) and d.get('negative_peak_ka')==max(neg,default=None) and d.get('max_current_ka')==max(pos+neg,default=None),'绝对峰值')
  expect((not e and d.get('mean_abs_ka') is None) or (e and math.isclose(d.get('mean_abs_ka',-1),statistics.mean(abs(i[2]) for i in e),abs_tol=1e-9)),'平均强度')
  hot=[dict(cell_id=i,count=c[i]) for i in sorted(c,key=lambda k:(-c[k],k))[:limit]]
  expect(hot==d.get('hotspots'),'热点排序与数量')
  desc=f"{source}　{'FDR-05' if line else '全域'}　{sign or ''}{len(e)} 次，{len(c)} 格"
  if hot:desc+=f"，首位 {hot[0]['cell_id']}（{hot[0]['count']} 次）"
  if size:
   detail=d.get('detail',{})
   ev=[v for v in e if not detail_sign or (v[2]>0 if detail_sign=='正闪' else v[2]<0)]
   if order=='peak':ev.sort(key=lambda z:-abs(z[2]))
   if order=='latest':ev.reverse()
   expected=[dict(event_time=t.replace(' ','T')+'+08:00',cell_id=i,row=i//71,col=i%71,current_ka=amp,polarity='正闪' if amp>0 else '负闪' if amp<0 else '未定') for t,i,amp in ev[(page-1)*size:page*size]]
   expect(detail.get('items')==expected,'逐条时刻、位置、电流与极性')
   expect((detail.get('order'),detail.get('page'),detail.get('size'),detail.get('total'))==(order,page,size,len(ev)),'排序、页码与筛选')
   desc+=f"。{detail_sign or '全部'}明细 {len(ev)} 条，第 {page} 页列出 {len(expected)} 条"
  if source!=at:desc+='。回放已到 '+str(at)+'，仍按上次明细窗口取数'
 elif status or outcome in ('clarify','refused'):
  expect(not any(t['tool']=='query_lightning' for t in r['trace']),'无观测误取')
  if not at:expect('2319' not in r['answer'],'无旧值')
 key='RT%02d'%(len(items)+1)
 save(out/(key+'.json'),dict(request=request,response=r,checks=checks))
 items.append([key,q,r['outcome'],desc,'通过' if all(checks.values()) else '失败',len(checks),','.join(k for k,v in checks.items() if not v)])
 return r
a=check('现在实时落雷怎么样？')
check('当前帧全域落雷多少次？正闪和负闪各多少次，最大雷电流是多少？')
check('当前帧正闪和负闪的最大电流分别是多少？')
check('此刻实时监测的平均雷电流是多少？')
check('当前帧落雷最多的5个格点是哪些？')
check('这帧落雷次数排名前三的格点',limit=3)
check('此刻落雷最多的十个网格是哪些？',limit=10)
check('现在落雷最多的格点是哪个？',limit=1)
check('当前帧正闪最多的3个格点是哪些？',limit=3,sign='正闪')
check('当前帧负闪最多的3个格点是哪些？',limit=3,sign='负闪')
b=check('当前帧 FDR-05 走廊有多少次落雷？',line=True,state='snapshot',word='已锁定')
check('现在实时落雷怎么样？',prev=b,at='13:00')
check('那 FDR-05 呢？',prev=a,at='13:00',source='12:45',line=True)
d=check('当前帧全域落雷明细，按时间顺序列出前5条。',size=5)
d2=check('下一页',at='13:00',source='12:45',prev=d,size=5,page=2)
check('上一页',at='13:15',source='12:45',prev=d2,size=5)
check('第 3 页',at='13:00',source='12:45',prev=d2,size=5,page=3)
check('查看当前帧第3页落雷明细',size=10,page=3)
check('当前帧强度最大的3个落雷点',size=3,order='peak')
check('当前帧最新3条负闪落雷明细',size=3,order='latest',detail_sign='负闪')
check('那负闪呢？',prev=d,at='13:00',source='12:45',size=5,detail_sign='负闪')
check('当前帧 FDR-05 走廊落雷明细，按强度列出前10条。',size=10,order='peak',line=True)
check('当前帧 FDR-05 走廊正闪明细',size=10,line=True,detail_sign='正闪')
check('现在回放进度多少？',status=True,word='52/96')
for state,word in [('stopped','已停止'),('connecting','正在连接'),('disconnected','中断'),('ended','结束')]:
 check('当前帧落雷次数',state=state,at=None,prev=a,word=word,status=True)
check('当前帧落雷次数',state=None,at=None,outcome='clarify',word='当前回放帧')
check('当前帧落雷明细前21条',outcome='clarify',word='20')
check('当前帧落雷最多的25个格点是哪些？',outcome='clarify',word='20')
check('当前帧落雷次数',at='12:46',outcome='clarify',word='未对齐')
check('查询未来3小时实况落雷',outcome='refused',word='未来')
check('下一页',outcome='clarify',word='明细')
check('当前帧落雷明细第10000页',outcome='error',word='没有第')
check('当前帧全域落雷次数',at='23:45')
zero=next((f'{i//4:02}:{i%4*15:02}' for i in range(96) if not any(item[1] in towers for item in segment(f'{i//4:02}:{i%4*15:02}'))),None)
if zero:check("当前帧 FDR-05 走廊落雷明细",at=zero,line=True,size=10)
save(p/'checks.json',items)
print('RT',len(items),sum(i[5] for i in items),[x for x in items if x[4]!='通过'])
with (p/'逐项复测.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['编号','真实问句','返回状态','对账基准或返回提示','结论','检查数','失败字段']);w.writerows(items)
def sig(f):
 runs=read(f)['turns']
 return [(t['response']['outcome'],[(s['tool'],s['args']) for s in t['response']['trace']]) for t in runs]
ae={}
for f in sorted((p/'traces').glob('*_R*.json')):
 baseline=p.parent/'agent_ae_retest_20261228'/'traces'/f.name
 ae[f.stem]=dict(turns=len(sig(f)),same=sig(f)==sig(baseline))
save(p/'ae_compare.json',ae)
print('AE',len(ae),sum(r['turns'] for r in ae.values()),[k for k,v in ae.items() if not v['same']])
