# -*- coding: utf-8 -*-
"""质量维优化方案终版测算（只读，不改生产）。

三层已证缺陷：
  L1 ocfg（每股经营现金流**同比增速**）混入「现金流与盈余质量」水平组
     → 单项贡献 粤桂 13.72 / 旭创 3.85，占粤桂 q_raw 的 74.5%。
  L2 winsor 1%/99% 削顶 + 组内原始量纲均值
     → 量纲跨 4 个数量级（ocfg ±19316% / ocf_ni ±598 倍 / roe 百分数）
       头部真实优质公司被削平（旭创 ROA 31.86→26.85，−18.7%），头部无区分。
  L3 accruals<−10 绝对门槛
     → 命中 143/1843=7.8%，命中组营收增速中位 36.9% vs 全池 11.0%（3.35 倍）
       对高增长系统性惩罚；旭创 −12.40 被罚 1.5，粤桂 −2.70 不罚。

本脚本对比 P0~P4 四种口径，输出 quality 排序、total、Top20、复核名单变化。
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
Q_G_W_ALT = {"资本回报": 0.5, "现金流与盈余质量": 0.3, "稳健与风控": 0.2}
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


def rank10(raw):
    present = [c for c, v in raw.items() if F._is_num(v)]
    rp = F.rank_pct([raw[c] for c in present])
    return {c: round(p * 10.0, 2) for c, p in zip(present, rp)}


Z = {m: QN.standardize_column([subs[c].get(m) for c in codes], "rank_z")
     for m in F.QUAL_SUBS}
IDX = {c: i for i, c in enumerate(codes)}


def q_clip(c, groups, gw):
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
        w = gw.get(g, 1.0)
        num += w * (sum(vs) / len(vs))
        den += w
    return num / den if den > 0 else None


def q_z(c, groups, gw):
    i = IDX[c]
    num = den = 0.0
    for g, mem in groups.items():
        vals = [Z[m][i][0] for m in mem if Z[m][i][1]]
        if not vals:
            continue
        w = gw.get(g, 1.0)
        num += w * (sum(vals) / len(vals))
        den += w
    return num / den if den > 0 else None


# ── 应计罚分的两种口径 ─────────────────────────────────────
def pen_absolute(s):
    accr = s.get("accruals")
    if F._is_num(accr) and accr < -10:
        return 1.5, "accruals<-10"
    return 0.0, None


# 同增速档内应计分位（成长中性）：按 revg 十档，档内取应计最差 20%
def build_growth_buckets():
    rev = {c: subs[c].get("revg") for c in codes if F._is_num(subs[c].get("revg"))}
    order = sorted(rev, key=lambda c: rev[c])
    n = len(order)
    bucket = {}
    for i, c in enumerate(order):
        bucket[c] = min(9, int(i * 10 / n))
    # 档内应计分位（0=最差）
    pct = {}
    for b in range(10):
        members = [c for c in order if bucket[c] == b
                   and F._is_num(subs[c].get("accruals"))]
        if len(members) < 5:
            continue
        vals = sorted(members, key=lambda c: subs[c]["accruals"])
        for k, c in enumerate(vals):
            pct[c] = k / (len(vals) - 1)
    return bucket, pct


BUCKET, ACCR_PCT = build_growth_buckets()


def pen_growth_neutral(s, c):
    p = ACCR_PCT.get(c)
    if p is not None and p <= 0.20:
        return 1.5, "accruals_grp_p20"
    return 0.0, None


def apply_penalty(c, q, pen_fn):
    if not isinstance(q, (int, float)):
        return q, []
    s = subs.get(c) or {}
    pen, fl = 0.0, []
    ocf_ni = s.get("ocf_ni")
    if F._is_num(ocf_ni) and ocf_ni < 0:
        pen += 2.0
        fl.append("ocf_ni<0")
    if pen_fn == "abs":
        p, f = pen_absolute(s)
    else:
        p, f = pen_growth_neutral(s, c)
    if p:
        pen += p
        fl.append(f)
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


PLANS = [
    ("P0 现行", lambda c: q_clip(c, G_FULL, Q_G_W), "abs"),
    ("P1 去ocfg + 组内rank_z", lambda c: q_z(c, G_NO_OCFG, Q_G_W), "abs"),
    ("P2 = P1 + 应计成长中性", lambda c: q_z(c, G_NO_OCFG, Q_G_W), "gn"),
    ("P3 = P2 + 权重0.5/0.3/0.2", lambda c: q_z(c, G_NO_OCFG, Q_G_W_ALT), "gn"),
]

res = {}
for name, qfn, pfn in PLANS:
    qmap = rank10({c: qfn(c) for c in codes})
    adj, flags = {}, {}
    for c, q in qmap.items():
        adj[c], flags[c] = apply_penalty(c, q, pfn)
    tot = {c: total_with(c, adj[c]) for c in adj}
    order = sorted(tot.items(), key=lambda kv: -kv[1])
    res[name] = {"q": adj, "tot": tot, "order": order,
                 "rank": {c: i + 1 for i, (c, _) in enumerate(order)},
                 "flags": flags}

print("=" * 104)
hdr = f"{'方案':26s} {'粤桂q':>7s} {'旭创q':>7s} {'q差':>7s} {'粤桂T':>7s} {'旭创T':>7s} {'粤桂#':>6s} {'旭创#':>6s}"
print(hdr)
print("=" * 104)
for name, *_ in PLANS:
    r = res[name]
    gy, zx = r["q"]["000833"], r["q"]["300308"]
    print(f"{name:26s} {gy:7.2f} {zx:7.2f} {gy-zx:+7.2f} "
          f"{r['tot']['000833']:7.2f} {r['tot']['300308']:7.2f} "
          f"{r['rank']['000833']:6d} {r['rank']['300308']:6d}")

base = res["P0 现行"]
base_order = [c for c, _ in base["order"]]
print(f"\n{'相对现行的稳定性':26s} {'Top20重合':>10s} {'均值漂移':>10s} {'最大漂移':>10s} {'质量榜变化':>10s}")
for name, *_ in PLANS[1:]:
    r = res[name]
    inter = len(set(base_order[:20]) & set(c for c, _ in r["order"][:20]))
    drifts = [abs(r["rank"][c] - base["rank"][c]) for c in base["rank"] if c in r["rank"]]
    qb = base["q"]
    qtop_old = sorted(qb, key=lambda c: -qb[c])[:50]
    qtop_new = sorted(r["q"], key=lambda c: -r["q"][c])[:50]
    print(f"{name:26s} {inter:10d} {statistics.mean(drifts):10.1f} {max(drifts):10d} "
          f"{len(set(qtop_old) & set(qtop_new)):>7d}/50")

for name, *_ in PLANS:
    r = res[name]
    print(f"\n【{name}】Top10: " + " | ".join(
        f"{i+1}.{NAME.get(c)}({v:.2f})" for i, (c, v) in enumerate(r["order"][:10])))

# ── 质量榜 Top10 对照 ─────────────────────────────────────
print("\n" + "=" * 104)
print("质量分 Top10 对照（检验头部是否仍有区分度）")
for name, *_ in PLANS:
    q = res[name]["q"]
    top = sorted(q, key=lambda c: -q[c])[:10]
    print(f"  {name:26s} " + " ".join(f"{NAME.get(c)}({q[c]:.2f})" for c in top[:6]))

# ── 复核名单（质量<6 或 现金红旗）变化 ─────────────────────
print("\n" + "=" * 104)
print("Top200 内「质量<6 或 现金红旗」复核名单变化")
for name, *_ in PLANS:
    r = res[name]
    top200 = [c for c, _ in r["order"][:200]]
    n = sum(1 for c in top200
            if (r["q"].get(c) is not None and r["q"][c] < 6) or r["flags"].get(c))
    print(f"  {name:26s} {n:3d} 只 / 200")

# ── 数据披露 ─────────────────────────────────────────────
print("\n" + "=" * 104)
ocf_vals = [float(s["ocfg"]) for s in subs.values() if F._is_num(s.get("ocfg"))]
print(f"ocfg 覆盖 {len(ocf_vals)}/{len(codes)}={len(ocf_vals)/len(codes):.1%}，"
      f"中位 {statistics.median(ocf_vals):.1f}%，极值 [{min(ocf_vals):.0f}, {max(ocf_vals):.0f}]%")
n_gn_hit = sum(1 for c in codes if ACCR_PCT.get(c) is not None and ACCR_PCT[c] <= 0.20)
print(f"成长中性应计门槛命中 {n_gn_hit} 只（各增速档应计最差 20%）")
grp = {c: BUCKET.get(c) for c in codes if F._is_num(subs[c].get("revg"))}
print(f"增速分档覆盖 {len(grp)}/{len(codes)}；无 revg 者（{len(codes)-len(grp)} 只）应计门槛判为不命中（缺值不罚）")