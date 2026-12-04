#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
chain.py — 把「读笔记 → 写引言 → 润色」串成一条可校验的链路。

链路不是把三个脚本粘起来，而是**每步的产出都是下一步的受限输入**：

  笔记(note.md) ──brief──▶ 写作素材(intro_brief.md) ──模型──▶ 引言草稿
                                                              │
                                              check_intro ◀───┘  结构/引用/数字/套话
                                                   │
                                              paper-polish.analyze（复用同一套规则）

brief 的作用是「关掉模型的自由发挥空间」：只给它笔记里有的结论、只有效的引用编号、
只允许使用的数字清单。这样引言里出现编造数字的概率在生成阶段就被压掉了。

用法：
  python scripts/chain.py brief out_demo/sample_paper.note.md -o out_demo/
  python scripts/chain.py brief out_acl/acl2022_long1.note.md -o out_acl/ --author-year
  python scripts/chain.py brief note.md -o out/ --bib refs.bib     # 用 Zotero 导出的 .bib
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import bibtex as BIB  # noqa: E402

ANCHOR = re.compile(r"\[§[^\]\n]{1,80}?,\s*p\.\s*\d+(?:\s*[–-]\s*\d+)?\s*\]")
NUM = re.compile(r"\d+(?:[.,]\d+)+%?|\d+%|(?<![A-Za-z])\d{2,}(?![A-Za-z])")


def split_sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            out.setdefault(cur, [])
        elif cur and line.strip():
            out[cur].append(line.strip())
    return out


def frontmatter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    fm = {}
    for line in text[3:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip().strip('"')
    return fm


def bullets(lines: list[str]) -> list[str]:
    out = []
    for ln in lines:
        if ln.startswith(("-", "*")):
            body = ln.lstrip("-* ").strip()
            anchor = ""
            m = ANCHOR.search(body)
            if m:
                anchor = m.group(0)
                body = body[: m.start()].strip()
            out.append(f"{body}　{anchor}".strip())
    return out


def allowed_numbers(note_text: str) -> list[tuple[str, str]]:
    """笔记里出现过的数字 + 它所在小节的锚点，白名单式给模型用。"""
    secs = split_sections(note_text)
    seen: list[tuple[str, str]] = []
    for name in ("主要结果", "实验设置", "一句话结论", "结论与贡献"):
        for ln in secs.get(name, []):
            m = ANCHOR.search(ln)
            anchor = m.group(0) if m else ""
            for tok in NUM.findall(ANCHOR.sub("", ln)):
                seen.append((tok, anchor))
    dedup, seen_tok = [], set()
    for t, a in seen:
        if t not in seen_tok:          # 同一数字只列一次，保留首个出处
            seen_tok.add(t)
            dedup.append((t, a))
    return dedup


def build_brief(note_path: Path, outdir: Path, top: int = 8, author_year: bool = False,
                bib: Path | None = None) -> Path:
    text = note_path.read_text(encoding="utf-8")
    fm = frontmatter(text)
    secs = split_sections(text)
    nums = allowed_numbers(text)
    refs = [ln.lstrip("- ").strip() for ln in secs.get("引用信息", []) if ln.startswith("-")]
    refs = [r for r in refs if not r.startswith("未检测")]

    # 有 .bib 就以 .bib 为准：那里是用户在 Zotero 里维护的干净元数据，
    # 笔记里的条目来自 PDF 抽取，缺年份缺会议名是常态。
    bib_entries: list[dict] = []
    if bib is not None:
        bib_entries, _w = BIB.parse_bib(bib.read_text(encoding="utf-8"))   # 保持 .bib 原顺序

    def ref_line(i: int, r: str) -> str:
        r = re.sub(r"^\[\d+\]\s*", "", r)      # 笔记里已带 [n]，别重复
        if author_year:
            # 作者-年份制：取第一作者姓 + 年份
            m = re.match(r"([A-Z][\w'’\-]+).*?((?:19|20)\d{2})", r)
            if m:
                return f"- ({m.group(1)} et al., {m.group(2)}) — {r[:90]}"
        return f"- [{i}] {r}"

    lines = [
        f"# 引言写作素材 · {fm.get('title', '(untitled)')}",
        "",
        "> 本文件由 chain.py 从笔记生成。**写作时只许使用本文件给的内容**：",
        "> 数字只能用「允许的数字」清单里的，引用只能用「可引用文献」里的编号。",
        "> 越界即判不合格（check_intro.py 会查）。",
    ]
    if bib_entries:
        lines += [
            ">",
            f"> 文献表来自 `{bib.name}`（{len(bib_entries)} 条）。`[n]` 与 `⌗key` 一一对应：",
            "> 草稿里写 `[n]`，最终贴进 `.tex` 时改成 `\\cite{key}`，编号交给 `.bst` 决定，不要手改数字。",
        ]
    lines += [
        "",
        "## 一、这篇论文自己说了什么（只能转述，不许演绎）",
        f"- 标题：{fm.get('title', '')}",
        f"- 一句话结论：{' '.join(bullets(secs.get('一句话结论', [])))[:300]}",
    ]
    for name, label in (("研究问题", "它要解决的问题"), ("动机与背景", "为什么值得做")):
        lines.append(f"\n### {label}")
        for b in bullets(secs.get(name, []))[:4]:
            lines.append(f"- {b}")
    lines.append("\n### 它的做法与结果")
    for name in ("方法（核心思路）", "主要结果"):
        for b in bullets(secs.get(name, []))[:4]:
            lines.append(f"- {b}")

    lines += ["", "## 二、允许引用的文献（编号即引用序号）", ""]
    if bib_entries:
        for i, e in enumerate(bib_entries, start=1):
            body = BIB.to_ref(e, "numeric", i)
            if author_year and e.get("authors"):
                a0 = e["authors"][0]["last"]
                body = f"({a0} et al., {e['year']}) — {e['title']}"
            lines.append(f"- {body}  ⌗{e['key']}")
    elif refs:
        for i, r in enumerate(refs[: max(top, len(refs))], start=1):
            lines.append(ref_line(i, r))
    else:
        lines.append("- （笔记未带参考文献，本文只能自引或不引，不得编造引用）")

    if bib_entries:
        lines += ["", "## 二·附、BibTeX 条目（可直接贴进 .bib）", "", "```bibtex"]
        lines += [e["raw"].strip() for e in bib_entries]
        lines += ["```"]

    lines += ["", "## 三、允许使用的数字（括号内是出处锚点）", ""]
    if nums:
        for t, a in nums:
            lines.append(f"- `{t}` 　{a}")
    else:
        lines.append("- （无）")

    lines += [
        "",
        "## 四、写作要求（硬约束）",
        "1. 四段结构：领域背景 → 具体问题 → 已有工作的不足（gap）→ 本文做法与贡献。**gap 段必须引用至少 2 篇文献**。",
        "2. 每个数字只能取自「允许的数字」清单，且必须紧跟对应引用或锚点；不许换算后当新数字用。",
        "3. 引用编号只能取自「可引用文献」，按首次出现顺序递增（[1] [2] [3]…）。",
        "4. 不许出现 first / novel / state-of-the-art 这类断言，除非同句有引用或数字支撑。",
        "5. 不要写「随着…的发展」这类套话开篇；第一句直接给领域事实。",
        "6. 长度 180–260 词（英文）/ 300–450 字（中文）。",
        "",
        "## 五、写完自检",
        "```bash",
        f"python scripts/check_intro.py <草稿>.md --note {note_path.name} --refs <extract>.json",
        "```",
        "结构、引用范围、引用顺序、数字溯源、套话五项全过才算可用。",
    ]
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"{note_path.name.replace('.note.md', '')}.intro_brief.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "brief":          # 允许 `chain.py brief <note>` 的写法
        argv = argv[1:]
    ap = argparse.ArgumentParser(description="生成引言写作素材")
    ap.add_argument("notes", nargs="+")
    ap.add_argument("-o", "--outdir", default=".")
    ap.add_argument("--top", type=int, default=8, help="最多列多少条参考文献")
    ap.add_argument("--author-year", action="store_true", help="按作者-年份制给引用")
    ap.add_argument("--bib", help="Zotero 导出的 .bib；给了就以它为准")
    a = ap.parse_args(argv)
    for n in a.notes:
        out = build_brief(Path(n), Path(a.outdir), a.top, a.author_year,
                          Path(a.bib) if a.bib else None)
        print(f"✓ {Path(n).name} → {out.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
