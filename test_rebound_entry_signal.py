#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""反弹入场信号回归测试（2026-12-07 由离场信号改造）。

背景与留痕：
  1) 原离场信号 R1~R4 在 12-04/12-07 连续触发 D清仓后无新增信息量，老大裁决改入场信号。
  2) 入场判据不是把 R1~R4 取反：必须同时评估「空间(分位)/趋势(MA60/MA120)/结构(38.2%)/过热」。
  3) 锚点 H/L 固定取自报告 T1，禁自算窗口（自算会把前高取到历史大周期高点，收复率失真）。
  4) action_for 文案必须随快照 intraday 状态变化，禁写死（12-01 17:03 教训）。
"""
import os
import unittest

import rebound_entry_signal as m

BASE = os.path.dirname(os.path.abspath(__file__))


def _mk_snap(px, ma60, ma120, days=8, vr=1.2, below_ma5=False, flag=False, intraday=False):
    """构造最小快照，用于确定性单测（不依赖当日行情）。"""
    return {
        "asof": "2026-12-07 16:00:00", "intraday": intraday,
        "defensive_breadth": {"flag": flag},
        "indices": {"sh000001": {"price": px, "chg_pct": 0.0, "ma5": ma60, "ma20": ma60,
                                 "ma60": ma60, "ma120": ma120, "vol_ratio": vr,
                                 "reb_days": days, "below_ma5": below_ma5,
                                 "reb_high_close": px, "reb_high_date": "2026-11-30"}},
        "sectors": {},
    }


class TestEntrySignalLogic(unittest.TestCase):
    # 上证锚点：H=3990.30 / L=3476.88；38.2%位 = 3476.88+0.382*513.42 = 3673.01
    L, H = 3476.88, 3990.30
    R382 = L + 0.382 * (H - L)          # ≈3673.01
    P25 = L * 1.067                      # ≈3709.83
    P50 = L * 1.080                      # ≈3755.03

    def test_trend_veto_beats_everything(self):
        """MA60/MA120 双破 → D回避，即使空间处在黄金区。"""
        px = (self.P25 + self.P50) / 2   # 黄金区
        r = m.compute(_mk_snap(px, ma60=px * 1.05, ma120=px * 1.10))
        x = r["indices"][0]
        self.assertTrue(x["trend_veto"])
        self.assertEqual(x["level"], "D回避")
        self.assertEqual(x["gap_up_pct"] > 0, True)

    def test_golden_zone_with_trend_and_structure_is_S(self):
        """黄金区 + 站上 MA60 + 已收复 38.2% → S分批建仓。"""
        px = (self.P25 + self.P50) / 2   # 3709~3755，均 > R382=3673
        self.assertGreater(px, self.R382)
        r = m.compute(_mk_snap(px, ma60=px * 0.98, ma120=px * 2.0))
        x = r["indices"][0]
        self.assertFalse(x["trend_veto"])
        self.assertTrue(x["above_ma60"])
        self.assertTrue(x["above_382"])
        self.assertEqual(x["level"], "S分批建仓")

    def test_left_zone_is_probe_only(self):
        """左侧区（<P25）即便站上 MA60 也只给 A试探建仓。"""
        px = self.L * 1.03               # +3% < P25 6.7%
        r = m.compute(_mk_snap(px, ma60=px * 0.98, ma120=px * 2.0))
        self.assertEqual(r["indices"][0]["level"], "A试探建仓")
        self.assertEqual(r["indices"][0]["zone"], "左侧区")

    def test_overbought_over_p90_forces_wait(self):
        """反弹 ≥P90(17.6%) → C等待回踩，即使站上 MA60。"""
        px = self.L * 1.20
        r = m.compute(_mk_snap(px, ma60=px * 0.95, ma120=px * 2.0))
        self.assertEqual(r["indices"][0]["zone"], "透支区")
        self.assertEqual(r["indices"][0]["level"], "C等待回踩")

    def test_overheat_two_flags_forces_wait(self):
        """过热两项（时间超 26 日 + 量价背离）→ C等待回踩。"""
        px = self.L * 1.20               # ≥P90 触发量价背离
        r = m.compute(_mk_snap(px, ma60=px * 0.95, ma120=px * 2.0,
                               days=30, vr=0.8))
        x = r["indices"][0]
        self.assertTrue(x["e4"]["hit"])
        self.assertGreaterEqual(x["e4"]["n"], 2)
        self.assertEqual(x["level"], "C等待回踩")

    def test_style_rotation_flag_needs_data(self):
        """风格转防守 = 破5日线 且 防御补涨（数据驱动，不得写死）。"""
        px = self.P25 * 1.01
        r_off = m.compute(_mk_snap(px, px * 0.98, px * 2, below_ma5=True, flag=False))
        r_on = m.compute(_mk_snap(px, px * 0.98, px * 2, below_ma5=True, flag=True))
        self.assertFalse(r_off["indices"][0]["e4"]["style"])
        self.assertTrue(r_on["indices"][0]["e4"]["style"])

    def test_gap_up_is_min_positive_gate(self):
        """gap_up_pct 必须是「最近一个升档门槛」的正向距离，不能是负数。

        ⚠️ 2026-12-07 修正测试自身假设：原断言写死「最近门槛必为 38.2% 位」，
        但构造 px=L*1.03 时 MA60(=px*1.02) 距现价仅 +2.0%，比 38.2% 位(+2.56%)更近
        → 正确实现应取 min(所有正向门槛)，即 MA60。断言须与「取最小值」的语义一致。
        """
        px = self.L * 1.03
        ma60 = px * 1.02
        r = m.compute(_mk_snap(px, ma60=ma60, ma120=px * 1.20))
        g = r["indices"][0]["gap_up_pct"]
        self.assertGreater(g, 0)
        cands = [(ma60 / px - 1) * 100, (self.R382 / px - 1) * 100]
        exp = round(min(c for c in cands if c > 0), 2)
        self.assertAlmostEqual(g, exp, places=1)
        # 该场景下 MA60 更近，显式固化这一事实，防止实现退化为「只算 38.2%」
        self.assertLess(cands[0], cands[1])
        self.assertAlmostEqual(g, round(cands[0], 2), places=1)

    def test_action_text_follows_intraday_flag(self):
        """文案随快照状态变化：禁写死盘中提示（12-01 教训）。"""
        self.assertIn("盘中数据未收盘", m.action_for("S分批建仓", "上证指数", True))
        self.assertIn("收盘快照已复核", m.action_for("S分批建仓", "上证指数", False))
        self.assertNotIn("盘中数据未收盘", m.action_for("S分批建仓", "上证指数", False))

    def test_render_uses_snapshot_state(self):
        r = m.compute(_mk_snap(self.P25 * 1.01, self.P25 * 0.98, self.P25 * 2))
        html = m.render_html(r)
        self.assertIn("反弹入场信号", html)
        self.assertNotIn("反弹离场信号", html)
        self.assertIn("收盘快照", html)
        for x in r["indices"]:
            self.assertIn(m.action_for(x["level"], x["name"], r["intraday"]), html)


class TestEntrySignalSnapshot(unittest.TestCase):
    """针对真实快照的不变量（快照缺失则跳过，不假成功）。"""

    def setUp(self):
        self.snap = m.load_snapshot()
        if not self.snap:
            self.skipTest("无入场快照")
        self.res = m.compute(self.snap)

    def test_levels_are_declared(self):
        self.assertTrue(self.res["indices"])
        for x in self.res["indices"]:
            self.assertIn(x["level"], m.LEVEL_ORDER)

    def test_anchors_are_fixed_not_selfcomputed(self):
        """锚点必须等于报告 T1 固定值（禁自算窗口导致口径漂移）。"""
        for x in self.res["indices"]:
            an = m.ANCHOR[x["code"]]
            self.assertAlmostEqual(x["H"], an["H"], places=2)
            self.assertAlmostEqual(x["L"], an["L"], places=2)
            self.assertGreater(x["H"], x["L"])

    def test_ma60_ma120_present(self):
        """入场判据依赖 MA60/MA120，快照缺字段则判定必然失真 → 必须存在。"""
        for code, v in self.snap["indices"].items():
            self.assertIsNotNone(v.get("ma60"), f"{code} 缺 ma60")
            self.assertIsNotNone(v.get("ma120"), f"{code} 缺 ma120")
            self.assertGreater(v["ma120"], 0)

    def test_amp_and_recover_consistent(self):
        """收复率与反弹幅度共用同一组锚点，必须自洽。"""
        for x in self.res["indices"]:
            px = x["price"]
            self.assertAlmostEqual(x["amp_pct"], round((px / x["L"] - 1) * 100, 2), places=1)
            self.assertAlmostEqual(x["recover_pct"],
                                   round((px - x["L"]) / (x["H"] - x["L"]) * 100, 2), places=1)

    def test_overheat_flags_are_bool(self):
        for x in self.res["indices"]:
            e4 = x["e4"]
            for k in ("time", "vol", "style"):
                self.assertIsInstance(e4[k], bool)
            self.assertEqual(e4["n"], len(e4["flags"]))
            self.assertEqual(e4["hit"], e4["n"] >= 2)

    def test_no_buy_level_when_trend_veto(self):
        """趋势否决的指数绝不能给 S/A 买入档（唯一实现的一致性约束）。"""
        for x in self.res["indices"]:
            if x["trend_veto"]:
                self.assertEqual(x["level"], "D回避")


if __name__ == "__main__":
    unittest.main(verbosity=2)