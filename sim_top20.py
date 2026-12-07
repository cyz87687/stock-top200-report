"""按 C / D2 口径输出全池前 20 名（只读测算，不写任何产物）。

C  = 真实同业组 rank + 可信度收缩
D2 = 真实同业组 (rank+量级均值) + 可信度收缩
A  = 现状（池内组 rank，无收缩）—— 仅作对照基线
"""
import json
import os

import sim_dominant_v2 as S

HERE = os.path.dirname(os.path.abspath(__file__))


def score_variant_fix(comp, kind, amt_map, shrink=True, k=S.K_CRED, leader_by="rank"):
    """同 score_variant_comp，但 leader 资格与打分项分离。

    leader 判定固定用行业内相对地位（rank 分量），不参与打分的量级项：
      D2 原状 mix_avg = 0.5*rank + 0.5*mag，小盘股 mag 低 → mix 跌破 7.0
      → 掉出 leader → comb = max(size_growth, dom) 反吃小盘成长分（逻辑反向）
    """
    out = {}
    for c6, c in comp.items():
        rk = c["rank"]
        if rk is None:
            continue
        if kind == "rank":
            s = rk
        elif kind == "mix_avg":
            s = 0.5 * rk + 0.5 * c["mag_avg"]
        else:
            raise ValueError(kind)
        w = S.credibility(c["n"], k) if shrink else 1.0
        dom = w * s + (1.0 - w) * S.NEUTRAL if shrink else s
        a = amt_map.get(c6)
        if isinstance(a, (int, float)) and a == a and a < S.E.LIQ_THRESHOLD:
            dom *= S.E.LIQ_PENALTY
        lv = rk if leader_by == "rank" else s
        out[c6] = (round(max(0.0, min(10.0, dom)), 2), lv >= S.LEADER_THR, round(s, 2))
    return out


def main():
    rows, as_of, sw_map, em, amt = S.load_inputs()
    code6s = [S.code6_of(r) for r in rows]
    name_of = {S.code6_of(r): r.get("name") for r in rows}
    l2map = (sw_map or {}).get("l2") or {}
    row_of = {S.code6_of(r): r for r in rows}

    syn_p, n_p = S.syn_pool_group(rows, as_of, em, sw_map)
    comp = S.syn_market_peer(rows, as_of, em, sw_map)

    def validate(name, doms):
        """与生产 score_dominant 比对，确认测算引擎可用。"""
        mm, mx, n = 0, 0.0, 0
        for r in rows:
            c6 = S.code6_of(r)
            prod = r.get("score_dominant")
            got = doms.get(c6)
            if isinstance(prod, (int, float)) and got is not None:
                n += 1
                d = abs(got[0] - prod)
                mx = max(mx, d)
                if d > 0.011:
                    mm += 1
        print(f"[校验] {name}: 可比值 {n} 行, 不一致 {mm} 行, maxdiff {mx:.3f}")

    a_scores = S.module_a_scores(rows, as_of, sw_map, amt)
    dom_a = S.score_variant(syn_p, n_p, amt, shrink=False)
    dom_c = S.score_variant_comp(comp, "rank", amt, shrink=True)
    dom_d2 = S.score_variant_comp(comp, "mix_avg", amt, shrink=True)
    dom_d2f = score_variant_fix(comp, "mix_avg", amt, shrink=True, leader_by="rank")

    validate("A 现状", dom_a)

    res = {}
    for label, doms in (("A", dom_a), ("C", dom_c), ("D2", dom_d2), ("D2f", dom_d2f)):
        tot, comb, rank = S.apply_and_total(rows, doms, a_scores)
        res[label] = (doms, tot, comb, rank)

    # 基准校验：A 的 total 应与生产 total 一致
    mm, mx = 0, 0.0
    for r in rows:
        p = r.get("total")
        c6 = S.code6_of(r)
        if isinstance(p, (int, float)):
            d = abs(res["A"][1].get(c6, 0) - p)
            mx = max(mx, d)
            if d > 0.05:
                mm += 1
    print(f"[校验] A total vs 生产 total: 不一致 {mm}/{len(rows)} 行, maxdiff {mx:.3f}")

    rank_a = res["A"][3]

    for label in ("A", "C", "D2", "D2f"):
        doms, tot, comb, rank = res[label]
        order = sorted(tot.items(), key=lambda x: -x[1])[:20]
        print(f"\n{'='*126}")
        print(f"  {label} 口径 —— 全池前 20 名   (as_of={as_of})")
        print(f"{'='*126}")
        print(f"{'名':>3} {'代码':8s} {'名称':10s} {'申万二级':14s} {'total':>7s} "
              f"{'收缩前':>7s} {'龙头分':>7s} {'合并维':>7s} {'龙头':>4s} {'原排名':>6s} {'变动':>6s}")
        print("-" * 126)
        for i, (c6, t) in enumerate(order, 1):
            r = row_of[c6]
            d = doms.get(c6)
            dom = d[0] if d else None
            raw = d[2] if d else None
            leader = "是" if (d and d[1]) else "否"
            ra = rank_a.get(c6)
            delta = "" if ra is None else f"{ra - i:+d}"
            print(f"{i:>3} {c6:8s} {str(r.get('name')):10s} {str(l2map.get(c6) or '-'):14s} "
                  f"{t:>7.2f} {('%.2f' % raw) if raw is not None else '-':>7s} "
                  f"{('%.2f' % dom) if dom is not None else '-':>7s} "
                  f"{('%.2f' % comb[c6]) if comb.get(c6) is not None else '-':>7s} "
                  f"{leader:>4s} {str(ra):>6s} {delta:>6s}")

    # ---- 三口径 Top20 名单重合度 ----
    sets = {}
    for label in ("A", "C", "D2", "D2f"):
        sets[label] = {c for c, _ in sorted(res[label][1].items(), key=lambda x: -x[1])[:20]}
    print(f"\n=== Top20 名单重合度 ===")
    for a, b in (("A", "C"), ("A", "D2"), ("A", "D2f"), ("C", "D2"), ("C", "D2f"), ("D2", "D2f")):
        inter = sets[a] & sets[b]
        print(f"  {a} ∩ {b}: {len(inter)}/20")
    print(f"  A 有而 C 无（被挤出）: " + ", ".join(
        f"{name_of.get(c, c)}" for c in (sets['A'] - sets["C"])))
    print(f"  C 新进（A 无）: " + ", ".join(
        f"{name_of.get(c, c)}" for c in (sets["C"] - sets['A'])))
    print(f"  A 有而 D2 无（被挤出）: " + ", ".join(
        f"{name_of.get(c, c)}" for c in (sets['A'] - sets["D2"])))
    print(f"  D2 新进（A 无）: " + ", ".join(
        f"{name_of.get(c, c)}" for c in (sets["D2"] - sets['A'])))

    # ---- Top20 龙头构成与分维统计 ----
    print(f"\n=== Top20 构成 ===")
    for label in ("A", "C", "D2", "D2f"):
        doms, tot, comb, rank = res[label]
        top20 = sorted(tot.items(), key=lambda x: -x[1])[:20]
        nL = sum(1 for c6, _ in top20 if doms.get(c6) and doms[c6][1])
        avg = sum(t for _, t in top20) / 20
        print(f"  {label:4s} 龙头 {nL:>2d}/20  非龙头 {20-nL:>2d}  total 均值 {avg:.2f}  "
              f"区间 {top20[-1][1]:.2f}~{top20[0][1]:.2f}")

    # ---- 全池尺度对比（跨口径 total 禁直接比）----
    print(f"\n=== 全池尺度（跨口径 total 不可直接比较）===")
    for label in ("A", "C", "D2", "D2f"):
        doms, tot, comb, rank = res[label]
        dv = [d[0] for d in doms.values()]
        print(f"  {label:4s} dom 均值 {sum(dv)/len(dv):.2f}  龙头数 {sum(1 for d in doms.values() if d[1]):>4d} "
              f"/ {len(dv)}  全池 total 均值 {sum(tot.values())/len(tot):.2f}")


if __name__ == "__main__":
    main()
