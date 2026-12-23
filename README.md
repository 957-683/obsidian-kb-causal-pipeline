# Obsidian 跨科知识库因果链流水线

> 用**块级锚点**、**可验证的逐字引文**、**折叠 Callout** 和**异源多模型互审**，把 Obsidian 里的跨领域笔记连接成可追溯、可复核、可拒绝的因果链卡片。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.9%2B-blue.svg)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

---

## 1. 项目解决的痛点

把大语言模型接进个人知识库后，最常见的问题不是“写不出来”，而是：

1. **引文漂移**：模型把原文改写成近义句，读者以为这是原书结论。
2. **锚点失效**：双链只链到笔记，链不到具体段落；原文一改，卡片全部失去依据。
3. **因果越界**：把“相关”“同向变化”“共同出现”写成“导致”“促进”“抑制”。
4. **废话膨胀**：每张卡片都有“相互影响”“具有重要意义”，却没有可检验的机制。
5. **审校同源**：生成和复核使用同一个模型、同一段上下文，错误被同一种偏差重复确认。
6. **落盘风险**：自动脚本直接改笔记，没有 dry-run、diff、原子替换和写后复验。

本项目的策略很朴素：**让“说得漂亮”变得不重要，让“引得出原文、对得上锚点”成为硬门槛。** 证据不足时，流水线允许并鼓励输出空结果。

---

## 2. 核心机制

```text
源笔记段落（^kb-...）
        │
        ├── 逐字引文 ──────► 卡片 Callout ──────► 确定性校验器
        │                                           │
        └── 块级锚点 ──────► 唯一双链目标 ──────────┤
                                                    │
        异源模型 A / B / C 独立复核 ──► 硬失败一票否决 ──► 安全落盘
```

### 2.1 块级锚点：引用到段落，而不是引用到文件

源笔记在需要被引用的段落末尾写 Obsidian 块 ID：

```markdown
示例机制在条件 A 下会提高指标 X，这一整句是虚构演示原文。 ^kb-demo-1
```

卡片通过 `[[sample_source#^kb-demo-1|原书]]` 精确落到这一段。校验器会检查：

- 目标笔记在库内是否**唯一**；
- `^kb-...` 是否真的存在于该笔记；
- 卡片引文是否能在该锚点所在段落中逐字找到。

### 2.2 100% 逐字摘抄：只允许省略，不允许改写

卡片引文默认必须与源段落完全一致。省略内容只能用 `…` 标记，且每个剩余片段仍需逐字匹配。

不允许：

- 近义替换、语序调整、标点“修正”；
- 把表格、图注或另一段的内容拼进同一句；
- 用模型记忆补全原文；
- 把摘要、检索片段或二手转述当作原文。

### 2.3 折叠 Callout：把证据放在正文旁边，而不是塞满正文

卡片使用可折叠的 Obsidian Callout：

```markdown
> [!abstract]- 🔗 跨科因果链：示例标题
> - **【机制标签】**：“与锚点段落完全一致的引文。”（[[sample_source#^kb-demo-1|原书]]）
```

折叠后不打断阅读；展开后每条引文都能一键回到源段落。

### 2.4 异源多模型互审：生成者没有最终裁决权

- 至少两个**不同模型家族或不同提供方**的审计者，各自在独立上下文中复核；
- 审计者只输出结构化问题清单，不直接改文件；
- 逐字引文、锚点存在性、目标唯一性属于**硬约束**，任何硬失败一票否决，不服从多数票；
- 只有通过确定性脚本与审计汇总后，才进入 dry-run、diff、原子替换和写后复验。

操作规范见 [`prompts/03_heterogeneous_audit.md`](prompts/03_heterogeneous_audit.md)。

---

## 3. 仓库结构

```text
.
├── scripts/
│   ├── build_cross_links.py          # 跨领域双链生成（默认 dry-run 友好）
│   ├── verify_causal_cards.py        # 锚点 + 逐字引文只读校验
│   ├── scan_latex_bugs.py            # LaTeX/Markdown 渲染故障只读扫描
│   ├── scan_ocr_bugs.py              # OCR 错字/乱码只读体检
│   └── export_causal_cards_review.py # 导出卡片复核清单
├── prompts/
│   ├── 01_anti_fluff_card_spec.md    # 反废话四条铁律与零幻觉防线
│   ├── 02_draft_generation_prompt.md # 单路只读 JSON 草稿模板
│   └── 03_heterogeneous_audit.md     # 异源终审与安全落盘工作流
├── examples/
│   ├── sample_source.md              # 完全虚构的锚点源笔记
│   └── sample_target.md              # 完全虚构的折叠卡片目标笔记
├── config.example.yaml
├── requirements.txt
├── .gitignore
├── LICENSE
└── README.md
```

所有脚本只依赖 Python 标准库，不读取网络，不读取任何凭据。

---

## 4. 三步快速上手（基于 examples 可直接复现）

要求：Python 3.9 或更高版本。Windows 如果默认 `python` 版本过旧，把命令中的 `python` 换成 `py -3.12`。

### 第 1 步：验证卡片锚点与逐字引文

```bash
python scripts/verify_causal_cards.py --vault examples --folder examples
```

预期结果：

```text
卡片总数: 1
引文行总数: 2
错误数: 0
结论: 通过（0 错链 / 0 引文偏差）
```

### 第 2 步：扫描 LaTeX / Markdown 渲染故障

```bash
python scripts/scan_latex_bugs.py --vault examples --report build/latex_report.md
```

预期结果：

```text
扫描完成（严格只读）：共 2 篇笔记，命中 0 处问题
Findings: 0
```

`build/` 已被 `.gitignore` 忽略。

### 第 3 步：预演跨领域双链生成（不写文件）

```bash
python scripts/build_cross_links.py --vault examples --dry-run --preview sample
```

预期结果：

```text
本次运行：DRY-RUN（不写入）
本次将改写：0 篇；内容不变：2 篇
```

`examples/` 是单目录演示，因此不会有跨领域命中；这一步验证的是“只读预演、零写入”的安全路径。真实资料库按领域分目录后，脚本才会生成跨领域链接。

### 可选：运行 OCR 体检与卡片导出

```bash
python scripts/scan_ocr_bugs.py --root examples --output build/ocr_report.md
python scripts/export_causal_cards_review.py --folder examples --output build/cards_review.md
```

---

## 5. 在真实资料库中使用

推荐的一级目录结构：

```text
my-vault/
├── 领域甲/
│   ├── 主题一.md
│   └── 主题二.md
├── 领域乙/
│   └── 主题三.md
└── 领域丙/
    └── 主题四.md
```

自动发现一级目录并预演：

```bash
python scripts/build_cross_links.py --vault ./my-vault --dry-run --preview "关键词"
```

确认输出后再正式写入：

```bash
python scripts/build_cross_links.py --vault ./my-vault
```

也可以显式指定领域，或使用配置文件：

```bash
python scripts/build_cross_links.py \
  --vault ./my-vault \
  --subjects "领域甲=./领域甲,领域乙=./领域乙"

cp config.example.yaml config.yaml
python scripts/build_cross_links.py --config config.yaml --dry-run
```

`config.yaml` 已被忽略，适合放本地路径与泛词表；`config.example.yaml` 只使用逗号分隔字符串，因此项目保持零第三方依赖。

### 脚本参数速查

| 脚本 | 关键参数 | 写入行为 |
| --- | --- | --- |
| `build_cross_links.py` | `--vault --subjects --dry-run --preview --config` | 只更新 `CROSS_LINK` 标记块 |
| `verify_causal_cards.py` | `--vault --folder --card-prefix --anchor-prefix` | 严格只读 |
| `scan_latex_bugs.py` | `--vault --report --fail-on-findings` | 只写报告 |
| `scan_ocr_bugs.py` | `--root --subjects --output` | 只写报告 |
| `export_causal_cards_review.py` | `--folder --output --title` | 只写复核清单 |

---

## 6. 数据安全与防误提交

仓库自带的 `.gitignore` 会阻止以下内容进入版本库：

- PDF、ZIP、Office 文件、图片等二进制资料；
- `.env`、`config.yaml`、私钥与本地配置；
- 自动生成的报告、人工复核清单与临时草稿；
- `temp_*/`、虚拟环境、Python 缓存与编辑器目录。

设计约束：

1. 脚本不发起网络请求，不读取凭据，不包含任何提供方密钥。
2. 示例笔记完全虚构，不对应任何真实出版物、患者或机构。
3. 双链生成只改标记块，且建议先 `--dry-run`。
4. 校验器与扫描器不会修改被扫描的 Markdown。
5. 发布前应检查工作树中只有源码、规范与虚构示例，并确认仓库体积保持轻量。

---

## 7. 适用边界

- 本项目是**知识组织与证据校验工具**，不是诊断、治疗或处方系统。
- “零幻觉”在本项目中是一个可操作的工程目标：**没有原文依据就不生成卡片；硬校验不通过就不落盘**。它不承诺模型输出在语义上永远正确。
- OCR 扫描器是规则型体检，A 类是可机械确认的字符问题，B 类必须人工或对照原始版面确认。
- 多模型互审降低同源偏差，但不能替代领域专家的最终判断。
- 使用者必须自行确认资料来源的授权范围，不要把受版权保护的正文、扫描件或数据库导出内容提交到公开仓库。

---

## 8. Roadmap

- [ ] **批注版 PDF 多模态解析**：联合版面、正文、页边批注、手写标记与图注，建立“页码 + 坐标 + 文本”三重证据；卡片可回跳到 PDF 具体区域。
- [ ] **Agent Skill 封装**：把锚点生成、草稿、异源复核、校验与安全落盘封装为可复用 Skill，一条命令完成端到端流程。
- [ ] **锚点自动修复**：源段落移动或重写后，基于上下文指纹提出候选锚点，而不是静默断链。
- [ ] **增量索引**：只重建发生变化的笔记及其反向链接，支持大型资料库。
- [ ] **CI 模板**：在提交前自动运行卡片校验、渲染扫描和敏感内容检查。
- [ ] **多语言与多领域模板**：将提示词与泛词表外置，支持非医学领域的跨学科知识库。
- [ ] **证据冲突图**：同一机制出现相反证据时，显式标注冲突，而不是强行合成单一结论。

---

## 9. 版权、隐私与免责声明

- **代码许可**：本项目采用 [MIT License](LICENSE)。你可以使用、修改、分发，但需保留版权与许可声明。
- **示例内容**：`examples/` 下全部文本均为虚构，仅用于演示锚点、引文和折叠卡片结构；不构成医学建议，也不对应任何真实出版物或真实病例。
- **无随附资料**：本仓库不包含 PDF、扫描件、出版社正文、图片、患者信息、个人联系方式或任何访问凭据。
- **用户责任**：使用者应确保输入资料的来源合法、授权充分，并自行承担将工具用于具体知识库、教学、科研或生产环境的风险。
- **无担保**：软件按“现状”提供，不附带任何明示或默示担保。作者与贡献者不对使用本软件造成的直接或间接损失承担责任。
- **非医疗用途**：本项目不提供诊断、治疗、用药或预后建议；任何临床决策必须由具备资质的专业人员结合完整资料作出。


