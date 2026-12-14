"""test_round145_quality_none_row.py —— 质量族空行崩溃回归锁（2026-12-14）。

## 缺陷（生产事故，连续三个交易日）

2026-12-09 引入 `QUAL_COMPOSE="rank_z"` 时，`fund_split.score_rows` 的 rank_z
分支写成：

    _Zq = {m: _qn.standardize_column([s.get(m) for s in sub_q_by_row], "rank_z") ...}

而 `sub_q_by_row` 对「无 PIT 财务」的行 append 的是 **None**（见 score_rows
第 511 行 `_sq = _sg = None`）。只要池内有一只股票缺财务，`None.get()` 即抛
`AttributeError: 'NoneType' object has no attribute 'get'`，异常冒到 step2 的
try 外层被一行 print 吞掉 → **质量族 15% 权重全池为 None**。

配合 `MISSING_RULE="structural"`（缺维按 0 计入固定分母），全池被系统性压低：

  · 2026-12-09：max 70.34（正常日 84~92）
  · 2026-12-11：max 70.01
  · 2026-12-14：max 68.46

页面无红标，selfcheck 直到出报告后才 fail-open 报一行警告 → 全部放行。

## 本文件锁四件事

  ① `standardize_column` 遇 None 元素不得抛异常，且该行必须记 ok=False
  ② `family_scores_matrix` 遇 None 行不得抛异常，该行族分必须为 None
  ③ `fund_split.score_rows` 整池含无财务股票时不得抛异常；有财务者照常打分、
     无财务者记 None（缺失），且**不得因个别缺失而使全池塌成 None**
  ④ `step2` 的族级崩溃必须能硬失败（`_QUALITY_FATAL` 门槛存在）

设计原则沿用 test_round117:19-31：不联网、不用 pytest 也能跑、断言贴真实代码。
"""
from __future__ import annotations

import os
import re
import unittest

import fund_split as F
import quality_normalize as QN

HERE = os.path.dirname(os.path.abspath(__file__))


class TestStandardizeColumnToleratesNone(unittest.TestCase):
    """锁 ①：单子因子标准化遇 None 元素必须稳健。"""

    def test_none_element_does_not_raise(self):
        subs = [{"roe": 10.0}, {"roe": 5.0}, None, {"roe": 20.0}]
        vals = [(s or {}).get("roe") for s in subs]
        out = QN.standardize_column(vals, "rank_z")   # 不得抛异常
        self.assertEqual(len(out), len(vals))

    def test_none_element_marked_missing(self):
        subs = [{"roe": 10.0}, {"roe": 5.0}, None, {"roe": 20.0}]
        out = QN.standardize_column([(s or {}).get("roe") for s in subs], "rank_z")
        # 第 2 个（下标 2）是 None → ok 必须 False，z 必须 0.0
        self.assertFalse(out[2][1], "None 元素必须记 ok=False（缺失）")
        self.assertEqual(out[2][0], 0.0, "None 元素 z 必须为 0（不参与组内均值）")
        # 其余三行必须有效
        for i in (0, 1, 3):
            self.assertTrue(out[i][1], f"下标 {i} 有值，ok 应为 True")

    def test_naive_impl_would_raise(self):
        """证明原实现确实会炸 —— 防止有人「优化」回去。"""
        subs = [{"roe": 10.0}, None]
        with self.assertRaises(AttributeError):
            _ = [s.get("roe") for s in subs]


class TestFamilyScoresMatrixToleratesNone(unittest.TestCase):
    """锁 ②：批量族合成遇 None 行必须稳健。"""

    def test_none_row_does_not_raise(self):
        subs = [{"roe": 10.0, "ocf_ni": 1.2}, None, {"roe": 20.0, "ocf_ni": 0.8}]
        q, g = QN.family_scores_matrix(subs, "rank_z")   # 不得抛异常
        self.assertEqual(len(q), 3)
        self.assertEqual(len(g), 3)

    def test_none_row_family_score_is_none(self):
        subs = [{"roe": 10.0, "ocf_ni": 1.2}, None, {"roe": 20.0, "ocf_ni": 0.8}]
        q, _ = QN.family_scores_matrix(subs, "rank_z")
        self.assertIsNone(q[1], "None 行族分必须为 None，不得被填成 0 冒充有效")


class TestScoreRowsWithMissingFinancials(unittest.TestCase):
    """锁 ③：整池混合「有财务 / 无财务」时，质量维不得整体塌陷。"""

    @classmethod
    def setUpClass(cls):
        cls.em = F.load_em_cache()

    def test_mixed_pool_does_not_raise_and_keeps_coverage(self):
        # 6 只有真实财务 + 2 只虚构代码（必无财务）
        codes = ["sz300308", "sz000158", "sz300502", "sh600410",
                 "sz002261", "sh688256", "sh999999", "sh999998"]
        rows = [{"code": c} for c in codes]
        # min_present=5 才会真正写入（截面分位的最小样本门槛，设计行为）
        nq, ng = F.score_rows(rows, "2026-12-11", em=self.em,
                              pit_mode="actual_ok", min_present=5)
        self.assertGreaterEqual(nq, 5, "有财务的行必须照常拿到 score_quality")
        self.assertGreaterEqual(ng, 5, "有财务的行必须照常拿到 score_growth")

        got_q = [r.get("score_quality") for r in rows[:6]]
        miss_q = [r.get("score_quality") for r in rows[6:]]
        self.assertTrue(all(isinstance(v, (int, float)) for v in got_q),
                        "有财务的股票必须全部有质量分（不得整体塌成 None）")
        self.assertTrue(all(v is None for v in miss_q),
                        "无财务的股票必须记为 None（缺失），不得填 0 冒充")

    def test_quality_scores_in_valid_range(self):
        codes = ["sz300308", "sz000158", "sz300502", "sh600410",
                 "sz002261", "sh688256"]
        rows = [{"code": c} for c in codes]
        F.score_rows(rows, "2026-12-11", em=self.em, pit_mode="actual_ok")
        for r in rows:
            v = r.get("score_quality")
            if isinstance(v, (int, float)):
                self.assertGreaterEqual(v, 0.0)
                self.assertLessEqual(v, 10.0)


class TestStep2FatalGateExists(unittest.TestCase):
    """锁 ④：15% 权重的族级崩溃必须能阻断写出，不得只 print 后照常出报告。"""

    def test_fatal_flag_and_systemexit_present(self):
        p = os.path.join(HERE, "step2_stockscorer_v2.py")
        src = open(p, encoding="utf-8").read()
        self.assertIn("_QUALITY_FATAL", src,
                      "step2 必须保留 _QUALITY_FATAL 标记（族级崩溃留痕）")
        self.assertIn("if _QUALITY_FATAL:", src,
                      "step2 必须在写出 scored 前检查 _QUALITY_FATAL")
        # 拦截必须早于 json.dump(out_data)
        i_gate = src.index("if _QUALITY_FATAL:")
        i_dump = src.index("json.dump(out_data")
        self.assertLess(i_gate, i_dump,
                        "_QUALITY_FATAL 拦截必须位于写出 scored 之前")

    def test_exception_branch_prints_traceback(self):
        p = os.path.join(HERE, "step2_stockscorer_v2.py")
        src = open(p, encoding="utf-8").read()
        # 异常分支必须带 traceback（原实现只有一行 print，无法定位）
        self.assertIn("traceback as _tb", src,
                      "质量族异常分支必须打印 traceback，否则无法定位根因")


if __name__ == "__main__":
    unittest.main(verbosity=2)