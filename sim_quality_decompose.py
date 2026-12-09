# -*- coding: utf-8 -*-
"""质量维缺陷精确归因：把「粤桂 9.40 > 旭创 7.73」拆成可量化的三层（只读）。

三层缺陷假设：
  L1 语义错位：ocfg（每股经营现金流**同比增速**）被放进「现金流与盈余质量」
     水平组 → 增速重复计价（成长维已单独计一次）。
  L2 winsor 削顶：1%/99% 截断把头部真正的优质公司削平 → 高 ROE 无区分度。
  L3 应计绝对阈值：accruals<−10 对高增长系统性惩罚（成长必占用营运资本）。

本脚本逐层剥离，输出每层对两标的 quality 差距的贡献（百分点）。
"""
import json
import os
import statistics

import fund_split as F
import quality_normalize as QN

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
em = F.load_em_cache()
subs = {}
for r in rows:
    code = c6of(r)
    ind = em.get(code)
    if not ind:
        continue
    periods = sorted({p for dd in ind.values() for p in dd}, reverse=True)
    P = F.pit_period(periods, scored.get("date") or DATE)
    if P:
        subs[code] = F.sub_factors_pit(ind, P)
codes = list(subs)
BND = F.winsor_bounds([subs[c] for c in codes], F.QUAL_SUBS)


def rank10(raw):
    present = [c for c, v in raw.items() if F._is_num(v)]
    rp = F.rank_pct([raw[c] for c in present])
    return {c: round(p * 10.0, 2) for c, p in zip(present, rp)}


def q_raw(c, groups, clip=True):
    num = den = 0.0
    for g, mem in groups.items():
        vs = []
        for m in mem:
            v = subs[c].get(m)
            if not F._is_num(v):
                continue
            if clip and m in BND:
                v = max(BND[m][0], min(BND[m][1], float(v)))
            vs.append(float(v))
        if not vs:
            continue
        w = Q_G_W.get(g, 1.0)
        num += w * (sum(vs) / len(vs))
        den += w
    return num / den if den > 0 else None


Z = {m: QN.standardize_column([subs[c].get(m) for c in codes], "rank_z")
     for m in F.QUAL_SUBS}


def q_raw_z(i, groups):
    num = den = 0.0
    for g, mem in groups.items():
        vals = [Z[m][i][0] for m in mem if Z[m][i][1]]
        if not vals:
            continue
        w = Q_G_W.get(g, 1.0)
        num += w * (sum(vals) / len(vals))
        den += w
    return num / den if den > 0 else None


idx = {c: i for i, c in enumerate(codes)}

# ── 阶梯：逐层叠加修复 ──────────────────────────────────────
variants = [
    ("S0 现行：含ocfg + winsor削顶 + 绝对值", lambda c: q_raw(c, G_FULL, True)),
    ("S1 去削顶（保留ocfg）", lambda c: q_raw(c, G_FULL, False)),
    ("S2 去ocfg（保留削顶）", lambda c: q_raw(c, G_NO_OCFG, True)),
    ("S3 去ocfg + 去削顶", lambda c: q_raw(c, G_NO_OCFG, False)),
    ("S4 去ocfg + 组内rank_z", lambda c: q_raw_z(idx[c], G_NO_OCFG)),
    ("S5 含ocfg + 组内rank_z（仅修量纲）", lambda c: q_raw_z(idx[c], G_FULL)),
]

print("=" * 92)
print(f"{'口径':40s} {'粤桂q_raw':>10s} {'旭创q_raw':>10s} {'差':>8s} {'粤桂分':>7s} {'旭创分':>7s} {'差':>7s}")
print("=" * 92)
scores = {}
for name, fn in variants:
    raw = {c: fn(c) for c in codes}
    sc = rank10(raw)
    scores[name] = sc
    gy, zx = raw[PAIR[0]], raw[PAIR[1]]
    print(f"{name:40s} {gy:10.3f} {zx:10.3f} {gy - zx:+8.3f} "
          f"{sc.get(PAIR[0], float('nan')):7.2f} {sc.get(PAIR[1], float('nan')):7.2f} "
          f"{sc.get(PAIR[0], 0) - sc.get(PAIR[1], 0):+7.2f}")

# ── 拉平削顶后旭创的资本回报优势有多大 ─────────────────────
print("\n【L2 削顶损失】旭创三项资本回报被削掉的幅度:")
for k in ("roe", "roic", "roa"):
    v = subs[PAIR[1]][k]
    hi = BND[k][1]
    print(f"  {k:5s} 原值 {v:8.2f} → 削顶 {hi:8.2f}  损失 {v - hi:+8.2f}"
          f"（{100*(v-hi)/hi:+.1f}%）  粤桂 {subs[PAIR[0]][k]:8.2f}")

print("\n【L2 全池】被削顶的股票数（原值超上限）:")
tot = 0
for k in F.QUAL_SUBS:
    hi = BND.get(k, (None, None))[1]
    if hi is None:
        continue
    n = sum(1 for c in codes if F._is_num(subs[c].get(k)) and subs[c][k] > hi)
    tot += n
    print(f"  {k:12s} 削顶 {n:4d} 只")

# ── L3 应计门槛的成长偏差 ─────────────────────────────────
print("\n【L3 应计门槛】accruals<-10 命中组的增速分布:")
hit = [subs[c] for c in codes if F._is_num(subs[c].get("accruals")) and subs[c]["accruals"] < -10]
allr = [s.get("revg") for s in subs.values() if F._is_num(s.get("revg"))]
hr = [s.get("revg") for s in hit if F._is_num(s.get("revg"))]
print(f"  命中 {len(hit)}/{len(codes)} = {len(hit)/len(codes):.1%}")
print(f"  营收增速中位：命中组 {statistics.median(hr):.1f}%  vs 全池 {statistics.median(allr):.1f}%")
print(f"  → 命中组增速是全池 {statistics.median(hr)/statistics.median(allr):.2f} 倍，"
      "高增长因营运资本占用天然高应计")
print(f"  旭创 accruals={subs[PAIR[1]]['accruals']:.2f} → 罚 1.5；"
      f"粤桂 accruals={subs[PAIR[0]]['accruals']:.2f} → 不罚")

# ── 归因汇总 ─────────────────────────────────────────────
b = scores["S0 现行：含ocfg + winsor削顶 + 绝对值"]
s1 = scores["S1 去削顶（保留ocfg）"]
s2 = scores["S2 去ocfg（保留削顶）"]
print("\n" + "=" * 92)
print("归因（对两标的 quality 分差的贡献，正=粤桂相对更占优）")
print(f"  现行分差          : 粤桂 {b[PAIR[0]]:.2f} − 旭创 {b[PAIR[1]]:.2f} = {b[PAIR[0]]-b[PAIR[1]]:+.2f}")
print(f"  仅去削顶后        : {s1[PAIR[0]]-s1[PAIR[1]]:+.2f}  → 削顶贡献 {(s1[PAIR[0]]-s1[PAIR[1]])-(b[PAIR[0]]-b[PAIR[1]]):+.2f}")
print(f"  仅去ocfg后        : {s2[PAIR[0]]-s2[PAIR[1]]:+.2f}  → ocfg贡献 {(s2[PAIR[0]]-s2[PAIR[1]])-(b[PAIR[0]]-b[PAIR[1]]):+.2f}")