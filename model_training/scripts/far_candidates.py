"""Rebuild exploratory validation candidates and refit all #10 calibration comparisons."""
from pathlib import Path
import numpy as np
from far_resolution import predict, context, LINES, SEEDS, base, labels, digest, REPORT, compare
from score_far import parent_prediction, view, STAGES
from train_far_short import OUT as SHORT, contrast
from train_far import NTRAIN, TRAIN, VAL, PARENT
from far_metrics import evaluate, summary
from issue10_calibration import assess, summarize, best_probability, METHODS
from issue10_validate import OUT as PHASE1
import torch

CANDIDATES = {"1h_24":"half", "3h_8":"half", "1h_3h":"trend"}


def forecast(line, seed, ctx, archive):
    if line != "1h_3h":
        forecasts = predict(ctx,archive,line,seed)
        return forecasts["parent"],forecasts["half"]
    z,sha = parent_prediction(ctx,line,seed)
    f = contrast(ctx[2][False][NTRAIN:],"trend")
    folder = SHORT/str(seed)/"trend"
    r = base.read(folder/"run.json")
    base.require(digest(folder/"model.pt")==r["sha256"] and sha==r["parent"],"活动变化权重错误")
    w = torch.load(folder/"model.pt",map_location="cpu",weights_only=True)["weight"].cuda()
    return view(z),view(z+torch.nn.functional.conv2d(f,w))


def candidate_files(line):
    folders = []
    if line=="1h_3h":
        folders.append(SHORT/"2026"/"trend")
    elif line=="1h_24":
        folders += [STAGES["joint"].OUT/line/"2026"/case for case in STAGES["joint"].CASES]
        folders.append(STAGES["history"].OUT/line/"2026"/"rank")
    else:
        folders.append(STAGES["history"].OUT/line/"2026"/"long")
        folders += [base.LOCAL/"edge_joint_v1"/line/"2026"/c for c in ("spatial","boundary","regime")]
    return [dict(path=(d/"model.pt").relative_to(base.ROOT).as_posix(),sha256=digest(d/"model.pt"))
            for d in folders]


def main():
    ctx,archive = context()
    original = base.read(PHASE1/"validation_index.json")
    index = dict(test_evaluated=False, validation_only=True, exploratory=True, seed=2026,
                 phase1=digest(PHASE1/"validation_index.json"), train=TRAIN, validation=VAL,
                 scorer=digest(Path(__file__)), products={})
    with archive:
        for line in LINES:
            rates,ys = labels(archive,line)
            for seed in SEEDS:
                name = CANDIDATES[line]
                parent,prob = forecast(line,seed,ctx,archive)
                fine_file = base.read(REPORT/f"fine_{line}_{seed}.json")
                if line=="1h_3h":
                    fine_file[name] = base.read(SHORT/f"{seed}.json")[name]["fine"]["heads"]
                h0 = base.read(REPORT/f"{line}_{seed}.json")["parent"]["heads"]
                main_heads, fine_heads = [], []
                for i,(p,y,r) in enumerate(zip(prob,ys,h0,strict=True)):
                    base.require(abs(float(((parent[i].astype(float)-y)**2).mean())-r["brier"])<1e-10,
                                 "原输出不一致")
                    primary = evaluate(p,y,r)
                    fine = compare(p,y,fine_file["parent"][i])
                    base.require(fine==fine_file[name][i],"细扫复验错误")
                    main_heads.append(primary)
                    fine_heads.append(fine)
                base.save(REPORT/f"candidate_{line}_{seed}.json",dict(main=main_heads,fine=fine_heads))
                print(line,seed,"replayed",len(fine_heads),flush=True)
                if seed != 2026:
                    continue
                cases = [assess(p,y,float(rate),line=="1h_3h","cuda")
                         for p,y,rate in zip(prob,ys,rates,strict=True)]
                means = {s:{m:summarize([h[s][m] for h in cases]) for m in METHODS}
                         for s in ("full","transfer")}
                method = best_probability(means["transfer"])
                old = original["products"][line]
                base.require(old["components"][0]["sha256"]==
                             base.read(PARENT/"candidate_index.json")["products"][line]["sha256"],
                             "与第一阶段权重不匹配")
                path = REPORT/f"calibration_{line}.json"
                base.save(path,dict(heads=cases,summary=means))
                index["products"][line] = dict(name=name, original=old["components"],
                       additional=candidate_files(line), probability_candidate=method,
                       evaluation_sha256=digest(path), heads=[
                       dict(window=window, params={m:h["full"][m]["params"] for m in METHODS},
                            thresholds={m:h["full"][m]["point"]["threshold"] for m in METHODS},
                            raw_fine_csi=best["best"]["threshold"],
                            raw_fine_floor=best["strict"]["threshold"] if best["strict"] else None)
                       for h,best,window in zip(cases,fine_heads,base.WINDOWS[line],strict=True)])
                print(line,method,means["transfer"][method],flush=True)
    base.save(REPORT/"exploration.json",index)


if __name__ == "__main__":
    main()
