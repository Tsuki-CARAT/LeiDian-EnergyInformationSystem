from pathlib import Path
import os,json,csv,re,statistics,math,collections,bisect,datetime,functools
P=Path(__file__).resolve().parent
os.chdir(P)
def load(name):return json.loads(Path(str(name)+'.json').read_text(encoding='utf8'))
def table(name):
 with open('../../02_原始数据/'+name+'.csv',encoding='utf-8-sig') as f:yield from csv.DictReader(f)
def save(n,obj): Path(n+'.json').write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf8')
lines={a['line_id']:a for a in table('lines')}
meas={a['measure_id']:a for a in table('measures_library')}
tw=collections.defaultdict(list)
for x in table('towers'):
 if x['in_grid']=='1':tw[x['line_id']].append(int(x['cell_id']))
events=sorted((x['time'],int(x['cell_id']),float(x['current_ka'])) for x in table('lightning_points_202606') if x['in_grid']=='1')
def between(a,b,line=None):
 cells=set(tw[line]) if line else None
 return [(t,c,i) for t,c,i in events[bisect.bisect_left(events,(a,)):bisect.bisect_left(events,(b,))] if not line or c in cells]
def flat(v):return sum(v,[])
def date(t):return t.replace('T',' ')[:19] if len(t)>16 else t+':00'
cross={};mismatches=[];windows={};checks=collections.Counter()
def chk(test,*note):
 checks[note[0]]+=1
 if not test:mismatches.append(note)
for prod in ('1h_3h','1h_24','3h_8'):
 s=load('sse_'+prod+'_51')[0];f=s['forecast'];v=load('verify_'+prod+'_15')
 m=f['meta'];z=flat(f['frame']['probability_grid']);assert len(z)==4615 and min(z)>=0 and max(z)<=1
 a,b=map(date,(m['valid_start'],m['valid_end']))
 e=between(a,b);actual=collections.Counter(c for _,c,i in e)
 chk([actual[j] for j in range(4615)]==flat(v['actual_count']),'校验逐格实况',prod)
 pred={i for i,p in enumerate(z) if p>=m['threshold']}
 tp=len(pred&set(actual));fp=len(pred)-tp;fn=len(actual)-tp
 metrics=dict(tp=tp,fp=fp,fn=fn,tn=4615-tp-fp-fn,POD=tp/(tp+fn),FAR=fp/(tp+fp),CSI=tp/(tp+fp+fn))
 for key,value in metrics.items():chk(math.isclose(value,v['metrics'][key],abs_tol=1e-8),'校验指标',prod,key)
 grades={}
 for typ,bds in v['grade_lower_bounds'].items():
  g=z if typ=='probability' else flat(f[typ])
  bins=[bisect.bisect_right(bds,i) for i in g]
  grades[typ]=dict(cuts=bds,all=[bins.count(i) for i in range(4)],active=[sum(bins[j]==i for j in actual) for i in range(4)])
 risks={}
 for line,record in lines.items():
  arr=[z[i] for i in tw[line]]
  score=statistics.mean(arr)*float(record['voltage_kv'])/10*(1+.04*min(5,int(record['historical_fault_count'])))
  row=dict(risk_score=score,exposed_towers=sum(i>=.35 for i in arr),tower_count=len(arr),risk_level='蓝黄橙红'[bisect.bisect_right([.2,.35,.5],score)])
  risks[line]=row; orig=next(i for i in f['rank'] if i['line_id']==line)
  chk(all(orig[k]==val or (k=='risk_score' and abs(orig[k]-val)<1e-7) for k,val in row.items()),'线路复算',prod,line)
 cross[prod]=dict(window=[a,b],head=m['head'],threshold=m['threshold'],mean=statistics.mean(z),peak=max(z),above=len(pred),metrics=metrics,grades=grades,risks=risks,events=len(e))
save('crosscheck',cross)
@functools.lru_cache(None)
def obs(a,b,line):
 e=between(a,b,line);cells=collections.Counter(c for t,c,i in e)
 d=datetime.datetime.fromisoformat(a)
 bins=collections.Counter(int((datetime.datetime.fromisoformat(t)-d).total_seconds()//900) for t,c,i in e)
 x=dict(total_strokes=len(e),positive=sum(i>0 for t,c,i in e),negative=sum(i<0 for t,c,i in e),active_cells=len(cells),max_current_ka=max((abs(i) for t,c,i in e),default=None),hotspots=[dict(cell_id=j,count=cells[j]) for j in sorted(cells,key=lambda j:(-cells[j],j))[:5]])
 windows[str((a,b,line))]=dict(x,frames=dict(bins))
 return x,bins
def check(r,key):
 ans=r['answer'];tt=r['trace']
 chk(r['iterations']<=r['max_iterations'],'轮次',key)
 if r['outcome']=='refused':chk(tt and tt[0]['tool']=='get_data_capabilities','拒答路由',key)
 for t in tt:
  n=t['tool'];chk(n in ('assess_line_risk','query_grid_probability','query_lightning','rank_risk_lines','get_data_capabilities','search_measures','build_report'),'工具白名单',key,n)
  chk(all(i in t for i in ('iteration','agent','args','result','elapsed_ms','subgraph')),'执行记录',key)
  if not t['result']['ok']:continue
  x=t['result']['data']
  if n=='query_lightning':
   o,bins=obs(date(x['start_time']),date(x['end_time']),x['line_id'])
   chk(all(x[j]==v for j,v in o.items()),'实况字段',key)
   chk(sum(i['count'] for i in x['frames'])==o['total_strokes'] and all(f['count']==bins[j] for j,f in enumerate(x['frames'])),'逐帧',key)
   if r['outcome']!='limit':
    chk(all(w in ans for w in [f"入格落雷 {o['total_strokes']} 次",f"正闪 {o['positive']} 次",f"负闪 {o['negative']} 次",f"活跃格 {o['active_cells']} 个",f"{o['max_current_ka']} kA"]),'落雷正文',key)
  if n=='search_measures':
   for item in x['items']:
    row=meas[item['measure_id']]
    chk(all(str(item[k])==row[k] and row[k] in ans for k in ('measure_id','priority','citation','measure_text')),'措施及引用',key)
  if n=='query_grid_probability':
   f=load('sse_'+x['product']+'_51')[0]['forecast'];z=flat(f['frame']['probability_grid'])
   ids=set(tw[x['line_id']]) if x['line_id'] else [x['cell_id']] if x['cell_id'] is not None else range(4615)
   a=[z[i] for i in ids]
   chk(abs(statistics.mean(a)-x['prob_mean'])<1e-7 and max(a)==x['prob_max'] and sum(i>=x['query_threshold'] for i in a)==x['cells_ge_threshold'] and all(z[i['cell_id']]==i['probability'] for i in x['top_cells']),'格点概率',key)
   chk(f"{x['prob_mean']:.4%}" in ans and f"{x['prob_max']:.2%}" in ans and f"{x['cells_ge_threshold']} 个" in ans,'概率正文',key)
  if n in ('rank_risk_lines','assess_line_risk'):
   for y in x.get('rank',[x]):
    o=cross[x['product']]['risks'][y['line_id']]
    chk(abs(o['risk_score']-y['risk_score'])<1e-7 and o['exposed_towers']==y['exposed_towers'] and o['risk_level']==y['risk_level'],'风险字段',key)
    chk(all(w in ans for w in (y['line_id'],f"{y['risk_score']:.4f}",y['risk_level']+'色',f"{y['exposed_towers']}/{y['tower_count']}")),'风险正文',key)
  if n=='build_report':
   chk(ans.strip()==x['markdown'].strip(),'回答与底稿逐字相同（诊断）',key)
   ev=x['evidence'];sm={item['measure_id']:item for e in ev if e['tool']=='search_measures' for item in e['data']['items']}
   chk(all(i in sm and sm[i]['citation']==meas[i]['citation'] for i in re.findall(r'M\d{3}',ans)),'报告措施证据',key)
   chk(len(re.findall('^## ',x['markdown'],re.M))==5 and all('['+e['id']+']' in x['markdown'] for e in ev),'报告底稿证据',key)
   chk(all('['+e['id']+']' in ans for e in ev[:5]),'聊天正文证据标号',key)
   top=ev[1]['data']['rank'][0];obsrow=ev[2]['data'];grid=ev[0]['data']
   chk(all(w in ans for w in [top['line_id'],f"{top['risk_score']:.4f}",top['risk_level']+'色',f"{grid['prob_mean']:.2%}",f"{grid['prob_max']:.2%}",str(obsrow['total_strokes'])+' 次','2 km','不能定位单塔']),'报告主要事实',key)
   chk(all(i in meas for i in re.findall(r'M\d{3}',ans)),'报告措施',key)
def core(r):
 return [r['outcome'],[(t['tool'],t['args'],t['result'].get('ok'),{k:v for k,v in t['result'].get('data',{}).items() if k not in ('report_id','evidence','references')}) for t in r['trace']]]
cases={}
for file in sorted(Path('traces').glob('*_M1.json')):
 k=file.stem[:3];runs={};info={}
 for n in ('M1','M2','M3','R1','R2'):
  rec=load('traces/'+k+'_'+n)['turns'];rs=[t['response'] for t in rec];runs[n]=rs
  info[n]=dict(attempts=sum(r['model_attempts'] for r in rs),responses=sum(r['model_responses'] for r in rs),turns=len(rs),tools=sum(len(r['trace']) for r in rs),outcomes=[r['outcome'] for r in rs],seconds=sum(t['seconds'] for t in rec))
  for j,r in enumerate(rs):check(r,[k,n,j])
  if k=='D13':
   chk(max(rec[i]['start'] for i in [0,2])<min(rec[i]['start']+rec[i]['seconds'] for i in [0,2]) and [r['context']['line_id'] for r in rs]==['FDR-05']*2+['FDR-01']*2,'并发隔离',n)
 info['stable']=all(list(map(core,rs))==list(map(core,runs['M1'])) for rs in runs.values())
 info['rule_identical']=all(a['answer']==b['answer'] for a,b in zip(runs['R1'],runs['R2']))
 cases[k]=info
for path in Path('.').glob('用户*-extra.json'):
 for turn in load(path.stem):check(turn['response'],path.stem)
save('windows',windows)
save('audit',dict(cases=cases,checks=checks,mismatches=mismatches))
print(checks,len(mismatches),mismatches[:10],[(k,v['stable'],v['rule_identical']) for k,v in cases.items() if not v['stable'] or not v['rule_identical']])

