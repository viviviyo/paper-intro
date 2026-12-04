#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_chain.py — 链路回归测试

  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import bibtex  # noqa: E402
import chain  # noqa: E402
import check_intro  # noqa: E402

PN = ROOT.parent / "paper-notes" / "out_demo"
# 单 Skill 独立提交时，无法依赖同级 paper-notes 的产物，改用自带夹具
_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "upstream"
if _FIXTURES.exists():
    PN = _FIXTURES
NOTE = PN / "sample_paper.note.md"
EXTRACT = PN / "sample_paper.extract.json"
GOOD = PN / "sample_paper.intro_draft.md"

BAD_INTRO = """With the rapid development of artificial intelligence, reading papers has become more and more
important. This paper proposes a novel framework called SNAP that can significantly improve the
performance of document understanding. Existing methods are not good enough. Our method achieves
92.3% accuracy on 5000 papers, which is state-of-the-art [9].
"""


def setUpModule():
    for p in (NOTE, EXTRACT, GOOD):
        if not p.exists():
            raise unittest.SkipTest(f"缺少上游产物 {p}，先跑 paper-notes 的 pipeline")


class T1Brief(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = Path(tempfile.mkdtemp())
        cls.brief = chain.build_brief(NOTE, cls.td).read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.td, ignore_errors=True)

    def test_has_all_blocks(self):
        for block in ("允许引用的文献", "允许使用的数字", "写作要求"):
            self.assertIn(block, self.brief)

    def test_refs_not_double_numbered(self):
        # 笔记条目本身带 [1]，brief 里不能出现 "[1] [1]"
        self.assertNotIn("[1] [1]", self.brief)
        self.assertIn("- [1] Breuel", self.brief)

    def test_numbers_deduped(self):
        self.assertEqual(self.brief.count("`87.4%`"), 1, "同一数字被重复列出")

    def test_key_numbers_present(self):
        for n in ("1,204", "0.63", "0.81", "87.4%"):
            self.assertIn(n, self.brief)


class T2CheckIntro(unittest.TestCase):
    def test_good_draft_passes(self):
        rep = check_intro.check(GOOD, NOTE, str(EXTRACT))
        self.assertTrue(rep["passed"], rep["issues"])
        self.assertGreaterEqual(rep["score"], 90)

    def test_structure_detected(self):
        rep = check_intro.check(GOOD, NOTE, str(EXTRACT))
        st = rep["stats"]["structure"]
        self.assertTrue(st["problem"] and st["gap"] and st["contribution"])
        self.assertGreaterEqual(st["gap_citations"], 2)

    def test_bad_draft_blocked(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(BAD_INTRO)
            p = Path(f.name)
        try:
            rep = check_intro.check(p, NOTE, str(EXTRACT))
        finally:
            p.unlink(missing_ok=True)
        self.assertFalse(rep["passed"])
        codes = {i["code"] for i in rep["issues"]}
        for c in ("I1", "I2", "I4", "I5"):
            self.assertIn(c, codes, f"漏检 {c}")
        msgs = " ".join(i["msg"] for i in rep["issues"])
        self.assertIn("92.3%", msgs)
        self.assertIn("5000", msgs)
        self.assertIn("[9]", msgs)

    def test_citation_order_warning(self):
        draft = ("Prior work solves this but remains limited [2]. "
                 "Other work also struggles with layout [1]. "
                 "We present a method that fixes the bottleneck in practice [2].")
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(draft)
            p = Path(f.name)
        try:
            rep = check_intro.check(p, NOTE, "10")
        finally:
            p.unlink(missing_ok=True)
        self.assertTrue(any(i["code"] == "I3" for i in rep["issues"]))

    def test_ref_count_as_int(self):
        rep = check_intro.check(GOOD, NOTE, "3")
        # 只有 3 条参考文献时，稿件里的 [3] 仍在范围内
        self.assertTrue(rep["stats"]["refs_available"] == 3)

    def test_allow_extra_numbers(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write("our new model reaches 91.7% on the internal set")
            p = Path(f.name)
        try:
            draft = GOOD.read_text(encoding="utf-8") + "\nOn our own set it reaches 91.7%.\n"
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as g:
                g.write(draft)
                dp = Path(g.name)
            try:
                strict = check_intro.check(dp, NOTE, str(EXTRACT))
                relaxed = check_intro.check(dp, NOTE, str(EXTRACT), allow_extra=p)
            finally:
                dp.unlink(missing_ok=True)
        finally:
            p.unlink(missing_ok=True)
        self.assertFalse(strict["passed"], "未声明来源的数字应被拦")
        self.assertTrue(relaxed["passed"], "声明来源后应放行")


class T3ChineseIntro(unittest.TestCase):
    """中文引言的 gap 信号与度量单位。英文规则直接套中文会漏判。"""

    ZH = Path(__file__).parent / "zh_intro.md"

    def test_gap_signal_detected_in_chinese(self):
        rep = check_intro.check(self.ZH, NOTE, str(EXTRACT))
        self.assertTrue(rep["stats"]["structure"]["gap"],
                        "「现有方法多依赖…噪声高、迁移差」应被认作 gap 信号")

    def test_chinese_unit_is_chars(self):
        rep = check_intro.check(self.ZH, NOTE, str(EXTRACT))
        self.assertEqual(rep["stats"]["lang"], "zh")
        self.assertGreater(rep["stats"]["words"], 150)   # 按字数而非英文词数

    def test_chinese_missing_citation_still_flagged(self):
        # 中文引言没写引用，I2 必须报出来（不能因为换语言就放行）
        rep = check_intro.check(self.ZH, NOTE, str(EXTRACT))
        self.assertFalse(rep["passed"])
        self.assertTrue(any(i["code"] == "I2" for i in rep["issues"]))


class T4BibTeX(unittest.TestCase):
    """Zotero 导出的 .bib → 引言链路的文献来源。"""

    BIB = Path(__file__).parent / "fixtures" / "refs.bib"

    def test_parse_entries(self):
        entries, warns = bibtex.parse_bib(self.BIB.read_text(encoding="utf-8"))
        self.assertEqual(len(entries), 4)
        self.assertEqual(warns, [])

    def test_string_macro_expanded(self):
        entries, _ = bibtex.parse_bib(self.BIB.read_text(encoding="utf-8"))
        li = [e for e in entries if e["key"] == "li2023snap"][0]
        self.assertEqual(li["venue"], "Association for Computational Linguistics")

    def test_nested_braces_and_accents(self):
        entries, _ = bibtex.parse_bib(self.BIB.read_text(encoding="utf-8"))
        smith = entries[0]
        self.assertEqual(smith["title"], "Reading Order Recovery in Three-Column PDFs")
        self.assertEqual(smith["authors"][1]["last"], "Muller")

    def test_quoted_value(self):
        entries, _ = bibtex.parse_bib(self.BIB.read_text(encoding="utf-8"))
        li = [e for e in entries if e["key"] == "li2023snap"][0]
        self.assertTrue(li["title"].startswith("SNAP:"), li["title"])

    def test_missing_fields_warned(self):
        bad = "@article{x, title={T}}"
        entries, warns = bibtex.parse_bib(bad)
        self.assertEqual(len(entries), 1)
        self.assertEqual(len(warns), 2)          # 缺 author + 缺 year

    def test_entry_count_feeds_check_intro(self):
        n, refs = check_intro.load_refs(str(self.BIB))
        self.assertEqual(n, 4)
        self.assertTrue(refs[0].startswith("[1] "))

    def test_brief_uses_bib_keys(self):
        td = Path(tempfile.mkdtemp())
        try:
            out = chain.build_brief(NOTE, td, bib=self.BIB)
            text = out.read_text(encoding="utf-8")
            self.assertIn("⌗smith2024layout", text)
            self.assertIn("```bibtex", text)
            self.assertIn("\\cite{key}", text)
        finally:
            shutil.rmtree(td, ignore_errors=True)

class T9RunCase(unittest.TestCase):
    """平台入口：四段齐全、表格倾倒不进正文、残句不出现。"""

    def test_intro_has_four_parts(self):
        import run_case
        note = (
            "# t\n\n## 研究问题\n\n- Reading order breaks on dense two-column pages.\n\n"
            "## 动机与背景\n\n- Rule-based methods run offline and fail legibly.\n\n"
            "## 方法（核心思路）\n\n- Stage one cuts pages into horizontal bands.\n\n"
            "## 主要结果\n\n- The gain concentrates on mixed-layout pages with 71.5% preference.\n\n"
            "## 结论与贡献\n\n- Reading order is not a preprocessing detail.\n\n"
            "## 局限性\n\n- Scanned pages remain unsupported.\n\n"
            "## 引用信息\n\n- [1] Breuel, T. Two geometric algorithms. DAS, 2002.\n"
            "- [2] Zhong, X. PubLayNet. ICDAR, 2019.\n"
        )
        out = run_case.build_intro(note, {"title": "T"})
        for head in ("Background", "Related work", "Research gap", "Our work"):
            self.assertIn(head, out)
        self.assertIn("[1]", out)
        self.assertIn("[2]", out)

    def test_table_dump_rejected(self):
        import run_case
        dump = "Method F1 Pref B0 0.63 4.82 B1 0.77 1.15 64.0% SNAP 0.81 0.61 71.5%"
        self.assertEqual(run_case._prose_result([dump]), "")
        self.assertTrue(run_case._prose_result(
            ["The gain concentrates on pages that mix spanning blocks with columns."]))

    def test_dangling_clause_dropped(self):
        import run_case
        keep = run_case._clean_clauses(["pairing recovery with", "Reading order matters."])
        self.assertEqual(keep, ["Reading order matters"])  # 函数会去掉句末标点

    # ---- 分组版引言：分组要有依据、依据缺失要留白、锚点不许漏进正文 ----

    def _zh_note(self, extra_ref: str = "") -> str:
        return (
            "# t\n\n## 研究问题\n\n- 多栏 PDF 拍平后阅读顺序被打乱。 [§1, p.1]\n\n"
            "## 动机与背景\n\n- 规则法虽老，但离线可跑、无需权重。 [§2, p.1]\n\n"
            "## 方法（核心思路）\n\n- 用跨栏块把页面切成水平带。 [§3, p.1]\n\n"
            "## 主要结果\n\n- 跨栏错序每页 4.82 降到 0.61，相对下降 87.4%。 [§4, p.1]\n\n"
            "## 结论与贡献\n\n- 三项贡献：带式顺序恢复、免训练分节、溯源校验。 [§5, p.1]\n\n"
            "## 局限性\n\n- 作者承认：收益集中在跨栏与分栏混排页面。 [§4, p.1]\n\n"
            "## 引用信息\n\n- [1] Breuel, T. Two geometric algorithms. DAS, 2002.\n"
            "- [2] Zhong, X. PubLayNet: a dataset for layout analysis. ICDAR, 2019.\n"
            + extra_ref
        )

    def test_anchors_never_leak(self):
        """笔记里的 [§节, p.N] 锚点是给核对用的，进引言就是脏数据。"""
        import run_case
        out = run_case.build_intro(self._zh_note(), {"title": "T"})
        self.assertNotIn("[§", out)
        self.assertNotIn("p.1]", out)

    def test_routes_from_reference_titles(self):
        """分组只认题名里的客观词：geometric → 规则路，dataset → 数据路。"""
        import run_case
        refs = run_case._parse_refs(self._zh_note())
        routes = run_case._routes(refs, en=False)
        labels = {g["label"]: g["cites"] for g in routes}
        self.assertEqual(labels.get("规则与几何法"), "[1]")
        self.assertEqual(labels.get("学习式检测与基准数据"), "[2]")

    def test_unbacked_route_left_blank(self):
        """题名里看不出做法、笔记里也没记的文献，不许替它发言。"""
        import run_case
        note = self._zh_note("- [3] Pfahler, L. Self-supervised document representation. 2021.\n")
        out = run_case.build_intro(note, {"title": "T"})
        self.assertIn("[3]", out)
        self.assertIn("留白", out)

    def test_citation_first_seen_ascending(self):
        """分组后仍要保证 [1][2][3] 首次出现递增，否则读者按号找不到。"""
        import run_case
        note = self._zh_note("- [3] Smith, R. An overview of the Tesseract OCR engine. ICDAR, 2007.\n")
        out = run_case.build_intro(note, {"title": "T"})
        seen = []
        for m in re.finditer(r"\[(\d+)\]", out):
            n = int(m.group(1))
            if n not in seen:
                seen.append(n)
        self.assertEqual(seen, sorted(seen))

    def test_empty_input_reports_failed(self):
        import run_case
        with tempfile.TemporaryDirectory() as d:
            inp, out, wk = Path(d, "in"), Path(d, "out"), Path(d, "wk")
            inp.mkdir()
            (inp / "case.json").write_text('{"case_id": "cx"}', encoding="utf-8")
            res = run_case.run(inp, out, wk)
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["case_id"], "cx")


if __name__ == "__main__":
    unittest.main(verbosity=2)
