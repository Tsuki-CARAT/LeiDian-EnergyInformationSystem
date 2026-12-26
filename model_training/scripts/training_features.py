"""Causal features for the 15-minute grid. t denotes the first target frame."""
import numpy as np
from scipy.ndimage import convolve

from source_checks import WEATHER, GRID, check, dump
from build_lightning_products import LABEL_START_COUNT, START
from taskbook_split import HISTORY, training_ranges, split_summary

WINDOWS = (1, 4, 12, 24)
UNITS = ("mm/h", "°C", "%", "hPa", "m/s")
DY, DX = np.ogrid[-5:6, -5:6]
DISK = (DX**2 + DY**2 <= 25).astype(np.float32)
KERNELS = (np.ones((3, 3)), np.ones((5, 5)), DISK)


def columns():
    rows = [(f"count_{minutes}m", "次", "L", f"[t-{n},t)")
            for n, minutes in zip(WINDOWS, (15, 60, 180, 360))]
    rows.extend([
        ("max_abs_ka", "kA", "max_abs_current_ka", "[t-1,t)"),
        ("box3", "次", "L 3×3", "[t-4,t)"),
        ("box5", "次", "L 5×5", "[t-4,t)"),
        ("disk10km", "次", "L 欧氏距离≤5格", "[t-4,t)"),
        ("active_share", "比例", "L>0 格数/4615", "[t-1,t)"),
    ])
    rows.extend((name, unit, "weather_1h_2km", "上一个完整小时")
                for name, unit in zip(WEATHER, UNITS))
    rows.extend((name + "_missing", "0/1", name, "上一个完整小时，缺测为1") for name in WEATHER)
    rows.extend([
        ("land_proxy", "0/1", "首小时气象任一要素有值", "首小时结束后固定"),
        ("row_norm", "比例", "row/64 向北", "静态"),
        ("col_norm", "比例", "col/70 向东", "静态"),
        ("center_km", "km", "2×格点至(32,35)的欧氏距离", "静态"),
        ("day_sin", "1", "sin(2π×日内帧/96)", "起报日历"),
        ("day_cos", "1", "cos(2π×日内帧/96)", "起报日历"),
    ])
    return [dict(index=i, name=n, unit=u, source=s, window=w,
                 missing_flag=n + "_missing" if n in WEATHER else None)
            for i, (n, u, s, w) in enumerate(rows)]


def make_masks(size=LABEL_START_COUNT):
    result = {}
    for name, (start, end) in training_ranges().items():
        mask = np.zeros(size, dtype=bool)
        mask[start:end] = True
        result[name] = mask
    return result


def validate_origins(indices, latest, split):
    expected = np.flatnonzero(make_masks()[split])
    check(np.array_equal(indices, expected), f"{split} 索引随机、缺失或跨段")
    check(latest.shape == expected.shape and (latest < indices).all(),
          "检测到起报时刻或之后的观测")


def position():
    row, col = np.indices(GRID, dtype=np.float32)
    return row / 64, col / 70, 2 * np.hypot(row - 32, col - 35)


def weather_fit(weather):
    # Only the warm-up period in train is allowed, even for the first valid t.
    sample = weather[:HISTORY // 4]
    check(np.isfinite(sample).any(axis=(0, 1, 2)).all(), "训练预热期存在完全缺失的气象要素")
    return np.nanmean(sample, axis=(0, 1, 2), dtype=np.float64).astype(np.float32)


def frame(t, counts, current, weather, fill, coords):
    check(HISTORY <= t < LABEL_START_COUNT, "起报时间越界或历史不足")
    totals = [counts[t-n:t].sum(axis=0, dtype=np.float32) for n in WINDOWS]
    local = [convolve(totals[1], k, mode="constant", cval=0) for k in KERNELS]
    hour = t // 4 - 1
    raw = weather[hour]
    missing = np.isnan(raw)
    values = np.where(missing, fill, raw)
    land = np.isfinite(weather[0]).any(axis=-1)
    angle = (t % 96) * 2 * np.pi / 96
    channels = [*totals, current[t-1], *local, np.mean(totals[0] > 0),
                *np.moveaxis(values, -1, 0), *np.moveaxis(missing, -1, 0),
                land, *coords, np.sin(angle), np.cos(angle)]
    return np.stack(np.broadcast_arrays(*channels), axis=-1, dtype=np.float32)


def generate(out, counts, current, weather):
    meta = columns()
    coords = position()
    means = weather_fit(weather)
    shape = (LABEL_START_COUNT, *GRID, len(meta))
    tensor = np.lib.format.open_memmap(out / "features.npy", "w+", np.float32, shape)
    tensor[:HISTORY] = 0  # alignment padding, never a valid origin
    for t in range(HISTORY, LABEL_START_COUNT):
        x = frame(t, counts, current, weather, means, coords)
        check(np.isfinite(x).all(), f"特征帧 {t} 有非有限值")
        tensor[t] = x
    tensor.flush()
    check(np.array_equal(tensor[HISTORY:, :, :, 0], counts[HISTORY-1:LABEL_START_COUNT-1]),
          "上一帧落雷次数或格点方向不一致")
    check(np.array_equal(tensor[HISTORY, :, :, 20:22], np.stack(coords[:2], axis=-1)),
          "归一化行列方向不一致")
    masks = make_masks()
    origins = np.arange(LABEL_START_COUNT)
    times = np.datetime64(START, "m") + origins * np.timedelta64(15, "m")
    valid = np.logical_or.reduce(list(masks.values()))
    np.savez(out / "origins.npz", frame=origins, time=times, valid=valid,
             last_lightning=np.where(valid, origins-1, -1),
             weather_hour=np.where(valid, origins//4-1, -1), **masks)
    probes = []
    for name, mask in masks.items():
        idx = np.flatnonzero(mask)
        validate_origins(idx, np.maximum(idx-1, (idx//4)*4-1), name)
        for t in (int(idx[0]), int(idx[-1])):
            # Truncate all future inputs. No past feature may change.
            past = weather[:t//4]
            replay = frame(t, counts[:t], current[:t], past, weather_fit(past), coords)
            check(np.array_equal(replay, tensor[t]), f"帧 {t} 依赖未来观测")
            probes.append(t)
    config = dict(shape=shape, dtype="float32", columns=meta, history=HISTORY,
                  time="Asia/Shanghai 虚拟本地时间，按帧号对齐", spatial="西南原点，邻域含中心，越界补零",
                  fill_train_frames=[0, HISTORY], fill_means=dict(zip(WEATHER, means.tolist())),
                  standardize="保留原单位，训练器仅用 train 有效起报拟合",
                  ranges=training_ranges(), split_reference=split_summary(), prefix_replay=probes)
    dump(out / "feature_config.json", config)
    return config
