#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify block-anchored causal cards against their source notes.

The check is read-only.  For every card bullet it verifies that:

1. the wikilink target note exists and is uniquely resolved in the vault;
2. the ``^kb-...`` block id exists in that target note;
3. quoted fragments occur from left to right in the complete anchored block
   after whitespace is removed, with omitted negation/qualifiers flagged.

Example:
    python scripts/verify_causal_cards.py --vault examples --folder examples
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

try:  # Package import (tests / `python -m scripts...`)
    from .kb_markup import strip_kb_highlights
except ImportError:  # Direct script execution (`python scripts/...`)
    try:
        from scripts.kb_markup import strip_kb_highlights
    except ImportError:
        from kb_markup import strip_kb_highlights

DEFAULT_CARD_PREFIX = "> [!abstract]- 🔗 跨科因果链："
DEFAULT_ANCHOR_PREFIX = "kb-"
DEFAULT_LINK_LABEL = "原书"
ELLIPSIS_RE = re.compile(r"…+")
BLOCK_ANCHOR_RE = re.compile(r"(?<!\S)\^([A-Za-z0-9_-]+)[\t ]*$")
STANDALONE_ANCHOR_RE = re.compile(r"^[\t ]*\^([A-Za-z0-9_-]+)[\t ]*$")
HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?:[\t ]|$)")
CALLOUT_RE = re.compile(r"^ {0,3}>")
LIST_ITEM_RE = re.compile(r"^ {0,3}(?:[-+*]|\d{1,9}[.)])[\t ]+")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[\t ]*$")
AUXILIARY_LINE_PREFIXES = (
    "> - **【个人备注】**",
    "> - **【非原文说明】**",
)
NEGATION_TERMS = tuple(
    sorted(
        (
            "不",
            "未",
            "无",
            "非",
            "禁",
            "忌",
            "慎",
            "除非",
            "仅",
            "并非",
            "尚无",
            "没有证据",
            "禁忌",
            "不宜",
            "不可",
        ),
        key=len,
        reverse=True,
    )
)
NEGATION_RE = re.compile("|".join(re.escape(term) for term in NEGATION_TERMS))
SENTENCE_ENDINGS = frozenset("。！？!?；;")
SUCCESS_MESSAGE = (
    "文字核对通过（0 错链 / 0 引文偏差；医学语义、否定限定与卡片标题仍需人工/异源模型复核）"
)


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
    for path in iter_markdown_files(vault):
        index[path.name].append(path)
    return index


def is_skipped_directory(name: str) -> bool:
    """Return whether a directory must not affect source/card discovery."""
    folded = name.casefold()
    return (
        name.startswith(".")
        or folded == "build"
        or folded.startswith("temp_")
    )


def iter_markdown_files(root: Path):
    """Yield Markdown files while pruning ignored and hidden directories."""
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = sorted(
            name for name in dirnames if not is_skipped_directory(name)
        )
        for filename in sorted(filenames):
            if filename.casefold().endswith(".md"):
                yield Path(dirpath) / filename


def resolve_target_files(
    target: str, vault: Path, index: dict[str, list[Path]]
) -> tuple[list[Path], Optional[str]]:
    """Resolve a wikilink target, confining path-qualified links to the vault."""
    note_target = target if target.casefold().endswith(".md") else target + ".md"
    if "/" not in target and "\\" not in target:
        return list(index.get(note_target, [])), None

    if target.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", target):
        return [], f"拒绝非 vault 相对路径或越界路径: {target}"

    relative = Path(*note_target.replace("\\", "/").split("/"))
    try:
        vault_root = vault.resolve()
        candidate = (vault_root / relative).resolve()
        candidate.relative_to(vault_root)
    except (OSError, RuntimeError, ValueError):
        return [], f"拒绝越界目标路径: {target}"

    matches = [
        path
        for path in index.get(candidate.name, [])
        if path.resolve() == candidate
    ]
    return matches, None


def load_anchor_paragraphs(
    path: Path, anchor_prefix: str
) -> tuple[dict[str, str], list[str]]:
    """Return ``anchor id -> complete source block`` and duplicate problems."""
    text = path.read_text(encoding="utf-8")
    anchors: dict[str, str] = {}
    problems: list[str] = []
    block_lines: list[str] = []
    block_kind: Optional[str] = None
    fence_char: Optional[str] = None
    fence_length = 0

    def finish_block(anchor: Optional[str] = None, lineno: int = 0) -> None:
        nonlocal block_lines, block_kind
        if anchor is not None and anchor.startswith(anchor_prefix) and block_lines:
            if anchor in anchors:
                problems.append(
                    f"锚点重复: {path.name} ^{anchor} (line {lineno})"
                )
            else:
                # Layer 2 may wrap quoted source text in generated
                # <mark class="kb-hl ..."> tags.  Strip only those tags before
                # the strict byte-for-byte citation check; no other text is
                # relaxed.
                anchors[anchor] = strip_kb_highlights(
                    "\n".join(block_lines).strip()
                )
        block_lines = []
        block_kind = None

    for lineno, line in enumerate(text.splitlines(), 1):
        if fence_char is not None:
            closing = FENCE_CLOSE_RE.match(line)
            if closing:
                marker = closing.group(1)
                if marker[0] == fence_char and len(marker) >= fence_length:
                    fence_char = None
                    fence_length = 0
            continue

        opening = FENCE_RE.match(line)
        if opening:
            finish_block()
            marker = opening.group(1)
            fence_char = marker[0]
            fence_length = len(marker)
            continue

        if not line.strip():
            finish_block()
            continue

        # Card/callout lines contain links such as [[note#^kb-x|原书]].
        # Callouts are block boundaries and are not registered as source text.
        if CALLOUT_RE.match(line):
            finish_block()
            continue

        standalone = STANDALONE_ANCHOR_RE.match(line)
        if standalone:
            anchor = standalone.group(1)
            if block_kind in {"paragraph", "list"}:
                finish_block(anchor, lineno)
            else:
                finish_block()
            continue

        match = BLOCK_ANCHOR_RE.search(line)
        anchor = match.group(1) if match else None
        content = line[: match.start()].rstrip() if match else line

        if HEADING_RE.match(content):
            finish_block()
            block_lines = [content]
            block_kind = "heading"
            finish_block(anchor, lineno)
            continue

        if LIST_ITEM_RE.match(content):
            if block_kind != "list":
                finish_block()
            block_kind = "list"
        elif block_kind == "list" and content[:1].isspace():
            # Indented continuation lines and nested items stay in the list.
            pass
        else:
            if block_kind == "list":
                finish_block()
            if block_kind is None:
                block_kind = "paragraph"

        block_lines.append(content)
        if match:
            finish_block(anchor, lineno)

    return anchors, problems


def original_sentence(
    source: str, normalized_source: str, gap_start: int, gap_end: int
) -> str:
    """Recover the complete visible source sentence around an omitted interval."""
    positions = [match.start() for match in re.finditer(r"\S", source)]
    if len(positions) != len(normalized_source) or not positions:
        return re.sub(r"\s+", " ", source).strip()

    sentence_start = 0
    for index in range(gap_start - 1, -1, -1):
        if normalized_source[index] in SENTENCE_ENDINGS:
            sentence_start = index + 1
            break

    sentence_end = len(normalized_source)
    for index in range(gap_end, len(normalized_source)):
        if normalized_source[index] in SENTENCE_ENDINGS:
            sentence_end = index + 1
            break

    if sentence_start >= sentence_end:
        return re.sub(r"\s+", " ", source).strip()
    raw_start = positions[sentence_start]
    raw_end = positions[sentence_end - 1] + 1
    return re.sub(r"\s+", " ", source[raw_start:raw_end]).strip()


def make_bullet_re(anchor_prefix: str, link_label: str) -> re.Pattern[str]:
    return re.compile(
        r"^> - \*\*【(?P<label>[^】]+)】\*\*：“(?P<quote>.+?)”"
        r"（\[\[(?P<target>[^\]|#]+)#\^(?P<anchor>[A-Za-z0-9_-]+)\|"
        + re.escape(link_label)
        + r"\]\]）$"
    )


def collect_cards(folder: Path, card_prefix: str, bullet_re: re.Pattern[str]):
    """Yield parsed cards.  Kept separate so parsing failures stay explicit."""
    for path in iter_markdown_files(folder):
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
                elif line.startswith(AUXILIARY_LINE_PREFIXES):
                    pass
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
    warnings: list[str] = []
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
            candidates, path_problem = resolve_target_files(target, vault, index)
            if path_problem:
                errors.append(
                    f"{card['path'].name}:{card['start']} {path_problem}"
                )
                continue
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
            source = anchors[anchor]
            paragraph = normalize(source)
            pieces = [piece for piece in ELLIPSIS_RE.split(quote) if piece.strip()]
            if not pieces:
                errors.append(f"{card['path'].name}:{card['start']} 引文为空")
                continue
            spans: list[tuple[int, int]] = []
            cursor = 0
            match_failed = False
            for piece in pieces:
                normalized_piece = normalize(piece)
                position = paragraph.find(normalized_piece, cursor)
                if position < 0:
                    errors.append(
                        f"{card['path'].name}:{card['start']} 引文不匹配（缺失或顺序错误） "
                        f"[[{target}#^{anchor}|{link_label}]]: {piece!r}"
                    )
                    match_failed = True
                    continue
                spans.append((position, position + len(normalized_piece)))
                cursor = position + len(normalized_piece)

            if match_failed:
                continue
            omitted_spans = []
            if re.match(r"^\s*…+", quote):
                omitted_spans.append((0, spans[0][0]))
            omitted_spans.extend(
                (previous[1], current[0])
                for previous, current in zip(spans, spans[1:])
            )
            if re.search(r"…+\s*$", quote):
                omitted_spans.append((spans[-1][1], len(paragraph)))
            for gap_start, gap_end in omitted_spans:
                omitted = paragraph[gap_start:gap_end]
                terms = list(dict.fromkeys(NEGATION_RE.findall(omitted)))
                if not terms:
                    continue
                sentence = original_sentence(
                    source, paragraph, gap_start, gap_end
                )
                warnings.append(
                    f"{card['path'].name}:{card['start']} "
                    f"疑似省略否定/限定词，需人工复核（{'、'.join(terms)}） "
                    f"[[{target}#^{anchor}|{link_label}]]\n"
                    f"    完整原句: {sentence}\n"
                    f"    卡片引文: {quote}"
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

    print(f"WARNING 总数: {len(warnings)}")
    for item in warnings:
        print("  ! WARNING", item)

    if errors:
        print(f"错误数: {len(errors)}")
        for item in errors[:200]:
            print("  x", item)
        if len(errors) > 200:
            print(f"  ... 其余 {len(errors) - 200} 条省略")
        print("结论: 未通过")
        return 1

    print("错误数: 0")
    print(SUCCESS_MESSAGE)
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
