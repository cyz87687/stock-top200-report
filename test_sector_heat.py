#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""行业热度主线回归测试（2026-12-07 老大裁决①：主线板块改接行业动量）。

留痕：页面「主线板块」原取 stats.sector_avg（评分均分最高），连续 7 日恒为「有色资源」，
根因是均分口径回答「哪个板块股票评分高」而非「哪个板块是市场主线」。本项目 THEME_DB
原文即写明「有色资源…非当前市场绝对主线」，与页面标签直接矛盾。现改接申万二级动量。
"""
import json
import os
import tempfile
import unittest

import sector_heat as h

BASE = os.path.dirname(os.path.abspath(__file__))


class TestAggregation(unittest.TestCase):
    def test_weighted_by_members(self):
        """热度必须按成分股数加权：小板块的高动量不得压过大板块的中动量。"""
        secs = [
            {"sector": "大板块A", "parent": "甲", "mom10": 2.0, "mom60": -5.0, "n_members": 100},
            {"sector": "小板块B", "parent": "甲", "mom10": 20.0, "mom60": -5.0, "n_members": 10},
            {"sector": "乙一", "parent": "乙", "mom10": 5.0, "mom60": 1.0, "n_members": 60},
        ]
        out = h.aggregate_level1(secs, min_members=10)
        jia = next(x for x in out if x["parent"] == "甲")
        # (2.0*100 + 20.0*10)/110 = 3.636...，不是简单平均 11.0
        self.assertAlmostEqual(jia["heat"], round((2.0 * 100 + 20.0 * 10) / 110, 2), places=2)
        self.assertLess(jia["heat"], 5.0)
        self.assertEqual(out[0]["parent"], "乙")

    def test_min_members_filter(self):
        """成分股不足的噪声行业必须被剔除。"""
        secs = [{"sector": "小", "parent": "噪声", "mom10": 99.0, "mom60": 99.0, "n_members": 5},
                {"sector": "大", "parent": "主", "mom10": 1.0, "mom60": 1.0, "n_members": 200}]
        out = h.aggregate_level1(secs, min_members=30)
        self.assertEqual([x["parent"] for x in out], ["主"])

    def test_missing_mom60_yields_none(self):
        secs = [{"sector": "A", "parent": "甲", "mom10": 3.0, "n_members": 50}]
        out = h.aggregate_level1(secs, min_members=10)
        self.assertIsNone(out[0]["trend60"])

    def test_rank_is_dense_from_one(self):
        secs = [{"sector": f"S{i}", "parent": f"P{i}", "mom10": float(i),
                 "mom60": 0.0, "n_members": 50} for i in range(1, 5)]
        out = h.aggregate_level1(secs, min_members=10)
        self.assertEqual([x["rank"] for x in out], [1, 2, 3, 4])
        self.assertEqual(out[0]["parent"], "P4")


class TestBuild(unittest.TestCase):
    def _write(self, obj):
        fd, p = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        self.addCleanup(os.unlink, p)
        return p

    def test_stale_detection(self):
        p = self._write({"date": "2026-12-04", "mom_short_days": 10, "mom_long_days": 60,
                         "sectors": [{"sector": "A", "parent": "甲", "mom10": 2.0,
                                      "mom60": 1.0, "n_members": 50}]})
        d = h.build(date_str="2026-12-07", path=p)
        self.assertTrue(d["stale"])
        self.assertEqual(d["asof_expected"], "2026-12-07")

    def test_fresh_when_dates_match(self):
        p = self._write({"date": "2026-12-07", "mom_short_days": 10, "mom_long_days": 60,
                         "sectors": [{"sector": "A", "parent": "甲", "mom10": 2.0,
                                      "mom60": 1.0, "n_members": 50}]})
        self.assertFalse(h.build(date_str="2026-12-07", path=p)["stale"])

    def test_missing_file_returns_none(self):
        """数据不可用必须返回 None（页面降级），禁回退均分口径硬凑主线。"""
        self.assertIsNone(h.build(path="/tmp/definitely_not_exist_heat.json"))

    def test_broken_json_returns_none(self):
        fd, p = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.addCleanup(os.unlink, p)
        self.assertIsNone(h.build(path=p))

    def test_main_line_text_degrades(self):
        self.assertIn("不可用", h.main_line_text(None))
        txt = h.main_line_text({"leader": {"parent": "计算机", "heat": 8.4}, "stale": False})
        self.assertIn("计算机", txt)
        self.assertIn("8.40", txt)


class TestRealSnapshot(unittest.TestCase):
    """真实动量快照的不变量（缺失则跳过）。"""

    def setUp(self):
        self.d = h.build()
        if not self.d:
            self.skipTest("无行业动量快照")

    def test_not_nonferrous_by_default(self):
        """验证原始缺陷已修复：主线不得因评分均分而恒为有色资源。

        ⚠️ 本断言不是「有色资源永不可能是主线」——若某日动量确实第一，它就是主线。
        这里只断言「热度口径确实在看动量」，即 leader 的 heat 等于该行业加权动量最高者。
        """
        lv1 = h.aggregate_level1(h.load_momentum()["sectors"])
        self.assertEqual(self.d["leader"]["parent"], lv1[0]["parent"])
        self.assertAlmostEqual(self.d["leader"]["heat"], lv1[0]["heat"], places=2)

    def test_level1_sorted_desc(self):
        heats = [x["heat"] for x in self.d["level1"]]
        self.assertEqual(heats, sorted(heats, reverse=True))

    def test_top_sub_sorted_desc(self):
        moms = [x["mom10"] for x in self.d["top_sub"]]
        self.assertEqual(moms, sorted(moms, reverse=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)