# Obsidian 跨科知识库因果链流水线

> v0.3：在 v0.2 的**块级锚点**、**可验证的逐字引文**、**折叠 Callout** 和**异源多模型互审**之上，新增纯标准库 Layer 2 批注兼容层 `scripts/kb_markup.py` 与 Obsidian 批注样式 `obsidian/kb-annotations.css`。关键词双链只表示“可能相关”，不代表严格因果关系。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.9%2B-blue.svg)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

## Use as an AI Agent Skill / 作为 AI Agent Skill 使用

[`SKILL.md`](SKILL.md) is a standard Agent Skill entry point for Claude Code, Cursor, Codex, and the `skills` CLI. It packages the repository's dry-run-first workflow for zero-hallucination causal-card verification, cross-subject candidate links, the Layer 2 markup compatibility layer, and the Obsidian sidebar annotation CSS. / 本仓库提供标准 [`SKILL.md`](SKILL.md) 入口，兼容 Claude Code、Cursor、Codex 与 `skills` CLI，封装了零幻觉因果卡校验、跨科候选双链、Layer 2 批注兼容层与 Obsidian 侧边栏批注 CSS 的“先预演、后写入”工作流。

**One-line install with the skills CLI / 使用 skills CLI 一键安装**

```bash
npx skills add 957-683/obsidian-kb-causal-pipeline
```

**Manual install / 手动安装**

Clone or copy this repository into your agent client's `skills/obsidian-kb-causal-pipeline/` directory; the client will discover `SKILL.md` automatically. The required layout is `skills/obsidian-kb-causal-pipeline/SKILL.md`; use the personal or project-level `skills/` root supported by your client. / 将本仓库克隆或复制到所用 Claude Code / Cursor / Codex 客户端的 `skills/obsidian-kb-causal-pipeline/` 目录即可自动识别 `SKILL.md`；只要最终布局为 `skills/obsidian-kb-causal-pipeline/SKILL.md`，具体使用个人级还是项目级 `skills/` 根目录由客户端决定。

---

## v0.3 更新：批注兼容层与 Obsidian 样式

`scripts/kb_markup.py` 是纯标准库兼容层，只识别并处理两类 Layer 2 生成标记：

- 原位高亮：`<mark class="kb-hl kb-hl-red">...</mark>`（同样支持 `gray` / `cyan`）；
- 生成 callout：标题带 `gen-` id 的引用块，例如 `> [!kb-note|gen-abc aside-r] ...`。

`strip_generated(rendered) == original` 对 LF、CRLF 和 UTF-8 BOM 逐字节成立，因此 **100% 逐字引文校验与跨科双链保持不变**：`verify_causal_cards.py` 只在引文校验前剥离 `kb-hl` 标签，`build_cross_links.py` 只在匹配分析时忽略生成内容，写回原文不变。新增的 `tests/test_kb_markup.py` 与既有测试合计 **29 项**。

### 在 Obsidian 中启用 `obsidian/kb-annotations.css`

1. 将仓库中的 `obsidian/kb-annotations.css` 复制到你的 vault 的 `.obsidian/snippets/` 目录。
2. 在 Obsidian 打开 Settings → Appearance → CSS snippets，点击刷新按钮并启用 `kb-annotations`。
3. 阅读视图下即可看到红/灰/青三色低饱和高亮；宽屏（≥1100px）时，`aside-r` 批注会浮动到右侧边栏，窄屏、移动端与打印则自动回退为文内 callout。
4. 该样式是可选的：未启用时笔记仍可正常阅读，生成标记不会隐藏任何正文。

---

## 1. 项目解决的痛点

1. **引文漂移**：模型改写原文，读者却以为看到的是逐字证据。
2. **锚点失效**：双链只到笔记，不能落到具体段落或列表。
3. **省略改变含义**：引文乱序拼接，或省掉“不”“仅”“除非”等限定。
4. **因果越界**：把关键词共现、相关性或同向变化写成确定因果。
5. **同名与回收站干扰**：同名笔记无法消歧，旧回收站文件造成误报。
6. **落盘风险**：自动脚本未经预演、备份和写后复验就覆盖笔记。

本项目的策略是：**没有合格证据就输出空结果；文字校验不通过就不放行；医学语义仍由人工或异源模型复核。**

---

## 2. 核心机制

```text
引文来源笔记（^kb-...）
        │
        ├── 逐字、按顺序引文 ──► 卡片存放笔记中的 Callout ──► 确定性校验器
        │                                                        │
        └── 块级锚点 ──► 唯一文件或 vault 相对路径 ───────────────┘

JSON 草稿 ──► dry-run + diff ──► .bak + 原子替换 ──► 写后复验
异源模型独立复核 ──► 硬失败一票否决 ──► 人工确认
```

### 2.1 两类笔记与块级锚点

- **引文来源笔记**：提供逐字引文及 `^kb-` 锚点，对应 JSON 的 `bullets[].source_note`。
- **卡片存放笔记**：接收折叠卡片，对应顶层 `card_note`。

同名文件必须用 vault 相对路径消歧，例如 `[[领域甲/总论#^kb-demo-1|原书]]`。校验器会跳过 `.trash`、`.obsidian`、`.git`、隐藏目录、`build/` 和 `temp_*/`。

锚点可位于多行段落末尾，也可放在连续无序/有序列表后的独立一行：

```markdown
第一行是原创教学文本，
第二行仍在同一段落。 ^kb-demo-paragraph

- 第一项原创教学文本
- 第二项原创教学文本
^kb-demo-list
```

科学计数法 `10^9/L` 不会被误认为块锚点。

### 2.2 逐字、有序省略与否定限定 WARNING

- 引文必须逐字存在；`…` 和 `……` 只表示省略，保留片段必须严格按原顺序出现。
- 省略区间含 `不、未、无、非、禁、忌、慎、除非、仅、并非、尚无、没有证据、禁忌、不宜、不可` 时，输出 **WARNING（疑似省略否定/限定词，需人工复核）**，并列出完整原句与卡片引文。
- WARNING 不等于文字校验错误，但会单独计数，不能被当作语义放行。
- 文字通过只表示“0 错链 / 0 引文偏差”，不证明医学语义、剂量、标题或因果措辞正确。

### 2.3 标准折叠 Callout 与非原文辅助行

```markdown
> [!abstract]- 🔗 跨科因果链：原创教学标题
> - **【机制标签】**：“与锚点内容块逐字一致的引文。”（[[01_生理/心泵功能与肺循环#^kb-demo-heart|原书]]）
> - **【个人备注】**：明确标注的辅助说明，不作为证据。
> - **【非原文说明】**：明确标注的关系或机制草稿，不参与逐字匹配。
```

只有上述两种精确前缀的辅助行会被放行；其他无法解析的卡片行仍会报错。

### 2.4 关键词双链只是候选关联

`build_cross_links.py` 生成的区块标题固定为 **“可能相关（仅按关键词匹配）”**。它不会被当作严格因果链证据。正文与词典使用 NFKC 和大小写归一化，因此 `COPD`、`DIC` 等缩写可以命中；默认歧义缩写 `MS,RA,PE,CT,AS` 只提示并跳过。

### 2.5 异源互审没有多数票豁免

- 至少两个不同模型家族或不同提供方，在独立上下文中复核。
- 逐字引文、锚点、来源唯一性、Schema 与写入范围是硬约束，任何硬失败都不能被多数票覆盖。
- 规范见 [`prompts/01_anti_fluff_card_spec.md`](prompts/01_anti_fluff_card_spec.md)、[`prompts/02_draft_generation_prompt.md`](prompts/02_draft_generation_prompt.md) 和 [`prompts/03_heterogeneous_audit.md`](prompts/03_heterogeneous_audit.md)。

---

## 3. 仓库结构

```text
.
├── SKILL.md                          # AI Agent Skill 入口（Claude Code / Cursor / Codex）
├── scripts/
│   ├── build_cross_links.py          # 关键词候选双链；默认 dry-run
│   ├── verify_causal_cards.py        # 锚点、顺序、逐字引文与省略 WARNING
│   ├── kb_markup.py                  # Layer 2 生成标记兼容层（kb-hl / gen- callout）
│   ├── apply_cards.py                # JSON 渲染、锚点追加、备份与原子落盘
│   ├── scan_latex_bugs.py            # LaTeX/Markdown 渲染故障只读扫描
│   ├── scan_ocr_bugs.py              # OCR 规则扫描与人工数值核对清单
│   └── export_causal_cards_review.py # 导出卡片复核清单
├── prompts/                          # 统一术语、Schema 与异源审计规范
├── examples/
│   ├── 01_生理/心泵功能与肺循环.md
│   ├── 02_病理/肺淤血与水肿机制.md
│   ├── 03_内科/左心功能不全表现.md
│   └── draft.example.json            # 可直接预演的原创 JSON 草稿
├── obsidian/
│   └── kb-annotations.css            # 三色高亮与宽屏右侧边栏批注样式
├── tests/
│   ├── test_pipeline.py
│   └── test_kb_markup.py
├── config.example.yaml
├── requirements.txt
├── .gitignore
├── LICENSE
└── README.md
```

所有脚本只使用 Python 3.9+ 标准库，不访问网络，不读取凭据。三篇示例笔记与 JSON 草稿均为完全原创的教学演示，不对应真实病例、机构或出版物。

---

## 4. 快速上手（examples 可直接复现）

要求 Python 3.9 或更高版本。Windows 若默认 `python` 版本过旧，按本机安装情况把下列命令中的 `python` 换成 `py -3.12`。

### 第 1 步：校验锚点、引文与省略 WARNING

```bash
python scripts/verify_causal_cards.py --vault examples --folder examples
```

预期关键输出：

```text
卡片总数: 1
引文行总数: 2
WARNING 总数: 0
错误数: 0
文字核对通过（0 错链 / 0 引文偏差；医学语义、否定限定与卡片标题仍需人工/异源模型复核）
```

### 第 2 步：预演跨目录候选双链（默认不写文件）

```bash
python scripts/build_cross_links.py --vault examples --preview "左心功能不全表现"
```

不带 `--apply` 就是 dry-run；保留 `--dry-run` 参数用于显式阅读和向下兼容。预期关键输出：

```text
扫描笔记：3 篇（有 YAML 3，无 YAML 0）
本次运行：DRY-RUN（不写入）
本次将改写：3 篇；内容不变：0 篇；无跨科命中：0 篇
全库含跨科关联块：3 篇；生成跨科链接：6 条
> [!tip]- 可能相关（仅按关键词匹配）
```

“将改写 3 篇”只是预演计数，不会改动示例。

### 第 3 步：预演 JSON 草稿渲染与 diff

```bash
python scripts/apply_cards.py --vault examples --draft examples/draft.example.json
```

预期看到插入位置、统一 diff，以及：

```text
模式：DRY-RUN（不写入）
预演完成：未修改文件、未创建备份。
```

### 第 4 步：运行只读扫描与复核清单导出

```bash
python scripts/scan_latex_bugs.py --vault examples --report build/latex_report.md --fail-on-findings
python scripts/scan_ocr_bugs.py --root examples --output build/ocr_report.md
python scripts/export_causal_cards_review.py --folder examples --output build/cards_review.md
```

LaTeX 预期为 **3 篇、0 命中**；OCR 示例预期为 **0 findings**。扫描报告会醒目标注：

> 本扫描仅覆盖规则型字符/格式异常；未检出不代表剂量、单位或医学数值正确

`build/` 已被 `.gitignore` 忽略。

### 第 5 步：运行全部自动化回归

```bash
python -m unittest discover -s tests -v
```

当前回归共 **29 项**，覆盖省略否定词、乱序、科学计数法、多行/列表锚点、同名路径、回收站、大小写与歧义缩写、禁止词对、落盘闭环、OCR 新规则、三目录示例，以及 v0.3 兼容层的 LF/CRLF/BOM 逐字节回环与双链忽略生成内容。

---

## 5. 在真实资料库中使用

### 5.1 候选双链：先预演，后显式写入

```bash
python scripts/build_cross_links.py --vault ./my-vault --preview "关键词"
python scripts/build_cross_links.py --vault ./my-vault --apply
```

只有第二条命令会写入，且只更新 `CROSS_LINK_START/END` 标记块。可复制 `config.example.yaml` 为本地 `config.yaml` 后使用：

```bash
python scripts/build_cross_links.py --config config.yaml
```

配置项均为零依赖的逗号分隔字符串：

| 配置 | 作用 |
| --- | --- |
| `noise_terms` | 追加泛词屏蔽表 |
| `keep_terms` | 从内置泛词表中恢复指定词，优先于同名 `noise_terms` |
| `ambiguous_acronyms` | 歧义缩写只提示“发现歧义缩写，跳过自动连接”，不写双链 |
| `blocked_pairs` | 有方向的 `来源>目标` 禁止词对，支持全角 `＞` |

示例：`blocked_pairs: "门静脉高血压症>高血压"` 可防止长词包含短词造成误连，不表示反向也被禁止。

### 5.2 JSON 草稿安全落盘

v0.2 Schema 的字段严格限定为：

- 顶层：`card_note`、`cards`、`abstain_reason`；
- `cards[]`：`title`、`relation`、`mechanism`、`bullets`、`warnings`；
- `bullets[]`：`source_note`、`label`、`quote`、`anchor`。

`card_note` 和 `source_note` 可使用全库唯一文件名或不带 `.md` 的 vault 相对路径；同名时必须使用路径。关系枚举只有 `explicit_causal`、`explicit_association`、`mechanism_hypothesis`、`insufficient_evidence`，最后一种是终止分类，不得进入最终卡片。

```bash
python scripts/apply_cards.py --vault ./my-vault --draft ./build/draft.json
python scripts/apply_cards.py --vault ./my-vault --draft ./build/draft.json --apply
```

`--apply` 会依次执行：创建不覆盖旧备份的 `.bak`、同目录临时文件写入、`os.replace` 原子替换、调用 `verify_causal_cards.py` 写后复验。复验失败会返回非零状态并明确提示使用哪个 `.bak` 回滚；脚本不会静默删除失败现场。

### 5.3 给指定行追加唯一锚点

把示例中的行号替换为实际检查过的 1 起始行号：

```bash
python scripts/apply_cards.py --vault ./my-vault --add-anchor --note "领域甲/主题一" --line 12
python scripts/apply_cards.py --vault ./my-vault --add-anchor --note "领域甲/主题一" --line 12 --anchor-id kb-custom-1 --apply
```

省略 `--anchor-id` 时会确定性地生成全库唯一的 `kb-...`。YAML、围栏代码、Callout 行和已有行尾块 ID 会被拒绝；默认仍只预演。

### 5.4 参数速查

| 脚本 | 关键参数 | 写入行为 |
| --- | --- | --- |
| `build_cross_links.py` | `--vault --subjects --dry-run --apply --preview --config` | 默认不写；`--apply` 只更新标记块 |
| `verify_causal_cards.py` | `--vault --folder --card-prefix --anchor-prefix` | 严格只读 |
| `apply_cards.py` | `--vault --draft --dry-run --apply --add-anchor --note --line` | 默认不写；`--apply` 备份、原子替换并复验 |
| `scan_latex_bugs.py` | `--vault --report --fail-on-findings` | 只写报告 |
| `scan_ocr_bugs.py` | `--root --subjects --output` | 只写报告 |
| `export_causal_cards_review.py` | `--folder --output --title` | 只写复核清单 |

---

## 6. 数据安全与防误提交

> **严禁将含真实患者信息或未脱敏病历的笔记发送给任何在线 AI 模型。**

仓库 `.gitignore` 覆盖：

- PDF、ZIP、Office 文件、图片、音视频等资料；
- `.env`、`config.yaml`、私钥、`.obsidian/`、`.trash/` 与本地配置；
- 自动生成的报告、复核清单、`.bak`、临时文件与 `build/`；
- `temp_*/`、虚拟环境、Python 缓存和编辑器目录。

使用边界：

1. 脚本不发起网络请求，不读取凭据，不包含任何提供方密钥。
2. 示例完全原创，不含真实患者、真实病例、个人联系方式或真实出版物正文。
3. 双链与 JSON 落盘默认 dry-run；真实写入必须显式 `--apply`。
4. 校验器和扫描器不会修改被扫描的 Markdown。
5. 发布前检查暂存内容，确认只有源码、规范、测试和原创示例。

---

## 7. 适用边界

- 本项目是知识组织与文字证据校验工具，不是诊断、治疗或处方系统。
- “可能相关（仅按关键词匹配）”不能作为因果证据，必须回到引文来源笔记复核。
- OCR 扫描仅覆盖规则型字符/格式异常；未检出不代表剂量、单位或医学数值正确。报告中的“人工数值核对清单”仍需逐项人工确认。
- `10°/L`、`0.5rng`、倒挂参考范围等规则只给出候选，不自动猜测或替换正确数值。
- 多模型互审降低同源偏差，但不能替代领域专家判断。
- 使用者必须自行确认资料授权，不要把受版权保护的正文、扫描件或数据库导出内容提交到公开仓库。

---

## 8. Roadmap

- [ ] **批注版 PDF 多模态解析**：建立页码、坐标与文本证据映射。
- [ ] **锚点变更候选**：源内容移动或重写后提出人工可审的修复候选。
- [ ] **增量索引**：只重建变化的笔记及反向链接。
- [ ] **CI 模板**：在提交前运行卡片校验、渲染扫描和敏感内容检查。
- [ ] **证据冲突图**：显式标注相反证据，避免强行合成单一结论。

---

## 9. 版权、隐私与免责声明

- **代码许可**：本项目采用 [MIT License](LICENSE)。
- **原创示例**：`examples/` 的文本仅用于演示锚点、引文、卡片和 dry-run，不构成医学建议。
- **无随附资料**：仓库不包含扫描件、出版社正文、患者信息、个人联系方式或访问凭据。
- **用户责任**：使用者应确保输入资料来源合法、授权充分，并自行完成隐私脱敏和专业复核。
- **无担保**：软件按“现状”提供，不附带任何明示或默示担保。
- **非医疗用途**：任何临床决策必须由具备资质的专业人员结合完整资料作出。
