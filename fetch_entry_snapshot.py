#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取「反弹入场信号」行情快照 → data/rebound_entry_snapshot.json。

2026-12-07 老大裁决：原「反弹离场信号」连续触发后已无新增信息量，改为「反弹入场信号」。
本脚本由 fetch_exit_snapshot.py 改造而来（判据侧同步改造为 rebound_entry_signal.py）。

指数：腾讯 qt.gtimg.cn（实时）+ web.ifzq.gtimg.cn kline/kline（日线 150 根）。
  · 日线拉长到 150 根：入场判据需 MA60/MA120（反转组 96%/87% vs 失败组 59%/47%）。
行业：腾讯 qt.gtimg.cn 申万一级 pt 板块（实时，与用户给定的 6836/1829/3791 同口径）。
所有数字来自真实接口、带时间戳；判据在 rebound_entry_signal.compute() 单一实现。
盘中运行仅用于实时点评，不写 K 线。
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))


def is_intraday(now=None):
    """盘中判定（与 kline_cutoff 纪律一致：09:30~15:05 当日 K 未定稿）。
    收盘后（含周末）返回 False → 快照纳入当日收盘、不再标注未收盘。"""
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return (9 * 60 + 30) <= hm <= (15 * 60 + 5)


# 当日 K 线可用截止日：盘中=昨收（排除当日半成品）；收盘后=当日
_NOW = datetime.now()
_INTRADAY = is_intraday(_NOW)
_CUTOFF = (_NOW - timedelta(days=1)).strftime("%Y-%m-%d") if _INTRADAY else _NOW.strftime("%Y-%m-%d")
_CUTOFF_COMPACT = _CUTOFF.replace("-", "")
OUT = os.path.join(BASE, "data", "rebound_entry_snapshot.json")

IDX = {
    "sh000001": {"name": "上证指数", "H": 3990.30, "L": 3476.88, "Ldate": "2026-11-26"},
    "sz399006": {"name": "创业板指", "H": 3747.53, "L": 2189.82, "Ldate": "2026-11-26"},
    "sh000688": {"name": "科创50", "H": 1798.78, "L": 1151.28, "Ldate": "2026-11-03"},
    "sh000300": {"name": "沪深300", "H": 4744.01, "L": 3900.55, "Ldate": "2026-11-26"},
}
# 申万一级行业（腾讯 pt 板块），与老大给定的压力位同口径
SECTOR = {
    "pt01801080": {"name": "电子", "map_to": "电子"},
    "pt01801770": {"name": "通信", "map_to": "通信"},
    "pt01801890": {"name": "机械设备", "map_to": "机械"},
}


def _prev_bday(ds):
    """ds=YYYY-MM-DD → 前一交易日（仅跳周末；节假日由行情接口前收字段兜底）。"""
    d = datetime.strptime(ds, "%Y-%m-%d") - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.strftime("%Y-%m-%d")


# R4d「防御板块补涨」的量化口径（申万一级，腾讯行业榜实时涨跌）：
#   防御组均值 > 领涨成长组均值 且 防御组上涨家数 ≥ 半数 → 补涨成立。
# 2026-12-03 前该标志在脚本里写死 True（依据 12-01 报告 W4），属陈旧事实
# 冒充当日实时数据，已从根上改为数据驱动；接口不可达 fail-closed=False。
DEFENSIVE = ["食品饮料", "医药生物", "公用事业", "银行", "家用电器",
             "交通运输", "农林牧渔", "美容护理", "纺织服饰", "商贸零售"]
GROWTH = ["电子", "通信", "计算机", "机械设备", "电力设备", "国防军工", "传媒"]


def curl(url, gbk=False):
    cmd = ["curl", "-sS", "-m", "15", "-A", "Mozilla/5.0", url]
    if gbk:
        cmd += ["--compressed"]
    try:
        r = subprocess.run(cmd, capture_output=True)
        s = r.stdout.decode("gbk" if gbk else "utf-8", "replace")
        return s
    except Exception:
        return ""


def fetch_defensive_breadth():
    """申万一级行业实时涨跌 → 防御补涨标志（R4d 的唯一数据来源）。"""
    u = ("https://proxy.finance.qq.com/cgi/cgi-bin/rank/pt/getRank"
         "?board_type=hy&sort_type=price&direct=down&offset=0&count=40")
    s = curl(u)
    try:
        rows = json.loads(s)["data"]["rank_list"]
        m = {x["name"]: float(x["zdf"]) for x in rows}
    except Exception:
        return None
    d = [m[k] for k in DEFENSIVE if k in m]
    g = [m[k] for k in GROWTH if k in m]
    if len(d) < 5 or len(g) < 5:
        return None
    dm, gm = sum(d) / len(d), sum(g) / len(g)
    up = sum(1 for v in d if v > 0)
    return {
        "flag": bool(dm > gm and up >= len(d) / 2),
        "defensive_mean": round(dm, 3), "growth_mean": round(gm, 3),
        "defensive_up": up, "defensive_n": len(d), "growth_n": len(g),
        "source": "腾讯 proxy.finance.qq.com 申万一级行业榜（当日涨跌）",
        "count": len(rows),
    }


def fetch_idx_rt():
    out = {}
    s = curl("https://qt.gtimg.cn/q=" + ",".join(IDX.keys()), gbk=True)
    for line in s.split(";"):
        if "=" not in line or "none_match" in line:
            continue
        code = line.split("=")[0].replace("v_", "").strip()
        if code not in IDX:
            continue
        f = line.split('"')[1].split("~")
        if len(f) < 40:
            continue
        out[code] = {
            "name": f[1], "price": float(f[3]), "prev": float(f[4]),
            "high": float(f[33]), "low": float(f[34]), "chg_pct": float(f[32]),
            "amount_yi": float(f[37]) / 1e4 if f[37] else 0.0,
            "quote_time": f[30],
        }
    return out


def fetch_idx_daily(code, n=150):
    """日线。n≥150 才能算 MA120 —— 2026-12-07 入场信号改造：
    反转组 vs 失败组的区分特征是「见顶日是否站上 MA60/MA120」（96% vs 59% / 87% vs 47%），
    原 45 根不足以支撑 MA120，故拉长到 150 根。"""
    s = curl(f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={code},day,,,{n}")
    try:
        return json.loads(s)["data"][code]["day"]
    except Exception:
        return []


def fetch_sector_rt():
    """腾讯申万一级行业实时（GBK）；qt 时间字段为收盘定稿时点（15:00 后）。"""
    s = curl("https://qt.gtimg.cn/q=" + ",".join(SECTOR), gbk=True)
    out = {}
    for line in s.split(";"):
        if "=" not in line or "none_match" in line:
            continue
        code = line.split("=")[0].replace("v_", "").strip()
        if code not in SECTOR:
            continue
        f = line.split('"')[1].split("~")
        if len(f) < 35:
            continue
        try:
            out[code] = {
                "name": f[1], "price": float(f[3]), "prev": float(f[4]),
                "high": float(f[33]), "low": float(f[34]),
                "chg_pct": float(f[32]), "quote_time": f[30],
            }
        except (ValueError, IndexError):
            continue
    return out


def main():
    snap = {
        "asof": _NOW.strftime("%Y-%m-%d %H:%M:%S"),
        "intraday": _INTRADAY,
        "kline_cutoff": _CUTOFF,
        "source": "腾讯 qt.gtimg.cn（指数/申万一级行业）+ web.ifzq.gtimg.cn（指数日线 150 根）",
        "sector_source": "腾讯 qt.gtimg.cn 申万一级 pt 板块（与压力位同口径）",
        "signal_type": "rebound_entry",
        "sw_point_unverifiable": False,
        "indices": {}, "sectors": {},
    }
    _br = fetch_defensive_breadth()
    if _br:
        snap["defensive_breadth"] = _br
    else:
        # 行业榜不可达 → fail-closed=False，严禁沿用写死 True 制造假信号
        snap["defensive_breadth"] = {
            "flag": False, "defensive_mean": None, "growth_mean": None,
            "defensive_up": None, "defensive_n": 0, "growth_n": 0,
            "source": "行业榜不可达 → fail-closed=False", "count": 0,
        }
        print("WARN 防御补涨行业榜不可达 → R4d 标志 fail-closed=False")
    rt = fetch_idx_rt()
    for code, meta in IDX.items():
        if code not in rt:
            print(f"WARN 指数实时缺失 {code}")
            continue
        d = rt[code]
        daily = [r for r in fetch_idx_daily(code) if r[0] <= _CUTOFF]
        L = meta["L"]
        post = [r for r in daily if r[0] >= meta["Ldate"]] or daily[-6:]
        hc = max(post, key=lambda r: float(r[2]))
        hreb = float(hc[2])
        # 量比@高点：创反弹新高日的量 / 前5日均量
        hi = next((i for i, r in enumerate(daily) if abs(float(r[2]) - hreb) < 1e-6), len(daily) - 1)
        v_hi = float(daily[hi][5])
        v_prev5 = sum(float(r[5]) for r in daily[max(0, hi - 5):hi]) / max(1, len(daily[max(0, hi - 5):hi]))
        vr = v_hi / v_prev5 if v_prev5 else None
        # 高点当日涨幅
        day_chg = None
        if hi > 0:
            day_chg = (float(daily[hi][2]) - float(daily[hi - 1][2])) / float(daily[hi - 1][2])
        # MA5/20/60/120：收盘后日线已含当日 → 直接用日线；盘中日线止于昨收 → 追加实时价。
        # 严禁无条件追加，否则收盘后当日被算两次（MEMORY：盘中污染/重复计入铁律）。
        _daily_has_today = bool(daily) and daily[-1][0] == _CUTOFF and not _INTRADAY
        closes = [float(r[2]) for r in daily]
        if not _daily_has_today:
            closes.append(d["price"])
        ma5 = sum(closes[-5:]) / 5
        ma20 = sum(closes[-20:]) / 20
        # 2026-12-07 入场信号改造：MA60/MA120 是「反弹 vs 反转」的决定性特征
        #   （反转组站上 MA60 占 96%，失败组仅 59%），日线已拉长到 150 根以支撑 MA120。
        ma60 = sum(closes[-60:]) / 60 if len(closes) >= 60 else None
        ma120 = sum(closes[-120:]) / 120 if len(closes) >= 120 else None
        px_vs_ma5 = (d["price"] - ma5) / ma5
        # 当日量比（E4b 价升量缩判据）：最新一根量 / 前 5 日均量
        vr_now = None
        try:
            _v_last = float(daily[-1][5]) if _daily_has_today else float(d["amount_yi"])
            if _daily_has_today:
                _prev5 = [float(r[5]) for r in daily[-6:-1]]
                if _prev5:
                    _m = sum(_prev5) / len(_prev5)
                    vr_now = _v_last / _m if _m else None
        except Exception:
            vr_now = None
        d.update({
            "reb_high_close": hreb, "reb_high_date": hc[0],
            "vol_ratio_at_high": round(vr, 3) if vr else None,
            "day_chg_at_high": round(day_chg, 4) if day_chg is not None else None,
            "ma5": round(ma5, 2), "ma20": round(ma20, 2),
            "ma60": round(ma60, 2) if ma60 else None,
            "ma120": round(ma120, 2) if ma120 else None,
            "vol_ratio": round(vr_now, 3) if vr_now else None,
            "px_vs_ma5_pct": round(px_vs_ma5 * 100, 2),
            "below_ma5": px_vs_ma5 < 0,
            "reb_days": len(post) + (0 if _daily_has_today else 1),
            "defensive_breadth_up": bool(snap["defensive_breadth"]["flag"]),
        })
        snap["indices"][code] = d

    srt = fetch_sector_rt()
    # 数据源时间戳必须落在口径日；盘中/隔日残留一律不冒充当日收盘（MEMORY：禁陈旧伪装）。
    _sector_ok = bool(srt) and all(
        str(v.get("quote_time", ""))[:8] == _CUTOFF_COMPACT for v in srt.values())
    if srt and not _sector_ok:
        print("WARN 行业行情时间戳不等于口径日 → 不采信，沿用上版并标 stale")
    # 反弹高点是「起涨以来最高收盘」，不能退化成「前一交易日收盘」：
    # 12-01 前收恰好=11-30 高点故无误；12-02 前收已是 12-01，若仍取前收会把
    # 高点从 6852.65 降到 6693.90，回撤算成负数（伪信号）。
    # pt 板块 kline 只返回当日一根 → 从上版同口径快照继承历史高点，收盘后才允许刷新。
    prev_sec = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                prev_sec = (json.load(f).get("sectors") or {})
        except Exception:
            prev_sec = {}
    for code, meta in SECTOR.items():
        if code not in srt:
            print(f"WARN 行业实时缺失 {code}")
            continue
        d = srt[code]
        old = prev_sec.get(code) or {}
        cands = [(float(d.get("prev") or d["price"]), _prev_bday(_CUTOFF)),
                 (float(old.get("reb_high_close") or 0), old.get("reb_high_date") or "")]
        if not _INTRADAY:
            cands.append((d["price"], _CUTOFF))  # 收盘定稿后才可刷新高点
        hreb, hdate = max(cands, key=lambda t: t[0])
        d["reb_high_close"] = round(hreb, 2)
        d["reb_high_date"] = hdate
        d["reb_high_basis"] = "起涨以来最高收盘（同口径旧快照继承 + 当日收盘刷新）"
        snap["sectors"][code] = d

    # 行业源整体不可达时：保留上一版快照并显式打 stale 标记（带原时间戳），
    # 绝不把盘中旧值伪装成收盘值；判据/页面须透传该标记如实披露（MEMORY：全失败禁假成功）。
    snap["sectors_stale"] = False
    snap["sectors_asof"] = None
    if not _sector_ok and os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                prev = json.load(f)
            if prev.get("sectors"):
                snap["sectors"] = prev["sectors"]
                snap["sectors_stale"] = True
                # 时间戳必须链回行业数据真实来源（data asof），不能用落盘时间冒充，
                # 否则页面会把盘中旧值误报为新数据（MEMORY：禁陈旧数据伪装）。
                snap["sectors_asof"] = prev.get("sectors_asof") or prev.get("asof")
                print("WARN 行业源不可达→沿用上版快照并标记 stale（未刷新，非收盘值）")
        except Exception as e:
            print(f"WARN 读取上版行业快照失败 {e}")

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    print(f"OK 快照已落盘 {OUT}")
    print(f"asof={snap['asof']} 指数{len(snap['indices'])}只 行业{len(snap['sectors'])}个")


if __name__ == "__main__":
    main()
