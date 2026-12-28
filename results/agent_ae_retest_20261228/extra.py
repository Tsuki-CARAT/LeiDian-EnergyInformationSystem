import sys
sys.argv=['suite.py','rule']
from pathlib import Path
exec(Path(__file__).with_name('suite.py').read_text(encoding='utf-8-sig').split('keys=sorted(rows')[0])
extra={
'C08':[R,'重点线路 top3 改 top5 重新生成'],
'C04':[U,'切到 3h×8 再看','第1头'],
'D08':[G+'对比 FDR-05 和 FDR-01 风险，查前一小时落雷，检索措施并生成报告'],
'D10':[G+f'FDR-{i:02d} 风险' for i in range(1,11)]+['生成预警报告 起报前一小时'],
'A12':['fdr-05 在 2026-06-15 12:45 双头第2头 风险如何'],
'C03':[L,'再看 2026-06-15 13:00'],
'用户改截止':['查询 2026-06-23 18:15 起3小时全域实况落雷，并统计 2026年6月1号到2026年6月5号FDR-01 走廊落雷。','可不可以将上面的统计改成FDR-01 走廊落雷到6月5号早上8点'],
'用户跨日':['统计 FDR-05 走廊落雷','2026-06-01 00:00','到6月5号24:00'],
'用户反问':['查询 2026-06-23 18:15 起3小时全域实况落雷，并统计2026年6月1号到6月5号早上8点 FDR-05 走廊落雷。','哪个时间不充分','查历史落雷','从00:00开始'],
'用户时长':['查询 2026-06-23 18:15 起'+n+'小时全域实况落雷，并统计 FDR-01 走廊落雷。' for n in '一两三五']}
for k,seq in extra.items():
 rec=turns(seq)
 (P/(k+'-extra.json')).write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf8')
 for t in rec[-2:]:
  r=t['response'];print(k,r['outcome'],r['answer'].split('】\n')[-1][:70],[(s['tool'],s['args']) for s in r.get('trace',[])][:3])
