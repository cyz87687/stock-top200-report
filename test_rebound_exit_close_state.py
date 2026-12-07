#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""反弹离场信号「收盘态」回归测试（2026-12-01 17:00 修复）。

根因留痕：
  1) action_for() 把「盘中数据未收盘，收盘后复核」写死，快照 intraday=false
     时页面仍报盘中未收盘（17:03 老大指出）。
  2) 东财 push2 / push2his 在该时点 curl rc=52 全线不可达，行业沿用 11:32
     盘中值；改用腾讯申万一级 pt 板块（与用户压力位同口径）。
"""
import os
import unittest

import rebound_exit_signal as m

BASE = os.path.dirname(os.path.abspath(__file__))


class TestExitSignalCloseState(unittest.TestCase):
    def setUp(self):
        self.snap = m.load_snapshot()
        self.res = m.compute(self.snap)

    def test_action_text_follows_intraday_flag(self):
        self.assertIn("盘中数据未收盘", m.action_for("A观察", "上证指数", True))
        self.assertIn("收盘快照已复核", m.action_for("A观察", "上证指数", False))
        self.assertNotIn("盘中数据未收盘", m.action_for("A观察", "上证指数", False))

    def test_render_uses_snapshot_state_not_hardcoded_text(self):
        self.assertTrue(self.res)
        html = m.render_html(self.res)
        if self.res["intraday"]:
            self.assertIn("盘中数据未收盘", html)
        else:
            self.assertNotIn("盘中数据未收盘，收盘后复核", html)
            self.assertIn("收盘快照。", html)
            # 「收盘快照已复核」只在 A观察 的建议里出现（action_for 单一实现）；
            # 当日若无 A观察 指数（如 12-07 全线降仓/清仓），该文案本就不应出现。
            a_levels = [x for x in self.res["indices"] if x["level"] == "A观察"]
            if a_levels:
                self.assertIn("收盘快照已复核", html)
            for x in self.res["indices"]:
                self.assertIn(
                    m.action_for(x["level"], x["name"], self.res["intraday"]), html)

    def test_sector_quote_is_dated_and_sw_caliber(self):
        if not self.snap or self.snap.get("sectors_stale"):
            self.skipTest("行业源 stale：沿用旧快照，不检查当日口径")
        self.assertFalse(self.snap.get("sw_point_unverifiable"))
        cutoff = self.snap["kline_cutoff"].replace("-", "")
        for code in ("pt01801080", "pt01801770", "pt01801890"):
            d = self.snap["sectors"][code]
            self.assertEqual(str(d["quote_time"])[:8], cutoff, f"{code} 非当日行情")
            self.assertGreater(d["price"], 0)
            # 反弹高点是「起涨以来最高收盘」，不得退化成前一日收盘（12-02 实证）
            self.assertGreaterEqual(d["reb_high_close"], d["prev"])
            self.assertGreaterEqual(d["reb_high_close"], d["price"])
            self.assertGreaterEqual(d["reb_high_date"], "2026-11-26")

    def test_defensive_breadth_is_data_driven(self):
        """R4d 防御补涨不得写死 True：必须由当日申万一级行业涨跌现算。"""
        db = self.snap.get("defensive_breadth")
        self.assertTrue(db, "快照缺 defensive_breadth")
        if db.get("defensive_mean") is None:
            self.assertFalse(db["flag"])  # 接口不可达必须 fail-closed
        else:
            self.assertEqual(db["flag"],
                             db["defensive_mean"] > db["growth_mean"]
                             and db["defensive_up"] >= db["defensive_n"] / 2)
        for x in self.res["indices"]:
            below = x.get("px_vs_ma5_note") == "破5日线"
            self.assertEqual("防御补涨+破5日线" in x["r4"]["flags"],
                             bool(below and db["flag"]))

    def test_r3_touch_is_disclosure_only(self):
        """触及 38.2% 位只披露，不改变 level（兑现比例属老大执行层）。"""
        self.assertTrue(self.res)
        for s in self.res["sectors"]:
            self.assertIn("touched", s)
            self.assertFalse(s["proxy"])  # 新快照为申万一级，非东财代理
        for x in self.res["indices"]:
            self.assertIn(x["level"], ("A观察", "B降仓", "C减仓", "D清仓"))
            # 档位优先级：D/C 由 R1/R2 硬条件决定，r4 可同时成立（12-07 实证
            # 创业板 D清仓 且 r4=2/2）。仅 A观察 时 r4 必须未触发；B降仓
            # （无 R1/R2）才必然由 r4 触发。禁止把「B降仓==r4.hit」当成恒等式。
            if x["level"] == "A观察":
                self.assertFalse(x["r4"]["hit"])
            elif x["level"] == "B降仓":
                self.assertTrue(x["r4"]["hit"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
