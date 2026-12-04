#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyze.py — 学术文本的语言问题诊断器（确定性规则，不调用模型）。中英双语。

为什么先诊断再润色：让模型"整体改一遍"有三个问题——你无法复现、无法比较、
也不知道它到底改掉了几处。所以先把可枚举的问题定位到具体行号和字符位置，
再让模型只处理这些位置，改完用 verify.py 校验事实没被改掉。

分类（中英共用同一套语义标签）：
  W 冗余表达   in order to / due to the fact that / 在一定程度上 / 通过…的方式
  N 名词化     the utilization of / conduct an investigation of / 对…进行研究
  H 对冲堆叠   may possibly / it seems that … might / 似乎可以 / 或许能够
  V 模糊量化   significantly / substantially（附近没有数字）/ 大幅提升 / 大量实验
  C 中式表达   according to … we can see / 越来越多的 / 在…方面
  Y 套话空话   具有重要的理论意义 / 取得了一定的成果 / 起到了关键作用
  L 长句       英文 > 35 词；中文 > 60 字
  P 被动密集   英文同句 ≥2 处被动；中文同句 ≥2 个「被」
  R 重复       同一实词 60 词窗口内出现 3 次以上（仅英文，中文分词不可靠，不做）

度量单位：英文按词、中文按字（含标点外的汉字），混合文本相加。
这一点很关键——若按英文词数统计，中文文本词数恒为 0，语言分会永远 100。

用法：
  python analyze.py draft.md
  python analyze.py draft.md --json
  python analyze.py draft.md draft_polished.md      # 对比前后
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# (正则, 类别, 建议, 原因, 严重度 1-3)
RULES: list[tuple[str, str, str, str, int]] = [
    # ---------- 冗余表达
    (r"\bin order to\b", "W", "to", "改用 to", 1),
    (r"\bdue to the fact that\b", "W", "because", "改用 because", 2),
    (r"\bin spite of the fact that\b", "W", "although", "改用 although", 2),
    (r"\bit (?:is|should be) (?:worth )?not(?:ed|ing) that\b", "W", "（删）", "直接陈述结论", 2),
    (r"\ba (?:large|great|significant) number of\b", "W", "many", "改用 many", 1),
    (r"\bat the present time\b", "W", "now", "改用 now", 1),
    (r"\bin the event that\b", "W", "if", "改用 if", 1),
    (r"\bhas the ability to\b", "W", "can", "改用 can", 1),
    (r"\bmake use of\b", "W", "use", "改用 use", 1),
    (r"\bfor the purpose of\b", "W", "to", "改用 to", 1),
    (r"\bin view of the fact that\b", "W", "because", "改用 because", 2),
    # ---------- 名词化
    (r"\bthe utilization of\b", "N", "using", "改用动词 using", 2),
    (r"\bconduct(?:ed|s)? an? (?:investigation|analysis|study|evaluation|comparison) of\b", "N", "investigate/analyze/study", "改用动词", 2),
    (r"\bperform(?:ed|s)? an? (?:evaluation|comparison) of\b", "N", "evaluate/compare", "改用动词", 2),
    (r"\bthe implementation of\b", "N", "implementing", "改用动词", 1),
    (r"\bmade a comparison between\b", "N", "compared", "改用动词", 2),
    # ---------- 对冲堆叠
    (r"\b(?:may|might|could) possibly\b", "H", "may/might", "去掉 possibly", 2),
    (r"\b(?:could|may|might) potentially\b", "H", "could/may", "去掉 potentially", 2),
    (r"\bit (?:seems|appears) (?:to suggest|that)\b", "H", "suggest that", "直接说 suggests", 2),
    (r"\bit could be argued that\b", "H", "（删）", "直接给论断", 2),
    (r"\bto some extent\b", "H", "（删或量化）", "要么量化要么删", 1),
    # ---------- 中式表达
    (r"\baccording to [^.]{0,60}?,? we can (?:see|find|know)\b", "C", "（改）", "改为 The results show that…", 2),
    (r"\bthis paper mainly (?:introduces|discusses)\b", "C", "presents", "改用 presents", 2),
    (r"\bplays? an? (?:important|key|vital|significant) role in\b", "C", "is central to", "改用 is central to", 2),
    (r"\bwith the (?:rapid )?development of\b", "C", "（删或具体化）", "删掉套话，直接给事实", 1),
    (r"\bmore and more\b", "C", "increasingly", "改用 increasingly", 1),
    (r"\bcan be said (?:that|to)\b", "C", "is", "改用 is", 2),
    # ---------- 模糊量化（附近无数字）
    (r"\bsignificantly\b", "V", "量化或删", "给出数值/统计量", 2),
    (r"\bsubstantially\b", "V", "量化或删", "给出数值", 2),
    (r"\bconsiderably\b", "V", "量化或删", "给出数值", 2),
    (r"\bdramatically\b", "V", "量化或删", "给出数值", 2),
    (r"\ba lot of\b", "V", "many/much", "书面语用 many/much", 1),
    (r"\bvery (?:important|significant|useful|good)\b", "V", "essential/useful", "换具体形容词", 1),
]

# 中文规则库。同一套类别标签，理由不同：中文论文的主要毛病集中在
# 「动词虚化 + 套话 + 模糊量化」，与英文的「名词化 + 被动」不完全重合。
RULES_ZH: list[tuple[str, str, str, str, int]] = [
    # ---------- 冗余（结构性啰嗦，删了不减信息）
    (r"在?一定程度上", "W", "量化或删", "要么给出程度数值，要么删", 2),
    (r"基于[^，。；]{2,14}的基础上", "W", "基于…/在…基础上", "「基于」与「基础上」重复", 2),
    (r"通过[^，。；]{2,12}的方式", "W", "用状语直接说", "改为方式状语", 1),
    (r"值得注意的是[，,]?", "W", "（删）", "直接陈述，不必提示读者", 1),
    (r"众所周知[，,]?", "W", "（删）", "论文里没有「众所周知」", 2),
    (r"不言而喻", "W", "（删）", "删", 2),
    (r"毋庸置疑[，,]?", "W", "（删）", "删，改用证据", 1),
    # ---------- 名词化 / 动词虚化
    # "进行了系统的分析" 中间夹修饰语也算虚化，但不能跨句读
    (r"(?:进行|开展|加以|予以)(?:了)?[^，。；]{0,8}?(?:研究|分析|实验|测试|评估|比较|讨论|说明|计算|统计|探讨|验证)",
     "N", "改实义动词", "「进行研究」→「研究」", 2),
    (r"对[^，。；]{2,20}(?:进行|开展)(?:了)?[^，。；]{0,8}?(?:研究|分析|实验|测试|评估|比较|讨论|验证)",
     "N", "改实义动词", "「对 X 进行分析」→「分析 X」", 2),
    (r"作出(?:了)?(?:贡献|解释|回答)", "N", "贡献/解释（动词）", "改实义动词", 1),
    # ---------- 对冲
    (r"似乎(?:可以|能够|表明)", "H", "直接说结论", "去掉「似乎」", 2),
    (r"或许(?:可以|能够)", "H", "可能/能", "只用一层", 1),
    (r"有可能(?:会)?", "H", "可能", "「有可能」→「可能」", 1),
    (r"在某种程度上", "H", "（删或量化）", "删或量化", 1),
    # ---------- 模糊量化（附近无数字）
    (r"(?:大幅|大幅度|显著|明显|极大地|大大|进一步)(?:地)?(?:提升|提高|改善|降低|减少|增加|增强|优于|超过)",
     "V", "给出数值", "写清提升多少", 2),
    (r"(?:大量|许多|众多)(?:的)?(?:实验|数据|样本|研究|文献)", "V", "给出数量", "写清几组/几篇", 1),
    (r"(?:较好|良好|不错|优异)的?(?:效果|性能|表现|结果)", "V", "量化", "给出指标值", 2),
    # ---------- 套话空话（可整句删掉而不损失信息）
    # 「具有重要的理论意义和实践价值」中间会夹修饰语
    (r"具有(?:重要|深远|重大)(?:的)?[^，。；]{0,6}?(?:意义|价值|作用)", "Y", "（删）", "空话，删", 2),
    (r"取得(?:了)?(?:一定|较好|显著|丰硕)(?:的)?(?:成果|效果|进展|成绩)", "Y", "写具体结果", "写具体结果", 2),
    (r"起到(?:了)?(?:重要|关键|积极|推动)(?:的)?作用", "Y", "说明具体作用", "说明具体机制", 2),
    (r"在[^，。；]{2,12}的背景下", "Y", "（删）", "套话开篇", 1),
    (r"随着[^，。；]{2,20}的(?:不断|快速|迅猛|飞速)发展", "Y", "（删或改成事实）", "套话开篇", 1),
    (r"为[^，。；]{2,12}提供了?(?:新的|重要的)?(?:思路|参考|借鉴|方向)", "Y", "（删或具体化）", "空话收尾", 1),
    # ---------- 中式/翻译腔（中文稿里是口语化与生硬直译）
    (r"越来越多的", "C", "日益增多", "书面语用「日益」", 1),
    (r"本文(?:主要)?(?:介绍|阐述|讨论|围绕)了?", "C", "直接给贡献", "「本文介绍了」→「本文提出」", 1),
    (r"在[^，。；]{2,10}方面", "C", "（改主语）", "连续出现时改为主语直陈", 1),
]

COMPILED = [(re.compile(p, re.I), cat, sug, why, sev) for p, cat, sug, why, sev in RULES]
COMPILED_ZH = [(re.compile(p), cat, sug, why, sev) for p, cat, sug, why, sev in RULES_ZH]

NUM_NEAR = re.compile(r"\d+(?:[.,]\d+)*\s*(?:%|percent|papers|samples|cases|times)?")
PASSIVE = re.compile(r"\b(?:is|are|was|were|be|been|being)\s+(?:\w+ed|done|made|shown|found|given)\b", re.I)
CITATION = re.compile(r"\[\d+(?:[,\-–]\s*\d+)*\]|\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?,\s*\d{4}\)")
WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")
CJK = re.compile(r"[\u4e00-\u9fff]")
# 中文句末标点后通常不空格，所以不能只按 "\s+" 切
SENT_SPLIT = re.compile(r"(?<=[。！？])|(?<=[.!?])\s+")

STOP = set("""a an the of to in on at for with by as is are was were be been being it its this that these those
we our they their and or but not no than then so if when which who whom whose from into over under about
can could may might will would shall should do does did have has had also such more most very""".split())


def n_units(text: str) -> int:
    """度量单位：汉字按字、英文按词。中文若按词数算会恒为 0。"""
    return len(CJK.findall(text)) + len(WORD.findall(text))


def sentences(text: str) -> list[tuple[int, str]]:
    """按行保留行号（润色稿要能定位回原文行）。"""
    out = []
    for i, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        for s in SENT_SPLIT.split(line.strip()):
            if s and s.strip():
                out.append((i, s.strip()))
    return out


def _near_number(sent: str, start: int, end: int) -> bool:
    """模糊量化词附近 30 字/60 词内有数字，就不算「模糊」。"""
    return bool(re.search(r"\d", sent[max(0, start - 30): end + 60]))


def diagnose(text: str) -> dict:
    issues: list[dict] = []
    for line_no, sent in sentences(text):
        for rx, cat, sug, why, sev in COMPILED + COMPILED_ZH:
            for m in rx.finditer(sent):
                if cat == "V" and _near_number(sent, m.start(), m.end()):
                    continue
                issues.append({
                    "line": line_no, "cat": cat, "span": m.group(0),
                    "suggestion": sug, "why": why, "severity": sev,
                    "context": sent[:120],
                })
        # 长句：英文 > 35 词，中文 > 60 字
        n_words = len(WORD.findall(sent))
        n_cjk = len(CJK.findall(sent))
        if n_words > 35:
            issues.append({"line": line_no, "cat": "L", "span": f"{n_words} words",
                           "suggestion": "拆成 2–3 句", "why": "单句 > 35 词，审稿人常挑",
                           "severity": 2, "context": sent[:120]})
        elif n_cjk > 60:
            issues.append({"line": line_no, "cat": "L", "span": f"{n_cjk} 字",
                           "suggestion": "拆成 2–3 句", "why": "单句 > 60 字，读起来要回看",
                           "severity": 2, "context": sent[:120]})
        # 被动
        passives = PASSIVE.findall(sent)
        if len(passives) >= 2:
            issues.append({"line": line_no, "cat": "P", "span": ", ".join(passives),
                           "suggestion": "改主动或合并", "why": "同句 ≥2 处被动",
                           "severity": 1, "context": sent[:120]})
        elif sent.count("被") >= 2:
            issues.append({"line": line_no, "cat": "P", "span": "被…被…",
                           "suggestion": "改主动", "why": "同句 ≥2 个「被」",
                           "severity": 1, "context": sent[:120]})

    # 近距离重复实词：同一实词在 60 词窗口内出现 ≥3 次（中文不做，分词不可靠）
    sents = sentences(text)
    tokens: list[tuple[int, str]] = []          # (句子下标, 小写词)
    for si, (_ln, sent) in enumerate(sents):
        tokens.extend((si, w.lower()) for w in WORD.findall(sent))
    pos: dict[str, list[int]] = {}
    for idx, (_si, w) in enumerate(tokens):
        if w in STOP or len(w) < 5:
            continue
        pos.setdefault(w, []).append(idx)
    for w, idxs in pos.items():
        for a, _b, c in zip(idxs, idxs[1:], idxs[2:]):
            if c - a <= 60:
                issues.append({
                    "line": sents[tokens[a][0]][0], "cat": "R", "span": w,
                    "suggestion": "换表达或合并", "why": "60 词内出现 3 次以上",
                    "severity": 1, "context": sents[tokens[a][0]][1][:120],
                })
                break

    counts: dict[str, int] = {}
    for i in issues:
        counts[i["cat"]] = counts.get(i["cat"], 0) + 1
    units = n_units(text)
    weight = sum(i["severity"] for i in issues)
    zh = len(CJK.findall(text))
    lang = "zh" if zh > units * 0.3 else ("mixed" if zh else "en")
    return {
        "lang": lang,
        "n_units": units,
        "n_words": units,                       # 兼容旧字段名
        "n_cjk": zh,
        "n_sentences": len(sents),
        "n_issues": len(issues),
        "by_category": counts,
        "density_per_100w": round(len(issues) / max(units, 1) * 100, 2),
        "weighted_score": weight,
        "score": max(0, 100 - round(weight / max(units, 1) * 400)),
        "issues": issues,
    }


def render(rep: dict, limit: int = 40) -> str:
    tag = {"W": "冗余", "N": "名词化", "H": "对冲", "V": "模糊量化",
           "C": "中式/口语", "Y": "套话", "L": "长句", "P": "被动", "R": "重复"}
    unit = "字" if rep.get("lang") == "zh" else "词"
    lines = [
        f"{rep['n_units']} {unit} / {rep['n_sentences']} 句 · 问题 {rep['n_issues']} 处 "
        f"（密度 {rep['density_per_100w']}/100 {unit}）· 语言分 {rep['score']}/100",
        "-" * 74,
    ]
    if rep["by_category"]:
        lines.append("分布：" + "  ".join(f"{tag.get(k, k)} {v}" for k, v in sorted(rep["by_category"].items())))
        lines.append("")
    for i in rep["issues"][:limit]:
        lines.append(f"  L{i['line']:<4}[{tag.get(i['cat'], i['cat'])}] {i['span'][:40]:42s} → {i['suggestion']}")
    if rep["n_issues"] > limit:
        lines.append(f"  … 另有 {rep['n_issues'] - limit} 处")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="学术文本语言问题诊断（中英双语）")
    ap.add_argument("files", nargs="+", help="一个为诊断，两个为前后对比")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    reps = []
    for f in a.files:
        reps.append((Path(f).name, diagnose(Path(f).read_text(encoding="utf-8"))))
    if a.json:
        print(json.dumps({n: r for n, r in reps}, ensure_ascii=False, indent=2))
        return 0

    for n, r in reps:
        print(f"### {n}")
        print(render(r))
        print()
    if len(reps) == 2:
        b, aft = reps[0][1], reps[1][1]
        d_iss = b["n_issues"] - aft["n_issues"]
        d_w = b["n_units"] - aft["n_units"]
        print("### 前后对比")
        print(f"  问题数 {b['n_issues']} → {aft['n_issues']}（{'↓' if d_iss >= 0 else '↑'}{abs(d_iss)}）")
        print(f"  长度   {b['n_units']} → {aft['n_units']}（{'↓' if d_w >= 0 else '↑'}{abs(d_w)}，"
              f"{abs(d_w) / max(b['n_units'], 1):.1%}）")
        print(f"  语言分 {b['score']} → {aft['score']}")
        print("\n  下一步：python verify.py <原文> <润色稿>   # 校验数字/引用没被改掉")
    return 0


if __name__ == "__main__":
    sys.exit(main())
