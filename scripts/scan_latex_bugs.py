#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
Obsidian 知识库 LaTeX / Markdown 渲染故障只读扫描脚本
- 严格只读（绝不修改任何 .md 文件），可安全并发执行。
- 重点捕获 OCR/转换流程常见的 4 类渲染故障：
  1. bracket_cross_math      : 公式内部吞掉未配对的 [ 或 ]（导致 Obsidian 变紫 + 吐原始 LaTeX）
  2. swallowed_period_sub    : 公式末尾吞掉中文句号“。”误识别为下标（如 )_c$、_{\circ}$、_{。}$）
  3. cjk_punct_in_math       : 公式内部混入中文标点（。；、：？！（）等）
  4. unclosed_inline_dollar  : 单行内联 $ 数量为奇数（未闭合公式）

用法示例：
  python scripts/scan_latex_bugs.py --vault examples --report /tmp/latex_report.md
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Tuple

DEFAULT_VAULT = Path(".")
DEFAULT_REPORT = Path("latex_report.md")

SKIP_DIRS = {".obsidian", ".trash", ".git", "_cv_work", "__pycache__"}

# 匹配单行内的内联公式 $...$（排除 $$ 和转义 \$）
INLINE_MATH_RE = re.compile(r"(?<!\\)(?<!\$)\$(?!\$)(.+?)(?<!\\)(?<!\$)\$(?!\$)")

# 匹配公式末尾吞掉句号变下标：例如 )_c、\right)_c、_{\circ}、_{。}、_o，
# 兼容下标花括号/ \mathrm 内带空格、以及 _{\mathrm{c}} 等 OCR 形态。
_PERIOD_SUB_INNER = r"(?:c|o|\\circ|。|\\text\s*\{\s*。\s*\})"
SWALLOWED_PERIOD_RE = re.compile(
    r"(?:\)|\\right\)|[A-Za-z\u0370-\u03FF\}])\s*_\s*(?:"
    r"\{\s*\\mathrm\s*\{\s*" + _PERIOD_SUB_INNER + r"\s*\}\s*\}"
    r"|\{\s*\\mathrm\s+" + _PERIOD_SUB_INNER + r"\s*\}"
    r"|\{\s*" + _PERIOD_SUB_INNER + r"\s*\}"
    r"|" + _PERIOD_SUB_INNER +
    r")\s*$"
)

# 正常的下标写法：G 蛋白亚型 G_o（G_{\mathrm{o}}），并非吞掉的句号。
LEGIT_PERIOD_SUB_RE = re.compile(
    r"\\mathbf\s*\{\s*G\s*\}\s*_\s*\{\s*\\mathrm\s*\{\s*o\s*\}\s*\}"
)

# 公式内不应出现的中文标点
CJK_PUNCT_RE = re.compile(r"[。；、：？！“”‘’【】《》]")

# 匹配 ^kb- 锚点
KB_ANCHOR_RE = re.compile(r"\^kb-[A-Za-z0-9_-]+")


def configure_stdout() -> None:
    """Avoid UnicodeEncodeError on legacy Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


@dataclass
class Finding:
    rel_path: str
    line_no: int
    rule: str
    snippet: str
    context: str
    kb_anchor: str = ""


def iter_markdown_files(vault_dir: Path, exclude=None) -> Iterable[Path]:
    for path in sorted(vault_dir.rglob("*.md")):
        if exclude is not None:
            try:
                if path.resolve() == exclude.resolve():
                    continue
            except OSError:
                pass
        if any(part in SKIP_DIRS or part.startswith(".") for part in path.relative_to(vault_dir).parts[:-1]):
            continue
        yield path


def strip_inline_code(line: str) -> str:
    """移除行内反引号代码段，避免代码里的 $ 误报。"""
    return re.sub(r"`[^`]*`", "", line)


def count_unescaped_inline_dollars(line: str) -> int:
    """统计单行内未转义且非 $$ 的独立 $ 数量。"""
    cleaned = strip_inline_code(line)
    # 移除块级公式符号 $$
    cleaned = re.sub(r"(?<!\\)\$\$", "", cleaned)
    return len(re.findall(r"(?<!\\)\$", cleaned))


def has_unbalanced_brackets_in_math(math_body: str) -> bool:
    """检查公式内部 [ ] 或 ( ) 是否因吞掉正文括号而失衡。"""
    # 忽略 \left[ \right] 中的前缀，直接统计所有 [ 和 ]
    sq_balance = 0
    for ch in math_body:
        if ch == "[":
            sq_balance += 1
        elif ch == "]":
            sq_balance -= 1
            if sq_balance < 0:
                return True
    if sq_balance != 0:
        return True

    # 检查公式末尾是否拖入孤立中文/英文右括号（例如 \left( ... \right) ）$ ）
    if math_body.rstrip().endswith(("）", "】")):
        return True
    return False


def make_context(line: str, start: int, end: int, radius: int = 35) -> str:
    left = max(0, start - radius)
    right = min(len(line), end + radius)
    prefix = "…" if left > 0 else ""
    suffix = "…" if right < len(line) else ""
    return f"{prefix}{line[left:right].strip()}{suffix}"


def scan_file(md_path: Path, vault_dir: Path) -> List[Finding]:
    findings: List[Finding] = []
    rel_path = str(md_path.relative_to(vault_dir))

    try:
        lines = md_path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        lines = md_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()

    in_frontmatter = False
    in_code_fence = False
    in_display_math = False

    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()

        # 跳过 YAML frontmatter
        if idx == 1 and stripped == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if stripped == "---":
                in_frontmatter = False
            continue

        # 跳过围栏代码块
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            continue

        # 跳过多行 $$ 块级公式
        if stripped == "$$":
            in_display_math = not in_display_math
            continue
        if in_display_math:
            continue

        # 提取当前行是否存在 ^kb- 锚点
        kb_match = KB_ANCHOR_RE.search(raw_line)
        kb_anchor = kb_match.group(0) if kb_match else ""

        # 规则 4：奇数个内联 $（排除行内代码和 $$）
        dollar_cnt = count_unescaped_inline_dollars(raw_line)
        if dollar_cnt % 2 == 1:
            findings.append(
                Finding(
                    rel_path=rel_path,
                    line_no=idx,
                    rule="unclosed_inline_dollar",
                    snippet=f"单行内联 $ 数量为奇数 ({dollar_cnt})",
                    context=raw_line.strip()[:120],
                    kb_anchor=kb_anchor,
                )
            )

        # 逐个检查行内 $...$ 公式块
        line_no_code = strip_inline_code(raw_line)
        for m in INLINE_MATH_RE.finditer(line_no_code):
            math_full = m.group(0)
            math_body = m.group(1)
            after_text = line_no_code[m.end() :]

            # 规则 1：公式内部吞掉未配对的 [ 或 ]
            if has_unbalanced_brackets_in_math(math_body):
                findings.append(
                    Finding(
                        rel_path=rel_path,
                        line_no=idx,
                        rule="bracket_cross_math",
                        snippet=math_full,
                        context=make_context(line_no_code, m.start(), m.end()),
                        kb_anchor=kb_anchor,
                    )
                )

            # 规则 2：公式末尾吞掉中文句号变下标（例如 )_c$、_{\circ}$）
            if SWALLOWED_PERIOD_RE.search(math_body) and not LEGIT_PERIOD_SUB_RE.search(math_body):
                # 排除紧跟逗号/顿号/句号的正常化学符号，聚焦句末或紧跟新句子的情形
                after_strip = after_text.lstrip()
                if not after_strip or not after_strip[0] in "。；，、！？":
                    findings.append(
                        Finding(
                            rel_path=rel_path,
                            line_no=idx,
                            rule="swallowed_period_sub",
                            snippet=math_full,
                            context=make_context(line_no_code, m.start(), m.end()),
                            kb_anchor=kb_anchor,
                        )
                    )

            # 规则 3：公式内部混入中文标点
            if CJK_PUNCT_RE.search(math_body):
                findings.append(
                    Finding(
                        rel_path=rel_path,
                        line_no=idx,
                        rule="cjk_punct_in_math",
                        snippet=math_full,
                        context=make_context(line_no_code, m.start(), m.end()),
                        kb_anchor=kb_anchor,
                    )
                )

    return findings


def write_report(
    report_path: Path,
    vault_dir: Path,
    total_files: int,
    findings: List[Finding],
) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    rule_counts = Counter(f.rule for f in findings)
    kb_affected = [f for f in findings if f.kb_anchor]
    by_rule: dict[str, List[Finding]] = defaultdict(list)
    for f in findings:
        by_rule[f.rule].append(f)

    rule_titles = {
        "bracket_cross_math": "1. 公式吞掉方括号/跨括号嵌套（Obsidian 变紫 + 吐原始 LaTeX）",
        "swallowed_period_sub": "2. 公式末尾吞掉中文句号变下标（如 `)_c$` / `_{\\circ}$`）",
        "cjk_punct_in_math": "3. 公式内部混入中文标点",
        "unclosed_inline_dollar": "4. 单行内联 `$` 未闭合（奇数个 `$`）",
    }

    out: List[str] = [
        "# LaTeX 渲染故障只读扫描报告",
        "",
        f"- 扫描时间：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`",
        f"- 扫描目录：`{vault_dir}`",
        f"- 扫描笔记总数：**{total_files}** 篇",
        f"- 命中疑似问题总数：**{len(findings)}** 处（涉及 **{len({f.rel_path for f in findings})}** 篇笔记）",
        f"- 其中位于带 `^kb-` 锚点段落的数量：**{len(kb_affected)}** 处（批量修复时需同步检查对应因果链卡片）",
        "",
        "## 分类统计",
        "",
        "| 规则类型 | 命中数量 | 含 `^kb-` 锚点数 |",
        "| --- | ---: | ---: |",
    ]

    for key, title in rule_titles.items():
        items = by_rule.get(key, [])
        kb_cnt = sum(1 for x in items if x.kb_anchor)
        out.append(f"| {title} | {len(items)} | {kb_cnt} |")

    for key, title in rule_titles.items():
        items = by_rule.get(key, [])
        out.extend(["", f"## {title}（共 {len(items)} 处）", ""])
        if not items:
            out.append("无命中。")
            continue
        for i, item in enumerate(items, start=1):
            kb_tag = f" `[含锚点 {item.kb_anchor}]`" if item.kb_anchor else ""
            out.append(f"{i}. `{item.rel_path}` (L{item.line_no}){kb_tag}")
            out.append(f"   - 命中片段：`{item.snippet}`")
            out.append(f"   - 上下文：{item.context}")

    report_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> int:
    configure_stdout()
    parser = argparse.ArgumentParser(description="Obsidian 知识库 LaTeX 渲染故障只读扫描工具")
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT, help="Obsidian 资料库根目录")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="扫描报告输出路径")
    parser.add_argument("--preview", type=int, default=15, help="终端预览样本条数")
    parser.add_argument(
        "--fail-on-findings",
        action="store_true",
        help="存在命中时以退出码 1 结束，便于 CI 使用",
    )
    args = parser.parse_args()

    if not args.vault.exists():
        raise SystemExit(f"[错误] 找不到目录: {args.vault}")

    files = list(iter_markdown_files(args.vault, exclude=args.report))
    all_findings: List[Finding] = []
    for f in files:
        all_findings.extend(scan_file(f, args.vault))

    write_report(args.report, args.vault, len(files), all_findings)

    counts = Counter(f.rule for f in all_findings)
    kb_cnt = sum(1 for f in all_findings if f.kb_anchor)

    print("=" * 60)
    print(f"扫描完成（严格只读）：共 {len(files)} 篇笔记，命中 {len(all_findings)} 处问题")
    print(f"  - bracket_cross_math     (吞括号/变紫): {counts['bracket_cross_math']}")
    print(f"  - swallowed_period_sub   (句号变下标): {counts['swallowed_period_sub']}")
    print(f"  - cjk_punct_in_math      (含中文标点): {counts['cjk_punct_in_math']}")
    print(f"  - unclosed_inline_dollar (未闭合 $  ): {counts['unclosed_inline_dollar']}")
    print(f"  - 涉及 ^kb- 锚点段落     (修复需同步): {kb_cnt}")
    print(f"  - Findings: {len(all_findings)}")
    print(f"完整报告已保存至: {args.report}")
    print("=" * 60)

    if all_findings and args.preview > 0:
        print(f"\n前 {min(args.preview, len(all_findings))} 条样本：")
        for i, item in enumerate(all_findings[: args.preview], start=1):
            kb_note = f" [含 {item.kb_anchor}]" if item.kb_anchor else ""
            print(f"{i:2d}. [{item.rule}] {item.rel_path}:L{item.line_no}{kb_note}")
            print(f"    {item.context}")
    return 1 if all_findings and args.fail_on_findings else 0


if __name__ == "__main__":
    sys.exit(main())
