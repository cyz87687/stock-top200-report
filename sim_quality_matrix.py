# -*- coding: utf-8 -*-
"""质量维逐项修复的精确分离测算（只读）。

上一轮发现：同时做「去 ocfg」+「组内 rank_z」会互相抵消
（rank_z 压缩极端值 → 粤桂相对位置回升）。
本脚本按 2×2 因子设计分离变量，找出真正有效的组合。

因子：
  A  ocfg：留在组内 / 移出组内（语义：增速≠质量水平）
  B  组内合成：winsor 原始均值 / 逐子因子 rank_z 均值
  C  应计门槛：绝对 −10 / 增速档内最差 20%（成长中性）

判据：粤桂 quality 应低于旭创（旭创 ROE/ROIC/ROA 全面领先）。
"""
import itertools
import json
import os
import statistics

import fund_split as F
import quality_normalize as QN
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"
Q_G_W = F.Q_G_W
G_FULL = F.Q_GROUPS
G_NO_OCFG = {"资本回报": ["roe", "roic", "roa"],
             "现金流与盈余质量": ["ocf_ni", "sales_cash", "accruals"],
             "稳健与风控": ["profit_vol", "gm_vol", "debt", "gw"]}
PAIR = ("000833", "300308")


def c6of(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c


scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
rows = scored["results"]
as_of = scored.get("date") or DATE
em = F.load_em_cache()
subs = {}
for r in rows:
    code = c6of(r)
    ind = em.get(code)
    if not ind:
        continue
    periods = sorted({p for dd in ind.values() for p in dd}, reverse=True)
    P = F.pit_period(periods, as_of)
    if P:
        subs[code] = F.sub_factors_pit(ind, P)
codes = list(subs)
BND = F.winsor_bounds([subs[c] for c in codes], F.QUAL_SUBS)
NAME = {c6of(r): r.get("name") for r in rows}
SCORED = {c6of(r): r for r in rows}
wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
W = {k: v for k, v in wj["weights"].items() if v > 0}
DM = wj["dim_max"]

Z = {m: QN.standardize_column([subs[c].get(m) for c in codes], "rank_z")
     for m in F.QUAL_SUBS}
IDX = {c: i for i, c in enumerate(codes)}


def rank10(raw):
    present = [c for c, v in raw.items() if F._is_num(v)]
    rp = F.rank_pct([raw[c] for c in present])
    return {c: round(p * 10.0, 2) for c, p in zip(present, rp)}


def q_clip(c, groups):
    num = den = 0.0
    for g, mem in groups.items():
        vs = []
        for m in mem:
            v = subs[c].get(m)
            if not F._is_num(v):
                continue
            if m in BND:
                v = max(BND[m][0], min(BND[m][1], float(v)))
            vs.append(float(v))
        if not vs:
            continue
        w = Q_G_W.get(g, 1.0)
        num += w * (sum(vs) / len(vs))
        den += w
    return num / den if den > 0 else None


def q_z(c, groups):
    i = IDX[c]
    num = den = 0.0
    for g, mem in groups.items():
        vals = [Z[m][i][0] for m in mem if Z[m][i][1]]
        if not vals:
            continue
        w = Q_G_W.get(g, 1.0)
        num += w * (sum(vals) / len(vals))
        den += w
    return num / den if den > 0 else None


# 成长档内应计分位
def accr_pct_by_growth():
    rev = {c: subs[c].get("revg") for c in codes if F._is_num(subs[c].get("revg"))}
    order = sorted(rev, key=lambda c: rev[c])
    n = len(order)
    bucket = {c: min(9, int(i * 10 / n)) for i, c in enumerate(order)}
    pct = {}
    for b in range(10):
        mem = [c for c in order if bucket[c] == b and F._is_num(subs[c].get("accruals"))]
        if len(mem) < 5:
            continue
        mem.sort(key=lambda c: subs[c]["accruals"])
        for k, c in enumerate(mem):
            pct[c] = k / (len(mem) - 1)
    return pct


ACCR_PCT = accr_pct_by_growth()


def apply_pen(c, q, accr_mode):
    if not isinstance(q, (int, float)):
        return q, []
    s = subs.get(c) or {}
    pen, fl = 0.0, []
    ocf_ni, accr, roe = s.get("ocf_ni"), s.get("accruals"), s.get("roe")
    if F._is_num(ocf_ni) and ocf_ni < 0:
        pen += 2.0
        fl.append("ocf_ni<0")
    hit_accr = False
    if accr_mode == "abs":
        hit_accr = F._is_num(accr) and accr < -10
    else:
        p = ACCR_PCT.get(c)
        hit_accr = p is not None and p <= 0.20
    if hit_accr:
        pen += 1.5
        fl.append("accruals_bad")
    if F._is_num(roe) and roe < 0:
        pen += 1.5
        fl.append("roe<0")
        if roe < -30:
            pen += 1.0
            fl.append("roe<-30")
    return (max(0.0, q - pen) if pen else q), fl


def total_with(c, newq):
    r = SCORED[c]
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
    return float(tot)


COMBOS = []
for ocfg in ("keep", "drop"):
    for synth in ("clip", "z"):
        for accr in ("abs", "gn"):
            COMBOS.append((ocfg, synth, accr))

base_rank = None
out = []
for ocfg, synth, accr in COMBOS:
    G = G_FULL if ocfg == "keep" else G_NO_OCFG
    qfn = (lambda c, G=G: q_clip(c, G)) if synth == "clip" else (lambda c, G=G: q_z(c, G))
    qmap = rank10({c: qfn(c) for c in codes})
    adj, flags = {}, {}
    for c, q in qmap.items():
        adj[c], flags[c] = apply_pen(c, q, accr)
    tot = {c: total_with(c, adj[c]) for c in adj}
    order = sorted(tot.items(), key=lambda kv: -kv[1])
    rank = {c: i + 1 for i, (c, _) in enumerate(order)}
    if base_rank is None:
        base_rank = rank
    inter = len(set([c for c, _ in order[:20]]))
    drift = statistics.mean(abs(rank[c] - base_rank[c]) for c in base_rank if c in rank)
    out.append({
        "ocfg": ocfg, "synth": synth, "accr": accr,
        "q_gy": adj["000833"], "q_zx": adj["300308"],
        "T_gy": tot["000833"], "T_zx": tot["300308"],
        "r_gy": rank["000833"], "r_zx": rank["300308"],
        "drift": drift, "order": order,
    })

print("=" * 112)
print(f"{'ocfg':6s} {'组内合成':10s} {'应计门槛':10s} {'粤桂q':>7s} {'旭创q':>7s} {'q差':>7s} "
      f"{'判据':>6s} {'粤桂T':>7s} {'旭创T':>7s} {'粤桂#':>6s} {'旭创#':>6s} {'漂移':>6s}")
print("=" * 112)
for r in out:
    ok = "✅" if r["q_gy"] < r["q_zx"] else "❌"
    print(f"{r['ocfg']:6s} {r['synth']:10s} {r['accr']:10s} "
          f"{r['q_gy']:7.2f} {r['q_zx']:7.2f} {r['q_gy']-r['q_zx']:+7.2f} {ok:>6s} "
          f"{r['T_gy']:7.2f} {r['T_zx']:7.2f} {r['r_gy']:6d} {r['r_zx']:6d} {r['drift']:6.1f}")

print("\n" + "=" * 112)
print("推荐组合的 Top12（drop + clip + gn）:")
cand = [r for r in out if r["ocfg"] == "drop" and r["synth"] == "clip" and r["accr"] == "gn"]
if cand:
    for i, (c, v) in enumerate(cand[0]["order"][:12]):
        print(f"  {i+1:2d}. {NAME.get(c):8s} {c}  {v:.2f}")

print("\n" + "=" * 112)
print("最小改动对照：仅移出 ocfg（keep 削顶 + 绝对门槛）:")
c1 = [r for r in out if r["ocfg"] == "drop" and r["synth"] == "clip" and r["accr"] == "abs"][0]
print(f"  粤桂 q={c1['q_gy']:.2f} 旭创 q={c1['q_zx']:.2f} 差={c1['q_gy']-c1['q_zx']:+.2f} → "
      f"{'✅ 已纠正' if c1['q_gy'] < c1['q_zx'] else '❌ 仍异常'}")
print(f"  粤桂 total={c1['T_gy']:.2f}(#{c1['r_gy']})  旭创 total={c1['T_zx']:.2f}(#{c1['r_zx']})")
print(f"  相对现行平均位次漂移 {c1['drift']:.1f}")

# ocfg 语义与量纲披露
ocf_vals = sorted(float(s["ocfg"]) for s in subs.values() if F._is_num(s.get("ocfg")))
print("\n" + "=" * 112)
print(f"ocfg 语义：每股经营现金流 (本期/去年同期 − 1)×100 —— 增速指标，非水平指标")
print(f"覆盖 {len(ocf_vals)}/{len(codes)}={len(ocf_vals)/len(codes):.1%}；"
      f"中位 {statistics.median(ocf_vals):.1f}%；P1 {ocf_vals[int(0.01*len(ocf_vals))]:.0f}% "
      f"P99 {ocf_vals[int(0.99*len(ocf_vals))-1]:.0f}%")
print(f"对比 roe 中位 {statistics.median([float(s['roe']) for s in subs.values() if F._is_num(s.get('roe'))]):.2f}%")
print(f"\n粤桂 ocfg={subs['000833'].get('ocfg'):.1f}% 旭创={subs['300308'].get('ocfg'):.1f}%")
print(f"  → 粤桂硫酸/硫精矿涨价周期，每股经营现金流同比 +137% 属景气兑现，非质量改善")