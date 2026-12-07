#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""反弹入场信号 —— 唯一判据实现（数据驱动，无幻觉）。

背景（2026-12-07 老大裁决）：
  原「反弹离场信号」四类规则（R1~R4）在 12-04 与 12-07 连续触发 D清仓/降仓后，
  已无新增信息量（触发即已触发，不再产生新结论）。老大裁决：改为「反弹入场信号」，
  回答「现在能不能买、怎么买、什么条件下该停手」。

⚠️ 与离场信号的根本差异（不是把 R1~R4 简单取反）：
  离场信号测「浮盈回吐了多少」（从高点往下的距离）；
  入场信号测「赔率与位置是否值得开仓」（从低点往上的空间 + 趋势确认 + 过热度）。
  「反弹幅度小」≠「该买」——反弹 2% 但跌破所有均线是下跌中继；
  「反弹幅度大」≠「不该买」——站上 MA60 的反转组占 96%。
  故必须同时评估【空间】【趋势】【结构】三维，任一否决则不给买入档。

数据依据（均来自「历史反弹回测与反弹结束信号体系_20261201.md」，T1 原始行情自算）：
  · 187 个样本（4 大指数 / 2004 年至今），108 反弹失败 / 79 升级反转
  · 失败组反弹幅度：P25 +6.7% / P50 +8.0% / P75 +11.1% / P90 +17.6%
  · 反转组「见顶日站上 MA60」96%（失败组 59%）、MA120 87%（失败组 47%）
  · 失败组收复率中位 52.7%；73% 越过 38.2% 一档，仅 38% 越过 61.8%
  · 失败组持续中位 13 日、P75 26 日
  · 38.2% 收复位是唯一「事前」可用的提前信号（提前见顶 3 日）

四类入场规则（阈值取自上述分位，属统计事实 + 交易纪律，非模型 alpha）：
  E1 位置分位：自起涨低点反弹幅度所处失败组分位
       <P25 左侧区 / P25~P50 黄金区 / P50~P75 追高区 / ≥P90 透支区
  E2 趋势确认：站上 MA60 / MA120；<b>两者皆破 → 趋势否决</b>
  E3 结构位：已收复 38.2% → 确认；未收复 → 只允许试探
  E4 过热反向：时间超 26 日 / 价升量缩 / 防御补涨破 5 日线，任两项 → 转等待回踩

档位（红涨绿跌仅用于展示色）：
  S 分批建仓 / A 试探建仓 / B 持有不加 / C 等待回踩 / D 回避

数据纪律：
  · 快照来自腾讯 qt.gtimg.cn（指数实时）+ web.ifzq.gtimg.cn（日线 150 根，够算 MA120）
  · 锚点 H/L 固定取自报告 T1（可核验），不用自算窗口——自算会把「前高」取到历史
    大周期高点导致收复率失真（2026-12-07 实测：上证自算前高 4163 源自 6 月，
    与报告 3990.30 不同口径，已弃用自算）。
  · 盘中不写 K 线（kline_cutoff 纪律）；页面须标注盘中/收盘状态。
  · 本模块只输出结构化 dict，页面只消费不重算。
"""
import json
import os

# ---- 分位常量（报告 T1，失败组反弹幅度分布）----
AMP_P25, AMP_P50, AMP_P75, AMP_P90 = 0.067, 0.080, 0.111, 0.176
RECOVER_KEY = 0.382              # 收复率关键档（唯一事前信号）
DAYS_P75 = 26                    # 失败组持续天数 P75
VOL_SHRINK = 1.0                 # 价升量缩判据（量比 < 1）
DD_SECTOR = {"通信": 0.08, "电子": 0.08, "机械": 0.05}
RESISTANCE = {"电子": 6836.0, "机械": 1829.0, "指数50位": 3791.0}

# ---- 锚点（报告 T1，固定可核验）----
ANCHOR = {
    "sh000001": {"name": "上证指数", "H": 3990.30, "L": 3476.88, "Ldate": "2026-11-26"},
    "sz399006": {"name": "创业板指", "H": 3747.53, "L": 2189.82, "Ldate": "2026-11-26"},
    "sh000688": {"name": "科创50", "H": 1798.78, "L": 1151.28, "Ldate": "2026-11-03"},
    "sh000300": {"name": "沪深300", "H": 4744.01, "L": 3900.55, "Ldate": "2026-11-26"},
}
SECTOR_REF = {
    "pt01801080": {"name": "电子", "map_to": "电子"},
    "pt01801770": {"name": "通信", "map_to": "通信"},
    "pt01801890": {"name": "机械设备", "map_to": "机械"},
}

BASE = os.path.dirname(os.path.abspath(__file__))
SNAP_PATH = os.path.join(BASE, "data", "rebound_entry_snapshot.json")

LEVEL_ORDER = ["S分批建仓", "A试探建仓", "B持有不加", "C等待回踩", "D回避"]


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def load_snapshot():
    """读取行情快照。缺失返回 None → 页面降级不渲染（fail-closed）。"""
    if not os.path.exists(SNAP_PATH):
        return None
    try:
        with open(SNAP_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _amp_zone(amp):
    """反弹幅度 → 分位区间（E1）。"""
    if amp < AMP_P25:
        return "左侧区", "空间足但趋势未确认"
    if amp < AMP_P50:
        return "黄金区", "赔率与确认度平衡"
    if amp < AMP_P75:
        return "追高区", "赔率开始下降"
    if amp < AMP_P90:
        return "偏高区", "接近失败组上尾"
    return "透支区", "已达失败组 P90 上尾"


def compute(snap):
    """纯计算：快照 dict → 入场信号 dict。无网络、无副作用、可单测。"""
    if not snap:
        return None
    out = {
        "asof": snap.get("asof"), "intraday": bool(snap.get("intraday", True)),
        "indices": [], "sectors": [],
        "percentiles": {"P25": AMP_P25, "P50": AMP_P50, "P75": AMP_P75, "P90": AMP_P90},
        "recover_key": RECOVER_KEY, "days_p75": DAYS_P75,
        "thresholds": {"行业回撤警戒": DD_SECTOR, "压力位": RESISTANCE},
    }
    idx_live = snap.get("indices", {}) or {}

    for code, an in ANCHOR.items():
        lv = idx_live.get(code)
        if not lv or not _is_num(lv.get("price")):
            continue
        px = float(lv["price"])
        H, L = float(an["H"]), float(an["L"])
        if L <= 0 or H <= L:
            continue
        amp = px / L - 1.0                      # 自低点反弹幅度
        recover = (px - L) / (H - L)            # 收复率
        zone, zone_note = _amp_zone(amp)

        ma60 = lv.get("ma60")
        ma120 = lv.get("ma120")
        above60 = bool(_is_num(ma60) and px >= float(ma60))
        above120 = bool(_is_num(ma120) and px >= float(ma120))
        trend_veto = (not above60) and (not above120)
        trend_score = int(above60) + int(above120)

        above_382 = recover >= RECOVER_KEY
        nd = int(lv.get("reb_days") or 0)
        vr = lv.get("vol_ratio")
        e4a = nd > DAYS_P75
        e4b = bool(amp >= AMP_P90 and _is_num(vr) and float(vr) < VOL_SHRINK)
        below_ma5 = bool(lv.get("below_ma5"))
        defensive_up = bool((snap.get("defensive_breadth") or {}).get(
            "flag", lv.get("defensive_breadth_up", False)))
        e4c = below_ma5 and defensive_up
        overheat = [x for x, h in [("时间透支", e4a), ("量价背离", e4b),
                                   ("风格转防守", e4c)] if h]

        # ---- 档位判定（唯一实现，顺序即优先级）----
        if trend_veto:
            level, reason = "D回避", "MA60/MA120 双破，趋势未确认，不做左侧接刀"
        elif len(overheat) >= 2:
            level, reason = "C等待回踩", "过热信号 ≥2 项（" + "、".join(overheat) + "），等回踩均线"
        elif amp >= AMP_P90:
            level, reason = "C等待回踩", f"反弹 {amp*100:.1f}% 已达失败组 P90，赔率最差区"
        elif AMP_P25 <= amp < AMP_P50 and above60 and above_382:
            level, reason = "S分批建仓", "空间在黄金区 + 站上 MA60 + 已收复 38.2%，赔率与确认兼顾"
        elif amp < AMP_P25 or (above60 and not above_382):
            level, reason = "A试探建仓", (
                "左侧区（空间足但趋势未确认）" if amp < AMP_P25
                else "站上 MA60 但未收复 38.2%，确认不足")
        elif AMP_P50 <= amp < AMP_P75:
            level, reason = "B持有不加", "追高区，已有仓位持有，新仓不追"
        else:
            level, reason = "A试探建仓", "分位与趋势未形成明确优劣，轻仓试探"

        # 下一档触发条件（给路径，不只给结论）
        ups, downs = [], []
        if not above60 and _is_num(ma60):
            ups.append(f"站上 MA60（{float(ma60):.2f}，需 +{(float(ma60)/px-1)*100:.1f}%）")
        if not above_382:
            _r382 = L + RECOVER_KEY * (H - L)
            ups.append(f"收复 38.2% 位（{_r382:.2f}，需 +{(_r382/px-1)*100:.1f}%）")
        if amp < AMP_P25:
            ups.append(f"反弹幅度站上 P25（{L*(1+AMP_P25):.2f}）")
        if above_382 and level in ("S分批建仓", "A试探建仓"):
            downs.append(f"失守 38.2% 位（{L + RECOVER_KEY*(H-L):.2f}）→ 降为 D回避")
        if above60 and _is_num(ma60):
            downs.append(f"失守 MA60（{float(ma60):.2f}）→ 降为 D回避")
        if nd > DAYS_P75 - 5:
            downs.append(f"反弹超 {DAYS_P75} 日窗口 → 转 C等待回踩")

        # 距「首个升档门槛」还需涨多少：D回避时给出谁最接近可介入，
        #   避免四个指数全 D 时读者无法分辨相对强弱（2026-12-07 实测全部 D 回避）。
        _gates = []
        if not above60 and _is_num(ma60):
            _gates.append((float(ma60) / px - 1) * 100)
        if not above_382:
            _gates.append(((L + RECOVER_KEY * (H - L)) / px - 1) * 100)
        gap_up = round(min([g for g in _gates if g > 0]), 2) if any(g > 0 for g in _gates) else 0.0

        out["indices"].append({
            "code": code, "name": an["name"], "price": px,
            "chg_pct": float(lv.get("chg_pct") or 0),
            "H": H, "L": L, "Ldate": an["Ldate"],
            "reb_high": float(lv.get("reb_high_close") or H),
            "reb_high_date": lv.get("reb_high_date", ""),
            "amp_pct": round(amp * 100, 2),
            "recover_pct": round(recover * 100, 2),
            "amp_p25_price": round(L * (1 + AMP_P25), 2),
            "amp_p50_price": round(L * (1 + AMP_P50), 2),
            "recover_382_price": round(L + RECOVER_KEY * (H - L), 2),
            "zone": zone, "zone_note": zone_note,
            "ma5": lv.get("ma5"), "ma20": lv.get("ma20"),
            "ma60": ma60, "ma120": ma120,
            "above_ma60": above60, "above_ma120": above120,
            "trend_score": trend_score, "trend_veto": trend_veto,
            "above_382": above_382,
            "reb_days": nd, "vol_ratio": vr,
            "e4": {"flags": overheat, "n": len(overheat), "hit": len(overheat) >= 2,
                   "time": e4a, "vol": e4b, "style": e4c},
            "level": level, "reason": reason,
            "next_up": ups, "next_down": downs,
            "gap_up_pct": gap_up,
        })

    # ---- 行业：从「止损核查」改为「可介入方向」----
    sec_live = snap.get("sectors", {}) or {}
    for code, meta in SECTOR_REF.items():
        lv = sec_live.get(code)
        if not lv or not _is_num(lv.get("price")):
            continue
        px = float(lv["price"])
        hreb = float(lv.get("reb_high_close") or px)
        dd = (hreb - px) / hreb if hreb > 0 else 0.0
        lim = DD_SECTOR.get(meta["map_to"], 0.05)
        _hi = lv.get("high")
        hi = float(_hi) if _is_num(_hi) else None
        res = RESISTANCE.get(meta["map_to"])
        touched = bool(hi is not None and res is not None and hi >= res)
        if dd < lim * 0.4:
            slevel, snote = "强势可介入", "回撤浅，板块结构未破坏"
        elif dd < lim:
            slevel, snote = "中性观望", "回撤接近警戒线"
        else:
            slevel, snote = "走弱回避", f"回撤已超 {lim*100:.0f}% 警戒"
        out["sectors"].append({
            "code": code, "name": meta["name"], "map_to": meta["map_to"],
            "price": px, "chg_pct": float(lv.get("chg_pct") or 0),
            "reb_high": hreb, "reb_high_date": lv.get("reb_high_date"),
            "reb_high_basis": lv.get("reb_high_basis"),
            "quote_time": lv.get("quote_time"),
            "dd_pct": round(dd * 100, 2), "limit_pct": round(lim * 100, 1),
            "high": hi, "resistance": res, "touched": touched,
            "level": slevel, "note": snote,
        })

    out["defensive_breadth"] = snap.get("defensive_breadth") or {}
    out["sectors_stale"] = bool(snap.get("sectors_stale", False))
    out["sectors_asof"] = snap.get("sectors_asof")
    out["anchor_note"] = "锚点 H/L 取自报告 T1 表（固定可核验），不用自算窗口"
    return out


def action_for(level, name, intraday=False):
    """可执行动作（单一实现）。盘中/收盘文案随快照状态变化。"""
    tail = "盘中数据未收盘，收盘后复核。" if intraday else "收盘快照已复核。"
    m = {
        "S分批建仓": f"{name}赔率与确认兼顾 → 分批建仓（首笔不超计划仓位 1/3），跌破 38.2% 位止损。",
        "A试探建仓": f"{name}仅部分条件成立 → 轻仓试探（不超 1/4 仓），待站上 MA60 再补。",
        "B持有不加": f"{name}已进追高区 → 已有仓位持有，新仓不追；上移止损至 MA20。",
        "C等待回踩": f"{name}过热或空间透支 → 不新建仓，等回踩 MA20/MA60 且缩量止跌再评估。",
        "D回避": f"{name}趋势未确认（MA60/MA120 双破）→ 不参与，等站上 MA60 再重估。",
    }
    return m.get(level, "数据不足，暂不操作。") + ("" if level == "D回避" else tail)


def render_html(res):
    """渲染 HTML（A股红涨绿跌：涨用红、跌用绿）。页面只消费本函数输出。"""
    if not res:
        return ""
    stamp = res.get("asof") or "—"
    intraday_tip = ("<b style='color:#f59e0b;'>⚠️ 盘中快照（未收盘）</b>："
                    "以下为实时行情，收盘前可能变化；盘中数据不写入 K 线。") \
        if res.get("intraday") else "收盘快照。"

    rows = []
    for x in res["indices"]:
        lc = {"S分批建仓": "#22c55e", "A试探建仓": "#3b82f6",
              "B持有不加": "#94a3b8", "C等待回踩": "#f59e0b",
              "D回避": "#ef4444"}.get(x["level"], "#94a3b8")
        zc = {"左侧区": "#3b82f6", "黄金区": "#22c55e", "追高区": "#f59e0b",
              "偏高区": "#f97316", "透支区": "#ef4444"}.get(x["zone"], "#94a3b8")
        _ma60 = f'{x["ma60"]:.2f}' if _is_num(x["ma60"]) else "—"
        _ma120 = f'{x["ma120"]:.2f}' if _is_num(x["ma120"]) else "—"
        _t60 = "✅" if x["above_ma60"] else "❌"
        _t120 = "✅" if x["above_ma120"] else "❌"
        rows.append(
            f'<tr style="border-bottom:1px solid #1e293b;">'
            f'<td style="padding:7px 8px;text-align:left;"><b style="color:#e2e8f0;">{x["name"]}</b>'
            f'<div style="font-size:9px;color:#64748b;">{x["code"]}</div></td>'
            f'<td style="padding:7px 8px;text-align:right;color:#e2e8f0;">{x["price"]:.2f}'
            f'<div style="font-size:10px;color:{"#f87171" if x["chg_pct"]>=0 else "#4ade80"};">'
            f'{x["chg_pct"]:+.2f}%</div></td>'
            f'<td style="padding:7px 8px;text-align:right;color:{zc};font-weight:700;">'
            f'{x["amp_pct"]:+.2f}%<div style="font-size:9px;color:#64748b;">{x["zone"]}</div></td>'
            f'<td style="padding:7px 8px;text-align:right;color:#cbd5e1;">{x["recover_pct"]:.1f}%'
            f'<div style="font-size:9px;color:#64748b;">线38.2%</div></td>'
            f'<td style="padding:7px 8px;text-align:center;font-size:10px;color:#cbd5e1;">'
            f'{_t60}{_ma60}<br>{_t120}{_ma120}</td>'
            f'<td style="padding:7px 8px;text-align:center;color:#94a3b8;">{x["reb_days"]}日</td>'
            f'<td style="padding:7px 8px;text-align:center;"><span style="display:inline-block;'
            f'padding:2px 8px;border-radius:10px;background:{lc}22;color:{lc};font-weight:800;'
            f'font-size:11px;">{x["level"]}</span></td></tr>')
    idx_table = (
        '<table style="width:100%;border-collapse:collapse;font-size:11px;margin-top:10px;">'
        '<thead><tr style="color:#64748b;border-bottom:1px solid #334155;font-size:10px;">'
        '<th style="text-align:left;padding:5px 8px;">指数</th>'
        '<th style="text-align:right;padding:5px 8px;">现价/涨跌</th>'
        '<th style="text-align:right;padding:5px 8px;">自低点反弹</th>'
        '<th style="text-align:right;padding:5px 8px;">收复率</th>'
        '<th style="text-align:center;padding:5px 8px;">MA60 / MA120</th>'
        '<th style="text-align:center;padding:5px 8px;">起涨天数</th>'
        '<th style="text-align:center;padding:5px 8px;">入场档位</th></tr></thead><tbody>'
        + "".join(rows) + '</tbody></table>')

    act_rows = []
    # 排序：先按档位优先级（S 最优），同档位内按「距升档门槛」升序（越近越前）
    _lv_idx = {lv: i for i, lv in enumerate(LEVEL_ORDER)}
    _sorted_idx = sorted(res["indices"],
                         key=lambda x: (_lv_idx.get(x["level"], 9),
                                        x.get("gap_up_pct") if _is_num(x.get("gap_up_pct")) else 999))
    for x in _sorted_idx:
        _lc = {"S分批建仓": "#22c55e", "A试探建仓": "#3b82f6",
               "B持有不加": "#94a3b8", "C等待回踩": "#f59e0b",
               "D回避": "#ef4444"}.get(x["level"], "#94a3b8")
        _vr = x["vol_ratio"] if _is_num(x["vol_ratio"]) else "—"
        _ev = (f'反弹 {x["amp_pct"]:+.2f}%（{x["zone"]}，P25线{x["amp_p25_price"]:.0f}/'
               f'P50线{x["amp_p50_price"]:.0f}） · 收复 {x["recover_pct"]:.1f}%'
               f'（38.2%位 {x["recover_382_price"]:.2f}） · 起涨 {x["reb_days"]}日 · 量比 {_vr}')
        _up = "；".join(x["next_up"]) if x["next_up"] else "已满足全部上档条件"
        _down = "；".join(x["next_down"]) if x["next_down"] else "—"
        _e4 = x["e4"]
        _gap = x.get("gap_up_pct")
        _gap_txt = (f'<div style="color:#38bdf8;">🎯 距首个升档门槛还需 '
                    f'<b>{_gap:+.2f}%</b>（越小越接近可介入）</div>'
                    if _is_num(_gap) and _gap > 0 else '')
        act_rows.append(
            f'<div style="margin:5px 0;padding:7px 10px;background:#0f172a;border-left:3px solid {_lc};'
            f'border-radius:5px;font-size:11px;color:#cbd5e1;line-height:1.75;">'
            f'<div><b style="color:#e2e8f0;">{x["name"]} · {x["level"]}</b>：'
            f'{action_for(x["level"], x["name"], bool(res.get("intraday")))}</div>'
            f'<div style="color:#94a3b8;">依据：{x["reason"]}</div>'
            f'<div style="color:#64748b;">证据：{_ev}</div>'
            + _gap_txt +
            f'<div style="color:#22c55e;">↑ 升档需：{_up}</div>'
            f'<div style="color:#f87171;">↓ 降档风险：{_down}</div>'
            + (f'<div style="color:#f59e0b;">⚠ 过热：{"、".join(_e4["flags"])}'
               f'（{_e4["n"]}/2，达 2 项即转等待）</div>' if _e4["n"] else '')
            + '</div>')
    acts = "".join(act_rows)

    sec_rows = []
    for s in res["sectors"]:
        sc = {"强势可介入": "#22c55e", "中性观望": "#f59e0b",
              "走弱回避": "#ef4444"}.get(s["level"], "#94a3b8")
        if s.get("resistance") is None or s.get("high") is None:
            _ttxt = "未给压力位" if s.get("resistance") is None else "口径不可用"
            _tcol = "#64748b"
        elif s.get("touched"):
            _ttxt = f'已触及({s["high"]:.2f}≥{s["resistance"]:.0f})'
            _tcol = "#f59e0b"
        else:
            _ttxt = "未触及"
            _tcol = "#64748b"
        sec_rows.append(
            f'<tr style="border-bottom:1px solid #1e293b;">'
            f'<td style="padding:5px 8px;text-align:left;color:#cbd5e1;">{s["name"]}（申万一级）</td>'
            f'<td style="padding:5px 8px;text-align:right;color:#e2e8f0;">{s["price"]:.2f}</td>'
            f'<td style="padding:5px 8px;text-align:right;color:{"#f87171" if s["chg_pct"]>=0 else "#4ade80"};">'
            f'{s["chg_pct"]:+.2f}%</td>'
            f'<td style="padding:5px 8px;text-align:right;color:#cbd5e1;">{s["dd_pct"]:.2f}%</td>'
            f'<td style="padding:5px 8px;text-align:center;color:{sc};font-weight:700;">{s["level"]}</td>'
            f'<td style="padding:5px 8px;text-align:center;color:{_tcol};font-size:10px;">{_ttxt}</td></tr>')
    sec_table = ('<table style="width:100%;border-collapse:collapse;font-size:10px;margin-top:8px;">'
                 '<thead><tr style="color:#64748b;border-bottom:1px solid #334155;">'
                 '<th style="text-align:left;padding:4px 8px;">申万一级行业</th>'
                 '<th style="text-align:right;padding:4px 8px;">现点位</th>'
                 '<th style="text-align:right;padding:4px 8px;">涨跌</th>'
                 '<th style="text-align:right;padding:4px 8px;">距反弹高点回撤</th>'
                 '<th style="text-align:center;padding:4px 8px;">可介入性</th>'
                 '<th style="text-align:center;padding:4px 8px;">R3压力位</th></tr></thead><tbody>'
                 + "".join(sec_rows) + '</tbody></table>')
    if res.get("sectors_stale"):
        _sa = res.get("sectors_asof") or "—"
        sec_table = ('<div style="margin-top:6px;padding:6px 10px;background:rgba(245,158,11,0.10);'
                     'border-left:3px solid #f59e0b;border-radius:5px;font-size:10px;color:#fbbf24;'
                     'line-height:1.7;">⚠️ <b>行业源不可达，本表沿用上一版快照（' + _sa +
                     '），未刷新为当日收盘</b>，仅参考。上方指数表已更新为当日收盘。</div>') + sec_table

    _dist = {}
    for x in res["indices"]:
        _dist[x["level"]] = _dist.get(x["level"], 0) + 1
    _dist_txt = " · ".join(f"{lv} {_dist[lv]}只" for lv in LEVEL_ORDER if lv in _dist) or "—"
    # 全场结论：若无任何可建仓档，明确指出「最接近」的那一个，避免读者只看到一片回避
    _investable = [x for x in res["indices"] if x["level"] in ("S分批建仓", "A试探建仓")]
    if not _investable and res["indices"]:
        _near = min(res["indices"],
                    key=lambda x: x.get("gap_up_pct") if _is_num(x.get("gap_up_pct")) else 999)
        _verdict = (f'<b style="color:#f59e0b;">当前无可建仓档</b>：四指数均未通过趋势确认；'
                    f'最接近的是 <b>{_near["name"]}</b>（还需 {_near.get("gap_up_pct", 0):+.2f}%）。'
                    f'按纪律此时应<b>空仓等待，不接左侧刀</b>。')
    elif _investable:
        _best = min(_investable, key=lambda x: (_lv_idx.get(x["level"], 9),
                                                x.get("gap_up_pct") or 0))
        _verdict = (f'<b style="color:#22c55e;">可建仓标的：{_best["name"]}（{_best["level"]}）</b>'
                    f'——其余指数未同档通过，宜集中不分散。')
    else:
        _verdict = "行情数据不足，不下结论。"

    return f'''
<div class="chart-card" style="padding:14px 16px;margin:14px 0;">
  <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap;">
    <b style="font-size:14px;color:#e2e8f0;">🟢 反弹入场信号 · 专项判断</b>
    <span style="font-size:10px;color:#64748b;">快照 {stamp} · 分位取自 187 样本回测 · 与 TOP200 评分体系独立</span>
  </div>
  <div style="font-size:11px;color:#94a3b8;line-height:1.7;margin-bottom:4px;">{intraday_tip}</div>
  <div style="font-size:10px;color:#64748b;line-height:1.7;margin-bottom:6px;">
    <b style="color:#cbd5e1;">四类入场规则</b>：
    ① 位置分位——自低点反弹幅度对照失败组 P25(+6.7%)/P50(+8.0%)/P75(+11.1%)/P90(+17.6%)；
    ② 趋势确认——站上 MA60（反转组 96% vs 失败组 59%）与 MA120（87% vs 47%），<b>双破即回避</b>；
    ③ 结构位——收复 38.2%（唯一"事前"信号），未收复只允许试探；
    ④ 过热反向——时间超 26 日 / 价升量缩 / 防御补涨破 5 日线，<b>任两项转等待回踩</b>。
  </div>
  <div style="font-size:10px;color:#94a3b8;margin-bottom:2px;">档位分布：{_dist_txt}</div>
  <div style="font-size:11px;color:#cbd5e1;line-height:1.7;margin:4px 0 2px;padding:6px 10px;
              background:rgba(148,163,184,0.06);border-radius:5px;">结论：{_verdict}</div>
  {idx_table}
  <div style="margin-top:12px;font-size:11px;font-weight:800;color:#e2e8f0;">逐指数可执行动作</div>
  {acts}
  <div style="margin-top:12px;font-size:11px;font-weight:800;color:#e2e8f0;">行业可介入性核查</div>
  {sec_table}
  <div style="margin-top:8px;padding:7px 10px;background:rgba(148,163,184,0.07);border-left:3px solid #64748b;
              border-radius:5px;font-size:10px;color:#94a3b8;line-height:1.7;">
    📌 <b style="color:#cbd5e1;">口径边界</b>：锚点 H/L 取自报告 T1 表（固定可核验），
    <b>不用自算窗口</b>——自算会把"前高"取到历史大周期高点，使收复率系统性失真。
    分位阈值来自 187 个历史样本（4 大指数 / 2004 年至今）的反弹失败组分布，
    属<b>统计事实与交易纪律</b>，<b>非模型 alpha、未经 walkforward</b>，禁止量化胜率/仓位承诺。
    行业表 R3 压力位（电子 6836 / 机械 1829）仅作事实披露，不代判兑现比例。
    数据源：腾讯 qt.gtimg.cn（指数实时）+ web.ifzq.gtimg.cn（日线 150 根，够算 MA120），可复算。
  </div>
</div>'''


if __name__ == "__main__":
    snap = load_snapshot()
    res = compute(snap)
    if not res:
        print("NO SNAPSHOT")
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2)[:4000])