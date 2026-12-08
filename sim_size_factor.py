"""小市值因子改进方案（全市场行业中性 + PIT）可行性测算 —— 只读，不落生产。

方案（老大 2026-12-08）：
  原始值 log(circ_mv) → 截面 winsorize 1%/99% → 行业哑变量回归取残差
  → PIT 映射 [0,1] → size_score = 1 - pit → 缺失为 NaN

本脚本验证四件事：
  V1 数学等价性：行业哑变量 OLS 残差 == 行业内去均值（精确解，非近似）
  V2 与现有 group_winsorize_zneg + rank10 的排序相关性（若≈1，则改动无增量）
  V3 样本池影响：全市场 5387 vs 池内 1847，行业均值估计稳定性
  V4 取消龙头豁免的后果：龙头在新口径下的小市值分与总分变化
"""
import json
import math
import os
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"


# ------------------------------------------------------------------ 工具
def rankdata_avg(x):
    """平均秩（并列取平均），返回 1..n。"""
    order = np.argsort(x, kind="mergesort")
    xs = x[order]
    ranks = np.empty(len(x), float)
    i = 0
    while i < len(x):
        j = i
        while j + 1 < len(x) and xs[j + 1] == xs[i]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        ranks[order[i:j + 1]] = avg
        i = j + 1
    return ranks


def spearman(a, b):
    """秩相关（去 NaN 后）。"""
    m = ~(np.isnan(a) | np.isnan(b))
    if m.sum() < 3:
        return float("nan"), int(m.sum())
    ra, rb = rankdata_avg(a[m]), rankdata_avg(b[m])
    ra -= ra.mean(); rb -= rb.mean()
    den = math.sqrt((ra ** 2).sum() * (rb ** 2).sum())
    return float((ra * rb).sum() / den) if den > 0 else float("nan"), int(m.sum())


def ols_residual_by_group(y, groups):
    """行业哑变量 OLS 残差。设计矩阵为完整行业指示变量 → 拟合值即组均值。

    显式用 lstsq 跑一遍，验证「残差 == 去均值」是精确解而非近似。
    """
    labs = sorted(set(groups))
    idx = {g: i for i, g in enumerate(labs)}
    X = np.zeros((len(y), len(labs)))
    for r, g in enumerate(groups):
        X[r, idx[g]] = 1.0
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return y - X @ beta, beta, labs


def build_size_factor(pairs, winsor_scope="cross"):
    """pairs: [(c6, ind, circ_mv)] → ({c6: score_0_10}, meta)

    winsor_scope: 'cross' 全截面 1%/99%（方案原样）| 'group' 行业内 1%/99%
    """
    v = [(c, g, mv) for c, g, mv in pairs
         if g and isinstance(mv, (int, float)) and mv > 0]
    codes = [c for c, _, _ in v]
    groups = [g for _, g, _ in v]
    logmv = np.log(np.array([mv for _, _, mv in v], float))

    if winsor_scope == "cross":
        lo, hi = np.percentile(logmv, [1, 99])
        y = np.clip(logmv, lo, hi)
        cut = (float(lo), float(hi))
    else:
        y = logmv.copy()
        by = defaultdict(list)
        for i, g in enumerate(groups):
            by[g].append(i)
        for g, ii in by.items():
            if len(ii) < 5:
                continue
            seg = y[ii]
            lo, hi = np.percentile(seg, [1, 99])
            y[ii] = np.clip(seg, lo, hi)
        cut = None

    eps, beta, labs = ols_residual_by_group(y, groups)

    # PIT：经验 CDF → (rank-0.5)/n ∈ (0,1)；翻转
    n = len(eps)
    pit = (rankdata_avg(eps) - 0.5) / n
    size = (1.0 - pit) * 10.0            # 0-10，与现有 rank10 同尺度

    out = {c: float(s) for c, s in zip(codes, size)}
    meta = {"n": n, "n_groups": len(labs), "winsor_cut": cut,
            "eps_mean": float(eps.mean()), "eps_std": float(eps.std())}
    return out, meta, eps, groups, codes


def group_demean_check(eps, groups):
    """验证残差组内均值是否为零（OLS 残差的正交条件）。"""
    by = defaultdict(list)
    for e, g in zip(eps, groups):
        by[g].append(e)
    worst = max(abs(sum(v) / len(v)) for v in by.values())
    return worst


def main():
    d = json.load(open(os.path.join(HERE, "top500_all_a.json"), encoding="utf-8"))
    au = d["all_universe"]
    sw = json.load(open(os.path.join(HERE, "sector", "sw_map.json"), encoding="utf-8"))
    l1map = sw["l1"]
    l1_members = sw["l1_members"]

    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    srows = scored["results"]
    srow_of = {}
    for r in srows:
        c = (r.get("code") or "").lower()
        srow_of[c[2:] if len(c) > 6 else c] = r

    print(f"=== 数据基线 ===")
    print(f"全市场 all_universe: {len(au)} 只 (date={d.get('date')})")
    print(f"池内 scored: {len(srows)} 只 (date={scored.get('date')})")

    pairs = []
    no_ind = 0
    for s in au:
        c = (s.get("code") or "").lower()
        c6 = c[2:] if len(c) > 6 else c
        ind = l1map.get(c6)
        if not ind:
            no_ind += 1
        pairs.append((c6, ind, s.get("circ_mv")))
    print(f"无申万一级映射（方案第5步→NaN）: {no_ind} 只")

    # ---- 方案原样（全截面 winsorize）----
    sc_cross, meta_c, eps_c, grp_c, codes_c = build_size_factor(pairs, "cross")
    # ---- 变体（行业内 winsorize）----
    sc_group, meta_g, eps_g, grp_g, _ = build_size_factor(pairs, "group")

    print(f"\n=== V1 数学等价性：行业哑变量 OLS 残差 vs 行业内去均值 ===")
    worst = group_demean_check(eps_c, grp_c)
    print(f"OLS 残差组内均值最大绝对值: {worst:.2e}  → {'PASS（正交条件成立）' if worst < 1e-9 else 'FAIL'}")
    # 手算去均值对比
    by = defaultdict(list)
    for e, g, c in zip(eps_c, grp_c, codes_c):
        by[g].append(c)
    print(f"残差均值 {eps_c.mean():.2e}，std {eps_c.std():.4f}")

    print(f"\n=== V2 与现有 group_winsorize_zneg + rank10 的一致性 ===")
    old = []
    new_c = []
    new_g = []
    for c6, r in srow_of.items():
        sg = r.get("score_size_growth")
        if not (isinstance(sg, (int, float)) and sg == sg):
            continue
        old.append(sg)
        new_c.append(sc_cross.get(c6, np.nan))
        new_g.append(sc_group.get(c6, np.nan))
    old = np.array(old); new_c = np.array(new_c); new_g = np.array(new_g)
    r1, n1 = spearman(old, new_c)
    r2, n2 = spearman(old, new_g)
    print(f"现有 score_size_growth vs 新方案(全截面winsor): Spearman {r1:.4f} (n={n1})")
    print(f"现有 score_size_growth vs 变体(行业内winsor): Spearman {r2:.4f} (n={n2})")

    # 两种 winsorize 之间
    both = [c for c in sc_cross if c in sc_group]
    ra = np.array([sc_cross[c] for c in both]); rb = np.array([sc_group[c] for c in both])
    r3, _ = spearman(ra, rb)
    print(f"全截面winsor vs 行业内winsor: Spearman {r3:.4f} (n={len(both)})")

    print(f"\n=== V3 样本池：行业均值估计稳定性 ===")
    print(f"全市场方案: n={meta_c['n']}, 行业数={meta_c['n_groups']}, "
          f"winsor_cut={meta_c['winsor_cut']}")
    bm = sorted(((k, len(v)) for k, v in l1_members.items()), key=lambda x: x[1])
    print(f"  → 1%/99% 截断为全市场统一阈值 {meta_c['winsor_cut'][0]:.4f} / {meta_c['winsor_cut'][1]:.4f}")
    print(f"  → 最小组: " + ", ".join(f"{k}({v})" for k, v in bm[:4]))

    # 池内 vs 全市场，同行业的行业均值差异
    print(f"\n  池内估计 vs 全市场估计的行业均值偏差（log 市值）：")
    pool_codes = [c for c in srow_of if l1map.get(c)]
    by_pool = defaultdict(list)
    by_all = defaultdict(list)
    mvmap = {}
    for s in au:
        c = (s.get("code") or "").lower()
        c6 = c[2:] if len(c) > 6 else c
        mvmap[c6] = s.get("circ_mv")
    for c in pool_codes:
        by_pool[l1map[c]].append(math.log(mvmap[c]))
    for c, g, mv in pairs:
        if g and isinstance(mv, (int, float)) and mv > 0:
            by_all[g].append(math.log(mv))
    devs = []
    for g in by_pool:
        if g in by_all:
            devs.append((abs(np.mean(by_pool[g]) - np.mean(by_all[g])),
                         g, len(by_pool[g]), len(by_all[g])))
    devs.sort(reverse=True)
    for dv, g, npool, nall in devs[:6]:
        print(f"    {g:10s} 池内 {np.mean(by_pool[g]):.3f}(n={npool:4d})  "
              f"全市场 {np.mean(by_all[g]):.3f}(n={nall:4d})  偏差 {dv:.3f}")
    print(f"    → 平均偏差 {np.mean([d[0] for d in devs]):.3f}, 最大 {devs[0][0]:.3f}")

    print(f"\n=== V4 取消龙头豁免：龙头在新口径下的得分 ===")
    # 现有龙头定义
    lead = [(c6, r) for c6, r in srow_of.items()
            if isinstance(r.get("score_dominant"), (int, float)) and r["score_dominant"] >= 7.0]
    print(f"池内 score_dominant>=7.0 的龙头: {len(lead)} 只")
    diffs = []
    for c6, r in lead:
        ns = sc_cross.get(c6)
        if ns is None:
            continue
        diffs.append((r["score_dominant"] - ns, ns, r["score_dominant"], r.get("name"), c6,
                      r.get("sector_l2"), r.get("score_size_comb")))
    diffs.sort(reverse=True)
    print(f"  龙头在新小市值口径下的得分（低=市值大，符合因子逻辑）：")
    print(f"  {'名称':10s} {'申万二级':12s} {'dom':>6s} {'新size':>7s} {'差(dom-new)':>11s}")
    for dv, ns, dm, nm, c6, l2, comb in diffs[:12]:
        print(f"  {str(nm):10s} {str(l2):12s} {dm:>6.2f} {ns:>7.2f} {dv:>11.2f}")
    print(f"  → 龙头 {len(diffs)} 只平均: dom {np.mean([x[2] for x in diffs]):.2f} "
          f"vs 新size {np.mean([x[1] for x in diffs]):.2f}，"
          f"平均落差 {np.mean([x[0] for x in diffs]):.2f} 分")

    # 非龙头对比
    nonlead = [(c6, r) for c6, r in srow_of.items()
               if isinstance(r.get("score_dominant"), (int, float)) and r["score_dominant"] < 7.0]
    nl = [(sc_cross.get(c6), r.get("score_size_growth")) for c6, r in nonlead
          if sc_cross.get(c6) is not None and isinstance(r.get("score_size_growth"), (int, float))]
    print(f"  非龙头 {len(nl)} 只: 新size 均值 {np.mean([x[0] for x in nl]):.2f} "
          f"vs 现有 size_growth {np.mean([x[1] for x in nl]):.2f}")

    # ---- 保存中间结果，供架构情景测算复用 ----
    out = {
        "date": DATE,
        "size_score": {c: round(v, 4) for c, v in sc_cross.items()},
        "size_score_groupwinsor": {c: round(v, 4) for c, v in sc_group.items()},
        "meta": meta_c,
    }
    with open(os.path.join(HERE, "reports", "_size_factor_sim.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print(f"\n中间结果已存 reports/_size_factor_sim.json")


if __name__ == "__main__":
    main()
