---
name: lit-chain
description: 把「读论文笔记 → 写引言 → 润色」串成可校验的链路。当用户要基于读过的文献写论文引言/相关工作、要把笔记变成可引用的写作素材、或要求引言"数字和引用不能瞎编"时使用。触发词：写引言、introduction、相关工作、文献综述、据笔记写作、引用管理、链路、组合使用 paper-notes 与 paper-polish。
---

# lit-chain · 读笔记 → 写引言 → 润色

## 平台评测怎么调用本 Skill（先读这一节）

题面（`task.md` 的 Harbor 技术提交约定）规定的路径，逐字照抄，不要改：

| 方向 | 路径 | 说明 |
| --- | --- | --- |
| Skill 安装 | `/skills/weekly-skill` | 评测方把本包放这里 |
| 输入 | `/input/case.json` + `/input/task.md` | `case.json` 含 `case_id` 与 `output_contract` |
| 输入 | `/input/*.pdf` 或 `/input/*.note.md` | 有笔记就直接用，只有 PDF 就先做笔记 |
| 中间 | `/app/work` | 随便写 |
| 输出 | **`/app/output/result.json`** | 唯一硬性验收入口，必须带 `case_id` 与契约字段 |

一条命令跑完：

```bash
python scripts/run_case.py            # 自动探测输入；输出默认 /app/output
python scripts/run_case.py --input <探测到的目录> --out <可写目录>
```

脚本做四件事：PDF → 笔记（复用 `extract.py` + `compose.py`，无 pymupdf 时退到 `pypdf`）
→ `chain.py` 出写作素材白名单 → 生成四段式引言 → `check_intro.py` 自检。

输出 `result.json` 的关键字段：

| 字段 | 含义 |
| --- | --- |
| `intro_markdown` | 引言与相关工作全文（背景 / 相关工作 / 空白 / 贡献四段） |
| `evidence` | 用了哪份笔记、brief、笔记里有多少处锚点 |
| `self_check` | 结构 / 引用范围 / 引用顺序 / 数字溯源 / 套话 五项结论与分数 |
| `uncertainty` | 材料缺口、自检未过项、契约字段填充情况 |

硬规则：

1. **引用编号只能取自笔记的参考文献表**，越界即判不合格（`check_intro.py` 会拦）。
2. **数字只能来自笔记**，不许换算后当新数字用。
3. 断言句（first / novel / state-of-the-art）必须同句有引用或数字支撑。
4. 相关工作的分组依据必须写在段内，不能只罗列文献。
5. 材料不足以支撑某段时，写明缺口（`uncertainty`），不要编。
6. `run_case.py` 跑不通就回退到分步脚本：`chain.py` → 手写引言 → `check_intro.py`，
   再把产物放到 `/app/output`（不可写时 `/app/outputs`）。

## 为什么需要"链路"而不是三个工具

单独用有三个工具也能走完，但会漏掉最关键的一环：**上游的产物没有被下游约束住**。

- 笔记里写了 `87.4%`，写引言时模型凭印象写成 `92%` —— 没人发现。
- 笔记里有 6 条参考文献，引言里出现 `[9]` —— 没人发现。
- 前一段说"已有方法不足"却没引一篇文献 —— 没人发现。

这条链路的做法是：**每一步的产出都是下一步的受限输入**。

```
paper-notes 产出 note.md（固定 12 小节 + 每行 [§章节, p.N] 锚点）
        │
        ├─ chain.py brief ──▶ 写作素材：只给「笔记里有的结论 + 有效引用编号 + 可用数字白名单」
        │                              │
        │                        模型只在这三者内写作
        │                              ▼
        └───────────────────▶ 引言草稿 ──▶ check_intro.py
                                              │ 结构 / 引用范围 / 引用顺序 / 数字溯源 / 强断言 / 语言
                                              └─ 语言检查直接复用 paper-polish 的规则库
```

所以链路的价值不在"省几次命令"，而在**把自由发挥的空间在生成阶段就压掉**，而不是等写完再挑错。

## 用法

本包自带全部依赖脚本，不需要外部 Skill：

```bash
python scripts/run_case.py                          # 零参数：自动探测输入 → /app/output/result.json
python scripts/run_case.py --input <案例目录> --out <可写目录>
```

分步跑（调试或改稿时用）：

```bash
# 1. 生成写作素材 brief（白名单）
python scripts/chain.py brief <案例>/x.note.md -o out/
python scripts/chain.py brief <案例>/x.note.md -o out/ --bib refs.bib    # 用 Zotero 导出的元数据

# 2. 生成引言草稿（也可由模型按 brief 重写，再进第 3 步）
python scripts/run_case.py --input <案例> --out out/

# 3. 质检：结构 / 引用范围 / 引用顺序 / 数字溯源 / 强断言 / 语言
python scripts/check_intro.py out/intro.md --note <案例>/x.note.md --refs 58
```

`--refs` 可以给条数（`--refs 58`）、`extract.json`，或 Zotero 导出的 `.bib`。
写**自己**论文的引言时，用 `--allow-extra 自己结果.txt` 把自有数字加进白名单，其余不许出现。

## 相关工作是怎么分组的

引言最容易失分的地方不是句子不通，是相关工作写成逐篇摘要。这里的分组只用**可复核的依据**：

1. 从笔记「引用信息」节解析参考文献编号与题名；
2. 按题名里的客观词归成几条路线——几何/规则法（`geometric`、`rule-based`、`XY-cut`）、
   学习式检测与基准数据（`dataset`、`benchmark`、`detector`）、表示学习（`representation`、
   `self-supervised`）、光学字符识别（`OCR`、`Tesseract`），归不进的进「同一任务上的其余工作」；
3. 每条路线给出的「要什么 / 交什么 / 卡在哪」，句子取自笔记对应章节（动机、实验设置、局限性），
   **取不到依据就不写**，只留一句「笔记没记它的做法与结论，此处留白而不代它发言」。

所以分组可以被读者复查：路线名来自题名，评价来自笔记，两者的出处都在 `evidence` 里。

## 接 Zotero（.bib）

笔记里的参考文献来自 PDF 抽取，缺年份、缺会议名是常态。如果你在 Zotero 里维护了干净的
元数据，直接把导出的 `.bib` 交给链路：

```bash
python scripts/bibtex.py refs.bib                    # 体检：条目数、缺字段、重复条目、DOI 重复
python scripts/bibtex.py refs.bib --out refs.md       # 生成编号制文献表
python scripts/chain.py brief x.note.md -o out/ --bib refs.bib
python scripts/check_intro.py x.intro_draft.md --note x.note.md --refs refs.bib
```

给 `--bib` 之后，brief 的文献表换成 .bib 的内容，并多做两件事：

- 每条带 `⌗key`，草稿里写 `[n]`，最终贴进 `.tex` 时改成 `\cite{key}`，编号交给 `.bst` 决定；
- 附一份 BibTeX 原文代码块，可直接复制回 `.bib`。

不依赖 `bibtexparser`：自己解析 `{...}`（可嵌套）、`"..."`、裸数字、`#` 拼接和 `@string` 宏，
作者里的重音（`M{\"u}ller`）归一成 `Muller`，解析失败的条目跳过并计入告警，不抛异常。

## brief 给了什么、禁了什么

给（都是笔记里已有的）：
- 一句话结论、研究问题、动机、方法要点、主要结果——只许转述，不许演绎
- 可引用文献清单（编号即引用序号，已去掉重复编号）
- 允许使用的数字清单（每个都带出处锚点，同一数字只列一次）

禁（写了就判不合格）：
- 清单外的任何数字（含换算后的新数字）
- 清单外的引用编号，或引用顺序不递增
- `first / novel / state-of-the-art` 类断言而同一句没有引用或数字
- 以"随着…的发展"开篇

## check_intro 的六项检查

| 代号 | 检查 | 判定 |
| --- | --- | --- |
| I1 | 结构：问题 / gap（且 gap 段 ≥2 引用）/ 做法 | F |
| I2 | 引用编号必须在参考文献条数内 | F |
| I3 | 首次引用顺序递增 | W |
| I4 | 数字必须能在笔记里找到 | F |
| I5 | 强断言必须有引用或数字支撑 | F |
| I6 | 语言问题（复用 paper-polish 规则） | W |

得分 <80 或存在 F 级问题即退出码 1。

## 输入输出

| 环节 | 输入 | 输出 |
| --- | --- | --- |
| brief | `*.note.md` | `*.intro_brief.md`（素材 + 硬约束 + 自检命令） |
| 写作 | brief（+ 可选自己的结果表） | `*.intro_draft.md`（模型产出） |
| 检查 | 草稿 + note + extract | 终端报告 / `--json`，0–100 分 |

## 自测

```bash
python -m unittest discover -s tests -v     # 28 项断言
```

测试用 `tests/fixtures/upstream/` 里的 note.md / extract.json / intro_draft.md，随包提供，
离线可跑（不需要 pymupdf）。

## 边界

- I1 的结构判定是**词面信号 + 位置**的启发式：真正写得好的引言可能把 gap 融进背景段而不出现 however/yet 这类词，此时会误报。判 F 但允许人工确认后放行。
- I4 只比对数字字面；「约 90%」这类模糊表述不会被拦（也不该被拦，但也就无法溯源）。
- 引言草稿由 `run_case.py` 确定性生成：句子全部取自笔记，因此**行文偏平**，缺作者自己的判断口吻。
  模型可以在 brief 的白名单内重写润色，改完必须再过一次 `check_intro.py`——闸门不认文采，只认「数字有出处、引用有范围」。
- 相关工作的分组依据是题名里的客观词，**不解析论文内容**：题名里看不出路线的文献会落进「其余工作」，
  宁可少分一条，也不按年份或标题猜路线。
- BibTeX 只读元数据（题名/作者/年份/出处/DOI），**不解析 `@preamble` 之外的排版语义**，
  也不生成 `.bbl`；编号与 `.bst` 的实际输出不保证一致。
- `check_intro` 只能校验「引用编号在范围内且按首次出现递增」，**不能校验 [3] 是否真的对应
  那篇文献**——换了 .bib 之后语义是否对得上仍需人核。
