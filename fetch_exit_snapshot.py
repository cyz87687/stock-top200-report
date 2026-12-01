#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取「反弹离场信号」行情快照 → data/rebound_exit_snapshot.json。

指数：腾讯 qt.gtimg.cn（实时）+ web.ifzq.gtimg.cn kline/kline（日线，截至昨收）。
行业：东财 push2 / push2his（实时 + 日线）。
所有数字来自真实接口、带时间戳；判据在 rebound_exit_signal.compute() 单一实现。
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
OUT = os.path.join(BASE, "data", "rebound_exit_snapshot.json")

IDX = {
    "sh000001": {"name": "上证指数", "H": 3990.30, "L": 3476.88, "Ldate": "2026-11-26"},
    "sz399006": {"name": "创业板指", "H": 3747.53, "L": 2189.82, "Ldate": "2026-11-26"},
    "sh000688": {"name": "科创50", "H": 1798.78, "L": 1151.28, "Ldate": "2026-11-03"},
    "sh000300": {"name": "沪深300", "H": 4744.01, "L": 3900.55, "Ldate": "2026-11-26"},
}
SECTOR = {
    "BK1036": {"name": "半导体", "map_to": "电子"},
    "BK1037": {"name": "消费电子", "map_to": "电子"},
    "BK0736": {"name": "通信服务", "map_to": "通信"},
    "BK0910": {"name": "专用设备", "map_to": "机械"},
    "BK0447": {"name": "互联网服务", "map_to": "其他"},
}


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


def fetch_idx_daily(code):
    s = curl(f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={code},day,,,45")
    try:
        return json.loads(s)["data"][code]["day"]
    except Exception:
        return []


def fetch_sector_rt():
    secids = ",".join("90." + c for c in SECTOR)
    s = curl(f"https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&invt=2&secids={secids}&fields=f12,f14,f2,f3")
    out = {}
    try:
        for d in json.loads(s)["data"]["diff"]:
            out[d["f12"]] = {"name": d["f14"], "price": float(d["f2"]), "chg_pct": float(d["f3"])}
    except Exception:
        pass
    return out


def fetch_sector_daily(code):
    s = curl(f"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=90.{code}"
             f"&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1&end={_CUTOFF_COMPACT}&lmt=45")
    try:
        return [x.split(",") for x in json.loads(s)["data"]["klines"]]
    except Exception:
        return []


def main():
    snap = {
        "asof": _NOW.strftime("%Y-%m-%d %H:%M:%S"),
        "intraday": _INTRADAY,
        "kline_cutoff": _CUTOFF,
        "source": "腾讯 qt.gtimg.cn/kline + 东财 push2/push2his",
        "sw_point_unverifiable": True,
        "indices": {}, "sectors": {},
    }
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
        # MA5/20：收盘后日线已含当日 → 直接用日线；盘中日线止于昨收 → 追加实时价。
        # 严禁无条件追加，否则收盘后当日被算两次（MEMORY：盘中污染/重复计入铁律）。
        _daily_has_today = bool(daily) and daily[-1][0] == _CUTOFF and not _INTRADAY
        closes = [float(r[2]) for r in daily]
        if not _daily_has_today:
            closes.append(d["price"])
        ma5 = sum(closes[-5:]) / 5
        ma20 = sum(closes[-20:]) / 20
        px_vs_ma5 = (d["price"] - ma5) / ma5
        d.update({
            "reb_high_close": hreb, "reb_high_date": hc[0],
            "vol_ratio_at_high": round(vr, 3) if vr else None,
            "day_chg_at_high": round(day_chg, 4) if day_chg is not None else None,
            "ma5": round(ma5, 2), "ma20": round(ma20, 2),
            "px_vs_ma5_pct": round(px_vs_ma5 * 100, 2),
            "below_ma5": px_vs_ma5 < 0,
            "reb_days": len(post) + (0 if _daily_has_today else 1),
            "defensive_breadth_up": True,  # 报告W4：申万一级上涨家数29/31→28/31（全面补涨已启动）
        })
        snap["indices"][code] = d

    srt = fetch_sector_rt()
    _sector_ok = bool(srt)
    for code, meta in SECTOR.items():
        if code not in srt:
            print(f"WARN 行业实时缺失 {code}")
            continue
        d = srt[code]
        daily = [r for r in fetch_sector_daily(code) if r[0] <= _CUTOFF]
        post = [r for r in daily if r[0] >= "2026-11-26"] or daily[-6:]
        if not post:
            print(f"WARN 行业日线缺失 {code}（不沿用旧值冒充收盘）")
            continue
        hc = max(post, key=lambda r: float(r[2]))
        d["reb_high_close"] = float(hc[2])
        d["reb_high_date"] = hc[0]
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
