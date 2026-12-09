# -*- coding: utf-8 -*-
"""质量维选项 1+2c 新口径 Top20 测算与逐股核查（只读，不改生产）。

口径变更（相对 v5.5 现行）：
  M1  ocfg 移出「现金流与盈余质量」组（保留在 QUAL_SUBS 留痕，不参与合成分）
      → 质量三组变为：资本回报 roe/roic/roa
                      现金流与盈余质量 ocf_ni/sales_cash
                      稳健与风控 profit_vol/gm_vol/debt/gw
  M2  accruals<−10 由「扣 1.5 分」降级为「标记不扣分」

不变项：
  · 权重与 v5.5 完全一致（score_quality 仍 0.15，8 生效维，Σ=1.00）
  · winsor 1%/99% 截面截断保留
  · 组权重 Q_G_W = 0.4 / 0.4 / 0.2
  · ocf_ni<0 扣 2.0、roe<0 扣 1.5、roe<−30 再扣 1.0 三道红旗保留
  · scale_calc.composite_total missing_rule=structural 不变
"""
import json
import os
import statistics

import fund_split as F
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"

# ── 新口径质量三组 ─────────────────────────────────────────
Q_GROUPS_NEW = {
    "资本回报": ["roe", "roic", "roa"],
    "现金流与盈余质量": ["ocf_ni", "sales_cash"],
    "稳健与风控": ["profit_vol", "gm_vol", "debt", "gw"],
}
Q_G_W = F.Q_G_W

# 质量分五档解释表（用于核查可读性）
def grade(q):
    if q is None:
        return "缺"
    if q >= 9.5:
        return "极优"
    if q >= 8.0:
        return "优"
    if q >= 6.0:
        return "良"
    if q >= 4.0:
        return "中"
    return "差"


def c6of(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c


def main():
    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    rows = scored["results"]
    as_of = scored.get("date") or DATE
    em = F.load_em_cache()
    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    W = {k: v for k, v in wj["weights"].items() if v > 0}
    DM = wj["dim_max"]

    # ── 逐股取 PIT 子因子 ─────────────────────────────────
    subs, periods = {}, {}
    for r in rows:
        code = c6of(r)
        ind = em.get(code)
        if not ind:
            continue
        pd = sorted({p for dd in ind.values() for p in dd}, reverse=True)
        P = F.pit_period(pd, as_of)
        if P:
            subs[code] = F.sub_factors_pit(ind, P)
            periods[code] = P
    codes = list(subs)
    BND = F.winsor_bounds([subs[c] for c in codes], F.QUAL_SUBS)
    print(f"池内 {len(codes)} 只；PIT 报告期 {sorted(set(periods.values()))}")
    print(f"8 生效维 {sorted(W)}  Σ={sum(W.values()):.2f}  version={wj['version']}")

    # ── 新口径 q_raw ──────────────────────────────────────
    def q_raw(c):
        num = den = 0.0
        for g, mem in Q_GROUPS_NEW.items():
            vs = []
            for m in mem:
                v = subs[c].get(m)
                if not F._is_num(v):
                    continue
                if m in BND:
                    lo, hi = BND[m]
                    v = max(lo, min(hi, float(v)))
                vs.append(float(v))
            if not vs:
                continue
            w = Q_G_W.get(g, 1.0)
            num += w * (sum(vs) / len(vs))
            den += w
        return num / den if den > 0 else None

    raw = {c: q_raw(c) for c in codes}
    present = [c for c in raw if F._is_num(raw[c])]
    rp = F.rank_pct([raw[c] for c in present])
    QNEW = {c: round(p * 10.0, 2) for c, p in zip(present, rp)}

    # ── 扣分（M2：accruals 只标记）────────────────────────
    def apply_pen(c, q):
        if not isinstance(q, (int, float)):
            return q, []
        s = subs.get(c) or {}
        pen, flags = 0.0, []
        ocf_ni = s.get("ocf_ni")
        if F._is_num(ocf_ni) and ocf_ni < 0:
            pen += 2.0
            flags.append("ocf_ni<0")
        accr = s.get("accruals")
        if F._is_num(accr) and accr < -10:
            flags.append("accruals<-10(仅标记)")   # M2：不扣分
        roe = s.get("roe")
        if F._is_num(roe) and roe < 0:
            pen += 1.5
            flags.append("roe<0")
            if roe < -30:
                pen += 1.0
                flags.append("roe<-30")
        return (max(0.0, q - pen) if pen else q), flags

    QADJ, QFLAG = {}, {}
    for c, q in QNEW.items():
        QADJ[c], QFLAG[c] = apply_pen(c, q)

    # ── total 重算 ────────────────────────────────────────
    SC = {c6of(r): r for r in rows}

    def total_with(c, newq):
        r = SC[c]
        mr = dict(r.get("missing_reason") or {})
        parts = []
        for k, wt in W.items():
            v = newq if k == "score_quality" else r.get(k)
            parts.append((k, v, wt))
            if v is None:
                mr.setdefault(k, "data")
            else:
                mr.pop(k, None)
        tot, _ = scale_calc.composite_total(parts, DM, weights=W,
                                            missing_rule="structural", missing_reason=mr)
        return float(tot), mr

    TN, MR = {}, {}
    for c in QADJ:
        TN[c], MR[c] = total_with(c, QADJ[c])

    order = sorted(TN.items(), key=lambda kv: -kv[1])
    rank = {c: i + 1 for i, (c, _) in enumerate(order)}

    BASE = {c6of(r): r.get("total") for r in rows}
    border = sorted([(c, v) for c, v in BASE.items() if isinstance(v, (int, float))],
                    key=lambda kv: -kv[1])
    brank = {c: i + 1 for i, (c, _) in enumerate(border)}
    NAME = {c6of(r): r.get("name") for r in rows}

    # ── 自洽性校验：现行 quality 下重算是否等于 scored.total ──
    def total_with_q(c, q):
        r = SC[c]
        mr = dict(r.get("missing_reason") or {})
        parts = []
        for k, wt in W.items():
            v = q if k == "score_quality" else r.get(k)
            parts.append((k, v, wt))
            if v is None:
                mr.setdefault(k, "data")
            else:
                mr.pop(k, None)
        tot, _ = scale_calc.composite_total(parts, DM, weights=W,
                                            missing_rule="structural", missing_reason=mr)
        return float(tot)

    print("\n" + "=" * 100)
    print("【自洽性校验】用 scored 原样字段重算 total vs scored.total（应 0 误差）")
    bad = 0
    mx = 0.0
    for r in rows:
        c = c6of(r)
        if not isinstance(r.get("total"), (int, float)):
            continue
        t = total_with_q(c, r.get("score_quality"))
        d = abs(t - r["total"])
        mx = max(mx, d)
        if d > 0.011:
            bad += 1
    print(f"  不一致 {bad}/{len(rows)}  maxabs {mx:.4f}  → {'✅ 通过' if bad == 0 else '❌ 失败'}")

    # ── 新 Top20 ──────────────────────────────────────────
    print("\n" + "=" * 100)
    print("选项 1+2c 新口径 Top20")
    print("=" * 100)
    hdr = (f"{'名':>3} {'代码':8s} {'名称':10s} {'total':>7s} {'原#':>4s} {'Δ':>4s} "
           f"{'质量':>6s} {'原质量':>7s} {'增长':>6s} {'估值':>6s} {'龙头':>6s} {'小市值':>6s} {'资金':>6s}")
    print(hdr)
    print("-" * 100)
    for i, (c, t) in enumerate(order[:20]):
        oq = SC[c].get("score_quality")
        d = brank.get(c, 999) - rank[c]
        print(f"{i+1:3d} {c:8s} {NAME.get(c, '?'):10s} {t:7.2f} {brank.get(c, 0):4d} "
              f"{d:+4d} {QADJ[c]:6.2f} {oq:7.2f} "
              f"{SC[c].get('score_growth') or 0:6.2f} {SC[c].get('score_ep') or 0:6.2f} "
              f"{SC[c].get('score_dominant') or 0:6.2f} {SC[c].get('score_size') or 0:6.2f} "
              f"{SC[c].get('score_fund') or 0:6.2f}")

    # ── 关键标的对照 ──────────────────────────────────────
    print("\n" + "=" * 100)
    print("关键标的核查")
    for c in ("300308", "000833", "300502"):
        if c not in QADJ:
            continue
        s = subs.get(c, {})
        print(f"\n{c} {NAME.get(c)}: total {BASE[c]:.2f}(#{brank.get(c)}) → {TN[c]:.2f}(#{rank[c]})")
        print(f"  质量 {SC[c].get('score_quality')} → {QADJ[c]:.2f}"
              f"   标记 {QFLAG.get(c) or '无'}")
        print(f"  roe={s.get('roe')} roic={s.get('roic')} roa={s.get('roa')}")
        print(f"  ocf_ni={s.get('ocf_ni')} sales_cash={s.get('sales_cash')} "
              f"accruals={s.get('accruals')} ocfg(已移出)={s.get('ocfg')}")

    # ── 稳定性 ────────────────────────────────────────────
    inter = len(set(c for c, _ in order[:20]) & set(c for c, _ in border[:20]))
    drift = statistics.mean(abs(rank[c] - brank[c]) for c in rank if c in brank)
    print("\n" + "=" * 100)
    print(f"稳定性：Top20 重合 {inter}/20；全池平均位次漂移 {drift:.1f}")
    top50 = len(set(c for c, _ in order[:50]) & set(c for c, _ in border[:50]))
    print(f"        Top50 重合 {top50}/50；Top100 重合 "
          f"{len(set(c for c, _ in order[:100]) & set(c for c, _ in border[:100]))}/100")

    # ── 质量分分布对照 ────────────────────────────────────
    print("\n" + "=" * 100)
    print("质量分分布变化")
    oldq = [SC[c]["score_quality"] for c in QADJ if isinstance(SC[c].get("score_quality"), (int, float))]
    newq = list(QADJ.values())
    for nm, arr in (("现行", oldq), ("新口径", newq)):
        print(f"  {nm:6s} n={len(arr)} 均值={statistics.mean(arr):.2f} "
              f"中位={statistics.median(arr):.2f} 最小={min(arr):.2f} 最大={max(arr):.2f} "
              f"≥9.5占比={sum(1 for x in arr if x >= 9.5)/len(arr):.1%}")

    # ── 高ROE低质量分的异常识别（核查项）──────────────────
    print("\n" + "=" * 100)
    print("核查：资本回报全池前 10% 但质量分低于中位的个股（口径残留风险）")
    roes = [(c, subs[c].get("roe")) for c in codes if F._is_num(subs[c].get("roe"))]
    roes.sort(key=lambda kv: -kv[1])
    p90 = roes[int(len(roes) * 0.10)][1]
    med = statistics.median(newq)
    anom = []
    for c, rv in roes:
        if rv < p90:
            break
        if c in QADJ and QADJ[c] < med:
            anom.append((c, NAME.get(c), rv, QADJ[c], rank.get(c)))
    print(f"  ROE P90 阈值 = {p90:.2f}%；质量分中位 = {med:.2f}")
    if anom:
        for c, nm, rv, q, rk in anom[:15]:
            print(f"    {c} {nm:10s} ROE={rv:6.2f}% 质量={q:5.2f} 名次=#{rk}")
    else:
        print("    无（✅ 高资本回报股不再被质量分误压）")

    # ── accruals 标记清单规模 ─────────────────────────────
    n_flag = sum(1 for c in codes if F._is_num(subs[c].get("accruals")) and subs[c]["accruals"] < -10)
    print(f"\naccruals<-10 降级为标记：涉及 {n_flag} 只（{n_flag/len(codes):.1%}）")

    # ── 落盘 ─────────────────────────────────────────────
    out = {
        "date": DATE,
        "basis": "top200_scored_2026-12-08.json",
        "scheme": "option1+2c: ocfg removed from quality group; accruals<-10 downgraded to flag",
        "weights_version": wj["version"],
        "top20": [{"rank": i + 1, "code": c, "name": NAME.get(c), "total": round(t, 2),
                   "quality_new": QADJ[c], "quality_old": SC[c].get("score_quality"),
                   "rank_old": brank.get(c), "flags": QFLAG.get(c, [])}
                  for i, (c, t) in enumerate(order[:20])],
        "all_total": {c: round(v, 2) for c, v in TN.items()},
        "all_quality_new": {c: v for c, v in QADJ.items()},
        "stability": {"top20_overlap": inter, "mean_drift": round(drift, 2),
                      "top50_overlap": top50},
        "accruals_flag_n": n_flag,
    }
    with open(os.path.join(HERE, "reports", "_quality_opt1_2c_2026-12-08.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"\n已落盘 reports/_quality_opt1_2c_2026-12-08.json")


if __name__ == "__main__":
    main()