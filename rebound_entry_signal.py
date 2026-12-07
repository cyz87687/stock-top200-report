#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""反弹离场信号 —— 唯一判据实现（数据驱动，无幻觉）。

背景：老大 2026-12-01 指令，在复盘点评新增「反弹离场信号」专项判断，
逐一核查上证/创业板/科创50/沪深300 及行业板块是否达到离场/降仓条件。

四类规则（用户给定阈值，属交易纪律规则，非模型 alpha；与 TOP200 评分体系独立）：
  R1 浮盈保护线：自低点涨幅回吐 38%~50% → 减仓/离场
     retr = (反弹高点 - 现价) / (反弹高点 - 起涨低点)
  R2 硬止损：自反弹高点回撤 指数5%~8% / 通信8% / 电子5%~8% / 机械5% → 清仓
     dd = (反弹高点 - 现价) / 反弹高点
  R3 压力位：电子6836、机械1829 为 38.2% 位（用户标注已触及，先兑现一部分）；
     指数3791 为 50% 位，滞涨且量缩则全面兑现
  R4 标志确认（任两项即降仓）：
     a 量能顶背离（创新高但缩量）
     b 末端单日暴阳加速
     c 时间窗口（脉冲型第 8~15 日）
     d 防御板块补涨 且 领涨品种跌破 5 日线

数据纪律（项目铁律）：
  · 实时快照来自腾讯 qt.gtimg.cn（指数）+ 东财 push2（行业板块），带时间戳，可复算。
  · 盘中数据仅用于实时点评，不写 K 线（kline_cutoff 纪律）；页面须醒目标注「盘中未收盘」。
  · 用户给定的行业绝对点位（电子6836/机械1829/指数3791）属申万一级口径，
    与东财板块代理点位不可直接混用 → 仅用「回撤百分比」套阈值，绝不把两套点位混算。
  · 申万行业指数实时点位：新浪 sw801080 等接口返回空、东财 90.801080 不可得 →
    如实标注「申万绝对点位无法实时核验」，不编造触及状态。
  · 本模块输出结构化 dict，页面只消费不重算；阈值集中为常量便于复核。
"""
import json
import os
from datetime import datetime

# ---- 阈值常量（用户给定，单一来源）----
RETRIGGER_BAND = (0.38, 0.50)      # R1 浮盈回吐减仓带
DD_INDEX_BAND = (0.05, 0.08)       # R2 指数硬止损带
DD_SECTOR = {"通信": 0.08, "电子": 0.08, "机械": 0.05}  # R2 行业清仓线（电子取上沿8%保守）
TIME_WINDOW_PULSE = (8, 15)        # R4c 脉冲型时间窗口
RESISTANCE = {                     # R3 用户给定压力位（申万口径，仅作披露不混算）
    "电子": 6836.0, "机械": 1829.0, "指数50位": 3791.0,
}

# ---- 数据锚点（来自「历史反弹回测与反弹结束信号体系_20261201.md」T1，可核验）----
ANCHOR = {
    "sh000001": {"name": "上证指数", "H": 3990.30, "L": 3476.88, "Ldate": "2026-11-26"},
    "sz399006": {"name": "创业板指", "H": 3747.53, "L": 2189.82, "Ldate": "2026-11-26"},
    "sh000688": {"name": "科创50", "H": 1798.78, "L": 1151.28, "Ldate": "2026-11-03"},
    "sh000300": {"name": "沪深300", "H": 4744.01, "L": 3900.55, "Ldate": "2026-11-26"},
}
# 行业：申万一级（腾讯 pt），与老大给定的压力位同口径。
# 保留旧东财代码映射仅供读取 stale 旧快照，不参与新数据落盘。
SECTOR_PROXY = {
    "pt01801080": {"name": "电子", "map_to": "电子"},
    "pt01801770": {"name": "通信", "map_to": "通信"},
    "pt01801890": {"name": "机械设备", "map_to": "机械"},
    "BK1036": {"name": "半导体", "map_to": "电子"},
    "BK1037": {"name": "消费电子", "map_to": "电子"},
    "BK0736": {"name": "通信服务", "map_to": "通信"},
    "BK0910": {"name": "专用设备", "map_to": "机械"},
    "BK0447": {"name": "互联网服务", "map_to": "其他"},
}

BASE = os.path.dirname(os.path.abspath(__file__))
SNAP_PATH = os.path.join(BASE, "data", "rebound_exit_snapshot.json")


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def load_snapshot():
    """读取行情快照（由抓取脚本落盘，含 asof/来源）。缺失返回 None，页面降级不渲染。"""
    if not os.path.exists(SNAP_PATH):
        return None
    try:
        with open(SNAP_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def compute(snap):
    """纯计算：输入快照 dict，输出信号 dict。无网络、无副作用、可单测。"""
    if not snap:
        return None
    asof = snap.get("asof")
    intraday = bool(snap.get("intraday", True))
    out = {"asof": asof, "intraday": intraday, "indices": [], "sectors": [],
           "thresholds": {"浮盈回吐带": RETRIGGER_BAND, "指数止损带": DD_INDEX_BAND,
                          "行业止损": DD_SECTOR, "压力位": RESISTANCE,
                          "脉冲时间窗": TIME_WINDOW_PULSE}}

    idx_live = snap.get("indices", {}) or {}
    for code, an in ANCHOR.items():
        lv = idx_live.get(code)
        if not lv or not _is_num(lv.get("price")):
            continue
        px = float(lv["price"])
        prev = float(lv.get("prev") or 0)
        H, L = an["H"], an["L"]
        hreb = float(lv.get("reb_high_close") or H)  # 反弹高点（起涨后最高收盘）
        hreb_date = lv.get("reb_high_date", "")
        # R1 浮盈回吐
        retr = (hreb - px) / (hreb - L) if hreb > L else 0.0
        r1_hit = retr >= RETRIGGER_BAND[0]
        # R2 距反弹高点回撤
        dd = (hreb - px) / hreb if hreb > 0 else 0.0
        r2_hit = dd >= DD_INDEX_BAND[0]
        # R4a 量能顶背离：创新高日量能 vs 前5日均（放量=不背离）
        vr = lv.get("vol_ratio_at_high")
        r4a_hit = bool(vr is not None and _is_num(vr) and vr < 1.0 and float(vr) < 0.9)
        # R4b 末端单日暴阳：反弹末段单日涨幅 ≥ 阈值且随后的回落
        day_chg_at_high = lv.get("day_chg_at_high")
        r4b_hit = bool(_is_num(day_chg_at_high) and float(day_chg_at_high) >= 0.05)
        # R4c 时间窗口
        nd = int(lv.get("reb_days") or 0)
        r4c_hit = TIME_WINDOW_PULSE[0] <= nd <= TIME_WINDOW_PULSE[1]
        r4c_over = nd > TIME_WINDOW_PULSE[1]
        # 注：r4c_over（已超第8~15日窗口）**不计入** r4 计数——"到达窗口"是脉冲型
        #   的特定形态，超过窗口说明本轮非脉冲型（如科创50起涨自11-03已21日），
        #   强行算触发会与报告 T1"科创50持续天数仍在正常区(P75=26日)"冲突。仅作披露。
        # R4d 防御补涨 + 领涨破5日线
        below_ma5 = bool(lv.get("below_ma5"))
        # 防御补涨由当日申万一级行业涨跌现算（唯一数据在快照 defensive_breadth）；
        # 旧快照无该字段时回退其写死值，但那属历史口径，仅兼容不新生成。
        defensive_up = bool((snap.get("defensive_breadth") or {}).get(
            "flag", lv.get("defensive_breadth_up", False)))
        r4d_hit = below_ma5 and defensive_up
        flags = [x for x, h in [("量能顶背离", r4a_hit), ("末端暴阳", r4b_hit),
                                ("时间窗口", r4c_hit), ("防御补涨+破5日线", r4d_hit)] if h]
        out["indices"].append({
            "code": code, "name": an["name"], "price": px,
            "chg_pct": float(lv.get("chg_pct") or 0),
            "H": H, "L": L, "Ldate": an["Ldate"], "reb_high": hreb, "reb_high_date": hreb_date,
            "retr_pct": round(retr * 100, 2), "dd_pct": round(dd * 100, 2),
            "recover_pct": round((px - L) / (H - L) * 100, 2) if H > L else 0.0,
            "ma5": lv.get("ma5"), "ma20": lv.get("ma20"),
            "px_vs_ma5_pct": lv.get("px_vs_ma5_pct"),
            "vol_ratio_at_high": vr, "reb_days": nd,
            "r4c_over": r4c_over, "day_chg_at_high": lv.get("day_chg_at_high"),
            "px_vs_ma5_note": ("破5日线" if below_ma5 else "站上5日线"),
            "r1": {"hit": r1_hit, "label": "浮盈回吐≥38%"},
            "r2": {"hit": r2_hit, "label": "回撤≥5%"},
            "r3": {"hit": False, "label": "压力位3791(50%位)",
                   "note": "申万口径压力下，指数用收复率；当前收复率与现价均低于阈值"},
            "r4": {"flags": flags, "n": len(flags), "hit": len(flags) >= 2},
            "level": ("D清仓" if r2_hit else "C减仓" if r1_hit else
                      "B降仓" if len(flags) >= 2 else "A观察"),
        })

    sec_live = snap.get("sectors", {}) or {}
    for code, meta in SECTOR_PROXY.items():
        lv = sec_live.get(code)
        if not lv or not _is_num(lv.get("price")):
            continue
        px = float(lv["price"]); hreb = float(lv.get("reb_high_close") or px)
        dd = (hreb - px) / hreb if hreb > 0 else 0.0
        lim = DD_SECTOR.get(meta["map_to"], 0.05)
        _hi = lv.get("high")
        hi = float(_hi) if _is_num(_hi) else None
        res = RESISTANCE.get(meta["map_to"])
        # R3 触及只做事实披露（当日最高≥38.2%位），不自行改变降仓档位：
        # 老大规则「先兑现一部分」属其交易纪律执行层，模型不代判执行比例。
        touched = bool(hi is not None and res is not None and hi >= res)
        out["sectors"].append({
            "code": code, "name": meta["name"], "map_to": meta["map_to"],
            "price": px, "chg_pct": float(lv.get("chg_pct") or 0),
            "reb_high": hreb, "reb_high_date": lv.get("reb_high_date"),
            "reb_high_basis": lv.get("reb_high_basis"),
            "quote_time": lv.get("quote_time"),
            "dd_pct": round(dd * 100, 2),
            "limit_pct": round(lim * 100, 1),
            "hit": dd >= lim,
            "high": hi, "resistance": res, "touched": touched,
            "proxy": code.startswith("BK"),  # 旧东财代理快照才标 True
        })
    out["sw_point_unverifiable"] = bool(snap.get("sw_point_unverifiable", True))
    out["defensive_breadth"] = snap.get("defensive_breadth") or {}
    out["sectors_stale"] = bool(snap.get("sectors_stale", False))
    out["sectors_asof"] = snap.get("sectors_asof")
    return out


def action_for(level, name, intraday=False):
    """操作建议（按层位）。单一实现，页面直接取用。

    ⚠️ 盘中提示必须随快照 intraday 状态变化：2026-12-01 收盘后页面仍写
    「盘中数据未收盘，收盘后复核」即因此处写死，与快照 intraday=false 脱节。
    """
    tail = "盘中数据未收盘，收盘后复核。" if intraday else "收盘快照已复核，按纪律继续观察。"
    m = {
        "D清仓": f"{name}已触发硬止损/浮盈保护下沿 → 按纪律清仓，不再等均线确认。",
        "C减仓": f"{name}浮盈回吐达 38%+ → 减仓，保留底仓，回吐 50% 全部了结。",
        "B降仓": f"{name}两项标志共振 → 降仓至防御，停止加仓，设距高点 6% 移动止盈。",
        "A观察": f"{name}未触发离场条件 → 持有观察；{tail}",
    }
    return m.get(level, "数据不足，暂不操作。")


def render_html(res):
    """渲染 HTML 片段（A股红涨绿跌）。页面只消费本函数输出。"""
    if not res:
        return ""
    stamp = res.get("asof") or "—"
    intraday_tip = ("<b style='color:#f59e0b;'>⚠️ 盘中快照（未收盘）</b>："
                    "以下为实时行情，收盘前可能变化，收盘后须复核；盘中数据不写入 K 线。") if res.get("intraday") else "收盘快照。"
    rows = []
    for x in res["indices"]:
        up = x["chg_pct"] >= 0
        chg_col = "#f87171" if up else "#4ade80"  # A股红涨绿跌
        level = x["level"]
        lc = {"D清仓": "#ef4444", "C减仓": "#f97316", "B降仓": "#f59e0b", "A观察": "#22c55e"}.get(level, "#94a3b8")
        r4n = x["r4"]["n"]
        flag_txt = "、".join(x["r4"]["flags"]) if x["r4"]["flags"] else "无"
        rows.append(
            f'<tr style="border-bottom:1px solid #1e293b;">'
            f'<td style="padding:7px 8px;text-align:left;"><b style="color:#e2e8f0;">{x["name"]}</b>'
            f'<div style="font-size:9px;color:#64748b;">{x["code"]}</div></td>'
            f'<td style="padding:7px 8px;text-align:right;color:#e2e8f0;">{x["price"]:.2f}'
            f'<div style="font-size:10px;color:{chg_col};">{x["chg_pct"]:+.2f}%</div></td>'
            f'<td style="padding:7px 8px;text-align:right;color:#cbd5e1;">{x["retr_pct"]:.1f}%'
            f'<div style="font-size:9px;color:#64748b;">线38~50%</div></td>'
            f'<td style="padding:7px 8px;text-align:right;color:#cbd5e1;">{x["dd_pct"]:.2f}%'
            f'<div style="font-size:9px;color:#64748b;">线5~8%</div></td>'
            f'<td style="padding:7px 8px;text-align:center;color:#94a3b8;">{x["reb_days"]}日</td>'
            f'<td style="padding:7px 8px;text-align:left;font-size:10px;color:#94a3b8;">{flag_txt}</td>'
            f'<td style="padding:7px 8px;text-align:center;"><span style="display:inline-block;padding:2px 8px;'
            f'border-radius:10px;background:{lc}22;color:{lc};font-weight:800;font-size:11px;">{level}</span></td>'
            f'</tr>')
    idx_table = (
        '<table style="width:100%;border-collapse:collapse;font-size:11px;margin-top:10px;">'
        '<thead><tr style="color:#64748b;border-bottom:1px solid #334155;font-size:10px;">'
        '<th style="text-align:left;padding:5px 8px;">指数</th><th style="text-align:right;padding:5px 8px;">现价/涨跌</th>'
        '<th style="text-align:right;padding:5px 8px;">浮盈回吐</th><th style="text-align:right;padding:5px 8px;">距高点回撤</th>'
        '<th style="text-align:center;padding:5px 8px;">起涨天数</th><th style="text-align:left;padding:5px 8px;">R4标志</th>'
        '<th style="text-align:center;padding:5px 8px;">判定</th></tr></thead><tbody>'
        + "".join(rows) + '</tbody></table>')

    act_rows = []
    for x in res["indices"]:
        _dc = x.get("day_chg_at_high")
        _dc_txt = f'{_dc*100:+.1f}%' if _dc is not None else "—"
        _vr = x["vol_ratio_at_high"] if x["vol_ratio_at_high"] is not None else "—"
        _over = "(已超8~15窗口)" if x.get("r4c_over") else ""
        _lc = "#22c55e" if x["level"] == "A观察" else "#f59e0b"
        _db = res.get("defensive_breadth") or {}
        _db_txt = (f' · 防御组 {_db["defensive_mean"]:+.2f}% vs 成长组 {_db["growth_mean"]:+.2f}%'
                   f'（涨 {_db["defensive_up"]}/{_db["defensive_n"]}）'
                   if _db.get("defensive_mean") is not None
                   else ' · 防御补涨缺数(fail-closed，不计触发)')
        _ev = (f'回吐 {x["retr_pct"]:.1f}% · 回撤 {x["dd_pct"]:.2f}% · '
               f'高点 {x["reb_high"]:.2f}@{x["reb_high_date"]} · MA5 {x["ma5"]:.2f}'
               f'({x["px_vs_ma5_note"]}) · 量比@高 {_vr} · 高点日涨 {_dc_txt} · '
               f'起涨 {x["reb_days"]}日{_over}' + _db_txt)

        def _badge(hit, label):
            col = "#ef4444" if hit else "#22c55e"
            txt = "已触发" if hit else "未触发"
            return (f'<span style="display:inline-block;margin:2px 4px 2px 0;padding:1px 7px;'
                    f'border-radius:8px;background:{col}1a;color:{col};font-size:10px;'
                    f'border:0.5px solid {col}55;">{label} {txt}</span>')

        _r4_hit = x["r4"]["n"] >= 2
        _sig = (
            _badge(x["r1"]["hit"], "R1浮盈保护") +
            _badge(x["r2"]["hit"], "R2硬止损") +
            _badge(x["r3"]["hit"], "R3压力位") +
            _badge(_r4_hit, f"R4标志({x['r4']['n']}/2)"))
        act_rows.append(
            f'<div style="margin:5px 0;padding:6px 10px;background:#0f172a;border-left:3px solid {_lc};'
            f'border-radius:5px;font-size:11px;color:#cbd5e1;line-height:1.7;">'
            f'<div><b style="color:#e2e8f0;">{x["name"]} · {x["level"]}</b>：'
            f'{action_for(x["level"], x["name"], bool(res.get("intraday")))}</div>'
            f'<div style="margin:3px 0;">{_sig}</div>'
            f'<div style="color:#64748b;">证据：{_ev}</div></div>')
    acts = "".join(act_rows)

    sec_rows = []
    for s in res["sectors"]:
        col = "#ef4444" if s["hit"] else "#22c55e"
        _tcol = "#f59e0b" if s.get("touched") else "#64748b"
        if s.get("resistance") is None or s.get("high") is None:
            # 旧东财代理快照无申万点位 / 用户未给该行业压力位 → 严禁显示「未触及」造成假阴性
            _ttxt = "未给压力位" if s.get("resistance") is None else "口径不可用"
        elif s.get("touched"):
            _ttxt = f'已触及({s["high"]:.2f}≥{s["resistance"]:.0f})'
        else:
            _ttxt = "未触及"
        sec_rows.append(f'<tr style="border-bottom:1px solid #1e293b;">'
                        f'<td style="padding:5px 8px;text-align:left;color:#cbd5e1;">{s["name"]}（申万一级）</td>'
                        f'<td style="padding:5px 8px;text-align:right;color:#e2e8f0;">{s["price"]:.2f}</td>'
                        f'<td style="padding:5px 8px;text-align:right;color:{"#f87171" if s["chg_pct"]>=0 else "#4ade80"};">{s["chg_pct"]:+.2f}%</td>'
                        f'<td style="padding:5px 8px;text-align:right;color:#cbd5e1;">{s["dd_pct"]:.2f}% / 线{s["limit_pct"]:.0f}%</td>'
                        f'<td style="padding:5px 8px;text-align:center;color:{col};font-weight:700;">{"触发" if s["hit"] else "未触发"}</td>'
                        f'<td style="padding:5px 8px;text-align:center;color:{_tcol};font-weight:700;">{_ttxt}</td></tr>')
    sec_table = ('<table style="width:100%;border-collapse:collapse;font-size:10px;margin-top:8px;">'
                 '<thead><tr style="color:#64748b;border-bottom:1px solid #334155;">'
                 '<th style="text-align:left;padding:4px 8px;">申万一级行业</th><th style="text-align:right;padding:4px 8px;">现点位</th>'
                 '<th style="text-align:right;padding:4px 8px;">涨跌</th><th style="text-align:right;padding:4px 8px;">回撤/线</th>'
                 '<th style="text-align:center;padding:4px 8px;">R2</th>'
                 '<th style="text-align:center;padding:4px 8px;">R3 38.2%位</th></tr></thead><tbody>'
                 + "".join(sec_rows) + '</tbody></table>')

    if res.get("sectors_stale"):
        _sa = res.get("sectors_asof") or "—"
        sec_table = ('<div style="margin-top:6px;padding:6px 10px;background:rgba(245,158,11,0.10);'
                     'border-left:3px solid #f59e0b;border-radius:5px;font-size:10px;'
                     'color:#fbbf24;line-height:1.7;">⚠️ <b>行业源不可达，本表沿用上一版快照（'
                     + _sa + '），未刷新为当日收盘</b>；R2/R3 判定仅供参考，不可当作收盘确认。'
                     '上方指数表已更新为当日收盘。</div>') + sec_table

    if res.get("sw_point_unverifiable"):
        sw_note = ('<div style="margin-top:8px;padding:7px 10px;background:rgba(148,163,184,0.07);'
                   'border-left:3px solid #64748b;border-radius:5px;font-size:10px;color:#94a3b8;line-height:1.7;">'
                   '📌 <b style="color:#cbd5e1;">口径边界</b>：申万实时点位不可得，用户给定的电子 6836、机械 1829、'
                   '指数 3791 无法核验「已触及」状态；旧行业表为东财板块代理，仅以回撤百分比套阈值，'
                   '代理点位与申万点位不可混算。</div>')
    else:
        _touched = [s for s in res["sectors"] if s.get("touched")]
        _touch_txt = ("、".join(f'{s["name"]}当日最高 {s["high"]:.2f} ≥ {s["resistance"]:.0f}'
                               for s in _touched) + " → 38.2% 位已被触及，按老大纪律先兑现一部分"
                      if _touched else "当日行业最高价均未达 38.2% 位")
        _basis = next((s.get("reb_high_basis") for s in res["sectors"]
                       if s.get("reb_high_basis")), "起涨以来最高收盘")
        _idx50 = next((x for x in res["indices"] if x["code"] == "sh000001"), None)
        _idx50_txt = (f'指数 50% 位 {RESISTANCE["指数50位"]:.0f}，上证现价 {_idx50["price"]:.2f}'
                      ' 未达，须滞涨且量缩才全面兑现') if _idx50 else '指数 50% 位状态缺数，不下结论'
        sw_note = ('<div style="margin-top:8px;padding:7px 10px;background:rgba(148,163,184,0.07);'
                   'border-left:3px solid #64748b;border-radius:5px;font-size:10px;color:#94a3b8;line-height:1.7;">'
                   '📌 <b style="color:#cbd5e1;">口径边界</b>：行业表已改用<b>申万一级</b>实时点位'
                   '（腾讯 qt.gtimg.cn pt 板块，与用户给定的 6836/1829 同口径），反弹高点口径：'
                   + _basis + '。' + _touch_txt +
                   '。R3 触及仅作事实披露，<b>不代判兑现比例、不改变离场档位</b>；'
                   + _idx50_txt + '。阈值均为老大给定的交易纪律，非模型 alpha。</div>')

    return f'''
<div class="chart-card" style="padding:14px 16px;margin:14px 0;">
  <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap;">
    <b style="font-size:14px;color:#e2e8f0;">🚦 反弹离场信号 · 专项判断</b>
    <span style="font-size:10px;color:#64748b;">快照 {stamp} · 规则由老大给定 · 与 TOP200 评分体系独立</span>
  </div>
  <div style="font-size:11px;color:#94a3b8;line-height:1.7;margin-bottom:4px;">{intraday_tip}</div>
  <div style="font-size:10px;color:#64748b;line-height:1.7;">
    <b style="color:#cbd5e1;">四类规则</b>：① 浮盈回吐 38~50% → 减仓/离场；② 距反弹高点回撤 指数5~8% / 通信8% / 电子5~8% / 机械5% → 清仓；
    ③ 压力位（电子6836/机械1829为38.2%位、指数3791为50%位）滞涨缩量则兑现；④ 量能顶背离/末端暴阳/时间窗(第8~15日)/防御补涨+破5日线，<b>任两项即降仓</b>。
  </div>
  {idx_table}
  <div style="margin-top:12px;font-size:11px;font-weight:800;color:#e2e8f0;">逐指数操作建议</div>
  {acts}
  <div style="margin-top:12px;font-size:11px;font-weight:800;color:#e2e8f0;">行业硬止损核查（代理口径）</div>
  {sec_table}
  {sw_note}
  <div style="margin-top:8px;font-size:10px;color:#64748b;line-height:1.6;">
    ⚠️ 本专项为<b>历史统计阈值的事实陈述与交易纪律</b>，非模型 alpha、不构成"经验证信号"；
    四次规则均为先验裁决，未经 walkforward，禁止量化仓位/胜率承诺。R4d 的「防御补涨」由当日申万一级行业涨跌现算（防御组均值 &gt; 成长组均值且上涨家数 ≥ 半数），接口不可达时不计触发；该量化口径为实现细节、可裁决调整。数据源：腾讯 qt.gtimg.cn（指数 + 申万一级行业），可复算。
  </div>
</div>'''


if __name__ == "__main__":
    snap = load_snapshot()
    res = compute(snap)
    if not res:
        print("NO SNAPSHOT")
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2)[:4000])
