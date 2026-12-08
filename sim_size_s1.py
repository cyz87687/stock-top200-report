"""最小改动版：仅把行业中性化的样本池由「池内」换成「全市场」，其余不动。

保留：growth_weight 成长交互、dominant 龙头豁免、comb = max(...)、anchor_gate。
只改：行业内均值（组内 winsorize + z-score）的估计样本 → 修正池内选择偏差。
"""
import json
import os

import numpy as np

import ep_size_ind as E
import growth_factor_b as gfb
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"


def code6(r):
    c = (r.get("code") or "").lower()
    return c[2:] if len(c) > 6 else c


def main():
    uni = json.load(open(os.path.join(HERE, "top500_all_a.json"), encoding="utf-8"))
    sw = json.load(open(os.path.join(HERE, "sector", "sw_map.json"), encoding="utf-8"))
    l1map = sw["l1"]
    au = uni["all_universe"]

    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    rows = scored["results"]
    row_of = {code6(r): r for r in rows}
    pool = set(row_of)

    mv_all, amt_all = {}, {}
    for s in au:
        c = code6({"code": s.get("code")})
        mv_all[c] = s.get("circ_mv")
        amt_all[c] = s.get("amount")

    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    w = {k: v for k, v in wj["weights"].items() if isinstance(v, (int, float)) and v > 0}
    dm = wj["dim_max"]

    # ---- 全市场行业中性化（申万一级，与生产同函数）----
    pairs_all = [(c, l1map.get(c), mv) for c, mv in mv_all.items()]
    szn_all, dropped = E.group_winsorize_zneg_l1(pairs_all)
    print(f"全市场行业中性化: 输入 {len(pairs_all)} 只 → 有效 {len(szn_all)} 只，"
          f"丢弃行业 {len(dropped)} 个")
    print(f"  最小组: {sorted(((k, v) for k, v in sw['l1_members'].items()), key=lambda x: x[1])[:3]}")

    # ---- 池内：两种口径的 mc_raw ----
    # 现口径（池内样本）
    pairs_pool = [(c, l1map.get(c), mv_all.get(c)) for c in pool if l1map.get(c)]
    szn_pool, drop_p = E.group_winsorize_zneg_l1(pairs_pool)
    mc_pool = E.rank10(szn_pool)
    # 新口径（全市场估计，池内排序）
    szn_scoped = {c: szn_all[c] for c in pool if c in szn_all}
    mc_full = E.rank10(szn_scoped)
    print(f"池内 mc_raw 覆盖: 现口径 {len(mc_pool)} / 新口径 {len(mc_full)}")

    # 两口径相关性
    common = [c for c in pool if c in mc_pool and c in mc_full]
    a = np.array([mc_pool[c] for c in common]); b = np.array([mc_full[c] for c in common])
    ra = a.argsort().argsort().astype(float); rb = b.argsort().argsort().astype(float)
    ra -= ra.mean(); rb -= rb.mean()
    print(f"两口径 mc_raw 秩相关: {float((ra*rb).sum()/np.sqrt((ra**2).sum()*(rb**2).sum())):.4f} "
          f"(n={len(common)})")

    def build_comb(mc_raw):
        out = {}
        for c6, r in row_of.items():
            m = mc_raw.get(c6)
            g = r.get("score_growth")
            sg = E.interact_size_growth(m, g, amt_all.get(c6)) if m is not None else None
            sg, _ = gfb.anchor_gate(sg, r.get("cagr3")) if sg is not None else (None, None)
            dom = r.get("score_dominant")
            cand = [x for x in (sg, dom) if isinstance(x, (int, float))]
            out[c6] = (max(cand) if cand else None, sg, dom)
        return out

    def total_with(comb_map):
        res = {}
        for c6, r in row_of.items():
            comb = comb_map[c6][0]
            mr = dict(r.get("missing_reason") or {})
            mr.pop("score_size_comb", None)
            mr.pop("score_size_growth", None)
            if comb is None:
                mr["score_size_comb"] = "data"
            parts = []
            for k, wt in w.items():
                parts.append((k, comb if k == "score_size_comb" else r.get(k), wt))
            t, _ = scale_calc.composite_total(parts, dm, weights=w,
                                              missing_rule="structural", missing_reason=mr)
            res[c6] = float(t)
        return res

    comb_pool = build_comb(mc_pool)
    comb_full = build_comb(mc_full)

    # BASE = 文件 comb（生产现状），口径自洽的 7 维
    base_comb = {c: (r.get("score_size_comb"), None, None) for c, r in row_of.items()}
    t_base = total_with(base_comb)
    t_pool = total_with(comb_pool)
    t_full = total_with(comb_full)

    print(f"\n=== 校验：池内口径复现现有 comb ===")
    dif = [(abs(comb_pool[c][0] - row_of[c].get("score_size_comb")), c)
           for c in pool if comb_pool[c][0] is not None
           and isinstance(row_of[c].get("score_size_comb"), (int, float))]
    dif.sort(reverse=True)
    print(f"  不一致 {sum(1 for d, _ in dif if d > 0.011)} / {len(dif)}，max {dif[0][0]:.3f}")

    print(f"\n=== 情景统计 ===")
    for nm, mp in (("BASE 现状", t_base), ("S1 只换样本池", t_full)):
        v = list(mp.values())
        print(f"  {nm:14s} 均值 {np.mean(v):6.2f}  中位 {np.median(v):6.2f}  最高 {max(v):6.2f}")

    # 变化分布
    ds = [t_full[c] - t_base[c] for c in pool]
    print(f"\n=== S1（只换样本池）对 total 的影响 ===")
    print(f"  均值 {np.mean(ds):+.2f}  中位 {np.median(ds):+.2f}  "
          f"范围 {min(ds):+.2f} ~ {max(ds):+.2f}")
    nz = sum(1 for d in ds if abs(d) > 0.05)
    print(f"  有变化（>0.05）: {nz}/{len(ds)} 只 ({nz/len(ds)*100:.0f}%)")

    # 按行业看变化
    by_ind = {}
    for c in pool:
        g = l1map.get(c) or "未分类"
        by_ind.setdefault(g, []).append(t_full[c] - t_base[c])
    print(f"\n  行业影响 TOP8（按 |均值变化|）:")
    for g, arr in sorted(by_ind.items(), key=lambda x: -abs(np.mean(x[1])))[:8]:
        print(f"    {g:10s} n={len(arr):4d}  Δ均值 {np.mean(arr):+6.2f}  "
              f"Δ中位 {np.median(arr):+6.2f}")

    # Top20 变化
    rk_base = {c: i for i, (c, _) in enumerate(sorted(t_base.items(), key=lambda x: -x[1]), 1)}
    rk_full = {c: i for i, (c, _) in enumerate(sorted(t_full.items(), key=lambda x: -x[1]), 1)}
    print(f"\n=== Top20 对比 ===")
    print(f"{'名':>3} {'BASE':20s} {'S1 只换样本池':20s}")
    for i in range(20):
        cb = sorted(t_base.items(), key=lambda x: -x[1])[i][0]
        cf = sorted(t_full.items(), key=lambda x: -x[1])[i][0]
        print(f"{i+1:>3} {str(row_of[cb].get('name')):10s} {t_base[cb]:6.2f} | "
              f"{str(row_of[cf].get('name')):10s} {t_full[cf]:6.2f} (原{rk_base[cf]:>4d})")

    top20b = set(c for c, _ in sorted(t_base.items(), key=lambda x: -x[1])[:20])
    top20f = set(c for c, _ in sorted(t_full.items(), key=lambda x: -x[1])[:20])
    print(f"\n  重合 {len(top20b & top20f)}/20")
    print(f"  新进: " + ", ".join(str(row_of[c].get('name')) for c in (top20f - top20b)))
    print(f"  出榜: " + ", ".join(str(row_of[c].get('name')) for c in (top20b - top20f)))

    out = {"date": DATE, "S1_full_pool": {c: round(v, 3) for c, v in t_full.items()},
           "BASE": {c: round(v, 3) for c, v in t_base.items()}}
    with open(os.path.join(HERE, "reports", "_size_s1_sim.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
