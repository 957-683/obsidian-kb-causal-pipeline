#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility helpers for Layer 2 in-note Markdown markup.

The module is deliberately standard-library only.  It knows how to add and
remove exactly two kinds of generated Markdown:

* ``<mark class="kb-hl ...">...</mark>`` highlight spans;
* blockquote callouts whose header contains a ``gen-`` id, for example
  ``> [!kb-note|gen-abc aside-r] ...``.

Everything else (user ``==highlight==`` spans, ordinary ``<mark>`` tags,
Layer 1 causal-card callouts, user callouts, tables, math, wikilinks and
anchors) is left untouched.

The important invariant is::

    strip_generated(rendered) == original

for LF, CRLF and UTF-8-BOM files, byte for byte.  The helpers are shared by
the repository scripts and by the out-of-vault Layer 2 renderer.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections import namedtuple
from typing import Iterable, Optional, Sequence


CALLOUT_TYPES = ("kb-note", "kb-mnemonic", "kb-edition", "kb-exam")
GENERATED_ID_PREFIX = "gen-"
GENERATED_ID_RE = re.compile(r"^gen-[A-Za-z0-9_.-]+$")
HIGHLIGHT_CLASS = "kb-hl"
HIGHLIGHT_CLASS_PREFIX = "kb-hl-"

MARK_TOKEN_RE = re.compile(r"<mark\b[^>]*>|</mark\s*>", re.IGNORECASE)
MARK_OPEN_RE = re.compile(r"<mark\b[^>]*>", re.IGNORECASE)
MARK_CLOSE_RE = re.compile(r"</mark\s*>", re.IGNORECASE)
CLASS_ATTR_RE = re.compile(
    r"""(?:^|\s)class\s*=\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^\s>]+))""",
    re.IGNORECASE,
)
GENERATED_CALLOUT_START_RE = re.compile(
    r"^[ \t]{0,3}>[ \t]*\[!kb-(?:note|mnemonic|edition|exam)"
    r"\|[ \t]*gen-[A-Za-z0-9_.-]+[^\]]*\][^\r\n]*$"
)
BLANK_LINE_RE = re.compile(r"^[ \t]*(?:\r\n|\n|\r)$")
BLOCKQUOTE_RE = re.compile(r"^[ \t]{0,3}>")
ANCHOR_AT_LINE_END_RE = re.compile(
    r"(?<!\S)\^([A-Za-z0-9_-]+)[\t ]*(?=\r?$)", re.MULTILINE
)

HighlightSpan = namedtuple("HighlightSpan", "start end tag")


def _newline_from_text(text: str) -> str:
    if "\r\n" in text:
        return "\r\n"
    if "\r" in text and "\n" not in text:
        return "\r"
    return "\n"


def _tag_is_kb_highlight(open_tag: str) -> bool:
    match = CLASS_ATTR_RE.search(open_tag)
    if not match:
        return False
    value = match.group("dq") or match.group("sq") or match.group("bare") or ""
    classes = [part for part in value.split() if part]
    return HIGHLIGHT_CLASS in classes or any(
        part.startswith(HIGHLIGHT_CLASS_PREFIX) for part in classes
    )


def strip_kb_highlights(text: str) -> str:
    """Remove only this tool's ``kb-hl`` mark tags, keeping inner text.

    Tags are paired with a stack so an ordinary ``<mark>`` nested inside a
    generated span is not disturbed.  A generated opening tag that is not
    closed is dropped by itself; an orphan ``</mark>`` is left alone because
    it cannot be attributed to this tool.
    """

    tokens = list(MARK_TOKEN_RE.finditer(text))
    if not tokens:
        return text

    remove: set[int] = set()
    # Each stack entry is (token_index, is_generated).
    stack: list[tuple[int, bool]] = []

    for token_index, token in enumerate(tokens):
        value = token.group(0)
        if MARK_CLOSE_RE.match(value):
            if stack:
                open_index, generated = stack.pop()
                if generated:
                    remove.add(open_index)
                    remove.add(token_index)
            # An unmatched closing tag is user text and stays untouched.
            continue

        generated = _tag_is_kb_highlight(value)
        self_closing = value.rstrip().endswith("/>")
        if self_closing:
            if generated:
                remove.add(token_index)
            continue
        stack.append((token_index, generated))

    # A generated opening tag without a closing partner is still a generated
    # tag; removing it preserves the visible text.
    for open_index, generated in stack:
        if generated:
            remove.add(open_index)

    if not remove:
        return text

    out: list[str] = []
    cursor = 0
    for token_index, token in enumerate(tokens):
        if token_index in remove:
            out.append(text[cursor:token.start()])
            cursor = token.end()
    out.append(text[cursor:])
    return "".join(out)


def _iter_generated_callout_spans(text: str) -> list[tuple[int, int]]:
    """Return half-open spans for generated callouts plus one blank line."""

    lines = text.splitlines(keepends=True)
    offsets: list[int] = []
    cursor = 0
    for line in lines:
        offsets.append(cursor)
        cursor += len(line)
    offsets.append(cursor)

    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        content = line.rstrip("\r\n")
        if not GENERATED_CALLOUT_START_RE.match(content):
            index += 1
            continue
        header_index = index
        end_index = index + 1
        while end_index < len(lines) and BLOCKQUOTE_RE.match(lines[end_index]):
            end_index += 1
        # Generated blocks are inserted with one trailing blank line.  Removing
        # that blank line is what makes the round-trip byte exact.
        if end_index < len(lines) and BLANK_LINE_RE.match(lines[end_index]):
            end_index += 1
        start_index = header_index
        # The in-note "unplaced" footer is generated with one blank line of
        # separation before its callout so that Markdown renders it as a
        # callout at the very end of the note.  That separator belongs to the
        # generated block, not to the user's note, so strip it as well.
        if (
            header_index > 0
            and "gen-unplaced" in content
            and BLANK_LINE_RE.match(lines[header_index - 1])
        ):
            start_index = header_index - 1
        spans.append((offsets[start_index], offsets[end_index]))
        index = end_index
    return spans


def strip_generated_callouts(text: str) -> str:
    """Remove only blockquote callouts whose header carries a ``gen-`` id."""

    spans = _iter_generated_callout_spans(text)
    if not spans:
        return text
    out: list[str] = []
    cursor = 0
    for start, end in spans:
        if start < cursor:
            continue
        out.append(text[cursor:start])
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def strip_generated(text: str) -> str:
    """Remove every Layer 2 generated span and callout."""

    return strip_kb_highlights(strip_generated_callouts(text))


def count_generated_callouts(text: str) -> int:
    return len(_iter_generated_callout_spans(text))


def count_kb_highlights(text: str) -> int:
    return sum(
        1
        for token in MARK_TOKEN_RE.finditer(text)
        if MARK_OPEN_RE.match(token.group(0)) and _tag_is_kb_highlight(token.group(0))
    )


def validate_roundtrip(original: str, rendered: str) -> bool:
    """Return whether stripping ``rendered`` restores ``original`` exactly."""

    return strip_generated(rendered) == original


def assert_roundtrip(original: str, rendered: str) -> None:
    stripped = strip_generated(rendered)
    if stripped != original:
        raise ValueError(
            "round-trip failed: original length {} != stripped length {}".format(
                len(original), len(stripped)
            )
        )


def render_kb_highlight(text: str, color: str) -> str:
    """Wrap one already well-formed text fragment in a generated mark tag."""

    if not re.fullmatch(r"[A-Za-z0-9_-]+", color or ""):
        raise ValueError("invalid highlight color: {!r}".format(color))
    return '<mark class="{} {}{}">{}</mark>'.format(
        HIGHLIGHT_CLASS, HIGHLIGHT_CLASS_PREFIX, color, text
    )


def _callout_content_lines(
    payload: str, *, hard_breaks: bool
) -> list[str]:
    payload = payload.replace("\r\n", "\n").replace("\r", "\n")
    lines = payload.split("\n")
    if hard_breaks:
        lines = [
            (line + "  " if line and index < len(lines) - 1 else line)
            for index, line in enumerate(lines)
        ]
    return lines


def render_callout(
    kind: str,
    gen_id: str,
    entries: Sequence[str],
    *,
    title: Optional[str] = None,
    aside: bool = False,
    folded: bool = False,
    newline: Optional[str] = None,
    hard_breaks: bool = True,
) -> str:
    """Render a generated callout with one or more annotation entries.

    ``kind`` may be ``note``/``mnemonic``/``edition``/``exam`` or the full
    ``kb-...`` form.  ``gen_id`` must start with ``gen-``.  The first line of
    the first entry becomes the callout title unless ``title`` is supplied;
    remaining lines stay on separate Markdown source lines and (by default)
    get Markdown hard-break markers so Reading View preserves the PDF line
    breaks.
    """

    if kind.startswith("kb-"):
        callout_kind = kind
    else:
        callout_kind = "kb-" + kind
    if callout_kind not in CALLOUT_TYPES:
        raise ValueError("unsupported callout kind: {!r}".format(kind))
    if not GENERATED_ID_RE.match(gen_id or ""):
        raise ValueError("invalid generated id: {!r}".format(gen_id))
    if newline is None:
        newline = "\n"

    payloads = [str(entry) for entry in entries if entry is not None and str(entry) != ""]
    first_lines: list[str] = []
    rest_payloads: list[str] = []
    if title is None:
        if payloads:
            first_lines = (
                payloads[0].replace("\r\n", "\n").replace("\r", "\n").split("\n")
            )
            title = first_lines[0].strip() if first_lines else ""
            first_lines = first_lines[1:]
            rest_payloads = payloads[1:]
        else:
            title = ""
    else:
        title = str(title).replace("\r\n", "\n").replace("\r", "\n")
        # A supplied title is a header only; every entry is rendered as a
        # normal body bullet (used by the folded "未定位批注" callout).
        title_parts = title.split("\n")
        title = title_parts[0].strip()
        first_lines = title_parts[1:]
        rest_payloads = payloads

    header = "> [!{}|{}{}]{} {}".format(
        callout_kind,
        gen_id,
        " aside-r" if aside else "",
        "-" if folded else "",
        title,
    )
    out = [header]
    if first_lines:
        for line in _callout_content_lines(
            "\n".join(first_lines), hard_breaks=hard_breaks
        ):
            out.append(">   " + line)
    for payload in rest_payloads:
        content = _callout_content_lines(payload, hard_breaks=hard_breaks)
        if not content:
            continue
        out.append("> - " + content[0])
        for line in content[1:]:
            out.append(">   " + line)
    return newline.join(out)


def insert_generated_block_after_anchor(
    text: str,
    anchor_id: str,
    block: str,
    *,
    newline: Optional[str] = None,
) -> str:
    """Insert ``block`` after the line carrying ``^anchor_id``.

    The anchor line must be followed by a blank line (all vault notes and all
    generated callout insertion sites satisfy this).  One blank line is kept
    before and after the block, and ``strip_generated_callouts`` removes the
    block together with the inserted separator so the original bytes return.
    """

    if newline is None:
        newline = _newline_from_text(text)
    matches = list(ANCHOR_AT_LINE_END_RE.finditer(text))
    matches = [match for match in matches if match.group(1) == anchor_id]
    if len(matches) != 1:
        raise ValueError(
            "anchor ^{} must occur exactly once at a line end (found {})".format(
                anchor_id, len(matches)
            )
        )
    match = matches[0]
    line_end = match.end()
    if text.startswith("\r\n", line_end):
        line_end += 2
    elif line_end < len(text) and text[line_end] in "\r\n":
        line_end += 1
    if not re.match(r"[ \t]*(?:\r\n|\n|\r)", text[line_end:]):
        raise ValueError(
            "anchor ^{} is not followed by a blank line".format(anchor_id)
        )
    insertion = newline + block + newline
    return text[:line_end] + insertion + text[line_end:]


def content_sha256(*values: str) -> str:
    digest = hashlib.sha256()
    for value in values:
        digest.update(value.encode("utf-8"))
    return digest.hexdigest()


def _configure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def _self_test() -> int:
    samples = []
    for newline in ("\n", "\r\n"):
        original = (
            "---\n"
            "标题: 测试\n"
            "---\n\n"
            "正文保留 ==用户高亮== 和 <mark class=\"user\">用户标签</mark>。 ^kb-test\n\n"
            "结尾。\n"
        ).replace("\n", newline)
        rendered = original.replace(
            "正文保留", render_kb_highlight("正文保留", "red")
        )
        block = render_callout(
            "note", "gen-self-test", ["测试批注\n第二行"], aside=True, newline=newline
        )
        rendered = insert_generated_block_after_anchor(
            rendered, "kb-test", block, newline=newline
        )
        if not validate_roundtrip(original, rendered):
            print("self-test round-trip failed for newline={!r}".format(newline))
            return 1
        samples.append(rendered)
    for original in ("\ufeff" + "正文 ==高亮==。 ^kb-bom\n\n后文。\n",):
        rendered = original.replace("正文", render_kb_highlight("正文", "gray"))
        if not validate_roundtrip(original, rendered):
            print("self-test BOM round-trip failed")
            return 1
    print("kb_markup self-test passed ({} samples)".format(len(samples) + 1))
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Layer 2 generated Markdown 兼容层（kb-hl / gen- callout）"
    )
    subparsers = parser.add_subparsers(dest="command")
    strip_parser = subparsers.add_parser("strip", help="移除生成的标签/批注块")
    strip_parser.add_argument("input", help="输入 Markdown 文件；- 表示标准输入")
    strip_parser.add_argument("--output", default="-", help="输出文件；- 表示标准输出")
    strip_parser.add_argument("--highlights-only", action="store_true")
    strip_parser.add_argument("--callouts-only", action="store_true")
    check_parser = subparsers.add_parser(
        "check", help="校验移除生成内容后是否与原文逐字节一致"
    )
    check_parser.add_argument("original")
    check_parser.add_argument("rendered")
    subparsers.add_parser("self-test", help="运行内置自检")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdout()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "self-test":
        return _self_test()
    if args.command == "strip":
        text = sys.stdin.read() if args.input == "-" else _read_text(args.input)
        if args.highlights_only:
            result = strip_kb_highlights(text)
        elif args.callouts_only:
            result = strip_generated_callouts(text)
        else:
            result = strip_generated(text)
        if args.output == "-":
            sys.stdout.write(result)
        else:
            with open(args.output, "w", encoding="utf-8", newline="") as handle:
                handle.write(result)
        return 0
    if args.command == "check":
        original = _read_text(args.original)
        rendered = _read_text(args.rendered)
        ok = validate_roundtrip(original, rendered)
        print("ROUNDTRIP_OK" if ok else "ROUNDTRIP_MISMATCH")
        return 0 if ok else 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
