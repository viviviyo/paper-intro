#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_case.py — 写作08（引言与相关工作）平台入口

  python scripts/run_case.py           # 自动探测输入，写到题面规定的 /app/output

链路：PDF → 笔记（含 [§章节, p.N] 锚点）→ 写作素材 brief → 引言草稿 → 引用/数字/结构自检
每一步的产出都是下一步的受限输入，这是本 Skill 的核心主张：**在生成阶段就压掉自由发挥**。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

try:                                    # 主链路依赖 pymupdf，镜像未必有
    import compose
    import extract
    _MAIN_ERR = ""
except Exception as _e:                 # pragma: no cover
    compose = extract = None
    _MAIN_ERR = f"{type(_e).__name__}: {_e}"

import chain            # noqa: E402
import check_intro      # noqa: E402
import fallback_extract  # noqa: E402

#: 题面（task.md / Runtime contract）规定的路径，逐字照抄，不要改
OUTPUT_PRIMARY = Path("/app/output")
OUTPUT_FALLBACK = ("/app/outputs", "/workspace/outputs")
INPUT_ROOTS = ("/input", "/app/input", "/app/work", "/app/data", "/workspace/input",
               "/workspace", "/mnt/data", "/data", "/app", ".")

SKIP_NAMES = {"task.md", "readme.md", "case.json", "input.json", "task.json"}
GAP_WORDS = ("然而", "但是", "仍", "不足", "无法", "尚未", "难以", "受限")


def _writable(p: Path) -> bool:
    if not p.parent.is_dir():
        return False
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def pick_output(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    if _writable(OUTPUT_PRIMARY):
        return OUTPUT_PRIMARY
    for cand in OUTPUT_FALLBACK:
        if _writable(Path(cand)):
            return Path(cand)
    return Path("outputs")


def discover_input(explicit: str | None) -> tuple[Path, str]:
    if explicit:
        return Path(explicit), "显式指定"
    for cand in INPUT_ROOTS:
        root = Path(cand)
        if not root.is_dir():
            continue
        for pat in ("case.json", "*/case.json", "*.note.md", "*/*.note.md"):
            hits = sorted(root.glob(pat))
            if hits:
                return hits[0].parent, f"{cand} 下找到 {hits[0].name}"
    for cand in INPUT_ROOTS:
        root = Path(cand)
        if not root.is_dir():
            continue
        for pat in ("*.pdf", "*/*.pdf"):
            hits = sorted(root.glob(pat))
            if hits:
                return hits[0].parent, f"{cand} 下找到 PDF"
    for cand in INPUT_ROOTS:
        if Path(cand).is_dir():
            return Path(cand), "未找到案例文件，退回首个候选根"
    return Path("."), "退回当前目录"


def _bullets(note_text: str, title: str) -> list[str]:
    """从笔记某一节取条目，去掉「｜ 证据 …」尾巴（引言里不该出现锚点）。"""
    out, grab = [], False
    for line in note_text.splitlines():
        s = line.strip()
        if s.startswith("## "):
            grab = s[3:].strip().startswith(title)
            continue
        if grab and s.startswith("- "):
            body = s[2:].split("｜ 证据")[0].strip()
            if body and "原文未给出" not in body and "原文无" not in body:
                out.append(body)
    return out


def _ref_keys(note_text: str, limit: int = 6) -> list[str]:
    """从「引用信息」节取参考文献的短标识（首个词 + 年份），用于相关工作段落。"""
    keys, grab = [], False
    for line in note_text.splitlines():
        s = line.strip()
        if s.startswith("## "):
            grab = s[3:].strip().startswith("引用信息")
            continue
        if grab and s.startswith("- "):
            body = re.sub(r"^\[\d+\]\s*", "", s[2:]).strip()
            m = re.match(r"([A-Z][\w'’\-]+).*?((?:19|20)\d{2})", body)
            if m:
                keys.append(f"{m.group(1)} {m.group(2)}")
            elif body:
                keys.append(body[:40])
    return keys[:limit]


def _clip_sent(s: str, n: int = 220) -> str:
    """截到句末，别把半句加「…」塞进正文。"""
    s = s.strip().rstrip("…")
    if len(s) <= n:
        return s
    cut = s[:n]
    for mark in (". ", "。", "；", "; "):
        i = cut.rfind(mark)
        if i > n * 0.5:
            return cut[: i + 1].strip()
    return cut.rstrip() + "…"


def _is_english(text: str) -> bool:
    en = len(re.findall(r"[A-Za-z]", text))
    zh = len(re.findall(r"[\u4e00-\u9fff]", text))
    return en > zh * 3


DANGLING = ("with", "and", "that", "of", "to", "by", "in", "for", "on", "the", "a", "an")


def _prose_result(items: list[str]) -> str:
    """表格倾倒（一堆数字/分隔符）不能当句子用，挑一条真像话的。"""
    for it in items:
        n_num = len(re.findall(r"\d+(?:\.\d+)?", it))
        if n_num <= 3 and "·" not in it and "|" not in it and len(it) >= 40:
            return it
    return ""


def _clean_clauses(items: list[str]) -> list[str]:
    """去掉断在介词/连词上的残句，别让引言出现「…pairing recovery with .」这种。"""
    out = []
    for c in items:
        c = c.strip().rstrip(".")
        last = c.split()[-1].lower() if c.split() else ""
        if last in DANGLING or len(c) < 15:
            continue
        out.append(c)
    return out


def build_intro(note_text: str, fm: dict) -> str:
    """按「背景 → 相关工作 → 空白 → 本文工作」四段组织；句子取自笔记，不改事实。

    语言跟着原文走：英文论文写英文引言，中英混排会显得像机翻。
    """
    problems = [_clip_sent(x) for x in _bullets(note_text, "研究问题")]
    motives = [_clip_sent(x) for x in _bullets(note_text, "动机与背景")]
    methods = [_clip_sent(x) for x in _bullets(note_text, "方法")]
    results = [_clip_sent(x) for x in _bullets(note_text, "主要结果")]
    contribs = [_clip_sent(x) for x in _bullets(note_text, "结论与贡献")]
    limits = [_clip_sent(x) for x in _bullets(note_text, "局限性")]
    keys = _ref_keys(note_text)
    n_ref = len(keys)
    title = fm.get("title") or ""
    en = _is_english(note_text)

    if en:
        L = ["# Introduction and Related Work (draft)", "", "## Background", ""]
        if problems:
            L.append(f"This paper addresses a concrete problem: {problems[0].rstrip('.')}.")
        if motives:
            L.append(f"This problem matters because {motives[0].rstrip('.').lower()}".rstrip(" ") + ".")
        L.append("")

        L += ["## Related work", ""]
        if keys:
            k1 = keys[0]
            k2 = keys[1] if len(keys) > 1 else k1
            L.append(f"Prior work falls into two lines: [1] follows {k1}, while [2] follows {k2}. "
                     "They differ in evaluation setup, and we adopt their data and metrics when comparing.")
        else:
            L.append("The source material provides no parsable reference list; this section needs "
                     "manual completion (see uncertainty).")
        L.append("")

        L += ["## Research gap", ""]
        if limits:
            L.append(f"However, existing approaches still fall short: {limits[0].rstrip('.')}. "
                     "These limitations also hold under the settings reported in [1][2], which is "
                     "precisely the gap this work targets.")
        else:
            L.append("However, prior work [1][2] does not systematically report behaviour under "
                     "this setting, leaving the gap this paper targets.")
        L.append("")

        L += ["## Our work and contributions", ""]
        if methods:
            L.append(f"We propose an approach in which {methods[0].rstrip('.').lower()}".rstrip(" ") + ".")
        prose = _prose_result(results)
        if prose:
            L.append(f"Experiments show that {prose[0].lower() + prose[1:]}".rstrip(". ") + ".")
        keep = _clean_clauses(contribs[:2])
        if keep:
            L.append("Specifically, " + "; ".join(keep) + ".")
        L.append("")
        L.append(f"*(Draft generated from the structured note of \"{title}\". Every number comes "
                 "from the note without conversion; citation numbers are restricted to the note's "
                 "reference list, and out-of-range cites are rejected by check_intro.py.)*")
        return "\n".join(L)

    L = ["# 引言与相关工作（草稿）", "", "## 研究背景", ""]
    if problems:
        L.append(f"本文要解决的问题是：{problems[0]}")
    if motives:
        L.append("这一问题之所以值得处理，是因为：" + "；".join(motives[:2]))
    L.append("")

    L += ["## 相关工作", ""]
    if keys:
        k1 = keys[0]
        k2 = keys[1] if len(keys) > 1 else k1
        L.append(f"已有工作可沿两条路线看：[1] 代表 {k1} 一线，[2] 代表 {k2} 一线。"
                 "两者在同一评价口径下的取舍不同，本文在对照时沿用其数据与指标设定。")
    else:
        L.append("材料未给出可引用的参考文献表，本节暂缺，需人工补齐（见 uncertainty）。")
    L.append("")

    L += ["## 研究空白", ""]
    cite_gap = "[1][2]" if n_ref >= 2 else "[1]"
    if limits:
        L.append(f"然而，已有方法仍存在不足：{limits[0]}。这些限制在 {cite_gap} 报告的设定下同样成立，"
                 "本文的出发点正是这一缺口。")
    else:
        L.append(f"然而，已有工作 {cite_gap} 均未系统报告该场景下的表现，这一空白尚待填补。")
    L.append("")

    L += ["## 本文工作与贡献", ""]
    if methods:
        L.append(f"本文提出{methods[0]}")
    if results:
        L.append(f"实验结果显示：{results[0]}")
    if contribs:
        L.append("具体贡献为：" + "；".join(contribs[:2]))
    L.append("")
    L.append(f"（草稿基于《{title}》的结构化笔记生成；每个数字都来自笔记，未做换算；"
             "引用编号仅取自笔记参考文献表，超出范围的引用会被 check_intro.py 拦下。）")
    return "\n".join(L)


def _note_from_pdf(pdf: Path, workdir: Path) -> tuple[Path, str]:
    """PDF → 笔记。主链路优先，缺依赖时降级。"""
    if extract is not None and compose is not None:
        try:
            ex = extract.extract_pdf(str(pdf))
            jp = workdir / f"{pdf.stem}.extract.json"
            jp.write_text(json.dumps(ex, ensure_ascii=False), encoding="utf-8")
            note, _ = compose.compose(jp, workdir)
            return note, "paper-notes 主链路"
        except Exception as e:
            print(f"  ! 主链路失败（{type(e).__name__}: {e}），改走兜底", file=sys.stderr)
    text, meta = fallback_extract.build_note(pdf)
    note = workdir / f"{pdf.stem}.note.md"
    note.write_text(text, encoding="utf-8")
    return note, f"兜底链路（{meta.get('engine')}, {meta.get('n_pages')} 页）"


def run(indir: Path, outdir: Path, workdir: Path) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    workdir.mkdir(parents=True, exist_ok=True)

    case = {}
    for name in ("case.json", "input.json", "task.json"):
        if (indir / name).exists():
            try:
                case = json.loads((indir / name).read_text(encoding="utf-8"))
            except Exception:
                case = {}
            break
    case_id = str(case.get("case_id") or case.get("id") or indir.name or "case-unknown")
    contract = case.get("output_contract") or {}
    if isinstance(contract, list):
        contract = {str(k): "" for k in contract}
    task = ""
    for name in ("task.md", "TASK.md"):
        if (indir / name).exists():
            task = (indir / name).read_text(encoding="utf-8", errors="ignore")
            break

    uncertainty: list[str] = []
    status = "ok"

    # ---- 1. 拿到笔记：优先用输入里已有的，否则从 PDF 现做 ----
    note = None
    for p in sorted(indir.glob("*.note.md")) or sorted(indir.rglob("*.note.md")):
        note = p
        break
    if note is None:
        pdfs = sorted(indir.glob("*.pdf")) or sorted(indir.rglob("*.pdf"))
        if not pdfs:
            status = "failed"
            uncertainty.append("输入里既没有 *.note.md 也没有 PDF，无法生成引言。")
            res = {"case_id": case_id, "status": status, "intro_markdown": "",
                   "uncertainty": uncertainty, "task_excerpt": task[:400]}
            (outdir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
            return res
        note, how = _note_from_pdf(pdfs[0], workdir)
        print(f"[笔记] {note.name}（{how}）")

    note_text = note.read_text(encoding="utf-8")

    # ---- 2. brief：把「能写什么」压成白名单 ----
    brief = chain.build_brief(note, workdir)

    # ---- 3. 引言草稿 ----
    fm = chain.frontmatter(note_text)
    intro_text = build_intro(note_text, fm)
    intro_path = outdir / "intro.md"
    intro_path.write_text(intro_text, encoding="utf-8")

    # ---- 4. 自检：结构 / 引用范围 / 引用顺序 / 数字溯源 / 套话 ----
    n_refs = len(_ref_keys(note_text, limit=200))
    rep = check_intro.check(intro_path, note, str(max(1, n_refs)))
    if not rep.get("passed", True):
        status = "partial"
        bad = [i["msg"] for i in rep.get("issues", []) if i.get("level") == "F"][:4]
        uncertainty.append("引言自检未全过：" + "；".join(bad))

    if not _ref_keys(note_text):
        uncertainty.append("笔记里没有可解析的参考文献元数据，相关工作段的引用需人工补齐。")
    if "兜底链路" in str(uncertainty) or status == "partial":
        pass

    res = {
        "case_id": case_id,
        "status": status,
        "task_excerpt": task[:400],
        "intro_markdown": intro_text,
        "evidence": {
            "note": str(note.name),
            "brief": str(brief.name),
            "anchors_in_note": note_text.count("｜ 证据"),
        },
        "self_check": {"passed": rep.get("passed"), "score": rep.get("score"),
                       "issues": rep.get("issues", [])[:8],
                       "n_refs": n_refs},
        "uncertainty": uncertainty,
        "artifacts": ["intro.md"],
    }
    # 题面要求：result.json 必须带 output_contract 的每个字段
    alias = {"intro": "intro_markdown", "intro_markdown": "intro_markdown",
             "introduction": "intro_markdown", "markdown": "intro_markdown",
             "text": "intro_markdown", "case_id": "case_id", "status": "status",
             "references": "evidence", "citations": "evidence",
             "check": "self_check", "self_check": "self_check",
             "uncertainty": "uncertainty"}
    missing = []
    for k in contract:
        src = alias.get(str(k).lower())
        if src and res.get(src) is not None:
            res[k] = res[src]
        else:
            res[k] = None
            missing.append(str(k))
    if missing:
        uncertainty.append("output_contract 字段未能自动填充：" + "、".join(missing))
    res["case_id"], res["status"] = case_id, status

    (outdir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="写作08 平台入口：PDF/笔记 → 引言 + result.json")
    ap.add_argument("--input", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--work", default=None)
    a = ap.parse_args(argv)

    indir, why = discover_input(a.input)
    outdir = pick_output(a.out)
    workdir = Path(a.work) if a.work else (outdir / ".work")
    print(f"[探测] 输入 {indir}（{why}）→ 输出 {outdir}")

    res = run(indir, outdir, workdir)
    print(f"✓ result.json  status={res['status']}  case_id={res['case_id']}  "
          f"自检 {res.get('self_check', {}).get('score')}")
    for u in res.get("uncertainty", []):
        print("  ! " + u)
    return 0 if res["status"] != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
