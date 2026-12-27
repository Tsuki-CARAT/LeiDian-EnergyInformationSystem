"""Freeze #10 phase-one validation choices. Never load test features or labels here."""
import hashlib
import json

from issue10_validate import (OUT, PARENT, base, digest, LINES, METHODS, TRAIN, VAL,
                              best_probability, points)
from score_precision import verify_source
from taskbook_split import split_summary

FROZEN = base.ROOT/"experiments/issue10/frozen"
LOCAL = base.LOCAL/"issue10_final_v1"
INDEX = LOCAL/"parameters.json"
LOCK = FROZEN/"manifest.json"
INPUT = base.LOCAL/"issue6_v2"
APPROVED = {"1h_24": ("both","platt"), "3h_8": ("balance","platt"),
            "1h_3h": ("prior","isotonic")}
PHASE_ONE = "789604cc67914f99dcd0247f6cbb3687b098008a0477317ec612085155ae9dda"


def fingerprint(obj):
    content = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",",":"), allow_nan=False)
    return hashlib.sha256(content.encode("utf8")).hexdigest()


def code_hash(name):
    text = (base.ROOT/"scripts"/name).read_text(encoding="utf8")
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def validate_scan(rows, chosen):
    base.require([p["threshold"] for p in rows]==[i/100 for i in range(1,100)],
                 "验证扫描范围变化")
    base.require(points(rows)[0]==chosen, "验证阈值不是最大 CSI 或违反并列规则")


def immutable(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        prior = path.read_bytes()
        if path != INDEX:
            prior = prior.replace(b"\r\n", b"\n")
        base.require(prior==content, f"已有冻结文件不同 {path.name}")
    else:
        with path.open("xb") as f:
            f.write(content)


def check_files(index):
    for line, item in index["products"].items():
        base.require(len(item["components"])==1 and item["choice"]=="parent"
                     and not item["extra_input"], f"{line} 不是原交接模型")
        c = item["components"][0]
        base.require(c["type"]=="Forecast" and digest(base.ROOT/c["weights"])==c["sha256"],
                     f"{line} 权重不匹配")
        base.require(bool(c["bias"])==(line=="1h_3h"), "空间偏置配置不符")
        if c["bias"]:
            base.require(digest(base.ROOT/c["bias"])==c["bias_sha256"], "空间偏置文件不符")


def load_lock():
    lock = base.read(LOCK)
    key = lock.pop("freeze_id")
    base.require(fingerprint(lock)==key, "冻结清单被修改")
    lock["freeze_id"] = key
    base.require(digest(INDEX)==PHASE_ONE==lock["parameter_sha256"], "校准器与冻结版本不符")
    index = base.read(INDEX)
    check_files(index)
    base.require(lock["split"]==split_summary() and lock["source"]==index["source"],
                 "时间划分或数据版本不符")
    for name, sha in lock["code"].items():
        base.require(code_hash(name)==sha, f"推理依赖版本变化 {name}")
    for line,item in lock["products"].items():
        base.require(index["products"][line]["recommended"]==item["method"]==APPROVED[line][1],
                     "交接方法变化")
        table = FROZEN/f"{line}_validation.tsv"
        base.require(hashlib.sha256(table.read_bytes().replace(b"\r\n",b"\n")).hexdigest()
                     ==item["scan_sha256"], "验证阈值记录变化")
    return lock,index


def freeze():
    verify_source()
    src = OUT/"validation_index.json"
    base.require(digest(src)==PHASE_ONE, "第一阶段索引与 PR #31 复验版本不符")
    index = base.read(src)
    base.require(index["validation_only"] and not index["test_evaluated"] and index["seed"]==2026
                 and index["train"]==list(TRAIN) and index["validation"]==list(VAL),
                 "来源不是验证集交接")
    check_files(index)
    for name, sha in index["hashes"].items():
        base.require(digest(base.ROOT/name)==sha, f"验证来源变化 {name}")
    feat = base.read(INPUT/"feature_config.json")
    base.require(feat["split_reference"]==split_summary(), "数据切分不符")
    original = base.read(PARENT/"candidate_index.json")
    manifest = {k:index[k] for k in ("source","history","normalization","transform","threshold",
                                      "formula","seed","versions","fit_early","late")}
    manifest.update(split=split_summary(), parameter_sha256=PHASE_ONE, products={},
                    parameter_file=INDEX.relative_to(base.ROOT).as_posix(),
                    source_commit="1f6aa5610ba93f09cec5ecd11396c1955d514861",
                    features=feat["columns"], fill_means=feat["fill_means"],
                    domain=dict(rows=65,cols=71,cell_km=2,minutes=15,window_unit="15 min"),
                    code={n:code_hash(n) for n in ("issue10_calibration.py","validation_calibration.py",
                          "train_precision.py","risk_swin.py","precision_metrics.py","verify_storm.py",
                          "02_train_model.py","train_storm.py","train_heads.py")})
    for line in LINES:
        expected,method = APPROVED[line]
        spec = index["products"][line]
        old = original["products"][line]
        case = old["previous"] if old["case"]=="previous" else old["case"]
        path = OUT/f"{line}.json"
        base.require(digest(path)==spec["results_sha256"], "验证明细变化")
        data = base.read(path)
        base.require(best_probability(data["summary"]["transfer"])==spec["recommended"]==method
                     and case==expected and spec["components"][0]["sha256"]==old["sha256"]
                     and spec["mask_indices"]==old["mask_indices"], "模型与验证决策不符")
        comp = spec["components"][0]
        rec = base.read((base.ROOT/comp["weights"]).with_name("run.json"))
        entry = dict(model=case, method=method, variant=spec["variant"], mask_indices=spec["mask_indices"],
                     parameters=rec["parameters"], epoch=rec["chosen"], pos_weight=rec["pos_weight"],
                     component=comp, heads=[], validation_sha256=spec["results_sha256"])
        columns = ["threshold","tp","fp","fn","tn","CSI","POD","FAR","precision","HSS","alerts"]
        rows = ["\t".join(["head","method","selected",*columns])]
        for num,(h,res,window) in enumerate(zip(spec["heads"],data["heads"],base.WINDOWS[line],
                                               strict=True),1):
            base.require(h["head"]==res["head"]==num and h["window"]==res["window"]==list(window),
                         "预测头错位")
            params = {}
            for m in METHODS:
                r = res["full"][m]
                validate_scan(r["scan"],r["point"])
                value = h["methods"][m]
                base.require(value==dict(params=r["params"],threshold=r["point"]["threshold"]),
                             "校准器或阈值被更改")
                rev = r["reverse"]
                base.require(rev["low"]<rev["high"] and rev["alerts"][0]>rev["alerts"][1],
                             "验证帧阈值反向检查失败")
                params[m] = dict(threshold=value["threshold"], parameter_sha256=fingerprint(value["params"]),
                                 reverse=rev)
                for p in r["scan"]:
                    cols = [p[k] if p[k] is not None else "NA" for k in columns]
                    rows.append("\t".join(map(str,[num,m,int(p==r["point"]),*cols])))
            entry["heads"].append(dict(head=num,window=list(window),train_rate=res["train_rate"],
                                        methods=params))
        content = ("\n".join(rows)+"\n").encode("utf8")
        immutable(FROZEN/f"{line}_validation.tsv", content)
        entry["scan_sha256"] = hashlib.sha256(content).hexdigest()
        entry["version"] = line+"-"+fingerprint(entry)[:16]
        manifest["products"][line] = entry
        print(line,case,method,len(rows)-1,entry["version"])
    immutable(INDEX,src.read_bytes())
    manifest["freeze_id"] = fingerprint(manifest)
    immutable(LOCK,(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False)+"\n").encode("utf8"))
    print("Frozen",load_lock()[0]["freeze_id"])


if __name__=="__main__":
    freeze()
