#!/usr/bin/env python3
"""round144 — 方案 C「盈利高位披露」冻结锁。

核心要锁的不是徽标样式，而是**边界**：只提示、不改分、不进权重/IC。
"""
import os
import re
import unittest

import peak_cycle_flag as pcf

HERE = os.path.dirname(os.path.abspath(__file__))


def _src(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class TestThresholdsAreSingleSource(unittest.TestCase):
    def test_thresholds_match_offline_calibration(self):
        self.assertEqual(pcf.GM_CV_MIN, 0.25)
        self.assertEqual(pcf.PEAK_RATIO_MIN, 1.5)
        self.assertEqual(pcf.GM_MIN_N, 5)
        self.assertEqual(pcf.PEAK_MIN_N, 3)

    def test_offline_ic_failure_is_disclosed(self):
        self.assertIn("未过门槛", pcf.OFFLINE_IC_NOTE)
        self.assertIn("+0.55", pcf.OFFLINE_IC_NOTE)
        self.assertIn("−0.79", pcf.OFFLINE_IC_NOTE)


class TestJudgementLogic(unittest.TestCase):
    def _fake_fs(self):
        class FS:
            @staticmethod
            def disclosure_date(p):
                return "2020-01-01" if p.startswith("20") else "9999"

            @staticmethod
            def pit_period(pds, asof):
                return "20260930"

        return FS()

    def _em(self, gm, roe):
        return {"000001": {"毛利率": gm, "净资产收益率(ROE)": roe}}

    def test_both_conditions_required(self):
        fs = self._fake_fs()
        gm = {f"{y}1231": 20.0 for y in range(2019, 2026)}       # CV=0
        roe = {"20260930": 30.0, **{f"{y}0930": 10.0 for y in range(2019, 2026)}}
        f = pcf.compute_one("000001", "2026-12-10", self._em(gm, roe), fs)
        self.assertGreater(f["peak_ratio"], 1.5)
        self.assertFalse(f["hit"], "仅峰位比高、毛利率稳定，不应命中（旭创型）")

        gm2 = {f"{y}1231": v for y, v in zip(
            range(2019, 2026), [5, 40, 8, 35, 6, 38, 7])}        # CV 高
        f2 = pcf.compute_one("000001", "2026-12-10", self._em(gm2, roe), fs)
        self.assertGreater(f2["gm_cv"], pcf.GM_CV_MIN)
        self.assertTrue(f2["hit"], "峰位比高且毛利率剧烈波动，应命中（周期顶部型）")

    def test_insufficient_history_never_hits(self):
        fs = self._fake_fs()
        em = self._em({"20251231": 10.0}, {"20260930": 30.0})
        f = pcf.compute_one("000001", "2026-12-10", em, fs)
        self.assertFalse(f["hit"])
        self.assertIn(f["reason"], ("gm_insufficient", "roe_insufficient"))

    def test_current_period_excluded_from_peak(self):
        """把当期放进历史序列会让 ratio 恒为 1 —— 必须排除。"""
        fs = self._fake_fs()
        gm = {f"{y}1231": v for y, v in zip(
            range(2019, 2026), [5, 40, 8, 35, 6, 38, 7])}
        roe = {"20260930": 30.0, **{f"{y}0930": 10.0 for y in range(2019, 2026)}}
        f = pcf.compute_one("000001", "2026-12-10", self._em(gm, roe), fs)
        self.assertEqual(f["peak_roe"], 10.0)
        self.assertAlmostEqual(f["peak_ratio"], 3.0)


class TestScoreIsUntouched(unittest.TestCase):
    def test_flag_module_never_writes_score_fields(self):
        src = _src("peak_cycle_flag.py")
        for bad in ('"score_quality"', '"total"', '"factor_weights"',
                    "score_quality =", "total ="):
            self.assertNotIn(bad, src, f"判据模块不得写入/引用打分字段: {bad}")

    def test_report_injection_only_writes_peak_cycle(self):
        src = _src("gen_report_top200.py")
        m = re.search(
            r"import peak_cycle_flag as _pcf.*?(?=# ══ 2026-11-30 P1-1)",
            src, re.S)
        self.assertIsNotNone(m, "未找到方案 C 注入段")
        seg = m.group(0)
        self.assertIn('_r["peak_cycle"] = _pf', seg)
        for bad in ('_r["score_', '_r["total"]', 'factor_weights'):
            self.assertNotIn(bad, seg, f"注入段越界写分: {bad}")

    def test_banner_is_registered(self):
        src = _src("gen_report_top200.py")
        self.assertIn("+ _peak_cycle_banner", src)
        self.assertIn("_pcf.OFFLINE_IC_NOTE", src)

    def test_badge_does_not_claim_verified_alpha(self):
        src = _src("gen_report_top200.py")
        self.assertIn("离线 IC 检验亦未过门槛", src)
        self.assertIn("仅提示，不扣分、不影响总分与权重", src)


class TestRealDataSanity(unittest.TestCase):
    def test_agui_hits_and_xuchuang_does_not(self):
        try:
            import fund_split as fs
        except Exception as e:
            self.skipTest(f"财务缓存模块不可用: {e}")
        em = fs.load_em_cache()
        codes = ["000833", "300308"]
        f = pcf.compute_flags(codes, "2026-12-10", em=em, fs=fs)
        agui = next(v for k, v in f.items() if "000833" in k)
        xu = next(v for k, v in f.items() if "300308" in k)
        self.assertTrue(agui["hit"], "粤桂：周期跃升，应命中")
        self.assertFalse(xu["hit"], "旭创：连续爬坡，不应命中")
        self.assertGreater(agui["gm_cv"], xu["gm_cv"] * 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
