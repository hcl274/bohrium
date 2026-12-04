#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""_checks.py — 学术语言润色的机械核验引擎（被 polish.py 调用）。

内容：保护性 span 检测、切句/切段、限定强度守恒（双向）、否定范围、
术语表回扫、修改记录五要素、verify / repair / selftest、多文种混排检测。
纯 Python 标准库；无 import 副作用；所有入口恒不抛异常。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import _common as C

VERSION = "1.3.3"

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
# 作者-年份引用两种写法：(Devlin et al., 2019)（年份带括号）与
# "(Peters et al., 2018a)" / "Radford et al., 2018)"（整个引用被括号包住，
# 年份不带括号，允许 "et al.," 后的逗号），把年份+字母后缀整体覆盖进引用 span；
# 不带括号且无 et al./and 的裸年份（如 "In 2018,"）不算引用，避免误保护
_CITE_AUTHYEAR_RE = re.compile(
    r"\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)?\s*,?\s*\(\s*\d{4}[a-z]?\s*\)"
    r"|\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)\s*,\s*\d{4}[a-z]?"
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

_NEGATION_RE = re.compile(r"\b(not|no|neither|nor|never)\b|不|无|非|未|没有|并未|无需|从未", re.IGNORECASE)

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


def _add_span(spans: list, seen: set, s: str, typ: str) -> None:
    s = s.strip()
    if s and s not in seen:
        spans.append({"span": s, "type": typ})
        seen.add(s)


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
    return text.count(str(term))


# ---------------------------------------------------------------------------
# Hedge / negation checks
# ---------------------------------------------------------------------------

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
        elif t in low:
            hits.add(t)
    return hits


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


def _negation_removed(original: str, polished: str) -> bool:
    return bool(_NEGATION_RE.search(original)) and not bool(_NEGATION_RE.search(polished))


def _sentence_checks(orig: str, pol: str, weak: set, strong: set) -> list:
    problems = []
    problems.extend(_hedge_flips(orig, pol, weak, strong))
    if _negation_removed(orig, pol):
        problems.append("negation_removed")
    return problems


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------

def _check_changes(changes: list, edit_types: set, segments: list, polished_map: dict) -> tuple:
    """Return (checks, issues, warnings) for the change-record table."""
    checks, issues, warnings = [], [], []
    seg_texts = {s["id"]: s["text"] for s in segments}
    for c in changes:
        problems = []
        for f in ("position", "original", "revised", "type", "reason"):
            if not str(c.get(f, "")).strip():
                problems.append(f"missing_{f}")
        if c.get("type") and c["type"] not in edit_types:
            problems.append(f"unmapped_edit_type={c.get('type')}")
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
        checks.append({"id": pos or f"change-{len(checks) + 1}", "pass": not problems,
                       "problems": problems})
        issues.extend(problems)
    return checks, issues, warnings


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
    lexicon = C.read_json(skill_root / "resources" / "hedging_lexicon.json", {})
    weak = set(lexicon.get("weak_hedging", []))
    strong = set(lexicon.get("strong_definite", []))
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
                if sp["span"] not in pol:
                    problems.append(f"protected_changed={sp['span']} ({sp['type']})")
            # sentence-level semantic conservation
            orig_sents = [x["text"] for x in s.get("sentences", [])]
            pol_sents = _split_sentences(pol)
            if orig_sents and len(orig_sents) == len(pol_sents):
                for o, p in zip(orig_sents, pol_sents):
                    problems.extend(_sentence_checks(o, p, weak, strong))
            else:
                problems.extend(_sentence_checks(orig, pol, weak, strong))
        checks.append({"id": sid, "pass": not problems, "problems": problems})
        issues.extend(problems)

    # glossary/terminology
    g_issues, g_warnings, term_table = _glossary_checks(segments, pol_map, glossary)
    issues.extend(g_issues)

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
    # 保留此前已落盘的 selftest 等自检结果（merge 而非覆盖）：
    # 先取 result.json 里已有的 selftest，再回退到 verification.json。
    selftest = None
    prev_rv = result.get("verification")
    if isinstance(prev_rv, dict) and prev_rv.get("selftest") is not None:
        selftest = prev_rv["selftest"]
    else:
        prev_ver = C.read_json(wk_dir / "verification.json", {})
        if isinstance(prev_ver, dict):
            selftest = prev_ver.get("selftest")
    if selftest is not None:
        verification["selftest"] = selftest
    C.write_json(wk_dir / "verification.json", verification)
    new_rv = {"checks": checks, "fail_count": fail_count, "warn_count": len(warnings)}
    if selftest is not None:
        new_rv["selftest"] = selftest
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

_MECHANICAL_RE = re.compile(r"^(protected_changed|hedge_strengthened|hedge_weakened|negation_removed|no_polish)")


def _sentence_failures(segments: list, polished_map: dict, weak: set, strong: set) -> dict:
    """把机械性校验失败定位到句：{seg_id: {sentence_index}}。

    句子数不一致时无法逐句映射，返回整段所有句子索引（调用方按整段回退处理）。
    """
    failures = {}
    for s in segments:
        sid = s["id"]
        pol = polished_map.get(sid, "")
        orig_sents = [x["text"] for x in s.get("sentences", [])]
        pol_sents = _split_sentences(pol)
        fail_idx = set()
        if orig_sents and len(orig_sents) == len(pol_sents):
            for i, (o, p) in enumerate(zip(orig_sents, pol_sents)):
                if _sentence_checks(o, p, weak, strong):
                    fail_idx.add(i)
            # 段落级 protected span 定位到包含它的句子
            for sp in s.get("protected", []):
                if sp["span"] not in pol:
                    for i, o in enumerate(orig_sents):
                        if sp["span"] in o:
                            fail_idx.add(i)
                            break
        else:
            fail_idx = set(range(len(orig_sents)))
        failures[sid] = fail_idx
    return failures


def cmd_repair(wk_dir: Path, skill_root: Path, result: dict) -> dict:
    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    polished_data = C.read_json(wk_dir / "polished.json", {})
    polished_segs = polished_data.get("segments", [])
    changes = C.read_json(wk_dir / "changes.json", {}).get("changes", [])
    verification = C.read_json(wk_dir / "verification.json", {})

    lexicon = C.read_json(skill_root / "resources" / "hedging_lexicon.json", {})
    weak = set(lexicon.get("weak_hedging", []))
    strong = set(lexicon.get("strong_definite", []))

    # 只对「机械性校验失败」的段/句回退；风格类问题不回退。
    fail_segs = set()
    for c in verification.get("checks", []):
        cid = c.get("id", "")
        if cid.startswith("seg-") and not c.get("pass"):
            if any(_MECHANICAL_RE.match(p) for p in c.get("problems", [])):
                fail_segs.add(cid)

    pol_map = {s.get("id"): s.get("polished", "") for s in polished_segs if isinstance(s, dict)}
    failures = _sentence_failures(segments, pol_map, weak, strong)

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

    C.write_json(wk_dir / "polished.json", {"segments": new_segs})
    C.write_json(wk_dir / "changes.json", {"changes": kept_changes})
    # re-run verify so verification.json stays truthful
    ver = cmd_verify(wk_dir, skill_root, result)
    ver["reverted_segments"] = reverted_segments
    ver["reverted_sentences"] = reverted_sentences
    C.write_json(wk_dir / "verification.json", ver)
    result["coverage"]["reverted_segments"] = len(reverted_segments)
    result["coverage"]["reverted_sentences"] = len(reverted_sentences)
    result.setdefault("changes", kept_changes)
    if reverted_sentences or reverted_segments:
        result.setdefault("uncertainty", []).append(
            f"{len(reverted_segments)} 段整段回退、{len(reverted_sentences)} 句回退原文（保护项/限定强度/否定被改），"
            "其余句子保留，请人工复核回退句并重新逐句润色。"
        )
    C.write_result(result)
    print(json.dumps({"reverted_segments": reverted_segments,
                      "reverted_sentences": reverted_sentences,
                      "kept_changes": len(kept_changes),
                      "fail_count": ver.get("fail_count", 0)}, ensure_ascii=False))
    return ver


# ---------------------------------------------------------------------------
# selftest (negative paths)
# ---------------------------------------------------------------------------

def cmd_selftest(skill_root: Path, wk_dir: Path, result: dict) -> dict:
    weak = set(C.read_json(skill_root / "resources" / "hedging_lexicon.json", {}).get("weak_hedging", []))
    strong = set(C.read_json(skill_root / "resources" / "hedging_lexicon.json", {}).get("strong_definite", []))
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
    ]
    caught, missed = [], []
    for name, orig, pol in cases:
        problems = []
        for sp in find_protected_spans(orig):
            if sp["span"] not in pol:
                problems.append(f"protected_changed={sp['span']}")
        problems.extend(_sentence_checks(orig, pol, weak, strong))
        (caught if problems else missed).append(name)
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
    ]
    det_ok, det_failed = [], []
    for name, text, spec in detection_cases:
        got = {(sp["span"], sp["type"]) for sp in find_protected_spans(text)}
        problems = []
        for s, t in spec["have"]:
            if (s, t) not in got:
                problems.append(f"missing={s}:{t}")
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
        C.write_json(d / "changes.json", {"changes": []})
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
        (repair_failed if repair_failed else repair_ok).append("storage_and_commas_verify_repair")
    except Exception as exc:  # noqa: BLE001
        repair_failed.append(f"storage_and_commas:{type(exc).__name__}:{exc}")
    finally:
        for k, v in saved.items():
            result[k] = v
    out = {
        "cases": len(cases), "caught": caught, "missed": missed, "caught_count": len(caught),
        "detection_cases": len(detection_cases), "detection_ok": det_ok, "detection_failed": det_failed,
        "genre_cases": len(genre_cases), "genre_ok": genre_ok, "genre_failed": genre_failed,
        "repair_cases": 1, "repair_ok": repair_ok, "repair_failed": repair_failed,
        "all_passed": bool(not missed and not det_failed and not genre_failed and not repair_failed),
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
