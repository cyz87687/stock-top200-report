# -*- coding: utf-8 -*-
"""方案测算（非生产）：行业龙头 score_dominant 口径重构 —— 真实同业组 + 可信度收缩 + 份额量级

背景（2026-12-07 粤桂股份榜首核查）：
  现行 group_rank10 在**池内**申万二级组内 rank，组内仅 3 只时第一名天然 10.0/5.0/0.0。
  综合Ⅱ 本池 3 只 → 粤桂「3 只里最大」拿 score_dominant=10.0（权重 0.20），
  但其 TTM 营收 48.6 亿在综合Ⅱ**全市场 20 只**里只排第 3，市值全池分位 66.8%。

设计约束（老大 2026-12-07 指令）：
  ① 禁「组内 3 只排第一即满分」的粗暴口径；
  ② 不做简单行业映射、不用硬编码行业名单 —— 行业分组只用申万成分表
     （sector/sw_map.json 的 l2_members，本就是分类数据源，不是主题映射）。

候选口径（同一管线，仅 syn 与信度 w 不同）：
  A 现状基准      : 池内组 rank（复现校验用，必须与生产零误差）
  B 池内组+收缩   : score = w*syn + (1-w)*5.0,  w=n/(n+K)（最小改动）
  C 真实同业组rank : peer = sw_map.l2_members[l2] ∩ EM有PIT数据；份额分母=同业合计；
                     syn = 0.5*rev_rank + 0.5*prof_rank；w=n/(n+K) 收缩到中性
  D1 同业组+量级(max)  : syn = 0.5*rank + 0.5*mag，mag=10*clip(max(rev,prof)份额/S_REF,0,1)
  D2 同业组+量级(均值) : mag = 0.5*mag(rev) + 0.5*mag(prof)   ← 推荐，防单一口径量级虚高

统一约定（与生产一致）：
  · PIT：ep_size_ind.pit_period / pit_ttm_pair（判据复用，不自实现）
  · LIQ：当日 amount < LIQ_THRESHOLD → dom ×= LIQ_PENALTY（amount 取 top500_all_a.json，
    与 step2 _elig_map 同源；生产 avg_amt_20d 即当日 amount 近似——老大选定口径）
  · 合成分：scale_calc.composite_total(missing_rule="structural")，结构性缺维剔分母、
    真缺数据按 0（与 apply_sector_momentum 生产路径同函数、同参）
  · is_leader 分区阈值 DOM_LEADER_THR=7.0 不变（作用在收缩前的 syn 上）
  · 不改任何权重（factor_weights.json）——只改维度输入值

用法：python sim_dominant_v2.py   （只读，不写任何生产产物）
"""
import json
import os
from collections import defaultdict

import numpy as np

import ep_size_ind as E
import scale_calc
import growth_factor_b as gfb

HERE = os.path.dirname(os.path.abspath(__file__))
SCORED = os.path.join(HERE, "top200_scored_2026-12-07.json")
POOL_SRC = os.path.join(HERE, "top500_all_a.json")

K_CRED = 10.0        # 可信度半衰样本数：n=K 时 w=0.5
S_REF = 0.20         # 量级满分参考：20% 行业业务份额 = 龙头量级满分
NEUTRAL = E.DOM_NEUTRAL
LEADER_THR = E.DOM_LEADER_THR


# ---------------------------------------------------------------- 输入

def load_inputs():
    d = json.load(open(SCORED, encoding="utf-8"))
    rows = d["results"]
    as_of = d.get("date") or "2026-12-07"
    sw_map = json.load(open(os.path.join(HERE, "sector", "sw_map.json"), encoding="utf-8"))
    em = E.load_em_all()
    # 当日 amount（生产 LIQ 判据输入，与 step2 _elig_map 同源）
    amt = {}
    try:
        raw = json.load(open(POOL_SRC, encoding="utf-8"))
        for s in (raw.get("main_pool") or []):
            c = (s.get("code") or "").strip().lower()
            if len(c) > 6:
                c = c[2:]
            a = s.get("amount")
            if isinstance(a, (int, float)):
                amt[c] = float(a)
    except Exception:
        pass
    return rows, as_of, sw_map, em, amt


def pit_pair(em, c6, as_of):
    ind = em.get(c6)
    if not ind:
        return None, None
    periods_desc = sorted({p for dd in ind.values() for p in dd}, reverse=True)
    P = E.pit_period(periods_desc, as_of)
    if not P:
        return None, None
    return E.pit_ttm_pair(ind, P)


def shares_of(peers, as_of, em):
    """peers: [c6,...] → {c6: (rev_share, prof_share)}（正数求和分母，与 build_shares 同约定）。"""
    data = {}
    rev_sum = prof_sum = 0.0
    for c6 in peers:
        rev, prof = pit_pair(em, c6, as_of)
        data[c6] = (rev, prof)
        if isinstance(rev, (int, float)) and rev > 0:
            rev_sum += rev
        if isinstance(prof, (int, float)) and prof > 0:
            prof_sum += prof
    out = {}
    for c6, (rev, prof) in data.items():
        rs = (rev / rev_sum) if (isinstance(rev, (int, float)) and rev_sum > 0) else None
        ps = (prof / prof_sum) if (isinstance(prof, (int, float)) and prof_sum > 0) else None
        out[c6] = (rs, ps)
    return out


def rank_blend(share_map):
    """{c6:(rs,ps)} → {c6: 0.5*rev_rank + 0.5*prof_rank}（组内 rank10）。"""
    rev_d = {c: v[0] for c, v in share_map.items() if v[0] is not None}
    prof_d = {c: v[1] for c, v in share_map.items() if v[1] is not None}
    rr = E.rank10(rev_d) if len(rev_d) >= 2 else {c: NEUTRAL for c in rev_d}
    pr = E.rank10(prof_d) if len(prof_d) >= 2 else {c: NEUTRAL for c in prof_d}
    out = {}
    for c in share_map:
        rv, pv = rr.get(c), pr.get(c)
        if rv is not None and pv is not None:
            out[c] = E.DOM_REV_W * rv + E.DOM_PROFIT_W * pv
    return out


def credibility(n, k=K_CRED):
    if not isinstance(n, int) or n < 2:
        return 0.0
    return n / (n + k)


def code6_of(r):
    code = (r.get("code") or "").strip().lower()
    return code[2:] if len(code) > 6 and code[:2] in ("sh", "sz", "bj") else code


# ---------------------------------------------------------------- 各口径 syn

def syn_pool_group(rows, as_of, em, sw_map):
    """A/B：现行池内组（复现 build_shares + group_rank10 语义）。"""
    shares = E.build_shares(rows, as_of, em, sw_map, mv_key="circ_mv")
    l2map = (sw_map or {}).get("l2") or {}
    rev_grp, prof_grp = defaultdict(list), defaultdict(list)
    for c6, s in shares.items():
        l2 = l2map.get(c6)
        if not l2:
            continue
        if isinstance(s["rev_share"], (int, float)):
            rev_grp[l2].append((c6, s["rev_share"]))
        if isinstance(s["profit_share"], (int, float)):
            prof_grp[l2].append((c6, s["profit_share"]))
    rev_rank = E.group_rank10(rev_grp)
    prof_rank = E.group_rank10(prof_grp)
    syn, n_grp = {}, {}
    for c6 in shares:
        rv, pv = rev_rank.get(c6), prof_rank.get(c6)
        if rv is not None and pv is not None:
            syn[c6] = E.DOM_REV_W * rv + E.DOM_PROFIT_W * pv
        l2 = l2map.get(c6)
        arr = rev_grp.get(l2) or []
        n_grp[c6] = len(arr)
    return syn, n_grp


def syn_market_peer(rows, as_of, em, sw_map):
    """C/D：真实申万二级同业组（l2_members ∩ EM 有 PIT 数据）。

    返回 per-c6 分量字典：
      rank  : 0.5*rev_rank + 0.5*prof_rank（组内）
      mag_max  : 10*clip(max(rs,ps)/S_REF,0,1)
      mag_avg  : 0.5*10*clip(rs/S_REF,0,1) + 0.5*10*clip(ps/S_REF,0,1)
      n / cov / shares
    """
    l2map = (sw_map or {}).get("l2") or {}
    l2mem = (sw_map or {}).get("l2_members") or {}
    pool_c6 = {code6_of(r) for r in rows}

    comp = {}
    for l2, mem in l2mem.items():
        peers = []
        for c6 in mem:
            rev, prof = pit_pair(em, c6, as_of)
            if rev is not None or prof is not None:
                peers.append(c6)
        if not any(c in pool_c6 for c in peers):
            continue
        sm = shares_of(peers, as_of, em)
        sr = rank_blend(sm)
        n = len(peers)
        cov = n / max(1, len(mem))
        for c6 in peers:
            rs, ps = sm[c6]
            comp[c6] = {
                "rank": sr.get(c6),
                "shares": (rs, ps),
                "n": n,
                "cov": round(cov, 3),
                "l2": l2,
            }
            biz_max = max([x for x in (rs, ps) if isinstance(x, (int, float))] or [0.0])
            mag_max = 10.0 * min(1.0, max(0.0, biz_max / S_REF))
            mrs = 10.0 * min(1.0, max(0.0, (rs or 0.0) / S_REF))
            mps = 10.0 * min(1.0, max(0.0, (ps or 0.0) / S_REF))
            comp[c6]["mag_max"] = mag_max
            comp[c6]["mag_avg"] = 0.5 * mrs + 0.5 * mps
    return comp


# ---------------------------------------------------------------- 计分与合成分

def score_variant(syn_map, n_map, amt_map, shrink, k=K_CRED):
    """syn → {c6: (dom, is_leader, syn_raw)}。shrink=False 为现状；LIQ 与生产同判据。"""
    out = {}
    for c6, s in syn_map.items():
        if shrink:
            w = credibility(n_map.get(c6, 0), k)
            dom = w * s + (1.0 - w) * NEUTRAL
        else:
            dom = s
        a = amt_map.get(c6)
        if isinstance(a, (int, float)) and a == a and a < E.LIQ_THRESHOLD:
            dom *= E.LIQ_PENALTY
        out[c6] = (round(max(0.0, min(10.0, dom)), 2), s >= LEADER_THR, round(s, 2))
    return out


def score_variant_comp(comp, kind, amt_map, shrink, k=K_CRED):
    """基于 syn_market_peer 分量表打分。kind: 'rank' | 'mag_max' | 'mag_avg' | 'mix_max' | 'mix_avg'"""
    syn_map, n_map = {}, {}
    for c6, c in comp.items():
        rk = c["rank"]
        if rk is None:
            continue
        if kind == "rank":
            s = rk
        elif kind == "mag_max":
            s = c["mag_max"]
        elif kind == "mag_avg":
            s = c["mag_avg"]
        elif kind == "mix_max":
            s = 0.5 * rk + 0.5 * c["mag_max"]
        elif kind == "mix_avg":
            s = 0.5 * rk + 0.5 * c["mag_avg"]
        else:
            raise ValueError(kind)
        syn_map[c6] = s
        n_map[c6] = c["n"]
    return score_variant(syn_map, n_map, amt_map, shrink, k)


def module_a_scores(rows, as_of, sw_map, amt_map):
    """重算模块A（小盘成长），供 leader↔非 leader 翻转时取用。与生产同函数同参。"""
    szi = []
    for r in rows:
        mv = r.get("circ_mv")
        if isinstance(mv, (int, float)) and mv > 0:
            szi.append((code6_of(r), E.sector_l1_of(code6_of(r), sw_map), mv))
    szi_z, _ = E.group_winsorize_zneg(szi)
    mc_raw = E.rank10(szi_z) if len(szi_z) >= 10 else {}
    a_raw = {}
    for r in rows:
        c6 = code6_of(r)
        raw = mc_raw.get(c6)
        if raw is None:
            continue
        val = E.interact_size_growth(raw, r.get("score_growth"), amt_map.get(c6))
        if val is None:
            continue
        a_raw[c6] = val
    pos = {c: v for c, v in a_raw.items() if v > 0}
    a_score = E.rank10(pos) if len(pos) >= 10 else {}
    out = {}
    for c6, val in a_raw.items():
        out[c6] = a_score.get(c6, 0.0) if val > 0 else 0.0
    return out


def apply_and_total(rows, dom_scores, a_scores):
    """dom_scores: {c6:(dom,is_leader,syn_raw)} → 新 score_size_comb + 生产同款 total + 排名。

    合成分与 apply_sector_momentum 生产路径同函数同参：
      scale_calc.composite_total(missing_rule="structural", missing_reason=…)
      结构性缺维剔分母、真缺数据按 0。
    """
    wj = json.load(open(os.path.join(HERE, "factor_weights.json"), encoding="utf-8"))
    w = {k: v for k, v in wj["weights"].items() if isinstance(v, (int, float)) and v > 0}
    dm = wj["dim_max"]
    tot_map, comb = {}, {}
    for r in rows:
        c6 = code6_of(r)
        mr = dict(r.get("missing_reason") or {})
        d = dom_scores.get(c6)
        if d is None:
            c = r.get("score_size_comb")          # 无同业组信息 → 保持原值（不制造新缺失）
            is_leader = False
        else:
            new_dom, is_leader, _ = d
            if is_leader:
                c = new_dom                        # 龙头：size_growth 结构性不适用
                mr["score_size_growth"] = "structural"
            else:
                sg = r.get("score_size_growth")
                if not (isinstance(sg, (int, float)) and sg == sg):
                    sg = a_scores.get(c6)
                sg_ok = isinstance(sg, (int, float)) and sg == sg
                c = max(float(sg), float(new_dom)) if sg_ok else new_dom
                mr.pop("score_size_growth", None)
        # 与 step2 合并块一致：合并维过 G1 成长存量门槛（cagr3 缺失/≤0 → 封顶 5.0）
        if isinstance(c, (int, float)) and c == c:
            c, _ag = gfb.anchor_gate(float(c), r.get("cagr3"))
        comb[c6] = c
        parts = []
        for k, wt in w.items():
            if k == "score_size_comb":
                parts.append((k, c, wt))
            else:
                parts.append((k, r.get(k), wt))
        if c is None or (isinstance(c, float) and c != c):
            mr["score_size_comb"] = "data"
        total, _ms = scale_calc.composite_total(
            parts, dm, weights=w, missing_rule="structural", missing_reason=mr)
        tot_map[c6] = float(total)
    order = sorted(tot_map.items(), key=lambda x: -x[1])
    rank = {c: i for i, (c, _) in enumerate(order, 1)}
    return tot_map, comb, rank


# ---------------------------------------------------------------- 报告

def fmt_pct(x):
    return "-" if x is None else f"{x*100:.1f}%"


def main():
    rows, as_of, sw_map, em, amt = load_inputs()
    l2map = (sw_map or {}).get("l2") or {}
    code6s = [code6_of(r) for r in rows]
    name_of = {code6_of(r): r.get("name") for r in rows}
    yk = "000833"

    syn_p, n_p = syn_pool_group(rows, as_of, em, sw_map)
    comp = syn_market_peer(rows, as_of, em, sw_map)

    # ---- 复现校验（硬门）：V-A 必须与生产零误差，否则所有测算作废 ----
    dom_a = score_variant(syn_p, n_p, amt, shrink=False)
    rep_mismatch, rep_max = 0, 0.0
    for c6, r in zip(code6s, rows):
        prod = r.get("score_dominant")
        got = dom_a.get(c6)
        if not isinstance(prod, (int, float)) and got is None:
            continue
        if not isinstance(prod, (int, float)) or got is None:
            rep_mismatch += 1
            continue
        diff = abs(got[0] - prod)
        rep_max = max(rep_max, diff)
        if diff > 0.011:
            rep_mismatch += 1
    print(f"[复现校验] V-A syn→dom vs 生产 score_dominant: 不一致 {rep_mismatch} 行, maxdiff {rep_max:.3f}")

    a_scores = module_a_scores(rows, as_of, sw_map, amt)
    ma_diff = 0
    for c6, r in zip(code6s, rows):
        prod_sg = r.get("score_size_growth")
        got = a_scores.get(c6)
        if isinstance(prod_sg, (int, float)) and prod_sg == prod_sg and got is not None \
                and abs(got - prod_sg) > 0.011:
            ma_diff += 1
    print(f"[复现校验] 模块A 重算 vs 生产 score_size_growth: 不一致 {ma_diff} 行（>0.01）")

    variants = [
        ("A 现状(池内组rank)",        dom_a),
        ("B 池内组+信度收缩",         score_variant(syn_p, n_p, amt, shrink=True)),
        ("C 同业组rank+收缩",         score_variant_comp(comp, "rank", amt, shrink=True)),
        ("D1 同业组+量级max+收缩",    score_variant_comp(comp, "mix_max", amt, shrink=True)),
        ("D2 同业组+量级均值+收缩",   score_variant_comp(comp, "mix_avg", amt, shrink=True)),
    ]

    summary = []
    print(f"\n=== 粤桂股份(sz000833) 与 综合Ⅱ 池内 3 只 ===")
    print(f"{'口径':26s} {'粤桂dom':>7s} {'total':>7s} {'排名':>5s} | 综合Ⅱ三只 dom")
    for label, doms in variants:
        tot, comb, rank = apply_and_total(rows, doms, a_scores)
        t3 = []
        for c6 in code6s:
            if l2map.get(c6) == "综合Ⅱ":
                d = doms.get(c6)
                t3.append(f"{name_of[c6]}={d[0] if d else '-'}")
        yd = doms.get(yk)
        summary.append((label, doms, tot, rank))
        print(f"{label:26s} {yd[0] if yd else '-':>7} {tot.get(yk, float('nan')):>7.2f} "
              f"{rank.get(yk, '-'):>5} | " + "  ".join(t3))

    # 基准校验：A 口径 total 应与生产一致（structural 缺维口径）
    prod_mismatch = 0
    prod_max = 0.0
    for c6, r in zip(code6s, rows):
        p = r.get("total")
        if not isinstance(p, (int, float)):
            continue
        diff = abs(summary[0][2].get(c6, 0) - p)
        prod_max = max(prod_max, diff)
        if diff > 0.05:
            prod_mismatch += 1
    print(f"[基准校验] A 口径 total vs 生产 total: 不一致 {prod_mismatch}/{len(rows)} 行, maxdiff {prod_max:.3f}")

    # ---- 综合Ⅱ 真实同业组明细 ----
    l2mem = (sw_map or {}).get("l2_members") or {}
    n_m, cov_m = comp[yk]["n"], comp[yk]["cov"]
    print(f"\n=== 综合Ⅱ 真实同业组（全市场 20 只，EM 有 PIT 数据 {n_m} 只，覆盖 {cov_m:.0%}）===")
    peer_rows = []
    for c6 in l2mem.get("综合Ⅱ", []):
        rev, prof = pit_pair(em, c6, as_of)
        rs, ps = (comp.get(c6, {}).get("shares") or (None, None))
        peer_rows.append((c6, name_of.get(c6, "—"), rev, prof, rs, ps))
    peer_rows.sort(key=lambda x: -(x[2] or 0))
    print(f"{'代码':8s} {'名称':10s} {'TTM营收亿':>10s} {'TTM扣非亿':>10s} {'营收份额':>9s} {'利润份额':>9s}")
    for c6, nm, rev, prof, rs, ps in peer_rows:
        print(f"{c6:8s} {str(nm):10s} {(rev or 0)/1e8:>10.1f} {(prof or 0)/1e8:>10.1f} "
              f"{fmt_pct(rs):>9s} {fmt_pct(ps):>9s}")

    # ---- 全池影响 ----
    base_doms = {code6_of(r): r.get("score_dominant") for r in rows}
    for label, doms, tot, rank in summary[1:]:
        deltas = []
        for c6 in code6s:
            b, g = base_doms.get(c6), doms.get(c6)
            if isinstance(b, (int, float)) and g is not None:
                deltas.append(g[0] - b)
        deltas = np.array(deltas) if deltas else np.array([0.0])
        n_chg = int(np.sum(np.abs(deltas) >= 2.0))
        base_top200 = {c for _, c in sorted(
            ((r.get("total") or 0), code6_of(r)) for r in rows)[-200:]}
        new_top200 = {c for c, _ in sorted(tot.items(), key=lambda x: x[1])[-200:]}
        yd = doms.get(yk)
        print(f"\n{label}")
        print(f"  dom: Δmean {deltas.mean():+.2f}  |Δ|>=2 共 {n_chg} 只  粤桂 Δ {yd[0] - (base_doms.get(yk) or 0):+.2f}")
        print(f"  粤桂: total {tot.get(yk, 0):.2f}  排名 {rank.get(yk)}（基准第 1）")
        print(f"  Top200 换手: 出 {len(base_top200 - new_top200)} 进 {len(new_top200 - base_top200)}")
        top10 = sorted(tot.items(), key=lambda x: -x[1])[:10]
        print("  新 TOP10: " + " | ".join(f"{name_of.get(c, c)} {t:.1f}" for c, t in top10))

    # ---- 小样本组极端分治理效果 ----
    print(f"\n=== 小样本组治理（池内组 ≤4 只的成员，共 {sum(1 for c in code6s if n_p.get(c, 0) <= 4)} 只）===")
    print(f"{'口径':26s} {'该类成员dom均值':>12s} {'dom≥9只数':>9s} {'dom=10只数':>9s}")
    for label, doms in variants:
        sel = [doms[c][0] for c in code6s if n_p.get(c, 0) <= 4 and c in doms]
        if not sel:
            continue
        arr = np.array(sel)
        print(f"{label:26s} {arr.mean():>12.2f} {int(np.sum(arr >= 9.0)):>9d} "
              f"{int(np.sum(arr >= 9.99)):>9d}")

    # ---- 敏感性（C 与 D2）----
    print(f"\n=== 敏感性（K；粤桂 dom / total / 排名）===")
    for kind in ("rank", "mix_avg"):
        tag = "C " if kind == "rank" else "D2"
        for k in (5.0, 10.0, 20.0):
            doms = score_variant_comp(comp, kind, amt, shrink=True, k=k)
            tot, comb, rank = apply_and_total(rows, doms, a_scores)
            print(f"  {tag:3s} K={k:4.0f} → dom {doms.get(yk, (None,))[0]:5.2f}  "
                  f"total {tot.get(yk, 0):6.2f}  排名 {rank.get(yk)}")


if __name__ == "__main__":
    main()
