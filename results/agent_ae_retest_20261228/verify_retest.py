"""Read-only supplementary audit. Run from project root with local June data."""
import sys,os,json,math,statistics,bisect,csv,collections,re,datetime
from pathlib import Path
p=Path(__file__).resolve().parent
root=p.parents[1]
sys.path.insert(0,str(root))
os.environ.update(LIGHTNING_DATA_SOURCE="local",LIGHTNING_DATA_DIR=str(root/"02_原始数据"),LIGHTNING_FORECAST_DIR=str(root/'results/forecast_history/june-2026'))
from agent import local_forecasts
def read(name): return json.loads((p/(name+'.json')).read_text(encoding='utf8'))
def table(name):
 with (root/'02_原始数据'/(name+'.csv')).open(encoding='utf-8-sig') as f: yield from csv.DictReader(f)
lines={a['line_id']:a for a in table('lines')}
towers=collections.defaultdict(list)
for t in table('towers'):
 if t['in_grid']=='1': towers[t['line_id']].append(int(t['cell_id']))
events=sorted((x['time'],int(x['cell_id']),float(x['current_ka'])) for x in table('lightning_points_202606') if x['in_grid']=='1')
def stamp(t):return t[:19].replace('T',' ')
def field(when,product,head):
 f=local_forecasts.dashboard(when,dict(product=product,head=head))
 return f['meta'],sum(f['frame']['probability_grid'],[])
cross=read('crosscheck')
checks=collections.Counter()
failed=[]
def ck(ok,label,*params):
 checks[label]+=1
 if not ok:failed.append([label,*params])
fields={}
for product,v in cross.items():
 m,z=field("2026-06-15 12:45",product,v['head'])
 frozen=read('sse_'+product+'_51')[0]['forecast']
 ck(m['sidecar_sha256']==frozen['meta']['sidecar_sha256'] and m['frame_sha256']==frozen['meta']['frame_sha256'] and z==sum(frozen['frame']['probability_grid'],[]),'快照与当前发布一致',product)
 fields[product,m['frame_time']]=m,z
m,z=field("2026-06-15 13:00","1h_3h",2)
fields['1h_3h',m['frame_time']]=m,z
def risk(x,y):
 line=y["line_id"]
 record=lines[line]
 meta,z=fields[x['product'],x['frame_time']]
 a=[z[i] for i in towers[line]]
 score=statistics.mean(a)*float(record['voltage_kv'])/10*(1+.04*min(5,int(record['historical_fault_count'])))
 level='蓝黄橙红'[bisect.bisect_right([.2,.35,.5],score)]
 return x['frame_sha256']==meta['frame_sha256'] and math.isclose(score,y['risk_score'],abs_tol=1e-7) and y['exposed_towers']==sum(i>=.35 for i in a) and len(a)==y['tower_count'] and level==y['risk_level']
def obs(x):
 a,b=stamp(x['start_time']),stamp(x['end_time'])
 cells=set(towers[x['line_id']]) if x['line_id'] else None
 e=[i for _,c,i in events[bisect.bisect_left(events,(a,)):bisect.bisect_left(events,(b,))] if cells is None or c in cells]
 return x['total_strokes']==len(e) and x['positive_peak_ka']==max((i for i in e if i>0),default=None) and x['negative_peak_ka']==max((-i for i in e if i<0),default=None)
audit=read('audit')
summaries={}
extras=collections.Counter()
for k,info in audit["cases"].items():
 ck(info['stable'] and info['rule_identical'],'五轮核心字段与规则复现',k)
 for n in ['R1','R2','M1','M2','M3']:
  case=read('traces/'+k+'_'+n)
  turns=case['turns']
  if k=='D09' and n[0]=='R':ck(case['exception_test'][0]['response']['outcome']=='partial','超时抛出',k,n)
  if k=='D12':ck(case['calls']==0 and not case['denial']['result']['ok'],'拒绝未注册调用',k,n)
  if k=='D10':ck(all(t['response']['status']=='max_iterations' for t in turns),'限次终止',k,n)
  for j,t in enumerate(turns):
   r=t['response'];a=r['answer'];tt=r['trace'];tag=f'{k}/{n}/{j}'
   ck('Traceback' not in a and r['outcome']!='exception' and r['model_attempts']==r['model_responses'],'入口与响应',tag)
   if tt:ck(tt[-1].get('final_answer')==a and all(i['parent_agent'] and i['child_agent']==i['agent'] for i in tt),'父子与最终答复',tag)
   if k in ('A12','B01') and j==len(turns)-1:ck(not tt and [o['value'][-5:] for o in r['clarification']['options']]==['12:45','13:00'],'相邻起报点',tag)
   if k=='C01' and j==1:ck('0/295' in a and '风险分' not in a,'暴露追问',tag)
   if k=='C03' and j==1:ck('13:00' in a and '0.2186' in a,'时分变更',tag)
   if k=='D08' and j==1:ck(all(h in a for h in ['|FDR-05|13|0.2084|黄|0/295|','|FDR-01|3|0.1690|蓝|0/244|','M011','M007','〔历史措施脱敏汇总〕']),'线路对照',tag)
   if k in ['E14','E15'] and j==1:ck('2319' not in a and ('中断' if k=='E14' else '结束') in a,'状态清空',tag)
   if k in ['E01','D01','E02','E05'] or k=='E03' and j==0:ck('SSE' in a and '52/96' in a,'回放标识',tag)
   if k=='B07':ck('区间为空' in a and '0 次' in a and '无电流峰值' in a,'空区间',tag)
   if k in ('D01','D03') and n.startswith('R'):ck(tt[0]['child_agent']==('实时回放' if k=='D01' else '预测校验'),'最终子图',tag)
   for row in tt:
    if not row['result']['ok']:continue
    x=row['result']['data']
    if row['tool']=='query_lightning':ck(obs(x),'分极性事件峰值',tag)
    if row['tool']=='query_grid_probability' and x.get('cell_id') is not None:
     ck(f"{x['prob_mean']*100:.5g}%" in a and "行 × 71 + 列" in a,'单格精度',tag)
    if row['tool'] in ('rank_risk_lines','assess_line_risk'):
     for y in x.get('rank',[x]):
      ck(risk(x,y),'对应起报时刻风险复算',tag)
      if r['action']=='exposure':ck(y['line_id'] in a and f"{y['exposed_towers']}/{y['tower_count']}" in a,'暴露数与分母',tag)
    if row['tool']=='build_report':
     ck(len(re.findall(r'^### [一二三四五]、',a,re.M))==5 and all('['+e['id']+']' in a for e in x['evidence']) and '不能定位单塔或用于生产' in a,'五段及全部证据',tag)
     ranking=x['evidence'][1]['data']
     ck(all(risk(ranking,y) for y in ranking['rank']) and obs(x['evidence'][2]['data']),'报告风险与实况',tag)
     if k=='C08':
      ck(x['top_n']==[3,5][j] and len(re.findall(r'^\|FDR-',a,re.M))==x['top_n'] and (not j or x['report_id']!=turns[0]['response']['trace'][-1]['result']['data']['report_id']),'重建范围',tag)
    if 'verification' in x:
     v=x['verification']
     if v.get('unavailable'):
      ck(k=='B09' and '不可用' in a and 'metrics' not in v,'缺标签',tag)
      continue
     product=v['meta']['product'];c=cross[product]
     ck(c['head']==v['meta']['head'] and c['window']==[stamp(v['meta'][u]) for u in ('valid_start','valid_end')] and c['events']==v['total_strokes'] and v['active_cells']==c['metrics']['tp']+c['metrics']['fn'],'同窗观测',tag)
     for name,val in c['metrics'].items():
      ck(math.isclose(val,v['metrics'][name],abs_tol=1e-8) and (name=='tn' or (str(val) if isinstance(val,int) else f'{val:.4f}') in a),'校验矩阵与比率',tag,name)
     for name,b in v['bands'].items():
      g=c['grades'][name]
      ck(b['bounds']==g['cuts'] and b['counts']==g['all' if name=='probability' else 'active'] and '|'.join(map(str,b['counts'])) in a,'三类分档',tag,name)
for f in p.glob('用户*-extra.json'):
 for t in read(f.stem):
  for row in t['response']['trace']:
   if row['tool']=='query_lightning':ck(obs(row['result']['data']),'用户实况复算',f.stem)
for n in ('M1','M2','M3','R1','R2'):
 summaries[n]={key:round(sum(v[n][key] for v in audit['cases'].values()),3) for key in ('attempts','responses','turns','tools','seconds')}
for label,(k,n,j) in audit['mismatches']:extras[label+' '+k]+=1
print(checks, len(failed),failed[:12])
(p/'supplement.json').write_text(json.dumps(dict(checks=checks,failed=failed,original=extras,summaries=summaries),indent=1,ensure_ascii=False),encoding='utf8')
