"""Validate sources, reduce paired runs and freeze the #10 handoff, without test data."""
import argparse
import csv
import json
import sys
from statistics import mean
from pathlib import Path

from train_precision import base, RUNS, SEEDS, folder, digest, MASKS, BUDGETS, history_size
from score_precision import score, labels, verify_source, model_path, prepare, N, records
from precision_metrics import pick, points, metrics, summarize, QUAL, RATES

OUT = base.ROOT/"results/issue25"
CASES = ("ref", "rate", "persist", *RUNS)
LINES = {"1h_24": "1h×24", "3h_8": "3h×8", "1h_3h": "1h&3h"}
DETAIL = ("best_CSI", "best_POD", "best_FAR", "best_precision", "best_HSS",
          "matched_CSI", "matched_precision", "matched_POD", "matched_FAR",
          "matched_fp", "matched_fn", "matched_alerts", "best_fp", "best_fn",
          "brier", "ece", "bss", "parameters", "seconds", "peak_mib", "epochs", "chosen")


def delta(a, b):
    return a-b if a is not None and b is not None else None


def evidence(root):
    fingerprint = [digest(Path(__file__).with_name(name))
                   for name in ("precision_metrics.py", "score_precision.py")]
    rows = {}
    for line in LINES:
        for seed in SEEDS:
            for v in CASES:
                path = folder(root, v, line, seed)/"validation.json"
                row = base.read(path)
                base.require([row["variant"], row["product"], row["seed"]] == [v, line, seed], "验证集索引异常")
                record = row["record"]
                base.require(row["fingerprint"] == fingerprint and record == records(root, v, line, seed),
                             "评估代码或训练记录已改变")
                if record["sha256"]:
                    base.require(digest(model_path(root, v, line, seed)) == record["sha256"], "权重已变化")
                base.require(len(row["heads"]) == len(row["scan"]) == len(base.WINDOWS[line]), "缺失预测头")
                for j, h in enumerate(row["heads"]):
                    base.require(h["n"] == N and len(row["scan"][j]) == 99, "验证样本范围错误")
                    ref = rows[line, seed, "ref"]["heads"][j] if v != "ref" else h
                    base.require(ref["positives"] == h["positives"] and ref["best"]["POD"] == h["floor"],
                                 "逐头下限未配对")
                    t = [metrics(tp, fp, h["positives"]-tp, N-h["positives"]-fp, k/100)
                         for k, (tp, fp) in enumerate(row["scan"][j], 1)]
                    base.require(points(t, ref["best"]["tp"]) == (h["best"], h["matched"], h["infeasible"]),
                                 "扫描表与判定点不符")
                base.require(all(row["summary"][k] == val for k, val in summarize(row["heads"]).items()),
                             "逐头汇总不一致")
                rows[line, seed, v] = row
    return rows


def pair(rows, line, variant):
    return [rows[line, s, variant]["summary"] for s in SEEDS]


def choose(rows, line):
    return pick({v: pair(rows, line, v) for v in CASES})


def experiment_settings(root, config):
    """Export the fixed settings alongside the actual run logs for reproducibility."""
    variants = {}
    for v in ("ref", *RUNS):
        variants[v] = dict(
            history=history_size(v), mask_indices=MASKS.get(v, []),
            cap=int(v[1:]) if v in {"e"+str(n) for n in BUDGETS} else 4,
            loss={"focal": "focal", "tv": "tversky_bce"}.get(v, "bce"),
            pos_weight_power=0 if v in ("bce", "focal", "tv") else .25 if v in ("quarter", "combo") else .5,
            negative_keep=.5 if v == "sample" else 1.,
            spatial_residual=v in ("context", "combo"))
    return dict(
        run=root.name, seeds=SEEDS, products=base.WINDOWS, window_unit="15 min",
        train=config["train"], validation=config["validation"], test_evaluated=False,
        plan_sha256=config["plan"], trainer_sha256=config["trainer"],
        model="train_precision.Forecast (RiskNet, Swin V2, MoE top 2 of 4)",
        spatial_residual=dict(input="last snapshot, channels 0..8", average_pool=[7,17,33],
                              count_include_pad=False, projection="1x1 27->24, GELU, 1x1 24->heads"),
        optimizer=dict(name="AdamW", lr=config["lr"], weight_decay=config["weight_decay"],
                       batch=config["batch"], shuffle=False, clip_grad_norm=1.0),
        early_stop=dict(monitor="validation total loss", min_delta=config["min_delta"],
                        patience=config["patience"], checkpoint="first absolute minimum"),
        pos_weight="(training negatives / positives) ** pos_weight_power, per head",
        focal=dict(alpha_positive=.75, alpha_negative=.25, gamma=2),
        tversky_bce=dict(fp=.7, fn=.3, smooth=1., bce=.7, tversky=.3),
        regression="0.1 * positive-only smooth L1 of log1p count and log1p peak",
        moe_balance=.01, sampling="independent head-cell draws, positives always kept, classification only",
        controls=["rate", "persist"], variants=variants)


def freeze(root, rows, x, archive, config, settings):
    picked = {}
    for line in LINES:
        v, reasons = choose(rows, line)
        seed = 2026
        row = rows[line, seed, v]
        ref = rows[line, seed, "ref"]
        rates, truth = labels(archive, line)
        verified = score(root, x, archive, line, v, seed, rates, truth, {}, ref)
        base.require(verified["scan"] == row["scan"] and verified["summary"] == row["summary"]
                     and verified["heads"] == row["heads"], "重载验证不一致")
        record = row["record"]
        params = settings["variants"][v]
        base.require(record["masked"] == params["mask_indices"] and record["history"] == params["history"]
                     and record["cap"] == params["cap"], "入选配置与训练记录不一致")
        path = model_path(root, v, line, seed)
        picked[line] = dict(variant=v, seed=seed, product=line,
            version=line+"-"+record["sha256"][:12],
            reason="未出现同时达标的方案" if v == "ref" else "全部达标者中按匹配精确率、CSI、耗时和标识排序第一",
            decisions=reasons, weights=path.relative_to(base.ROOT).as_posix(), sha256=record["sha256"],
            history=record["history"], mask_indices=record["masked"], pos_weight=record["pos_weight"],
            best_epoch=record["chosen"], cap=record["cap"], epochs=record["epochs"],
            windows=base.WINDOWS[line], run=path.parent.relative_to(base.LOCAL).as_posix(),
            hyperparameters=params, parameters=record["parameters"],
            validation_only=[dict(head=h["head"], max_csi=h["best"], matched=h["matched"]) for h in row["heads"]],
            replay_checked=len(verified["heads"]))
    return dict(**config, products=picked, source_commit="0713a4b", plan_commit="468efd8",
                code={p: digest(Path(__file__).with_name(p)) for p in
                      ["train_precision.py", "score_precision.py", "precision_metrics.py", "risk_swin.py",
                       "02_train_model.py", "train_heads.py", "issue25_summary.py"]},
                preprocessing="log1p columns 0..7 then train [24,1911) mean/std then zero mask. Edge repeat frame 24.",
                optimizer="AdamW, clip 1.0, no shuffle", window_unit="15min [start,end)",
                decision="validation only; calibration and final thresholds deferred to #10")


def write_table(path, rows):
    # Tab separation lets users import the tables without locale-dependent CSV parsing.
    with path.open("w", encoding="utf8", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        for row in rows:
            w.writerow(["NA" if val is None else val for val in row])


def curves(rows):
    yield ("line","seed","case","epoch","train","validation","sec","mib","pos","neg","updates","chosen")
    for (line, s, v), row in rows.items():
        rec = row["record"]
        for e in rec.get("curve", []):
            yield [line,s,v,*[e.get(k) for k in ("epoch","train","validation","seconds","peak_mib",
                                                  "positives","negatives","updates")],rec["chosen"]]


def scans(rows):
    yield ("line","seed","case","head","cut_pct","TP","FP","FN","TN")
    for (line, s, v), row in rows.items():
        for j, pairs in enumerate(row["scan"]):
            pos = row["heads"][j]["positives"]
            for cut, (tp, fp) in enumerate(pairs, 1):
                yield (line,s,v,j+1,cut,tp,fp,pos-tp,N-pos-fp)


def heads(rows):
    yield ["line","seed","case","head","begin","end","n","pos","prevalence","train_rate","floor",
           *QUAL, "Brier_vs_rate","ECE_vs_rate","Brier_vs_ref","ECE_vs_ref","mode","reason",
           *RATES,*["delta_"+k for k in RATES]]
    for (line, s, v), row in rows.items():
        for i, h in enumerate(row["heads"]):
            ref = rows[line,s,"ref"]["heads"][i]
            rate = rows[line,s,"rate"]["heads"][i]
            for mode in ("best","matched"):
                rec = h[mode] or {}
                vals = [rec.get(k) for k in RATES]
                deltas = [delta(rec.get(k), (ref[mode] or {}).get(k)) for k in RATES]
                reason = (h["infeasible"] or "") if mode == "matched" else ""
                if rec:
                    if not rec["alerts"]:
                        reason += "无告警"
                    if not h["positives"]:
                        reason += "无正样本"
                    if rec["HSS"] is None:
                        reason += "HSS分母为零"
                yield [line,s,v,i+1,*h["window"],N,h["positives"],h["prevalence"],h["train_rate"],h["floor"],
                       *[h[k] for k in QUAL],h["brier"]-rate["brier"],h["ece"]-rate["ece"],
                       h["brier"]-ref["brier"],h["ece"]-ref["ece"],mode,reason,*vals,*deltas]


def bins(rows):
    yield ("line","seed","case","head","bin","n","mean","frequency")
    for (line, s, v), row in rows.items():
        for h in row["heads"]:
            for k, b in enumerate(h["bins"]):
                yield (line,s,v,h["head"],k,b["n"],b["mean"],b["frequency"])


def pairs(rows):
    yield ("line","case","metric","seed2026","seed2027","mean","min","max","diff2026","diff2027",
           "diff_mean","valid_heads2026","valid_heads2027")
    for line in LINES:
        for v in CASES:
            for k in DETAIL:
                vals = [r[k] for r in pair(rows,line,v)]
                differences = [delta(x,b[k]) for x,b in zip(vals,pair(rows,line,"ref"))]
                stats = [f(vals) for f in (mean,min,max)] if None not in vals else [None]*3
                counts = []
                for s in SEEDS:
                    if k.startswith(("best_", "matched_")):
                        mode, key = k.split("_",1)
                        counts.append(sum((h[mode] or {}).get(key) is not None for h in rows[line,s,v]["heads"]))
                    else:
                        counts.append(len(base.WINDOWS[line]) if rows[line,s,v]["summary"][k] is not None else 0)
                yield [line,v,k,*vals,*stats,*differences,
                       mean(differences) if None not in differences else None,*counts]


def publish(root, target):
    verify_source()
    x, archive, config = prepare()
    base.require(base.read(root/"settings.json") == json.loads(json.dumps(config)), "训练设置不符")
    rows = evidence(root)
    settings = experiment_settings(root, config)
    with archive:
        selected = freeze(root, rows, x, archive, config, settings)
    target.mkdir(parents=True, exist_ok=True)
    for name, gen in (("heads",heads), ("scan",scans), ("pairs",pairs), ("bins",bins), ("curves",curves)):
        write_table(target/(name+".tsv"),gen(rows))
    base.save(target/"config.json", settings)
    base.save(target/"selected_models.json", selected)
    base.save(target/"models.json", [dict(product=p,seed=s,variant=v,record=r["record"],
              summary=r["summary"],periods=[h["period"] for h in r["heads"]]) for (p,s,v),r in rows.items()])
    from issue25_report import render
    render(target)
    print("逐头复算成功", {line:item["variant"] for line,item in selected["products"].items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="issue25")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    try:
        base.require(args.run.isidentifier(), "运行名非法")
        publish(base.LOCAL/args.run, args.out)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        sys.exit(f"汇总中止。{exc}")
