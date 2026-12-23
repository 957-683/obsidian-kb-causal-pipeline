#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify block-anchored causal cards against their source notes.

The check is read-only.  For every card bullet it verifies that:

1. the wikilink target note exists and is unique in the vault;
2. the ``^kb-...`` block id exists in that target note;
3. every quoted fragment is present verbatim in the anchored paragraph
   after whitespace is removed.

Example:
    python scripts/verify_causal_cards.py --vault examples --folder examples
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

DEFAULT_CARD_PREFIX = "> [!abstract]- 🔗 跨科因果链："
DEFAULT_ANCHOR_PREFIX = "kb-"
DEFAULT_LINK_LABEL = "原书"
ELLIPSIS_RE = re.compile(r"…+")


def normalize(value: str) -> str:
    """Compare visible text only; whitespace is never evidence."""
    return re.sub(r"\s+", "", value)


def configure_stdout() -> None:
    """Keep Chinese diagnostics readable on legacy Windows code pages."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def build_file_index(vault: Path) -> dict[str, list[Path]]:
    index: dict[str, list[Path]] = defaultdict(list)
    for path in vault.rglob("*.md"):
        index[path.name].append(path)
    return index


def load_anchor_paragraphs(
    path: Path, anchor_prefix: str
) -> tuple[dict[str, str], list[str]]:
    """Return ``anchor id -> paragraph`` and any duplicate-anchor problems."""
    text = path.read_text(encoding="utf-8")
    anchors: dict[str, str] = {}
    problems: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        # Card/callout lines contain links such as [[note#^kb-x|原书]].
        # Those references are not source anchors and must not be registered.
        if line.lstrip().startswith(">"):
            continue
        match = re.search(r"\^([A-Za-z0-9_-]+)", line)
        if not match:
            continue
        anchor = match.group(1)
        if not anchor.startswith(anchor_prefix):
            continue
        if anchor in anchors:
            problems.append(f"锚点重复: {path.name} ^{anchor} (line {lineno})")
        else:
            anchors[anchor] = line
    return anchors, problems


def make_bullet_re(anchor_prefix: str, link_label: str) -> re.Pattern[str]:
    return re.compile(
        r"^> - \*\*【(?P<label>[^】]+)】\*\*：“(?P<quote>.+?)”"
        r"（\[\[(?P<target>[^\]|#]+)#\^(?P<anchor>[A-Za-z0-9_-]+)\|"
        + re.escape(link_label)
        + r"\]\]）$"
    )


def collect_cards(folder: Path, card_prefix: str, bullet_re: re.Pattern[str]):
    """Yield parsed cards.  Kept separate so parsing failures stay explicit."""
    for path in sorted(folder.rglob("*.md")):
        lines = path.read_text(encoding="utf-8").splitlines()
        i = 0
        while i < len(lines):
            if not lines[i].startswith(card_prefix):
                i += 1
                continue
            start = i
            title = lines[i][len(card_prefix) :].strip()
            bullets: list[tuple[str, str, str, str]] = []
            problems: list[str] = []
            i += 1
            while i < len(lines) and lines[i].startswith(">"):
                line = lines[i]
                if line.strip() == ">":
                    i += 1
                    continue
                match = bullet_re.match(line)
                if match:
                    bullets.append(
                        (
                            match.group("label"),
                            match.group("quote"),
                            match.group("target"),
                            match.group("anchor"),
                        )
                    )
                else:
                    problems.append(f"无法解析的卡片行: {line}")
                i += 1
            yield {
                "path": path,
                "start": start + 1,
                "title": title,
                "bullets": bullets,
                "problems": problems,
            }


def verify(
    folder: Path,
    vault: Path,
    card_prefix: str,
    anchor_prefix: str,
    link_label: str,
) -> int:
    index = build_file_index(vault)
    anchor_cache: dict[Path, dict[str, str]] = {}
    errors: list[str] = []
    bullet_re = make_bullet_re(anchor_prefix, link_label)
    cards = list(collect_cards(folder, card_prefix, bullet_re))

    total_bullets = 0
    cards_by_note: Counter[str] = Counter()
    target_files: set[Path] = set()

    if not cards:
        errors.append(f"未找到卡片：{folder}")

    for card in cards:
        note = card["path"].stem
        cards_by_note[note] += 1
        if not card["bullets"]:
            errors.append(f"{card['path'].name}:{card['start']} 卡片没有可解析的引文行")
        for problem in card["problems"]:
            errors.append(f"{card['path'].name}:{card['start']} {problem}")
        if not card["title"]:
            errors.append(f"{card['path'].name}:{card['start']} 标题为空")

        for _label, quote, target, anchor in card["bullets"]:
            total_bullets += 1
            if not anchor.startswith(anchor_prefix):
                errors.append(
                    f"{card['path'].name}:{card['start']} "
                    f"锚点不是 ^{anchor_prefix} 形式: ^{anchor}"
                )
            candidates = index.get(target + ".md", [])
            if len(candidates) != 1:
                errors.append(
                    f"{card['path'].name}:{card['start']} "
                    f"目标笔记无法唯一定位: {target} -> {len(candidates)} 个"
                )
                continue
            target_path = candidates[0]
            target_files.add(target_path)
            if target_path not in anchor_cache:
                anchor_cache[target_path], problems = load_anchor_paragraphs(
                    target_path, anchor_prefix
                )
                errors.extend(problems)
            anchors = anchor_cache[target_path]
            if anchor not in anchors:
                errors.append(
                    f"{card['path'].name}:{card['start']} "
                    f"锚点缺失: [[{target}#^{anchor}|{link_label}]]"
                )
                continue
            paragraph = normalize(anchors[anchor])
            pieces = [piece for piece in ELLIPSIS_RE.split(quote) if piece.strip()]
            if not pieces:
                errors.append(f"{card['path'].name}:{card['start']} 引文为空")
                continue
            for piece in pieces:
                if normalize(piece) not in paragraph:
                    errors.append(
                        f"{card['path'].name}:{card['start']} 引文不匹配 "
                        f"[[{target}#^{anchor}|{link_label}]]: {piece!r}"
                    )

    print("=" * 68)
    print("跨科因果链卡片 100% 逐字核验")
    print("=" * 68)
    print(f"扫描目录: {folder}")
    print(f"卡片总数: {len(cards)}")
    print(f"引文行总数: {total_bullets}")
    print(f"涉及目标笔记: {len(target_files)} 篇")
    print(f"涉及卡片笔记: {len(cards_by_note)} 篇")
    for note, count in sorted(cards_by_note.items()):
        print(f"  - {note}: {count} 张")

    if errors:
        print(f"错误数: {len(errors)}")
        for item in errors[:200]:
            print("  x", item)
        if len(errors) > 200:
            print(f"  ... 其余 {len(errors) - 200} 条省略")
        print("结论: 未通过")
        return 1

    print("错误数: 0")
    print("结论: 通过（0 错链 / 0 引文偏差）")
    return 0


def main() -> int:
    configure_stdout()
    parser = argparse.ArgumentParser(
        description="校验块级锚点因果链卡片的逐字引文与双链完整性"
    )
    parser.add_argument(
        "--vault",
        type=Path,
        default=Path("."),
        help="Obsidian 资料库根目录，默认当前目录",
    )
    parser.add_argument(
        "--folder",
        type=Path,
        default=None,
        help="只校验该目录下的卡片；省略时扫描整个资料库",
    )
    parser.add_argument(
        "--card-prefix",
        default=DEFAULT_CARD_PREFIX,
        help="折叠卡片首行前缀",
    )
    parser.add_argument(
        "--anchor-prefix",
        default=DEFAULT_ANCHOR_PREFIX,
        help="允许的块锚点前缀，默认 kb-",
    )
    parser.add_argument(
        "--link-label",
        default=DEFAULT_LINK_LABEL,
        help="卡片双链中显示的来源标签",
    )
    args = parser.parse_args()

    vault = args.vault.resolve()
    folder = args.folder.resolve() if args.folder else vault
    if not vault.is_dir():
        print(f"错误：资料库目录不存在：{vault}", file=sys.stderr)
        return 2
    if not folder.is_dir():
        print(f"错误：卡片目录不存在：{folder}", file=sys.stderr)
        return 2
    return verify(folder, vault, args.card_prefix, args.anchor_prefix, args.link_label)


if __name__ == "__main__":
    sys.exit(main())
