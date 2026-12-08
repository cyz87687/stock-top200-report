# -*- coding: utf-8 -*-
"""L2b 8 维合成分校验：当前 scored 字段重算 = 当前 scored total（只读）。

用 ep_size_ind.score_rows 重算两维，再走 scale_calc.composite_total
（8 个生效维、factor_weights.json、missing_rule=structural），
与 top200_scored_<date>.json 的 total 逐股比对。

reports/_size_l2c_sim.json 是重跑前的离线测算快照，复用了当时的其余维度；
生产链路重跑后中间态维度已变化，因此它只能作为参考漂移披露，不能作为
total 判据。权威判据是同一份 scored 产物内「字段 → total」的自洽性。
"""
import json
import os
import statistics

import ep_size_ind as E
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"


def c6of(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c


def main():
    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    rows = scored["results"]
    as_of = scored.get("date") or DATE
    ref = json.load(open(os.path.join(HERE, "reports", "_size_l2c_sim.json"), encoding="utf-8"))["L2b"]
    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    w = {k: v for k, v in wj["weights"].items() if v > 0}
    dm = wj["dim_max"]
    print(f"生效维 {sorted(w)}  Σ={sum(w.values()):.4f}  version={wj['version']}")

    raw = json.load(open(os.path.join(HERE, "top500_all_a.json"), encoding="utf-8"))
    amt = {}
    for s in (raw.get("main_pool") or []):
        c = c6of(s)
        if isinstance(s.get("amount"), (int, float)):
            amt[c] = float(s["amount"])
    erows = [{"code": r["code"], "price": r.get("price"), "circ_mv": r.get("circ_mv"),
              "score_growth": r.get("score_growth"), "avg_amt_20d": amt.get(c6of(r))} for r in rows]
    E.score_rows(erows, as_of)
    new2 = {c6of(r): (r.get("score_size"), r.get("score_dominant")) for r in erows}

    recalc = []
    for r in rows:
        c = c6of(r)
        sz, dom = new2[c]
        mr = dict(r.get("missing_reason") or {})
        parts = []
        for k, wt in w.items():
            v = sz if k == "score_size" else (dom if k == "score_dominant" else r.get(k))
            parts.append((k, v, wt))
            if v is None:
                mr.setdefault(k, "data")
            else:
                mr.pop(k, None)
        tot, _ = scale_calc.composite_total(parts, dm, weights=w,
                                            missing_rule="structural", missing_reason=mr)
        recalc.append((c, r.get("name"), float(tot), float(r["total"])))

    # 权威判据：同一份 scored 产物内，落盘字段按 8 维权重重算后必须等于落盘 total。
    dif = [t - st for _, _, t, st in recalc]
    bad = [(c, name, round(t, 2), round(st, 2), round(d, 2))
           for (c, name, t, st), d in zip(recalc, dif) if abs(d) > 0.011]
    print(f"[权威] scored 字段重算 vs scored.total: n={len(dif)} 不一致 {len(bad)} "
          f"maxabs {max(abs(x) for x in dif):.4f} mean {statistics.mean(dif):+.5f}")
    print("前5差异:", bad[:5])
    assert not bad, "step2 total 与当前 scored 8 维口径不一致"

    # 参考披露：离线快照早于生产重跑，其余维度已变化，不作为通过/失败判据。
    ref_dif = [t - ref.get(c, float("nan")) for c, _, t, _ in recalc]
    print(f"[参考] 重算 total vs 离线 L2b 快照: n={len(ref_dif)} "
          f"Δ>0.011 {sum(abs(x) > 0.011 for x in ref_dif)} "
          f"maxabs {max(abs(x) for x in ref_dif):.4f} "
          f"mean {statistics.mean(ref_dif):+.5f}")
    print("  说明：离线快照复用重跑前其余维度；仅两维逐股一致性由 verify_l2b_implementation.py 判定。")
    print("\nPASS：step2 total = 当前 scored 8 维口径；离线快照漂移已披露，不影响生产自洽性。")


if __name__ == "__main__":
    main()
