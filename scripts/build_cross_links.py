#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
为 Obsidian 知识库生成跨领域双链块。

特点：
* 只用 Python 标准库，兼容 Python 3.9+。
* 从各领域目录下的 .md 笔记提取文件名、领域前缀后的核心词和 aliases，
   建立全库词典；二级标题（##）只用于精确锚点，不再作为词条。
* 只匹配其他领域，跳过 YAML、图片嵌入、代码块、本脚本旧标记块。
* 按命中频次排序，标题命中加权；每个关联领域最多 6 个不同目标笔记。
* 命中目标笔记的二级标题时，优先使用 [[笔记#二级标题|关键词]]。
* 全库高频泛词自动熔断：默认剔除命中超过 35 篇笔记的非标题核心词。
* 只更新 <!-- CROSS_LINK_START --> ... <!-- CROSS_LINK_END --> 标记块，
   不改动正文。重复运行结果不变。

用法：
    python scripts/build_cross_links.py --vault ./examples
    python scripts/build_cross_links.py --vault ./examples --apply
    python scripts/build_cross_links.py --config config.yaml --preview "示例词"

默认只预演（dry-run）；只有显式指定 --apply 才写入。--dry-run 保留用于
向下兼容，与 --apply 同时指定时优先 dry-run。
"""

from __future__ import print_function

import argparse
import collections
import json
import os
import re
import sys
import tempfile
import unicodedata

try:  # Package import (tests / `python -m scripts...`)
    from .kb_markup import strip_generated
except ImportError:  # Direct script execution (`python scripts/...`)
    try:
        from scripts.kb_markup import strip_generated
    except ImportError:
        from kb_markup import strip_generated


DEFAULT_VAULT = "."

# Filled from --subjects / config.yaml, or auto-discovered in main().
# Each entry is (relative folder, display name, recursive).
SUBJECT_SPECS = []
SUBJECT_ORDER = []

START_MARKER = "<!-- CROSS_LINK_START -->"
END_MARKER = "<!-- CROSS_LINK_END -->"

MAX_PER_SUBJECT = 6
# 正文中出现一次得 1 分，出现在 Markdown 标题中额外加 4 分（合计 5 分）。
HEADING_EXTRA_WEIGHT = 4
# 一个词条在多少篇笔记中命中就触发全库泛词熔断。
GLOBAL_DF_LIMIT = 35
# 默认禁止自动连接的歧义缩写；可用 config.yaml 覆盖（空字符串表示关闭）。
DEFAULT_AMBIGUOUS_ACRONYMS = "MS,RA,PE,CT,AS"

SKIP_DIR_NAMES = {
    "images",
    "image",
    ".obsidian",
    ".trash",
    ".git",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
}

# 通用/无区分度词。比较时统一 NFKC、转小写、合并空白。
NOISE_TERMS_RAW = [
    # 通用章节词
    "总论", "概述", "导论", "绪论", "引言", "前言", "简介", "小结", "总结",
    "复习思考题", "思考题", "习题", "练习题", "参考文献",
    "病因", "发病机制", "病理", "病理生理", "临床表现", "实验室检查",
    "辅助检查", "诊断", "鉴别诊断", "治疗", "预防", "并发症", "预后",
    "检查", "手术治疗", "非手术治疗",
    # 章节标题常用词
    "病因学", "发生机制", "病因和发病机制", "病因与发病机制", "病因及发病机制",
    "病因和发生机制", "病理机制", "病理生理机制",
    "病理变化", "病理改变", "病理表现", "病理特征", "病理类型", "病理分型",
    "临床症状", "症状", "体征", "伴随症状", "临床特点", "临床特征",
    "临床分型", "临床类型", "临床分期", "临床经过", "临床过程",
    "病情评估", "病情严重程度评估", "诊断与稳定期病情严重程度评估",
    "实验室和其他辅助检查", "实验室及其他辅助检查", "实验室和其他检查",
    "实验室及辅助检查", "实验室和辅助检查", "影像学检查", "影像学表现",
    "其他检查", "其他辅助检查", "检查方法", "特殊检查", "一般检查",
    "诊断与鉴别诊断", "诊断标准", "诊断方法", "诊断步骤", "诊断流程",
    "诊断依据", "诊断要点", "诊断与治疗", "临床诊断", "鉴别", "鉴别要点",
    "治疗原则", "治疗方法", "治疗措施", "治疗方案", "治疗要点",
    "治疗与预后", "治疗和预防", "防治", "预防措施", "预防与治疗",
    "手术适应证", "手术禁忌证", "适应证", "禁忌证", "术前准备", "术后处理",
    "手术方法", "手术步骤", "手术方式", "术式", "麻醉", "麻醉方法",
    "用药", "药物治疗", "护理", "护理诊断", "护理措施", "健康指导",
    "健康教育", "随访", "转归", "康复", "抢救", "处理",
    "病理与临床联系", "临床病理联系", "临床联系", "病理类型及其临床特征",
    "参考区间", "参考值", "参考范围", "正常参考值", "正常值", "临床意义",
    "注意事项", "方法", "原理", "操作方法", "操作步骤", "结果判定",
    "结果判断", "结果分析", "质量控制", "方法学评价", "评价",
    "分型", "分类", "分期", "分级", "评估",
    "临床表现和诊断", "临床表现与诊断", "诊断与鉴别", "治疗与预防",
    "疾病", "病人", "患者", "临床", "医学",
    # 过于宽泛的解剖、细胞、生理过程和通用修饰词
    "细胞", "原因", "类型", "其他", "降低", "升高", "增多", "减少",
    "正常", "异常", "阳性", "阴性", "来源", "分布", "特点", "特征",
    "结构", "功能", "成分", "组成", "作用", "过程", "反应", "结果",
    "意义", "应用", "选择", "判断", "比较", "关系", "影响", "调节",
    "因素", "血管", "毛细血管", "基底膜", "组织", "器官", "系统",
    "分泌", "排泄", "吸收", "代谢", "合成", "分解", "转运", "平衡",
    "血浆", "血清", "激素", "受体", "内分泌", "淋巴", "血压", "心率",
    "肾脏", "肾小球", "输尿管", "膀胱", "尿道", "气管", "支气管",
    "呼吸", "呼吸系统", "循环系统", "消化系统", "泌尿系统", "神经系统",
    "内分泌系统", "血液系统", "运动系统", "生殖系统",
    "儿童", "成人", "老年人", "男性", "女性", "年龄", "性别",
    "病史", "症状和体征", "体格检查", "危险因素", "诱因",
    "感染", "损伤", "缺氧", "变性", "抗凝", "吸烟", "细菌", "病毒",
    "真菌", "寄生虫", "粒细胞", "纤维化", "超滤", "透析",
    "酶", "蛋白质", "蛋白", "核酸", "基因",
    "应激", "血流动力学", "自主神经", "气体交换", "气道阻力",
    "呼吸频率", "相互作用", "心肌", "平滑肌", "骨骼肌",
    "生长发育", "环境因素", "介入治疗",
    "急性", "慢性", "早期", "晚期", "轻度", "中度", "重度", "严重",
    "原发性", "继发性", "先天性", "获得性", "典型", "不典型",
    "单纯性", "复杂性", "全身性", "局部", "器质性", "功能性",
    "一过性", "持续性", "进行性", "反复性", "间歇性",
    "左侧", "右侧", "双侧", "单侧",
    # 用户追加的泛词
    "特异性", "特异性检查", "非特异性", "非特异性检查",
    "常见疾病", "全身反应", "基本概念", "机制", "中毒",
    # 常见英文通用标题
    "introduction", "overview", "summary", "definition", "etiology",
    "pathogenesis", "pathology", "clinical manifestations", "symptoms",
    "signs", "diagnosis", "differential diagnosis", "treatment",
    "prevention", "complications", "prognosis", "examination",
    "laboratory examination", "auxiliary examination", "management",
    "references", "conclusion",
]


def _compact_cjk_spaces(text):
    """去掉中日韩文字之间的空格；保留英文单词之间的空格。"""
    cjk = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    return re.sub(r"(?<=[" + cjk + r"]) (?=[" + cjk + r"])", "", text)


def normalize_match(text):
    """用于匹配的规范化：NFKC + casefold + 空白折叠 + 中文间空白压缩。"""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"\s+", " ", text).strip()
    return _compact_cjk_spaces(text)


def normalized_generic_set():
    return set(normalize_match(x) for x in NOISE_TERMS_RAW if x.strip())


GENERIC_TERMS = normalized_generic_set()
DEFAULT_AMBIGUOUS_ACRONYM_TERMS = frozenset(
    normalize_match(term) for term in DEFAULT_AMBIGUOUS_ACRONYMS.split(",")
)


def significant_count(text):
    """计算有意义的字符数（字母/数字），用于过滤单字、纯符号。"""
    return sum(1 for ch in text if ch.isalnum())


def is_pure_number(text):
    """是否只有数字、空白和常见数字符号。"""
    meaningful = [ch for ch in text if not ch.isspace() and ch not in "+-./%（）()，,、"]
    return bool(meaningful) and all(ch.isdigit() for ch in meaningful)


def _is_ascii_word_char(ch):
    """英文缩写的词边界只看 ASCII 字母/数字/下划线，中文相邻不算粘连。"""
    return (
        ("a" <= ch <= "z")
        or ("A" <= ch <= "Z")
        or ("0" <= ch <= "9")
        or ch == "_"
    )


CHAPTER_PREFIX_RE = re.compile(
    r"^\s*第[一二三四五六七八九十百千万零〇两0-9]+[篇章节部](?:\s*[|｜]\s*|\s+)?"
)
NUM_PREFIX_RE = re.compile(r"^\s*\d+_[ \t]*")

HEADING_NUMBER_PATTERNS = [
    re.compile(
        r"^\s*第[一二三四五六七八九十百千万零〇两0-9]+[篇章节部](?:\s*[|｜]\s*|\s+)?"
    ),
    re.compile(r"^\s*[（(][一二三四五六七八九十百千万零〇两0-9]+[）)]\s*"),
    re.compile(r"^\s*[一二三四五六七八九十百千万零〇两]+[、.．]\s*"),
    re.compile(r"^\s*[0-9]+[、.．)）]\s*"),
    re.compile(r"^\s*[（(][0-9]+[）)]\s*"),
    re.compile(r"^\s*[A-Za-z][.、]\s*"),
    re.compile(r"^\s*[|｜]\s*"),
]

H2_RE = re.compile(r"^[ \t]{0,3}##[ \t]+(.+?)[ \t]*#*[ \t]*$", re.M)
ANY_HEADING_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", re.M)
FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
IMAGE_RE = re.compile(
    r"!\[\[[^\]\n]*\]\]|!\[[^\]\n]*\]\([^\)\n]*\)|<img\b[^>]*>",
    re.IGNORECASE,
)

UNSAFE_ANCHOR_CHARS = set("|｜#^[]$\\`<>*")
MATH_OR_MARKUP_CHARS = set("$\\{}[]<>`^*")
TWO_HANZI_RE = re.compile(r"^[\u4e00-\u9fff]{2}$")


class MarkerBlockError(Exception):
    pass


class H2Info(object):
    __slots__ = ("raw", "term", "norm", "anchor_safe", "index")

    def __init__(self, raw, term, norm, anchor_safe, index):
        self.raw = raw
        self.term = term
        self.norm = norm
        self.anchor_safe = anchor_safe
        self.index = index


class RawTerm(object):
    __slots__ = ("text", "norm", "source", "source_rank")

    def __init__(self, text, norm, source, source_rank):
        self.text = text
        self.norm = norm
        self.source = source
        self.source_rank = source_rank


class TargetTerm(object):
    __slots__ = (
        "norm",
        "display",
        "subject_idx",
        "note_idx",
        "source_rank",
        "title_rel",
        "anchor_rank",
        "is_core",
    )

    def __init__(
        self,
        norm,
        display,
        subject_idx,
        note_idx,
        source_rank,
        title_rel,
        anchor_rank,
        is_core,
    ):
        self.norm = norm
        self.display = display
        self.subject_idx = subject_idx
        self.note_idx = note_idx
        self.source_rank = source_rank
        self.title_rel = title_rel
        self.anchor_rank = anchor_rank
        self.is_core = is_core


class Note(object):
    __slots__ = (
        "path",
        "relpath",
        "subject_idx",
        "subject",
        "basename",
        "core",
        "core_norm",
        "basename_norm",
        "has_yaml",
        "prefix",
        "body",
        "body_no_blocks",
        "analysis",
        "text",
        "newline",
        "bom",
        "h2s",
        "terms",
        "heading_text",
    )

    def __init__(self):
        self.path = ""
        self.relpath = ""
        self.subject_idx = -1
        self.subject = ""
        self.basename = ""
        self.core = ""
        self.core_norm = ""
        self.basename_norm = ""
        self.has_yaml = False
        self.prefix = ""
        self.body = ""
        self.body_no_blocks = ""
        self.analysis = ""
        self.text = ""
        self.newline = "\n"
        self.bom = False
        self.h2s = []
        self.terms = {}
        self.heading_text = ""


def _strip_code_fences(text):
    """删除 fenced code block（``` / ~~~），保留其他正文。"""
    out = []
    fence = None
    for line in text.splitlines(True):
        m = FENCE_RE.match(line)
        if fence is not None:
            if m:
                marker = m.group(1)
                if marker[0] == fence[0] and len(marker) >= len(fence):
                    fence = None
            continue
        if m:
            fence = m.group(1)
            continue
        out.append(line)
    return "".join(out)


def _strip_images(text):
    return IMAGE_RE.sub("", text)


def strip_code_and_images(text):
    return _strip_images(_strip_code_fences(text))


def _split_frontmatter(text):
    """
    返回 (has_yaml, yaml_text, body, prefix)。
    prefix 为 YAML 结束分隔线及其换行（保持原样）；没有 YAML 时 prefix 为空。
    """
    opening = re.match(r"\A---[ \t]*(?:\r\n|\n|\r)", text)
    if not opening:
        return False, "", text, ""
    close = re.search(r"(?m)^---[ \t]*(?:\r\n|\n|\r|$)", text[opening.end():])
    if not close:
        return False, "", text, ""
    close_start = opening.end() + close.start()
    close_end = opening.end() + close.end()
    yaml_text = text[opening.end():close_start]
    return True, yaml_text, text[close_end:], text[:close_end]


def _yaml_scalar(value):
    value = value.strip()
    if not value:
        return ""
    if value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except Exception:
            return value[1:-1]
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    # 未加引号的标量：去掉 YAML 行尾注释。
    value = re.sub(r"\s+#.*$", "", value).strip()
    return value


def _parse_flow_sequence(expr):
    """解析 [a, b, "c"]，支持引号内的逗号。"""
    start = expr.find("[")
    if start < 0:
        return []
    items = []
    buf = []
    quote = None
    escaped = False
    depth = 0
    i = start + 1
    while i < len(expr):
        ch = expr[i]
        if quote is not None:
            buf.append(ch)
            if quote == '"' and ch == "\\" and not escaped:
                escaped = True
                i += 1
                continue
            if quote == "'" and ch == "'" and i + 1 < len(expr) and expr[i + 1] == "'":
                buf.append(expr[i + 1])
                i += 2
                continue
            if ch == quote and not escaped:
                quote = None
            escaped = False
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch == "[":
            depth += 1
            buf.append(ch)
        elif ch == "]":
            if depth == 0:
                item = "".join(buf).strip()
                if item:
                    items.append(_yaml_scalar(item))
                break
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            item = "".join(buf).strip()
            if item:
                items.append(_yaml_scalar(item))
            buf = []
        else:
            buf.append(ch)
        i += 1
    return [item for item in items if item]


def _flow_sequence_complete(expr):
    quote = None
    escaped = False
    depth = 0
    found = False
    for ch in expr:
        if quote is not None:
            if quote == '"' and ch == "\\" and not escaped:
                escaped = True
                continue
            if quote == "'" and ch == "'":
                # 简化处理：单引号字符串里的 '' 不影响 bracket 计数
                pass
            if ch == quote and not escaped:
                quote = None
            escaped = False
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                found = True
                break
    return found


def _extract_aliases(yaml_text):
    """只解析 aliases 字段，支持 inline list、block list 和 scalar。"""
    lines = yaml_text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^aliases\s*:\s*(.*)$", line)
        if not m:
            continue
        rest = m.group(1).strip()
        if rest.startswith("["):
            expr = rest
            j = i + 1
            while not _flow_sequence_complete(expr) and j < len(lines):
                expr += " " + lines[j].strip()
                j += 1
            return _parse_flow_sequence(expr)
        if rest:
            return [_yaml_scalar(rest)]
        vals = []
        j = i + 1
        while j < len(lines):
            line2 = lines[j]
            if not line2.strip():
                j += 1
                continue
            bm = re.match(r"^\s*-\s*(.*)$", line2)
            if bm:
                vals.append(_yaml_scalar(bm.group(1)))
                j += 1
                continue
            if line2.startswith((" ", "\t")):
                j += 1
                continue
            break
        return [v for v in vals if v]
    return []


def _extract_yaml_fields(yaml_text):
    fields = {}
    for line in yaml_text.splitlines():
        m = re.match(r"^(学科|系统|篇|章|节)\s*:\s*(.*)$", line)
        if m:
            value = _yaml_scalar(m.group(2))
            if value:
                fields[m.group(1)] = value
    return fields


def _clean_display_text(text):
    text = text.strip()
    text = text.replace("**", "").replace("__", "")
    text = text.strip("`")
    # 去掉成对的书名号/方括号式章节标记。
    pairs = [("【", "】"), ("《", "》"), ("「", "」"), ("『", "』")]
    for left, right in pairs:
        if text.startswith(left) and text.endswith(right) and len(text) > 2:
            text = text[1:-1].strip()
            break
    # 整个标题被圆括号/方括号包住时，只去外层。
    for left, right in [("（", "）"), ("(", ")")]:
        if text.startswith(left) and text.endswith(right) and text.count(left) == 1 and text.count(right) == 1:
            text = text[1:-1].strip()
            break
    text = text.strip(" \t\r\n:：;；、,，.。")
    return text


def _has_bad_heading_markup(text):
    return any(ch in text for ch in MATH_OR_MARKUP_CHARS)


def clean_heading_term(raw):
    """
    ## 标题 -> 词典词。
    去掉“第二节”“一、”“（二）”“3.”等编号以及外层括号。
    含 LaTeX/HTML/方括号的标题不进入词典，避免生成不可靠的锚点。
    """
    if not raw or _has_bad_heading_markup(raw):
        return None
    text = raw.strip()
    # 标题末尾的冒号等标点不影响词形。
    for _ in range(8):
        before = text
        for pattern in HEADING_NUMBER_PATTERNS:
            text = pattern.sub("", text).strip()
        if text == before:
            break
    text = text.replace("｜", "|")
    # 编号移除后仍然残留的分隔竖线不应进入词条。
    if "|" in text:
        return None
    text = _clean_display_text(text)
    text = re.sub(r"\s+", " ", text).strip()
    text = _compact_cjk_spaces(text)
    if not text:
        return None
    return text


def _anchor_safe(raw):
    if not raw:
        return False
    if any(ch in UNSAFE_ANCHOR_CHARS for ch in raw):
        return False
    if "\n" in raw or "\r" in raw or "\t" in raw:
        return False
    if raw.strip() != raw:
        return False
    return True


def _hierarchy_variants(value):
    """章节/系统名及其去编号形式，用于过滤“篇名作为别名”的噪音。"""
    if not value:
        return set()
    base = unicodedata.normalize("NFKC", value).strip()
    candidates = set([base, re.sub(r"\s+", " ", base)])
    trimmed = NUM_PREFIX_RE.sub("", base)
    candidates.add(trimmed)
    for item in list(candidates):
        item = re.sub(r"\s+", " ", item).strip()
        candidates.add(item)
        without_chapter = CHAPTER_PREFIX_RE.sub("", item).strip()
        candidates.add(without_chapter)
        candidates.add(_compact_cjk_spaces(without_chapter))
    return set(
        normalize_match(item)
        for item in candidates
        if item and normalize_match(item)
    )


def _subject_core(basename, subject_display):
    base = basename.strip()
    prefixes = [subject_display]
    for prefix in prefixes:
        for sep in ("-", "－", "—", "–"):
            start = prefix + sep
            if base.startswith(start):
                core = base[len(start):].strip()
                if core:
                    return core
    return base


def _looks_like_noise_term(text, norm, source, core_norm, basename_norm):
    if not norm:
        return True
    if significant_count(norm) < 2:
        return True
    if is_pure_number(norm):
        return True
    if not any(ch.isalpha() for ch in norm):
        return True
    if norm in GENERIC_TERMS:
        return True
    if len(norm) > 80:
        return True
    if any(ch in MATH_OR_MARKUP_CHARS for ch in text):
        return True
    if "|" in text or "｜" in text or "\n" in text or "\r" in text:
        return True
    # 篇/章级名称只在它本身是这篇笔记的标题时保留。
    if source != "core" and source != "filename":
        if (
            CHAPTER_PREFIX_RE.match(text)
            and norm not in (core_norm, basename_norm)
        ):
            return True
        if re.match(r"^\s*[0-9]+_[一二三四五六七八九十]", text):
            return True
    return False


def _remove_marker_blocks(body):
    """
    删除 body 中所有成对的 CROSS_LINK 标记块。
    若标记不成对/嵌套，抛出 MarkerBlockError，调用方跳过该文件。
    """
    starts = [m.start() for m in re.finditer(re.escape(START_MARKER), body)]
    ends = [m.start() for m in re.finditer(re.escape(END_MARKER), body)]
    if not starts and not ends:
        return body
    if len(starts) != len(ends):
        raise MarkerBlockError(
            "CROSS_LINK 标记不成对：START={} END={}".format(len(starts), len(ends))
        )
    spans = []
    for idx, start in enumerate(starts):
        end = ends[idx]
        if end < start:
            raise MarkerBlockError("CROSS_LINK_END 出现在 START 之前")
        if idx + 1 < len(starts) and starts[idx + 1] < end:
            raise MarkerBlockError("CROSS_LINK 标记嵌套")
        spans.append((start, end + len(END_MARKER)))
    out = []
    cursor = 0
    for start, end in spans:
        out.append(body[cursor:start])
        cursor = end
    out.append(body[cursor:])
    return "".join(out)


def _extract_h2s(analysis_body):
    raws = []
    for m in H2_RE.finditer(analysis_body):
        raw = m.group(1).strip()
        raws.append(raw)
    raw_counts = collections.Counter(raws)
    infos = []
    for idx, raw in enumerate(raws):
        term = clean_heading_term(raw)
        if term is None:
            continue
        norm = normalize_match(term)
        safe = _anchor_safe(raw) and raw_counts[raw] == 1
        infos.append(H2Info(raw, term, norm, safe, idx))
    return infos


def _extract_heading_text(analysis_body):
    headings = []
    for m in ANY_HEADING_RE.finditer(analysis_body):
        headings.append(m.group(2).strip())
    return "\n".join(headings)


def _walk_notes(vault, warnings):
    notes = []
    skipped_dirs = []
    for folder, subject, recursive in SUBJECT_SPECS:
        subject_dir = vault if folder == "." else os.path.join(vault, folder)
        if not os.path.isdir(subject_dir):
            warnings.append("缺少领域目录：{}".format(subject_dir))
            continue
        if recursive:
            walker = os.walk(subject_dir)
        else:
            walker = [
                (
                    subject_dir,
                    [],
                    sorted(
                        name
                        for name in os.listdir(subject_dir)
                        if os.path.isfile(os.path.join(subject_dir, name))
                    ),
                )
            ]
        for dirpath, dirnames, filenames in walker:
            if recursive:
                keep = []
                for name in sorted(dirnames):
                    low = name.casefold()
                    if (
                        low in SKIP_DIR_NAMES
                        or "cache" in low
                        or "缓存" in name
                    ):
                        skipped_dirs.append(os.path.join(dirpath, name))
                    else:
                        keep.append(name)
                dirnames[:] = keep
            for filename in sorted(filenames):
                if not filename.lower().endswith(".md"):
                    continue
                path = os.path.join(dirpath, filename)
                notes.append(
                    {
                        "path": path,
                        "dir": dirpath,
                        "folder": folder,
                        "subject": subject,
                        "subject_dir": subject_dir,
                    }
                )
    skipped_dirs.sort()
    return notes, skipped_dirs


def load_notes(vault, warnings):
    entries, skipped_dirs = _walk_notes(vault, warnings)
    notes = []
    for entry in entries:
        path = entry["path"]
        folder = entry["folder"]
        subject = entry["subject"]
        subject_dir = entry["subject_dir"]
        try:
            with open(path, "rb") as fh:
                raw_bytes = fh.read()
        except OSError as exc:
            warnings.append("读取失败，已跳过：{} ({})".format(path, exc))
            continue
        bom = raw_bytes.startswith(b"\xef\xbb\xbf")
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            warnings.append("不是 UTF-8，已跳过：{} ({})".format(path, exc))
            continue
        has_yaml, yaml_text, body, prefix = _split_frontmatter(text)
        try:
            body_no_blocks = _remove_marker_blocks(body)
        except MarkerBlockError as exc:
            warnings.append("标记损坏，已跳过：{} ({})".format(path, exc))
            continue
        # Match links against visible note text only.  Generated kb-hl tags
        # would split words, and generated gen- callouts (for example future
        # Layer 3 exam distractors) must never create false links.  The raw
        # body kept for write-back is unchanged.
        analysis_body = strip_code_and_images(strip_generated(body_no_blocks))
        note = Note()
        note.path = path
        note.relpath = os.path.relpath(path, vault).replace(os.sep, "/")
        note.subject_idx = SUBJECT_ORDER.index(subject)
        note.subject = subject
        note.basename = os.path.basename(path)[:-3]
        note.core = _subject_core(note.basename, subject)
        note.core_norm = normalize_match(note.core)
        note.basename_norm = normalize_match(note.basename)
        note.has_yaml = has_yaml
        note.prefix = prefix
        note.body = body
        note.body_no_blocks = body_no_blocks
        note.analysis = analysis_body
        note.text = text
        note.newline = "\r\n" if "\r\n" in text else "\n"
        note.bom = bom
        note.h2s = _extract_h2s(analysis_body)
        note.heading_text = _extract_heading_text(analysis_body)
        notes.append(note)

        # 用于构建词典的层次名：YAML 的篇/章/系统/学科 + 文件夹祖先。
        hierarchy_values = []
        if has_yaml:
            fields = _extract_yaml_fields(yaml_text)
            for key in ("学科", "系统", "篇", "章", "节"):
                if fields.get(key):
                    hierarchy_values.append(fields[key])
        rel_dir = os.path.relpath(entry["dir"], subject_dir)
        if rel_dir and rel_dir != ".":
            for part in rel_dir.split(os.sep):
                if part:
                    hierarchy_values.append(part)
        hierarchy = set([subject])
        for value in hierarchy_values:
            hierarchy.update(_hierarchy_variants(value))
        hierarchy = set(normalize_match(x) for x in hierarchy if normalize_match(x))

        def add_term(raw_text, source, source_rank):
            if raw_text is None:
                return
            display = _clean_display_text(raw_text)
            if not display:
                return
            norm = normalize_match(display)
            if _looks_like_noise_term(
                display, norm, source, note.core_norm, note.basename_norm
            ):
                return
            if (
                source == "alias"
                and norm in hierarchy
                and norm not in (note.core_norm, note.basename_norm)
            ):
                return
            existing = note.terms.get(norm)
            if existing is None or source_rank < existing.source_rank:
                note.terms[norm] = RawTerm(display, norm, source, source_rank)

        add_term(note.core, "core", 0)
        if note.basename_norm != note.core_norm:
            add_term(note.basename, "filename", 3)
        if has_yaml:
            for alias in _extract_aliases(yaml_text):
                add_term(alias, "alias", 2)
    notes.sort(key=lambda n: n.relpath.casefold())
    return notes, skipped_dirs


def _title_relation(core_norm, term_norm):
    if core_norm == term_norm:
        return 0
    if core_norm.startswith(term_norm):
        return 1
    if term_norm in core_norm:
        return 2
    return 3


def _heading_anchor_rank(note, term_norm):
    exact_safe = False
    contains_safe = False
    exact_unsafe = False
    contains_unsafe = False
    for h2 in note.h2s:
        if h2.norm == term_norm:
            if h2.anchor_safe:
                exact_safe = True
            else:
                exact_unsafe = True
        elif term_norm in h2.norm:
            if h2.anchor_safe:
                contains_safe = True
            else:
                contains_unsafe = True
    if exact_safe:
        return 0
    if contains_safe:
        return 1
    if exact_unsafe:
        return 2
    if contains_unsafe:
        return 3
    return 4


class AhoCorasick(object):
    """标准 Aho-Corasick，用于在一遍扫描中统计所有词典词的出现次数。"""

    __slots__ = ("goto", "fail", "out", "term_lengths", "term_ascii")

    def __init__(self, terms):
        self.goto = [{}]
        self.fail = [0]
        self.out = [[]]
        self.term_lengths = []
        self.term_ascii = []
        for tid, term in enumerate(terms):
            self.term_lengths.append(len(term))
            self.term_ascii.append(bool(re.match(r"^[a-z0-9_]+$", term)))
            node = 0
            for ch in term:
                nxt = self.goto[node].get(ch)
                if nxt is None:
                    nxt = len(self.goto)
                    self.goto[node][ch] = nxt
                    self.goto.append({})
                    self.fail.append(0)
                    self.out.append([])
                node = nxt
            self.out[node].append(tid)
        self._build()

    def _build(self):
        queue = collections.deque()
        for child in self.goto[0].values():
            self.fail[child] = 0
            queue.append(child)
        while queue:
            node = queue.popleft()
            fail = self.fail[node]
            if self.out[fail]:
                self.out[node].extend(self.out[fail])
            for ch, child in self.goto[node].items():
                fail = self.fail[node]
                while fail and ch not in self.goto[fail]:
                    fail = self.fail[fail]
                if ch in self.goto[fail]:
                    self.fail[child] = self.goto[fail][ch]
                else:
                    self.fail[child] = 0
                queue.append(child)

    def count(self, text):
        counts = {}
        goto = self.goto
        fail = self.fail
        out = self.out
        term_lengths = self.term_lengths
        term_ascii = self.term_ascii
        state = 0
        for i, ch in enumerate(text):
            while state and ch not in goto[state]:
                state = fail[state]
            state = goto[state].get(ch, 0)
            if not out[state]:
                continue
            for tid in out[state]:
                length = term_lengths[tid]
                if term_ascii[tid]:
                    start = i - length + 1
                    if start > 0 and _is_ascii_word_char(text[start - 1]):
                        continue
                    if i + 1 < len(text) and _is_ascii_word_char(text[i + 1]):
                        continue
                counts[tid] = counts.get(tid, 0) + 1
        return counts


def build_dictionary(notes):
    best_by_key = {}
    for note_idx, note in enumerate(notes):
        for term in note.terms.values():
            key = (note.subject_idx, term.norm)
            title_rel = _title_relation(note.core_norm, term.norm)
            anchor_rank = _heading_anchor_rank(note, term.norm)
            candidate = TargetTerm(
                norm=term.norm,
                display=term.text,
                subject_idx=note.subject_idx,
                note_idx=note_idx,
                source_rank=term.source_rank,
                title_rel=title_rel,
                anchor_rank=anchor_rank,
                is_core=(term.source == "core"),
            )
            sort_key = (
                0 if note.has_yaml else 1,
                title_rel,
                term.source_rank,
                anchor_rank,
                len(note.core_norm),
                note.relpath.casefold(),
                term.text,
            )
            old = best_by_key.get(key)
            if old is None or sort_key < old[0]:
                best_by_key[key] = (sort_key, candidate)

    targets_by_norm = {}
    for key in sorted(best_by_key.keys()):
        _, candidate = best_by_key[key]
        # 两个汉字的词很容易是“细胞、原因、类型、感染”等泛词；
        # 只有当它确实是目标笔记标题的一部分时才保留。
        if TWO_HANZI_RE.match(candidate.norm) and candidate.title_rel == 3:
            continue
        targets_by_norm.setdefault(candidate.norm, []).append(candidate)
    for norm in targets_by_norm:
        targets_by_norm[norm].sort(key=lambda t: (t.subject_idx, t.note_idx))

    terms = sorted(targets_by_norm.keys(), key=lambda s: (len(s), s))
    return terms, targets_by_norm


def compute_term_document_frequency(notes, ac):
    """统计每个词条在多少篇笔记的正文/标题中命中（按笔记去重）。"""
    doc_freq = [0] * len(ac.term_lengths)
    for note in notes:
        # Aho-Corasick 的坐标和 ASCII 边界都只基于规范化文本，绝不回用原文坐标。
        for tid in ac.count(normalize_match(note.analysis)):
            doc_freq[tid] += 1
    return doc_freq


def find_anchor(note, term_norm):
    exact = []
    contains = []
    for h2 in note.h2s:
        if not h2.anchor_safe:
            continue
        if h2.norm == term_norm:
            exact.append(h2)
        elif term_norm in h2.norm:
            contains.append(h2)
    if exact:
        return exact[0].raw
    if contains:
        contains.sort(key=lambda h: (len(h.norm), h.index))
        return contains[0].raw
    return None


def _sanitize_label(label):
    label = label.replace("|", "、").replace("｜", "、")
    label = label.replace("[", "【").replace("]", "】")
    label = label.replace("\r", " ").replace("\n", " ")
    label = re.sub(r"\s+", " ", label).strip()
    return label


def _link_name_map(notes):
    by_basename = collections.defaultdict(list)
    for note in notes:
        by_basename[note.basename.casefold()].append(note)
    result = {}
    for note in notes:
        if len(by_basename[note.basename.casefold()]) > 1:
            rel = note.relpath[:-3] if note.relpath.lower().endswith(".md") else note.relpath
            result[note.relpath] = rel
        else:
            result[note.relpath] = note.basename
    return result


def _strip_leading_blank_lines(text):
    return re.sub(r"\A(?:[ \t]*(?:\r\n|\n|\r))*", "", text)


def compose_note(note, block):
    nl = note.newline
    suffix = _strip_leading_blank_lines(note.body_no_blocks)
    if note.has_yaml:
        prefix = note.prefix.rstrip("\r\n")
        if block:
            if suffix:
                return prefix + nl + nl + block + nl + nl + suffix
            return prefix + nl + nl + block + nl
        return prefix + nl + nl + suffix
    if block:
        if suffix:
            return block + nl + nl + suffix
        return block + nl
    return suffix


def _atomic_write(path, data):
    directory = os.path.dirname(path)
    fd, tmp_path = tempfile.mkstemp(
        prefix=".crosslink-", suffix=".tmp", dir=directory
    )
    os.close(fd)
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def render_block(rows, newline):
    # 标记注释与 callout 之间保留空行，Obsidian 才会把 callout 渲染成折叠框。
    lines = [START_MARKER, "", "> [!tip]- 可能相关（仅按关键词匹配）"]
    for subject_idx in range(len(SUBJECT_ORDER)):
        links = rows.get(subject_idx)
        if not links:
            continue
        subject = SUBJECT_ORDER[subject_idx]
        lines.append("> - **{}**：{}".format(subject, "｜".join(links)))
    lines.extend(["", END_MARKER])
    return newline.join(lines)


def generate_links_for_note(
    note,
    notes,
    ac,
    term_targets,
    link_names,
    max_per_subject,
    blocked_pairs=None,
    ambiguous_acronyms=None,
):
    # 词典词条已经过同样的规范化；匹配位置与词边界也都取规范化后的文本。
    counts = ac.count(normalize_match(note.analysis))
    if not counts:
        return {}, {}
    heading_counts = (
        ac.count(normalize_match(note.heading_text)) if note.heading_text else {}
    )
    if ambiguous_acronyms is None:
        ambiguous_acronyms = DEFAULT_AMBIGUOUS_ACRONYM_TERMS

    per_subject = {}
    for tid, count in counts.items():
        targets = term_targets[tid]
        if not targets or targets[0].norm in ambiguous_acronyms:
            continue
        head_count = heading_counts.get(tid, 0)
        score = count + HEADING_EXTRA_WEIGHT * head_count
        for target in targets:
            if target.subject_idx == note.subject_idx:
                continue
            if blocked_pairs and _is_blocked_pair(
                note, target, notes[target.note_idx], blocked_pairs
            ):
                continue
            bucket = per_subject.setdefault(target.subject_idx, {})
            old = bucket.get(target.note_idx)
            rank = (
                score,
                head_count,
                len(target.norm),
                -target.title_rel,
                -target.source_rank,
                -target.anchor_rank,
            )
            if old is None or rank > old["rank"]:
                bucket[target.note_idx] = {
                    "rank": rank,
                    "score": score,
                    "term": target.display,
                    "term_norm": target.norm,
                    "note_idx": target.note_idx,
                    "subject_idx": target.subject_idx,
                }

    rows = {}
    stats = {}
    for subject_idx, bucket in per_subject.items():
        candidates = list(bucket.values())
        candidates.sort(
            key=lambda item: (
                -item["score"],
                -item["rank"][1],
                -len(item["term_norm"]),
                -item["rank"][3],
                -item["rank"][4],
                -item["rank"][5],
                notes[item["note_idx"]].relpath.casefold(),
                item["term"],
            )
        )
        links = []
        for item in candidates[:max_per_subject]:
            target_note = notes[item["note_idx"]]
            label = _sanitize_label(item["term"]) or target_note.basename
            link_name = link_names.get(target_note.relpath, target_note.basename)
            anchor = find_anchor(target_note, item["term_norm"])
            if anchor:
                destination = "{}#{}".format(link_name, anchor)
            else:
                destination = link_name
            links.append("[[{}|{}]]".format(destination, label))
        if links:
            rows[subject_idx] = links
    return rows, stats


def parse_preview_patterns(values):
    patterns = []
    for value in values or []:
        for part in re.split(r"[,，]", value):
            part = part.strip()
            if part:
                patterns.append(part)
    return patterns


def _preview_note_matches(notes, patterns):
    selected = []
    seen = set()
    for pattern in patterns:
        matches = []
        for note in notes:
            if (
                note.basename == pattern
                or note.core == pattern
                or note.relpath == pattern
                or note.relpath[:-3] == pattern
            ):
                matches.append(note)
        if matches:
            for note in matches:
                if note.relpath not in seen:
                    seen.add(note.relpath)
                    selected.append(note)
        else:
            for note in notes:
                if pattern in note.basename or pattern in note.core:
                    if note.relpath not in seen:
                        seen.add(note.relpath)
                        selected.append(note)
    return selected


def _load_config(path):
    """Load the small dependency-free YAML subset documented in the example."""
    data = {}
    if not path:
        return data
    if not os.path.isfile(path):
        raise ValueError("配置文件不存在：{}".format(path))
    with open(path, "r", encoding="utf-8-sig") as handle:
        for lineno, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if ":" not in line:
                raise ValueError("配置文件第 {} 行缺少冒号".format(lineno))
            key, value = line.split(":", 1)
            key = key.strip()
            value = value.strip()
            if value[:1] in ("'", '"') and value[-1:] == value[:1]:
                value = value[1:-1]
            else:
                value = re.sub(r"\s+#.*$", "", value).strip()
            data[key] = value
    return data


def _as_bool(value, default=False):
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"1", "true", "yes", "on"}


def _split_csv(value):
    return [item.strip() for item in re.split(r"[,，]", value or "") if item.strip()]


def _parse_blocked_pairs(value):
    """解析有方向的 source>target 词对，比较统一采用 normalize_match。"""
    pairs = set()
    for item in _split_csv(value):
        normalized = normalize_match(item)
        if normalized.count(">") != 1:
            raise ValueError(
                "blocked_pairs 每项必须使用 source>target 格式：{}".format(item)
            )
        source, target = (part.strip() for part in normalized.split(">", 1))
        if not source or not target:
            raise ValueError("blocked_pairs 的 source 和 target 均不能为空：{}".format(item))
        pairs.add((source, target))
    return pairs


def _note_identity_norms(note):
    """核心词、文件名及别名都可作为有方向词对的端点。"""
    norms = {note.core_norm, note.basename_norm}
    norms.update(note.terms)
    return {norm for norm in norms if norm}


def _is_blocked_pair(note, target, target_note, blocked_pairs):
    source_norms = _note_identity_norms(note)
    target_norms = _note_identity_norms(target_note)
    target_norms.add(target.norm)
    target_norms.add(normalize_match(target.display))
    return any(
        source_norm in source_norms and target_norm in target_norms
        for source_norm, target_norm in blocked_pairs
    )


def _contains_markdown(path):
    for _dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [
            name
            for name in dirnames
            if name.casefold() not in SKIP_DIR_NAMES and not name.startswith(".")
        ]
        if any(name.lower().endswith(".md") for name in filenames):
            return True
    return False


def _discover_subjects(vault):
    specs = []
    for name in sorted(os.listdir(vault)):
        path = os.path.join(vault, name)
        if not os.path.isdir(path) or name.startswith("."):
            continue
        if name.casefold() in SKIP_DIR_NAMES or not _contains_markdown(path):
            continue
        specs.append((name, name, True))
    root_notes = [
        name
        for name in os.listdir(vault)
        if os.path.isfile(os.path.join(vault, name))
        and name.lower().endswith(".md")
    ]
    if root_notes:
        specs.append((".", "Root", False))
    return specs


def _parse_subject_specs(value, vault):
    specs = []
    seen_names = set()
    for item in _split_csv(value):
        if "=" in item:
            name, rel = item.split("=", 1)
            name = name.strip()
            rel = rel.strip()
        else:
            rel = item
            name = ""
        if not rel:
            continue
        candidate = os.path.abspath(os.path.join(vault, rel))
        try:
            inside = os.path.commonpath([vault, candidate]) == vault
        except ValueError:
            inside = False
        if not inside:
            raise ValueError("领域目录必须位于资料库内：{}".format(rel))
        if not os.path.isdir(candidate):
            raise ValueError("领域目录不存在：{}".format(rel))
        folder = os.path.relpath(candidate, vault).replace(os.sep, "/")
        if folder == ".":
            recursive = False
        else:
            recursive = True
        if not name:
            name = "Root" if folder == "." else os.path.basename(folder)
        if name in seen_names:
            raise ValueError("领域名称重复：{}".format(name))
        seen_names.add(name)
        specs.append((folder, name, recursive))
    if not specs:
        raise ValueError("没有可用的领域目录")
    return specs


def configure_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None):
    configure_stdout()
    parser = argparse.ArgumentParser(
        description="为 Obsidian 知识库生成跨领域双链块"
    )
    parser.add_argument(
        "--vault",
        default=None,
        help="Obsidian 资料库路径；省略时读取配置或使用当前目录",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="可选配置文件（参考 config.example.yaml）",
    )
    parser.add_argument(
        "--subjects",
        default=None,
        help="领域列表，如 \"领域甲=./A,领域乙=./B\"；省略时自动发现一级目录",
    )
    parser.add_argument(
        "--noise-terms",
        default=None,
        help="额外泛词，逗号分隔",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="实际写入关联块；不指定时默认只预演，不写入文件",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只计算并显示结果（默认）；与 --apply 同时指定时优先本选项",
    )
    parser.add_argument(
        "--preview",
        action="append",
        default=[],
        help="运行后打印指定笔记（文件名或核心词，可逗号分隔、可重复）",
    )
    parser.add_argument(
        "--max-per-subject",
        type=int,
        default=None,
        help="每个关联学科最多链接数（默认：{}）".format(MAX_PER_SUBJECT),
    )
    parser.add_argument(
        "--df-limit",
        type=int,
        default=None,
        help="全库高频泛词熔断阈值，命中笔记数超过该值即剔除（默认：{}）".format(
            GLOBAL_DF_LIMIT
        ),
    )
    parser.add_argument(
        "--fuse-core-titles",
        action="store_true",
        default=None,
        help="连文件名核心词也参与高频熔断（默认保留核心词，避免误删疾病主体）",
    )
    args = parser.parse_args(argv)
    dry_run = args.dry_run or not args.apply
    if args.dry_run and args.apply:
        print("提示：同时指定 --dry-run 与 --apply，按 DRY-RUN 处理，不写入文件。")

    try:
        config = _load_config(args.config)
    except (OSError, ValueError) as exc:
        print("错误：{}".format(exc), file=sys.stderr)
        return 2

    vault_arg = args.vault if args.vault is not None else config.get("vault", DEFAULT_VAULT)
    vault = os.path.abspath(vault_arg)
    if not os.path.isdir(vault):
        print("错误：资料库路径不存在：{}".format(vault), file=sys.stderr)
        return 2

    try:
        max_per_subject = (
            args.max_per_subject
            if args.max_per_subject is not None
            else int(config.get("max_per_subject", MAX_PER_SUBJECT))
        )
        df_limit = (
            args.df_limit
            if args.df_limit is not None
            else int(config.get("df_limit", GLOBAL_DF_LIMIT))
        )
    except (TypeError, ValueError):
        print("错误：max_per_subject 与 df_limit 必须是整数", file=sys.stderr)
        return 2
    fuse_core_titles = (
        args.fuse_core_titles
        if args.fuse_core_titles is not None
        else _as_bool(config.get("fuse_core_titles"), False)
    )
    if max_per_subject < 1:
        print("错误：--max-per-subject 必须 >= 1", file=sys.stderr)
        return 2
    if df_limit < 0:
        print("错误：--df-limit 必须 >= 0", file=sys.stderr)
        return 2

    subject_value = (
        args.subjects
        if args.subjects is not None
        else config.get("subjects", "")
    )
    try:
        specs = (
            _parse_subject_specs(subject_value, vault)
            if subject_value
            else _discover_subjects(vault)
        )
    except ValueError as exc:
        print("错误：{}".format(exc), file=sys.stderr)
        return 2
    if not specs:
        print("错误：没有发现任何领域目录或根目录 Markdown。", file=sys.stderr)
        return 2

    global SUBJECT_SPECS, SUBJECT_ORDER
    SUBJECT_SPECS = specs
    SUBJECT_ORDER = [name for _folder, name, _recursive in specs]

    noise_value = (
        args.noise_terms
        if args.noise_terms is not None
        else config.get("noise_terms", "")
    )
    for term in _split_csv(noise_value):
        GENERIC_TERMS.add(normalize_match(term))
    # 必须在 load_notes() 构建各笔记词条之前执行；同名时 keep_terms 优先。
    for term in _split_csv(config.get("keep_terms", "")):
        GENERIC_TERMS.discard(normalize_match(term))

    ambiguous_value = config.get(
        "ambiguous_acronyms", DEFAULT_AMBIGUOUS_ACRONYMS
    )
    ambiguous_acronyms = set(
        normalize_match(term)
        for term in _split_csv(ambiguous_value)
        if normalize_match(term)
    )
    try:
        blocked_pairs = _parse_blocked_pairs(config.get("blocked_pairs", ""))
    except ValueError as exc:
        print("错误：{}".format(exc), file=sys.stderr)
        return 2

    warnings = []
    notes, skipped_dirs = load_notes(vault, warnings)
    if not notes:
        print("错误：没有找到任何 .md 笔记。", file=sys.stderr)
        return 2

    all_terms, all_targets_by_norm = build_dictionary(notes)
    all_term_targets = [all_targets_by_norm[term] for term in all_terms]
    all_ac = AhoCorasick(all_terms)
    doc_freq = compute_term_document_frequency(notes, all_ac)

    terms = []
    term_targets = []
    fused_terms = []
    ambiguous_terms = []
    protected_core_terms = 0
    over_limit_terms = 0
    for tid, term in enumerate(all_terms):
        targets = all_targets_by_norm[term]
        if term in ambiguous_acronyms:
            ambiguous_terms.append(term)
            continue
        if doc_freq[tid] > df_limit:
            over_limit_terms += 1
            is_core_title = any(target.is_core for target in targets)
            if is_core_title and not fuse_core_titles:
                protected_core_terms += 1
                terms.append(term)
                term_targets.append(all_term_targets[tid])
                continue
            fused_terms.append((doc_freq[tid], term))
            continue
        terms.append(term)
        term_targets.append(all_term_targets[tid])

    ac = AhoCorasick(terms)
    link_names = _link_name_map(notes)
    preview_patterns = parse_preview_patterns(args.preview)
    preview_notes = _preview_note_matches(notes, preview_patterns)
    preview_relpaths = set(n.relpath for n in preview_notes)

    links_total = 0
    notes_with_links = 0
    written = 0
    unchanged = 0
    notes_without_links = 0
    old_blocks_removed = 0
    preview_blocks = {}

    for note in notes:
        rows = generate_links_for_note(
            note,
            notes,
            ac,
            term_targets,
            link_names,
            max_per_subject,
            blocked_pairs=blocked_pairs,
            ambiguous_acronyms=ambiguous_acronyms,
        )[0]
        block = render_block(rows, note.newline) if rows else ""
        if block:
            notes_with_links += 1
            links_total += sum(len(v) for v in rows.values())
        else:
            notes_without_links += 1
        had_block = "<!-- CROSS_LINK_START -->" in note.body
        if not block and had_block:
            old_blocks_removed += 1
        # 无命中且没有旧标记块时，完全不要碰文件，也不做空白规范化。
        if not block and not had_block:
            new_text = note.text
        else:
            new_text = compose_note(note, block)
        if new_text != note.text:
            if not dry_run:
                data = new_text.encode("utf-8-sig" if note.bom else "utf-8")
                try:
                    _atomic_write(note.path, data)
                except OSError as exc:
                    warnings.append("写入失败：{} ({})".format(note.relpath, exc))
                    continue
            written += 1
        else:
            unchanged += 1
        if note.relpath in preview_relpaths:
            preview_blocks[note.relpath] = block

    has_yaml_count = sum(1 for n in notes if n.has_yaml)
    no_yaml_count = len(notes) - has_yaml_count
    print("扫描目录：{}".format(vault))
    print("扫描笔记：{} 篇（有 YAML {}，无 YAML {}）".format(
        len(notes), has_yaml_count, no_yaml_count
    ))
    if no_yaml_count:
        print("无 YAML 的笔记：{} 篇（关联块插入文件顶部，正文不变）".format(
            no_yaml_count
        ))
    print("跳过目录：{} 个（images / 缓存目录）".format(len(skipped_dirs)))
    if skipped_dirs:
        for directory in skipped_dirs:
            print("  - {}".format(os.path.relpath(directory, vault)))
    print("词典：去重匹配词 {} 个，覆盖 {} 个目标笔记".format(
        len(terms),
        len(set(t.note_idx for targets in term_targets for t in targets)),
    ))
    if ambiguous_terms:
        labels = [
            term.upper() if re.match(r"^[a-z][a-z0-9_]*$", term) else term
            for term in ambiguous_terms
        ]
        print("警告：发现歧义缩写，跳过自动连接；共 {} 个词条：{}".format(
            len(ambiguous_terms), "、".join(labels)
        ))
    print("全库高频熔断：>{} 篇命中词条 {} 个，剔除 {} 个，保留文件名核心词 {} 个".format(
        df_limit, over_limit_terms, len(fused_terms), protected_core_terms
    ))
    if fused_terms:
        fused_terms.sort(key=lambda item: (-item[0], item[1]))
        examples = "、".join(
            "{}（{}篇）".format(term, count)
            for count, term in fused_terms[:12]
        )
        print("  熔断示例：{}".format(examples))
    if dry_run:
        print("本次运行：DRY-RUN（不写入）")
        print("本次将改写：{} 篇；内容不变：{} 篇；无跨科命中：{} 篇".format(
            written, unchanged, notes_without_links
        ))
    else:
        print("本次运行：已写入")
        print("本次实际改写：{} 篇；内容不变：{} 篇；无跨科命中：{} 篇".format(
            written, unchanged, notes_without_links
        ))
    print("全库含跨科关联块：{} 篇；生成跨科链接：{} 条".format(
        notes_with_links, links_total
    ))
    if old_blocks_removed:
        print("清理旧空块：{} 篇".format(old_blocks_removed))
    if warnings:
        print("警告：{} 条".format(len(warnings)))
        for warning in warnings[:50]:
            print("  - {}".format(warning))
        if len(warnings) > 50:
            print("  ... 其余 {} 条省略".format(len(warnings) - 50))

    if preview_patterns:
        if not preview_notes:
            print("未找到预览笔记：{}".format("、".join(preview_patterns)))
        for note in preview_notes:
            print("")
            print("========== 预览：{} ==========".format(note.relpath))
            block = preview_blocks.get(note.relpath)
            if block:
                print(block)
            else:
                print("（无跨学科命中，不生成关联块）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
