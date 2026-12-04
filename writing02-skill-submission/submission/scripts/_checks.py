#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""_checks.py — 学术语言润色的机械核验引擎（被 polish.py 调用）。

内容：保护性 span 检测（含无逗号作者-年份引用、年代 decade 标签）、切句/切段、
限定强度守恒（L1–L5 五级阶梯，双向，中文含应/应当/应该 + 单字同形字护栏）、
因果升降格（双向）、否定范围（含辖域精确对，中英双语）、同义替换黑名单、
新增数字溯源（number_fabricated）、术语表回扫、修改记录五要素 + 相似度阈值
（<0.30 判 rewrite_not_edit、grammar 类改动 <0.75 判 type_mismatch）、
no-change 覆盖度行、verify / repair / selftest、多文种混排检测。
纯 Python 标准库；无 import 副作用；所有入口恒不抛异常。
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

import _common as C

VERSION = "1.5.1"

# 相似度阈值（difflib.SequenceMatcher.ratio，0–1）：
# 整句相似度 <0.30 → 该条修改是整句重写冒充最小编辑（rewrite_not_edit，fail）；
# type=grammar 的修改整句相似度 <0.75 → 差异超过语法级改动合理范围（type_mismatch，fail）。
REWRITE_SIM_THRESHOLD = 0.30
GRAMMAR_SIM_THRESHOLD = 0.75
# 相似度检查的最小比较长度（归一化字符数）：过短片段（如单介词替换）比率噪声大，跳过。
SIM_MIN_LEN = 10

_LEVEL_ORDER = {"L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5}

# ---------------------------------------------------------------------------
# Protected span detection
# ---------------------------------------------------------------------------

# 数字不紧跟在字母/数字之后（避免把 P100、abc123 等 token 的片段误当数字），
# 也不后接字母/数字（避免把 110M、2018a 等 token 的数字前缀片段误当数字：
# 尾部断言挡住回溯产生的 "11"/"34" 这类部分匹配）。
# 千分位逗号整数（10,000 / 12,288）作为整体一个 token 注册，逗号保留在 span 文本里；
# 逗号分组形式优先于裸数字，避免 "10,000" 被拆成 "10"+"000"。
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z\d])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?%?(?![A-Za-z\d])"
)
_CITE_BRACKET_RE = re.compile(r"\[\d+(?:\s*[-–,]\s*\d+)*\]")
# 作者-年份引用：覆盖括号年（Devlin et al., 2019 / Peters et al., 2018a）、
# et al./and 无括号年（含无逗号 "Devlin et al. 2019"）、& 多作者（Zeiler & Fergus, 2013）
# 与单作者（Howard, 2014），把作者+年份整体覆盖进 citation span（内部年份不再落为裸数字）；
# 不带作者名的裸年份（如 "In 2018,"）不算引用，避免误保护。
# 无逗号分支（最后一条）要求 et al./and 多作者形态（单作者无逗号如 "Smith 2019" 不注册，
# 保守避免把普通专名+数字误当引用）。
_CITE_AUTHYEAR_RE = re.compile(
    r"\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)?\s*,?\s*\(\s*\d{4}[a-z]?\s*\)"
    r"|\b[A-Z][A-Za-z-]+(?:\s*&\s*[A-Z][A-Za-z-]+)+\s*,\s*\d{4}[a-z]?"
    r"|\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)\s*,\s*\d{4}[a-z]?"
    r"|\b[A-Z][A-Za-z-]+\s*,\s*\d{4}[a-z]?"
    r"|\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)\s+\d{4}[a-z]?"
)
_FORMULA_RE = re.compile(r"\$[^$]+\$|\\\([^)]*\\\)|\\\[[^\]]*\\\]")
_FIGREF_RE = re.compile(r"\b(?:Figure|Fig\.?|Table|Equation|Eq\.?|Section|Algorithm|Scheme)\s+\d+[a-z]?(?:\s*[-–,]\s*\d+[a-z]?)*", re.IGNORECASE)
# 单位表达整体注册（含 80.5%、110M 这类附着写法；"M"=百万放在末尾，
# 不抢占 mM/mL/mW 等多字母单位）。尾部用 (?![A-Za-z\d]) 而非 \b：
# 百分号等非单词字符后接空格/括号/句号也是合法结尾（"\b" 在两个非单词字符间不成立）。
# 数字部分同样接受千分位逗号（1,024 GB）；单位表新增字节族 B/KB/MB/GB/TB/PB/EB
# 与 KiB/MiB/GiB/TiB、bit 族（bit/Kbit/Mbit/Gbit/Tbit）、bps 族（Kbps/Mbps/Gbps/Tbps）：
# 单位前必须紧跟数字（\b + 数字 是正则的结构性要求，B 不会命中无数字前缀的裸 "B"），
# 与既有单字母单位（M、K、A、V、W…）不冲突——多字母单位即使被单字母前缀部分匹配，
# 也会被尾部 (?![A-Za-z\d]) 拒绝后继续尝试更长的备选（350GB 不会停在 "G"）。
_UNIT_RE = re.compile(
    r"\b(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*"
    r"(?:%|mm|cm|nm|μm|µm|km|s|ms|min|h|kg|g|mg|μg|mol|mM|μM|nM|mL|L|°C|℃|K|Hz|kHz|MHz|GHz|"
    r"eV|keV|MeV|GeV|Pa|kPa|MPa|GPa|V|mV|A|mA|W|kW|mW|N|J|kJ|M|"
    r"B|KB|MB|GB|TB|PB|EB|KiB|MiB|GiB|TiB|PiB|EiB|"
    r"bit|Kbit|Mbit|Gbit|Tbit|Kbps|Mbps|Gbps|Tbps)(?![A-Za-z\d])",
    re.IGNORECASE,
)
# 斜杠分隔的数字/单位对（110M/340M、v1.1/v2.0、3/4）：整体注册一次，
# 绝不把数字 token 从斜杠处拆开（拆开会产生 "11"/"34"、"1"/"0" 这类碎片 span）；
# 数字片段同样接受千分位逗号（12,288/16,384 整体一次注册，不拆出 "288/16"）
_NUM_PART = r"[A-Za-z]{0,2}(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?[A-Za-z%µμ°]{0,2}"
_SLASH_PAIR_RE = re.compile(r"(?<![\w/.])(" + _NUM_PART + r"(?:/\s*" + _NUM_PART + r")+)(?![\w/])")
# 版本号 token（v1.1、V2.0）：整体注册为 number，数字片段不再单独注册
_VERSION_RE = re.compile(r"(?<![A-Za-z\d])v\d+(?:\.\d+)+", re.IGNORECASE)
# 年份+文献字母后缀（如 2018a）：不是单位，避免被 IGNORECASE 下 "A"(安培) 误判为单位
_YEAR_LETTER_RE = re.compile(r"(?:1[89]|20)\d{2}[a-z]")
# 年代（decade）token：2010s/1980s/20s（数字 + 小写 s，2 位或 16xx–20xx 年段），
# 注册为 number + tag=decade，不再被 IGNORECASE 的单位表误判为秒（s）。
# 上下文护栏：前一“词”是单位或测量动词/介词（took 20s、3 min 20s）时按秒处理，
# 交回 _UNIT_RE 注册为 number_unit；"the 2010s"、"Roaring 20s" 等年代语境注册为 decade。
_DECADE_RE = re.compile(r"(?<![A-Za-z\d])(?:1[6-9]\d{2}|20\d{2}|\d{2})s(?![A-Za-z\d])")
_DECADE_SECONDS_CTX = frozenset({
    "for", "within", "under", "after", "over", "in", "every", "per",
    "took", "take", "takes", "taken", "last", "lasts", "lasted", "lasting",
    "wait", "waits", "waited", "waiting", "spend", "spent", "spends",
})
_DECADE_PREV_UNIT_RE = re.compile(
    r"(?:ms|min|sec|secs|s|h|hr|hrs|km|m|kg|g|mg|mm|cm|nm|μm|µm|ns|µs)$",
    re.IGNORECASE,
)


def _decade_context_ok(text: str, match) -> bool:
    """年代标签的上下文护栏：前一“词”是单位或测量动词/介词时视为秒（False），
    否则视为年代（True）。仅影响标签；无论哪类都按逐字 span 保护。"""
    prev = text[:match.start()].strip()
    m = re.search(r"[A-Za-z]+$", prev)
    if not m:
        return True
    w = m.group(0).lower()
    if w in _DECADE_SECONDS_CTX or _DECADE_PREV_UNIT_RE.fullmatch(w):
        return False
    return True
# 乘号紧凑数字 token（16x16 / 16×16 / 2 × 2 / 16x16x3）：整体注册为一个 number span，
# 内部数字不再单独注册。既补 "16x16"（字母 x 两侧都是数字）此前完全不被识别为数字的
# 盲点，也避免 "16×16"（× 符号）被拆成两个裸 "16" 碎片。要求两侧都必须有数字，
# 因此 "4× upscaling"、"10,000×" 这类单侧乘号仍按裸数字注册，行为不变。
_MULTIPLY_NUM_RE = re.compile(
    r"(?<![A-Za-z\d])\d+(?:\s*[x×]\s*\d+)+(?![A-Za-z\d])", re.IGNORECASE
)

# 否定标记：除原始 not/no/neither/nor/never 与中文否定词外，补充常见形态否定
# （unnecessary/unable/impossible/insufficient 等）、none 族、without/cannot 与
# n't 缩写，使 "is not necessary"→"is unnecessary" 这类保留否定的合法改写不误报。
_NEGATION_RE = re.compile(
    r"\b(?:not|no|neither|nor|never|none|nothing|nobody|nowhere|without|cannot)\b"
    r"|\b\w+n['’]t\b"
    r"|\b(?:unnecessary|unneeded|unable|unclear|unknown|unrelated|unavailable|unlikely|"
    r"impossible|insufficient|insufficiently|nonsignificant|nonexistent)\b"
    r"|不|无|非|未|没有|并未|无需|从未",
    re.IGNORECASE,
)

# 多文种混排检测（可靠体验：中英日混排等异常输入识别）
_JA_KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff]")


def find_protected_spans(text: str) -> list:
    """Return list of {span, type} that must be preserved verbatim (deduped).

    引用括号（如 [13]、[35, 2, 5]）、作者-年份引用（如 Peters et al., 2018a）、
    公式、图表指向、单位表达式（含 175B/350GB/35MB/1.2TB 等存储单位）、
    千分位逗号数字（10,000、12,288 整体一个 token，逗号保留）、
    斜杠数字对（110M/340M）与版本号（v1.1）整体已是
    保护 span，其内部的数字不再重复注册为 number，避免同一数字被双重保护、
    产生重复告警/重复记录。
    """
    spans = []
    seen = set()
    covered = []  # 已由外层 span 整体保护的范围 (start, end)

    def _is_covered(start: int, end: int) -> bool:
        return any(cs <= start and end <= ce for cs, ce in covered)

    for m in _FORMULA_RE.finditer(text):
        _add_span(spans, seen, m.group(0), "formula")
        covered.append(m.span())
    for m in _CITE_BRACKET_RE.finditer(text):
        _add_span(spans, seen, m.group(0), "citation")
        covered.append(m.span())
    for m in _CITE_AUTHYEAR_RE.finditer(text):
        _add_span(spans, seen, m.group(0), "citation")
        covered.append(m.span())
    for m in _FIGREF_RE.finditer(text):
        _add_span(spans, seen, m.group(0), "figure_ref")
        covered.append(m.span())
    # 斜杠数字对：整体一次注册（110M/340M、v1.1/v2.0），禁止拆成碎片
    for m in _SLASH_PAIR_RE.finditer(text):
        if _is_covered(m.start(1), m.end(1)):
            continue
        s = m.group(1).strip()
        typ = "number_unit" if re.search(r"\d\s*[A-Za-z%µμ°]", s) else "number"
        _add_span(spans, seen, s, typ)
        covered.append(m.span())
    # 版本号 token：整体注册（v1.1），"1"/"0" 之类的碎片不再单独出现
    for m in _VERSION_RE.finditer(text):
        if _is_covered(m.start(), m.end()):
            continue
        _add_span(spans, seen, m.group(0), "number")
        covered.append(m.span())
    # 乘号紧凑数字 token（16x16 / 16×16）：整体一次注册，内部数字不再单独注册
    for m in _MULTIPLY_NUM_RE.finditer(text):
        if _is_covered(m.start(), m.end()):
            continue
        _add_span(spans, seen, m.group(0), "number")
        covered.append(m.span())
    # 年代 token（2010s/1980s/20s）：上下文无单位时注册为 number + tag=decade，
    # 不再落为单位表里的秒（s）；有单位上下文（took 20s、3 min 20s）时跳过，
    # 交给下面的单位循环按 number_unit 注册。必须先于单位循环执行，避免被抢占。
    for m in _DECADE_RE.finditer(text):
        if _is_covered(m.start(), m.end()):
            continue
        if not _decade_context_ok(text, m):
            continue
        _add_span(spans, seen, m.group(0), "number", tag="decade")
        covered.append(m.span())
    # 单位表达式：数字+单位整体注册（80.5%、10 mg、110M）
    for m in _UNIT_RE.finditer(text):
        if _is_covered(m.start(), m.end()):
            continue
        s = m.group(0)
        if _YEAR_LETTER_RE.fullmatch(s):
            # 年份+文献字母后缀（2018a）不是单位：按 number 整体注册
            _add_span(spans, seen, s, "number")
        else:
            _add_span(spans, seen, s, "number_unit")
        covered.append(m.span())
    for m in _NUMBER_RE.finditer(text):
        if _is_covered(m.start(), m.end()):
            continue  # 引用/公式/图表/单位/斜杠对/版本号内部的数字由外层 span 保护，不重复注册
        _add_span(spans, seen, m.group(0), "number")
    return spans


def _add_span(spans: list, seen: set, s: str, typ: str, **extra) -> None:
    s = s.strip()
    if s and s not in seen:
        item = {"span": s, "type": typ}
        item.update(extra)
        spans.append(item)
        seen.add(s)


def _protected_present(span: str, typ: str, text: str) -> bool:
    """保护 span 的逐字存在性检查（修复子串掩盖漏报）。

    - number/number_unit：span 必须作为独立数字出现，两侧不得是数字字符。
      修复裸数字 span 被更长数字掩盖的漏报：原稿 "4× upscaling ... [49]" 被改成
      "8× ... [49]" 时，朴素子串查找会在 "[49]" 里找到 "4" 而放行；按数字边界
      匹配后 "4" 在 "49" 中不成立，protected_changed=4 正确触发。
    - figure_ref：span 之后不得紧跟字母/数字，防止 "Figure 1" 被 "Figure 10"
      掩盖。
    - 其余类型（citation/formula 等多字符 span）保持逐字子串检查。
    """
    if not span:
        return False
    if typ in ("number", "number_unit"):
        return bool(re.search(r"(?<!\d)" + re.escape(span) + r"(?!\d)", text))
    if typ == "figure_ref":
        return bool(re.search(re.escape(span) + r"(?![a-z0-9])", text, re.IGNORECASE))
    return span in text


def detect_script_mix(text: str) -> list:
    """检测多文种混排等异常输入，返回说明条目（写进 degradations）。"""
    notes = []
    if not text:
        return notes
    kana = bool(_JA_KANA_RE.search(text))
    lat = bool(re.search(r"[A-Za-z]{2,}", text))
    cjk = bool(re.search(r"[\u4e00-\u9fff]", text))
    scripts = sum([bool(lat), bool(cjk), bool(kana)])
    if kana:
        notes.append("检测到日文假名（平/片假名）混排；日文内容原样保留，润色仅作用于中英文句子。")
    if scripts >= 3:
        notes.append("中/英/日等多文种混排：切句与保护规则以 ASCII 与 CJK 标点为准，其余文种段落按原文保留。")
    return notes


# ---------------------------------------------------------------------------
# Register (语域/目标文体) detection
# ---------------------------------------------------------------------------

# 任务型语域（最强信号，保持原优先级）
_REGISTER_TASK_PATTERNS = (
    ("审稿回复", r"审稿|回复信|response\s*letter|rebuttal|reviewer\s*(comment|response)"),
    ("基金申请书", r"基金|申请(?:书|材料)|proposal|grant"),
    ("学位论文", r"学位论文|博士论文|硕士论文|thesis|dissertation"),
)

# 期刊论文的结构性/内容性信号：作者/venue/期刊字段、章节标题、引用编号或
# 作者-年份引用、manuscript/journal/期刊/投稿 等字样。这些信号压过标题里
# 偶然出现的 "abstract" 一词（如 "Polish BERT draft text (introduction and
# abstract sections)" 仍是期刊论文，而不是英文摘要任务）。
_JOURNAL_SIGNAL_RE = re.compile(
    r"\bauthors?\b|\bvenue\b|\bjournal\b|\bmanuscript\b|期刊论文|期刊|投稿|"
    r"\[\d+(?:\s*[-–,]\s*\d+)*\]|"
    r"\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)?\s*,?\s*\d{4}[a-z]?\)|"
    r"\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)\s+\d{4}[a-z]?|"
    r"^\s*#{1,6}\s*(?:abstract|introduction|related\s+work|methods?|results?|"
    r"discussion|conclusion|experiments?|references?)",
    re.IGNORECASE | re.MULTILINE,
)
# 摘要任务的明确信号：中文"摘要/英文摘要"，或 abstract 与写作类动词搭配
_ABSTRACT_TASK_RE = re.compile(
    r"英文摘要|摘要|"
    r"(?:write|generate|create|translate|polish|撰写|写|生成|翻译|润色)[^。\n]{0,15}abstract|"
    r"abstract[^。\n]{0,10}(?:writing|generation|translation)",
    re.IGNORECASE,
)
_PAPER_WORD_RE = re.compile(r"\b(?:paper|article)\b", re.IGNORECASE)


def detect_register(in_dir: Path, case: dict) -> tuple:
    """从 case.json、task.md 与原稿正文检测目标文体；返回 (register, explicit)。

    判定顺序：审稿回复/基金申请书/学位论文（任务型强信号）→ 期刊论文
    （作者/venue/章节/引用等结构信号，压过 "abstract" 一词）→ 英文摘要
    （明确的摘要任务信号）→ paper/article 一词兜底为期刊论文 →
    孤立 "abstract" 一词 → 默认中性学术语域。
    """
    blob = json.dumps(case if isinstance(case, dict) else {}, ensure_ascii=False)
    disc = C.discover_inputs(in_dir)
    for rel in disc.get("task_md", []):
        blob += C.read_text(in_dir / rel)
    # 原稿正文也参与信号判定（章节标题、引用编号等结构性信号）
    for rel in disc.get("files", []):
        p = in_dir / rel
        low = p.name.lower()
        if low in ("task.md", "readme.md", "case.json", "readme.txt", "task.txt"):
            continue
        if low.startswith("task.") or low.startswith("readme."):
            continue
        if low.endswith((".md", ".markdown", ".txt", ".tex", ".latex")):
            blob += C.read_text(p)
            break
    for name, pat in _REGISTER_TASK_PATTERNS:
        if re.search(pat, blob, re.IGNORECASE):
            return name, True
    if _JOURNAL_SIGNAL_RE.search(blob):
        return "期刊论文", True
    if _ABSTRACT_TASK_RE.search(blob):
        return "英文摘要", True
    if _PAPER_WORD_RE.search(blob):
        return "期刊论文", True
    if re.search(r"\babstract\b", blob, re.IGNORECASE):
        return "英文摘要", True
    return "期刊论文（默认中性学术语域）", False


# ---------------------------------------------------------------------------
# Sentence / segment splitting
# ---------------------------------------------------------------------------

_SENT_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])|(?<=[。！？!?])")


def _split_sentences(text: str) -> list:
    parts = _SENT_BOUNDARY_RE.split(text)
    return [p.strip() for p in parts if p.strip()]


def _split_segments(text: str) -> list:
    """Split source into paragraph segments; each segment carries sentence units."""
    paras = re.split(r"\n\s*\n", text)
    segments = []
    for i, p in enumerate(paras, start=1):
        p = p.strip()
        if not p:
            continue
        seg_id = f"seg-{i:03d}"
        sentences = []
        for j, sent in enumerate(_split_sentences(p), start=1):
            sentences.append({"id": f"{seg_id}-s{j:02d}", "text": sent,
                              "protected": find_protected_spans(sent)})
        segments.append({"id": seg_id, "text": p, "sentences": sentences,
                         "protected": find_protected_spans(p)})
    return segments


# ---------------------------------------------------------------------------
# Glossary helpers
# ---------------------------------------------------------------------------

def load_glossary(in_dir: Path, skill_root: Path) -> list:
    """Load a term table from case.json (glossary/term_table/terminology) or
    resources/glossary.json / input glossary files. Accepts list-of-objects or
    {glossary:[...]} / {terms:[...]} shapes.

    Each normalized item carries an "origin" tag: "case"（case.json 内嵌）、
    "default"（包内 resources/glossary.json 兜底）、"input"（输入目录 glossary.* 文件）。
    """
    items = []
    # case.json first
    for rel in C.discover_inputs(in_dir)["case_json"]:
        case = C.read_json(in_dir / rel, {})
        items.extend(_extract_glossary_items(case, "case"))
    # resources/glossary.json (package defaults)
    g = C.read_json(skill_root / "resources" / "glossary.json", None)
    if g:
        items.extend(_extract_glossary_items(g, "default"))
    # any input file literally named glossary.*
    for rel in C.discover_inputs(in_dir)["files"]:
        p = in_dir / rel
        if p.name.lower().startswith("glossary") and p.name.lower().endswith((".json",)):
            items.extend(_extract_glossary_items(C.read_json(p, None), "input"))
    return _normalize_glossary(items)


def _extract_glossary_items(obj, origin: str = "input"):
    if isinstance(obj, list):
        return [dict(x, _origin=origin) for x in obj if isinstance(x, dict)]
    if not isinstance(obj, dict):
        return []
    for key in ("glossary", "terms", "term_table", "terminology"):
        v = obj.get(key)
        if isinstance(v, list):
            return [dict(x, _origin=origin) for x in v if isinstance(x, dict)]
    return []


def _normalize_glossary(items: list) -> list:
    out = []
    for it in items:
        src = it.get("source", it.get("src", it.get("term", "")))
        tgt = it.get("target", it.get("tgt", it.get("standard", it.get("translation", ""))))
        if not src and not tgt:
            continue
        full = it.get("full", it.get("full_form", ""))
        abbr = it.get("abbr", it.get("abbreviation", ""))
        out.append({
            "source": src, "target": tgt,
            "domain": it.get("domain", ""),
            "first_use": it.get("first_use", ""),
            "status": str(it.get("status", "")).strip().lower(),
            "full": full, "abbr": abbr,
            "origin": it.get("_origin", "input"),
        })
    return out


def _occurrences(text: str, term: str) -> int:
    if not term or not text:
        return 0
    if re.fullmatch(r"[a-z][a-z0-9 ./-]*", str(term).lower()):
        return len(re.findall(r"(?<![a-z])" + re.escape(str(term).lower()) + r"(?![a-z])", text.lower()))
    if len(str(term)) == 1 and re.fullmatch(r"[\u4e00-\u9fff]", str(term)):
        return len(_cjk_term_matches(text, str(term)))
    return text.count(str(term))


# ---------------------------------------------------------------------------
# Hedge / negation / semantic-conservation checks
# ---------------------------------------------------------------------------

# 单字中文限定词的同形字护栏：应/会 等单字术语只在语气助动词语境命中，
# 不在「应用/适应/对应/会议/学会/机会」等合成词里命中（避免名词性用法被误当语气词
# 造成 L1–L5 阶梯误报）。键=术语，值=(前字禁集, 后字禁集)：术语紧邻的前/后汉字
# 落在禁集内时该处不命中。只对词典里显式登记的单字术语生效，多字术语不受影响。
_CJK_SINGLE_GUARDS = {
    "应": ("适反响相效供感回呼内报照顺答因",
           "用该当对变试答急付聘邀接酬验诺激力声届召运募征"),
    "会": ("大委学社协教开闭集工国聚宴舞年赛展约峰茶酒组议盛堂照都全例机理常总可",
           "议员长馆面诊战晤籍徽费务考审场计期师所话客章友址"),
}


def _cjk_term_matches(text: str, term: str) -> list:
    """返回术语在文本中的命中位置列表；单字 CJK 术语应用同形字护栏。"""
    if not term or term not in text:
        return []
    if len(term) == 1 and re.fullmatch(r"[\u4e00-\u9fff]", term):
        prev_forbid, next_forbid = _CJK_SINGLE_GUARDS.get(term, ("", ""))
        hits = []
        start = 0
        while True:
            i = text.find(term, start)
            if i < 0:
                break
            p = text[i - 1] if i > 0 else ""
            n = text[i + 1] if i + 1 < len(text) else ""
            if not (p in prev_forbid or n in next_forbid):
                hits.append(i)
            start = i + 1
        return hits
    return [m.start() for m in re.finditer(re.escape(term), text)]


def _term_hits(text: str, terms) -> set:
    low = text.lower()
    hits = set()
    for t in terms:
        t = str(t)
        if not t:
            continue
        if re.fullmatch(r"[a-z][a-z0-9 ./-]*", t.lower()):
            if re.search(r"(?<![a-z])" + re.escape(t.lower()) + r"(?![a-z])", low):
                hits.add(t)
        elif len(t) == 1 and re.fullmatch(r"[\u4e00-\u9fff]", t):
            if _cjk_term_matches(low, t):
                hits.add(t)
        elif t in low:
            hits.add(t)
    return hits


def _dedupe_problems(problems: list) -> list:
    """同一错误码只保留一条（优先保留带细节的 'code=detail' 条目）。"""
    best, order = {}, []
    for p in problems:
        code = str(p).split("=", 1)[0]
        if code in best:
            if "=" in str(p):
                best[code] = p
        else:
            best[code] = p
            order.append(code)
    return [best[c] for c in order]


def _hedge_flips(original: str, polished: str, weak: set, strong: set) -> list:
    """Detect weak->strong (strengthened) and strong->weak (weakened) at the given
    sentence level. Both directions are '没改坏' violations."""
    issues = []
    o_weak = _term_hits(original, weak)
    o_strong = _term_hits(original, strong)
    p_weak = _term_hits(polished, weak)
    p_strong = _term_hits(polished, strong)
    if (o_weak - p_weak) and (p_strong - o_strong):
        issues.append("hedge_strengthened")
    if (o_strong - p_strong) and (p_weak - o_weak):
        issues.append("hedge_weakened")
    return issues


def _level_term_counts(text: str, terms) -> dict:
    """逐词统计层级术语出现次数（术语可在同句内重复出现）。"""
    deltas = {}
    for t in (str(t) for t in (terms or [])):
        if not t:
            continue
        n = _occurrences(text, t)
        if n:
            deltas[t] = n
    return deltas


def _hedge_ladder_issues(original: str, polished: str, weak: set, strong: set,
                         ladder: dict) -> list:
    """限定强度五级阶梯（L1 最确定 → L5 最弱）：同一句子内出现的最强层级
    发生任何方向的漂移都判 fail（hedge_strengthened / hedge_weakened）。
    兼容旧强弱集合（weak/strong 词汇表双向检查）；ladder 缺失时仅用旧规则。

    另做次数级漂移检查（防同级第二词掩盖单处升降格）：同一层级术语次数减少
    且更弱层级术语次数增加 → hedge_weakened；更弱层级减少且更强层级增加 →
    hedge_strengthened。例："we will focus ... and will not discuss" 的
    第一处 will→may 会被第二个 will 掩盖最强层级不漂移，次数级检查仍能抓出。
    只做单向判定（仅一侧出现新增层级），双向同时出现时交给最强层级规则，
    避免误报；同级替换（may→might）次数不跨级，不报。
    """
    problems = []
    problems.extend(_hedge_flips(original, polished, weak, strong))
    if isinstance(ladder, dict) and ladder:
        o_hits = {lv: _term_hits(original, terms)
                  for lv, terms in ladder.items() if isinstance(terms, list)}
        p_hits = {lv: _term_hits(polished, terms)
                  for lv, terms in ladder.items() if isinstance(terms, list)}

        def _strongest(hits: dict):
            lvs = [lv for lv, h in hits.items() if h]
            if not lvs:
                return None, None
            lv = min(lvs, key=lambda x: _LEVEL_ORDER.get(x, 9))
            return lv, sorted(hits[lv])[0]

        o_lv, o_term = _strongest(o_hits)
        p_lv, p_term = _strongest(p_hits)
        if o_lv and p_lv and o_lv != p_lv:
            o_rank = _LEVEL_ORDER.get(o_lv, 9)
            p_rank = _LEVEL_ORDER.get(p_lv, 9)
            if p_rank < o_rank:
                problems.append(f"hedge_strengthened={o_term}({o_lv})->{p_term}({p_lv})")
            else:
                problems.append(f"hedge_weakened={o_term}({o_lv})->{p_term}({p_lv})")
        # 次数级漂移补漏：同层术语次数减少 + 更弱/更强层新增（单向）
        o_counts = {lv: _level_term_counts(original, terms)
                    for lv, terms in ladder.items() if isinstance(terms, list)}
        p_counts = {lv: _level_term_counts(polished, terms)
                    for lv, terms in ladder.items() if isinstance(terms, list)}
        for lv in sorted(o_counts, key=lambda x: _LEVEL_ORDER.get(x, 9)):
            removed = [t for t, n in o_counts[lv].items() if p_counts.get(lv, {}).get(t, 0) < n]
            if not removed:
                continue
            rk = _LEVEL_ORDER.get(lv, 9)
            up = {l2: [t for t, n in p_counts[l2].items() if o_counts.get(l2, {}).get(t, 0) < n]
                  for l2 in p_counts if _LEVEL_ORDER.get(l2, 9) < rk}
            down = {l2: [t for t, n in p_counts[l2].items() if o_counts.get(l2, {}).get(t, 0) < n]
                    for l2 in p_counts if _LEVEL_ORDER.get(l2, 9) > rk}
            up = {l2: ts for l2, ts in up.items() if ts}
            down = {l2: ts for l2, ts in down.items() if ts}
            if down and not up:
                l2 = sorted(down, key=lambda x: _LEVEL_ORDER.get(x, 9))[0]
                problems.append(
                    f"hedge_weakened={sorted(removed)[0]}({lv})->{sorted(down[l2])[0]}({l2})")
            elif up and not down:
                l2 = sorted(up, key=lambda x: _LEVEL_ORDER.get(x, 9))[0]
                problems.append(
                    f"hedge_strengthened={sorted(removed)[0]}({lv})->{sorted(up[l2])[0]}({l2})")
    return _dedupe_problems(problems)


def _causal_pair_issues(original: str, polished: str, causal_pairs: list) -> list:
    """双向因果升降格：关联词（associated with 等）→ 因果词（causes 等）判
    causal_strengthened；反向判 causal_weakened。只在该词对中一侧被删且另一侧
    新出现时报告（两侧同现或同侧替换不报）。"""
    problems = []
    for pair in causal_pairs or []:
        weak_terms = pair.get("weak", []) if isinstance(pair, dict) else []
        strong_terms = pair.get("strong", []) if isinstance(pair, dict) else []
        o_w = _term_hits(original, weak_terms)
        o_s = _term_hits(original, strong_terms)
        p_w = _term_hits(polished, weak_terms)
        p_s = _term_hits(polished, strong_terms)
        if (o_w - p_w) and (p_s - o_s):
            problems.append(f"causal_strengthened={sorted(o_w - p_w)[0]}->{sorted(p_s - o_s)[0]}")
        if (o_s - p_s) and (p_w - o_w):
            problems.append(f"causal_weakened={sorted(o_s - p_s)[0]}->{sorted(p_w - o_w)[0]}")
    return _dedupe_problems(problems)


def _phrase_hit(text: str, phrase: str) -> bool:
    """多词短语的整词匹配（大小写不敏感）：'is excluded' 不会命中
    'cannot be excluded' 内部的子串。含中文的短语不使用 \\b 边界——
    \\b 在相邻汉字之间恒不成立，会导致中文辖域对（不全是≠都没有）永不命中，
    改为按字面子串匹配（中文词间无空格，子串即词）。"""
    if not phrase:
        return False
    if re.search(r"[\u4e00-\u9fff]", phrase):
        return phrase in text
    return bool(re.search(r"\b" + re.escape(phrase) + r"\b", text, re.IGNORECASE))


def _negation_scope_issues(original: str, polished: str, neg_pairs: list) -> list:
    """否定辖域精确对：not all≠none、did not show≠showed no、
    cannot be excluded≠is excluded。一侧被删且另一侧新出现（任意方向）都判
    negation_scope_changed（fail）。"""
    problems = []
    for pair in neg_pairs or []:
        if not isinstance(pair, dict):
            continue
        a = str(pair.get("a", ""))
        b = str(pair.get("b", ""))
        if not a or not b:
            continue
        a_o, b_o = _phrase_hit(original, a), _phrase_hit(original, b)
        a_p, b_p = _phrase_hit(polished, a), _phrase_hit(polished, b)
        if (a_o and not a_p) and (not b_o and b_p):
            problems.append(f"negation_scope_changed={a}->{b}")
        if (b_o and not b_p) and (not a_o and a_p):
            problems.append(f"negation_scope_changed={b}->{a}")
    return _dedupe_problems(problems)


def _synonym_blacklist_issues(original: str, polished: str, blacklist: list) -> list:
    """同义替换黑名单（双向）：validate≠verify、estimate≠calculate、
    significant≠important 等。一侧被删且另一侧新出现判 synonym_blacklist（fail）。"""
    problems = []
    for pair in blacklist or []:
        if not isinstance(pair, dict):
            continue
        terms = pair.get("terms", [])
        counters = pair.get("counterparts", [])
        o_t = _term_hits(original, terms)
        o_c = _term_hits(original, counters)
        p_t = _term_hits(polished, terms)
        p_c = _term_hits(polished, counters)
        if (o_t - p_t) and (p_c - o_c):
            problems.append(f"synonym_blacklist={sorted(o_t - p_t)[0]}->{sorted(p_c - o_c)[0]}")
        if (o_c - p_c) and (p_t - o_t):
            problems.append(f"synonym_blacklist={sorted(o_c - p_c)[0]}->{sorted(p_t - o_t)[0]}")
    return _dedupe_problems(problems)


def _number_fabricated(original_text: str, polished_text: str) -> list:
    """新增数字必须能溯源：改文中出现的数字/单位 span（number、number_unit）
    必须逐字出现在原文同段内，否则判 number_fabricated（fail）。
    段级对照（保守）：数字在段内换位不误报，凭空出现的新数字必报。"""
    orig_nums = {sp["span"] for sp in find_protected_spans(original_text)
                 if sp["type"] in ("number", "number_unit")}
    problems = []
    for sp in find_protected_spans(polished_text):
        if sp["type"] in ("number", "number_unit") and sp["span"] not in orig_nums:
            problems.append(f"number_fabricated={sp['span']}")
    return problems


def _negation_removed(original: str, polished: str) -> bool:
    return bool(_NEGATION_RE.search(original)) and not bool(_NEGATION_RE.search(polished))


def _sentence_checks(orig: str, pol: str, res: dict) -> list:
    """句级语义守恒检查（限定阶梯 + 因果升降格 + 否定范围/辖域 + 同义替换黑名单）。"""
    problems = []
    problems.extend(_hedge_ladder_issues(orig, pol, res["weak"], res["strong"], res["ladder"]))
    if _negation_removed(orig, pol):
        problems.append("negation_removed")
    problems.extend(_negation_scope_issues(orig, pol, res["neg_pairs"]))
    problems.extend(_causal_pair_issues(orig, pol, res["causal_pairs"]))
    problems.extend(_synonym_blacklist_issues(orig, pol, res["blacklist"]))
    return _dedupe_problems(problems)


def load_semantic_resources(skill_root: Path) -> dict:
    """加载语义守恒资源：hedging_lexicon.json（weak/strong + L1–L5 阶梯 +
    因果词对 + 否定辖域对）+ synonym_blacklist.json。"""
    lexicon = C.read_json(skill_root / "resources" / "hedging_lexicon.json", {})
    weak = set(lexicon.get("weak_hedging", []))
    strong = set(lexicon.get("strong_definite", []))
    ladder = {str(k): v for k, v in lexicon.get("hedge_ladder", {}).items()
              if isinstance(v, list)}
    causal_pairs = [p for p in lexicon.get("causal_pairs", []) if isinstance(p, dict)]
    neg_pairs = [p for p in lexicon.get("negation_scope_pairs", []) if isinstance(p, dict)]
    blacklist = [p for p in C.read_json(skill_root / "resources" / "synonym_blacklist.json", {})
                 .get("pairs", []) if isinstance(p, dict)]
    return {"weak": weak, "strong": strong, "ladder": ladder,
            "causal_pairs": causal_pairs, "neg_pairs": neg_pairs, "blacklist": blacklist}


def _similarity(a: str, b: str) -> float:
    """difflib.SequenceMatcher 字符级相似度（0–1），先在 normalize_quote 下归一。"""
    a = C.normalize_quote(a)
    b = C.normalize_quote(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _similarity_problems(sim: float, etype: str) -> list:
    """相似度阈值：整句相似度 <0.30 判 rewrite_not_edit；grammar 类改动
    相似度 <0.75 判 type_mismatch（差异超过语法级改动的合理范围）。"""
    problems = []
    if sim < REWRITE_SIM_THRESHOLD:
        problems.append(f"rewrite_not_edit(sim={sim:.2f})")
    if str(etype) == "grammar" and sim < GRAMMAR_SIM_THRESHOLD:
        problems.append(f"type_mismatch(sim={sim:.2f},type=grammar)")
    return problems


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------

_SENT_POS_RE = re.compile(r"^(seg-\d+)-s(\d+)$")


def _check_changes(changes: list, edit_types: set, segments: list, polished_map: dict) -> tuple:
    """Return (checks, issues, warnings) for the change-record table.

    除五要素与可回溯外，还做相似度阈值检查：修改位置能映射到单句时用整句对
    比较（<0.30 判 rewrite_not_edit；grammar 类 <0.75 判 type_mismatch），
    否则退化为原文/改文字段对比较（片段过短则跳过，避免单介词替换误报）。
    """
    checks, issues, warnings = [], [], []
    seg_texts = {s["id"]: s["text"] for s in segments}
    for c in changes:
        problems = []
        for f in ("position", "original", "revised", "type", "reason"):
            if not str(c.get(f, "")).strip():
                problems.append(f"missing_{f}")
        ctype = str(c.get("type", ""))
        if ctype and ctype not in edit_types:
            problems.append(f"unmapped_edit_type={ctype}")
        # traceability: original must be verbatim (normalized) in the source,
        # revised must be verbatim (normalized) in the polished text.
        pos = str(c.get("position", ""))
        orig = str(c.get("original", ""))
        rev = str(c.get("revised", ""))
        seg = next((s for s in segments if pos == s["id"] or pos.startswith(s["id"] + "-")), None)
        src_text = seg["text"] if seg else "\n\n".join(seg_texts.values())
        dst_text = polished_map.get(seg["id"], "") if seg else "\n\n".join(polished_map.values())
        if orig and C.normalize_quote(orig) not in C.normalize_quote(src_text):
            warnings.append(f"unverifiable_original={pos}")
        if rev and C.normalize_quote(rev) not in C.normalize_quote(dst_text):
            warnings.append(f"unverifiable_revised={pos}")
        # no_change 行只允许原文==改文（覆盖度证据，不允许冒充真实修改）
        if ctype == "no_change" and C.normalize_quote(orig) != C.normalize_quote(rev):
            problems.append("no_change_mismatch")
        # 相似度阈值：优先整句对照，无法映射到单句时退化为字段片段对照
        cmp_o, cmp_r, sentence_scoped = orig, rev, False
        m = _SENT_POS_RE.match(pos)
        if m and seg:
            sid2, idx = m.group(1), int(m.group(2)) - 1
            orig_sents = [x["text"] for x in seg.get("sentences", [])]
            pol_sents = _split_sentences(polished_map.get(sid2, seg["text"]))
            if orig_sents and len(orig_sents) == len(pol_sents) and 0 <= idx < len(orig_sents):
                cmp_o, cmp_r, sentence_scoped = orig_sents[idx], pol_sents[idx], True
        if min(len(C.normalize_quote(cmp_o)), len(C.normalize_quote(cmp_r))) >= SIM_MIN_LEN:
            sim = _similarity(cmp_o, cmp_r)
            problems.extend(_similarity_problems(sim, ctype))
        checks.append({"id": pos or f"change-{len(checks) + 1}", "pass": not problems,
                       "problems": problems})
        issues.extend(problems)
    return checks, issues, warnings


def _build_no_change_rows(segments: list, polished_map: dict) -> list:
    """未改句也留 no-change 行（覆盖度证据）：整段未改时留段级行；段内有改时
    对逐句映射成功的未改句留句级行。行不进 result.changes，只在 changes.csv
    与 before_after.md 附录输出。"""
    rows = []
    for s in segments:
        sid = s["id"]
        pol = polished_map.get(sid, "")
        if C.normalize_quote(pol) == C.normalize_quote(s["text"]):
            rows.append({"position": sid, "original": s["text"], "revised": pol or s["text"],
                         "type": "no_change", "reason": "本段未做任何修改（原样交付，覆盖度证据）。"})
            continue
        orig_sents = [x["text"] for x in s.get("sentences", [])]
        pol_sents = _split_sentences(pol)
        if orig_sents and len(orig_sents) == len(pol_sents):
            for i, (o, p) in enumerate(zip(orig_sents, pol_sents)):
                if C.normalize_quote(o) == C.normalize_quote(p):
                    rows.append({"position": f"{sid}-s{i + 1:02d}", "original": o,
                                 "revised": p, "type": "no_change",
                                 "reason": "本句未做修改（覆盖度证据）。"})
    return rows


_ACRONYM_RE = re.compile(r"\b[A-Z]{2,}\b")
_HYPHEN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*-[A-Za-z0-9]+\b")


def _light_consistency_warnings(pol_text: str) -> list:
    """无术语表时的轻量一致性回扫：缩写大小写混用、连字符/空格形式混用（仅 warning）。"""
    warnings = []
    if not pol_text:
        return warnings
    acronyms = set(a.lower() for a in _ACRONYM_RE.findall(pol_text))
    for a in sorted(acronyms):
        all_caps = re.search(r"\b" + re.escape(a.upper()) + r"\b", pol_text)
        title_case = re.search(r"\b" + re.escape(a.capitalize()) + r"\b", pol_text)
        if all_caps and title_case:
            warnings.append(f"inconsistent_casing={a}")
    for h in _HYPHEN_RE.findall(pol_text):
        spaced = " ".join(h.split("-"))
        if spaced.lower() in pol_text.lower():
            warnings.append(f"inconsistent_hyphenation={h}")
    return warnings[:20]


def _glossary_checks(segments: list, polished_map: dict, glossary: list) -> tuple:
    """Locked terms must be applied uniformly; abbreviation first-use is a warning.

    term_table 只收录「实际命中」的条目；包内默认术语（origin=default）在
    原文/改文中均未命中时不进表（避免 0/0 噪声），命中时标注 default=true。
    """
    issues, warnings, term_table = [], [], []
    full_text = "\n".join(s["text"] for s in segments)
    pol_text = "\n".join(polished_map.get(s["id"], "") for s in segments)
    for g in glossary:
        sources = g["source"] if isinstance(g["source"], list) else [g["source"]]
        targets = g["target"] if isinstance(g["target"], list) else [g["target"]]
        orig_hits = sum(_occurrences(full_text, t) for t in sources if t)
        pol_hits = sum(_occurrences(pol_text, t) for t in targets if t)
        locked = g["status"] == "locked"
        consistent = not (locked and orig_hits > 0 and pol_hits == 0)
        if not consistent:
            issues.append(f"locked_term_missing={g.get('target')}")
        is_default = g.get("origin") == "default"
        if is_default and orig_hits == 0 and pol_hits == 0:
            continue  # 默认术语未命中：不进 term_table，避免 0/0 噪声
        term_table.append({
            "source": sources, "target": targets, "domain": g.get("domain", ""),
            "first_use": g.get("first_use", ""), "status": g.get("status") or "open",
            "hits_original": orig_hits, "hits_polished": pol_hits, "consistent": consistent,
            "default": is_default,
        })
        # abbreviation first-use: warning only
        if g.get("full") and g.get("abbr"):
            abbr_hit_paras = [s for s in segments if _occurrences(polished_map.get(s["id"], ""), g["abbr"]) > 0]
            if abbr_hit_paras:
                first = abbr_hit_paras[0]
                first_text = polished_map.get(first["id"], "")
                if _occurrences(first_text, g["abbr"]) > 0 and _occurrences(first_text, g["full"]) == 0:
                    warnings.append(f"abbr_not_expanded_at_first_use={g.get('abbr')}")
    # 无术语表时的轻量一致性回扫
    if not glossary:
        warnings.extend(_light_consistency_warnings(pol_text))
    return issues, warnings, term_table


def cmd_verify(wk_dir: Path, skill_root: Path, result: dict) -> dict:
    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    polished_data = C.read_json(wk_dir / "polished.json", {})
    polished_segs = polished_data.get("segments", [])
    changes_data = C.read_json(wk_dir / "changes.json", {})
    changes = changes_data.get("changes", [])
    res = load_semantic_resources(skill_root)
    edit_types = set(C.read_json(skill_root / "resources" / "edit_types.json", {}).get("edit_types", {}).keys())
    glossary = load_glossary(C.input_dir(), skill_root)

    pol_map = {s.get("id"): s.get("polished", "") for s in polished_segs if isinstance(s, dict)}
    checks = []
    issues = []
    coverage_done = 0

    for s in segments:
        sid = s["id"]
        orig = s["text"]
        pol = pol_map.get(sid, "")
        problems = []
        if not pol.strip():
            problems.append("no_polish")
        else:
            coverage_done += 1
            for sp in s.get("protected", []):
                if not _protected_present(sp["span"], sp["type"], pol):
                    problems.append(f"protected_changed={sp['span']} ({sp['type']})")
            # 新增数字溯源：改文里出现的数字/单位必须逐字存在于原文同段
            problems.extend(_number_fabricated(orig, pol))
            # sentence-level semantic conservation
            orig_sents = [x["text"] for x in s.get("sentences", [])]
            pol_sents = _split_sentences(pol)
            if orig_sents and len(orig_sents) == len(pol_sents):
                for o, p in zip(orig_sents, pol_sents):
                    problems.extend(_sentence_checks(o, p, res))
            else:
                problems.extend(_sentence_checks(orig, pol, res))
        checks.append({"id": sid, "pass": not problems, "problems": problems})
        issues.extend(problems)

    # glossary/terminology
    g_issues, g_warnings, term_table = _glossary_checks(segments, pol_map, glossary)
    issues.extend(g_issues)
    if g_issues:
        # locked_term_missing 等术语失败必须计入 fail_count（此前只进 issues，
        # 不生成失败 check，导致 status=locked 术语缺失时 status 仍可能判 ok）。
        # 单独一条 check 只用于失败计数；术语修复需人工按术语表改回，repair 不做机械回退。
        checks.append({"id": "glossary", "pass": False, "problems": g_issues})

    # change records
    c_checks, c_issues, c_warnings = _check_changes(changes, edit_types, segments, pol_map)
    checks.extend(c_checks)
    issues.extend(c_issues)
    warnings = g_warnings + c_warnings

    fail_count = sum(1 for c in checks if not c["pass"])
    verification = {
        "checks": checks, "fail_count": fail_count, "warn_count": len(warnings),
        "segments_total": len(segments), "segments_polished": coverage_done,
        "changes_count": len(changes), "glossary_terms": len(glossary),
        "issues": issues[:60], "warnings": warnings[:60],
    }
    # 保留此前已落盘的 selftest / rejected_changes 等结果（merge 而非覆盖）：
    # 先取 result.json 里已有的，再回退到 verification.json。
    selftest = None
    prev_rv = result.get("verification")
    if isinstance(prev_rv, dict) and prev_rv.get("selftest") is not None:
        selftest = prev_rv["selftest"]
    prev_ver = C.read_json(wk_dir / "verification.json", {})
    if selftest is None and isinstance(prev_ver, dict):
        selftest = prev_ver.get("selftest")
    if selftest is not None:
        verification["selftest"] = selftest
    # repair 已写入的 rejected_changes（被护栏回退的编辑）作为历史证据保留，
    # 不被后续 verify 静默丢弃。
    rejected = None
    if isinstance(prev_ver, dict) and prev_ver.get("rejected_changes") is not None:
        rejected = prev_ver["rejected_changes"]
    if isinstance(prev_rv, dict) and prev_rv.get("rejected_changes") is not None:
        rejected = prev_rv["rejected_changes"]
    if rejected is not None:
        verification["rejected_changes"] = rejected
    C.write_json(wk_dir / "verification.json", verification)
    new_rv = {"checks": checks, "fail_count": fail_count, "warn_count": len(warnings)}
    if selftest is not None:
        new_rv["selftest"] = selftest
    if rejected is not None:
        new_rv["rejected_changes"] = rejected
    result["verification"] = new_rv
    result["coverage"] = {"segments_total": len(segments), "segments_polished": coverage_done,
                          "changes": len(changes), "fail_count": fail_count,
                          "glossary_terms": len(glossary), "warnings": len(warnings)}
    C.write_result(result)
    print(json.dumps({"segments": len(segments), "polished": coverage_done,
                      "changes": len(changes), "fail_count": fail_count,
                      "warnings": len(warnings), "issues": issues[:20]}, ensure_ascii=False))
    return verification


# ---------------------------------------------------------------------------
# repair (deterministic revert)
# ---------------------------------------------------------------------------

_MECHANICAL_RE = re.compile(
    r"^(protected_changed|hedge_strengthened|hedge_weakened|negation_removed|"
    r"negation_scope_changed|causal_strengthened|causal_weakened|synonym_blacklist|"
    r"number_fabricated|rewrite_not_edit|type_mismatch|no_polish)"
)


def _sentence_failures(segments: list, polished_map: dict, res: dict) -> dict:
    """把机械性校验失败定位到句并附原因：{seg_id: {sentence_index: [reasons]}}。

    句子数不一致时无法逐句映射，返回整段所有句子索引（调用方按整段回退处理）。
    新增数字（number_fabricated）定位到改文中包含该数字的句子。
    """
    failures = {}
    for s in segments:
        sid = s["id"]
        pol = polished_map.get(sid, "")
        orig_sents = [x["text"] for x in s.get("sentences", [])]
        pol_sents = _split_sentences(pol)
        fail_map = {}
        if orig_sents and len(orig_sents) == len(pol_sents):
            for i, (o, p) in enumerate(zip(orig_sents, pol_sents)):
                reasons = _sentence_checks(o, p, res)
                if reasons:
                    fail_map[i] = reasons
            # 段落级 protected span 定位到包含它的句子（按数字边界匹配，防
            # span 被引用 [49] 等更长数字内的片段掩盖而定位到错误句子）
            for sp in s.get("protected", []):
                if not _protected_present(sp["span"], sp["type"], pol):
                    for i, o in enumerate(orig_sents):
                        if _protected_present(sp["span"], sp["type"], o):
                            fail_map.setdefault(i, []).append(
                                f"protected_changed={sp['span']} ({sp['type']})")
                            break
            # 新增数字定位到改文中包含该数字的句子（数字边界匹配）
            orig_nums = {x["span"] for x in find_protected_spans(s["text"])
                         if x["type"] in ("number", "number_unit")}
            fab = [(x["span"], x["type"]) for x in find_protected_spans(pol)
                   if x["type"] in ("number", "number_unit") and x["span"] not in orig_nums]
            for f, ftype in fab:
                for i, ps in enumerate(pol_sents):
                    if _protected_present(f, ftype, ps):
                        fail_map.setdefault(i, []).append(f"number_fabricated={f}")
                        break
        else:
            for i in range(len(orig_sents)):
                fail_map[i] = ["segment_revert"]
        failures[sid] = fail_map
    return failures


def cmd_repair(wk_dir: Path, skill_root: Path, result: dict) -> dict:
    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    polished_data = C.read_json(wk_dir / "polished.json", {})
    polished_segs = polished_data.get("segments", [])
    changes = C.read_json(wk_dir / "changes.json", {}).get("changes", [])
    verification = C.read_json(wk_dir / "verification.json", {})

    res = load_semantic_resources(skill_root)

    # 只对「机械性校验失败」的段/句回退；风格类问题不回退。
    # 段级检查（id=seg-XXX）→ 整段候选；句级/修改级检查（id=seg-XXX-sNN）
    # （如 rewrite_not_edit / type_mismatch）→ 定位到对应句子回退。
    fail_segs = set()
    fail_sents = set()
    for c in verification.get("checks", []):
        cid = str(c.get("id", ""))
        if not c.get("pass") and any(_MECHANICAL_RE.match(str(p)) for p in c.get("problems", [])):
            m = _SENT_POS_RE.match(cid)
            if m:
                fail_sents.add((m.group(1), int(m.group(2)) - 1))
            elif cid.startswith("seg-"):
                fail_segs.add(cid)

    pol_map = {s.get("id"): s.get("polished", "") for s in polished_segs if isinstance(s, dict)}
    failures = _sentence_failures(segments, pol_map, res)
    # 合并修改级失败（rewrite_not_edit/type_mismatch 等）到句级失败，
    # 并确保所在段进入回退候选（段本身可能没有段级机械失败）。
    for sid, idx in fail_sents:
        failures.setdefault(sid, {}).setdefault(idx, []).append("change_check_failed")
        fail_segs.add(sid)

    reverted_segments = []
    reverted_sentences = []
    new_segs = []
    for s in polished_segs:
        sid = s.get("id")
        if sid not in fail_segs or sid not in failures or not failures[sid]:
            new_segs.append(s)
            continue
        orig_seg = next((x for x in segments if x["id"] == sid), None)
        if not orig_seg:
            new_segs.append(s)
            continue
        orig_sents = [x["text"] for x in orig_seg.get("sentences", [])]
        pol_sents = _split_sentences(s.get("polished", ""))
        # 无法逐句映射 → 整段回退（保守，避免保留坏句）
        if not orig_sents or len(orig_sents) != len(pol_sents):
            new_segs.append({"id": sid, "polished": orig_seg["text"], "reverted": True})
            reverted_segments.append(sid)
            continue
        rebuilt = []
        for i, ps in enumerate(pol_sents):
            if i in failures[sid]:
                rebuilt.append(orig_sents[i])
                reverted_sentences.append(f"{sid}-s{i + 1:02d}")
            else:
                rebuilt.append(ps)
        new_segs.append({"id": sid, "polished": " ".join(rebuilt),
                         "reverted_sentences": [f"{sid}-s{i + 1:02d}" for i in sorted(failures[sid])]})

    def _is_dropped(pos: str) -> bool:
        pos = str(pos or "")
        if pos in reverted_segments:
            return True
        if pos in reverted_sentences:
            return True
        for rid in reverted_segments:
            if pos == rid or pos.startswith(rid + "-"):
                return True
        return False

    kept_changes = [c for c in changes if not _is_dropped(c.get("position", ""))]
    # 被护栏回退的编辑显式记录（rejected_changes），不静默丢弃：
    # 每条带被拒原因（该句命中的机械性失败码）。
    rejected_changes = []
    for c in changes:
        pos = str(c.get("position", ""))
        if not _is_dropped(pos):
            continue
        reasons = []
        for chk in verification.get("checks", []):
            if chk.get("id") == pos and not chk.get("pass"):
                reasons.extend(str(p) for p in chk.get("problems", [])
                               if _MECHANICAL_RE.match(str(p)))
        m = _SENT_POS_RE.match(pos)
        if m:
            reasons.extend(failures.get(m.group(1), {}).get(int(m.group(2)) - 1, []))
        elif pos in reverted_segments:
            reasons.append("segment_reverted")
        rejected_changes.append({
            "position": pos, "original": c.get("original", ""),
            "revised": c.get("revised", ""), "type": c.get("type", ""),
            "reason": c.get("reason", ""),
            "reject_reasons": sorted(set(reasons)) or ["sentence_reverted_by_repair"],
        })

    C.write_json(wk_dir / "polished.json", {"segments": new_segs})
    C.write_json(wk_dir / "changes.json", {"changes": kept_changes})
    C.write_json(wk_dir / "rejected_changes.json", {"rejected_changes": rejected_changes})
    # re-run verify so verification.json stays truthful
    ver = cmd_verify(wk_dir, skill_root, result)
    ver["reverted_segments"] = reverted_segments
    ver["reverted_sentences"] = reverted_sentences
    ver["rejected_changes"] = rejected_changes
    C.write_json(wk_dir / "verification.json", ver)
    rv = result.setdefault("verification", {})
    rv["rejected_changes"] = rejected_changes
    rv["reverted_segments"] = reverted_segments
    rv["reverted_sentences"] = reverted_sentences
    result["coverage"]["reverted_segments"] = len(reverted_segments)
    result["coverage"]["reverted_sentences"] = len(reverted_sentences)
    result["coverage"]["rejected_changes"] = len(rejected_changes)
    # 直接覆盖而非 setdefault：result.json 里可能残留上一轮 verify/repair 的旧 changes，
    # 否则 repair 后的 result.changes 与 work/changes.json 不一致（复跑场景）。
    result["changes"] = kept_changes
    if rejected_changes:
        result.setdefault("uncertainty", []).append(
            f"{len(rejected_changes)} 处修改被护栏回退（详见 verification.rejected_changes 与 "
            "work/rejected_changes.json），其余内容保留，请人工复核后重新逐句润色。"
        )
    C.write_result(result)
    print(json.dumps({"reverted_segments": reverted_segments,
                      "reverted_sentences": reverted_sentences,
                      "rejected_changes": len(rejected_changes),
                      "kept_changes": len(kept_changes),
                      "fail_count": ver.get("fail_count", 0)}, ensure_ascii=False))
    return ver


# ---------------------------------------------------------------------------
# selftest (negative paths)
# ---------------------------------------------------------------------------

def cmd_selftest(skill_root: Path, wk_dir: Path, result: dict) -> dict:
    res = load_semantic_resources(skill_root)
    cases = [
        ("number_tampering", "The accuracy is 95%.", "The accuracy is 96%."),
        ("unit_change", "The dose was 10 mg/kg.", "The dose was 10 μg/kg."),
        ("hedge_strengthening", "This may improve results.", "This will improve results."),
        ("hedge_weakening", "This confirms the result.", "This may suggest the result."),
        ("citation_deletion", "As shown in [12].", "As shown in the literature."),
        ("figure_ref_change", "As shown in Figure 3.", "As shown in Figure 4."),
        ("math_change", "We use $E=mc^2$.", "We use $E=mc^3$."),
        ("negation_removal", "This is not significant.", "This is significant."),
        ("cjk_hedge_strengthening", "这可能提高性能。", "这会提高性能。"),
        ("cjk_hedge_weakening", "结果证实了该假设。", "结果可能提示该假设。"),
        ("cjk_negation_removal", "结果并不显著。", "结果显著。"),
        ("cjk_number_tampering", "准确率为 95%。", "准确率为 96%。"),
        # 新增负路径：百分数、斜杠数字对、版本号被篡改必须被拒
        ("percent_tampering", "The GLUE score is 80.5%.", "The GLUE score is 80.6%."),
        ("slash_pair_tampering", "Model sizes are 110M/340M.", "Model sizes are 110M/360M."),
        ("version_tampering", "We benchmark on SQuAD v1.1.", "We benchmark on SQuAD v1.2."),
        # 新增负路径（LoRA 盲点）：存储单位与千分位逗号数字被篡改必须被拒
        ("storage_unit_tampering_b", "The model has 175B parameters.", "The model has 176B parameters."),
        ("storage_unit_tampering_gb", "The model uses 350GB of memory.", "The model uses 351GB of memory."),
        ("storage_unit_tampering_mb", "The cache is 35MB.", "The cache is 36MB."),
        ("storage_unit_tampering_tb", "It writes 1.2TB to disk.", "It writes 1.3TB to disk."),
        ("thousands_comma_tampering", "The GPU has 12,288 cores.", "The GPU has 12,289 cores."),
        ("comma_multiplier_tampering", "The speedup is 10,000×.", "The speedup is 11,000×."),
        # v1.4.0 新增负路径：单位大小写（mM≠mm）、L1–L5 阶梯漂移、因果升降格、
        # 否定辖域精确对、同义替换黑名单、凭空新增数字必须被拒
        ("unit_case_mM_to_mm", "The concentration was 10 mM.", "The concentration was 10 mm."),
        ("unit_case_mm_to_mM", "The length was 10 mm.", "The length was 10 mM."),
        ("hedge_ladder_show_to_demonstrate", "We show that the method converges.",
         "We demonstrate that the method converges."),
        ("hedge_ladder_demonstrate_to_may", "The data demonstrates the effect.",
         "The data may reflect the effect."),
        ("causal_upgrade_associated_to_causes", "Smoking is associated with lung cancer.",
         "Smoking causes lung cancer."),
        ("causal_downgrade_causes_to_associated", "Smoking causes lung cancer.",
         "Smoking is associated with lung cancer."),
        ("negation_scope_not_all_to_none", "Not all participants completed the study.",
         "None of the participants completed the study."),
        ("negation_scope_did_not_show", "The treatment did not show a significant difference.",
         "The treatment showed no difference."),
        ("negation_scope_cannot_excluded", "A residual effect cannot be excluded.",
         "A residual effect is excluded."),
        ("synonym_validate_to_verify", "We validate the model on the test set.",
         "We verify the model on the test set."),
        ("synonym_verify_to_validate", "We verify the model on the test set.",
         "We validate the model on the test set."),
        ("synonym_estimate_to_calculate", "We estimate the total cost.",
         "We calculate the total cost."),
        ("synonym_significant_to_important", "The improvement is statistically significant.",
         "The improvement is statistically important."),
        ("number_fabricated", "We trained the model on GPUs.",
         "We trained the model on 42 GPUs."),
        # v1.4.1 新增负路径：数字 span 被更长数字（引用 [49]）掩盖、限定升降格
        # 被同句第二个同级词掩盖，都必须被拒
        ("number_masked_by_citation", "We super-resolve with 4× upscaling [49, 33, 5].",
         "We super-resolve with 8× upscaling [49, 33, 5]."),
        ("hedge_masked_by_second_will", "We will focus on A and will not discuss B.",
         "We may focus on A and will not discuss B."),
        # v1.4.2 新增负路径：乘号紧凑数字（16x16）被改必须被拒；cannot 否定被删必须被拒
        ("multiply_token_tampering", "Patch size is 16x16 pixels.",
         "Patch size is 14x16 pixels."),
        ("cannot_negation_removal", "This cannot be done with current hardware.",
         "This can be done with current hardware."),
        # v1.5.0 新增负路径：年代 token 被改、无逗号作者-年份引用被改必须被拒
        ("decade_tampering_20s", "The Roaring 20s of visual recognition began.",
         "The Roaring 30s of visual recognition began."),
        ("decade_tampering_2010s", "Looking back at the 2010s, the decade was marked by progress.",
         "Looking back at the 2020s, the decade was marked by progress."),
        ("citation_no_comma_tampering", "We follow Devlin et al. 2019 in masking.",
         "We follow Peters et al. 2019 in masking."),
        # v1.5.0 新增负路径：中文否定辖域精确对与中文限定阶梯（应↔可能）必须被拒
        ("cjk_negation_scope_buquanshi", "不全是参与者完成了随访。",
         "都没有参与者完成随访。"),
        ("cjk_negation_scope_bingfei", "并非所有样本都通过了筛选。",
         "没有一个样本通过了筛选。"),
        ("cjk_hedge_ying_to_keneng", "该模型应能提升下游任务性能。",
         "该模型可能提升下游任务性能。"),
        ("cjk_hedge_keneng_to_ying", "该模型可能提升下游任务性能。",
         "该模型应能提升下游任务性能。"),
    ]
    caught, missed = [], []
    for name, orig, pol in cases:
        problems = []
        for sp in find_protected_spans(orig):
            if not _protected_present(sp["span"], sp["type"], pol):
                problems.append(f"protected_changed={sp['span']}")
        problems.extend(_number_fabricated(orig, pol))
        problems.extend(_sentence_checks(orig, pol, res))
        (caught if problems else missed).append(name)
    # 对照用例（同义改写、同级限定替换等不得误报）
    control_cases = [
        ("control_hedge_same_level", "This may improve results.", "This might improve results."),
        ("control_negation_paraphrase", "The effect was not significant.",
         "There was no significant effect."),
        ("control_number_relocated", "We used 42 GPUs for training.",
         "For training, we used 42 GPUs."),
        ("control_synonym_allowed", "We evaluate the model.", "We assess the model."),
        ("control_not_all_kept", "Not all patients responded.", "Not all of the patients responded."),
        ("control_unit_case_kept", "The dose was 10 mM.", "The dose was 10 mM."),
        # v1.4.1 新增对照：仅删一个强限定词（不加弱词）、阶梯同级替换不得误报
        ("control_strong_removed_alone", "We will focus on A and will report B.",
         "We focus on A and will report B."),
        ("control_ladder_same_level_show_observe", "We show that the method works.",
         "We observe that the method works."),
        # v1.4.2 新增对照：形态否定改写（not necessary→unnecessary）保留否定，不得误报
        ("control_negation_merged_unnecessary", "This reliance on CNNs is not necessary.",
         "This reliance on CNNs is unnecessary."),
        # v1.5.0 新增对照：中文同级限定替换、同形字护栏（应用/会议不误当语气词）、
        # 年代 token 原样保留均不得误报
        ("control_cjk_same_level_yexu", "这可能提升性能。", "这也许提升性能。"),
        ("control_cjk_yingdang_same", "该模型应当满足实时性要求。",
         "该模型应该满足实时性要求。"),
        ("control_cjk_ying_compound", "该方法广泛应用于图像分类任务。",
         "该方法广泛用于图像分类任务。"),
        ("control_cjk_hui_compound", "该方法已在学术会议上得到验证。",
         "该方法可能已在学术论坛上得到验证。"),
        ("control_decade_kept", "Looking back at the 2010s, the field evolved.",
         "Looking back at the 2010s, the field developed."),
    ]
    control_ok, control_failed = [], []
    for name, orig, pol in control_cases:
        problems = []
        for sp in find_protected_spans(orig):
            if not _protected_present(sp["span"], sp["type"], pol):
                problems.append(f"protected_changed={sp['span']}")
        problems.extend(_number_fabricated(orig, pol))
        problems.extend(_sentence_checks(orig, pol, res))
        (control_failed if problems else control_ok).append(name)
    # 检测行为断言：期望 span 必须注册、噪声碎片 span 必须不出现
    detection_cases = [
        ("number_unit_percent",
         "The GLUE score is 80.5%.",
         {"have": [("80.5%", "number_unit")],
          "forbid": [("80.5%", "number"), ("5%", "number"), ("5", "number")]}),
        ("number_unit_suffix",
         "Total Parameters=110M and 340M.",
         {"have": [("110M", "number_unit"), ("340M", "number_unit")],
          "forbid": [("11", "number"), ("34", "number"), ("110", "number"), ("340", "number")]}),
        ("slash_pair_units",
         "Model sizes are 110M/340M.",
         {"have": [("110M/340M", "number_unit")],
          "forbid": [("11", "number"), ("34", "number"), ("110", "number"), ("340", "number")]}),
        ("slash_pair_versions",
         "We use v1.1/v2.0 of the toolkit.",
         {"have": [("v1.1/v2.0", "number")],
          "forbid": [("1", "number"), ("0", "number"), ("1.1", "number"), ("2.0", "number")]}),
        ("version_standalone",
         "We benchmark on SQuAD v1.1.",
         {"have": [("v1.1", "number")], "forbid": [("1", "number")]}),
        ("year_letter_in_citation",
         "As shown in (Peters et al., 2018a).",
         {"have": [("Peters et al., 2018a", "citation")],
          "forbid": [("2018a", "number_unit"), ("2018a", "number"), ("2018", "number")]}),
        # LoRA 盲点断言：存储单位整体注册为 number_unit，不拆碎片、不落裸数字
        ("number_unit_storage",
         "The model has 175B params, 350GB memory, 35MB cache and 1.2TB disk.",
         {"have": [("175B", "number_unit"), ("350GB", "number_unit"),
                   ("35MB", "number_unit"), ("1.2TB", "number_unit")],
          "forbid": [("175", "number"), ("350", "number"), ("35", "number"),
                     ("1.2", "number"), ("1", "number")]}),
        # LoRA 盲点断言：千分位逗号数字整体注册为一个 number token（逗号保留）
        ("number_thousands_comma",
         "The GPU has 12,288 cores and 10,000× speedup.",
         {"have": [("12,288", "number"), ("10,000", "number")],
          "forbid": [("12", "number"), ("288", "number"), ("10", "number"), ("000", "number")]}),
        # v1.4.2 断言：乘号紧凑数字整体注册为 number，不拆碎片、不落裸数字
        ("number_multiply_token",
         "Patch size is 16x16 and 2×2 and 3 × 3.",
         {"have": [("16x16", "number"), ("2×2", "number"), ("3 × 3", "number")],
          "forbid": [("16", "number"), ("2", "number"), ("3", "number")]}),
        # v1.4.3 断言：& 与单作者年份引用整体注册为 citation，年份不再落为裸数字
        ("citation_ampersand_and_single_author",
         "Zeiler & Fergus, 2013; Howard, 2014; Krizhevsky et al., 2012.",
         {"have": [("Zeiler & Fergus, 2013", "citation"),
                   ("Howard, 2014", "citation"),
                   ("Krizhevsky et al., 2012", "citation")],
          "forbid": [("2013", "number"), ("2014", "number"), ("2012", "number")]}),
        # v1.5.0 断言：无逗号作者-年份引用（et al./and + 4 位年）整体注册为 citation
        ("citation_et_al_no_comma",
         "We follow Devlin et al. 2019 and Peters and Doe 2018 in masking.",
         {"have": [("Devlin et al. 2019", "citation"),
                   ("Peters and Doe 2018", "citation")],
          "forbid": [("2019", "number"), ("2018", "number")]}),
        # v1.5.0 断言：年代 token（2010s/1980s/20s）注册为 number + tag=decade，
        # 不落 number_unit（秒）；20 ms/10 s 等真单位不受影响
        ("decade_labels",
         "The 2010s, the 1980s and the Roaring 20s marked the era; latency was 20 ms and 10 s.",
         {"have": [("2010s", "number", "decade"), ("1980s", "number", "decade"),
                   ("20s", "number", "decade"), ("20 ms", "number_unit"),
                   ("10 s", "number_unit")],
          "forbid": [("2010s", "number_unit"), ("1980s", "number_unit"),
                     ("20s", "number_unit"), ("2010", "number"), ("20", "number")]}),
    ]
    det_ok, det_failed = [], []
    for name, text, spec in detection_cases:
        got = {(sp["span"], sp["type"]): sp for sp in find_protected_spans(text)}
        problems = []
        for entry in spec["have"]:
            s, t = entry[0], entry[1]
            tag = entry[2] if len(entry) > 2 else None
            sp = got.get((s, t))
            if sp is None:
                problems.append(f"missing={s}:{t}")
            elif tag is not None and sp.get("tag") != tag:
                problems.append(f"wrong_tag={s}:{t}:{sp.get('tag')}")
        for s, t in spec["forbid"]:
            if (s, t) in got:
                problems.append(f"noise={s}:{t}")
        (det_failed if problems else det_ok).append(name)
    # 语域判定断言：期刊论文信号（作者/venue/章节/引用）压过标题里的 "abstract"
    genre_cases = [
        ("genre_journal_outranks_abstract",
         {"title": "Polish BERT draft text (introduction and abstract sections)",
          "target_register": "journal paper", "authors": ["J. Devlin"], "venue": "NAACL 2019"},
         "# Abstract\nWe propose BERT [1].\n\n# Introduction\nBERT (Devlin et al., 2019) pre-trains deep bidirectional representations.\n\n# References\n[1] Devlin et al. BERT.",
         "期刊论文"),
        ("genre_abstract_task",
         {"title": "为中文论文撰写英文摘要", "language": "zh"},
         "", "英文摘要"),
        ("genre_abstract_title_word",
         {"title": "Polish this abstract for grammar", "language": "en"},
         "", "英文摘要"),
    ]
    genre_ok, genre_failed = [], []
    for name, casedict, body, expect in genre_cases:
        d = wk_dir / "selftest_genre" / name
        try:
            d.mkdir(parents=True, exist_ok=True)
            C.write_json(d / "case.json", casedict)
            m = d / "manuscript.md"
            if body:
                m.write_text(body, encoding="utf-8")
            elif m.exists():
                m.unlink()
            got, _ex = detect_register(d, casedict)
            (genre_failed if got != expect else genre_ok).append(name)
        except Exception as exc:  # noqa: BLE001
            genre_failed.append(f"{name}:{type(exc).__name__}:{exc}")
    # LoRA 盲点端到端断言：含存储单位/千分位逗号的原稿被逐处篡改后，
    # verify 必须全部拒（protected_changed），repair 必须把整句确定性回退原文。
    import copy as _copy
    import contextlib as _ctx
    import io as _io
    repair_draft = (
        "The model has 175B parameters, uses 350GB of memory, reads 35MB of data, "
        "writes 1.2TB to disk, achieves 10,000× speedup, and runs on 12,288 cores."
    )
    repair_tampered = (
        "The model has 176B parameters, uses 351GB of memory, reads 36MB of data, "
        "writes 1.3TB to disk, achieves 11,000× speedup, and runs on 12,289 cores."
    )
    repair_tokens = ["175B", "350GB", "35MB", "1.2TB", "10,000", "12,288"]
    repair_ok, repair_failed = [], []
    saved_keys = ("verification", "coverage", "changes", "uncertainty")
    saved = {k: _copy.deepcopy(result[k]) for k in saved_keys if k in result}
    try:
        d = wk_dir / "selftest_repair" / "storage_and_commas"
        segs = _split_segments(repair_draft)
        C.write_json(d / "segments.json", {"source": "selftest fixture", "segments": segs})
        C.write_json(d / "polished.json", {"segments": [{"id": segs[0]["id"], "polished": repair_tampered}]})
        C.write_json(d / "changes.json", {"changes": [{
            "position": f"{segs[0]['id']}-s01",
            "original": repair_draft, "revised": repair_tampered,
            "type": "grammar", "reason": "number/unit rewrite"}]})
        # 内部 cmd_verify/cmd_repair 会向 stdout 打进度 JSON：重定向掉，避免污染 selftest 输出
        with _ctx.redirect_stdout(_io.StringIO()):
            ver = cmd_verify(d, skill_root, result)
            repaired = cmd_repair(d, skill_root, result)
        verify_issues = set(ver.get("issues", []))
        for tok in repair_tokens:
            if not any(it.startswith(f"protected_changed={tok} (") for it in verify_issues):
                repair_failed.append(f"verify_miss:{tok}")
        if ver.get("fail_count", 0) < 1:
            repair_failed.append("verify_no_fail")
        pol_text = " ".join(s.get("polished", "") for s in
                             C.read_json(d / "polished.json", {}).get("segments", []))
        for tok in repair_tokens:
            if tok not in pol_text:
                repair_failed.append(f"repair_missing:{tok}")
        for bad in ("176B", "351GB", "36MB", "1.3TB", "11,000×", "12,289"):
            if bad in pol_text:
                repair_failed.append(f"repair_leftover:{bad}")
        if repaired.get("fail_count", 0) != 0:
            repair_failed.append(f"repair_fail_count={repaired.get('fail_count')}")
        # rejected_changes：repair 必须显式记录被回退的编辑，不得静默丢弃
        rejected = repaired.get("rejected_changes", [])
        if not rejected:
            repair_failed.append("rejected_changes_missing")
        (repair_failed if repair_failed else repair_ok).append("storage_and_commas_verify_repair")
    except Exception as exc:  # noqa: BLE001
        repair_failed.append(f"storage_and_commas:{type(exc).__name__}:{exc}")
    finally:
        for k, v in saved.items():
            result[k] = v
    # v1.4.0 新增断言：相似度阈值。整句重写冒充 grammar 修改必须判
    # rewrite_not_edit + type_mismatch（fail）；正常语法修改不得误报。
    change_ok, change_failed = [], []
    try:
        d = wk_dir / "selftest_changes" / "rewrite_as_edit"
        segs = _split_segments("The model train well and it perform good.")
        C.write_json(d / "segments.json", {"source": "selftest fixture", "segments": segs})
        C.write_json(d / "polished.json", {"segments": [
            {"id": segs[0]["id"], "polished": "Our novel architecture delivers state-of-the-art results."}]})
        C.write_json(d / "changes.json", {"changes": [{
            "position": f"{segs[0]['id']}-s01",
            "original": "The model train well and it perform good.",
            "revised": "Our novel architecture delivers state-of-the-art results.",
            "type": "grammar", "reason": "rewrite for fluency"}]})
        with _ctx.redirect_stdout(_io.StringIO()):
            ver = cmd_verify(d, skill_root, result)
        vissues = ver.get("issues", [])
        if not any(it.startswith("rewrite_not_edit") for it in vissues):
            change_failed.append("rewrite_as_edit:rewrite_not_edit_miss")
        if not any(it.startswith("type_mismatch") for it in vissues):
            change_failed.append("rewrite_as_edit:type_mismatch_miss")
        (change_failed if change_failed else change_ok).append("rewrite_as_edit")
    except Exception as exc:  # noqa: BLE001
        change_failed.append(f"rewrite_as_edit:{type(exc).__name__}:{exc}")
    finally:
        for k, v in saved.items():
            result[k] = v
    try:
        d = wk_dir / "selftest_changes" / "grammar_control"
        segs = _split_segments("The model train well.")
        C.write_json(d / "segments.json", {"source": "selftest fixture", "segments": segs})
        C.write_json(d / "polished.json", {"segments": [
            {"id": segs[0]["id"], "polished": "The model trains well."}]})
        C.write_json(d / "changes.json", {"changes": [{
            "position": f"{segs[0]['id']}-s01",
            "original": "The model train well.",
            "revised": "The model trains well.",
            "type": "grammar", "reason": "subject-verb agreement"}]})
        with _ctx.redirect_stdout(_io.StringIO()):
            ver = cmd_verify(d, skill_root, result)
        vissues = ver.get("issues", [])
        for code in ("rewrite_not_edit", "type_mismatch"):
            if any(it.startswith(code) for it in vissues):
                change_failed.append(f"grammar_control:{code}_false_positive")
        (change_failed if change_failed else change_ok).append("grammar_control")
    except Exception as exc:  # noqa: BLE001
        change_failed.append(f"grammar_control:{type(exc).__name__}:{exc}")
    finally:
        for k, v in saved.items():
            result[k] = v
    # v1.4.0 新增断言：未改句也留 no-change 行（覆盖度证据）
    nochange_ok, nochange_failed = [], []
    try:
        segs = _split_segments("The model train well. The results are solid.")
        pol_map = {"seg-001": "The model trains well. The results are solid."}
        rows = _build_no_change_rows(segs, pol_map)
        s02 = [r for r in rows if r.get("position") == "seg-001-s02"]
        if len(s02) != 1 or s02[0].get("type") != "no_change":
            nochange_failed.append("no_change_row_missing")
        if any(r.get("position") == "seg-001-s01" for r in rows):
            nochange_failed.append("changed_sentence_marked_no_change")
        (nochange_failed if nochange_failed else nochange_ok).append("no_change_rows")
    except Exception as exc:  # noqa: BLE001
        nochange_failed.append(f"no_change_rows:{type(exc).__name__}:{exc}")
    # v1.4.3 新增断言：status=locked 术语在改文中缺失必须计入 fail_count（不得只进 issues），
    # 且 repair 不得机械回退术语失败（需人工按术语表改回后重跑 verify）。
    gloss_ok, gloss_failed = [], []
    try:
        d = wk_dir / "selftest_glossary" / "locked_missing"
        d.mkdir(parents=True, exist_ok=True)
        C.write_json(d / "case.json", {
            "case_id": "gloss-selftest",
            "glossary": [{"source": "Transformer", "target": "Transformer", "status": "locked"}],
        })
        segs = _split_segments("The Transformer architecture is widely used.")
        C.write_json(d / "segments.json", {"source": "selftest fixture", "segments": segs})
        C.write_json(d / "polished.json", {"segments": [
            {"id": segs[0]["id"], "polished": "The self-attention architecture is widely used."}]})
        C.write_json(d / "changes.json", {"changes": [{
            "position": f"{segs[0]['id']}-s01",
            "original": "The Transformer architecture is widely used.",
            "revised": "The self-attention architecture is widely used.",
            "type": "word_choice", "reason": "replace locked term"}]})
        _orig_input = C.input_dir
        C.input_dir = lambda: d
        try:
            with _ctx.redirect_stdout(_io.StringIO()):
                ver = cmd_verify(d, skill_root, result)
                rep = cmd_repair(d, skill_root, result)
        finally:
            C.input_dir = _orig_input
        if ver.get("fail_count", 0) < 1:
            gloss_failed.append("locked_term_missing_not_failed")
        if not any("locked_term_missing" in str(it) for it in ver.get("issues", [])):
            gloss_failed.append("locked_term_missing_not_reported")
        if rep.get("reverted_sentences") or rep.get("reverted_segments"):
            gloss_failed.append("locked_term_mechanically_reverted")
        (gloss_failed if gloss_failed else gloss_ok).append("locked_term_missing_counted")
    except Exception as exc:  # noqa: BLE001
        gloss_failed.append(f"locked_term_missing:{type(exc).__name__}:{exc}")
    finally:
        for k, v in saved.items():
            result[k] = v
    out = {
        "cases": len(cases), "caught": caught, "missed": missed, "caught_count": len(caught),
        "control_cases": len(control_cases), "control_ok": control_ok, "control_failed": control_failed,
        "detection_cases": len(detection_cases), "detection_ok": det_ok, "detection_failed": det_failed,
        "genre_cases": len(genre_cases), "genre_ok": genre_ok, "genre_failed": genre_failed,
        "repair_cases": 1, "repair_ok": repair_ok, "repair_failed": repair_failed,
        "change_cases": 2, "change_ok": change_ok, "change_failed": change_failed,
        "nochange_cases": 1, "nochange_ok": nochange_ok, "nochange_failed": nochange_failed,
        "glossary_cases": 1, "glossary_ok": gloss_ok, "glossary_failed": gloss_failed,
        "all_passed": bool(not missed and not control_failed and not det_failed and not genre_failed
                           and not repair_failed and not change_failed and not nochange_failed
                           and not gloss_failed),
    }
    # 自检结果落盘 result.json（merge 进 verification，不覆盖其余字段），
    # 同时写进 work/verification.json，使后续 verify/repair/finalize 都能保留。
    ver = result.setdefault("verification", {})
    ver["selftest"] = out
    C.write_result(result)
    vjson = C.read_json(wk_dir / "verification.json", {})
    if not isinstance(vjson, dict):
        vjson = {}
    vjson["selftest"] = out
    C.write_json(wk_dir / "verification.json", vjson)
    print(json.dumps(out, ensure_ascii=False))
    return out
