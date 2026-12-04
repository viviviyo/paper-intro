#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bibtex.py — 读 .bib 文件，给引言链路提供「真实可引文献」。

为什么需要它：chain.py 原来只从笔记里取参考文献，而笔记里的条目来自 PDF 抽取，
格式参差、缺年份、缺会议名。用户真正在用的是 Zotero —— 那里有干净的元数据。
打通之后，引言的引用编号可以直接对上 `.bib`，写完把对应条目贴进 `.tex` 就行。

不依赖第三方库（不用 bibtexparser），因为要能塞进任何一个学生的环境里跑。
支持的写法：
  @article{key, title = {...}, author = "A and B", year = 2024, ...}
  值可以是 {...}（可嵌套）、"..."、裸数字，以及 `#` 拼接
  @string / @comment / @preamble 跳过；解析失败的条目跳过并计入 warnings，不抛异常

用法：
  python scripts/bibtex.py refs.bib                     # 解析 + 体检
  python scripts/bibtex.py refs.bib --json
  python scripts/bibtex.py refs.bib --out refs.md       # 生成编号制文献表
  python scripts/bibtex.py refs.bib --style author-year
  python scripts/bibtex.py --selftest                   # 跑内置用例

接到链路里：
  python scripts/chain.py note.md -o out/ --bib refs.bib
  python scripts/check_intro.py draft.md --note n.md --refs refs.bib
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

SKIP_TYPES = {"comment", "string", "preamble"}

# LaTeX 重音/特殊字符 → 纯文本。丢重音好过留一堆 {\"u}，
# 作者姓里的 "M{\"u}ller" 在正文里写成 Muller 没人会误会。
SPECIAL = {
    r"\&": "&", r"\%": "%", r"\_": "_", r"\$": "$", r"\#": "#",
    r"\textendash": "–", r"\textemdash": "—", r"---": "—", r"--": "–",
    r"\ss": "ss", r"\aa": "a", r"\AA": "A", r"\o": "o", r"\O": "O",
    r"\l": "l", r"\L": "L", r"\i": "i", r"\j": "j", r"~": " ",
}
ACCENT = re.compile(r"\\[\'\"\^`~=.uvHcdbtkr]\s*\{?\s*([A-Za-z])\s*\}?")
CMD = re.compile(r"\\[a-zA-Z]+\s*")


def _clean_latex(s: str) -> str:
    if not s:
        return ""
    for k, v in SPECIAL.items():
        s = s.replace(k, v)
    s = ACCENT.sub(lambda m: m.group(1), s)      # {\"u} → u
    s = CMD.sub("", s)                            # \textit{...} → {...}
    s = s.replace("{", "").replace("}", "")
    s = re.sub(r"\s+", " ", s).strip()
    # 去重音之后仍有组合字符就归一化掉
    return "".join(c for c in unicodedata.normalize("NFC", s)
                   if not unicodedata.combining(c)).strip()


def _read_value(text: str, i: int, macros: dict[str, str] | None = None) -> tuple[str, int]:
    """从 i 开始读一个字段值，返回 (值, 新位置)。支持 {..} / ".." / 裸词 / # 拼接。"""
    parts: list[str] = []
    n = len(text)
    while True:
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        ch = text[i]
        if ch == "{":
            depth, j = 1, i + 1
            while j < n and depth:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                j += 1
            parts.append(text[i + 1: j - 1])
            i = j
        elif ch == '"':
            depth, j = 0, i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                elif text[j] == '"' and depth == 0:
                    break
                j += 1
            parts.append(text[i + 1: j])
            i = j + 1
        else:
            m = re.match(r"[^,}\s#]+", text[i:])
            if not m:
                i += 1
                break
            tok = m.group(0)
            # 裸词是 @string 宏名或月份缩写，能展开就展开
            parts.append(macros.get(tok.lower(), tok) if macros else tok)
            i += m.end()
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i < n and text[i] == "#":          # 宏拼接，继续读下一段
            i += 1
            continue
        break
    return "".join(parts), i


def parse_bib(text: str) -> tuple[list[dict], list[str]]:
    entries: list[dict] = []
    warnings: list[str] = []
    macros: dict[str, str] = {}
    i, n = 0, len(text)
    while True:
        at = text.find("@", i)
        if at < 0:
            break
        m = re.match(r"@\s*([A-Za-z]+)\s*([{(])", text[at:])
        if not m:
            i = at + 1
            continue
        etype = m.group(1).lower()
        open_ch = m.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        start = at + m.end()
        # 找条目结尾：括号配对
        depth, j = 1, start
        while j < n and depth:
            c = text[j]
            if c == "\\":
                j += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif c == open_ch and open_ch == "(":
                depth += 1
            elif c == close_ch and open_ch == "(":
                depth -= 1
            j += 1
        body = text[start: j - 1]
        raw = text[at: j]
        i = j

        if etype == "string":              # @string{acl = "Association…"} 先存起来
            sm = re.match(r"\s*([A-Za-z][\w\-:]*)\s*=\s*", body)
            if sm:
                val, _ = _read_value(body, sm.end(), macros)
                macros[sm.group(1).lower()] = val
            continue
        if etype in SKIP_TYPES:
            continue
        # key 是第一个逗号之前的部分
        km = re.match(r"\s*([^,]*)\s*,", body)
        if not km:
            warnings.append(f"条目无 key，已跳过：@{etype}{{{body[:40]}…")
            continue
        key = km.group(1).strip()
        fields_raw = body[km.end():]

        fields: dict[str, str] = {}
        k = 0
        fn = len(fields_raw)
        while k < fn:
            while k < fn and fields_raw[k] in " \t\r\n,":
                k += 1
            fm = re.match(r"([A-Za-z][\w\-:]*)\s*=", fields_raw[k:])
            if not fm:
                break
            name = fm.group(1).lower()
            val, k = _read_value(fields_raw, k + fm.end(), macros)
            fields[name] = _clean_latex(val)
            while k < fn and fields_raw[k] in " \t\r\n,":
                k += 1

        if not fields.get("title"):
            warnings.append(f"条目 {key or '(无 key)'} 缺 title")
        if not (fields.get("author") or fields.get("editor")):
            warnings.append(f"条目 {key or '(无 key)'} 缺 author/editor")
        if not fields.get("year"):
            warnings.append(f"条目 {key or '(无 key)'} 缺 year")

        entries.append({
            "type": etype,
            "key": key,
            "title": fields.get("title", ""),
            "authors": parse_authors(fields.get("author", "")),
            "year": (re.search(r"(?:19|20)\d{2}", fields.get("year", "")) or [""])[0]
                    if fields.get("year") else "",
            "venue": (fields.get("journal") or fields.get("booktitle")
                      or fields.get("publisher") or fields.get("school") or ""),
            "volume": fields.get("volume", ""),
            "pages": fields.get("pages", ""),
            "doi": fields.get("doi", ""),
            "url": fields.get("url", ""),
            "abstract": fields.get("abstract", ""),
            "fields": fields,
            "raw": raw,
        })
    return entries, warnings


def parse_authors(s: str) -> list[dict]:
    """BibTeX 作者串 → [{last, first}]。支持 Last, First / First Last / 逗号分隔多人。"""
    if not s:
        return []
    out = []
    for chunk in re.split(r"\s+and\s+", s):
        chunk = chunk.strip().rstrip(",").strip()
        if not chunk:
            continue
        if "," in chunk:
            last, _, first = chunk.partition(",")
            out.append({"last": last.strip(), "first": first.strip()})
        else:
            toks = chunk.split()
            if len(toks) == 1:
                out.append({"last": toks[0], "first": ""})
            else:
                out.append({"last": toks[-1], "first": " ".join(toks[:-1])})
    return out


def _initials(first: str) -> str:
    parts = re.split(r"[\s.\-]+", first)
    return " ".join(f"{p[0]}." for p in parts if p)


def author_str(authors: list[dict], max_n: int = 3) -> str:
    if not authors:
        return ""
    shown = authors[:max_n]
    names = []
    for a in shown:
        ini = _initials(a.get("first", ""))
        names.append(f"{a['last']}, {ini}".strip().rstrip(","))
    s = ", ".join(names)
    if len(authors) > max_n:
        s += " et al."
    return s


def to_ref(e: dict, style: str = "numeric", idx: int = 1) -> str:
    """生成一条参考文献（不带编号样式由调用方加）。"""
    head = ""
    if style == "key":
        head = f"[{e['key']}] "
    elif style == "numeric":
        head = f"[{idx}] "
    bits = [author_str(e["authors"]).rstrip(".")]      # 否则会出现 "K.. (2023)"
    if e.get("year"):
        bits.append(f"({e['year']})")
    core = ". ".join(b for b in bits if b)
    tail = []
    if e.get("title"):
        tail.append(e["title"])
    if e.get("venue"):
        tail.append(e["venue"])
    if e.get("volume"):
        tail.append(f"vol. {e['volume']}")
    if e.get("pages"):
        tail.append(f"pp. {e['pages']}")
    if e.get("doi"):
        tail.append(f"doi:{e['doi']}")
    s = f"{head}{core}. " + ". ".join(tail) if core else f"{head}" + ". ".join(tail)
    return re.sub(r"\s+", " ", s).strip().rstrip(".") + "."


def refs_from_bib(path: Path, style: str = "numeric", sort: bool = False) -> list[str]:
    """默认保持 .bib 里的原顺序：编号变动会让作者困惑，稳定优先。"""
    entries, _w = parse_bib(path.read_text(encoding="utf-8"))
    if sort:
        entries = sorted(entries, key=lambda e: (e.get("year") or "0", e.get("key") or ""))
    return [to_ref(e, style, i) for i, e in enumerate(entries, start=1)]


def health(entries: list[dict], warnings: list[str]) -> dict:
    """给 Zotero 用户的值钱东西：重复条目、缺字段。"""
    seen_title: dict[str, str] = {}
    seen_doi: dict[str, str] = {}
    dup_title, dup_doi = [], []
    for e in entries:
        t = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", e["title"].lower())[:60]
        if t and t in seen_title:
            dup_title.append((e["key"], seen_title[t], e["title"][:60]))
        elif t:
            seen_title[t] = e["key"]
        d = e.get("doi", "").lower().strip()
        if d and d in seen_doi:
            dup_doi.append((e["key"], seen_doi[d]))
        elif d:
            seen_doi[d] = e["key"]
    years = [int(e["year"]) for e in entries if e.get("year", "").isdigit()]
    return {
        "n_entries": len(entries),
        "n_warnings": len(warnings),
        "warnings": warnings,
        "duplicate_titles": dup_title,
        "duplicate_dois": dup_doi,
        "n_with_doi": sum(1 for e in entries if e.get("doi")),
        "year_range": (min(years), max(years)) if years else (0, 0),
        "types": _count(e["type"] for e in entries),
    }


def _count(it) -> dict:
    out: dict[str, int] = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


SELFTEST_BIB = r"""
@string{acl = "Association for Computational Linguistics"}

@article{smith2024layout,
  title   = {Reading Order Recovery in {T}hree-{C}olumn {PDF}s},
  author  = {Smith, John A. and M{\"u}ller, Anna and Chen, Wei and Park, Ji-Ho},
  journal = {Transactions on Document Analysis},
  year    = {2024},
  volume  = {12},
  pages   = {101--118},
  doi     = {10.1000/toda.2024.12}
}

@inproceedings{li2023snap,
  title     = "SNAP: A Benchmark for Document Understanding",
  author    = "Li, Xiaoming and O'Brien, Kate",
  booktitle = acl,
  year      = 2023,
  pages     = {1--15}
}

@misc{noauthor2022,
  title = {An Entry Missing Author and Year},
  note  = {用于测试缺字段告警}
}
"""


def selftest() -> int:
    entries, warns = parse_bib(SELFTEST_BIB)
    ok = True

    def eq(got, want, label):
        nonlocal ok
        if got != want:
            ok = False
            print(f"  ✗ {label}: got {got!r}, want {want!r}")
        else:
            print(f"  ✓ {label}: {want!r}")

    print("内置用例：")
    eq(len(entries), 3, "条目数（@string 被跳过）")
    eq(entries[0]["key"], "smith2024layout", "第一个 key")
    eq(entries[0]["title"], "Reading Order Recovery in Three-Column PDFs", "标题去嵌套花括号")
    eq(len(entries[0]["authors"]), 4, "作者数")
    eq(entries[0]["authors"][1]["last"], "Muller", "重音字符归一化")
    eq(entries[1]["venue"], "Association for Computational Linguistics", "裸宏值")
    eq(entries[1]["year"], "2023", "裸数字年份")
    eq(entries[1]["authors"][1]["last"], "O'Brien", "带撇号作者")
    eq(to_ref(entries[1], "numeric", 2).startswith("[2] Li, X., O'Brien, K."), True, "编号制格式")
    h = health(entries, warns)
    eq(h["n_warnings"], 2, "缺 author + 缺 year 两条告警")
    print("  ✓" if ok else "  ✗", "selftest", "通过" if ok else "失败")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="解析 .bib（Zotero 导出）")
    ap.add_argument("bib", nargs="?", help=".bib 文件")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", help="输出编号制文献表到 .md")
    ap.add_argument("--style", choices=["numeric", "author-year", "key"], default="numeric")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)

    if a.selftest:
        return selftest()
    if not a.bib:
        ap.error("需要 .bib 文件（或 --selftest）")

    path = Path(a.bib)
    if not path.exists():
        print(f"✗ 找不到 {path}", file=sys.stderr)
        return 2
    entries, warns = parse_bib(path.read_text(encoding="utf-8"))
    h = health(entries, warns)
    refs = [to_ref(e, a.style, i) for i, e in enumerate(entries, start=1)]

    if a.json:
        print(json.dumps({"health": h, "entries": entries, "refs": refs},
                         ensure_ascii=False, indent=2))
        return 0

    print(f"{path.name}：{h['n_entries']} 条（{', '.join(f'{k} {v}' for k, v in h['types'].items())}）"
          f"｜年份 {h['year_range'][0]}–{h['year_range'][1]}｜带 DOI {h['n_with_doi']} 条")
    if h["warnings"]:
        print(f"\n⚠ {h['n_warnings']} 条元数据不全：")
        for w in h["warnings"][:10]:
            print(f"  - {w}")
    if h["duplicate_titles"]:
        print("\n⚠ 疑似重复条目：")
        for a_, b_, t in h["duplicate_titles"][:5]:
            print(f"  - {a_} ↔ {b_}：{t}")
    if h["duplicate_dois"]:
        print("\n⚠ DOI 重复：")
        for a_, b_ in h["duplicate_dois"][:5]:
            print(f"  - {a_} ↔ {b_}")
    print("\n文献表：")
    for r in refs:
        print(f"  {r}")

    if a.out:
        body = [f"# 参考文献（来自 {path.name}）", ""]
        body += [f"{r}" for r in refs]
        Path(a.out).write_text("\n".join(body) + "\n", encoding="utf-8")
        print(f"\n✓ 已写入 {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
