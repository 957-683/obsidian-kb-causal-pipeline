# -*- coding: utf-8 -*-
"""Layer 2 compatibility-layer regression tests (standard library only)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_WORK_ROOT = REPO_ROOT / "build" / "test-work"
TEST_WORK_ROOT.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(REPO_ROOT))
from scripts import build_cross_links as cross_links  # noqa: E402
from scripts import kb_markup  # noqa: E402
from scripts import verify_causal_cards as verify_cards  # noqa: E402


def rendered_note(newline: str, bom: bool = False) -> str:
    original = (
        "---\n"
        "aliases: [测试]\n"
        "---\n\n"
        "目标段落，含 ==用户高亮== 与 <mark class=\"user\">用户标签</mark>。 ^kb-test\n\n"
        "后文段落。\n"
    ).replace("\n", newline)
    if bom:
        original = "\ufeff" + original
    rendered = original.replace(
        "目标段落", kb_markup.render_kb_highlight("目标段落", "red")
    )
    block = kb_markup.render_callout(
        "note",
        "gen-roundtrip",
        ["测试批注\n第二行"],
        aside=True,
        newline=newline,
    )
    return kb_markup.insert_generated_block_after_anchor(
        rendered, "kb-test", block, newline=newline
    )


class KbMarkupRoundTripTests(unittest.TestCase):
    def test_strip_only_generated_markup(self):
        text = (
            '<mark class="kb-hl kb-hl-red">器械</mark>与'
            "==用户手写高亮==、<mark class=\"user\">用户标签</mark>。\n"
            "> [!kb-note|gen-a aside-r] 批注\n\n"
            "> [!note] 用户 callout 不得删除\n"
        )
        self.assertEqual(
            "器械与==用户手写高亮==、<mark class=\"user\">用户标签</mark>。\n"
            "> [!note] 用户 callout 不得删除\n",
            kb_markup.strip_generated(text),
        )

    def test_unbalanced_generated_tags_keep_text(self):
        self.assertEqual(
            "ABC",
            kb_markup.strip_kb_highlights(
                '<mark class="kb-hl">A<mark class="kb-hl-red">BC'
            ),
        )
        self.assertEqual(
            '<mark class="user">A</mark>',
            kb_markup.strip_kb_highlights('<mark class="user">A</mark>'),
        )
        self.assertEqual(
            "A==高亮==", kb_markup.strip_kb_highlights("A==高亮==")
        )

    def test_roundtrip_lf_crlf_and_bom(self):
        for newline in ("\n", "\r\n"):
            original = (
                "---\n"
                "aliases: [测试]\n"
                "---\n\n"
                "目标段落，含 ==用户高亮== 与 "
                '<mark class="user">用户标签</mark>。 ^kb-test\n\n'
                "后文段落。\n"
            ).replace("\n", newline)
            for value in (original, "\ufeff" + original):
                rendered = ""
                # Rebuild against this exact original (BOM aware).
                rendered = value.replace(
                    "目标段落", kb_markup.render_kb_highlight("目标段落", "red")
                )
                block = kb_markup.render_callout(
                    "note",
                    "gen-roundtrip",
                    ["测试批注\n第二行"],
                    aside=True,
                    newline=newline,
                )
                rendered = kb_markup.insert_generated_block_after_anchor(
                    rendered, "kb-test", block, newline=newline
                )
                self.assertTrue(kb_markup.validate_roundtrip(value, rendered))
                self.assertEqual(
                    value.encode("utf-8"),
                    kb_markup.strip_generated(rendered).encode("utf-8"),
                )

    def test_rendering_twice_is_idempotent(self):
        for newline in ("\n", "\r\n"):
            first = rendered_note(newline)
            second = kb_markup.strip_generated(first)
            second = second.replace(
                "目标段落", kb_markup.render_kb_highlight("目标段落", "red")
            )
            block = kb_markup.render_callout(
                "note",
                "gen-roundtrip",
                ["测试批注\n第二行"],
                aside=True,
                newline=newline,
            )
            second = kb_markup.insert_generated_block_after_anchor(
                second, "kb-test", block, newline=newline
            )
            self.assertEqual(first, second)

    def test_list_with_standalone_anchor_stays_intact(self):
        note = "- 第一项\n- 第二项\n^kb-list\n\n后文。\n"
        block = kb_markup.render_callout(
            "note", "gen-list", ["列表批注"], newline="\n"
        )
        rendered = kb_markup.insert_generated_block_after_anchor(
            note, "kb-list", block, newline="\n"
        )
        self.assertIn("- 第二项\n^kb-list\n", rendered)
        self.assertLess(rendered.index("^kb-list"), rendered.index("列表批注"))
        self.assertEqual(note, kb_markup.strip_generated(rendered))
        self.assertTrue(kb_markup.validate_roundtrip(note, rendered))

    def test_unplaced_footer_separator_is_part_of_generated_block(self):
        for newline in ("\n", "\r\n"):
            note = "最后一段。\n".replace("\n", newline)
            block = kb_markup.render_callout(
                "note",
                "gen-unplaced",
                ["未定位批注"],
                title="未定位批注",
                folded=True,
                newline=newline,
            )
            rendered = note + newline + block + newline + newline
            self.assertTrue(kb_markup.validate_roundtrip(note, rendered))
            self.assertEqual(note, kb_markup.strip_generated(rendered))


class HighlightVerificationTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(dir=str(TEST_WORK_ROOT))
        self.root = Path(self._temporary.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()

    def tearDown(self):
        self._temporary.cleanup()

    def write_note(self, relative: str, text: str) -> Path:
        path = self.vault / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_verify(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            result = verify_cards.verify(
                self.vault,
                self.vault,
                verify_cards.DEFAULT_CARD_PREFIX,
                verify_cards.DEFAULT_ANCHOR_PREFIX,
                verify_cards.DEFAULT_LINK_LABEL,
            )
        return result, stdout.getvalue()

    def test_highlighted_source_verifies_and_wrong_quote_still_errors(self):
        self.write_note(
            "来源.md",
            '风湿热是<mark class="kb-hl kb-hl-red">A群乙型溶血性链球菌</mark>'
            "感染所致。 ^kb-hl\n",
        )
        quote = "风湿热是A群乙型溶血性链球菌感染所致。"
        self.write_note(
            "卡片.md",
            "> [!abstract]- 🔗 跨科因果链：高亮段落\n"
            '> - **【教学】**：“{}”（[[来源#^kb-hl|原书]]）\n'.format(quote),
        )
        result, output = self.run_verify()
        self.assertEqual(0, result, output)
        self.assertIn("错误数: 0", output)

        self.write_note(
            "卡片.md",
            "> [!abstract]- 🔗 跨科因果链：高亮段落\n"
            '> - **【教学】**：“风湿热是A群甲型溶血性链球菌感染所致。”'
            "（[[来源#^kb-hl|原书]]）\n",
        )
        result, output = self.run_verify()
        self.assertEqual(1, result, output)
        self.assertIn("引文不匹配", output)
        self.assertIn("错误数: 1", output)


class CrossLinkCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(dir=str(TEST_WORK_ROOT))
        self.root = Path(self._temporary.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self._generic_terms = set(cross_links.GENERIC_TERMS)

    def tearDown(self):
        cross_links.GENERIC_TERMS.clear()
        cross_links.GENERIC_TERMS.update(self._generic_terms)
        self._temporary.cleanup()

    def write_note(self, relative: str, text: str) -> Path:
        path = self.vault / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_cross_links(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = cross_links.main(list(args))
        return result, stdout.getvalue(), stderr.getvalue()

    def make_copd_target(self):
        self.write_note(
            "01_呼吸/慢阻肺管理.md",
            "---\naliases: [COPD]\n---\n# 慢阻肺管理\n原创目标笔记。\n",
        )

    def test_highlight_splitting_word_still_creates_link(self):
        self.make_copd_target()
        source = self.write_note(
            "02_记录/教学记录.md",
            '# 教学记录\nC<mark class="kb-hl kb-hl-red">OPD</mark> 的教学记录。\n',
        )
        before = source.read_bytes()
        result, output, error = self.run_cross_links(
            "--vault", str(self.vault), "--preview", "教学记录"
        )
        self.assertEqual(0, result, error + output)
        self.assertEqual(before, source.read_bytes())
        self.assertIn("[[慢阻肺管理|COPD]]", output)

    def test_generated_exam_callout_is_skipped_for_links(self):
        self.make_copd_target()
        self.write_note(
            "02_记录/教学记录.md",
            "# 教学记录\n\n"
            "> [!kb-exam|gen-exam-1]- 未定位批注\n"
            "> 真题干扰项 COPD 不得生成双链\n",
        )
        result, output, error = self.run_cross_links(
            "--vault", str(self.vault), "--preview", "教学记录"
        )
        self.assertEqual(0, result, error + output)
        self.assertNotIn("[[慢阻肺管理", output)

    def test_user_callout_is_still_analyzed(self):
        self.make_copd_target()
        self.write_note(
            "02_记录/教学记录.md",
            "# 教学记录\n\n"
            "> [!note] 用户批注\n"
            "> COPD 是用户自己写的说明\n",
        )
        result, output, error = self.run_cross_links(
            "--vault", str(self.vault), "--preview", "教学记录"
        )
        self.assertEqual(0, result, error + output)
        self.assertIn("[[慢阻肺管理|COPD]]", output)


if __name__ == "__main__":
    unittest.main()
