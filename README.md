# lit-chain · 读笔记 → 写引言 → 润色

> 玻尔高校挑战赛 · 郑大分站赛（第一期）｜ 与 `paper-notes`（赛题 03）、`paper-polish`（赛题 06）配套的链路作品
> 三个技能串起来用，价值不在省命令，而在于**上游的结构化产物成了下游的硬约束**。

---

## 一、它解决什么问题

单看每个环节都成立，串起来却漏掉同一个东西：**上游结论没有被下游约束**。

| 典型事故 | 单用工具能否发现 | 本链路 |
| --- | --- | --- |
| 笔记写 `87.4%`，引言写成 `92%` | 不能 | I4 拦下 |
| 参考文献只有 6 条，引言出现 `[9]` | 不能 | I2 拦下 |
| 说「已有方法不足」但一篇都不引 | 不能 | I1 拦下（gap 段需 ≥2 引用） |
| 写 `novel` / `state-of-the-art` 却没依据 | 不能 | I5 拦下 |
| 引言全篇套话、长句 | 需要另跑一次润色 | I6 直接复用 `paper-polish` 规则库 |

关键在于**时机**：brief 在模型动笔前就把「可用的结论、可用的引用、可用的数字」收窄成白名单，
所以编造概率在生成阶段就被压掉，而不是等写完再挑错。

## 二、链路是怎么接的（复用点）

```
paper-notes/note.md          固定 12 小节 + 每行 [§章节, p.N]
        │                     ↑ 正因为字段固定，下游才能机器读
        ├─ chain.py brief ──▶ intro_brief.md（结论/引用/数字白名单 + 硬约束）
        │                            │
        │                      模型写作（只许在白名单内）
        │                            ▼
        └────────────────────▶ intro_draft.md ──▶ check_intro.py
                                                    └─ import paper-polish/analyze
                                                       （同一套语言规则，不重复实现）
```

三处具体复用：

1. **数字白名单来自笔记的锚点**：`chain.py` 只从「一句话结论 / 主要结果 / 实验设置 / 结论与贡献」里取数字，并保留其 `[§…, p.N]` 出处。paper-notes 里那套锚点设计，在这一步产生复利。
2. **引用编号来自参考文献列表**：编号即 `extract.json` 里的顺序，顺手去掉笔记条目自带的 `[n]` 前缀（不然会出现 `[1] [1]`）。
3. **语言检查直接 import**：`check_intro.py` 里 `import analyze` 复用润色技能的 40 条规则，两套标准不会漂。

## 三、实测（可复现）

**正例**：按 brief 写的 223 词英文引言（`paper-notes/out_demo/sample_paper.intro_draft.md`）

```
$ python scripts/check_intro.py ../paper-notes/out_demo/sample_paper.intro_draft.md \
      --note ../paper-notes/out_demo/sample_paper.note.md \
      --refs ../paper-notes/out_demo/sample_paper.extract.json
✓ 得分 100.0/100
  结构：问题 ✓ ｜ gap ✓（引用 3）｜ 做法 ✓
  引用 3 篇 / 可用 6 篇 ｜ 词数 223 ｜ 可溯源数字池 26 个
```

**反例**：一段典型的"AI 味"引言（套话开篇 + novel + 92.3% + 5000 篇 + [9]）

```
✗ 得分 30.5/100
  [F] I1 缺「具体问题」信号
  [F] I1 缺「已有工作的不足(gap)」段：引言没有对照已有方法
  [F] I2 引用了不存在的编号 [9]（参考文献共 6 条）
  [F] I4 2 个数字不在笔记里（疑似新造）：['92.3%', '5000']
  [F] I5 1 处强断言缺引用或数字支撑
  [W] I6 语言问题 7 处（密度 9.21/100 词）
```

一条命令里同时暴露了编造引用、编造数字、无据断言、结构缺失、语言问题五类缺陷——
这正是"链路"相对于"分别跑三个工具"的差异。

## 四、输入输出

| 环节 | 输入 | 输出 |
| --- | --- | --- |
| brief | `*.note.md`（paper-notes 产物） | `*.intro_brief.md`：可转述结论 + 引用清单 + 数字白名单 + 6 条硬约束 |
| 写作 | brief（可选：自己的结果表） | `*.intro_draft.md`（模型产出，180–260 词） |
| 检查 | 草稿 + note + extract（或直接给条数） | 报告 + 0–100 分，`--json` 可进 CI |

写自己论文的引言时：`--allow-extra 自己结果.txt`，把自有数字加入白名单，其余照旧不许出现。

## 五、如何验证

```bash
cd skills/lit-chain

# 生成素材
python scripts/chain.py brief ../paper-notes/out_demo/sample_paper.note.md -o ../paper-notes/out_demo

# 正例（应 100 分）
python scripts/check_intro.py ../paper-notes/out_demo/sample_paper.intro_draft.md \
      --note ../paper-notes/out_demo/sample_paper.note.md \
      --refs ../paper-notes/out_demo/sample_paper.extract.json

# 回归
python -m unittest discover -s tests -v      # 20 项断言
```

无第三方依赖（标准库）；语言检查依赖同仓库的 `paper-polish/scripts/analyze.py`，
缺失时会降级跳过 I6 而不是报错。

## 六、局限

- I1 的结构判定是词面信号启发式。写得好的引言可能把 gap 融进背景段而不出现 however/yet，此时会误判为缺 gap；判 F 但允许人工复核后放行。
- I4 只做数字字面比对，「约九成」这类模糊表述无法溯源（也不会被拦）。
- 不解析 BibTeX；引用编号以参考文献列表顺序为准，作者-年份制只影响 brief 的展示方式。
- 本技能不生成正文，只负责收窄素材与卡住结果。写作质量仍取决于模型与作者。

## 七、目录

```
lit-chain/
├── SKILL.md                 使用说明（链路、白名单、六项检查）
├── README.md                本文件：组合价值说明
├── scripts/
│   ├── chain.py             笔记 → 写作素材（约 180 行）
│   └── check_intro.py       引言六项质检（约 210 行）
└── tests/
    └── test_chain.py        20 项断言（含正反例、中文、BibTeX）
```

## 平台评测入口（/input → /app/output）

```bash
python scripts/run_case.py            # 自动探测输入；输出默认 /app/output，不可写时降级
python scripts/run_case.py --input <目录> --out <目录>
```

链路：`PDF → 笔记（extract.py + compose.py，缺 pymupdf 退到 pypdf）→ chain.py 白名单 → 四段式引言 → check_intro.py 自检`，
产物为 `result.json`（含 `intro_markdown` / `evidence` / `self_check` / `uncertainty`）与 `intro.md`。

依赖说明：`scripts/analyze.py` 与 `scripts/extract.py` 为本包自带副本（与 paper-polish / paper-notes 同源），
因此**单 Skill 单独提交也能跑**，不依赖同级目录。已用隔离目录实测：24/24 测试通过、入口脚本可用。

测试：`python -m unittest discover -s tests`（24 项）。
