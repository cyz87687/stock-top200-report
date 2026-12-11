#!/usr/bin/env python3
"""盈利高位披露（方案 C）—— 判据唯一实现。

老大 2026-12-10 裁决「做方案 C」：只提示、不改分。

边界（硬约束）：
  · 只读诊断，不写任何 score_* / total，不进 factor_weights、IC 面板或回测；
  · 不修改 q_groups / quality_caliber 等既有 scored 字段；
  · 报告层调用本模块现算并注入展示字段 `peak_cycle`，缺失即不展示。

判据（均由 2026-12-10 离线测算定档，写死在常量里，禁止各处另写阈值）：
  gm_cv      = 最近 10 期年报毛利率的变异系数（总体标准差 / |均值|），有效期数 >=5 且 |均值| > 0.5；
               度量「价格驱动 vs 需求驱动」：CV 高 = 毛利率大起大落 = 强周期。
  peak_ratio = 当前 PIT 报告期 ROE / 历史同报告期最高 ROE（排除当期、仅已披露），
               历史有效期数 >=3 且历史峰值 > 0；度量「当期盈利相对自身历史的位置」。
  hit        = gm_cv > 0.25 且 peak_ratio > 1.5。

离线 IC 检验结论（h=20，82 个截面抽样，2026-12-10）：
  gmcv t=+0.55 / peak t=−0.79 / both t=−1.36，均未过门槛
  ⇒ 本模块**不得**被用于打分、加权或择时。若未来要启用，须先补原始子因子面板并重做 IC 检验。
"""

from __future__ import annotations

import statistics as _st

# ── 唯一阈值入口 ─────────────────────────────────────────────────────────────
GM_CV_MIN = 0.25
PEAK_RATIO_MIN = 1.5
GM_MIN_N = 5
GM_LOOKBACK = 10
PEAK_MIN_N = 3

# 离线未过门槛的实证记录（仅用于披露文案，禁作打分依据）
OFFLINE_IC_NOTE = (
    "离线 h=20 检验（82 截面抽样）：毛利率CV t=+0.55、峰位比 t=−0.79、"
    "两者组合 t=−1.36，均未过门槛，故只提示不打分"
)


def _num(v):
    return isinstance(v, (int, float)) and v == v


def _plain(code):
    return str(code or "").replace("sh", "").replace("sz", "").replace("bj", "")


def compute_one(code, as_of, em, fs):
    """单只股票诊断。返回 dict；任何一步数据不足都返回 hit=False 并写明 reason。"""
    out = {
        "gm_cv": None, "gm_n": 0, "gm_span": None,
        "peak_ratio": None, "cur_roe": None, "peak_roe": None, "peak_n": 0,
        "hit": False, "reason": "data_missing",
    }
    c = _plain(code)
    ind = em.get(c)
    if not ind:
        return out

    # ── 1) 毛利率历史变异系数（年报，PIT 截断，最多 10 期）─────────────────
    gm = ind.get("毛利率") or {}
    ann_gm = [
        v for p, v in sorted(gm.items(), reverse=True)
        if p[4:] == "1231" and _num(v)
        and (fs.disclosure_date(p) or "9999") <= as_of
    ][:GM_LOOKBACK]
    out["gm_n"] = len(ann_gm)
    if len(ann_gm) >= GM_MIN_N:
        _m = _st.mean(ann_gm)
        if abs(_m) > 0.5:
            out["gm_cv"] = _st.pstdev(ann_gm) / abs(_m)
            out["gm_span"] = max(ann_gm) - min(ann_gm)

    # ── 2) 峰位比：当前 PIT ROE ÷ 历史同报告期最高（排除当期）──────────────
    roe = ind.get("净资产收益率(ROE)") or {}
    pds = sorted({p for p in roe}, reverse=True)
    P = fs.pit_period(pds, as_of)
    if P:
        cur = roe.get(P)
        md = P[4:]
        hist = [
            v for p, v in roe.items()
            if p[4:] == md and p != P and _num(v)
            and (fs.disclosure_date(p) or "9999") <= (fs.disclosure_date(P) or "9999")
        ]
        out["peak_n"] = len(hist)
        if _num(cur) and len(hist) >= PEAK_MIN_N:
            mx = max(hist)
            if mx > 0:
                out["cur_roe"] = cur
                out["peak_roe"] = mx
                out["peak_ratio"] = cur / mx

    # ── 3) 组合判据（唯一实现）──────────────────────────────────────────────
    if out["gm_cv"] is None:
        out["reason"] = "gm_insufficient"
    elif out["peak_ratio"] is None:
        out["reason"] = "roe_insufficient"
    elif out["gm_cv"] > GM_CV_MIN and out["peak_ratio"] > PEAK_RATIO_MIN:
        out["reason"] = "peak_cycle"
        out["hit"] = True
    else:
        out["reason"] = "not_triggered"
    return out


def compute_flags(codes, as_of, em=None, fs=None):
    """批量诊断。codes 可含 sh/sz/bj 前缀；返回以**原 code**为键的 dict。"""
    if fs is None:
        import fund_split as _fs
        fs = _fs
    if em is None:
        em = fs.load_em_cache()
    as_of = str(as_of)[:10]
    res = {}
    for code in codes:
        f = compute_one(code, as_of, em, fs)
        # 原代码为空时跳过，避免污染字典
        if code:
            res[code] = f
    return res


def hits(flags):
    """命中的 (code, flag) 列表，按峰位比降序。"""
    return sorted(
        [(c, f) for c, f in flags.items() if f.get("hit")],
        key=lambda x: -(x[1].get("peak_ratio") or 0),
    )
