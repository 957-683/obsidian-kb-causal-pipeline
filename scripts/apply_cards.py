#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render reviewed JSON drafts and safely append them to Obsidian notes.

Both operations are dry-run by default.  Pass ``--apply`` to create a ``.bak``
backup, replace the note atomically, and run ``verify_causal_cards.py``.

Examples:
    python scripts/apply_cards.py --vault examples --draft build/draft.json
    python scripts/apply_cards.py --vault examples --draft build/draft.json --apply
    python scripts/apply_cards.py --vault examples --add-anchor \
        --note "01_生理/心泵功能与肺循环" --line 12
"""

from __future__ import annotations

import argparse
import codecs
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


CARD_PREFIX = "> [!abstract]- 🔗 跨科因果链："
RELATIONS = {
    "explicit_causal",
    "explicit_association",
    "mechanism_hypothesis",
    "insufficient_evidence",
}
ANCHOR_RE = re.compile(r"kb-[A-Za-z0-9_-]+\Z")
LINE_ANCHOR_RE = re.compile(r"(?:^|\s)\^([A-Za-z0-9_-]+)[ \t]*$")
SKIP_DIRS = {
    ".git",
    ".obsidian",
    ".trash",
    "build",
    "__pycache__",
    "node_modules",
}


class DraftError(ValueError):
    """A draft or command would produce an unsafe or ambiguous write."""


def configure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _required(mapping: Dict[str, Any], key: str, where: str) -> Any:
    if key not in mapping:
        raise DraftError("{} 缺少必填字段：{}".format(where, key))
    return mapping[key]


def _only_fields(mapping: Dict[str, Any], allowed: set, where: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise DraftError("{} 含未定义字段：{}".format(where, "、".join(unknown)))


def _text(value: Any, where: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise DraftError("{} 必须是字符串".format(where))
    if "\n" in value or "\r" in value:
        raise DraftError("{} 必须是单行文本".format(where))
    if not allow_empty and not value.strip():
        raise DraftError("{} 不能为空".format(where))
    return value.strip() if not allow_empty else value


def _note_parts(value: Any, where: str) -> Tuple[str, ...]:
    raw = _text(value, where)
    if any(token in raw for token in ("#", "^", "|", "[[", "]]", "\x00")):
        raise DraftError("{} 含非法双链字符：{}".format(where, raw))
    if raw.lower().endswith(".md"):
        raise DraftError("{} 不含 .md 扩展名：{}".format(where, raw))
    normalized = raw.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or re.match(r"^[A-Za-z]:", normalized):
        raise DraftError("{} 必须使用 vault 相对路径：{}".format(where, raw))
    if not pure.parts or any(part in ("", ".", "..") for part in pure.parts):
        raise DraftError("{} 含不安全路径：{}".format(where, raw))
    return pure.parts


def resolve_note(vault: Path, reference: str, where: str = "笔记") -> Path:
    """Resolve a note reference without allowing escape from the vault."""
    parts = _note_parts(reference, where)
    resolved_vault = vault.resolve()
    if len(parts) == 1:
        folded = parts[0].casefold()
        matches = [
            path
            for path in iter_vault_markdown(resolved_vault)
            if path.stem.casefold() == folded
        ]
        if len(matches) != 1:
            raise DraftError(
                "{} 必须唯一解析到一篇笔记：{} -> {} 个".format(
                    where, reference, len(matches)
                )
            )
        candidate = matches[0]
    else:
        candidate = vault.joinpath(*parts)
        candidate = Path(str(candidate) + ".md")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(resolved_vault)
    except ValueError:
        raise DraftError("{} 超出 vault：{}".format(where, reference))
    if not resolved.is_file():
        raise DraftError("{} 不存在：{}".format(where, resolved))
    return resolved


def load_draft(path: Path) -> Dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise DraftError("JSON 草稿不存在：{}".format(path))
    except json.JSONDecodeError as exc:
        raise DraftError("JSON 草稿无法解析：{}".format(exc))
    if not isinstance(data, dict):
        raise DraftError("JSON 草稿顶层必须是对象")
    return data


def validate_draft(data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the v0.2 schema and return a normalized copy.

    ``card_note`` is the destination.  Every bullet's ``source_note`` is the
    evidence note containing the block anchor.  Undefined fields are rejected
    so the renderer and ``02_draft_generation_prompt.md`` stay in lockstep.
    """
    _only_fields(data, {"card_note", "cards", "abstain_reason"}, "草稿")
    card_note_value = _required(data, "card_note", "草稿")
    card_note = "/".join(_note_parts(card_note_value, "card_note"))

    raw_cards = _required(data, "cards", "草稿")
    abstain_reason = _text(
        _required(data, "abstain_reason", "草稿"),
        "abstain_reason",
        allow_empty=True,
    )
    if not isinstance(raw_cards, list):
        raise DraftError("cards 必须是数组")
    if not raw_cards and not abstain_reason.strip():
        raise DraftError("无卡片时 abstain_reason 必须说明原因")
    if raw_cards and abstain_reason.strip():
        raise DraftError("有卡片时 abstain_reason 必须为空字符串")

    cards: List[Dict[str, Any]] = []
    seen_anchors = set()
    seen_quotes = set()
    for card_index, raw_card in enumerate(raw_cards):
        where = "cards[{}]".format(card_index)
        if not isinstance(raw_card, dict):
            raise DraftError("{} 必须是对象".format(where))
        _only_fields(
            raw_card,
            {"title", "relation", "mechanism", "bullets", "warnings"},
            where,
        )
        title = _text(_required(raw_card, "title", where), where + ".title")
        relation = _text(
            _required(raw_card, "relation", where), where + ".relation"
        )
        if relation not in RELATIONS:
            raise DraftError("{}.relation 枚举值非法：{}".format(where, relation))
        if relation == "insufficient_evidence":
            raise DraftError("insufficient_evidence 不得渲染成卡片")
        mechanism = _text(
            _required(raw_card, "mechanism", where), where + ".mechanism"
        )
        raw_bullets = _required(raw_card, "bullets", where)
        if not isinstance(raw_bullets, list) or not 1 <= len(raw_bullets) <= 3:
            raise DraftError("{}.bullets 必须包含 1–3 条引文".format(where))
        raw_warnings = _required(raw_card, "warnings", where)
        if not isinstance(raw_warnings, list):
            raise DraftError("{}.warnings 必须是数组".format(where))
        warnings = [
            _text(item, "{}.warnings[{}]".format(where, warning_index))
            for warning_index, item in enumerate(raw_warnings)
        ]

        bullets: List[Dict[str, str]] = []
        for bullet_index, raw_bullet in enumerate(raw_bullets):
            bullet_where = "{}.bullets[{}]".format(where, bullet_index)
            if not isinstance(raw_bullet, dict):
                raise DraftError("{} 必须是对象".format(bullet_where))
            _only_fields(
                raw_bullet, {"source_note", "label", "quote", "anchor"}, bullet_where
            )
            label = _text(
                _required(raw_bullet, "label", bullet_where),
                bullet_where + ".label",
            )
            if "】" in label:
                raise DraftError("{}.label 不得包含 】".format(bullet_where))
            quote = _text(
                _required(raw_bullet, "quote", bullet_where),
                bullet_where + ".quote",
            )
            anchor = _text(
                _required(raw_bullet, "anchor", bullet_where),
                bullet_where + ".anchor",
            )
            if not ANCHOR_RE.fullmatch(anchor):
                raise DraftError(
                    "{}.anchor 必须是不带 ^ 的 kb- 块 ID".format(bullet_where)
                )
            source_value = _required(raw_bullet, "source_note", bullet_where)
            source_note = "/".join(
                _note_parts(source_value, bullet_where + ".source_note")
            )
            anchor_key = (source_note.casefold(), anchor.casefold())
            if anchor_key in seen_anchors:
                raise DraftError("草稿含重复锚点：{}#^{}".format(source_note, anchor))
            if quote in seen_quotes:
                raise DraftError("草稿含重复引文：{}".format(quote))
            seen_anchors.add(anchor_key)
            seen_quotes.add(quote)
            bullets.append(
                {
                    "label": label,
                    "quote": quote,
                    "anchor": anchor,
                    "source_note": source_note,
                }
            )
        cards.append(
            {
                "title": title,
                "relation": relation,
                "mechanism": mechanism,
                "bullets": bullets,
                "warnings": warnings,
            }
        )
    return {
        "card_note": card_note,
        "cards": cards,
        "abstain_reason": abstain_reason,
    }


def render_card(card: Dict[str, Any]) -> str:
    lines = [CARD_PREFIX + card["title"]]
    for bullet in card["bullets"]:
        lines.append(
            "> - **【{}】**：“{}”（[[{}#^{}|原书]]）".format(
                bullet["label"],
                bullet["quote"],
                bullet["source_note"],
                bullet["anchor"],
            )
        )
    lines.append(
        "> - **【非原文说明】** 关系类型：{}；机制草稿：{}".format(
            card["relation"], card["mechanism"]
        )
    )
    for warning in card["warnings"]:
        lines.append("> - **【个人备注】** 草稿警告：" + warning)
    return "\n".join(lines)


def render_cards(cards: Sequence[Dict[str, Any]], newline: str) -> str:
    return (newline + newline).join(render_card(card) for card in cards)


def read_note(path: Path) -> Tuple[bytes, str, str, bool]:
    raw = path.read_bytes()
    bom = raw.startswith(codecs.BOM_UTF8)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DraftError("笔记不是有效 UTF-8：{} ({})".format(path, exc))
    newline = "\r\n" if "\r\n" in text else "\n"
    return raw, text, newline, bom


def encode_note(text: str, bom: bool) -> bytes:
    return text.encode("utf-8-sig" if bom else "utf-8")


def append_cards(text: str, rendered: str, newline: str) -> str:
    if not rendered:
        return text
    if not text:
        return rendered + newline
    if text.endswith(newline + newline):
        separator = ""
    elif text.endswith(("\n", "\r")):
        separator = newline
    else:
        separator = newline + newline
    return text + separator + rendered + newline


def print_diff(path: Path, old: str, new: str) -> None:
    diff = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile=str(path) + "（当前）",
            tofile=str(path) + "（预览）",
            lineterm="",
        )
    )
    if diff:
        print("\n".join(diff))
    else:
        print("内容不变，无 diff。")


def backup_and_atomic_write(path: Path, raw: bytes, new_data: bytes) -> Path:
    """Create a non-destructive .bak, then atomically replace path."""
    backup = path.with_name(path.name + ".bak")
    try:
        with backup.open("xb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        raise DraftError("备份已存在，为避免覆盖历史备份而中止：{}".format(backup))

    fd, temp_name = tempfile.mkstemp(
        prefix=".apply-cards-", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(new_data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp_name, path.stat().st_mode)
        except OSError:
            pass
        os.replace(temp_name, str(path))
    finally:
        if os.path.exists(temp_name):
            try:
                os.unlink(temp_name)
            except OSError:
                pass
    print("已创建备份：{}".format(backup))
    print("已原子写入：{}".format(path))
    return backup


def run_post_verify(vault: Path, backup: Path) -> int:
    verifier = Path(__file__).resolve().with_name("verify_causal_cards.py")
    print("写后复验：{}".format(verifier))
    completed = subprocess.run(
        [
            sys.executable,
            str(verifier),
            "--vault",
            str(vault),
            "--folder",
            str(vault),
        ],
        check=False,
    )
    if completed.returncode != 0:
        print(
            "写后复验未通过；新增内容已保留供检查，请使用备份回滚：{}".format(backup),
            file=sys.stderr,
        )
        print("回滚后请修正草稿或锚点，再重新执行 --apply。", file=sys.stderr)
        return 1
    print("写后复验通过。")
    return 0


def iter_vault_markdown(vault: Path) -> Iterable[Path]:
    for path in vault.rglob("*.md"):
        parts = path.relative_to(vault).parts[:-1]
        if any(
            part.startswith(".")
            or part.casefold() in SKIP_DIRS
            or part.startswith("temp_")
            for part in parts
        ):
            continue
        if path.is_file():
            yield path


def collect_anchor_ids(vault: Path) -> set:
    anchors = set()
    for path in iter_vault_markdown(vault):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        for line in text.splitlines():
            match = LINE_ANCHOR_RE.search(line)
            if match:
                anchors.add(match.group(1))
    return anchors


def _inside_yaml_or_fence(lines: Sequence[str], target_index: int) -> bool:
    yaml_end = -1
    if lines and lines[0].lstrip("\ufeff").strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() in ("---", "..."):
                yaml_end = index
                break
        if yaml_end < 0 or target_index <= yaml_end:
            return True
    fence: Optional[str] = None
    for index in range(yaml_end + 1, target_index + 1):
        line = lines[index]
        stripped = line.strip()
        if fence is not None:
            if index == target_index:
                return True
            if stripped.startswith(fence):
                fence = None
            continue
        if stripped.startswith(("```", "~~~")):
            if index == target_index:
                return True
            fence = stripped[:3]
    return False


def make_anchor_id(note_ref: str, line_number: int, line: str, existing: set) -> str:
    digest = hashlib.sha256(
        "{}\0{}\0{}".format(note_ref, line_number, line).encode("utf-8")
    ).hexdigest()[:12]
    base = "kb-" + digest
    candidate = base
    suffix = 2
    while candidate in existing:
        candidate = "{}-{}".format(base, suffix)
        suffix += 1
    return candidate


def add_anchor_preview(
    vault: Path, note_ref: str, line_number: int, anchor_id: Optional[str]
) -> Tuple[Path, bytes, str, str, bool, str]:
    path = resolve_note(vault, note_ref, "--note")
    if line_number < 1:
        raise DraftError("--line 必须是 1 起始的正整数")
    raw, text, newline, bom = read_note(path)
    lines = text.splitlines(keepends=True)
    if line_number > len(lines):
        raise DraftError("--line 超出笔记行数：{} > {}".format(line_number, len(lines)))
    target_index = line_number - 1
    if _inside_yaml_or_fence([item.rstrip("\r\n") for item in lines], target_index):
        raise DraftError("不能向 YAML 或围栏代码块追加块锚点")
    current = lines[target_index].rstrip("\r\n")
    ending = lines[target_index][len(current) :]
    if current.lstrip().startswith(">"):
        raise DraftError("不能向 Callout/引用行追加来源块锚点")
    if LINE_ANCHOR_RE.search(current):
        raise DraftError("指定行已有行尾块 ID，拒绝重复追加：{}".format(current))

    existing = collect_anchor_ids(vault)
    if anchor_id is None:
        anchor_id = make_anchor_id(note_ref, line_number, current, existing)
    else:
        if not ANCHOR_RE.fullmatch(anchor_id):
            raise DraftError("--anchor-id 必须是不带 ^ 的 kb- 块 ID")
        if anchor_id in existing:
            raise DraftError("锚点在 vault 中已存在：^{}".format(anchor_id))

    if current.strip():
        updated = current.rstrip() + " ^" + anchor_id
    else:
        updated = current + "^" + anchor_id
    new_lines = list(lines)
    new_lines[target_index] = updated + ending
    new_text = "".join(new_lines)
    return path, raw, text, new_text, bom, anchor_id


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AI JSON 草稿渲染与安全落盘；默认 dry-run"
    )
    parser.add_argument("--vault", type=Path, default=Path("."), help="资料库根目录")
    parser.add_argument("--draft", type=Path, help="02 规范 JSON 草稿")
    parser.add_argument(
        "--apply", action="store_true", help="实际备份并原子写入；省略时仅预演"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="显式预演（默认行为，向下兼容）"
    )
    parser.add_argument(
        "--add-anchor", action="store_true", help="改为给指定笔记行追加唯一 kb- 锚点"
    )
    parser.add_argument("--note", help="锚点笔记的 vault 相对路径，不含 .md")
    parser.add_argument("--line", type=int, help="锚点追加到的 1 起始行号")
    parser.add_argument("--anchor-id", help="可选固定 kb- 锚点；省略时确定性地生成")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.apply and args.dry_run:
        parser.error("--apply 与 --dry-run 不能同时使用")
    vault = args.vault.resolve()
    if not vault.is_dir():
        print("错误：资料库目录不存在：{}".format(vault), file=sys.stderr)
        return 2

    try:
        if args.add_anchor:
            if args.draft or not args.note or args.line is None:
                raise DraftError("--add-anchor 需要 --note 与 --line，且不能带 --draft")
            path, raw, old, new, bom, anchor_id = add_anchor_preview(
                vault, args.note, args.line, args.anchor_id
            )
            print("模式：{}".format("APPLY" if args.apply else "DRY-RUN（不写入）"))
            print("锚点位置：{}:{} -> ^{}".format(path, args.line, anchor_id))
            print_diff(path, old, new)
        else:
            if not args.draft or args.note or args.line is not None or args.anchor_id:
                raise DraftError("草稿模式需要 --draft，且不能使用锚点模式参数")
            draft = validate_draft(load_draft(args.draft))
            path = resolve_note(vault, draft["card_note"], "card_note")
            for card in draft["cards"]:
                for bullet in card["bullets"]:
                    resolve_note(
                        vault, bullet["source_note"], "bullets[].source_note"
                    )
            raw, old, newline, bom = read_note(path)
            rendered = render_cards(draft["cards"], newline)
            new = append_cards(old, rendered, newline) if rendered else old
            print("模式：{}".format("APPLY" if args.apply else "DRY-RUN（不写入）"))
            if not draft["cards"]:
                print("没有可落盘卡片：{}".format(draft["abstain_reason"]))
                return 0
            print(
                "插入位置：{} 文件末尾（约第 {} 行），卡片 {} 张".format(
                    path, len(old.splitlines()) + 1, len(draft["cards"])
                )
            )
            print_diff(path, old, new)

        if not args.apply:
            print("预演完成：未修改文件、未创建备份。")
            return 0
        if new == old:
            print("内容不变：跳过备份与写入。")
            return 0
        backup = backup_and_atomic_write(path, raw, encode_note(new, bom))
        return run_post_verify(vault, backup)
    except (DraftError, OSError) as exc:
        print("错误：{}".format(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
