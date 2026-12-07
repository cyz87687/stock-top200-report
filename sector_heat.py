#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""行业热度主线 —— 唯一判据实现（数据驱动，无幻觉）。

背景（2026-12-07 老大裁决）：
  页面「主线板块」原取 stats.sector_avg 中**评分均分最高**的板块，连续 7 个交易日
  （11-29~12-07）恒为「有色资源」，与项目 THEME_DB 明写的「非当前市场绝对主线」矛盾。
  根因：均分口径回答的是「哪个板块的股票评分高」（低估值价值因子偏好周期股的结构性
  结果），不是「哪个板块是当下市场主线」。老大裁决：改接行业动量做真实热度主线。

数据源：sector/sector_momentum_latest.json（申万二级 124 个板块，含 mom10 / mom60 /
        n_members，由 sector_momentum_daily.py 每交易日落盘，同一份数据亦供
        apply_sector_momentum 打分使用，故口径天然一致）。

口径定义（唯一实现，页面只消费不重算）：
  · 热度 = 一级行业内二级板块的 mom10 按成分股数加权平均
    （加权理由：小板块动量易被个别股票带动，按成分股数加权才能反映「板块整体赚钱效应」）
  · 主板块 = 热度最高的一级行业（剔除成分股 < MIN_MEMBERS 的噪声行业）
  · 趋势 = 同一加权的 mom60，用于区分「趋势中继」与「超跌反弹」
  · 细分 = 二级板块 mom10 前 N（给「具体买什么方向」的落点）

数据纪律：
  · 快照 date 必须等于报告日期，否则视为陈旧 → 页面标注 stale，不冒充当日热度。
  · 字段缺失/文件不可读 → 返回 None，页面降级为「热度数据不可用」，绝不回退到
    均分口径硬凑一个"主线"（那是被老大否决的旧口径）。
  · 本模块不含任何模型权重、不参与 TOP200 评分，纯事实陈述。
"""
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
MOM_PATH = os.path.join(BASE, "sector", "sector_momentum_latest.json")

MIN_MEMBERS = 30      # 一级行业最小成分股数（低于此视为噪声，不参与主板块评选）
TOP_SUB = 8           # 细分（二级）展示条数
TOP_LEVEL1 = 6        # 一级行业排行展示条数


def load_momentum(path=None):
    """读取行业动量快照。缺失/损坏返回 None（调用方须降级，不得编造）。"""
    p = path or MOM_PATH
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d.get("sectors"), list) or not d["sectors"]:
            return None
        return d
    except Exception:
        return None


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def aggregate_level1(sectors, min_members=MIN_MEMBERS):
    """二级板块 → 一级行业加权聚合。返回按热度（mom10 加权）降序的列表。"""
    agg = {}
    for s in sectors:
        p = s.get("parent") or s.get("sector")
        w = s.get("n_members") or 0
        m10, m60 = s.get("mom10"), s.get("mom60")
        if not p or not _num(w) or w <= 0 or not _num(m10):
            continue
        a = agg.setdefault(p, {"parent": p, "w10": 0.0, "w60": 0.0,
                               "w": 0, "w60_valid": 0, "subs": []})
        a["w10"] += m10 * w
        a["w"] += w
        if _num(m60):
            a["w60"] += m60 * w
            a["w60_valid"] += w
        a["subs"].append({"sector": s.get("sector"), "mom10": m10,
                          "mom60": m60, "n_members": w})
    out = []
    for a in agg.values():
        if a["w"] < min_members:
            continue
        out.append({
            "parent": a["parent"],
            "heat": round(a["w10"] / a["w"], 2),
            "trend60": round(a["w60"] / a["w60_valid"], 2) if a["w60_valid"] else None,
            "n_members": a["w"],
            "n_subs": len(a["subs"]),
            "top_sub": max(a["subs"], key=lambda x: x["mom10"] or -999)["sector"],
        })
    out.sort(key=lambda x: -x["heat"])
    for i, x in enumerate(out, 1):
        x["rank"] = i
    return out


def build(date_str=None, path=None):
    """构建热度主线视图。date_str 给定时校验新鲜度。

    返回 dict：{date, stale, asof_expected, level1:[...], top_sub:[...], source_note}
    数据不可用返回 None。
    """
    mom = load_momentum(path)
    if not mom:
        return None
    secs = mom["sectors"]
    lv1 = aggregate_level1(secs)
    if not lv1:
        return None
    subs = []
    for s in secs:
        m10 = s.get("mom10")
        if not _num(m10):
            continue
        subs.append({"sector": s.get("sector"), "parent": s.get("parent"),
                     "mom10": m10, "mom60": s.get("mom60") if _num(s.get("mom60")) else None,
                     "n_members": s.get("n_members") or 0})
    subs.sort(key=lambda x: -x["mom10"])
    for i, x in enumerate(subs, 1):
        x["rank"] = i

    mom_date = str(mom.get("date") or "")
    stale = bool(date_str and mom_date and mom_date != str(date_str))
    return {
        "date": mom_date,
        "stale": stale,
        "asof_expected": date_str,
        "horizon": {"short": mom.get("mom_short_days"), "long": mom.get("mom_long_days")},
        "n_sectors": mom.get("n_sectors") or len(secs),
        "level1": lv1[:TOP_LEVEL1],
        "level1_all_n": len(lv1),
        "top_sub": subs[:TOP_SUB],
        "leader": lv1[0],
        "source_note": ("申万二级动量按成分股数加权聚合至一级（"
                        f"mom{mom.get('mom_short_days')}日）；剔除成分股<{MIN_MEMBERS}只的行业"),
    }


def main_line_text(heat):
    """Hero 一句话：可直接串进主结论字符串。heat 为 None 时退回中性表述。"""
    if not heat:
        return "主线板块：热度数据不可用"
    ld = heat["leader"]
    txt = f"热度主线：{ld['parent']}(10日动量{ld['heat']:+.2f}%)"
    if heat.get("stale"):
        txt += "〔数据陈旧〕"
    return txt


if __name__ == "__main__":
    import sys
    d = build(sys.argv[1] if len(sys.argv) > 1 else None)
    if not d:
        print("热度数据不可用")
    else:
        print(json.dumps(d, ensure_ascii=False, indent=2)[:3000])