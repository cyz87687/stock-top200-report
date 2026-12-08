# -*- coding: utf-8 -*-
"""L2b 生产实现 vs 离线测算的逐股一致性校验（只读）。

硬门：两维必须与 reports/_size_factor_sim.json / reports/_size_l2c_sim.json
在 12-08 池内逐股一致（容差 0.011），否则不允许改权重、不允许重跑链路。
"""
import json
import os

import ep_size_ind as E

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"


def c6of(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c


def main():
    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    rows = scored["results"]
    as_of = scored.get("date") or DATE
    size_ref = json.load(open(os.path.join(HERE, "reports", "_size_factor_sim.json"),
                              encoding="utf-8"))["size_score"]
    dom_ref = json.load(open(os.path.join(HERE, "reports", "_size_l2c_sim.json"),
                             encoding="utf-8"))["dom_c"]

    # ---- 1) 纯小市值：全市场逐股比对 ----
    uni, meta = E.load_market_universe(as_of)
    size_new, szmeta = E.market_size_factor(as_of, uni, meta)
    bad = [(c, v, size_ref.get(c)) for c, v in size_new.items()
           if c not in size_ref or abs(v - size_ref[c]) > 0.011]
    print(f"[score_size 全市场] n={len(size_new)} / 参考 {len(size_ref)} / 不一致 {len(bad)} / "
          f"maxdiff={max((abs(a - b) if b is not None else 9) for _, a, b in bad) if bad else 0:.4f}")
    print(f"   meta n={szmeta['n']} groups={szmeta['n_groups']} winsor={szmeta['winsor_cut']} "
          f"残差组内均值max={szmeta['eps_abs_group_mean_max']}")
    assert not bad, bad[:5]

    # ---- 2) C 口径 dominant：用 main_pool 当日 amount 复现离线 LIQ 判据 ----
    amt = {}
    raw = json.load(open(os.path.join(HERE, "top500_all_a.json"), encoding="utf-8"))
    for s in (raw.get("main_pool") or []):
        c = c6of(s)
        if isinstance(s.get("amount"), (int, float)):
            amt[c] = float(s["amount"])

    sim_rows = [{"code": r["code"], "price": r.get("price"),
                 "circ_mv": r.get("circ_mv"),
                 "score_growth": r.get("score_growth"),
                 "avg_amt_20d": amt.get(c6of(r))} for r in rows]
    peer = E.peer_syn_scores(sim_rows, as_of)
    got = {}
    for c, v in peer.items():
        s = v["score"]
        a = amt.get(c)
        if isinstance(a, (int, float)) and a == a and a < E.LIQ_THRESHOLD:
            s *= E.LIQ_PENALTY
        got[c] = round(max(0.0, min(10.0, s)), 2)
    pool = [c6of(r) for r in rows]
    bad2 = [(c, got.get(c), dom_ref.get(c)) for c in pool
            if c in dom_ref and (got.get(c) is None or abs(got[c] - dom_ref[c]) > 0.011)]
    print(f"[score_dominant C口径 池内] n={len(pool)} / 参考 {len(dom_ref)} / 不一致 {len(bad2)} / "
          f"maxdiff={max((abs(a - b) if b is not None else 9) for _, a, b in bad2) if bad2 else 0:.4f}")
    assert not bad2, bad2[:5]

    # ---- 3) score_rows 端到端写回（两维都走生产入口）----
    erows = [dict(r) for r in sim_rows]
    for r in erows:
        for k in ("score_ep", "score_size_growth", "score_dominant", "score_size",
                  "score_size_comb", "missing_reason"):
            r.pop(k, None)
    E.score_rows(erows, as_of)
    bad3 = []
    for r in erows:
        c = c6of(r)
        if c in size_ref and abs((r.get("score_size") or -99) - size_ref[c]) > 0.011:
            bad3.append(("size", c, r.get("score_size"), size_ref[c]))
        if c in dom_ref and abs((r.get("score_dominant") or -99) - dom_ref[c]) > 0.011:
            bad3.append(("dom", c, r.get("score_dominant"), dom_ref[c]))
    cov_s = sum(1 for r in erows if isinstance(r.get("score_size"), (int, float)))
    cov_d = sum(1 for r in erows if isinstance(r.get("score_dominant"), (int, float)))
    print(f"[score_rows 端到端] 池内 size 覆盖 {cov_s}/{len(erows)} dom 覆盖 {cov_d}/{len(erows)} "
          f"不一致 {len(bad3)}")
    assert not bad3, bad3[:5]

    print("\nPASS：L2b 两维生产实现与离线测算逐股一致，可以继续改权重与链路。")


if __name__ == "__main__":
    main()
