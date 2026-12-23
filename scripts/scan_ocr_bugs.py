#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
只读扫描 OCR/转换流程产出的 Markdown，输出分类体检报告。

用法：
  python scripts/scan_ocr_bugs.py --root examples --output /tmp/ocr_report.md

本脚本不会修改任何被扫描的 .md 文件；唯一写入目标是报告文件。
"""

from __future__ import print_function

import argparse
import datetime
import html
import io
import os
import re
import sys
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from decimal import Decimal
from pathlib import Path


DEFAULT_ROOT = Path(".")
DEFAULT_OUTPUT = Path("ocr_anomalies_report.md")
REPORT_WARNING = (
    u"本扫描仅覆盖规则型字符/格式异常；未检出不代表剂量、单位或医学数值正确"
)
SKIP_DIRS = {
    ".obsidian",
    ".trash",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
}

CATEGORY_INFO = (
    ("symbols", "1. 异常乱码符号"),
    ("abbreviations", "2. 常见医学英文缩写误识"),
    ("units", "3. 检验参考值/单位周边异常"),
    ("formula", "4. 破损的 LaTeX 公式"),
)
CATEGORY_TITLES = OrderedDict(CATEGORY_INFO)

GREEK_NAMES = (
    "alpha|beta|gamma|delta|varepsilon|epsilon|zeta|eta|theta|iota|"
    "kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|varphi|chi|psi|omega"
)

BAD_SYMBOL_CHARS = u"∇□■○\ufffd"
BAD_SYMBOL_RE = re.compile(u"[∇□■○\ufffd]")
HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*?)?/?>")

UNIT_PATTERN = r"(?:mg/24h|mmol/L|mg/L|g/L|mmHg|U/L|kPa|nm)"
UNIT_RE = re.compile(r"(?<![A-Za-z])" + UNIT_PATTERN + r"(?![A-Za-z])")
DEGREE_UNIT_RE = re.compile(
    r"(?<![\d.])\d+(?:\.\d+)?\s*°\s*/\s*L(?![A-Za-z])"
)
RNG_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:\d+(?:\.\d+)?\s*)?rng(?![A-Za-z0-9_])"
)
RNG_DOSE_CONTEXT_RE = re.compile(
    r"(?:dose|dosage|milligrams?|mg)\s*[:：=]?\s*$", re.IGNORECASE
)
REFERENCE_RANGE_RE = re.compile(
    r"(?<![\d.])(?P<first>\d+(?:\.\d+)?)\s*[~～]\s*"
    r"(?P<second>\d+(?:\.\d+)?)\s*(?P<unit>"
    + UNIT_PATTERN
    + r")(?![A-Za-z])"
)

IMMUNE_CONTEXT_RE = re.compile(
    r"免疫球蛋白|免疫反应|免疫|抗体|丙种球蛋白|γ球蛋白|"
    r"Ig[GAMED]|Ig[GAMED]4|I\s*g\s*[GAMED]"
)
CYTOKINE_CONTEXT_RE = re.compile(
    r"白介素|白细胞介素|细胞因子|干扰素|炎症|免疫|受体|抗体|IL-"
)

RE_GREEK_PREFIX = r"\\(%s)(?![A-Za-z])" % GREEK_NAMES
RE_REPEAT_GREEK = re.compile(
    r"\\(%s)\\\1(?![A-Za-z])" % GREEK_NAMES
)
RE_NESTED_GREEK = re.compile(
    r"\\(%s)_\\(%s)" % (GREEK_NAMES, GREEK_NAMES)
)
RE_MATHRM_AL = re.compile(r"\\mathrm\s*\{\s*a\s*l\s*\}")


class Finding(object):
    __slots__ = (
        "category",
        "grade",
        "subtype",
        "path",
        "line",
        "start",
        "end",
        "snippet",
        "sentence",
        "suggestion",
        "tags",
    )

    def __init__(
        self,
        category,
        grade,
        subtype,
        path,
        line,
        start,
        end,
        snippet,
        sentence,
        suggestion="",
        tags=(),
    ):
        self.category = category
        self.grade = grade
        self.subtype = subtype
        self.path = path
        self.line = line
        self.start = start
        self.end = end
        self.snippet = snippet
        self.sentence = sentence
        self.suggestion = suggestion
        self.tags = tuple(tags)

    def sort_key(self):
        return (
            self.path.lower(),
            self.line,
            self.start,
            self.category,
            self.subtype,
        )


def configure_stdout():
    """避免 Windows 控制台编码导致日志失败；报告本身始终写 UTF-8。"""
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def is_cjk(ch):
    if not ch:
        return False
    cp = ord(ch)
    return (
        0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0x20000 <= cp <= 0x2FA1F
    )


def is_punctuation_or_symbol(ch):
    if not ch:
        return False
    if unicodedata.category(ch).startswith("P"):
        return True
    if ch in u"、。，；：！？（）【】《》〈〉「」『』〔〕…—～·":
        return True
    return ch in u"+-=<>/\\|~^`$#%&*@"


def mask_inline_code(line):
    """
    屏蔽成对的行内代码（保留反引号本身，以免影响列号）。
    未配对的反引号保留下来，交给符号扫描器报告。
    """
    chars = list(line)
    spans = 0
    i = 0
    n = len(line)
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        run_len = j - i
        k = j
        close_start = -1
        close_end = -1
        while k < n:
            if line[k] != "`":
                k += 1
                continue
            e = k
            while e < n and line[e] == "`":
                e += 1
            if e - k == run_len:
                close_start = k
                close_end = e
                break
            k = e
        if close_start != -1:
            for p in range(i, close_end):
                chars[p] = " "
            spans += 1
            i = close_end
        else:
            i = j
    return "".join(chars), spans


def mask_embeds_and_html(s):
    def blank(match):
        return " " * len(match.group(0))

    s = re.sub(r"!\[\[.*?\]\]", blank, s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", blank, s)
    s = HTML_TAG_RE.sub(blank, s)
    return s


def mask_line_content(line):
    s, spans = mask_inline_code(line)
    s = mask_embeds_and_html(s)
    return s, spans


def prepare_document(lines):
    """
    屏蔽 YAML 区与围栏代码块；对其余行屏蔽行内代码、图片嵌入和 HTML 标签。
    所有屏蔽都用等长空格，便于报告仍使用原始行号/列号。
    """
    masked = [""] * len(lines)
    stats = Counter()
    yaml_end = 0

    if lines and lines[0].lstrip(u"\ufeff").strip() == "---":
        yaml_end = 1
        while yaml_end < len(lines):
            yaml_end += 1
            if lines[yaml_end - 1].strip() in ("---", "..."):
                break

    for idx in range(yaml_end):
        masked[idx] = " " * len(lines[idx])
    stats["yaml_lines"] = yaml_end

    in_fence = False
    fence_char = ""
    fence_len = 0

    for idx in range(yaml_end, len(lines)):
        line = lines[idx]
        if in_fence:
            masked[idx] = " " * len(line)
            stats["code_lines"] += 1
            close = re.match(r"^[ \t]{0,3}(`+|~+)[ \t]*$", line)
            if (
                close
                and close.group(1)[0] == fence_char
                and len(close.group(1)) >= fence_len
            ):
                in_fence = False
            continue

        opening = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})", line)
        if opening:
            token = opening.group(1)
            in_fence = True
            fence_char = token[0]
            fence_len = len(token)
            masked[idx] = " " * len(line)
            stats["code_lines"] += 1
            continue

        s, spans = mask_line_content(line)
        masked[idx] = s
        stats["inline_code_spans"] += spans
        stats["image_embeds"] += len(re.findall(r"!\[\[.*?\]\]", line))
        stats["image_embeds"] += len(re.findall(r"!\[[^\]]*\]\([^)]*\)", line))

    return masked, stats


def next_dollar_run(s, start, min_run=1):
    i = start
    n = len(s)
    while i < n:
        if s[i] != "$":
            i += 1
            continue
        backslashes = 0
        k = i - 1
        while k >= 0 and s[k] == "\\":
            backslashes += 1
            k -= 1
        if backslashes % 2 == 1:
            i += 1
            continue
        j = i
        while j < n and s[j] == "$":
            j += 1
        run_len = j - i
        if run_len >= min_run:
            return i, run_len
        i = j
    return None


def parse_math(masked_lines):
    """
    按行解析行内 $...$；按文档解析可跨行的 $$...$$。

    返回：
      segments: 已闭合的公式段
      unclosed: 未闭合的定界符（$ 或 $$）
    """
    segments = []
    unclosed = []
    display = None

    for line_no, s in enumerate(masked_lines, 1):
        pos = 0
        while pos < len(s):
            if display is not None:
                token = next_dollar_run(s, pos, 2)
                if token is None:
                    display["parts"].append(s[pos:])
                    pos = len(s)
                    break
                j, _run = token
                display["parts"].append(s[pos:j])
                text = "\n".join(display["parts"])
                segments.append(
                    {
                        "line": display["line"],
                        "col": display["col"],
                        "text": text,
                        "end_line": line_no,
                        "end_col": j + 2,
                        "display": True,
                    }
                )
                display = None
                pos = j + 2
                continue

            token = next_dollar_run(s, pos, 1)
            if token is None:
                break
            j, run_len = token

            if run_len >= 2:
                close = next_dollar_run(s, j + 2, 2)
                if close is not None:
                    k, _close_run = close
                    segments.append(
                        {
                            "line": line_no,
                            "col": j,
                            "text": s[j + 2 : k],
                            "end_line": line_no,
                            "end_col": k + 2,
                            "display": True,
                        }
                    )
                    pos = k + 2
                else:
                    display = {
                        "line": line_no,
                        "col": j,
                        "parts": [s[j + 2 :]],
                    }
                    pos = len(s)
                    break
            else:
                close = next_dollar_run(s, j + 1, 1)
                if close is None:
                    unclosed.append({"line": line_no, "col": j, "delim": "$"})
                    pos = len(s)
                    break
                k, _close_run = close
                segments.append(
                    {
                        "line": line_no,
                        "col": j,
                        "text": s[j + 1 : k],
                        "end_line": line_no,
                        "end_col": k + 1,
                        "display": False,
                    }
                )
                pos = k + 1

    if display is not None:
        unclosed.append(
            {"line": display["line"], "col": display["col"], "delim": "$$"}
        )

    return segments, unclosed


def build_math_ranges(segments, masked_lines):
    ranges = defaultdict(list)
    for segment in segments:
        sl = segment["line"]
        el = segment["end_line"]
        sc = segment["col"]
        ec = segment["end_col"]
        if sl == el:
            ranges[sl].append((sc, ec))
        else:
            ranges[sl].append((sc, len(masked_lines[sl - 1])))
            for line_no in range(sl + 1, el):
                ranges[line_no].append((0, len(masked_lines[line_no - 1])))
            ranges[el].append((0, ec))
    return ranges


def position_in_math(math_ranges, line_no, pos):
    for start, end in math_ranges.get(line_no, ()):
        if start <= pos < end:
            return True
    return False


def compact_formula(text):
    text = re.sub(
        r"\\(?:mathbf|mathrm|mathit|mathsf|mathtt|mathcal|mathbb|mathfrak|"
        r"boldsymbol|bm|bf|it|rm|sf|tt|text|operatorname|scriptstyle|"
        r"scriptscriptstyle)\b",
        "",
        text,
    )
    text = re.sub(r"\s+", "", text)
    return text.replace("{", "").replace("}", "")


def formula_garble_tags(text):
    tags = []
    if "\\nabla" in text:
        tags.append("\\nabla")
    if RE_MATHRM_AL.search(text):
        tags.append("\\mathrm{al}")

    compact = compact_formula(text)
    if RE_REPEAT_GREEK.search(compact):
        tags.append("重复希腊字母命令")
    if RE_NESTED_GREEK.search(compact):
        tags.append("下标嵌套希腊字母")

    bad = BAD_SYMBOL_RE.search(text)
    if bad:
        tags.append("公式内异常符号" + bad.group(0))
    return tags


def is_legitimate_delta(line, pos):
    """
    识别本语料中合法的 Δ 用法：
      ΔG/ΔP/ΔV/ΔH/ΔE° 等热力学/差值变量；
      Δ<sup>5</sup> 等双键位置/类固醇编号；
      “Δ 表示/Δ 编码”等说明性用法。
    """
    rest = line[pos + 1 :]
    if not rest:
        return False
    nxt = rest[0]
    if nxt in "GPVHUSTFE":
        return True
    if rest.startswith("pH"):
        return True
    if rest[:5].lower().startswith("<sup>"):
        return True
    if nxt in "^_°′'":
        return True
    if nxt.isdigit():
        return True
    if re.match(u"\\s*(?:表示|编码|命名|命名法|双键|碳原子)", rest):
        return True
    return False


def context_has(line, start, end, pattern, radius=120):
    left = max(0, start - radius)
    right = min(len(line), end + radius)
    return pattern.search(line[left:right]) is not None


def has_adjacent_cjk_or_punct(line, start, end):
    prev_ch = line[start - 1] if start > 0 else ""
    next_ch = line[end] if end < len(line) else ""
    return (
        is_cjk(prev_ch)
        or is_cjk(next_ch)
        or is_punctuation_or_symbol(prev_ch)
        or is_punctuation_or_symbol(next_ch)
    )


def add_abbreviation_candidate(
    candidates,
    start,
    end,
    snippet,
    suggestion,
    subtype,
    priority=10,
):
    candidates.append(
        {
            "start": start,
            "end": end,
            "snippet": snippet,
            "suggestion": suggestion,
            "subtype": subtype,
            "priority": priority,
        }
    )


def detect_abbreviation_candidates(line):
    candidates = []

    # 免疫球蛋白：强信号写法，如 lgG、JgA、1gM。
    re_ig_bound = re.compile(
        r"(?<![A-Za-z])([lJ1])g([GAMED])(?![A-Za-z])"
    )
    for match in re_ig_bound.finditer(line):
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            "Ig" + match.group(2),
            "免疫球蛋白 Ig 类别误识",
            priority=50,
        )

    # 允许字母被拆开的版本，例如 HBclgG、J g A；同时覆盖前一种写法。
    re_ig_spaced = re.compile(r"([lJ1])\s*g\s*([GAMED])(?![A-Za-z])")
    for match in re_ig_spaced.finditer(line):
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            "Ig" + match.group(2),
            "免疫球蛋白 Ig 类别误识",
            priority=40,
        )

    # LaTeX 分组把字母拆开的同类写法，例如 “\mathrm{l g}\mathrm{A}”。
    re_ig_loose = re.compile(
        r"([lJ1])(?:(?:\s)|(?:\})|(?:\{)|(?:\\mathrm\s*\{))*"
        r"g(?:(?:\s)|(?:\})|(?:\{)|(?:\\mathrm\s*\{))*([GAMED])"
    )
    for match in re_ig_loose.finditer(line):
        if not context_has(
            line, match.start(), match.end(), IMMUNE_CONTEXT_RE
        ):
            continue
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            "Ig" + match.group(2),
            "免疫球蛋白 Ig 类别误识",
            priority=35,
        )

    # I 被吞掉，只剩 gD、gM 等；必须结合免疫语境，且前面不是 I 或普通字母。
    re_ig_missing = re.compile(r"(?<![A-Za-z0-9])g\s*([GAMED])(?![A-Za-z])")
    for match in re_ig_missing.finditer(line):
        if not context_has(
            line, match.start(), match.end(), IMMUNE_CONTEXT_RE
        ):
            continue
        p = match.start() - 1
        while p >= 0 and line[p].isspace():
            p -= 1
        prev_ch = line[p] if p >= 0 else ""
        if prev_ch == "I":
            continue
        if prev_ch and (prev_ch.isalnum() or is_cjk(prev_ch)):
            continue
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            "Ig" + match.group(1),
            "免疫球蛋白 Ig 类别误识",
            priority=30,
        )

    # 白介素：白介素(Ⅱ)、白介素（ⅡL）、ⅡL-n 等。
    re_roman_phrase = re.compile(
        u"白介素\\s*[（(]\\s*ⅡL?\\s*[）)]"
    )
    for match in re_roman_phrase.finditer(line):
        phrase = match.group(0)
        if u"ⅡL" in phrase:
            suggestion = phrase.replace(u"ⅡL", "IL", 1)
        else:
            suggestion = phrase.replace(u"Ⅱ", "IL", 1)
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            phrase,
            suggestion,
            "白介素（IL）相关误识",
            priority=80,
        )

    re_roman_l = re.compile(u"ⅡL(?:C\\d*|D)?(?:-\\d+[A-Za-z]?)?")
    for match in re_roman_l.finditer(line):
        snippet = match.group(0)
        if snippet.startswith(u"ⅡLC") or snippet == u"ⅡLD":
            subtype = u"其他 I→Ⅱ 误识（ILC/ILD）"
        else:
            subtype = u"白介素（IL）相关误识"
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            snippet,
            snippet.replace(u"Ⅱ", "I", 1),
            subtype,
            priority=60,
        )

    # Ⅱ-n、Ⅱ-1β：只有细胞因子/免疫语境才报，避免把普通罗马数字编号当 IL。
    re_roman_num = re.compile(u"Ⅱ-\\d+(?:β)?")
    for match in re_roman_num.finditer(line):
        if not context_has(
            line, match.start(), match.end(), CYTOKINE_CONTEXT_RE
        ):
            continue
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            match.group(0).replace(u"Ⅱ", "IL", 1),
            "白介素（IL）相关误识",
            priority=40,
        )

    # Ⅱ 等细胞因子、Ⅱ 等炎症因子。
    re_roman_standalone = re.compile(u"Ⅱ(?=等(?:细胞因子|炎症因子|介质))")
    for match in re_roman_standalone.finditer(line):
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            "IL",
            "白介素（IL）相关误识",
            priority=40,
        )

    # 漏掉 I 的 L-1β、L-1、L-2、L-6、L-8、L-10。
    re_l_num = re.compile(
        r"(?<![A-Za-z0-9Ⅱ])L-(?:1β?|2|6|8|10)(?![A-Za-z0-9])"
    )
    for match in re_l_num.finditer(line):
        if not has_adjacent_cjk_or_punct(
            line, match.start(), match.end()
        ):
            continue
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            "I" + match.group(0),
            "白介素（IL）相关误识",
            priority=50,
        )

    # 其他常见的 I→l/1、O→0 误识。
    re_other = re.compile(
        r"(?<![A-Za-z0-9])"
        r"(lCU|lFN|lDL|lCAM|lC50|1CU|1FN|1DL|1CAM|1C50|C0PD)"
        r"(?![A-Za-z0-9])"
    )
    other_map = {
        "lCU": "ICU",
        "1CU": "ICU",
        "lFN": "IFN",
        "1FN": "IFN",
        "lDL": "LDL",
        "1DL": "LDL",
        "lCAM": "ICAM",
        "1CAM": "ICAM",
        "lC50": "IC50",
        "1C50": "IC50",
        "C0PD": "COPD",
    }
    for match in re_other.finditer(line):
        add_abbreviation_candidate(
            candidates,
            match.start(),
            match.end(),
            match.group(0),
            other_map[match.group(0)],
            "其他常见 I/l/1/O/0 误识",
            priority=30,
        )

    # 同一个位置可能有多个规则命中，只保留覆盖更长、优先级更高的那个。
    candidates.sort(
        key=lambda c: (c["start"], -(c["end"] - c["start"]), -c["priority"])
    )
    kept = []
    for cand in candidates:
        overlap = False
        for existing in kept:
            if not (
                cand["end"] <= existing["start"]
                or cand["start"] >= existing["end"]
            ):
                overlap = True
                break
        if not overlap:
            kept.append(cand)
    return sorted(kept, key=lambda c: c["start"])


def unit_issue(line, start, end):
    """
    检查单位前后紧邻的可疑字符/残缺比较式。
    返回原因或 None。
    """
    left = line[max(0, start - 8) : start]
    right = line[end : end + 8]

    near = left[-4:] + right[:4]
    found_bad = [ch for ch in near if ch in BAD_SYMBOL_CHARS or ch == u"Δ"]
    if found_bad:
        return u"单位附近异常符号 " + u"".join(sorted(set(found_bad)))

    context = left + line[start:end] + right
    if re.search(r"<>|><|<<|>>", context):
        return u"比较表达式符号残缺/重复"

    if re.search(r"[<>]\s*$", left):
        return u"比较符后直接接单位，缺少数值"

    after = right.lstrip()
    if after.startswith("<") or after.startswith(">"):
        tail = after[1:].lstrip()
        if tail == "" or is_punctuation_or_symbol(tail[0]):
            return u"比较符后缺少数值"

    return None


def is_rng_candidate(line, match):
    """数值后的 rng 直接命中；裸 rng 仅在中文、剂量或独立 token 语境命中。"""
    snippet = match.group(0)
    if any(ch.isdigit() for ch in snippet):
        return True
    context = line[: match.start()] + line[match.end() :]
    if any(is_cjk(ch) for ch in context):
        return True
    if RNG_DOSE_CONTEXT_RE.search(line[: match.start()]):
        return True
    return re.search(r"[A-Za-z]", context) is None


def add_manual_review(
    entries, path, line_no, original, reason
):
    """按源文件行聚合核对原因，同一行同一原因只保留一次。"""
    key = (path, line_no)
    if key not in entries:
        entries[key] = {
            "path": path,
            "line": line_no,
            "text": clean_context(original),
            "reasons": [],
        }
    if reason not in entries[key]["reasons"]:
        entries[key]["reasons"].append(reason)


def extract_context(line, start, end):
    """
    正文按句提取“原句”；表格行按当前 <tr> 的单元格文本提取，避免输出整张表。
    """
    lower = line.lower()
    if "<tr" in lower and ("<td" in lower or "<th" in lower):
        tr_start = lower.rfind("<tr", 0, start + 1)
        if tr_start != -1:
            tr_end = lower.find("</tr>", end)
            if tr_end != -1:
                row = line[tr_start : tr_end + 5]
                row = re.sub(
                    r"</t[dh]>", u" ｜ ", row, flags=re.IGNORECASE
                )
                return clean_context(row)

    left_boundary = 0
    for p in range(start - 1, -1, -1):
        if line[p] in u"。！？":
            left_boundary = p + 1
            break

    right_boundary = len(line)
    for p in range(end, len(line)):
        if line[p] in u"。！？":
            right_boundary = p + 1
            break

    sentence = line[left_boundary:right_boundary]
    return clean_context(sentence)


def clean_context(text):
    text = HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\r", " ").replace("\n", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def find_display_formula_context(lines, line_no):
    """
    独立公式块如果只有定界符 $$，就取最近的非空正文行作为“原句”上下文。
    line_no 为 1-based 的公式起始行。
    """
    i = line_no - 2
    while i >= 0:
        raw = lines[i].strip()
        if not raw or raw in ("$$", "$"):
            i -= 1
            continue
        if raw.startswith("$$") and raw.endswith("$$"):
            i -= 1
            continue
        if raw.startswith("\\") or raw.startswith("$"):
            i -= 1
            continue
        return clean_context(lines[i])

    i = line_no
    while i < len(lines):
        raw = lines[i].strip()
        if not raw or raw in ("$$", "$"):
            i += 1
            continue
        if raw.startswith("$$") and raw.endswith("$$"):
            i += 1
            continue
        if raw.startswith("\\") or raw.startswith("$"):
            i += 1
            continue
        return clean_context(lines[i])
    return ""


def md_code(text):
    text = text.replace("\r", " ").replace("\n", " ").strip()
    runs = re.findall(r"`+", text)
    max_run = max([len(r) for r in runs] + [0])
    fence = "`" * (max_run + 1)
    if text.startswith("`") or text.endswith("`"):
        return fence + " " + text + " " + fence
    return fence + text + fence


def format_finding(finding):
    return "- %s｜%d｜%s｜原句：%s" % (
        md_code(finding.path),
        finding.line,
        md_code(finding.snippet),
        finding.sentence,
    )


def write_report(
    findings,
    subject_counts,
    scan_stats,
    read_errors,
    output_path,
    root,
    subjects,
):
    findings = sorted(findings, key=lambda f: f.sort_key())
    counts = defaultdict(Counter)
    for f in findings:
        counts[f.category][f.grade] += 1

    category_totals = OrderedDict()
    for key, _title in CATEGORY_INFO:
        a = counts[key]["A"]
        b = counts[key]["B"]
        category_totals[key] = (a, b, a + b)

    grand_a = sum(v[0] for v in category_totals.values())
    grand_b = sum(v[1] for v in category_totals.values())
    grand_total = grand_a + grand_b

    lines = []
    lines.append(u"# OCR 错字与符号乱码只读体检报告")
    lines.append("")
    lines.append(u"> **%s**" % REPORT_WARNING)
    lines.append("")
    lines.append(
        u"- 扫描时间：%s"
        % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )
    lines.append(
        u"- 扫描根目录：%s" % md_code(str(root))
    )
    lines.append(u"- 扫描范围：%s" % ("、".join(subjects) if subjects else "目录内全部 Markdown"))
    lines.append(
        u"- 扫描文件：%d 个 .md；总行数：%d"
        % (scan_stats.get("files", 0), scan_stats.get("lines", 0))
    )
    lines.append(
        u"- 豁免：YAML/前置区 %d 行；围栏代码块 %d 行"
        % (
            scan_stats.get("yaml_lines", 0),
            scan_stats.get("code_lines", 0),
        )
    )
    lines.append(
        u"- 屏蔽：图片嵌入 %d 处；成对行内代码 %d 段"
        % (
            scan_stats.get("image_embeds", 0),
            scan_stats.get("inline_code_spans", 0),
        )
    )
    lines.append(
        u"- 只读声明：本次仅扫描并生成此报告；未修改任何被扫描的 .md 文件。"
    )
    lines.append("")
    lines.append(
        u"> 统计口径：按文件分别计数；全书 .md 与章节 .md 中重复出现的内容会分别命中。"
        u"一条记录代表一处命中；公式内乱码按公式段合并，未闭合定界符逐处计数。"
    )
    lines.append("")

    lines.append(u"## 学科文件分布")
    lines.append("")
    lines.append(u"| 学科 | .md 文件数 |")
    lines.append(u"| --- | ---: |")
    for subject, count in subject_counts.items():
        lines.append(u"| %s | %d |" % (subject, count))
    lines.append(u"| **合计** | **%d** |" % sum(subject_counts.values()))
    lines.append("")

    lines.append(u"## 分类统计汇总")
    lines.append("")
    lines.append(u"| 错误类型 | A 类 | B 类 | 合计 |")
    lines.append(u"| --- | ---: | ---: | ---: |")
    for key, title in CATEGORY_INFO:
        a, b, total = category_totals[key]
        lines.append(u"| %s | %d | %d | %d |" % (title, a, b, total))
    lines.append(
        u"| **合计** | **%d** | **%d** | **%d** |"
        % (grand_a, grand_b, grand_total)
    )
    lines.append("")
    lines.append(
        u"- **A 类**：100% 确定的机械错字/符号损坏，替换值可由固定上下文确定；"
        u"仍等你确认后再修复。"
    )
    lines.append(
        u"- **B 类**：涉及医学数值、公式、单位或需对照原 PDF 才能确认的破损，"
        u"本报告不建议自动替换。"
    )
    lines.append("")

    manual_entries = scan_stats.get("manual_review_entries", [])
    lines.append(u"## 人工数值核对清单")
    lines.append("")
    lines.append(
        u"按路径和行号去重，汇总常规单位、剂量/单位异常及参考范围；"
        u"常规单位命中仅表示格式规则匹配，不表示数值正确。"
    )
    lines.append("")
    if not manual_entries:
        lines.append(u"未检出剂量、单位或参考值相关行。")
        lines.append("")
    else:
        for entry in manual_entries:
            lines.append(
                u"- %s｜行号：%d｜命中原因/类型：%s｜原文：%s"
                % (
                    md_code(entry["path"]),
                    entry["line"],
                    u"；".join(entry["reasons"]),
                    md_code(entry["text"]),
                )
            )
        lines.append("")

    lines.append(u"## A 类建议修复映射（仅建议，尚未执行）")
    lines.append("")
    lines.append(u"| 命中模式 | 建议修复 | 说明 |")
    lines.append(u"| --- | --- | --- |")
    lines.append(
        u"| `lgG`、`JgG`、`J g G`、`HBclgG`、`gG`（缺 I 的免疫语境） | `IgG`（同理 IgA/IgM/IgE/IgD） | 视为 I/l/J/1 混淆与 LaTeX 拆字 |"
    )
    lines.append(
        u"| `ⅡL`、`ⅡL-n` | `IL`、`IL-n` | II 用作 IL |"
    )
    lines.append(
        u"| `ⅡLCn`、`ⅡLD` | `ILCn`、`ILD` | I 被识别为 II（固有淋巴细胞/间质性肺病） |"
    )
    lines.append(
        u"| `Ⅱ-n`（细胞因子语境） | `IL-n` | 仅当上下文为白介素/细胞因子 |"
    )
    lines.append(
        u"| `白介素(Ⅱ)`、`白介素（ⅡL）` | `白介素(IL)`、`白介素（IL）` | 保留后面的 -1 等编号 |"
    )
    lines.append(
        u"| 紧邻中文或标点的 `L-1β`、`L-1`、`L-2`、`L-6`、`L-8`、`L-10` | 补 I：`IL-1β` 等 | 排除 `IL-` 与 `ⅡL-` |"
    )
    lines.append(
        u"| `lCU`、`lFN`、`lDL`、`lCAM`、`lC50`、`C0PD` | `ICU`、`IFN`、`LDL`、`ICAM`、`IC50`、`COPD` | 含首字符为 1 的同类写法 |"
    )
    lines.append(
        u"| `∇级`（ASA 分级语境）、`∇型`（Schatzker 分型语境） | `Ⅴ级`、`Ⅵ型` | 当前仅这两类上下文命中 |"
    )
    lines.append("")

    lines.append(u"## 1. 异常乱码符号")
    lines.append("")
    lines.append(
        u"规则：正文中的 `∇`、`□`、`■`、`○`、替换符、未配对反引号以及孤立 `Δ`。"
        u"已排除合法 `ΔG/ΔP/ΔV/ΔpH/ΔH/ΔE°`、`Δ<sup>…</sup>` 和“Δ 表示/编码”等用法；"
        u"表格中的是/否选择框 `□` 不计为 OCR 损坏。"
    )
    lines.append("")

    _write_category_section(
        lines,
        findings,
        "symbols",
        u"A 类（100% 确定机械损坏）",
        u"B 类（符号含义或原字符需人工确认）",
    )

    lines.append(u"## 2. 常见医学英文缩写误识")
    lines.append("")
    lines.append(
        u"规则：免疫球蛋白 Ig 类别的 I/l/J/1 混淆；白介素 `Ⅱ`/`ⅡL`/`L-n` 漏写 I；"
        u"以及 `lCU`、`lFN`、`lDL`、`C0PD` 等高频 I/l/1、O/0 误识。"
    )
    lines.append("")
    abbreviation_subtypes = Counter(
        f.subtype for f in findings if f.category == "abbreviations"
    )
    lines.append(
        u"构成：免疫球蛋白 Ig 类别误识 **%d** 处；白介素（IL）相关误识 **%d** 处；"
        u"其他 I→Ⅱ 误识（ILC/ILD） **%d** 处；lCU/lFN/lDL/C0PD 等 **%d** 处。"
        % (
            abbreviation_subtypes.get(u"免疫球蛋白 Ig 类别误识", 0),
            abbreviation_subtypes.get(u"白介素（IL）相关误识", 0),
            abbreviation_subtypes.get(u"其他 I→Ⅱ 误识（ILC/ILD）", 0),
            abbreviation_subtypes.get(u"其他常见 I/l/1/O/0 误识", 0),
        )
    )
    lines.append("")
    _write_category_section(
        lines,
        findings,
        "abbreviations",
        u"A 类（100% 确定机械错字）",
        u"B 类（涉及医学数值/公式，需人工确认）",
    )

    lines.append(u"## 3. 检验参考值/单位周边异常")
    lines.append("")
    lines.append(
        u"规则：检查 `g/L`、`mg/L`、`mg/24h`、`mmol/L`、`mmHg`、`U/L`、`kPa`、`nm` "
        u"前后 8 个字符内的异常符号、乱码、重复比较符，以及 `<`/`>` 缺少数值的残缺表达式；"
        u"另检查 `10°/L` 类上标误识、`0.5rng`/剂量语境下独立 `rng` 和 `~`/`～` 参考范围倒挂。"
    )
    lines.append("")
    lines.append(
        u"本次共核对命中单位实例 **%d** 处。"
        % scan_stats.get("unit_occurrences", 0)
    )
    lines.append("")
    lines.append(
        u"> 本类只根据单位前后字符与比较式给出候选，不针对任何特定稿件；"
        u"结果为空表示当前语料未触发规则。上标、`rng` 与倒挂范围均不建议自动替换。"
    )
    lines.append("")
    _write_category_section(
        lines,
        findings,
        "units",
        u"A 类（100% 确定机械错字）",
        u"B 类（涉及检验数值/比较符，需人工或对照 PDF）",
    )

    lines.append(u"## 4. 破损的 LaTeX 公式")
    lines.append("")
    lines.append(
        u"规则：逐行配对行内 `$...$`，按文档配对 `$$...$$`；未闭合即报告。"
        u"对已闭合公式检查 `\\nabla`、重复希腊字母命令、下标嵌套希腊字母、"
        u"`\\mathrm{al}`/αl 类错位以及公式内异常符号。"
    )
    lines.append("")
    formula_parts = []
    for f in findings:
        if f.category != "formula":
            continue
        if f.subtype == u"未闭合的 $":
            formula_parts.append("unclosed")
        elif f.subtype == u"公式内明显乱码":
            formula_parts.append("garbled")
    unclosed_count = formula_parts.count("unclosed")
    garbled_count = formula_parts.count("garbled")
    lines.append(
        u"构成：未闭合定界符 **%d** 处；公式内乱码 **%d** 段。"
        % (unclosed_count, garbled_count)
    )
    lines.append("")

    _write_category_section(
        lines,
        findings,
        "formula",
        u"A 类（100% 确定机械错字）",
        u"B 类（公式/定界符，需对照 PDF）",
    )

    lines.append(u"## 附录 A：豁免与排除项")
    lines.append("")
    lines.append(u"| 项目 | 数量 | 处理 |")
    lines.append(u"| --- | ---: | --- |")
    lines.append(
        u"| 合法的 Δ 变量/编号/说明 | %d | 不作为孤立 Δ |"
        % scan_stats.get("excluded_delta", 0)
    )
    lines.append(
        u"| 表格选择框 □ | %d | 识别为问卷“是□/否□”，排除 |"
        % scan_stats.get("excluded_checkbox", 0)
    )
    lines.append(
        u"| 成对行内代码 | %d 段 | 跳过 |"
        % scan_stats.get("inline_code_spans", 0)
    )
    lines.append(
        u"| 图片嵌入 | %d 处 | 跳过 |"
        % scan_stats.get("image_embeds", 0)
    )
    lines.append(
        u"| YAML/前置区 | %d 行 | 跳过 |"
        % scan_stats.get("yaml_lines", 0)
    )
    lines.append(
        u"| 围栏代码块 | %d 行 | 跳过 |"
        % scan_stats.get("code_lines", 0)
    )
    lines.append("")

    lines.append(u"## 附录 B：复核说明")
    lines.append("")
    lines.append(
        u"1. 这是规则型体检，不是语义改写：A 类可机械修复，B 类必须对照原 PDF 或人工判断。"
    )
    lines.append(
        u"2. 公式乱码记录中的异常片段为命中的公式内容；同一公式段内多个特征合并为一条。"
    )
    lines.append(
        u"3. 若同一内容同时存在于整本书和章节文件，本报告会分别计数，未做去重。"
    )
    lines.append(
        u"4. 修复前必须再次备份；本脚本没有执行任何替换。"
    )
    if read_errors:
        lines.append("")
        lines.append(u"## 附录 C：读取失败文件")
        lines.append("")
        for path, error in read_errors:
            lines.append(u"- %s：%s" % (md_code(path), error))

    lines.append("")
    lines.append(
        u"> 等待确认：确认 A/B 分类和 A 类映射后，再执行“先备份、后批量修复”。"
    )
    lines.append("")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(
        str(output_path), "w", encoding="utf-8", newline="\n"
    ) as handle:
        handle.write(u"\n".join(lines))

    return {
        "total": grand_total,
        "A": grand_a,
        "B": grand_b,
        "categories": category_totals,
        "unclosed_count": unclosed_count,
        "garbled_count": garbled_count,
    }


def _write_category_section(
    lines, findings, category, a_title, b_title
):
    category_findings = [f for f in findings if f.category == category]
    for grade, title in (("A", a_title), ("B", b_title)):
        grade_findings = [f for f in category_findings if f.grade == grade]
        lines.append(u"### %s（共 %d 处）" % (title, len(grade_findings)))
        lines.append("")
        if not grade_findings:
            lines.append(u"未检出。")
            lines.append("")
            continue
        for finding in grade_findings:
            lines.append(format_finding(finding))
        lines.append("")


def _iter_markdown_files(root):
    for path in root.rglob("*.md"):
        try:
            parts = path.relative_to(root).parts[:-1]
        except ValueError:
            continue
        if any(part in SKIP_DIRS or part.startswith(".") for part in parts):
            continue
        yield path


def scan(root, output_path, subjects=None):
    if not root.is_dir():
        raise SystemExit("Scan root does not exist: %s" % root)
    subjects = list(subjects or [])

    try:
        output_resolved = output_path.resolve()
        root_resolved = root.resolve()
        if (
            str(output_resolved).lower()
            == str(root_resolved).lower()
            or str(output_resolved).lower().startswith(
                str(root_resolved).lower() + os.sep
            )
        ):
            raise SystemExit(
                "Refusing to write the report inside the scanned library. "
                "Choose an output outside %s" % root
            )
    except OSError:
        pass

    files = []
    subject_counts = OrderedDict()
    if subjects:
        for subject in subjects:
            subject_dir = root / subject
            if not subject_dir.is_dir():
                subject_counts[subject] = 0
                continue
            subject_files = [
                p
                for p in _iter_markdown_files(subject_dir)
                if p.is_file()
            ]
            subject_counts[subject] = len(subject_files)
            files.extend(subject_files)
    else:
        all_files = [p for p in _iter_markdown_files(root) if p.is_file()]
        for path in all_files:
            rel = path.relative_to(root)
            label = rel.parts[0] if len(rel.parts) > 1 else root.name
            subject_counts[label] = subject_counts.get(label, 0) + 1
        files = all_files

    files.sort(key=lambda p: str(p).lower())
    scan_stats = Counter()
    scan_stats["files"] = len(files)
    findings = []
    read_errors = []
    manual_reviews = OrderedDict()

    for file_index, path in enumerate(files, 1):
        try:
            try:
                content = path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                content = path.read_text(encoding="gb18030")
        except Exception as exc:
            read_errors.append((str(path), str(exc)))
            continue

        lines = content.splitlines()
        if not lines and content:
            lines = [content]
        masked_lines, file_stats = prepare_document(lines)
        scan_stats["lines"] += len(lines)
        scan_stats["yaml_lines"] += file_stats.get("yaml_lines", 0)
        scan_stats["code_lines"] += file_stats.get("code_lines", 0)
        scan_stats["inline_code_spans"] += file_stats.get(
            "inline_code_spans", 0
        )
        scan_stats["image_embeds"] += file_stats.get("image_embeds", 0)

        relpath = str(path.relative_to(root))
        segments, unclosed = parse_math(masked_lines)
        math_ranges = build_math_ranges(segments, masked_lines)

        for item in unclosed:
            line_no = item["line"]
            col = item["col"]
            original = lines[line_no - 1]
            findings.append(
                Finding(
                    "formula",
                    "B",
                    u"未闭合的 $",
                    relpath,
                    line_no,
                    col,
                    col + len(item["delim"]),
                    item["delim"],
                    extract_context(
                        original, col, col + len(item["delim"])
                    ),
                )
            )

        for segment in segments:
            tags = formula_garble_tags(segment["text"])
            if not tags:
                continue
            line_no = segment["line"]
            start = segment["col"]
            end = segment["end_col"]
            original = lines[line_no - 1]
            snippet = re.sub(r"\s+", " ", segment["text"]).strip()
            context = extract_context(original, start, end)
            if segment["display"] and context.strip() in ("$$", "$"):
                display_context = find_display_formula_context(lines, line_no)
                if display_context:
                    context = display_context
            findings.append(
                Finding(
                    "formula",
                    "B",
                    u"公式内明显乱码",
                    relpath,
                    line_no,
                    start,
                    end,
                    snippet,
                    context,
                    tags=tags,
                )
            )

        for line_index, original in enumerate(lines, 1):
            masked = masked_lines[line_index - 1]

            # 单位周边异常
            for unit_match in UNIT_RE.finditer(masked):
                scan_stats["unit_occurrences"] += 1
                add_manual_review(
                    manual_reviews,
                    relpath,
                    line_index,
                    original,
                    u"常规单位命中（仅格式识别）：" + unit_match.group(0),
                )
                reason = unit_issue(
                    masked, unit_match.start(), unit_match.end()
                )
                if reason is None:
                    continue
                add_manual_review(
                    manual_reviews,
                    relpath,
                    line_index,
                    original,
                    u"B 类/检验单位周边异常：" + reason,
                )
                snippet = masked[
                    max(0, unit_match.start() - 8) : unit_match.end() + 8
                ].strip()
                findings.append(
                    Finding(
                        "units",
                        "B",
                        u"检验单位周边异常",
                        relpath,
                        line_index,
                        unit_match.start(),
                        unit_match.end(),
                        snippet,
                        extract_context(
                            original,
                            unit_match.start(),
                            unit_match.end(),
                        ),
                    )
                )

            # 度数符号冒充上标，如 10°/L；只提示人工核对，不猜测具体指数。
            for match in DEGREE_UNIT_RE.finditer(masked):
                scan_stats["degree_unit_findings"] += 1
                snippet = match.group(0)
                suggestion = u"人工核对是否为 10^9/L 等上标单位；不要自动替换"
                findings.append(
                    Finding(
                        "units",
                        "B",
                        u"度数符号冒充数值上标（如 10°/L）",
                        relpath,
                        line_index,
                        match.start(),
                        match.end(),
                        snippet,
                        extract_context(original, match.start(), match.end()),
                        suggestion,
                    )
                )
                add_manual_review(
                    manual_reviews,
                    relpath,
                    line_index,
                    original,
                    u"B 类/度数符号冒充上标：" + snippet + u"；人工核对 10^9/L 等",
                )

            # rng 仅在数值/中文/剂量语境下作为完整 token 命中，避免英文单词误报。
            for match in RNG_RE.finditer(masked):
                if not is_rng_candidate(masked, match):
                    continue
                scan_stats["rng_findings"] += 1
                snippet = match.group(0)
                suggestion = u"疑似 mg 被误识为 rng；人工确认是否应为 mg，不要自动替换"
                findings.append(
                    Finding(
                        "units",
                        "B",
                        u"疑似 mg 被误识为 rng",
                        relpath,
                        line_index,
                        match.start(),
                        match.end(),
                        snippet,
                        extract_context(original, match.start(), match.end()),
                        suggestion,
                    )
                )
                add_manual_review(
                    manual_reviews,
                    relpath,
                    line_index,
                    original,
                    u"B 类/疑似 mg 误识：" + snippet + u"；人工确认 mg",
                )

            # 带单位的数值范围，仅在前值大于后值时报告明显倒挂。
            for match in REFERENCE_RANGE_RE.finditer(masked):
                if Decimal(match.group("first")) <= Decimal(match.group("second")):
                    continue
                scan_stats["inverted_range_findings"] += 1
                snippet = match.group(0)
                suggestion = u"参考范围前值大于后值；人工核对原始数值，不要自动交换"
                findings.append(
                    Finding(
                        "units",
                        "B",
                        u"参考范围疑似倒挂（前值大于后值）",
                        relpath,
                        line_index,
                        match.start(),
                        match.end(),
                        snippet,
                        extract_context(original, match.start(), match.end()),
                        suggestion,
                    )
                )
                add_manual_review(
                    manual_reviews,
                    relpath,
                    line_index,
                    original,
                    u"B 类/参考范围倒挂：" + snippet,
                )

            # 英文缩写/白介素误识
            for cand in detect_abbreviation_candidates(masked):
                findings.append(
                    Finding(
                        "abbreviations",
                        "A",
                        cand["subtype"],
                        relpath,
                        line_index,
                        cand["start"],
                        cand["end"],
                        cand["snippet"],
                        extract_context(
                            original, cand["start"], cand["end"]
                        ),
                        cand["suggestion"],
                    )
                )

            # 异常符号
            for match in re.finditer(u"[∇□■○\ufffdΔ]", masked):
                ch = match.group(0)
                pos = match.start()
                if position_in_math(math_ranges, line_index, pos):
                    continue
                if ch == u"∇":
                    findings.append(
                        Finding(
                            "symbols",
                            "A",
                            u"非法 ∇ 符号",
                            relpath,
                            line_index,
                            pos,
                            pos + 1,
                            ch,
                            extract_context(original, pos, pos + 1),
                            u"按上下文恢复罗马数字/编号（当前命中见 ASA/分型语境）",
                        )
                    )
                elif ch == u"Δ":
                    if is_legitimate_delta(original, pos):
                        scan_stats["excluded_delta"] += 1
                        continue
                    findings.append(
                        Finding(
                            "symbols",
                            "B",
                            u"孤立 Δ",
                            relpath,
                            line_index,
                            pos,
                            pos + 1,
                            ch,
                            extract_context(original, pos, pos + 1),
                            u"需对照 PDF 判断是 Δ 差值符号还是 OCR 乱码",
                        )
                    )
                elif ch == u"□":
                    left = masked[max(0, pos - 3) : pos]
                    if re.search(u"(?:是|否|有|无|男|女)\\s*$", left):
                        scan_stats["excluded_checkbox"] += 1
                        continue
                    findings.append(
                        Finding(
                            "symbols",
                            "B",
                            u"异常方框 □",
                            relpath,
                            line_index,
                            pos,
                            pos + 1,
                            ch,
                            extract_context(original, pos, pos + 1),
                            u"需确认是丢失字符、未勾选框还是其他符号",
                        )
                    )
                else:
                    findings.append(
                        Finding(
                            "symbols",
                            "B",
                            u"异常符号 " + ch,
                            relpath,
                            line_index,
                            pos,
                            pos + 1,
                            ch,
                            extract_context(original, pos, pos + 1),
                            u"需人工确认原字符",
                        )
                    )

            # 未配对反引号（成对行内代码已被屏蔽）
            for match in re.finditer(r"`+", masked):
                pos = match.start()
                if position_in_math(math_ranges, line_index, pos):
                    continue
                findings.append(
                    Finding(
                        "symbols",
                        "A",
                        u"未配对反引号",
                        relpath,
                        line_index,
                        pos,
                        match.end(),
                        match.group(0),
                        extract_context(original, pos, match.end()),
                        u"确认是否为遗留的代码标记，必要时删除/补齐",
                    )
                )

        if file_index % 200 == 0 or file_index == len(files):
            print(
                "Scanned %d/%d files, findings=%d"
                % (file_index, len(files), len(findings)),
                flush=True,
            )

    manual_entries = sorted(
        manual_reviews.values(),
        key=lambda entry: (entry["path"].lower(), entry["line"]),
    )
    scan_stats["manual_review_entries"] = manual_entries
    scan_stats["manual_review_lines"] = len(manual_entries)

    result = write_report(
        findings,
        subject_counts,
        scan_stats,
        read_errors,
        output_path,
        root,
        list(subject_counts.keys()),
    )
    return scan_stats, result, read_errors


def parse_args():
    parser = argparse.ArgumentParser(
        description="Read-only OCR anomaly scanner for Markdown files."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="Scan root (default: current directory)",
    )
    parser.add_argument(
        "--subjects",
        default="",
        help="Optional comma-separated top-level folders; omitted means all Markdown",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Report output path (default: outside the scan root)",
    )
    return parser.parse_args()


def main():
    configure_stdout()
    args = parse_args()
    subjects = [item.strip() for item in args.subjects.split(",") if item.strip()]
    output = args.output or (args.root.resolve().parent / DEFAULT_OUTPUT)
    scan_stats, result, read_errors = scan(args.root, output, subjects)

    print("")
    print("READ-ONLY SCAN COMPLETE")
    print("Report: %s" % output)
    print(
        "Files: %d, Lines: %d, Total findings: %d (A=%d, B=%d)"
        % (
            scan_stats.get("files", 0),
            scan_stats.get("lines", 0),
            result["total"],
            result["A"],
            result["B"],
        )
    )
    for key, _title in CATEGORY_INFO:
        a, b, total = result["categories"][key]
        print("  %s: A=%d B=%d total=%d" % (key, a, b, total))
    print(
        "Formula: unclosed=%d, garbled_segments=%d"
        % (result["unclosed_count"], result["garbled_count"])
    )
    print(
        "New unit findings: degree_as_superscript=%d, rng_as_mg=%d, "
        "inverted_reference_range=%d"
        % (
            scan_stats.get("degree_unit_findings", 0),
            scan_stats.get("rng_findings", 0),
            scan_stats.get("inverted_range_findings", 0),
        )
    )
    print(
        "Manual numeric review lines: %d"
        % scan_stats.get("manual_review_lines", 0)
    )
    if read_errors:
        print("Read errors: %d" % len(read_errors))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
