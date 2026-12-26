"""Package local course reports. No raw data, tensors, model binaries or frame exports."""

import hashlib
import html
import json
import posixpath
import re
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import unquote

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[2]
DEST = ROOT / "results"
MODEL = "model_training/"
PAGES = {
    "model_training/results/delivery.md": "任务清单",
    "model_training/results/model_card.md": "三线模型卡",
    "model_training/results/defense.html": "离线答辩",
    "results/line_brief.html": "巡检简报",
    "model_training/results/data_audit.md": "数据审计",
    "model_training/results/bigdata_perf.md": "批处理",
    "model_training/results/ablation.md": "消融实验",
    "model_training/results/loss_extension.md": "损失对照",
    "model_training/results/eval_report.md": "校准与终评",
    "model_training/results/line_hits.md": "告警诊断",
}
STYLE = """
*{box-sizing:border-box}body{margin:0 auto;max-width:1250px;background:#fff;color:#153244;font:16px/1.74 "Microsoft YaHei",sans-serif;padding:2% 4%}
nav{display:flex;flex-wrap:wrap;gap:6px;padding:1em 0;border-top:5px solid #037363}
nav a{padding:3px 10px;text-decoration:none;background:#eaf3f2;color:#055e55;border-radius:4px;font-size:14px}
a{color:#006d69;text-underline-offset:3px}a:hover{color:#ad4127}h1{font-size:1.95em;line-height:1.32}
h2{font-size:1.4em;margin-top:2em;border-bottom:1px solid #bdcecf}img{max-width:100%}
table{display:block;overflow:auto;font-size:14px;border-collapse:collapse;line-height:1.55;font-variant-numeric:tabular-nums}
th,td{padding:7px 9px;vertical-align:top;border-bottom:1px solid #d5e1e5}th{background:#113c51;color:white;white-space:nowrap}
tr:nth-child(even){background:#f2f7f8}pre{background:#f2f5f7;padding:14px;overflow:auto;line-height:1.5}
p,li,td{overflow-wrap:anywhere}code{font-size:.9em}li{margin-bottom:.6em}section{margin:2em 0;padding:1em 1.5em;background:#eff6f5}
@media print{nav{display:none}table{font-size:8pt}body{font-size:10pt;padding:0}pre{white-space:pre-wrap}}
"""


def files():
    tracked = (
        subprocess.check_output(["git", "ls-files", "-z", "model_training"], cwd=ROOT)
        .decode()
        .split("\0")
    )
    paths = {
        p
        for p in tracked
        if p.startswith(
            tuple(
                MODEL + f + "/"
                for f in ("experiments", "figures", "notebooks", "results", "scripts", "tests")
            )
        )
        and Path(p).suffix in {".md", ".ipynb", ".png", ".json", ".tsv", ".py", ".mjs"}
    }
    paths.update(
        MODEL + f
        for f in (
            "README.md",
            "requirements-inputs.txt",
            "requirements-training.txt",
            "taskbook_split.py",
            "lei_dian_contract.py",
            "csv_v2_sha256.json",
        )
    )
    paths.update(
        MODEL + "results/" + f
        for f in "model_card.md line_hits.json line_hits.md delivery_check.json frozen_curves.png defense.html delivery.md loss_extension.json loss_extension.md".split()
    )
    paths.update(
        MODEL + "scripts/" + f + ".py"
        for f in "line_hits model_delivery repeat_frozen loss_extension export_history daily_brief package_course".split()
    )
    paths.update(
        "requirements.txt model_training/tests/test_model_delivery.py results/line_brief.html".split()
    )
    result = {}
    for p in sorted(paths):
        f = ROOT / p
        if (
            f.is_symlink()
            or not f.resolve().is_relative_to(ROOT)
            or any(
                x in p
                for x in (
                    "local_outputs",
                    "forecast_exports",
                    "forecast_history",
                    "02_原始数据",
                    ".frame.json",
                    ".sidecar.json",
                    ".verification.json",
                )
            )
        ):
            raise ValueError("不应打包的文件 " + p)
        raw = f.read_bytes()
        if p.endswith(".ipynb"):
            doc = json.loads(raw)
            for cell in doc["cells"]:
                if cell["cell_type"] == "code":
                    cell.update(outputs=[], execution_count=None)
            raw = json.dumps(doc, ensure_ascii=False).encode()
        result[p] = raw
    # Keep the course attachment in the source project, outside this report bundle.
    path = "model_training/experiments/precision_followup/README.md"
    report = result[path].decode("utf8")
    result[path] = re.sub(
        r"\[([^\]]+)\]\(../../../01_任务书/01_学生实训任务书\.md\)",
        r"\1（原项目附件，见[对照清单](../../results/delivery.md)）",
        report,
    ).encode()
    return result


def page(title, body, folder):
    nav = "".join(
        f'<a href="{posixpath.relpath(p, folder)}{".html" if p.endswith(".md") else ""}">{v}</a>'
        for p, v in PAGES.items()
    )
    return (
        f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>{STYLE}</style><body><nav>{nav}</nav>{body}</body></html>'
    ).encode()


def build():
    data = files()
    parser = MarkdownIt("commonmark", {"html": False}).enable("table")
    for p, raw in list(data.items()):
        if not p.endswith(".md"):
            continue
        folder = posixpath.dirname(p)

        def links(m, folder=folder):
            path = unquote(m[2])
            if "://" in path or path.startswith("#"):
                return m[0]
            name = posixpath.normpath(posixpath.join(folder, path.split("#")[0]))
            if name in data:
                return m[1] + '"' + m[2] + (".html" if name.endswith(".md") else "") + '"'
            if any(k.startswith(name + "/") for k in data):
                return m[0]
            raise ValueError(f"离线引用缺失 {name}")

        body = re.sub(r'(href=|src=)"([^"]+)"', links, parser.render(raw.decode("utf-8-sig")))
        data[p + ".html"] = page(PAGES.get(p, p), body, folder)
    data["index.html"] = page(
        "雷电风险预测与线路巡检",
        """<h1>雷电风险预测与线路巡检</h1>
    <p>某地区电网 10 kV 线路脱敏样本（2026）　/　课程离线汇报</p>
    <section><h2>阅读顺序</h2><p>先看「离线答辩」的训练和同窗比较，再用「巡检简报」讲解线路风险。核查数值时，从「任务清单」进入原始汇总表和复现命令。</p>
    <p>模型与告警仅供教学。官方原包校验、集群及页面联调未在此验收。</p></section>
    <p>本包提供报告、图件、汇总指标和相关代码，完整运行需要原项目及授权本地数据。未包含原始表、权重、逐格预测和逐点实况。SHA256SUMS.txt 仅核对本包文件。</p>""",
        ".",
    )
    data["SHA256SUMS.txt"] = "".join(
        hashlib.sha256(v).hexdigest() + "  " + p + "\n" for p, v in sorted(data.items())
    ).encode()
    dst = DEST / "model_evidence.zip"
    folder = DEST / "model_evidence"
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, raw in data.items():
            f = folder / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(raw)
            archive.writestr(name, raw)
    with zipfile.ZipFile(dst) as z:
        if z.testzip() or len(z.namelist()) != len(data):
            raise ValueError("离线包校验失败")
        for line in z.read("SHA256SUMS.txt").decode().splitlines():
            expected, name = line.split("  ", 1)
            if hashlib.sha256(z.read(name)).hexdigest() != expected:
                raise ValueError("离线包摘要不符 " + name)
    print("已校验", len(data), "份文件，字节数", dst.stat().st_size)


if __name__ == "__main__":
    build()
