"""小市值方案落地架构情景测算 —— 只读。

方案本身解决了「池内行业中性化偏差」，但取消龙头豁免后 comb 的架构必须重定义，
本脚本比较四种架构对 total / Top20 的影响：

  BASE 现状      comb = max(size_growth, dominant)
  C 只换口径     comb = max(新size, dominant)          ← 保留龙头通道
  A 纯小市值     comb = 新size                          ← 删除 dominant
  D 豁免式       comb = dominant(龙头) / 新size(非龙头)  ← 龙头不参与小市值
"""
import json
import os

import numpy as np

import growth_factor_b as gfb
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"


def code6(r):
    c = (r.get("code") or "").lower()
    return c[2:] if len(c) > 6 else c


def main():
    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    rows = scored["results"]
    sim = json.load(open(os.path.join(HERE, "reports", "_size_factor_sim.json"), encoding="utf-8"))
    size_new = sim["size_score"]

    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    w = {k: v for k, v in wj["weights"].items() if isinstance(v, (int, float)) and v > 0}
    dm = wj["dim_max"]

    print(f"权重版本 {scored.get('weights_version')} | 生效维 {sorted(w)} | Σ={sum(w.values()):.4f}")
    print(f"池内 {len(rows)} 只 | 新size 覆盖 {sum(1 for r in rows if size_new.get(code6(r)) is not None)}")

    def total_of(r, comb_val):
        """指定 comb 值，其余维取原值，跑内核合成分。"""
        mr = dict(r.get("missing_reason") or {})
        mr.pop("score_size_comb", None)
        mr.pop("score_size_growth", None)
        c = comb_val
        if isinstance(c, (int, float)) and c == c:
            c, _ = gfb.anchor_gate(float(c), r.get("cagr3"))
        else:
            mr["score_size_comb"] = "data"
        parts = []
        for k, wt in w.items():
            if k == "score_size_comb":
                parts.append((k, c, wt))
            else:
                parts.append((k, r.get(k), wt))
        tot, _ = scale_calc.composite_total(
            parts, dm, weights=w, missing_rule="structural", missing_reason=mr)
        return float(tot), c

    scen = {}

    # BASE
    base = {}
    for r in rows:
        v = r.get("score_size_comb")
        base[code6(r)] = total_of(r, v)[0]
    scen["BASE 现状"] = base

    # C：max(新size, dominant)
    c_map = {}
    for r in rows:
        c6 = code6(r)
        ns = size_new.get(c6)
        dom = r.get("score_dominant")
        cand = [x for x in (ns, dom) if isinstance(x, (int, float))]
        c_map[c6] = total_of(r, max(cand))[0] if cand else total_of(r, None)[0]
    scen["C max(新size,dom)"] = c_map

    # A：纯新size
    a_map = {}
    for r in rows:
        c6 = code6(r)
        ns = size_new.get(c6)
        a_map[c6] = total_of(r, ns)[0] if ns is not None else total_of(r, None)[0]
    scen["A 纯新size"] = a_map

    # D：龙头=dominant，非龙头=新size
    d_map = {}
    for r in rows:
        c6 = code6(r)
        ns = size_new.get(c6)
        dom = r.get("score_dominant")
        is_leader = isinstance(dom, (int, float)) and dom >= 7.0
        v = dom if is_leader else ns
        d_map[c6] = total_of(r, v)[0] if v is not None else total_of(r, None)[0]
    scen["D 豁免式"] = d_map

    # 排名
    ranks = {}
    for k, mp in scen.items():
        order = sorted(mp.items(), key=lambda x: -x[1])
        ranks[k] = {c: i for i, (c, _) in enumerate(order, 1)}

    row_of = {code6(r): r for r in rows}
    print(f"\n=== 各情景全池统计 ===")
    for k, mp in scen.items():
        vals = [v for v in mp.values() if isinstance(v, (int, float))]
        print(f"  {k:18s} total 均值 {np.mean(vals):6.2f}  中位 {np.median(vals):6.2f}  "
              f"最高 {max(vals):6.2f}")

    print(f"\n=== Top20 对比（名次 | BASE | A | C | D）===")
    top20 = {}
    for k in scen:
        top20[k] = [c for c, _ in sorted(scen[k].items(), key=lambda x: -x[1])[:20]]

    print(f"{'':4s} {'BASE 现状':26s} {'A 纯新size':26s}")
    print(f"{'名':>3} {'名称':10s} {'total':>7s} {'sz':>5s} | {'名称':10s} {'total':>7s} {'sz':>5s}")
    for i in range(20):
        out = []
        for k in ("BASE 现状", "A 纯新size"):
            if i < len(top20[k]):
                c = top20[k][i]
                r = row_of[c]
                out.append(f"{str(r.get('name')):10s} {scen[k][c]:>7.2f} "
                           f"{size_new.get(c, float('nan')):>5.1f}")
            else:
                out.append(f"{'-':10s} {'-':>7s} {'-':>5s}")
        print(f"{i+1:>3} " + " | ".join(out))

    print(f"\n{'':4s} {'C max(新size,dom)':26s} {'D 豁免式':26s}")
    print(f"{'名':>3} {'名称':10s} {'total':>7s} {'sz':>5s} | {'名称':10s} {'total':>7s} {'sz':>5s}")
    for i in range(20):
        out = []
        for k in ("C max(新size,dom)", "D 豁免式"):
            if i < len(top20[k]):
                c = top20[k][i]
                r = row_of[c]
                out.append(f"{str(r.get('name')):10s} {scen[k][c]:>7.2f} "
                           f"{size_new.get(c, float('nan')):>5.1f}")
            else:
                out.append(f"{'-':10s} {'-':>7s} {'-':>5s}")
        print(f"{i+1:>3} " + " | ".join(out))

    # 关键个股
    print(f"\n=== 关键个股跨情景 ===")
    watch = ["000833", "300308", "600183", "002558", "301345", "300483"]
    print(f"{'名称':10s} {'dom':>6s} {'旧sg':>6s} {'新sz':>6s} | "
          f"{'BASE':>7s}{'rk':>5s} | {'A':>7s}{'rk':>5s} | {'C':>7s}{'rk':>5s} | {'D':>7s}{'rk':>5s}")
    for c6 in watch:
        r = row_of.get(c6)
        if not r:
            continue
        line = (f"{str(r.get('name')):10s} {r.get('score_dominant') if r.get('score_dominant') is not None else -1:>6.2f} "
                f"{(r.get('score_size_growth') if isinstance(r.get('score_size_growth'), (int, float)) else -1):>6.2f} "
                f"{size_new.get(c6, float('nan')):>6.2f} |")
        for k in ("BASE 现状", "A 纯新size", "C max(新size,dom)", "D 豁免式"):
            line += f" {scen[k][c6]:>7.2f}{ranks[k][c6]:>5d} |"
        print(line)

    # Top20 重合度
    print(f"\n=== Top20 与 BASE 重合度 ===")
    sb = set(top20["BASE 现状"])
    for k in ("A 纯新size", "C max(新size,dom)", "D 豁免式"):
        s = set(top20[k])
        print(f"  {k:18s} {len(sb & s)}/20   新进: "
              + ", ".join(str(row_of[c].get('name')) for c in (s - sb)))
        print(f"  {'':18s} 出榜: " + ", ".join(str(row_of[c].get('name')) for c in (sb - s)))

    # 龙头整体影响
    print(f"\n=== 龙头（dom>=7.0）整体影响 ===")
    lead = [r for r in rows if isinstance(r.get("score_dominant"), (int, float))
            and r["score_dominant"] >= 7.0]
    print(f"龙头 {len(lead)} 只")
    for k in ("A 纯新size", "C max(新size,dom)", "D 豁免式"):
        ds = [scen[k][code6(r)] - scen["BASE 现状"][code6(r)] for r in lead]
        print(f"  {k:18s} total 变化 均值 {np.mean(ds):+6.2f}  中位 {np.median(ds):+6.2f}  "
              f"最低 {min(ds):+6.2f}")
    nonlead = [r for r in rows if not (isinstance(r.get("score_dominant"), (int, float))
                                       and r["score_dominant"] >= 7.0)]
    print(f"非龙头 {len(nonlead)} 只")
    for k in ("A 纯新size", "C max(新size,dom)", "D 豁免式"):
        ds = [scen[k][code6(r)] - scen["BASE 现状"][code6(r)] for r in nonlead]
        print(f"  {k:18s} total 变化 均值 {np.mean(ds):+6.2f}  中位 {np.median(ds):+6.2f}  "
              f"最高 {max(ds):+6.2f}")

    out = {k: {c: round(v, 4) for c, v in mp.items()} for k, mp in scen.items()}
    with open(os.path.join(HERE, "reports", "_size_arch_sim.json"), "w", encoding="utf-8") as f:
        json.dump({"date": DATE, "scenarios": out}, f, ensure_ascii=False)
    print(f"\n结果已存 reports/_size_arch_sim.json")


if __name__ == "__main__":
    main()
