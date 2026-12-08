# -*- coding: utf-8 -*-
"""第二级组合版 L2b：拆维(size 0.10 / dominant 0.10) + dominant 采用 C 口径（真实同业组+信度收缩）

用途：第二级单独落地时，小组免费满分问题仍在（粤桂 dom=10.00 保持满分 → 仍第1）。
本脚本给出「拆维 + 龙头口径修正」叠加后的前20，供裁决参考。只读，不写生产。
"""
import json
import os
import statistics

import ep_size_ind as E
import scale_calc
import sim_dominant_v2 as S

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"


def c6(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 else c


def isnum(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def main():
    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    rows = scored["results"]
    as_of = scored.get("date") or DATE
    sw = json.load(open(os.path.join(HERE, "sector", "sw_map.json"), encoding="utf-8"))
    l1map = sw.get("l1") or {}
    size_new = json.load(open(os.path.join(HERE, "reports", "_size_factor_sim.json"),
                              encoding="utf-8"))["size_score"]
    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    w0 = {k: v for k, v in wj["weights"].items() if isnum(v) and v > 0}
    dm = wj["dim_max"]

    em = E.load_em_all()
    amt = {}
    try:
        raw = json.load(open(os.path.join(HERE, "top500_all_a.json"), encoding="utf-8"))
        for s in (raw.get("main_pool") or []):
            k = (s.get("code") or "").strip().lower()
            if len(k) > 6:
                k = k[2:]
            if isnum(s.get("amount")):
                amt[k] = float(s["amount"])
    except Exception as e:
        print("amount 读取失败", e)

    comp = S.syn_market_peer(rows, as_of, em, sw)
    dom_c = S.score_variant_comp(comp, "rank", amt, shrink=True)
    print(f"C 口径 dom 覆盖 {len(dom_c)} 只 / 池内 {len(rows)}")

    w = {k: v for k, v in w0.items() if k != "score_size_comb"}
    w["score_size"] = 0.10
    w["score_dominant"] = 0.10
    assert abs(sum(w.values()) - 1.0) < 1e-9

    def tot(r, dom_val):
        mr = dict(r.get("missing_reason") or {})
        parts = []
        for k, wt in w.items():
            if k == "score_size":
                v = size_new.get(c6(r))
            elif k == "score_dominant":
                v = dom_val
            else:
                v = r.get(k)
            if not isnum(v):
                mr.setdefault(k, "data")
            else:
                mr.pop(k, None)
            parts.append((k, v, wt))
        t, _ = scale_calc.composite_total(parts, dm, weights=w, missing_rule="structural",
                                          missing_reason=mr)
        return float(t)

    base = json.load(open(os.path.join(HERE, "reports", "_size_l2l3_sim.json"),
                          encoding="utf-8"))["base"]
    mp = {}
    for r in rows:
        c = c6(r)
        d = dom_c.get(c)
        mp[c] = tot(r, d[0] if d else r.get("score_dominant"))

    row_of = {c6(r): r for r in rows}
    rank = {c: i for i, (c, _) in enumerate(sorted(mp.items(), key=lambda x: -x[1]), 1)}
    brank = {c: i for i, (c, _) in enumerate(sorted(base.items(), key=lambda x: -x[1]), 1)}

    print(f"\n全池 均值 {statistics.mean(mp.values()):.2f} 中位 {statistics.median(mp.values()):.2f} "
          f"最高 {max(mp.values()):.2f}（BASE 最高 {max(base.values()):.2f}）")
    btop = {c for c, _ in sorted(base.items(), key=lambda x: -x[1])[:20]}
    top = {c for c, _ in sorted(mp.items(), key=lambda x: -x[1])[:20]}
    print(f"Top20 与 BASE 重合 {len(btop & top)}/20")

    print(f"\n{'名':>3} {'代码':8s} {'名称':10s} {'total':>7s} {'sz':>6s} {'domC':>6s} {'原dom':>6s} "
          f"{'申万一级':10s} {'BASE':>6s} {'变动':>5s}")
    for i, (c, v) in enumerate(sorted(mp.items(), key=lambda x: -x[1])[:20], 1):
        r = row_of[c]
        d = dom_c.get(c)
        print(f"{i:>3} {c:8s} {str(r.get('name'))[:10]:10s} {v:>7.2f} "
              f"{size_new.get(c, float('nan')):>6.2f} {d[0] if d else float('nan'):>6.2f} "
              f"{r.get('score_dominant') if isnum(r.get('score_dominant')) else float('nan'):>6.2f} "
              f"{str(l1map.get(c) or '—')[:10]:10s} {brank[c]:>6} {brank[c]-i:>+5}")

    for c in ("000833", "300308", "600183", "002558", "301345", "301607"):
        if c in row_of:
            d = dom_c.get(c)
            print(f"  {str(row_of[c].get('name')):10s} total {mp[c]:6.2f} 第{rank[c]:>3} | "
                  f"domC {(d[0] if d else float('nan')):5.2f} (原 {row_of[c].get('score_dominant')})")

    with open(os.path.join(HERE, "reports", "_size_l2c_sim.json"), "w", encoding="utf-8") as f:
        json.dump({"date": DATE, "L2b": {c: round(v, 4) for c, v in mp.items()},
                   "dom_c": {c: v[0] for c, v in dom_c.items()}}, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
