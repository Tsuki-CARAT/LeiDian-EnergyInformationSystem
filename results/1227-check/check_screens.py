"""Read-only smoke checks on the local dashboard server. No chat or model requests."""
from urllib.request import build_opener, ProxyHandler
from urllib.parse import urlencode
from pathlib import Path
import json

base = 'http://127.0.0.1:8876'
client = build_opener(ProxyHandler({}))

def get(path, **params):
    assert path.startswith('/api/') and not path.startswith('/api/chat')
    with client.open(base + path + '?' + urlencode(params), timeout=100) as resp:
        return json.load(resp)

dist = Path(__file__).resolve().parents[2] / 'dashboard/dist'
for file in dist.rglob('*'):
    if not file.is_file():
        continue
    path = '/' if file.name=='index.html' else '/' + file.relative_to(dist).as_posix()
    with client.open(base+path,timeout=30) as r:
        assert r.read()==file.read_bytes(), path
tools = get('/api/tools')
assert tools['data_source']=='local' and tools['planner']=='deepseek'
print('Local assets verified, planner:',tools['planner'])
catalog = get('/api/dashboard/catalog')['data']
ranges = catalog['forecast_ranges']
assert not catalog['is_mock'] and not catalog['forecast_error']
assert len(catalog['lines'])==10 and len(catalog['evaluation'])==3
assert len(ranges)==34 and all(x['frames']==2856 for x in ranges)
assert len(catalog['frame_counts'])==2880
print('Catalog: 10 lines, 3 evaluation rows, 2856 x 34 forecasts')
events = 0
for day in range(1,31):
    obs=get('/api/dashboard/day',day=f'2026-06-{day:02d}')
    assert len(obs['frames'])==len(obs['outside'])==96
    counts=list(map(len,obs['frames']))
    assert counts==catalog['frame_counts'][(day-1)*96:day*96]
    events+=sum(counts)+sum(obs['outside'])
    if day==23:
        vals=[v[1] for v in obs['frames'][73]]
        assert (len(vals),sum(v>0 for v in vals),sum(v<0 for v in vals),max(map(abs,vals)))==(203,115,88,183.7)
        history=obs
assert events==378741
print('History: 30 days, 2880 frames,',events,'events incl. out of grid')
sse=base+'/api/observations/replay?day=2026-06-23&start=0&speed=100&loop=0'
seq=[]
with client.open(sse,timeout=60) as r:
    for raw in r:
        if not raw.startswith(b'data:'):
            continue
        msg=json.loads(raw[5:])
        if msg['status']=='ended':
            break
        i=msg['frame_index']
        assert not msg['is_mock'] and msg['status']=='playing'
        assert msg['observation']['summary']['in_grid_count']==len(history['frames'][i])
        seq.append(i)
assert seq==list(range(96))
print('Replay: 96 consecutive frames matched history on June 23')
for item in ranges:
    q=dict(time='2026-06-23 18:15',product=item['product'],head=item['head'])
    f=get('/api/forecast',**q)
    meta=f['meta']
    assert meta['is_mock'] is False and meta['hindcast'] and meta['stage']=='frozen'
    assert len(f['rank'])==10 and meta['head']==q['head'] and meta['product']==q['product']
    for g in (f['frame']['probability_grid'],f['conditional_count'],f['conditional_peak_ka']):
        assert len(g)==65 and all(len(row)==71 for row in g)
    v=get('/api/forecast/verification',**q,sidecar_sha256=meta['sidecar_sha256'])
    assert v['meta']['sidecar_sha256']==meta['sidecar_sha256']
    m=v['metrics']
    assert sum(m[k] for k in ['tp','fp','fn','tn'])==4615
    if q['product']=='1h_24' and q['head']==1:
        ref=[len(v['lightning_points']),sum(n>0 for row in v['actual_count'] for n in row),m['tp'],m['fp'],m['fn']]
        print('June 23 18:15-19:15: events / active / TP / FP / FN',ref)
        assert ref==[424,218,101,360,117]
print('PASS: all 34 heads and their verification windows')
