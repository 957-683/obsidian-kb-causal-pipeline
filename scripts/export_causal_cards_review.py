# -*- coding: utf-8 -*-
"""导出「跨科因果链」折叠卡片复核清单。

读取指定目录下所有 Markdown 笔记，按出现顺序提取
`> [!abstract]- 🔗 跨科因果链：...` 折叠卡片及其上方最近的小节标题，
输出为一份 Markdown 复核清单。卡片全文以代码块保留原始 Markdown。

用法：
    python scripts/export_causal_cards_review.py --folder examples --output review.md
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_OUTPUT = Path("causal_cards_review.md")
CARD_PREFIX = "> [!abstract]- 🔗 跨科因果链"
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
BRACKET_HEADING_RE = re.compile(r"^\s*【([^】]+)】")


def configure_stdout() -> None:
    """Avoid UnicodeEncodeError on legacy Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def extract_card_title(first_line: str) -> str:
    marker = "跨科因果链："
    if marker in first_line:
        return first_line.split(marker, 1)[1].strip()
    return first_line[len(CARD_PREFIX):].strip("：: ").strip()


def parse_note(path: Path, folder: Path, group: str | None = None) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    cards: list[dict] = []
    current_heading = ""
    fence: str | None = None
    i = 0

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # Ignore headings/cards inside fenced code blocks.
        if fence is None and (stripped.startswith("```") or stripped.startswith("~~~")):
            fence = stripped[:3]
            i += 1
            continue
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
            i += 1
            continue

        heading_match = HEADING_RE.match(line)
        if heading_match:
            current_heading = heading_match.group(2).strip()
            i += 1
            continue

        # Many notes use plain-text section markers such as 【病理生理】.
        bracket_match = BRACKET_HEADING_RE.match(line)
        if bracket_match:
            current_heading = f"【{bracket_match.group(1)}】"
            i += 1
            continue

        if line.startswith(CARD_PREFIX):
            card_lines = [line]
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if nxt.startswith(CARD_PREFIX):
                    break
                if nxt.startswith(">"):
                    card_lines.append(nxt)
                    j += 1
                else:
                    break
            cards.append(
                {
                    "file": path.name,
                    "relative": (
                        f"{group}/{path.relative_to(folder).as_posix()}"
                        if group
                        else path.relative_to(folder).as_posix()
                    ),
                    "section": current_heading or "（无上方小节标题）",
                    "title": extract_card_title(line),
                    "text": "\n".join(card_lines),
                }
            )
            i = j
            continue

        i += 1

    return cards


def md_cell(text: str) -> str:
    return text.replace("|", r"\|").replace("\n", " ")


def build_review(folders: list[Path], cards: list[dict], title: str) -> str:
    note_count = len({c["relative"] for c in cards})
    if len(folders) == 1:
        source_line = f"- 来源目录：`{folders[0]}`"
    else:
        source_line = "- 来源目录：" + "；".join(f"`{f}`" for f in folders)
    lines: list[str] = []
    lines.extend(
        [
            f"# {title} · 跨科因果链卡片复核清单",
            "",
            "> 本文件由 `export_causal_cards_review.py` 自动生成。",
            "> 卡片全文以代码块保留原始 Markdown，便于逐字审阅；每张卡片上方标注「文件名｜上方最近小节标题」。",
            "",
            source_line,
            f"- 导出时间：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`",
            f"- 卡片总数：**{len(cards)}**",
            f"- 覆盖笔记：**{note_count} 篇**",
            "",
            "## 索引",
            "",
            "| 序号 | 文件名 | 上方最近小节 | 卡片标题 |",
            "|---:|---|---|---|",
        ]
    )
    for idx, card in enumerate(cards, 1):
        lines.append(
            f"| {idx} | {md_cell(card['file'])} | {md_cell(card['section'])} | {md_cell(card['title'])} |"
        )
    lines.extend(["", "## 卡片全文", ""])
    for idx, card in enumerate(cards, 1):
        lines.append(
            f"### {idx:03d}. {card['file']} ｜ 小节：{card['section']}"
        )
        lines.append("")
        lines.append("~~~~markdown")
        lines.append(card["text"])
        lines.append("~~~~")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    configure_stdout()
    parser = argparse.ArgumentParser(description="导出跨科因果链卡片复核清单")
    parser.add_argument(
        "--folder",
        type=Path,
        action="append",
        dest="folders",
        help="可重复传入多个目录；省略时扫描当前目录",
    )
    parser.add_argument("--title", default=None, help="复核清单标题前缀")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    folders: list[Path] = args.folders or [Path(".")]
    output: Path = args.output
    for folder in folders:
        if not folder.is_dir():
            raise SystemExit(f"目录不存在：{folder}")
    if args.title:
        title = args.title
    elif len(folders) == 1:
        title = folders[0].name
    else:
        title = "跨科因果链"

    cards: list[dict] = []
    for folder in folders:
        for path in sorted(folder.rglob("*.md"), key=lambda p: p.relative_to(folder).as_posix()):
            cards.extend(parse_note(path, folder, group=folder.name if len(folders) > 1 else None))

    output.parent.mkdir(parents=True, exist_ok=True)
    review = build_review(folders, cards, title)
    with output.open("w", encoding="utf-8", newline="\n") as f:
        f.write(review)

    print(f"导出完成：{len(cards)} 张卡片，来自 {len({c['relative'] for c in cards})} 篇笔记")
    print(f"输出文件：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
