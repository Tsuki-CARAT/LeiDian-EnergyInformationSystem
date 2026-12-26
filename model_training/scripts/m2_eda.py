"""Reconstruct temporal scales, label prevalence and weather coverage for §2.3."""

import importlib

import numpy as np
from m2_workloads import compare, sql_grid
from source_checks import CELLS, ROOT, WEATHER, check

FIGURES = ROOT / "figures/eda"
SERIES = (
    ("1h×24 · 首头", "labels_1h_24_packed", 0),
    ("3h×8 · 首头", "labels_3h_8_packed", 0),
    ("1h&3h · 1 h", "labels_1h_3h_packed", 0),
    ("1h&3h · 3 h", "labels_1h_3h_packed", 1),
    ("3h×8 · 第 5 头", "labels_3h_8_packed", 4),
)


def resolutions(db, reference):
    rows = []
    for minutes in (5, 15, 30):
        n, peak = sql_grid(db, minutes=minutes)
        if minutes == 5:
            compare(
                (n.reshape(2880, 3, CELLS).sum(1), peak.reshape(2880, 3, CELLS).max(1)), reference
            )
        elif minutes == 15:
            compare((n, peak), reference)
        else:
            compare(
                (n, peak),
                (
                    reference[0].reshape(1440, 2, CELLS).sum(1),
                    reference[1].reshape(1440, 2, CELLS).max(1),
                ),
            )
        rows.append(
            dict(
                minutes=minutes,
                frames=len(n),
                total=int(n.sum()),
                active=int(np.count_nonzero(n)),
                rate=float(np.count_nonzero(n) / n.size),
            )
        )
        del n, peak
    return rows


def labels(archive):
    timeline = {}
    summary = {}
    for title, key, j in SERIES:
        hit = np.unpackbits(archive[key][j], count=CELLS, axis=-1, bitorder="little").sum(1)
        values = hit / CELLS
        timeline[title] = values
        summary[title] = dict(
            first_cells=int(hit[0]),
            first=float(values[0]),
            mean=float(values.mean()),
            median=float(np.median(values)),
            p95=float(np.quantile(values, 0.95)),
            maximum=float(values.max()),
            peak_origin=int(values.argmax()),
            zero_frames=int((hit == 0).sum()),
        )
    for a, b in [(0, 2), (1, 3)]:
        check(np.array_equal(timeline[SERIES[a][0]], timeline[SERIES[b][0]]), "同窗口标签不一致")
    return timeline, summary


def weather_stats(db):
    columns = ", ".join(f"count({name})" for name in WEATHER)
    rows, *observed = db.execute("SELECT count(*), " + columns + " FROM weather_1h_2km").fetchone()
    total = 720 * CELLS
    return dict(
        total=total,
        rows=rows,
        absent=total - rows,
        missing={k: rows - v for k, v in zip(WEATHER, observed)},
        rates={k: 1 - v / total for k, v in zip(WEATHER, observed)},
        overall=1 - sum(observed) / (len(WEATHER) * total),
    )


def draw(counts, timeline, weather):
    import matplotlib as mpl
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap, PowerNorm
    from matplotlib.ticker import PercentFormatter

    FIGURES.mkdir(exist_ok=True, parents=True)
    ink, teal, amber, blue = "#122c43", "#007f76", "#c95029", "#305ba6"

    def chart(title, subtitle, height=4.5):
        fig, ax = plt.subplots(figsize=(10, height))
        fig.subplots_adjust(top=1 - 1.12 / height, left=0.105, right=0.945, bottom=0.7 / height)
        fig.text(0.065, 1 - 0.42 / height, title, size=17, color=ink, weight="bold")
        fig.text(0.065, 1 - 0.76 / height, subtitle, size=10, color="#456279")
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dfe9ed", lw=0.8)
        return fig, ax

    def finish(fig, name):
        fig.savefig(FIGURES / name, dpi=160, facecolor="white")
        plt.close(fig)

    def time_axis(ax, length):
        ax.set(xlim=(1, length / 96 + 1), xlabel="2026 年 6 月（日）", ylim=(0, None))
        ax.set_xticks([1, 5, 10, 15, 20, 25, min(30, int(length / 96))])

    with mpl.rc_context(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["Microsoft YaHei", "Noto Sans CJK SC", "SimHei", "DejaVu Sans"],
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.edgecolor": "#abc0cb",
            "axes.labelcolor": ink,
            "xtick.color": ink,
            "ytick.color": ink,
            "font.size": 10,
        }
    ):
        total = counts.sum(axis=1)
        x = 1 + np.arange(len(total)) / 96
        fig, ax = chart(
            "全域落雷次数随时间变化",
            f"每 15 分钟累计一次，含同刻多次回击。全月入格 {total.sum():,} 次，单帧最高 {total.max():,} 次。",
        )
        ax.fill_between(x, total, color=teal, alpha=0.2)
        ax.plot(x, total, color=teal, lw=0.95)
        time_axis(ax, len(total))
        ax.set_ylabel("次数 / 15 min")
        finish(fig, "timeline.png")

        fig, ax = chart(
            "全月落雷格点分布",
            "西南角为原点，行号向北增大，列号向东增大。格宽 2 km，颜色采用平方根映射。",
            6.4,
        )
        ax.grid(False)
        cmap = LinearSegmentedColormap.from_list("strikes", ["#f5f8f7", "#74c6ba", "#007970", ink])
        image = ax.imshow(
            counts.sum(axis=0).reshape(65, 71),
            origin="lower",
            interpolation="nearest",
            cmap=cmap,
            norm=PowerNorm(0.5, vmin=0),
        )
        ax.set(xlabel="列号（向东）", ylabel="行号（向北）")
        fig.colorbar(image, ax=ax, label="落雷次数 / 格", pad=0.035, fraction=0.09)
        finish(fig, "spatial.png")

        fig, ax = chart(
            "预测窗口内有雷格点占比",
            "按 2,784 个候选起报逐帧统计。双头与两条逐段产品的首头窗口相同，曲线合并展示。",
            5,
        )
        for i, name, color in (
            (4, "未来 12–15 h", amber),
            (1, "未来 0–3 h", blue),
            (0, "未来 0–1 h", teal),
        ):
            series = timeline[SERIES[i][0]]
            ax.plot(x[: len(series)], series, color=color, lw=1, label=name)
        time_axis(ax, len(series))
        ax.set_ylim(0, 0.5)
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        ax.set_ylabel("正样本率")
        ax.legend(ncols=3, loc="upper right", frameon=False)
        finish(fig, "labels.png")

        fig, ax = chart(
            "气象缺测主要来自格点覆盖范围",
            f"每个要素以 720 小时 × 4,615 格为分母。五要素总缺测率 {weather['overall']:.3%}。",
        )
        absent = weather["absent"] / weather["total"]
        rates = np.array(list(weather["rates"].values()))
        names = ["降水", "气温", "相对湿度", "气压", "风速"]
        ax.bar(names, [absent] * 5, width=0.56, color=blue, label="缺整行")
        ax.bar(names, rates - absent, bottom=absent, width=0.56, color=amber, label="行内缺值")
        for i, value in enumerate(rates):
            ax.text(i, value + 0.025, f"{value:.3%}", color=ink, ha="center")
        ax.set_ylim(0, 0.86)
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        ax.legend(ncols=2, frameon=False, loc="upper right")
        finish(fig, "weather.png")


def analyze(db, archive, ref):
    importlib.import_module("01_data_check").verify_labels(archive, ref[0].reshape(-1, 65, 71))
    timeline, summary = labels(archive)
    weather = weather_stats(db)
    scale = resolutions(db, ref)
    draw(ref[0], timeline, weather)
    return dict(
        resolutions=scale,
        labels=summary,
        weather=weather,
        most_strokes=int(ref[0].sum(1).max()),
        busiest_frame=int(ref[0].sum(1).argmax()),
    )
