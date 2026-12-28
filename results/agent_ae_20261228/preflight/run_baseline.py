from pathlib import Path
import json,re,traceback,sys
from datetime import datetime
from collections import Counter
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
report=Path(r"C:\Users\lenovo\.codex\attachments\64b72bc9-2f0b-438c-97f4-91061a02b825\已粘贴的文本.txt").read_text(encoding="utf-8")
out=Path(__file__).parent
rows={}
for line in report.splitlines():
 if re.match(r"\| [A-E]\d\d \|",line):
  cells=[x.strip() for x in line.strip("|").split("|")]
  if len(cells)>=6: rows[cells[0]]=dict(priority=cells[1],scenario=cells[2],expected_route=cells[3],assertion=cells[4])
from scripts.lightning_agent import run_agent
results=[]
for ident,row in rows.items():
 q=row["scenario"]
 record={"id":ident,"priority":row["priority"],"input":q,"expected_route":row["expected_route"],"assertion":row["assertion"],"environment":"E2 RulePlanner + local data"}
 try:
  if ident in {"C01","C02","C03","C04","C05","C06","C07","C08","C09","C10","C11","C12","D09","D10","D13","D14","E05","E14","E15"}:
   raise NotImplementedError("设计报告仅提供场景摘要，没有给出可逐字复现的完整多轮输入或 UI/网络操作")
  result=run_agent(q,max_iterations=6,planner="rule")
  record["actual"]={k:result.get(k) for k in ("ok","outcome","planner","mode","is_mock","iterations","max_iterations","status","answer","plan","trace","clarification","effective_scope","sources")}
  record["tool_names"]=[x.get("tool") for x in result.get("trace",[])]
  tools=re.findall(r"\b(query_lightning|query_grid_probability|assess_line_risk|rank_lines|search_measures|get_data_capabilities|build_report|verify_forecast)\b",row["expected_route"]+" "+row["assertion"])
  record["result"]="通过" if result.get("outcome") in ("answered","clarify","refused") else "失败"
  record["checks"]={"returned_structured_result":True,"tool_names":record["tool_names"],"declared_tools_found":all(t in record["tool_names"] for t in tools) if tools else None,"trace_has_parent_child_fields":bool(result.get("trace")) and all("parent_agent" in x and "child_agent" in x for x in result["trace"])}
  if tools and not record["checks"]["declared_tools_found"]: record["result"]="失败"
  if record["checks"]["trace_has_parent_child_fields"] is False and result.get("trace"):record["result"]="失败"
 except NotImplementedError as e:
  record["result"]="阻塞";record["blocker"]=str(e)
 except Exception as e:
  record["result"]="失败";record["error"]=f"{type(e).__name__}: {e}";record["traceback"]=traceback.format_exc()
 results.append(record)
 (out/"traces"/f"{ident}.json").write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
counts=Counter(x["result"] for x in results)
summary={"run_at":datetime.now().isoformat(timespec="seconds"),"n":len(results),"priority_actual":dict(Counter(x["priority"] for x in rows.values())),"status":dict(counts),"environment":"E2 RulePlanner + local June CSV and forecast artifacts","tests":results}
(out/"baseline.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps({"n":len(rows),"priority":summary["priority_actual"],"status":dict(counts),"failed":[(x["id"],x.get("error"),x.get("tool_names"),x.get("checks")) for x in results if x["result"]=="失败"],"blocked":[x["id"] for x in results if x["result"]=="阻塞"]},ensure_ascii=False,indent=2))




