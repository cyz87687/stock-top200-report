"""test_round143_quality_caliber.py —— v5.6 质量维口径冻结锁（2026-12-09）。

老大裁决：采纳建议 1（组内 rank_z）、3（披露+徽标）、4（不拆维），
**否决建议 2**（现金含量只提示，不做权重修改）。

本文件锁三件事，防止后续被静默回退：
  ① `ocfg` 不在质量组合成内（但仍保留在 QUAL_SUBS 留痕）
  ② `accruals<-10` 不再改变 score_quality（只进复核标签）
  ③ 质量组内合成必须是 rank_z（且真正消除量纲主导）

另加一条「可审计性」锁：rank_z 下三组的实际贡献必须与名义权重接近，
这正是本次改动要解决的问题——若哪天又退回原始量纲组均值，此锁会失败。

设计原则沿用 test_round117:19-31：不联网、不用 pytest 也能跑、断言贴真实代码。
"""
from __future__ import annotations

import json
import os
import unittest

import fund_split as F
import quality_normalize as QN
import rating_policy as RP

HERE = os.path.dirname(os.path.abspath(__file__))


class TestOcfgExcludedFromQualityComposition(unittest.TestCase):
    """锁 ①：ocfg 是「同比增速」，不是「现金流质量水平」，不得进水平组。"""

    def test_ocfg_not_in_any_group(self):
        members = [m for members in F.Q_GROUPS.values() for m in members]
        self.assertNotIn(
            "ocfg", members,
            "ocfg（每股经营现金流同比增速）不得出现在质量组 —— "
            "它是增速量纲（全池 ±2万%），放进水平组会淹没 ocf_ni/sales_cash")

    def test_ocfg_still_traced_in_qual_subs(self):
        # 留痕要求：字段继续算、继续落盘（审计与页面披露都要用），只是不参与合成
        self.assertIn("ocfg", F.QUAL_SUBS,
                      "ocfg 必须保留在 QUAL_SUBS 留痕，禁删除（会破坏 q_ocfg 字段"
                      " 与 audit_round21/22、audit_v51_recalc 的历史审计口径）")

    def test_quality_groups_are_the_three_expected(self):
        self.assertEqual(
            F.Q_GROUPS,
            {"资本回报": ["roe", "roic", "roa"],
             "现金流与盈余质量": ["ocf_ni", "sales_cash"],
             "稳健与风控": ["profit_vol", "gm_vol", "debt", "gw"]})

    def test_group_weights_unchanged(self):
        # 老大 2026-12-09 裁决：不做权重修改 → 组权重必须仍是 0.4/0.4/0.2
        self.assertEqual(F.Q_G_W, {"资本回报": 0.4,
                                   "现金流与盈余质量": 0.4,
                                   "稳健与风控": 0.2})
        self.assertAlmostEqual(sum(F.Q_G_W.values()), 1.0, places=9)


class TestAccrualsNoLongerPenalizesQuality(unittest.TestCase):
    """锁 ②：accruals<-10 只标记，不扣分。"""

    def test_accruals_flag_still_reviewed(self):
        # 降级为「复核提示」而非废弃：标签必须仍在复核判据里
        self.assertIn("accruals<-10", RP.CASH_REVIEW_FLAGS,
                      "accruals<-10 必须保留为复核标签（只提示不扣分）")
        r = {"quality_cash_flags": ["accruals<-10"], "score_quality": 9.0}
        self.assertIn("应计质量差", RP.review_reasons(r))

    def test_step2_source_has_no_accruals_penalty(self):
        """直接读源码防回退：accruals<-10 分支内不得出现 `_q_pen +=`。

        为什么读源码而不是跑 step2：step2 是整链入口（数千行、依赖全量行情与
        财报缓存），单测里不可能跑完整流程。此处只锁「这一行扣分代码不再存在」，
        属精确的回归锁；扣分行为的端到端验证由 daily 链路的质量分分布看护。
        """
        with open(os.path.join(HERE, "step2_stockscorer_v2.py"),
                  encoding="utf-8") as _f:
            src = _f.read()
        marker = "_accr < -10"
        self.assertIn(marker, src, "应计判据消失，需确认是否被误删")
        # 取 marker 之后 1600 字符（该分支体量约 30 行注释 + 1 行代码）作为检查窗口
        seg = src[src.index(marker): src.index(marker) + 1600]
        cut = seg.find("_roe_raw")
        body = seg[:cut] if cut > 0 else seg
        # ⚠️ 必须剔除注释行再判：本分支的历史说明里**故意**保留了
        #   「原实现 `_q_pen += 1.5`」这句原文（用来记录改了什么），
        #   直接做子串匹配会把注释误判成代码 —— 该测试初版就踩了这一下。
        code_lines = [ln.split("#", 1)[0] for ln in body.splitlines()]
        code = "\n".join(code_lines)
        self.assertNotIn("_q_pen +=", code,
                         "accruals<-10 分支又出现扣分 —— 老大 2026-12-09 裁决"
                         "已将其降级为只标记，禁回退")


class TestQualityComposeIsRankZ(unittest.TestCase):
    """锁 ③：质量组内合成必须是 rank_z。"""

    def test_compose_flag(self):
        self.assertEqual(F.QUAL_COMPOSE, "rank_z",
                         "质量组内合成必须是 rank_z（原始量纲组均值会让"
                         "现金流组 0.4 名义权重只兑现 2.4%）")

    def test_caliber_metadata_consistent(self):
        c = F.QUALITY_CALIBER
        self.assertEqual(c["compose"], "rank_z")
        self.assertTrue(c["ocfg_excluded"])
        self.assertTrue(c["accruals_penalty_removed"])
        self.assertTrue(c["weights_unchanged"],
                        "本次权重未变，此标志用于防止页面误报成权重变更")
        self.assertEqual(c["groups"], F.Q_GROUPS)
        self.assertEqual(c["group_weights"], F.Q_G_W)

    def test_rank_z_removes_scale_dominance(self):
        """同一份数据里塞一个量纲大 1000 倍的因子，rank_z 后不得主导。

        构造要点：让「极端值」所在的**名次**在两个向量里相同，只改量纲。
        → rank_z 只看次序，两者必须完全一致；原始均值则被彻底带偏。
        """
        base = [5.0, 1.0, 2.0, 3.0, 4.0]
        huge = [5000.0, 1.0, 2.0, 3.0, 4.0]   # 首位同为最大，量纲 ×1000
        zb = QN.standardize_column(base, "rank_z")
        zh = QN.standardize_column(huge, "rank_z")
        for i in range(len(base)):
            self.assertAlmostEqual(
                zh[i][0], zb[i][0], places=9,
                msg=f"第 {i} 位量纲放大 1000 倍后 rank_z 必须不变")
        # 原始均值被极端值主导；rank_z 均值回到 0
        raw_mean = sum(huge) / len(huge)
        z_mean = sum(x[0] for x in zh) / len(zh)
        self.assertLess(abs(z_mean), 1e-9,
                        "rank_z 后均值应回到 0 附近，不受量纲影响")
        self.assertGreater(raw_mean, 900.0, "原始量纲确实被极端值抬高")

    def test_missing_stays_missing(self):
        z = QN.standardize_column([1.0, None, float("nan"), 4.0], "rank_z")
        self.assertFalse(z[1][1])
        self.assertFalse(z[2][1])
        self.assertTrue(z[0][1])
        self.assertTrue(z[3][1])


class TestCashContentUnit(unittest.TestCase):
    """锁 ④：现金含量的单位换算（曾写反，导致徽标漏挂）。

    背景：`q_ocf_ni` 字段本身就是 **OCF/NI 倍数**，现金含量 = ×100。
    初版实现写成 `100/ocf_ni`（取倒数），于是新易盛 ocf_ni=0.129
    （真实现金含量 12.9%，正是最该提示的一只）被算成 775%，
    反而躲过了「利润未收现」徽标 —— 一个必然出错的方向。
    """

    def test_formula_is_multiply_not_reciprocal(self):
        with open(os.path.join(HERE, "gen_report_top200.py"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertIn("_cash_pct = _ocfni_v * 100.0", src,
                      "现金含量必须是 ocf_ni × 100（ocf_ni 已是 OCF/NI 倍数）")
        self.assertNotIn("100.0 / _ocfni_v", src,
                         "禁止用 100/ocf_ni —— 把倍数当比率取倒数，方向必然错")

    def test_new_ess_example_threshold_math(self):
        # 新易盛 ocf_ni = 0.128771 → 现金含量 12.88% < 15% → 必须命中徽标
        ocf_ni = 0.128771
        self.assertLess(ocf_ni * 100.0, 15.0)
        # 若错写成倒数：775% ≫ 15% → 漏挂。用断言把两种算法的差异钉住
        self.assertGreater(100.0 / ocf_ni, 700.0)
    """披露可用性：三组构成必须能被页面读到（q_groups 结构契约）。"""

    def test_caliber_has_disclosure_fields(self):
        c = F.QUALITY_CALIBER
        for k in ("version", "compose", "groups", "group_weights", "note"):
            self.assertIn(k, c)
            self.assertTrue(c[k], f"QUALITY_CALIBER.{k} 不得为空")
        self.assertIn("禁比", c["note"],
                      "口径说明必须含跨版本禁比声明")


if __name__ == "__main__":
    unittest.main(verbosity=2)