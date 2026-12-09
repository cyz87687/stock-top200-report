# -*- coding: utf-8 -*-
"""新口径的深层核查：组间量纲是否仍失衡（只读）。

疑点：选项1+2c 把 ocfg 移出后，现金流组只剩 ocf_ni / sales_cash，
      两者都是「倍数」量级（0.05~1.7），而资本回报组是百分数量级（-20~44）。
      在「原始量纲组均值」下，现金流组的 0.4 名义权重会被量纲吞掉。

本脚本量化：
  1. 各组对 q_raw 的实际贡献（名义权重 vs 实际贡献）
  2. 与 rank_z 组内标准化后的对照
  3. 用「同组内应得权重」检验名义权重是否兑现
"""
import json
import os
import statistics

import fund_split as F
import quality_normalize as QN
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"

Q_GROUPS_NEW = {
    "资本回报": ["roe", "roic", "roa"],
    "现金流与盈余质量": ["ocf_ni", "sales_cash"],
    "稳健与风控": ["profit_vol", "gm_vol", "debt", "gw"],
}
Q_G_W = F.Q_G_W


def c6of(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c


scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
rows = scored["results"]
as_of = scored.get("date") or DATE
em = F.load_em_cache()
subs = {}
for r in rows:
    c = c6of(r)
    ind = em.get(c)
    if not ind:
        continue
    pd = sorted({p for dd in ind.values() for p in dd}, reverse=True)
    P = F.pit_period(pd, as_of)
    if P:
        subs[c] = F.sub_factors_pit(ind, P)
codes = list(subs)
BND = F.winsor_bounds([subs[c] for c in codes], F.QUAL_SUBS)
NAME = {c6of(r): r.get("name") for r in rows}
SC = {c6of(r): r for r in rows}

# ── 组均值（原始量纲，clip 后）─────────────────────────────
def group_means(c):
    out = {}
    for g, mem in Q_GROUPS_NEW.items():
        vs = []
        for m in mem:
            v = subs[c].get(m)
            if not F._is_num(v):
                continue
            lo, hi = BND.get(m, (None, None))
            if lo is not None:
                v = max(lo, min(hi, float(v)))
            vs.append(float(v))
        out[g] = (sum(vs) / len(vs)) if vs else None
    return out


print("=" * 92)
print("【诊断 1】三组均值量级对比（原始量纲，clip 后）")
print("=" * 92)
print(f"{'代码':8s} {'名称':10s} {'资本回报':>10s} {'现金流':>10s} {'稳健':>10s}")
for c in ("300308", "000833", "300502", "301031"):
    gm = group_means(c)
    print(f"{c:8s} {NAME.get(c, '?'):10s} {gm['资本回报']:10.2f} {gm['现金流与盈余质量']:10.2f} "
          f"{gm['稳健与风控']:10.2f}")

print("\n" + "=" * 92)
print("【诊断 2】名义权重 vs 对 q_raw 的实际贡献占比")
print("=" * 92)
print(f"{'代码':8s} {'名称':10s} {'q_raw':>9s} {'资本回报贡献':>14s} {'现金流贡献':>13s} {'稳健贡献':>12s}")
for c in ("300308", "000833", "300502", "301031"):
    gm = group_means(c)
    tot = sum(Q_G_W[g] * v for g, v in gm.items() if v is not None)
    parts = {g: Q_G_W[g] * v for g, v in gm.items() if v is not None}
    print(f"{c:8s} {NAME.get(c, '?'):10s} {tot:9.2f} "
          f"{parts.get('资本回报', 0):7.2f}({parts.get('资本回报', 0)/tot:5.1%}) "
          f"{parts.get('现金流与盈余质量', 0):6.2f}({parts.get('现金流与盈余质量', 0)/tot:5.1%}) "
          f"{parts.get('稳健与风控', 0):6.2f}({parts.get('稳健与风控', 0)/tot:5.1%})")

print("\n名义权重：资本回报 0.40 / 现金流 0.40 / 稳健 0.20")
print("→ 若实际贡献占比与名义权重严重偏离，说明量纲仍在主导")

# ── rank_z 版本对照 ──────────────────────────────────────
Z = {m: QN.standardize_column([subs[c].get(m) for c in codes], "rank_z")
     for m in F.QUAL_SUBS}
IDX = {c: i for i, c in enumerate(codes)}


def q_z(c):
    i = IDX[c]
    num = den = 0.0
    for g, mem in Q_GROUPS_NEW.items():
        vals = [Z[m][i][0] for m in mem if Z[m][i][1]]
        if not vals:
            continue
        w = Q_G_W.get(g, 1.0)
        num += w * (sum(vals) / len(vals))
        den += w
    return num / den if den > 0 else None


def q_clip(c):
    num = den = 0.0
    for g, mem in Q_GROUPS_NEW.items():
        vs = []
        for m in mem:
            v = subs[c].get(m)
            if not F._is_num(v):
                continue
            lo, hi = BND.get(m, (None, None))
            if lo is not None:
                v = max(lo, min(hi, float(v)))
            vs.append(float(v))
        if not vs:
            continue
        w = Q_G_W.get(g, 1.0)
        num += w * (sum(vs) / len(vs))
        den += w
    return num / den if den > 0 else None


def rank10(raw):
    pres = [c for c in raw if F._is_num(raw[c])]
    rp = F.rank_pct([raw[c] for c in pres])
    return {c: round(p * 10.0, 2) for c, p in zip(pres, rp)}


QC = rank10({c: q_clip(c) for c in codes})
QZ = rank10({c: q_z(c) for c in codes})

print("\n" + "=" * 92)
print("【诊断 3】原始量纲均值 vs rank_z 标准化 的质量分对照")
print("=" * 92)
print(f"{'代码':8s} {'名称':10s} {'clip质量':>9s} {'rank_z质量':>10s} {'差':>7s}  "
      f"{'ocf_ni':>8s} {'sales_cash':>10s} {'accruals':>9s}")
for c in ("300308", "000833", "300502", "301031", "600183", "002636"):
    s = subs[c]
    print(f"{c:8s} {NAME.get(c, '?'):10s} {QC.get(c, 0):9.2f} {QZ.get(c, 0):10.2f} "
          f"{QZ.get(c, 0)-QC.get(c, 0):+7.2f}  "
          f"{s.get('ocf_ni') if F._is_num(s.get('ocf_ni')) else 0:8.3f} "
          f"{s.get('sales_cash') if F._is_num(s.get('sales_cash')) else 0:10.3f} "
          f"{s.get('accruals') if F._is_num(s.get('accruals')) else 0:9.2f}")

# ── 关键：现金流质量是否真的被计入 ────────────────────────
print("\n" + "=" * 92)
print("【诊断 4】现金转化率（ocf_ni）与质量分的秩相关（检验现金流质量是否被定价）")
print("=" * 92)


def spearman(xs, ys):
    n = len(xs)
    rx = {i: r for i, r in enumerate(F.rank_pct([float(x) for x in xs]))}
    ry = {i: r for i, r in enumerate(F.rank_pct([float(y) for y in ys]))}
    dx = [rx[i] - 0.5 for i in range(n)]
    dy = [ry[i] - 0.5 for i in range(n)]
    num = sum(a * b for a, b in zip(dx, dy))
    den = (sum(a * a for a in dx) * sum(b * b for b in dy)) ** 0.5
    return num / den if den else None


pairs = [(c, subs[c]["ocf_ni"]) for c in codes
         if F._is_num(subs[c].get("ocf_ni")) and c in QC]
xs = [p[1] for p in pairs]
print(f"  ocf_ni 覆盖 {len(pairs)}/{len(codes)}")
for nm, Q in (("clip（原始量纲）", QC), ("rank_z（标准化）", QZ)):
    ys = [Q[p[0]] for p in pairs]
    print(f"  {nm:20s} 与 ocf_ni 秩相关 = {spearman(xs, ys):+.4f}")

# 稳健组同理
pairs2 = [(c, -subs[c]["debt"]) for c in codes
          if F._is_num(subs[c].get("debt")) and c in QC]
if pairs2:
    xs2 = [p[1] for p in pairs2]
    print(f"\n  debt（取负=低杠杆好）覆盖 {len(pairs2)}")
    for nm, Q in (("clip（原始量纲）", QC), ("rank_z（标准化）", QZ)):
        ys = [Q[p[0]] for p in pairs2]
        print(f"  {nm:20s} 与 -debt 秩相关 = {spearman(xs2, ys):+.4f}")

# 资本回报组
pairs3 = [(c, subs[c]["roe"]) for c in codes
          if F._is_num(subs[c].get("roe")) and c in QC]
xs3 = [p[1] for p in pairs3]
print(f"\n  roe 覆盖 {len(pairs3)}")
for nm, Q in (("clip（原始量纲）", QC), ("rank_z（标准化）", QZ)):
    ys = [Q[p[0]] for p in pairs3]
    print(f"  {nm:20s} 与 roe 秩相关 = {spearman(xs3, ys):+.4f}")

print("\n判读：若 clip 口径下 ocf_ni/debt 的秩相关显著低于 roe，说明现金流与稳健"
      "\n      两组的 0.6 名义权重实际未被兑现，质量分几乎等于「资本回报排名」。")