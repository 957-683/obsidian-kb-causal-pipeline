# -*- coding: utf-8 -*-
"""Standard-library regression tests for the v0.2 pipeline."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_WORK_ROOT = REPO_ROOT / "build" / "test-work"
TEST_WORK_ROOT.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(REPO_ROOT))
from scripts import apply_cards  # noqa: E402
from scripts import build_cross_links as cross_links  # noqa: E402
from scripts import scan_latex_bugs, scan_ocr_bugs  # noqa: E402
from scripts import verify_causal_cards as verify_cards  # noqa: E402


CARD_PREFIX = verify_cards.DEFAULT_CARD_PREFIX


def card(title: str, *bullets: str) -> str:
    return "\n".join([CARD_PREFIX + title, *bullets]) + "\n"


def bullet(quote: str, target: str, anchor: str, label: str = "教学机制") -> str:
    return '> - **【{}】**：“{}”（[[{}#^{}|原书]]）'.format(
        label, quote, target, anchor
    )


class RepoTestCase(unittest.TestCase):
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

    def run_cross_links(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = cross_links.main(list(args))
        return result, stdout.getvalue(), stderr.getvalue()

    def run_apply(self, *args):
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "apply_cards.py"), *args],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            check=False,
        )


class VerifyCausalCardsTests(RepoTestCase):
    def test_omitted_negation_warns_with_side_by_side_text(self):
        self.write_note(
            "来源.md",
            "在甲条件下指标上升，但不适用于乙条件，随后仍需复核。 ^kb-neg\n",
        )
        self.write_note(
            "卡片.md",
            card(
                "省略否定词复核",
                bullet("在甲条件下指标上升，…随后仍需复核。", "来源", "kb-neg"),
            ),
        )
        result, output = self.run_verify()
        self.assertEqual(0, result, output)
        self.assertIn("WARNING", output)
        self.assertIn("疑似省略否定/限定词，需人工复核", output)
        self.assertIn("完整原句", output)
        self.assertIn("卡片引文", output)
        self.assertIn("但不适用于乙条件", output)
        self.assertRegex(output, r"WARNING[^\n]*(?:总数|数量)?[^\n]*1")

        self.write_note(
            "完整引文卡片.md",
            card(
                "保留否定词",
                bullet(
                    "在甲条件下指标上升，但不适用于乙条件，随后仍需复核。",
                    "来源",
                    "kb-neg",
                ),
            ),
        )
        result, full_output = self.run_verify()
        self.assertEqual(0, result, full_output)
        self.assertRegex(full_output, r"WARNING[^\n]*(?:总数|数量)?[^\n]*1")

    def test_out_of_order_fragments_are_an_error(self):
        self.write_note(
            "来源.md", "第一段甲，第二段乙，第三段丙。 ^kb-order\n"
        )
        self.write_note(
            "卡片.md",
            card(
                "乱序拼接",
                bullet("第二段乙，……第一段甲，", "来源", "kb-order"),
            ),
        )
        result, output = self.run_verify()
        self.assertEqual(1, result, output)
        self.assertIn("顺序", output)
        self.assertIn("错误数: 1", output)

    def test_leading_and_trailing_omitted_qualifiers_warn(self):
        self.write_note(
            "前省略.md", "不宜用于甲条件，随后讨论乙条件。 ^kb-leading\n"
        )
        self.write_note(
            "后省略.md", "随后讨论乙条件，除非满足甲条件。 ^kb-trailing\n"
        )
        self.write_note(
            "卡片.md",
            card(
                "首尾省略复核",
                bullet("…随后讨论乙条件。", "前省略", "kb-leading"),
                bullet("随后讨论乙条件，…", "后省略", "kb-trailing"),
            ),
        )
        result, output = self.run_verify()
        self.assertEqual(0, result, output)
        self.assertIn("WARNING 总数: 2", output)
        self.assertIn("不宜", output)
        self.assertIn("除非", output)

    def test_scientific_notation_does_not_hide_real_anchor(self):
        self.write_note(
            "来源.md", "计数写法 10^9/L 后仍是一句原创教学文本。 ^kb-science\n"
        )
        self.write_note(
            "卡片.md",
            card(
                "科学计数法",
                bullet(
                    "计数写法 10^9/L 后仍是一句原创教学文本。",
                    "来源",
                    "kb-science",
                ),
            ),
        )
        result, output = self.run_verify()
        self.assertEqual(0, result, output)
        self.assertNotIn("锚点缺失", output)

    def test_multiline_paragraph_and_standalone_list_anchor(self):
        self.write_note(
            "生理.md",
            "第一段说明心脏泵血，\n第二句说明肺循环回流。 ^kb-multi\n",
        )
        self.write_note(
            "病理.md",
            "- 第一项说明液体移动\n- 第二项说明组织间隙\n^kb-list\n",
        )
        self.write_note(
            "内科.md",
            "1. 第一拍说明教学顺序\n2. 第二拍说明教学观察\n^kb-ordered\n",
        )
        self.write_note(
            "卡片.md",
            card(
                "多行与列表",
                bullet("第一段说明心脏泵血，…第二句说明肺循环回流。", "生理", "kb-multi"),
                bullet("第一项说明液体移动…第二项说明组织间隙", "病理", "kb-list"),
                bullet("第一拍说明教学顺序…第二拍说明教学观察", "内科", "kb-ordered"),
            ),
        )
        result, output = self.run_verify()
        self.assertEqual(0, result, output)

    def test_trash_is_ignored_and_relative_path_disambiguates(self):
        self.write_note("领域甲/总论.md", "甲目录原创句。 ^kb-one\n")
        for ignored in (".trash", ".obsidian", ".git", "build", "temp_old"):
            self.write_note(
                "{}/总论.md".format(ignored), "忽略目录旧句。 ^kb-one\n"
            )
        self.write_note(
            ".trash/旧卡片.md",
            card("回收站旧卡片", "> 无法解析且必须被忽略的旧内容"),
        )
        card_path = self.write_note(
            "卡片.md", card("回收站隔离", bullet("甲目录原创句。", "总论", "kb-one"))
        )
        result, output = self.run_verify()
        self.assertEqual(0, result, output)

        self.write_note("领域乙/总论.md", "乙目录原创句。 ^kb-two\n")
        card_path.write_text(
            card(
                "路径消歧",
                bullet("甲目录原创句。", "领域甲/总论", "kb-one"),
            ),
            encoding="utf-8",
        )
        result, output = self.run_verify()
        self.assertEqual(0, result, output)

        card_path.write_text(
            card("同名仍歧义", bullet("甲目录原创句。", "总论", "kb-one")),
            encoding="utf-8",
        )
        result, output = self.run_verify()
        self.assertEqual(1, result, output)
        self.assertIn("目标笔记无法唯一定位", output)

    def test_explicit_non_source_notes_are_allowed(self):
        self.write_note("来源.md", "一句原创教学文本。 ^kb-note\n")
        text = card(
            "备注放行",
            bullet("一句原创教学文本。", "来源", "kb-note"),
        )
        text = text.rstrip("\n") + (
            "\n> - **【个人备注】**：这是非原文辅助说明。"
            "\n> - **【非原文说明】**：关系仍需人工复核。\n"
        )
        self.write_note("卡片.md", text)
        result, output = self.run_verify()
        self.assertEqual(0, result, output)
        self.assertIn(
            "文字核对通过（0 错链 / 0 引文偏差；医学语义、否定限定与卡片标题仍需人工/异源模型复核）",
            output,
        )


class CrossLinkTests(RepoTestCase):
    def test_uppercase_copd_links_and_default_is_dry_run(self):
        self.write_note(
            "01_呼吸/慢阻肺管理.md",
            "---\naliases: [COPD]\n---\n# 慢阻肺管理\n原创目标笔记。\n",
        )
        source = self.write_note(
            "02_康复/呼吸康复.md", "# 呼吸康复\nCOPD 的教学记录。\n"
        )
        before = source.read_bytes()
        result, output, error = self.run_cross_links(
            "--vault", str(self.vault), "--preview", "呼吸康复"
        )
        self.assertEqual(0, result, error + output)
        self.assertEqual(before, source.read_bytes())
        self.assertIn("DRY-RUN", output)
        self.assertIn("COPD", output)
        self.assertIn("[[慢阻肺管理|COPD]]", output)
        self.assertIn("可能相关（仅按关键词匹配）", output)

    def test_ambiguous_ms_is_skipped_with_diagnostic(self):
        self.write_note(
            "01_神经/多发性硬化.md",
            "---\naliases: [MS]\n---\n# 多发性硬化\n原创目标笔记。\n",
        )
        source = self.write_note("02_记录/教学记录.md", "MS 需要人工判断。\n")
        before = source.read_bytes()
        result, output, error = self.run_cross_links(
            "--vault", str(self.vault), "--preview", "教学记录"
        )
        self.assertEqual(0, result, error + output)
        self.assertEqual(before, source.read_bytes())
        self.assertIn("发现歧义缩写，跳过自动连接", output)
        self.assertIn("MS", output)
        self.assertNotIn("|MS]]", output)

    def test_blocked_pair_prevents_substring_false_link(self):
        self.write_note("01_心血管/高血压.md", "# 高血压\n原创目标笔记。\n")
        source = self.write_note(
            "02_消化/门静脉高血压症.md", "门静脉高血压症是原创教学示例。\n"
        )
        config = self.root / "blocked.yaml"
        config.write_text(
            'blocked_pairs: "门静脉高血压症>高血压"\n', encoding="utf-8"
        )
        before = source.read_bytes()
        result, output, error = self.run_cross_links(
            "--vault",
            str(self.vault),
            "--config",
            str(config),
            "--preview",
            "门静脉高血压症",
        )
        self.assertEqual(0, result, error + output)
        self.assertEqual(before, source.read_bytes())
        self.assertNotIn("[[高血压", output)

    def test_keep_terms_restores_a_builtin_generic_term(self):
        self.write_note("01_病理/感染.md", "# 感染\n原创目标笔记。\n")
        self.write_note("02_内科/教学记录.md", "感染一词用于配置回归测试。\n")
        config = self.root / "keep.yaml"
        config.write_text('keep_terms: "感染"\n', encoding="utf-8")
        result, output, error = self.run_cross_links(
            "--vault",
            str(self.vault),
            "--config",
            str(config),
            "--preview",
            "教学记录",
        )
        self.assertEqual(0, result, error + output)
        self.assertIn("[[感染|感染]]", output)


class ApplyCardsTests(RepoTestCase):
    def make_draft(self, quote="一句原创教学文本。"):
        return {
            "card_note": "02_卡片/存放",
            "cards": [
                {
                    "title": "原创教学草稿",
                    "relation": "explicit_association",
                    "mechanism": "仅在教学示例中记录同向关系，条件仍需复核。",
                    "bullets": [
                        {
                            "source_note": "01_来源/机制",
                            "label": "教学关联",
                            "quote": quote,
                            "anchor": "kb-apply-1",
                        }
                    ],
                    "warnings": [],
                }
            ],
            "abstain_reason": "",
        }

    def prepare_draft_vault(self):
        self.write_note("01_来源/机制.md", "一句原创教学文本。 ^kb-apply-1\n")
        destination = self.write_note("02_卡片/存放.md", "# 卡片存放\n")
        draft_path = self.root / "draft.json"
        draft_path.write_text(
            json.dumps(self.make_draft(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return destination, draft_path

    def test_dry_run_then_backup_atomic_write_and_post_verify(self):
        destination, draft_path = self.prepare_draft_vault()
        before = destination.read_bytes()
        common = (
            "--vault",
            str(self.vault),
            "--draft",
            str(draft_path),
        )
        dry = self.run_apply(*common)
        self.assertEqual(0, dry.returncode, dry.stdout + dry.stderr)
        self.assertIn("DRY-RUN", dry.stdout)
        self.assertIn("插入位置", dry.stdout)
        self.assertIn("@@", dry.stdout)
        self.assertEqual(before, destination.read_bytes())
        self.assertFalse(Path(str(destination) + ".bak").exists())

        applied = self.run_apply(*common, "--apply")
        self.assertEqual(0, applied.returncode, applied.stdout + applied.stderr)
        self.assertIn("写后复验通过", applied.stdout)
        self.assertIn("跨科因果链：原创教学草稿", destination.read_text(encoding="utf-8"))
        backup = Path(str(destination) + ".bak")
        self.assertEqual(before, backup.read_bytes())
        self.assertEqual([], list(destination.parent.glob(".apply-cards-*.tmp")))

    def test_add_anchor_is_dry_run_by_default_and_verifies_after_apply(self):
        source = self.write_note("来源.md", "需要锚点的原创教学句。\n")
        self.write_note(
            "卡片.md",
            card("等待锚点", bullet("需要锚点的原创教学句。", "来源", "kb-new")),
        )
        before = source.read_bytes()
        common = (
            "--vault",
            str(self.vault),
            "--add-anchor",
            "--note",
            "来源",
            "--line",
            "1",
            "--anchor-id",
            "kb-new",
        )
        dry = self.run_apply(*common)
        self.assertEqual(0, dry.returncode, dry.stdout + dry.stderr)
        self.assertEqual(before, source.read_bytes())
        self.assertFalse(Path(str(source) + ".bak").exists())

        applied = self.run_apply(*common, "--apply")
        self.assertEqual(0, applied.returncode, applied.stdout + applied.stderr)
        self.assertIn("需要锚点的原创教学句。 ^kb-new", source.read_text(encoding="utf-8"))
        self.assertEqual(before, Path(str(source) + ".bak").read_bytes())

    def test_failed_post_verify_points_to_rollback_backup(self):
        destination, draft_path = self.prepare_draft_vault()
        draft_path.write_text(
            json.dumps(self.make_draft("并不存在的引文。"), ensure_ascii=False),
            encoding="utf-8",
        )
        applied = self.run_apply(
            "--vault",
            str(self.vault),
            "--draft",
            str(draft_path),
            "--apply",
        )
        self.assertEqual(1, applied.returncode, applied.stdout + applied.stderr)
        self.assertIn("回滚", applied.stderr)
        self.assertTrue(Path(str(destination) + ".bak").is_file())

    def test_schema_rejects_undefined_fields(self):
        draft = self.make_draft()
        draft["cards"][0]["bullets"][0]["evidence_note"] = "新 Schema 不允许的字段"
        with self.assertRaises(apply_cards.DraftError):
            apply_cards.validate_draft(draft)

        legacy = self.make_draft()
        legacy["target_note"] = legacy.pop("card_note")
        with self.assertRaises(apply_cards.DraftError):
            apply_cards.validate_draft(legacy)

    def test_bare_note_names_resolve_globally_and_must_be_unique(self):
        expected = self.write_note("01_来源/来源.md", "一句原创教学文本。 ^kb-apply-1\n")
        self.write_note("02_卡片/存放.md", "# 卡片存放\n")
        self.assertEqual(
            expected.resolve(), apply_cards.resolve_note(self.vault, "来源").resolve()
        )
        self.write_note(".trash/来源.md", "回收站不参与消歧。\n")
        self.assertEqual(
            expected.resolve(), apply_cards.resolve_note(self.vault, "来源").resolve()
        )
        self.write_note("03_重复/来源.md", "同名真实笔记。\n")
        with self.assertRaises(apply_cards.DraftError):
            apply_cards.resolve_note(self.vault, "来源")


class OcrScanTests(RepoTestCase):
    def test_new_ocr_rules_and_manual_numeric_checklist(self):
        self.write_note(
            "教学.md",
            "计数写作 10°/L。\n剂量写作 0.5rng。\n"
            "异常参考范围 35~5.5mmol/L。\n正常参考范围 3.5～5.5mmol/L。\n",
        )
        output = self.root / "ocr.md"
        stats, result, errors = scan_ocr_bugs.scan(self.vault, output)
        self.assertEqual([], errors)
        self.assertGreaterEqual(result["total"], 3)
        report = output.read_text(encoding="utf-8")
        self.assertIn(
            "本扫描仅覆盖规则型字符/格式异常；未检出不代表剂量、单位或医学数值正确",
            report,
        )
        self.assertIn("10°/L", report)
        self.assertIn("0.5rng", report)
        self.assertIn("35~5.5mmol/L", report)
        self.assertIn("人工数值核对清单", report)
        self.assertEqual(1, stats.get("degree_unit_findings"))
        self.assertEqual(1, stats.get("rng_findings"))
        self.assertEqual(1, stats.get("inverted_range_findings"))
        self.assertGreaterEqual(len(stats.get("manual_review_entries", [])), 4)


class BundledExamplesTests(unittest.TestCase):
    def test_examples_verify_and_have_no_latex_findings(self):
        examples = REPO_ROOT / "examples"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            result = verify_cards.verify(
                examples,
                examples,
                verify_cards.DEFAULT_CARD_PREFIX,
                verify_cards.DEFAULT_ANCHOR_PREFIX,
                verify_cards.DEFAULT_LINK_LABEL,
            )
        self.assertEqual(0, result, stdout.getvalue())
        findings = []
        for path in scan_latex_bugs.iter_markdown_files(examples):
            findings.extend(scan_latex_bugs.scan_file(path, examples))
        self.assertEqual([], findings)

    def test_examples_generate_real_cross_directory_links_without_writes(self):
        examples = REPO_ROOT / "examples"
        before = {
            path: path.read_bytes() for path in examples.rglob("*.md")
        }
        stdout = io.StringIO()
        stderr = io.StringIO()
        generic_terms = set(cross_links.GENERIC_TERMS)
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = cross_links.main(["--vault", str(examples)])
        finally:
            cross_links.GENERIC_TERMS.clear()
            cross_links.GENERIC_TERMS.update(generic_terms)
        output = stdout.getvalue()
        self.assertEqual(0, result, stderr.getvalue() + output)
        match = re.search(r"生成跨科链接：(\d+) 条", output)
        self.assertIsNotNone(match, output)
        self.assertGreater(int(match.group(1)), 0, output)
        self.assertEqual(
            before, {path: path.read_bytes() for path in examples.rglob("*.md")}
        )


if __name__ == "__main__":
    unittest.main()
