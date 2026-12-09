# -*- coding: utf-8 -*-
"""质量维口径对照测算（只读，不改生产）。

问题：粤桂 quality 9.40 > 中际旭创 9.23（扣分后 7.73），但旭创 ROE/ROIC/ROA
      全面领先，且粤桂增速在减速。定位为「现金流与盈余质量」组内 ocfg
      （每股经营现金流同比，增速指标）量纲主导组均值。

测算四个方案下的 quality 与排序变化，并给出与现行口径的秩相关、Top 名单变动。
"""
import json
import os
import statistics

import fund_split as F
import quality_normalize as QN

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"
WATCH = {"000833": "粤桂股份", "300308": "中际旭创"}


def c6of(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c


def load():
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
    return rows, subs


def score_from_raw(raw_map, min_present=5):
    """q_raw -> 池内分位 * 10（与 fund_split.score_rows 同口径）。"""
    present = [c for c, v in raw_map.items() if F._is_num(v)]
    if len(present) < min_present:
        return {}
    rp = F.rank_pct([raw_map[c] for c in present])
    return {c: round(p * 10.0, 2) for c, p in zip(present, rp)}


def fam_plain(subs, groups, ws):
    def fam(groups_, ws_):
        num = den = 0.0
        for g, members in groups_.items():
            vs = []
            for m in members:
                v = subs.get(m)
                if not F._is_num(v):
                    continue
                if BOUNDS and m in BOUNDS:
                    lo, hi = BOUNDS[m]
                    v = max(lo, min(hi, float(v)))
                vs.append(float(v))
            if not vs:
                continue
            w = (ws_ or {}).get(g, 1.0)
            num += w * (sum(vs) / len(vs))
            den += w
        return num / den if den > 0 else None
    return fam(groups, ws)


def rmse_rank(a, b):
    ks = [k for k in a if k in b]
    if len(ks) < 3:
        return None
    ra = {k: i for i, k in enumerate(sorted(ks, key=lambda x: -a[x]))}
    rb = {k: i for i, k in enumerate(sorted(ks, key=lambda x: -b[x]))}
    return statistics.mean(abs(ra[k] - rb[k]) for k in ks)


def spearman(a, b):
    ks = [k for k in a if k in b]
    n = len(ks)
    ra = {k: i for i, k in enumerate(sorted(ks, key=lambda x: a[x]))}
    rb = {k: i for i, k in enumerate(sorted(ks, key=lambda x: b[x]))}
    da = [ra[k] - (n - 1) / 2 for k in ks]
    db = [rb[k] - (n - 1) / 2 for k in ks]
    num = sum(x * y for x, y in zip(da, db))
    den = (sum(x * x for x in da) * sum(y * y for y in db)) ** 0.5
    return num / den if den else None


rows, subs = load()
codes = list(subs)
BOUNDS = F.winsor_bounds([subs[c] for c in codes], F.QUAL_SUBS)
print(f"池内 {len(codes)} 只；winsor 边界（99% 上限）:")
for k in ("roe", "roic", "roa", "ocfg"):
    b = BOUNDS.get(k)
    print(f"  {k:6s} {tuple(round(x, 2) for x in b) if b else None}")

# ── 现行口径 ───────────────────────────────────────────────
base_raw = {c: fam_plain(subs[c], F.Q_GROUPS, F.Q_G_W) for c in codes}
BASE = score_from_raw(base_raw)

# ── 方案 A：候选内核 rank_z 全量标准化 ──────────────────────
qA, _ = QN.family_scores_matrix([subs[c] for c in codes], method="rank_z")
A = score_from_raw({c: v for c, v in zip(codes, qA)})

# ── 方案 A2：winsor_iqr ───────────────────────────────────
qA2, _ = QN.family_scores_matrix([subs[c] for c in codes], method="winsor_iqr")
A2 = score_from_raw({c: v for c, v in zip(codes, qA2)})

# ── 方案 B：ocfg 逐出质量组（语义错位：增速指标≠质量水平） ──
Q_GROUPS_B = {"资本回报": ["roe", "roic", "roa"],
              "现金流与盈余质量": ["ocf_ni", "sales_cash", "accruals"],
              "稳健与风控": ["profit_vol", "gm_vol", "debt", "gw"]}
rawB = {c: fam_plain(subs[c], Q_GROUPS_B, F.Q_G_W) for c in codes}
B = score_from_raw(rawB)

# ── 方案 C：组内先 rank_z 再等权（保留 ocfg，仅修量纲） ─────
Q_GROUPS_C = F.Q_GROUPS
Z = {m: QN.standardize_column([subs[c].get(m) for c in codes], "rank_z")
     for m in F.QUAL_SUBS}


def fam_z(i, groups, ws):
    num = den = 0.0
    for g, members in groups.items():
        vals = [Z[m][i][0] for m in members if Z[m][i][1]]
        if not vals:
            continue
        w = (ws or {}).get(g, 1.0)
        num += w * (sum(vals) / len(vals))
        den += w
    return num / den if den > 0 else None


C = score_from_raw({c: fam_z(i, Q_GROUPS_C, F.Q_G_W) for i, c in enumerate(codes)})

print("\n" + "=" * 76)
print(f"{'方案':28s} {'粤桂':>7s} {'旭创':>7s} {'差值':>7s} {'秩相关':>8s} {'平均位次漂移':>8s}")
print("=" * 76)
for name, sc in (("现行 winsor+组均值", BASE), ("A  rank_z 全量", A),
                 ("A2 winsor_iqr 全量", A2), ("B  移除 ocfg", B),
                 ("C  组内 rank_z（留 ocfg）", C)):
    gy, zx = sc.get("000833"), sc.get("300308")
    sp = spearman(BASE, sc)
    rm = rmse_rank(BASE, sc)
    print(f"{name:28s} {gy:7.2f} {zx:7.2f} {gy - zx:+7.2f} {sp:8.4f} {rm:8.1f}")

# ── 各方案下的质量分 Top20 ────────────────────────────────
print("\n各方案 quality Top15（代码 名称 分数）:")
for name, sc in (("现行", BASE), ("B 移除ocfg", B), ("C 组内rank_z", C), ("A rank_z", A)):
    top = sorted(sc.items(), key=lambda kv: -kv[1])[:15]
    nm = {c6of(r): r.get("name") for r in rows}
    print(f"  {name:12s} " + " ".join(f"{c}({sc[c]:.2f})" for c, _ in top[:8]))

# ── 关键：两标的在「现金流与盈余质量」组内的构成 ─────────────
print("\n现金流与盈余质量 组内构成（现行口径，未 clip 前原始值）:")
for c in ("000833", "300308"):
    s = subs[c]
    items = {m: s.get(m) for m in Q_GROUPS_B["现金流与盈余质量"]}
    oc = s.get("ocfg")
    print(f"  {c} {WATCH[c]}: ocf_ni={items['ocf_ni']}, sales_cash={items['sales_cash']}, "
          f"accruals={items['accruals']}, ocfg={oc}")
    vals = [float(v) for v in items.values() if F._is_num(v)]
    print(f"     不含 ocfg 组均值 = {sum(vals)/len(vals):.3f}；"
          f"含 ocfg 组均值 = {(sum(vals)+oc)/4:.3f}（ocfg 单项贡献 {oc/4:.3f}）")