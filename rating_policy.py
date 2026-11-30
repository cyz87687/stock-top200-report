#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评级文案与买卖指令解耦 —— 唯一判据（v5.3 / 2026-11-29 P0-b）。

背景（docs/Top50_v5.2合理性复核_2026-11-27.html P0）：
  v5.2 及以前四层（step2 / enhance_scores / apply_sector_momentum / gen_report）
  各自写死同一套「S 优先买入可重仓 / A 逢低加仓重点关注 / …」，且 gen_report 还会在
  分位评级之后二次覆盖 advice。结果：质量<6、现金红旗(ocf_ni<0 / accruals<-10 /
  roe<0)、卖方预测陈旧(fwd_stale)的个股仍自动带「可重仓 / 逢低加仓」指令文案——
  文案强度超过证据强度（G5 未过、IC 与头部超额反向、禁称经验证 alpha）。

修复（老大 2026-11-29 裁决「P0/P1 全改」）：
  1. rating 字母**不变**（S/A/B/C/D 是数据档位，页面另有分位档，双口径保留）。
  2. advice 改为「研究优先级」表述，不再自动生成买入/加仓/重仓指令。
  3. 命中任一红旗（质量<6 / 现金红旗 / 预测陈旧）→ advice 强制追加
     「需基本面复核（原因）」，并**不再**给出加仓倾向措辞。
  4. ⚠️ 判据单一实现：四处（step2:5547 / enhance_scores:_rate_100 /
     apply_sector:339 / gen_report:_differentiated_advice）全部调本模块，
     禁止再各写一份（round17 / 2026-11-05 教训：双份实现必然漂移且不报错）。

⚠️ 本判据是产品层面的**披露纪律**，不是新 alpha：不改 total、不改 rating、
   不参与任何 IC/回测；禁称经验证 alpha，跨版本 total 禁比。
"""
from __future__ import annotations

import math

# 红旗阈值（与 step2 的 quality_cash_flags 生成口径一致；唯一来源）
QUALITY_REVIEW_MAX = 6.0          # 兜底值：全池分位未注入时（旧 scored 快照）沿用固定 6.0
# 2026-11-30 P1-1（老大裁决「P0/P1 全改」）：质量红旗改**全池相对分位**。
#   根因：质量分本身是全池百分位产物，用固定绝对阈值 6 做红旗 = 把近 2/3 股票标"需复核"
#   （实测全池 1440/2087=69%），标签失去区分度。改为取全池质量分低位分位作阈值，
#   目标压到可操作区间；不改 total / rating / 排名。
QUALITY_REVIEW_PCT = 0.25         # 全池质量分后 25% 作红旗
# ⚠️ 实测（2026-11-30）：质量分 17.7% 的票恰为 0.00（百分位底端堆积），
#    p15 落在 0 → 质量红旗完全失效。故取 p25（≈1.29），并保留"分位值≤0 时
#    上探到最小正值"的稳健兜底（见 calibrate_quality_floor）。
QUALITY_FLOOR_FIELD = "_quality_review_floor"   # row 内嵌阈值字段（apply_sector 注入）
CASH_REVIEW_FLAGS = ("ocf_ni<0", "accruals<-10", "roe<0", "roe<-30")

# 研究优先级表述（替代旧买卖指令）——评级字母保留，文案只表达研究优先级
_RESEARCH_ADVICE = {
    "S": "研究优先级 S｜优先跟踪，建仓需独立复核",
    "A": "研究优先级 A｜重点跟踪，仓位自决",
    "B": "研究优先级 B｜一般跟踪",
    "C": "研究优先级 C｜暂不参与",
    "D": "研究优先级 D｜回避",
}

_REVIEW_PREFIX = "需基本面复核"


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def calibrate_quality_floor(results, pct=None):
    """全池质量分低位分位 → 红旗阈值（唯一实现；apply_sector 落盘点调用）。

    ⚠️ 只用已落盘 score_quality 的实测值；缺值不参与分位计算（neg_base_neutral）。
    返回 (floor, meta)；样本不足(< MIN_SAMPLE)时回退 QUALITY_REVIEW_MAX 且标注 fallback。
    """
    p = QUALITY_REVIEW_PCT if pct is None else float(pct)
    vals = sorted(r.get("score_quality") for r in (results or [])
                  if isinstance(r, dict) and _is_num(r.get("score_quality")))
    MIN_SAMPLE = 100
    if len(vals) < MIN_SAMPLE:
        return QUALITY_REVIEW_MAX, {"pct": p, "n": len(vals), "floor": QUALITY_REVIEW_MAX,
                                    "fallback": True, "reason": f"样本<{MIN_SAMPLE}"}
    # 向后取 p 分位：index = floor(p*n)，保证恰约 p 比例落在阈值之下
    idx = max(0, min(len(vals) - 1, int(p * len(vals))))
    floor = float(vals[idx])
    # 稳健兜底：若分位落在 0（底端堆积）→ 上探首个正值，避免质量红旗失效
    if floor <= 0:
        pos = next((v for v in vals if v > 0), None)
        if pos is not None:
            floor = float(pos)
    floor = round(floor, 4)
    return floor, {"pct": p, "n": len(vals), "floor": floor, "fallback": False,
                   "zero_bucket_guard": bool(vals[idx] <= 0)}


def inject_review_context(results, floor):
    """把全池阈值注入每行（apply_sector 逐股 rate 前调用；只写内部字段，不改评分维）。"""
    for r in (results or []):
        if isinstance(r, dict):
            r[QUALITY_FLOOR_FIELD] = floor


def review_reasons(r):
    """返回需基本面复核的原因列表（唯一判据；空列表=无红旗）。

    红旗口径（与 step2 落盘字段一致）：
      · score_quality < 全池分位阈值（row 内嵌 _quality_review_floor；缺失回退固定 6.0）
      · quality_cash_flags 命中 ocf_ni<0 / accruals<-10 / roe<0 / roe<-30
      · fwd_stale 或 fwd_stale_soft（卖方 FY2026 预测陈旧）
      · v5.4 P1-1：extreme_review_flags 非空 → 极端增速标记并入复核（只标不扣分）
    """
    if not isinstance(r, dict):
        return []
    reasons = []
    q = r.get("score_quality")
    floor = r.get(QUALITY_FLOOR_FIELD)
    if not _is_num(floor):
        floor = QUALITY_REVIEW_MAX
    if _is_num(q) and q < floor:
        reasons.append(f"质量{q:.2f}<分位{floor:.2f}")
    flags = r.get("quality_cash_flags") or []
    if isinstance(flags, (list, tuple)):
        for f in CASH_REVIEW_FLAGS:
            if f in flags:
                reasons.append({"ocf_ni<0": "经营现金流/净利<0",
                                "accruals<-10": "应计质量差",
                                "roe<0": "ROE<0", "roe<-30": "ROE<-30%"}[f])
    if r.get("fwd_stale") or r.get("fwd_stale_soft"):
        reasons.append("卖方预测陈旧")
    if r.get("extreme_review_flags"):
        reasons.append("极端增速待核")
    return reasons


def rate(total, r=None):
    """唯一评级判据 → (rating, advice, review_required)。

    参数 total: 百分制总分（已由唯一内核算出）；
          r: 行 dict（供红旗判定；可为 None → 不触发复核）。
    """
    if not _is_num(total):
        total = 0.0
    t = float(total)
    if t >= 85:
        rating = "S"
    elif t >= 65:
        rating = "A"
    elif t >= 45:
        rating = "B"
    elif t >= 25:
        rating = "C"
    else:
        rating = "D"
    reasons = review_reasons(r)
    advice = _RESEARCH_ADVICE[rating]
    if reasons:
        advice = f"{_REVIEW_PREFIX}（{'、'.join(reasons)}）；{advice}"
    return rating, advice, bool(reasons)


def regrade_advice(r, rating=None):
    """供 gen_report 在分位评级二次覆盖后重算 advice（保留 rating 字母原样）。

    ⚠️ 不再用「advice == 逢低加仓，重点关注」判断是否需要差异化覆盖——
       旧文案已下线，改由本函数统一生成；AI 自定义 advice（非本模块口径）保留。
    """
    if not isinstance(r, dict):
        return ""
    rt = rating or r.get("rating") or "B"
    if rt not in _RESEARCH_ADVICE:
        rt = "B"
    reasons = review_reasons(r)
    advice = _RESEARCH_ADVICE[rt]
    if reasons:
        advice = f"{_REVIEW_PREFIX}（{'、'.join(reasons)}）；{advice}"
    return advice
