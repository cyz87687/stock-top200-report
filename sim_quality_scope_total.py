# -*- coding: utf-8 -*-
"""质量维方案测算：四方案对 quality → total → Top20 的影响（只读）。

背景：粤桂股份 score_quality 9.40 > 中际旭创 9.23（扣分后 7.73）。
根因：质量组「现金流与盈余质量」混入 ocfg（每股经营现金流**同比增速**），
      粤桂 137.18 vs 旭创 38.49 → 组均值 33.868 vs 6.642，
      ocfg 单项对 q_raw 贡献 13.7 vs 3.85（差 9.9 分），压过资本回报组
      （旭创 34.8 vs 粤桂 20.1，仅差 14.7×0.4=5.9 分）。

方案：
  BASE 现行：winsor + 组均值，含 ocfg
  B    移除 ocfg（语义修正：增速≠质量水平）
  C    组内逐子因子 rank_z 后等权（修量纲，保留 ocfg）
  BC   B + C（推荐候选）
"""
import json
import os
import statistics

import fund_split as F
import quality_normalize as QN
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"
Q_G_W = F.Q_G_W
GROUPS_FULL = F.Q_GROUPS
GROUPS_NO_OCFG = {"资本回报": ["roe", "roic", "roa"],
                  "现金流与盈余质量": ["ocf_ni", "sales_cash", "accruals"],
                  "稳健与风控": ["profit_vol", "gm_vol", "debt", "gw"]}
WATCH = {"000833": "粤桂股份", "300308": "中际旭创"}


def c6of(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c


def load_all():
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
    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    w = {k: v for k, v in wj["weights"].items() if v > 0}
    return rows, subs, as_of, w, wj["dim_max"]


def rank10(raw_map):
    present = [c for c, v in raw_map.items() if F._is_num(v)]
    if len(present) < 5:
        return {}
    rp = F.rank_pct([raw_map[c] for c in present])
    return {c: round(p * 10.0, 2) for c, p in zip(present, rp)}


rows, subs, as_of, W, DM = load_all()
codes = list(subs)
BND = F.winsor_bounds([subs[c] for c in codes], F.QUAL_SUBS)


def fam_clip(s, groups):
    num = den = 0.0
    for g, mem in groups.items():
        vs = []
        for m in mem:
            v = s.get(m)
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


Z = {m: QN.standardize_column([subs[c].get(m) for c in codes], "rank_z")
     for m in F.QUAL_SUBS}


def fam_z(i, groups):
    num = den = 0.0
    for g, mem in groups.items():
        vals = [Z[m][i][0] for m in mem if Z[m][i][1]]
        if not vals:
            continue
        w = Q_G_W.get(g, 1.0)
        num += w * (sum(vals) / len(vals))
        den += w
    return num / den if den > 0 else None


BASE = rank10({c: fam_clip(subs[c], GROUPS_FULL) for c in codes})
B = rank10({c: fam_clip(subs[c], GROUPS_NO_OCFG) for c in codes})
C = rank10({c: fam_z(i, GROUPS_FULL) for i, c in enumerate(codes)})
BC = rank10({c: fam_z(i, GROUPS_NO_OCFG) for i, c in enumerate(codes)})

# ── 复现 step2 的质量扣分（现金红旗 + ROE<0）────────────────
SCORED = {c6of(r): r for r in rows}


def apply_penalty(c, q):
    if not isinstance(q, (int, float)):
        return q, []
    s = subs.get(c) or {}
    pen, fl = 0.0, []
    ocf_ni, accr = s.get("ocf_ni"), s.get("accruals")
    if F._is_num(ocf_ni) and ocf_ni < 0:
        pen += 2.0
        fl.append("ocf_ni<0")
    if F._is_num(accr) and accr < -10:
        pen += 1.5
        fl.append("accruals<-10")
    roe = s.get("roe")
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


def evaluate(name, QMAP):
    adj = {}
    for c, q in QMAP.items():
        adj[c], _ = apply_penalty(c, q)
    tot = {}
    for r in rows:
        c = c6of(r)
        if c in adj:
            tot[c] = total_with(c, adj[c])
    order = sorted(tot.items(), key=lambda kv: -kv[1])
    rank = {c: i + 1 for i, (c, _) in enumerate(order)}
    name_map = {c6of(r): r.get("name") for r in rows}
    gy, zx = adj.get("000833"), adj.get("300308")
    print(f"\n{'='*74}\n{name}")
    print(f"  quality 粤桂(adj)={gy} 旭创(adj)={zx}  差={gy - zx:+.2f}")
    print(f"  total   粤桂={tot.get('000833'):.2f}(#{rank.get('000833')})  "
          f"旭创={tot.get('300308'):.2f}(#{rank.get('300308')})")
    print("  Top10: " + " | ".join(
        f"{i+1}.{name_map.get(c)}({v:.2f})" for i, (c, v) in enumerate(order[:10])))
    return {"adj": adj, "tot": tot, "rank": rank, "order": order}


res = {}
for nm, QM in (("BASE 现行", BASE), ("B 移除ocfg", B),
               ("C 组内rank_z", C), ("BC 移除ocfg+rank_z", BC)):
    res[nm] = evaluate(nm, QM)

# ── 与现行的位次漂移与 Top20 重合 ──────────────────────────
base_order = [c for c, _ in res["BASE 现行"]["order"]]
base_rank = res["BASE 现行"]["rank"]
print(f"\n{'='*74}\n相对现行的稳定性")
print(f"{'方案':24s} {'Top20重合':>9s} {'平均位次漂移':>12s} {'粤桂位次':>9s} {'旭创位次':>9s}")
for nm in ("B 移除ocfg", "C 组内rank_z", "BC 移除ocfg+rank_z"):
    rk = res[nm]["rank"]
    inter = len(set(base_order[:20]) & set(c for c, _ in res[nm]["order"][:20]))
    drift = statistics.mean(abs(rk[c] - base_rank[c]) for c in base_rank if c in rk)
    print(f"{nm:24s} {inter:9d} {drift:12.1f} {rk.get('000833'):9d} {rk.get('300308'):9d}")

# ── ocfg 覆盖率与量纲（披露用）────────────────────────────
ocf_vals = [float(s["ocfg"]) for s in subs.values() if F._is_num(s.get("ocfg"))]
print(f"\nocfg 覆盖 {len(ocf_vals)}/{len(codes)} = {len(ocf_vals)/len(codes):.1%}；"
      f"中位 {statistics.median(ocf_vals):.2f}%  极值 [{min(ocf_vals):.0f}, {max(ocf_vals):.0f}]%")
print(f"winsor 1%~99% = {tuple(round(x,1) for x in BND['ocfg'])}；"
      f"累计口径（Q3 为年初至今），同比天然含低基数效应 → 周期景气期极易极值。")