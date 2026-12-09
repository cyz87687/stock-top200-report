# -*- coding: utf-8 -*-
"""质量维组间权重兑现度检验 + 三版口径终选（只读）。

已证事实：
  clip（原始量纲组均值）下，三组量级分别约为
    资本回报 ~10~44（百分数）
    现金流   ~0.05~2（倍数）
    稳健     ~-100~0（百分数）
  → 组权重 0.4/0.4/0.2 无法兑现：现金流组 0.4 名义权重实际贡献常低于 20%，
    稳健组 0.2 名义权重常贡献 -100% 以上（负向主导）。

本脚本：
  1. 逐组量化「名义权重 vs 实际贡献占比」
  2. 对比 clip / rank_z 两种组内合成
  3. 用 spearman 检验各组因子是否被真实定价
  4. 输出三版 Top20 供裁决
"""
import json
import os
import statistics

import fund_split as F
import quality_normalize as QN
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"
QG = {"资本回报": ["roe", "roic", "roa"],
      "现金流与盈余质量": ["ocf_ni", "sales_cash"],
      "稳健与风控": ["profit_vol", "gm_vol", "debt", "gw"]}
QGW = F.Q_G_W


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
wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
W = {k: v for k, v in wj["weights"].items() if v > 0}
DM = wj["dim_max"]

Z = {m: QN.standardize_column([subs[c].get(m) for c in codes], "rank_z")
     for m in F.QUAL_SUBS}
IDX = {c: i for i, c in enumerate(codes)}


def groups_clip(c):
    out = {}
    for g, mem in QG.items():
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


def groups_z(c):
    i = IDX[c]
    out = {}
    for g, mem in QG.items():
        vals = [Z[m][i][0] for m in mem if Z[m][i][1]]
        out[g] = (sum(vals) / len(vals)) if vals else None
    return out


def q_of(gm):
    num = den = 0.0
    for g, v in gm.items():
        if v is None:
            continue
        w = QGW.get(g, 1.0)
        num += w * v
        den += w
    return num / den if den > 0 else None


print("=" * 100)
print("【诊断 A】组权重兑现度（名义 0.40 / 0.40 / 0.20）")
print("=" * 100)
for label, gf in (("clip 原始量纲", groups_clip), ("rank_z 标准化", groups_z)):
    print(f"\n--- {label} ---")
    print(f"{'代码':8s} {'名称':10s} {'q_raw':>8s} {'资本回报':>18s} {'现金流':>18s} {'稳健':>18s}")
    accs = {g: [] for g in QG}
    for c in ("301607", "688379", "300308", "000833", "300502", "301031"):
        gm = gf(c)
        q = q_of(gm)
        if q is None or abs(q) < 1e-9:
            continue
        seg = []
        for g in QG:
            v = gm[g]
            if v is None:
                seg.append(f"{'缺':>18s}")
                continue
            contrib = QGW[g] * v
            share = contrib / q if label.startswith("clip") else None
            if label.startswith("clip"):
                seg.append(f"{contrib:7.2f}({share:6.1%})")
            else:
                seg.append(f"{contrib:7.3f}")
        print(f"{c:8s} {NAME.get(c, '?'):10s} {q:8.3f} " + " ".join(seg))
        for g in QG:
            if gm[g] is not None and abs(q) > 1e-9:
                accs[g].append(QGW[g] * gm[g] / q)
    if label.startswith("clip"):
        print("  平均实际贡献占比：" + "  ".join(
            f"{g}={statistics.mean(v):+.1%}" if v else f"{g}=NA" for g, v in accs.items()))

print("\n" + "=" * 100)
print("【诊断 B】各组因子是否被真实定价（与质量分的秩相关）")
print("=" * 100)


def spear(xs, ys):
    n = len(xs)
    rx = F.rank_pct([float(x) for x in xs])
    ry = F.rank_pct([float(y) for y in ys])
    dx = [a - 0.5 for a in rx]
    dy = [b - 0.5 for b in ry]
    num = sum(a * b for a, b in zip(dx, dy))
    den = (sum(a * a for a in dx) * sum(b * b for b in dy)) ** 0.5
    return num / den if den else None


QC = {c: q_of(groups_clip(c)) for c in codes}
QZ = {c: q_of(groups_z(c)) for c in codes}
QC = {c: v for c, v in QC.items() if F._is_num(v)}
QZ = {c: v for c, v in QZ.items() if F._is_num(v)}

print(f"{'因子':14s} {'组':16s} {'名义权重':>8s} {'clip 秩相关':>12s} {'rank_z 秩相关':>14s}")
for g, mem in QG.items():
    for m in mem:
        if m == "gw":
            continue
        pr = [(c, subs[c][m]) for c in codes if F._is_num(subs[c].get(m))]
        if len(pr) < 30:
            continue
        xs = [p[1] for p in pr]
        s1 = spear(xs, [QC[p[0]] for p in pr if p[0] in QC])
        s2 = spear(xs, [QZ[p[0]] for p in pr if p[0] in QZ])
        print(f"{m:14s} {g:16s} {QGW[g]:8.2f} {s1:+12.4f} {s2:+14.4f}")

# ── 三版 Top20 ──────────────────────────────────────────
def rank10(raw):
    pres = [c for c in raw if F._is_num(raw[c])]
    rp = F.rank_pct([raw[c] for c in pres])
    return {c: round(p * 10.0, 2) for c, p in zip(pres, rp)}


def pen(c, q):
    s = subs.get(c) or {}
    p, fl = 0.0, []
    o = s.get("ocf_ni")
    if F._is_num(o) and o < 0:
        p += 2.0
        fl.append("ocf_ni<0")
    a = s.get("accruals")
    if F._is_num(a) and a < -10:
        fl.append("accr标记")
    roe = s.get("roe")
    if F._is_num(roe) and roe < 0:
        p += 1.5
        fl.append("roe<0")
        if roe < -30:
            p += 1.0
            fl.append("roe<-30")
    return (max(0.0, q - p) if p else q), fl


def total(c, nq):
    r = SC[c]
    mr = dict(r.get("missing_reason") or {})
    parts = []
    for k, wt in W.items():
        v = nq if k == "score_quality" else r.get(k)
        parts.append((k, v, wt))
        if v is None:
            mr.setdefault(k, "data")
        else:
            mr.pop(k, None)
    t, _ = scale_calc.composite_total(parts, DM, weights=W,
                                      missing_rule="structural", missing_reason=mr)
    return float(t)


base = {c6of(r): r.get("total") for r in rows}
border = sorted([(c, v) for c, v in base.items() if isinstance(v, (int, float))],
                key=lambda kv: -kv[1])
brank = {c: i + 1 for i, (c, _) in enumerate(border)}

RES = {}
for label, QMAP in (("V1 clip（选项1+2c）", rank10(QC)), ("V2 rank_z（1+2c+z）", rank10(QZ))):
    adj = {}
    for c, q in QMAP.items():
        adj[c], _ = pen(c, q)
    T = {c: total(c, adj[c]) for c in adj}
    order = sorted(T.items(), key=lambda kv: -kv[1])
    rank = {c: i + 1 for i, (c, _) in enumerate(order)}
    RES[label] = {"Q": adj, "T": T, "order": order, "rank": rank}
    inter = len(set(c for c, _ in order[:20]) & set(c for c, _ in border[:20]))
    drift = statistics.mean(abs(rank[c] - brank[c]) for c in rank if c in brank)
    print(f"\n{'='*100}\n{label}   Top20 重合 {inter}/20  平均漂移 {drift:.1f}")
    print(f"{'名':>3} {'代码':8s} {'名称':10s} {'total':>7s} {'原#':>4s} {'质量':>6s} {'原质量':>7s}")
    for i, (c, t) in enumerate(order[:20]):
        print(f"{i+1:3d} {c:8s} {NAME.get(c, '?'):10s} {t:7.2f} {brank.get(c, 0):4d} "
              f"{adj[c]:6.2f} {SC[c].get('score_quality'):7.2f}")

print("\n" + "=" * 100)
print("【诊断 C】关键标的在两版口径下的质量分")
print(f"{'代码':8s} {'名称':10s} {'ROE':>7s} {'ocf_ni':>7s} {'accr':>8s} {'原q':>6s} {'V1':>6s} {'V2':>6s}")
for c in ("300308", "000833", "300502", "301031", "603929", "002463",
          "301607", "688379", "600183", "300857"):
    s = subs[c]
    f = lambda k: (s.get(k) if F._is_num(s.get(k)) else 0)
    print(f"{c:8s} {NAME.get(c, '?'):10s} {f('roe'):7.2f} {f('ocf_ni'):7.3f} {f('accruals'):8.2f} "
          f"{SC[c].get('score_quality'):6.2f} "
          f"{RES['V1 clip（选项1+2c）']['Q'].get(c, 0):6.2f} "
          f"{RES['V2 rank_z（1+2c+z）']['Q'].get(c, 0):6.2f}")

json.dump({"date": DATE,
           "V1_clip_top20": [{"rank": i + 1, "code": c, "name": NAME.get(c),
                              "total": round(t, 2), "q": RES["V1 clip（选项1+2c）"]["Q"][c]}
                             for i, (c, t) in enumerate(RES["V1 clip（选项1+2c）"]["order"][:20])],
           "V2_rankz_top20": [{"rank": i + 1, "code": c, "name": NAME.get(c),
                               "total": round(t, 2), "q": RES["V2 rank_z（1+2c+z）"]["Q"][c]}
                              for i, (c, t) in enumerate(RES["V2 rank_z（1+2c+z）"]["order"][:20])]},
          open(os.path.join(HERE, "reports", "_quality_v1v2_2026-12-08.json"), "w",
               encoding="utf-8"), ensure_ascii=False, indent=1)
print("\n已落盘 reports/_quality_v1v2_2026-12-08.json")