# -*- coding: utf-8 -*-
"""小市值方案「第二级 / 第三级」前20名单测算 —— 只读，不改生产。

第二级（拆维）  size 维拆成两个独立维：
    score_size      = 方案口径纯小市值分（log_mv → 行业内 winsorize → 行业中性残差 → PIT → 1-pit）
    score_dominant  = 行业龙头分（生产原值，不做任何改动）
    权重分配需裁决：主案等分 0.10 / 0.10（原 score_size_comb=0.20 拆分，Σ 仍 =1.00）
    敏感性：0.08/0.12、0.12/0.08
    维度 7 → 8

第三级（纯小市值）  comb = 新 size（删除 dominant 通道），权重仍 0.20，维度 7
    两种子口径：
      L3-free  = 纯市值分，**不装** anchor_gate（成长存量门槛对纯市值因子无语义）
      L3-gated = 装 anchor_gate，与 reports/feasibility_size_factor_2026-12-08.md
                 的 A 情景一致（该报告榜首 80.95 为 gated 版）

统一约定：
  · 合成分走 scale_calc.composite_total(missing_rule="structural")，与生产同函数同参
  · dim_max / 权重全部从 factor_weights.json 读，禁硬编码
  · 仅分数计算，不写 scored、不改权重、不改任何生产产物
"""
import json
import os
import statistics

import growth_factor_b as gfb
import scale_calc

HERE = os.path.dirname(os.path.abspath(__file__))
DATE = "2026-12-08"


def code6(r):
    c = (r.get("code") or "").strip().lower()
    return c[2:] if len(c) > 6 else c


def isnum(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def main():
    scored = json.load(open(os.path.join(HERE, f"top200_scored_{DATE}.json"), encoding="utf-8"))
    rows = scored["results"]
    sim = json.load(open(os.path.join(HERE, "reports", "_size_factor_sim.json"), encoding="utf-8"))
    size_new = sim["size_score"]
    sw = json.load(open(os.path.join(HERE, "sector", "sw_map.json"), encoding="utf-8"))
    l1map = sw.get("l1") or {}
    l2map = sw.get("l2") or {}

    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    w0 = {k: v for k, v in wj["weights"].items() if isnum(v) and v > 0}
    dm = wj["dim_max"]

    print(f"权重版本 {scored.get('weights_version')} | 生效维 {sorted(w0)} | Σ={sum(w0.values()):.4f}")
    print(f"池内 {len(rows)} 只 | 新 size 覆盖 {sum(1 for r in rows if size_new.get(code6(r)) is not None)}")

    def build_total(r, override, w):
        """override: {dim: value}，其余维取 r 原值；结构性缺维剔分母。"""
        c6 = code6(r)
        mr = dict(r.get("missing_reason") or {})
        parts = []
        for k, wt in w.items():
            if k in override:
                v = override[k]
            elif k == "score_size" and k not in (r or {}):
                v = size_new.get(c6)
            else:
                v = r.get(k)
            if not isnum(v):
                mr.setdefault(k, "data")
            else:
                mr.pop(k, None)
            parts.append((k, v, wt))
        tot, _ms = scale_calc.composite_total(
            parts, dm, weights=w, missing_rule="structural", missing_reason=mr)
        return float(tot)

    # ---------------- BASE：现状 7 维（comb = 生产原值，anchor_gate 已在 step2 装过）
    base = {code6(r): build_total(r, {}, w0) for r in rows}

    # ---------------- 第二级：8 维拆维
    def l2_weights(ws, wd):
        w = {k: v for k, v in w0.items() if k != "score_size_comb"}
        w["score_size"] = ws
        w["score_dominant"] = wd
        return w

    l2 = {}
    for tag, (ws, wd) in {
        "L2 0.10/0.10": (0.10, 0.10),
        "L2 0.08/0.12": (0.08, 0.12),
        "L2 0.12/0.08": (0.12, 0.08),
    }.items():
        w = l2_weights(ws, wd)
        mp = {}
        for r in rows:
            c6 = code6(r)
            mp[c6] = build_total(r, {"score_size": size_new.get(c6),
                                     "score_dominant": r.get("score_dominant")}, w)
        l2[tag] = mp
        assert abs(sum(w.values()) - 1.0) < 1e-9, (tag, sum(w.values()))

    # ---------------- 第三级：comb = 新 size（7 维）
    l3 = {}
    mp_free, mp_gated = {}, {}
    for r in rows:
        c6 = code6(r)
        ns = size_new.get(c6)
        mp_free[c6] = build_total(r, {"score_size_comb": ns}, w0)
        g = ns
        if isnum(g):
            g, _ = gfb.anchor_gate(float(g), r.get("cagr3"))
        mp_gated[c6] = build_total(r, {"score_size_comb": g}, w0)
    l3["L3-free 纯市值(不装门)"] = mp_free
    l3["L3-gated 纯市值(装门)"] = mp_gated

    scen = {"BASE": base, **l2, **l3}

    def rank_of(mp):
        return {c: i for i, (c, _) in enumerate(sorted(mp.items(), key=lambda x: -x[1]), 1)}

    ranks = {k: rank_of(v) for k, v in scen.items()}
    row_of = {code6(r): r for r in rows}
    nm = {c: r.get("name") for c, r in row_of.items()}

    print("\n=== 全池统计 ===")
    for k, mp in scen.items():
        vals = list(mp.values())
        print(f"  {k:24s} 均值 {statistics.mean(vals):6.2f}  中位 {statistics.median(vals):6.2f}  "
              f"最高 {max(vals):6.2f}")

    base_top = [c for c, _ in sorted(base.items(), key=lambda x: -x[1])[:20]]
    sbase = set(base_top)
    print("\n=== Top20 与 BASE 重合 ===")
    for k in list(l2) + list(l3):
        s = {c for c, _ in sorted(scen[k].items(), key=lambda x: -x[1])[:20]}
        print(f"  {k:24s} {len(sbase & s)}/20  新进: "
              + ", ".join(str(nm[c]) for c in sorted(s - sbase))[:160])
        print(f"  {'':24s} 出榜: " + ", ".join(str(nm[c]) for c in sorted(sbase - s))[:160])

    lead = [code6(r) for r in rows if isnum(r.get("score_dominant")) and r["score_dominant"] >= 7.0]
    print(f"\n=== 龙头（dom>=7.0，{len(lead)} 只）total 变化 ===")
    for k in list(l2) + list(l3):
        ds = [scen[k][c] - base[c] for c in lead]
        print(f"  {k:24s} 均值 {statistics.mean(ds):+6.2f}  中位 {statistics.median(ds):+6.2f}  "
              f"最低 {min(ds):+6.2f}")

    # ---------------- 打印名单
    def dump(title, key):
        print(f"\n{'='*104}\n{title}\n{'='*104}")
        print(f"{'名':>3} {'代码':8s} {'名称':10s} {'total':>7s} {'新size':>7s} {'dom':>6s} "
              f"{'申万一级':10s} {'BASE名次':>8s} {'变动':>6s}")
        for i, (c, v) in enumerate(sorted(scen[key].items(), key=lambda x: -x[1])[:20], 1):
            r = row_of[c]
            ns = size_new.get(c)
            dom = r.get("score_dominant")
            br = ranks["BASE"].get(c)
            print(f"{i:>3} {c:8s} {str(nm[c])[:10]:10s} {v:>7.2f} "
                  f"{(f'{ns:.2f}' if isnum(ns) else '-'):>7s} "
                  f"{(f'{dom:.2f}' if isnum(dom) else '-'):>6s} "
                  f"{str(l1map.get(c) or '—')[:10]:10s} {br if br else '-':>8} "
                  f"{(f'{br-i:+d}' if br else 'NEW'):>6s}")

    dump("第二级 · size 维拆分（0.10 / 0.10） · Top20", "L2 0.10/0.10")
    dump("第三级 · 纯小市值（不装 anchor_gate） · Top20", "L3-free 纯市值(不装门)")
    dump("第三级对照 · 纯小市值（装 anchor_gate，= 报告的 A 情景） · Top20", "L3-gated 纯市值(装门)")

    # BASE 前20 供对照
    print(f"\n=== BASE 现状 Top20 ===")
    for i, c in enumerate(base_top, 1):
        print(f"{i:>3} {c:8s} {str(nm[c])[:10]:10s} {base[c]:>7.2f} dom="
              f"{(f'{row_of[c].get(chr(115)+chr(99)+chr(111)+chr(114)+chr(101)+chr(95)+chr(100)+chr(111)+chr(109)+chr(105)+chr(110)+chr(97)+chr(110)+chr(116)):.2f}' if isnum(row_of[c].get('score_dominant')) else '-')}")

    # 关键个股
    print(f"\n=== 关键个股跨方案 ===")
    watch = ["000833", "300308", "600183", "002558", "301345", "688516", "600066"]
    head = f"{'名称':10s}{'BASE':>9s}{'L2':>9s}{'L3f':>9s}{'L3g':>9s}"
    print(head)
    for c in watch:
        if c not in row_of:
            continue
        print(f"{str(nm[c])[:10]:10s}"
              f"{base[c]:>7.2f}({ranks['BASE'][c]:>3})"
              f"{l2['L2 0.10/0.10'][c]:>7.2f}({ranks['L2 0.10/0.10'][c]:>3})"
              f"{mp_free[c]:>7.2f}({ranks['L3-free 纯市值(不装门)'][c]:>3})"
              f"{mp_gated[c]:>7.2f}({ranks['L3-gated 纯市值(装门)'][c]:>3})")

    # 二级权重敏感性：Top20 交集
    print(f"\n=== 二级权重敏感性（相对 0.10/0.10 的 Top20 重合）===")
    s_std = {c for c, _ in sorted(l2["L2 0.10/0.10"].items(), key=lambda x: -x[1])[:20]}
    for tag in ("L2 0.08/0.12", "L2 0.12/0.08"):
        s = {c for c, _ in sorted(l2[tag].items(), key=lambda x: -x[1])[:20]}
        print(f"  {tag:14s} {len(s_std & s)}/20")

    out = {"date": DATE, "base": base, **l2, **l3}
    with open(os.path.join(HERE, "reports", "_size_l2l3_sim.json"), "w", encoding="utf-8") as f:
        json.dump({k: {c: round(v, 4) for c, v in mp.items()} for k, mp in out.items() if isinstance(mp, dict)},
                  f, ensure_ascii=False)
    print("\n结果已存 reports/_size_l2l3_sim.json")


if __name__ == "__main__":
    main()
