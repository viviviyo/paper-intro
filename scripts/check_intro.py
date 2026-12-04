#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_intro.py — 引言专用闸门。引言的失败模式和正文不一样，所以不能只跑润色规则。

六项检查：
  I1 结构    背景 → 问题 → 差距(gap) → 做法/贡献，四段信号都要在；gap 段至少 2 处引用
  I2 引用范围  [n] 必须落在参考文献数量内（编造引用是学术不端）
  I3 引用顺序  首次出现顺序必须递增（[1] [2] [3]…），否则读者按号找不到
  I4 数字溯源  引言里的数字必须来自笔记（或其原文），不许新造
  I5 断言有据  first / novel / state-of-the-art 等断言必须同句有引用或数字
  I6 语言     直接复用 paper-polish 的 analyze 规则（套话、冗余、长句）

用法：
  python scripts/check_intro.py intro.md --note x.note.md --refs x.extract.json
  python scripts/check_intro.py intro.md --note x.note.md --refs 58   # 直接给参考文献条数
  python scripts/check_intro.py intro.md --note x.note.md --refs refs.bib  # Zotero 导出
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
# 本包自带 analyze.py（与 paper-polish 同源），单 Skill 提交也能跑；
# 规则库优先取同目录，再退到同级 paper-polish，最后才放弃 I6。
# append 而不是 insert：同目录若有同名模块（如 run_case.py），insert(0) 会互相顶掉。
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
sys.path.append(str(REPO / "paper-polish" / "scripts"))

try:                        # 复用润色技能的规则库，避免两套标准
    import analyze as POLISH  # noqa: E402
except Exception:           # pragma: no cover
    POLISH = None

GAP_RE = re.compile(
    r"\b(however|yet|but|remains?|fail(s|ed)? to|lack(s|ing)?|limitation|"
    r"do(es)? not|cannot|insufficient|bottleneck|expensive|costly|"
    r"overlook|ignore[sd]?|suffer(s|ed)? from|gap)\b|"
    # 中文引言很少写「不足」，更多是「依赖…、噪声高、迁移差」这类描述
    r"然而|但是|但|仍然|仍|缺乏|不足|无法|尚未|难以|受限|稀缺|依赖|下降|"
    r"不高|偏低|偏高|欠佳|不佳|噪声|误差|瓶颈",
    re.I)
PROBLEM_RE = re.compile(
    r"\b(problem|challeng|difficult|hard to|issue|question|obstacle|"
    r"hinders?|prevent|impede|"
    # 真实引言往往不写 "problem"，而是描述"坏了什么"
    r"error|wrong|silent|scrambl|misalign|interleav|corrupt|misorder|"
    r"lose[s]?|lost|degrad|unreliab|break[s]?|fail[s]?|inconsisten)\w*|"
    r"问题|挑战|困难|瓶颈|错乱|失真|不一致", re.I)
DO_RE = re.compile(
    r"\b(we (propose|present|introduce|develop|design|show|demonstrate)|"
    r"this (paper|work) (proposes|presents|introduces)|our (method|approach|system))\b|"
    r"本文(提出|设计|实现)|我们(提出|设计)", re.I)
CLAIM_RE = re.compile(r"\b(first|novel|state[- ]of[- ]the[- ]art|unprecedented|for the first time)\b|首次|首创|突破性", re.I)
NUM = re.compile(r"\d+(?:[.,]\d+)+%?|\d+%|(?<![A-Za-z\[])\d{2,}(?![A-Za-z\]])")
CITE_NUM = re.compile(r"\[(\d+(?:\s*[,\-–]\s*\d+)*)\]")


def norm_num(tok: str) -> str:
    return re.sub(r"[.,]", "", tok).rstrip("%")


def note_numbers(note: str) -> set[str]:
    body = re.sub(r"\[§[^\]]+\]", "", note)
    return {norm_num(m.group(0)) for m in re.finditer(r"\d+(?:[.,]\d+)*%?", body)}


def sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text)
    return [s.strip() for s in re.split(r"(?<=[.!?。！？])\s+", flat) if s.strip()]


def load_refs(arg: str) -> tuple[int, list[str]]:
    """--refs 接受三种：纯数字（条数）、extract.json、Zotero 导出的 .bib。"""
    if arg.isdigit():
        return int(arg), []
    path = Path(arg)
    if path.suffix.lower() == ".bib":
        import bibtex as BIB          # 同目录
        entries, _w = BIB.parse_bib(path.read_text(encoding="utf-8"))
        refs = [BIB.to_ref(e, "numeric", i) for i, e in enumerate(entries, start=1)]
        return len(refs), refs
    ex = json.loads(path.read_text(encoding="utf-8"))
    refs = ex.get("references") or []
    return len(refs), refs


def check(intro_path: Path, note_path: Path, refs_arg: str,
          allow_extra: Path | None = None) -> dict:
    intro = intro_path.read_text(encoding="utf-8")
    note = note_path.read_text(encoding="utf-8")
    n_refs, _refs = load_refs(refs_arg)

    issues: list[dict] = []
    score = 100.0

    def add(code: str, level: str, msg: str, penalty: float):
        nonlocal score
        issues.append({"code": code, "level": level, "msg": msg})
        score -= penalty

    sents = sentences(intro)
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", intro))
    n_words = len(re.findall(r"[A-Za-z][A-Za-z'\-]*", intro)) + zh_chars

    # ---- I1 结构
    has_gap = any(GAP_RE.search(s) for s in sents)
    has_problem = any(PROBLEM_RE.search(s) for s in sents)
    has_do = any(DO_RE.search(s) for s in sents)
    gap_sents = [s for s in sents if GAP_RE.search(s)]
    gap_cites = sum(len(CITE_NUM.findall(s)) for s in gap_sents)
    if not has_problem:
        add("I1", "F", "缺「具体问题」信号：没有一句说清要解决什么问题", 12)
    if not has_gap:
        add("I1", "F", "缺「已有工作的不足(gap)」段：引言没有对照已有方法", 12)
    elif gap_cites < 2:
        add("I1", "F", f"gap 段只有 {gap_cites} 处引用，至少要 2 篇支撑「别人没解决/解决得不好」", 8)
    if not has_do:
        add("I1", "F", "缺「本文做法」信号（we propose / this paper presents…）", 12)

    # ---- I2 引用范围
    cited: list[int] = []
    for s in sents:
        for m in CITE_NUM.finditer(s):
            for part in re.split(r"[,，]\s*", m.group(1)):
                if "-" in part or "–" in part:
                    a, _, b = re.split(r"[-–]", part, maxsplit=2)
                    rng = range(int(a), int(b) + 1) if a.strip().isdigit() and b.strip().isdigit() else []
                else:
                    rng = [int(part)] if part.strip().isdigit() else []
                cited.extend(rng)
    bad = [c for c in cited if c < 1 or (n_refs and c > n_refs)]
    if bad:
        add("I2", "F", f"引用了不存在的编号 {sorted(set(bad))[:5]}（参考文献共 {n_refs} 条）", 15)
    if not cited:
        add("I2", "W", "全文没有任何引用；引言通常至少需要 3–5 处", 6)

    # ---- I3 引用顺序
    first_seen: list[int] = []
    for c in cited:
        if c not in first_seen:
            first_seen.append(c)
    if first_seen != sorted(first_seen):
        add("I3", "W", f"首次引用顺序不是递增的：{first_seen[:8]}（编号应按首次出现排序）", 5)

    # ---- I4 数字溯源
    allowed = note_numbers(note)
    if allow_extra and allow_extra.exists():
        allowed |= note_numbers(allow_extra.read_text(encoding="utf-8"))
    new_nums = []
    for s in sents:
        cleaned = CITE_NUM.sub("", s)
        for m in NUM.finditer(cleaned):
            if norm_num(m.group(0)) not in allowed:
                new_nums.append((m.group(0), s[:60]))
    if new_nums:
        add("I4", "F",
            f"{len(new_nums)} 个数字不在笔记里（疑似新造）：{[t for t, _ in new_nums][:6]}", 
            min(20, 5 * len(new_nums)))

    # ---- I5 断言有据
    unsupported = []
    for s in sents:
        if CLAIM_RE.search(s) and not (CITE_NUM.search(s) or NUM.search(s)):
            unsupported.append(s[:70])
    if unsupported:
        add("I5", "F", f"{len(unsupported)} 处强断言缺引用或数字支撑：{unsupported[:2]}", 10)

    # ---- I6 语言（复用 paper-polish）
    lang = {}
    if POLISH:
        rep = POLISH.diagnose(intro)
        lang = {"issues": rep["n_issues"], "score": rep["score"],
                "by_category": rep["by_category"]}
        if rep["n_issues"] > 0:
            add("I6", "W", f"语言问题 {rep['n_issues']} 处（密度 {rep['density_per_100w']}/100 词）"
                            f"，跑 paper-polish 的 analyze 看明细", min(12, rep["n_issues"] * 1.5))

    score = max(0.0, min(100.0, score))
    fatals = [i for i in issues if i["level"] == "F"]
    return {
        "draft": intro_path.name,
        "score": round(score, 1),
        "passed": not fatals and score >= 80,
        "stats": {
            "words": n_words,
            "lang": "zh" if zh_chars > n_words * 0.3 else "en",
            "citations": len(cited),
            "unique_citations": len(set(cited)),
            "refs_available": n_refs,
            "numbers_checked": len(allowed),
            "structure": {"problem": has_problem, "gap": has_gap,
                          "gap_citations": gap_cites, "contribution": has_do},
            "language": lang,
        },
        "issues": issues,
    }


def render(rep: dict) -> str:
    icon = "✓" if rep["passed"] else "✗"
    st = rep["stats"]
    s = st["structure"]
    lines = [
        f"{icon} {rep['draft']}  得分 {rep['score']}/100",
        f"  结构：问题 {'✓' if s['problem'] else '✗'} ｜ gap {'✓' if s['gap'] else '✗'}"
        f"（引用 {s['gap_citations']}）｜ 做法 {'✓' if s['contribution'] else '✗'}",
        f"  引用 {st['unique_citations']} 篇 / 可用 {st['refs_available']} 篇 ｜ "
        f"{'字数' if st.get('lang') == 'zh' else '词数'} {st['words']} ｜ "
        f"可溯源数字池 {st['numbers_checked']} 个",
    ]
    for i in rep["issues"]:
        lines.append(f"  [{i['level']}] {i['code']} {i['msg']}")
    lines.append("  → 可用于投稿初稿" if rep["passed"] else "  → 未通过，先修 F 级问题")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="引言质检")
    ap.add_argument("intro")
    ap.add_argument("--note", required=True, help="对应笔记 note.md")
    ap.add_argument("--refs", required=True, help="extract.json 路径，或直接给参考文献条数")
    ap.add_argument("--allow-extra", help="额外允许的数字来源（写自己论文时放自己的结果表）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rep = check(Path(a.intro), Path(a.note), a.refs,
                Path(a.allow_extra) if a.allow_extra else None)
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(render(rep))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
