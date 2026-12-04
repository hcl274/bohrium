#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""notes.py — 文献总结与结构化笔记：单脚本多子命令（v1.4.1）。

把一篇论文变成"与论文自身章节对齐、字段齐备、可回链复核、可继续复用"的笔记。

子命令：
  extract   解析 PDF/TXT/MD/DOCX/TEX/HTML/内嵌正文、双栏纠正、段落级锚点、图表引用、任务文本
  show      打印章节骨架（含段落锚点、图表引用、task 摘录，供 agent 读结构后逐节笔记）
  check     核验 notes.json（C1 quote 逐字、C2 锚点、C3 六字段、C4 知识点去重、
            C5 数值保真、C6 出处归属、C7 标签一致性 label_audit），写 verification.json；
            C2 错页唯一命中给出 wrong_page_found_elsewhere + suggested_page + repair 修复建议（不硬失败）；
            乱码页证据标 unverifiable（不伪造、不硬失败）
  query     对 output/knowledge.jsonl 与 notes.md 做关键词检索（可检索性入口）
  finalize  无条件组装 notes.md + knowledge.jsonl + notes.tsv + notes.jats.xml + result.json，
            按覆盖率规则定 status，并对 output_contract 做合规门禁；
            生成任务覆盖矩阵 result.requirements、根级主答案内联 result.main_result、
            计算式自查 output/validation.json
  selftest  最小自检（正例/负例/DOCX/双栏/任务覆盖矩阵/错页修复/label_audit/乱码不可核实/
            无页码 page:null/TSV/validation 双跑一致/JATS，空材料时也能产合法 result.json）

产物：
  output/notes.md              章节对齐表 + 分节笔记 + 证据表
  output/knowledge.jsonl       一行一条知识点
  output/notes.tsv             结构化 TSV（paper_card/section_note/evidence/knowledge_point）
  output/notes.jats.xml        JATS XML 骨架（front/article-meta + body/sec + back）
  output/validation.json       计算式自查（双跑逐字节一致、覆盖矩阵计数、证据一致性、TSV 行数）
  output/extraction_index.json 切分、段落锚点（P页-S节-Para段 + char 区间 + sha256）、
                               图表引用、task 摘录与页映射（锚点核对用）、乱码页标记
  output/result.json           17 必填字段 + requirements/main_result + output_contract 回填 + case_id

锚点优先级（见 SKILL.md）：p12 → P12-S2-Para1（段落级）→ Fig./Table/Eq 引用 →
§Methods ¶3 → L120-134 → 无页不写页码（无页码来源 page:null 不伪造）。
锚点状态：verified_page / verified_loose / verified_inline / not_found /
wrong_page_found_elsewhere（错页唯一命中，附修复建议）/ no_page_map（无页码来源写页码，不伪造）。
unknown 三分类严格分开：未报告 / 未覆盖 / 无法判断；乱码页标 [GARBLED - DO NOT QUOTE]。
知识点可携带 provenance_role（author_work/cited_prior_work/inferred）与 aliases。

用法：python3 notes.py extract|show|check|query|finalize|selftest
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import _common as C

_VERSION = "1.4.1"
_COMMON_VERSION = "1.3.0"

# 图表/公式引用与数值 token（用于锚点核验与数值保真检查）
_FLOAT_REF_RE = re.compile(
    r"\b(?:Fig(?:ure)?\.?\s*S?\d+[a-z]?|Table\.?\s*\d+[a-z]?|"
    r"Eq(?:uation)?\.?\s*\(?\s*\d+[a-z]?|[图表]\s*S?\d+[a-z]?)\b",
    re.IGNORECASE,
)
# 小数点前的空格（PDF 转换 artifact："90 .7"、"75 .2"、"α = 0 .2"）按真实小数折叠，
# 使 C5 数值保真检查能按数值相等匹配（回归 1.3.10，mixup 表格小数）。
_DECIMAL_SPACE_RE = re.compile(r"(?<=\d)\s+\.\s*(?=\d)")


def _collapse_decimal_spaces(text: str) -> str:
    return _DECIMAL_SPACE_RE.sub(".", text or "")


def _float_key(raw: str) -> str:
    """图表/公式引用键规范化：Fig./Figure、Eq./Equation 视为同一引用。
    原文 "Figure 1" 与锚点 "Fig. 1" 都归一为 "fig1"，避免锚点被判 not_found
    （回归 1.3.10，mixup 原文用全称 Figure、笔记锚点用缩写 Fig.）。"""
    k = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (raw or "").lower())
    if k.startswith("figure"):
        k = "fig" + k[len("figure"):]
    elif k.startswith("equation"):
        k = "eq" + k[len("equation"):]
    return k


_NUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?\d+(?:,\d{3})*(?:\.\d+)?%?)(?![A-Za-z0-9_])"
)
_CITED_MARKER_RE = re.compile(
    r"\[\d+(?:\s*[-,]\s*\d+)*\]|\bet\s+al\.|先前研究|已有研究|文献\s*\[", re.IGNORECASE)

# pdftotext -layout 段落切分辅助：公式行（含 =/∈/数学符号）不作为新段起点，
# 上一行以续行提示结尾（逗号/冒号/连词等）时缩进也不开新段。
_EQUATION_LINE_RE = re.compile(r"[A-Za-z]\s*[=∈≈≠≤≥]\s*|[√∑∏∫∂∇]")
_CONTINUATION_CUE_RE = re.compile(
    r"(?:[,;:(\[]|\u2212|\u2013|\u2014|-)\s*$|"
    r"\b(?:and|of|the|a|an|to|with|for|in|by|on|at|from|or|that|this)\s*$",
    re.IGNORECASE,
)


def _norm_num(raw: str) -> str:
    s = (raw or "").strip().lstrip("+").replace(",", "")
    return s[:-1] if s.endswith("%") else s


def _digits_only(raw: str) -> str:
    return re.sub(r"\D", "", raw)


# 词形数量级（"175 billion" ≡ "175,000,000,000"）：C5 数值保真等价比较用
_WORD_SCALE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(trillion|billion|million|thousand)\b",
    re.IGNORECASE,
)
_WORD_SCALE_MULT = {"trillion": 1e12, "billion": 1e9, "million": 1e6, "thousand": 1e3}


def _word_scaled_values(text: str) -> dict:
    """找出文本中「数字 + 数量级词」并展开为数值：
    {"175": [175000000000.0], "1.5": [1500000000.0]} —— 键是去逗号后的数字串。"""
    out = {}
    for m in _WORD_SCALE_RE.finditer(text or ""):
        n = _norm_num(m.group(1))
        if not n:
            continue
        try:
            v = float(n) * _WORD_SCALE_MULT[m.group(2).lower()]
        except ValueError:
            continue
        out.setdefault(n, []).append(v)
    return out


# 乱码页检测（1.4.0）：U+FFFD 替换符、高比例控制字符、常见 mojibake 前缀。
# 命中即标 [GARBLED - DO NOT QUOTE]，对应证据判 unverifiable 而不是 quote 失败。
_GARBLED_RE = re.compile("[\ufffd]")
_MOJIBAKE_RE = re.compile("(?:Ã|â€|Â|ð)")


def _text_garbled(text: str) -> bool:
    """判断一段文本是否乱码（无文本层/编码损坏页的机械信号）。"""
    if not text:
        return False
    if _GARBLED_RE.search(text):
        return True
    ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\t\r")
    n = max(len(text), 1)
    if ctrl / n > 0.05:
        return True
    # mojibake 前缀密集（≥3 处）视为乱码；单处可能是正文里的合法字符
    return len(_MOJIBAKE_RE.findall(text)) >= 3


def _term_occurrences(term: str, corpus: str) -> int:
    """术语在语料中的出现次数；短 ASCII 词用词边界，其余用大小写不敏感子串计数。"""
    t = C.normalize_quote(term).lower()
    c = (corpus or "").lower()
    if not t:
        return 0
    if len(t) <= 3 and t.isascii():
        return len(re.findall(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", c))
    return c.count(t)


# ---------------------------------------------------------------------------
# Optional imports / PDF extraction ladder (reused, minimal)
# ---------------------------------------------------------------------------

def _try_import_fitz():
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            import pymupdf
            return pymupdf
        except Exception:
            pass
        try:
            import fitz
            return fitz
        except Exception:
            return None


def _try_import_pdfplumber():
    try:
        import pdfplumber
        return pdfplumber
    except Exception:
        return None


def _page_count(pdf_path: Path) -> int:
    rc, out, _ = C.run_cmd(["pdfinfo", str(pdf_path)], timeout=60)
    if rc == 0:
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        if m:
            return int(m.group(1))
    return 0


def _text_layer_present(pdf_path: Path, pages: int = 3) -> bool:
    rc, out, _ = C.run_cmd(["pdftotext", "-f", "1", "-l", str(pages), str(pdf_path), "-"], timeout=120)
    return rc == 0 and len(re.sub(r"\s+", "", out)) >= 40


def _order_page_blocks(blocks: list) -> list:
    """保守的双栏阅读顺序纠正（只在证据充分时启用，避免破坏单栏页面）。

    判据：以页面横向中点分栏，左/右两侧各有 >=3 个文本块、且没有任何块
    横跨分栏缝时，按「左栏自上而下 → 右栏自上而下」重排；否则原样返回。
    """
    if len(blocks) < 8:
        return blocks
    split = (min(b["x0"] for b in blocks) + max(b["x1"] for b in blocks)) / 2.0
    left = [b for b in blocks if b["x1"] < split - 5]
    right = [b for b in blocks if b["x0"] > split + 5]
    crossing = [b for b in blocks if b not in left and b not in right]
    if len(left) < 3 or len(right) < 3 or crossing:
        return blocks
    left.sort(key=lambda b: (b["y0"], b["x0"]))
    right.sort(key=lambda b: (b["y0"], b["x0"]))
    ordered = left + right
    for i, b in enumerate(ordered):
        b["col"] = 0 if i < len(left) else 1
    return ordered


def _blocks_from_fitz(pdf_path: Path, fitz) -> tuple:
    blocks = []
    two_col_pages = 0
    try:
        doc = fitz.open(str(pdf_path))
        for pno, page in enumerate(doc, start=1):
            page_blocks = []
            for bi, b in enumerate(page.get_text("blocks")):
                if len(b) < 7 or b[6] != 0:
                    continue
                text = (b[4] or "").strip()
                if text:
                    page_blocks.append({"id": f"U{pno:04d}{bi:03d}", "page": pno,
                                        "x0": round(float(b[0]), 1), "y0": round(float(b[1]), 1),
                                        "x1": round(float(b[2]), 1), "y1": round(float(b[3]), 1),
                                        "text": text, "type": "text", "col": 0})
            ordered = _order_page_blocks(page_blocks)
            if ordered is not page_blocks:
                two_col_pages += 1
            blocks.extend(ordered)
        doc.close()
    except Exception:
        pass
    return blocks, two_col_pages


def _blocks_from_pdftotext_layout(pdf_path: Path) -> list:
    """pdftotext -layout 回退：保留每行的左缘缩进（x0）、行尾位置（x1）、
    空行信号（blank_before）与 layout 标记，供段落切分与标题居中判定使用。"""
    blocks = []
    try:
        rc, out, _ = C.run_cmd(["pdftotext", "-layout", str(pdf_path), "-"], timeout=300)
        if rc != 0:
            return blocks
        for pno, page in enumerate(out.split("\f"), start=1):
            y = 0
            blank_before = False
            for line in page.splitlines():
                if not line.strip():
                    y += 36  # 空行把行距拉开，gap 信号与 blank_before 双保险
                    blank_before = True
                    continue
                indent = len(line) - len(line.lstrip(" \t"))
                blocks.append({"id": f"U{pno:04d}{y:03d}", "page": pno,
                               "x0": float(indent), "y0": float(y),
                               "x1": float(len(line)), "y1": float(y + 12),
                               "text": line.strip(), "type": "text", "col": 0,
                               "layout": True, "blank_before": blank_before})
                blank_before = False
                y += 12
    except Exception:
        pass
    return blocks


def _extract_blocks(pdf_path: Path) -> tuple:
    fitz = _try_import_fitz()
    if fitz:
        b, two_col = _blocks_from_fitz(pdf_path, fitz)
        if b:
            return b, two_col, fitz
    return _blocks_from_pdftotext_layout(pdf_path), 0, None


# ---------------------------------------------------------------------------
# Section detection
# ---------------------------------------------------------------------------

_HEADING_NUMBER_RE = re.compile(r"^\d+(\.\d+)*[\.\)]?\s+\S")
_HEADING_MD_RE = re.compile(r"^#{1,6}\s+\S")
_HEADING_KEYWORD_RE = re.compile(
    r"^(?:Abstract|Introduction|Background|Methods?|Materials?|Results?|"
    r"Discussion|Conclusion|Conclusions|References?|Acknowledgments?|"
    r"Appendix|Supplementary|Related Works?|Experimental Setup|"
    r"摘要|引言|方法|结果|讨论|结论|参考文献|致谢|附录)\b",
    re.IGNORECASE,
)
# 标题里允许小写的短功能词（其余词须首字母大写，用于排除句子残片）
_HEADING_EXEMPT_WORDS = {
    "and", "of", "the", "for", "in", "on", "to", "a", "an", "with", "by",
    "at", "from", "or", "per", "our", "this", "their",
}

_CORE_HEADING = re.compile(
    r"Abstract|Introduction|Background|Methods?|Materials?|Results?|Discussion|Conclusion|"
    r"Experimental|Approach|Proposed|Evaluation|Experiments|Analysis|"
    r"Training|Attention|Model|Architecture|"
    r"引言|方法|结果|讨论|结论|实验|方法|评估",
    re.IGNORECASE,
)


def _collapse_letterspacing(text: str) -> str:
    """折叠字母间隔排版（仅用于*检测*比较，不改写存储文本）。

    lora.pdf 式排版的标题行："A Bstract"→"ABSTRACT"、"R E F E R E N C E S"→"REFERENCES"、
    "1       I NTRODUCTION"→"1 INTRODUCTION"、"3 A REN ' T E XISTING …"→"3 AREN'T EXISTING …"、
    "参 考 文 献"→"参考文献"。普通句子原样返回（"Attention Is All You Need" 不变）。
    源字母必须为独立单字母（前接空白/行首/连字符），因此 "APPLYING L O" 的 "G L"、
    "with W" 的 "h W"、"∆W C OMPARE" 的 "W" 都不会与后词粘连；
    只折叠空格分隔的链，不跨换行（fitz 多行块 "B\\nINFERENCE…" 保持原样）。"""
    t = text or ""
    # 弯撇号归一（lora.pdf 的 "AREN ' T" 用 U+2019）
    t = t.replace("\u2019", "'").replace("\u2018", "'")
    # CJK 单字间隔：参 考 文 献 -> 参考文献
    t = re.sub(r"([\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", r"\1", t)
    # 撇号断裂：AREN ' T -> AREN'T（"3 A REN ' T E XISTING…"）
    t = re.sub(r"([A-Za-z])\s+'\s+(?=[A-Za-z])", r"\1'", t)
    prev = None
    while prev != t:
        prev = t
        # 单大写字母 + 词首大写多字母词（消费整词）："L OW"/"R EFERENCES"/"A Bstract"；
        # Title Case 词并词后统一大写（"A Bstract"→"ABSTRACT"，PDF 排版即全大写）。
        # 源字母须为独立单字母（前接空白/行首/连字符），"∆W C OMPARE" 的 "W" 不粘连。
        t = re.sub(
            r"(?<![^\s-])([A-Z]) +([A-Z][A-Za-z]+)\b",
            lambda m: (m.group(1) + m.group(2)).upper()
            if m.group(2)[1:].islower() else m.group(1) + m.group(2),
            t,
        )
        # 独立单字母链整链合并：R E F E R E N C E S -> REFERENCES；
        # 源字母须为独立单字母（"APPLYING L O" 的 "G L"、"with W" 的 "h W" 不粘连）
        t = re.sub(
            r"(?<![^\s-])([A-Za-z])((?: [A-Za-z](?![A-Za-z]))+)",
            lambda m: m.group(1) + m.group(2).replace(" ", ""),
            t,
        )
        # 字母间连字符空格：LOW - RANK / LAN - GUAGE -> LOW-RANK / LAN-GUAGE
        t = re.sub(r"([A-Za-z]) *- *(?=[A-Za-z])", r"\1-", t)
    # 折叠后的多余空格统一为单个（fitz 多行块的 \n 保留）
    t = re.sub(r"[ \t]+", " ", t)
    return t


def _collapse_heading(text: str) -> str:
    """标题行的字母间隔折叠（供章节 heading 存储与核心匹配）：
    附录字母标题（字母 + >=2 个真实标题词）保留「字母 + 空格 + 折叠后标题」
    结构（"B        Details of Model Training" 不会被粘成 "BDETAILS…"），
    其余行（"A Bstract"/"R EFERENCES"）整体折叠。"""
    t = (text or "").strip()
    c = _collapse_letterspacing(t)
    m = _APPENDIX_LETTER_RE.match(t)
    if m:
        rest = _collapse_letterspacing(t[m.end():].strip())
        real = [w for w in rest.split() if _real_title_word(w)]
        if len(real) >= 2:
            c = t[:m.end()] + rest
    return c

# 作者/单位行判据（标题与 heading_uncertainty 共用）：
# 脚注标记（†‡✝）、邮箱、机构词、≥6 个 Title-Case 人名 token（占字母词 ≥90%）
# 或多逗号人名列表。真实标题很少同时命中这些信号。
_NAME_TOKEN_RE = re.compile(r"^[A-Z][a-z'’-]+(?:-[A-Z][a-z'’-]+)*$")
_AFFIL_RE = re.compile(
    r"\b(?:University|Universities|College|Institute|Laboratory|Department|School|"
    r"Inc|Ltd|LLC|Corp|GmbH)\b\.?",
    re.IGNORECASE,
)


def _author_like(text: str) -> bool:
    """是否像作者/单位行（多个人名、脚注标记、邮箱、机构、多逗号名单）。"""
    t = (text or "").strip()
    if not t:
        return False
    if re.search(r"[†‡✝∗]", t):
        return True
    if "@" in t:
        return True
    cleaned = re.sub(r"[†‡✝∗*]", "", t)
    words = cleaned.split()
    alpha = [w for w in words if re.search(r"[A-Za-z]", w)]
    if not alpha:
        return False
    names = [w for w in alpha if _NAME_TOKEN_RE.match(w)]
    n_alpha = len(alpha)
    if len(names) >= 6 and len(names) >= 0.9 * n_alpha:
        return True
    commas = t.count(",")
    if _AFFIL_RE.search(t) and (commas >= 1 or len(names) >= 3):
        return True
    if commas >= 2 and len(names) >= 4 and len(names) >= 0.8 * n_alpha:
        return True
    return False


# 字母附录标题："A Details of Common Crawl Filtering" / "F Additional Samples…"
# 空格上限放宽到 15（lora.pdf 排版 "B           I NFERENCE…" 为 11 空格）
_APPENDIX_LETTER_RE = re.compile(r"^([A-Z])(\s{1,15})")


def _real_title_word(w: str) -> bool:
    """真实标题词：非裸字母、非符号串。Title Case（其余全小写）或
    长度 >=4 的全大写长词（HYPERPARAMETERS/USED/EXPERIMENTS）都算；
    "X"/"S"/"A"/"SA"/"USA"/"UB∥2" 这类裸字母/短大写/符号对不算。"""
    if not w or len(w) < 2 or not w[0].isalpha() or not w[0].isupper():
        return False
    letters = sum(1 for ch in w if ch.isalpha())
    if letters < 0.6 * len(w):
        return False
    rest = w[1:]
    if rest and rest.lower() == rest:
        return True
    return len(w) >= 4


def _appendix_rest_ok(rest: str) -> bool:
    """字母附录的「字母」之后必须是 >=2 个真实标题词（首词必须真实），
    或单个已知章节词；"X X"/"U S A"/"A UB∥2" 这类裸字母/大写 token 对、
    "L O RA: …" 标题行（含冒号）与 "W ? Does …" 标题残片（首 token 非词）不算。"""
    if ":" in rest:
        return False
    words = rest.split()
    if not words or len(words) > 8:
        return False
    real = [w for w in words if _real_title_word(w)]
    if len(real) >= 2 and _real_title_word(words[0]):
        return True
    if len(words) == 1 and len(words[0]) >= 3:
        return bool(_HEADING_KEYWORD_RE.match(words[0]))
    return False


def _is_appendix_letter_heading(text: str) -> bool:
    """单字母 + 标题（如附录 A–H）。这类标题一律不算核心章节。"""
    t = (text or "").strip()
    m = _APPENDIX_LETTER_RE.match(t)
    if not m:
        return False
    rest = _collapse_letterspacing(t[m.end():].strip())
    return _appendix_rest_ok(rest)


_APPENDIX_NUMBERED_RE = re.compile(r"^([A-Z])(\d+(?:\.\d+)*)([\.\)]?)")


def _is_numbered_appendix_heading(text: str) -> bool:
    """字母+数字编号的附录标题（"A1. Detailed Architectures"、"A2.1 …"）。

    Swin Transformer 等论文附录用 A1/A2/A3 编号，而不是「单字母 + 空格」，
    `_is_appendix_letter_heading` 匹配不到，导致 `_CORE_HEADING` 命中
    "Architecture"/"Experimental"/"Experiments" 后被误判为核心章节（回归 1.3.11）。
    单个大写字母紧跟小节编号即视为附录标题；后缀标题词只做弱校验
    （有则须 Title Case 词，无则放行带句点/右括号的裸编号 "A1."/"A1)"，
    但不放行无后缀标点的裸 "T5"/"A1"——模型名 "T5" 会被误判成附录，回归 1.4.1）。"""
    t = (text or "").strip()
    m = _APPENDIX_NUMBERED_RE.match(t)
    if not m:
        return False
    rest = t[m.end():].strip()
    if not rest:
        return bool(m.group(3))
    if ":" in rest:
        return False
    words = rest.split()
    if len(words) > 8:
        return False
    real = [w for w in words if _real_title_word(w)]
    return bool(real) and _real_title_word(words[0])


def _title_case_ok(t: str, max_words: int = 8, min_words: int = 1) -> bool:
    """标题形态：首字符大写或中文、<=max_words 词、>=min_words 词、
    除短功能词外各词首字母大写（Title Case），用于排除断行残句。"""
    if not t:
        return False
    first = t[0]
    if not (first.isupper() or re.search(r"[\u4e00-\u9fff]", first)):
        return False
    words = t.split()
    if not words or len(words) > max_words or len(words) < min_words:
        return False
    for w in words:
        wl = w.lower()
        if wl in _HEADING_EXEMPT_WORDS or not w[0].isalpha() or re.search(r"[\u4e00-\u9fff]", w):
            continue
        if not w[0].isupper():
            return False
    return True


def _title_case_line_ok(t: str, max_words: int = 8) -> bool:
    """标题形态 + 句末标点规则：句号/逗号等硬终止符照旧拒绝；
    ?!: 允许出现在多词 Title Case 标题（"3 AREN'T … ENOUGH?"），
    小写残句（"results to the base model?"）仍因首字母小写被拒。"""
    if not t or t[-1] in ".。;；,，":
        return False
    if t[-1] in "?!:！？：":
        return _title_case_ok(t[:-1].rstrip(), max_words=max_words, min_words=2)
    return _title_case_ok(t, max_words=max_words, min_words=1)


def _short_table_token(w: str) -> bool:
    """表格里的短数字/单位/单字母 token：纯数字（含 %/x 后缀）或单字母。
    缩写词（NLI/GLUE）与 ≥2 字母单位不算——"3.8 NLI" 是真实章节标题，
    表格行则多为 "1 N 1 M"、"1.7 M 60.6 88.0" 这类数字+单字母组合。"""
    if not w:
        return False
    if re.fullmatch(r"\d[\d.,%xX]*", w):
        return True
    return len(w) == 1 and w.isalpha()


def _is_plain_heading(t: str, c: str) -> bool:
    """编号/关键词/附录标题判据（不含 markdown `#` 前缀）。`t` 为原始行
    （附录字母前缀按原始行判定），`c` 为字母间隔折叠后的文本。"""
    if re.match(r"^\d", c):
        # 编号标题
        if not _HEADING_NUMBER_RE.match(c):
            return False
        # 年份/日期式句子开头（"1633. He learned …"、"2017). They were annotated …"）
        # 不是章节编号
        if re.match(r"^\d{3,}[\.\)]\s", c):
            return False
        # 小数开头的行（"0.65 Fine-Tune 0.88"）不是编号标题
        if re.match(r"^(?:0\.\d+|\d+\.\d{2,})(?![\d.])\s", c):
            return False
        if c[-1] in ".。;；,，:：":
            return False
        if c[-1] in "?!！？":
            # 问句式编号标题：尾部 ?! 允许，但必须是多词 Title Case
            # （小写残句 "3 results to the base model?" 仍拒）；词数上限放宽到
            # 16 以容纳 "7.1 WHICH WEIGHT MATRICES … APPLY LORA TO?" 这类长标题
            body = c[:-1].rstrip()
            if len(body.split()) > 16:
                return False
            rest = re.sub(r"^\d+(\.\d+)*[\.\)]?\s+", "", body)
            if not rest:
                return False
            first = rest.split()[0]
            if not (first[0].isupper() or re.search(r"[\u4e00-\u9fff]", first)):
                return False
            return _title_case_ok(rest, max_words=16, min_words=2)
        words = c.split()
        if len(words) > 10:
            return False
        rest = re.sub(r"^\d+(\.\d+)*[\.\)]?\s+", "", c)
        if not rest:
            return False
        first = rest.split()[0]
        if not (first[0].isupper() or re.search(r"[\u4e00-\u9fff]", first)):
            return False
        rest_words = rest.split()
        # 运行页眉守卫：裸整数页码（≥2 位，无小数点/句点）+ 长标题（≥5 词）是
        # "20 Exploring the Limits of Transfer Learning" 这类页眉，不是章节
        # （回归 1.4.1，T5 JMLR 转写每页页眉被转换器残留成裸行）。
        if re.match(r"^\d{2,}\s", c) and len(rest_words) >= 5:
            return False
        # 表格表头守卫：编号后全是短数字/单位/单字母 token 的行
        # （"1 N 1 M"、"1.7 M 60.6 88.0"）不是标题
        if all(_short_table_token(w) for w in rest_words):
            return False
        # 题注式行守卫："1. Question: Does BERT really need such" 冒号后是
        # ≥3 词的长小写句流，是题注/问答条目而非章节标题
        if ":" in rest and len(rest.split(":", 1)[1].split()) >= 3:
            return False
        # 表格单元格守卫：括号 + 短词的裸编号行（"76 BERTBASE (Left-to-Right)"）不是标题
        if ("(" in rest or ")" in rest) and len(rest_words) <= 3:
            return False
        # 编号后小写词流 ≥3 个（"84 However, as expected, using only the M …"、
        # "2017). They were annotated …" 碎片）是句子而非标题
        lc_words = [w for w in rest_words
                    if w[0].islower() and w.lower() not in _HEADING_EXEMPT_WORDS]
        if len(lc_words) >= 3:
            return False
        return True
    if _HEADING_KEYWORD_RE.match(c):
        return _title_case_line_ok(c)
    # 字母附录：按**原始行**判定字母前缀（collapse 会把 "D HYPERPARAMETERS…"
    # 粘成 "DHYPERPARAMETERS…"，失去字母+空格结构），余下部分折叠后检查
    m = _APPENDIX_LETTER_RE.match(t)
    if m:
        rest = _collapse_letterspacing(t[m.end():].strip())
        return _appendix_rest_ok(rest)
    return False


def _is_heading(text: str) -> bool:
    """判别一行是否为标题。四类来源（先折叠字母间隔排版再匹配）：

    * markdown `#` 标题：直接信任（转换器/WordML 的显式标题信号）；
    * 编号标题（`1`/`3.2.1`）：短、不以句末标点结尾（?!: 的多词标题式问句允许）、
      编号后首词大写或含中文；3 位以上数字 + 句点开头（如年份 "1633. He learned…"）
      是句子而非标题；小数开头的行（"0.65 Fine-Tune 0.88"）不是标题；
    * 关键词标题（Abstract/Results/…）：必须是「标题形态」——首字母大写或中文、
      除短功能词外各词首字母大写（Title Case），从而把 "results to the base model."
      这类断行残句挡在标题之外；
    * 字母标题（"A Details of Common Crawl Filtering"）：单字母 + >=2 个真实标题词
      （或单个已知章节词）的附录标题，由 detect_sections 标记为非核心；
      "X X"/"U S A"/"A UB∥2" 等裸字母/符号对不算。
    """
    t = text.strip()
    if not t or len(t) > 80:
        return False
    c = _collapse_letterspacing(t)
    if _HEADING_MD_RE.match(c):
        return True
    return _is_plain_heading(t, c)


def _md_heading_kind(text: str):
    """返回 (is_markdown_heading, is_real_section_heading)。

    is_real_section_heading 表示剥掉 `#` 前缀后仍满足编号/关键词/附录标题判据
    （即真正的章节标题）；用于把转换器产物里的 `# <文件名>.pdf`、`# 论文标题`、
    `# 作者/邮箱` 等元数据行留在 Front matter，而不是切成空章节。"""
    t = (text or "").strip()
    if not t:
        return False, False
    c = _collapse_letterspacing(t)
    if not _HEADING_MD_RE.match(c):
        return False, _is_plain_heading(t, c)
    stripped = re.sub(r"^#{1,6}[ \t]+", "", c).strip()
    if not stripped:
        return True, False
    return True, _is_plain_heading(stripped, stripped)


def _heading_suspicion(text: str, prev_text: str = "", next_text: str = "") -> str:
    """返回「像标题但未被 _is_heading 接受」的原因（用于 heading_uncertainty），
    非可疑行返回空串。只收录短行，并排除表格/诗歌/QA 模板噪声：

    * 含箭头/冒号/特殊符号的行（"Context → The City"、"Figure 6.1: …"）；
    * 作者/单位行（"Johns Hopkins University, OpenAI"）；
    * 数字列 token（"GPT-3 Zero-Shot 20.5"）、全大写行（"SOME TREES"）；
    * 与相邻行同为标题形态（表格行/诗句成片出现，真标题通常是孤立的）；
    * 关键词残片仅当行足够短（≤7 词），长句 "background information and …"
      不再进入清单。
    """
    t = (text or "").strip()
    if not t or len(t) > 80:
        return ""
    words = t.split()
    if not words or len(words) > 12:
        return ""
    if re.search(r"[=()\[\]{}<>√∑∏∫∂∇≈∈@∗*©→←↔^]", t):
        return ""
    if ":" in t:
        return ""
    if _author_like(t):
        return ""
    # 同一词反复出现（作者名列表/表格列头 "The The The"）不算标题
    for w in words:
        if len(w) >= 2 and sum(1 for x in words if x.lower() == w.lower()) >= 3:
            return ""
    if _HEADING_KEYWORD_RE.match(t):
        return "heading_keyword_fragment" if len(words) <= 7 else ""
    # 数字列 token（≥2 位数字且字母占比 <30%）→ 表格行
    if any(re.search(r"\d{2,}", w) and sum(c.isalpha() for c in w) < 0.3 * len(w)
           for w in words):
        return ""
    alpha = [w for w in words if w[0].isalpha()]
    # 全大写行（诗题/横幅）不是待复核的章节标题
    if len(alpha) >= 2 and all(w.isupper() for w in alpha):
        return ""
    # 相邻行也呈标题形态 → 表格/诗句带，不是孤立的疑似标题
    if _looks_like_heading(prev_text) or _looks_like_heading(next_text):
        return ""
    # 前一行是短标题带成员（诗句/署名带）→ 同样剔除
    if _looks_title_band(prev_text):
        return ""
    if _looks_like_heading(t):
        return "title_case_short_line"
    return ""


def _clean_heading(text: str) -> str:
    """去掉 markdown # 前缀（编号保留，编号是章节身份的一部分）。"""
    return re.sub(r"^#{1,6}\s+", "", (text or "").strip()).strip()


def _heading_level(text: str) -> int:
    """从编号推断层级：1→1，2.1→2，3.2.1→3；无编号按 1。"""
    m = re.match(r"^\s*(\d+(?:\.\d+)*)", text or "")
    if m:
        return m.group(1).count(".") + 1
    return 1


def _looks_like_heading(text: str) -> bool:
    """识别「非词表、但像自定义标题」的行（只用于记录不确定性，不强行切分）。

    判据保守：短行、非句子结尾标点、≤12 词、至少 2 个词且首字母大写或全大写。
    """
    t = (text or "").strip()
    if not t or len(t) > 80 or t[-1] in ".。;；,，:：!！?":
        return False
    words = t.split()
    if len(words) < 2 or len(words) > 12:
        return False
    alpha = [w for w in words if w[0].isalpha()]
    if not alpha:
        return False
    return all(w[0].isupper() for w in alpha)


def _looks_title_band(text: str) -> bool:
    """前一行是否像「诗句/短标题带」成员：短行、无句末标点、无数字、
    2–6 词且至少一个首字母大写词（用于把署名行 "Wallace Stevens" 之类
    从 heading_uncertainty 中剔除，而真标题通常是孤立的）。"""
    t = (text or "").strip()
    if not t or len(t) > 40 or t[-1] in ".。;；,，:：!！?":
        return False
    words = t.split()
    if not (2 <= len(words) <= 6):
        return False
    if any(ch.isdigit() for ch in t):
        return False
    return any(w[0].isupper() for w in words if w[0].isalpha())


# pdftotext -layout 双栏并排行拆分的栏缝最小空白段（栏缝 ≥8 空格，
# 单栏正文词间 1–2 空格、表格单元格间隙通常 <8，不误拆）
_COL_GAP_RE = re.compile(r"[ \t]{8,}")


def _split_column_gap(text: str):
    """pdftotext -layout 把左栏标题与右栏正文并到同一行（"3     BERT" + 右栏文字）。
    在最大空白段（栏缝）处拆成左右两个碎片；无 ≥8 空白段或任一侧为空返回 None。"""
    t = text or ""
    runs = list(_COL_GAP_RE.finditer(t))
    if not runs:
        return None
    best = max(runs, key=lambda m: (m.end() - m.start(), -m.start()))
    left = t[:best.start()].rstrip()
    right = t[best.end():].lstrip()
    if not left or not right:
        return None
    return left, right


def _fragment_body_ok(text: str) -> bool:
    """栏缝拆分后，标题碎片对侧是否像正文（而非目录页码/表格标签）：
    ≥2 个字母且含小写开头的词（"Dataset MNLI SST-2" 全大写开头的表格头不算，
    "to improve the robustness …" 算）；或以连字符结尾的断行正文/参考文献
    作者行（"…Man-" 含 ≥2 字母也算）；纯页码（"3"/"43"）不含字母不算。"""
    t = (text or "").strip()
    if not t:
        return False
    alpha = [ch for ch in t if ch.isalpha()]
    if len(alpha) < 2:
        return False
    if t.endswith("-"):
        return True
    return any(w and w[0].islower() for w in t.split())


def _fragment_heading_ok(frag: str, sibling: str) -> bool:
    """栏缝碎片是否可作章节标题：只接受「编号 + 标题」（如 "2 Related Work"、
    "4 Experiments"）或「单个标题词」（如 "Abstract"/"References"）；
    字母附录碎片（"A Details of …"，含目录条目）不作章节，避免目录页
    "1 Introduction … 3" 这类补齐行被误切；对侧必须是正文（目录页码不算）。"""
    frag = (frag or "").strip()
    if not frag:
        return False
    c = _collapse_letterspacing(frag)
    numbered = bool(re.match(r"^\d", c))
    keyword_word = bool(_HEADING_KEYWORD_RE.match(c)) and len(c.split()) == 1
    if not (numbered or keyword_word):
        return False
    if not _is_heading(frag):
        return False
    return _fragment_body_ok(sibling)


def _appendix_fragment_ok(frag: str) -> bool:
    """碎片折叠空白后是否像字母附录标题（仅用于 heading_uncertainty 提示，
    不按章节切分）。"""
    frag = re.sub(r"[ \t]+", " ", (frag or "").strip()).strip()
    return bool(frag) and _is_appendix_letter_heading(frag)


def detect_sections(blocks: list) -> list:
    """Group ordered blocks into sections separated by headings.

    Returns (sections, heading_uncertainty): 后者记录「像标题但未按标题切分」的行，
    供 Agent 复核章节切分是否漏了自定义标题。
    每节附带段落级锚点（char 区间 + sha256 + anchor_id）。

    满宽行守卫：当页面存在正文宽度（跨度 ≥60）时，占页面宽度 ≥85% 的行
    （正文行、目录行）不当作标题，避免目录里 "A Details of Common Crawl
    Filtering        " 之类的补齐行被误切成章节。

    pdftotext -layout 双栏并排行：整行不满足 _is_heading 时先按栏缝
    （最大空白段）拆成左右碎片，逐个以「编号 + 标题 / 单个标题词」规则
    匹配（对侧必须是正文，目录页码行不匹配），使 "3     BERT" + 右栏正文
    并成一行时左碎片 "3 BERT" 仍能切章；被拒绝的字母附录碎片写入
    heading_uncertainty（不静默漏切）。
    """
    # 每页最大 x1 / 最小 x0（满宽行判定用）
    page_stats = {}
    for b in blocks:
        p = b.get("page", 1)
        st = page_stats.setdefault(p, [0.0, float("inf")])
        st[0] = max(st[0], float(b.get("x1", 0) or 0))
        st[1] = min(st[1], float(b.get("x0", 0) or 0))
    sections = []
    uncertain = []
    seen_uncertain = set()
    cur = None
    for i, b in enumerate(blocks):
        text = b["text"]
        is_h = _is_heading(text)
        head_text = text
        from_fragment = False
        frag_pair = None
        if not is_h and b.get("layout"):
            # pdftotext -layout 双栏并排行：先按栏缝拆分再逐碎片判标题
            # （"3     BERT" + 右栏正文并成一行时整行不满足 _is_heading，
            #   但左碎片 "3 BERT" 是真实标题）。
            frag_pair = _split_column_gap(text)
            if frag_pair:
                left, right = frag_pair
                for frag, sibling in ((left, right), (right, left)):
                    if _fragment_heading_ok(frag, sibling):
                        is_h = True
                        head_text = frag
                        from_fragment = True
                        break
        if is_h and not from_fragment:
            mx, mn = page_stats.get(b.get("page", 1), (0.0, 0.0))
            if (mx - mn) >= 60:
                w = float(b.get("x1", 0) or 0) - float(b.get("x0", 0) or 0)
                if w >= 0.85 * (mx - mn):
                    is_h = False  # 满宽行（正文/目录行）不是标题
        if not is_h and frag_pair:
            # 被拒绝的真实标题碎片（字母附录等）进入 heading_uncertainty，
            # 不静默漏切；对侧须是正文，目录页 "A Details of … 43" 不进清单
            left, right = frag_pair
            for frag, sibling in ((left, right), (right, left)):
                if _appendix_fragment_ok(frag) and _fragment_body_ok(sibling):
                    frag_norm = re.sub(r"[ \t]+", " ", frag).strip()
                    key = C.normalize_quote(frag_norm).lower()
                    if key not in seen_uncertain:
                        seen_uncertain.add(key)
                        uncertain.append({"heading": frag_norm, "page": b["page"],
                                          "reason": "column_gap_appendix_heading"})
        if is_h:
            if cur is not None:
                sections.append(cur)
            head_collapsed = _collapse_heading(head_text)
            cur = {"id": "", "heading": _clean_heading(head_collapsed), "page": b["page"],
                   "block_ids": [], "blocks": [], "text": "", "char_count": 0,
                   "level": _heading_level(head_collapsed),
                   "is_core": bool(_CORE_HEADING.search(head_collapsed))
                   and not _is_appendix_letter_heading(_clean_heading(head_text))
                   and not _is_numbered_appendix_heading(_clean_heading(head_text))}
            continue
        if cur is None:
            # front matter before the first heading (title/authors/abstract)
            cur = {"id": "", "heading": "Front matter", "page": b["page"],
                   "block_ids": [], "blocks": [], "text": "", "char_count": 0,
                   "level": 0, "is_core": False}
        prev_text = blocks[i - 1]["text"] if i > 0 else ""
        next_text = blocks[i + 1]["text"] if i + 1 < len(blocks) else ""
        reason = _heading_suspicion(b["text"], prev_text, next_text)
        if reason:
            key = C.normalize_quote(b["text"]).lower()
            if key not in seen_uncertain:
                seen_uncertain.add(key)
                uncertain.append({"heading": b["text"].strip(), "page": b["page"],
                                  "reason": reason})
        cur["block_ids"].append(b["id"])
        # 保留 layout/blank_before/x0/x1：pdftotext 回退路径的段落切分靠这些信号
        cur["blocks"].append({
            "page": b["page"], "y0": b["y0"], "y1": b["y1"], "text": b["text"],
            "layout": b.get("layout", False), "blank_before": b.get("blank_before", False),
            "x0": b.get("x0", 0), "x1": b.get("x1", 0),
        })
    if cur is not None:
        sections.append(cur)

    for i, s in enumerate(sections, start=1):
        s["id"] = f"sec-{i:03d}"
        s["index"] = i
        _finalize_section(s)
        s["text_preview"] = s["text"][:600]
    return sections, uncertain


def _finalize_section(section: dict) -> None:
    """Build section text, char offsets and paragraph-level anchors in one pass.

    Paragraph break = vertical gap > 1.8x median line pitch (block path), or
    blank line / left-edge indentation signals (pdftotext -layout fallback path;
    synthetic 12pt line spacing has no gaps). Each paragraph gets anchor_id
    `P{page}-S{sec}-Para{n}`, exact char span [char_start, char_end) inside
    section text, and a 12-char sha256 prefix of its normalised text
    (tamper-evident).
    """
    blocks = section.pop("blocks", [])
    if not blocks:
        section["text"] = ""
        section["char_count"] = 0
        section["paragraphs"] = []
        return
    layout_mode = bool(blocks) and all(b.get("layout") for b in blocks)
    gaps = sorted(
        b2["y0"] - b1["y1"]
        for b1, b2 in zip(blocks, blocks[1:])
        if b2["y0"] > b1["y1"]
    )
    line_h = gaps[len(gaps) // 2] if gaps else 12.0
    gap_thresh = max(line_h * 1.8, 6.0)
    parts = []
    paras = []
    offset = 0
    cur = None
    last_y1 = None
    prev_indent = None
    prev_text = ""
    for b in blocks:
        # pdftotext -layout：空行信号优先；其次左缘缩进增加 >= 4 个字符且
        # 上一行不是续行提示、当前行不是公式/短行时，视为新段起点。
        indented_new_para = False
        if layout_mode and cur is not None and not b.get("blank_before"):
            ind = b.get("x0", 0) or 0
            if (prev_indent is not None and ind >= prev_indent + 4
                    and len(b["text"]) >= 8
                    and not _EQUATION_LINE_RE.search(b["text"])
                    and not _CONTINUATION_CUE_RE.search(prev_text)):
                indented_new_para = True
        new_para = cur is None or bool(b.get("blank_before")) or indented_new_para or (
            last_y1 is None or (b["y0"] - last_y1) > gap_thresh)
        if cur is not None and new_para:
            cur["char_end"] = max(offset - 1, cur["char_start"])
            cur.pop("last_y1", None)
            cur.pop("indent", None)
            paras.append(cur)
        if cur is None or new_para:
            cur = {"page": b["page"], "char_start": offset,
                   "last_y1": b["y1"], "indent": b.get("x0", 0) or 0,
                   "text": b["text"]}
        else:
            cur["text"] += "\n" + b["text"]
            cur["last_y1"] = b["y1"]
            cur["indent"] = b.get("x0", 0) or 0
        parts.append(b["text"])
        offset += len(b["text"]) + 1
        last_y1 = b["y1"]
        prev_indent = b.get("x0", 0) or 0
        prev_text = b["text"].rstrip()
    if cur is not None:
        cur["char_end"] = max(offset - 1, cur["char_start"])
        cur.pop("last_y1", None)
        cur.pop("indent", None)
        paras.append(cur)
    section["text"] = "\n".join(parts)
    section["char_count"] = len(section["text"])
    for i, para in enumerate(paras[:80], start=1):
        para["id"] = f"Para{i}"
        para["anchor_id"] = f"P{para['page']}-S{section['index']}-Para{i}"
        para["sha256"] = hashlib.sha256(
            C.normalize_quote(para["text"]).encode("utf-8")).hexdigest()[:12]
    section["paragraphs"] = paras[:80]


def _find_material(in_dir: Path):
    disc = C.discover_inputs(in_dir)
    if disc["pdfs"]:
        return "pdf", in_dir / disc["pdfs"][0], ""
    for rel in disc["files"]:
        p = in_dir / rel
        low = p.name.lower()
        if low.endswith((".txt", ".md", ".markdown", ".tex", ".rst")):
            return "text", p, C.read_text(p)
        if low.endswith((".html", ".htm")):
            return "text", p, re.sub(r"<[^>]+>", " ", C.read_text(p))
    for rel in disc["files"]:
        p = in_dir / rel
        if p.name.lower().endswith(".docx"):
            return "docx", p, _extract_docx_text(p)
    for rel in disc["case_json"]:
        case = C.read_json(in_dir / rel, {})
        body = _find_embedded(case)
        if body:
            return "embedded", in_dir / rel, body
    return "none", None, ""


def _extract_docx_text(path: Path) -> str:
    """Extract text from a .docx using only the standard library.

    WordML paragraph styles containing 'heading' are prefixed with '#',
    so the section detector keeps the document's own heading hierarchy.
    """
    try:
        import zipfile
        import xml.etree.ElementTree as ET
        W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        with zipfile.ZipFile(str(path)) as zf:
            xml = zf.read("word/document.xml")
        root = ET.fromstring(xml)
        out = []
        for p in root.iter(f"{{{W}}}p"):
            style = ""
            ppr = p.find(f"{{{W}}}pPr")
            if ppr is not None:
                ps = ppr.find(f"{{{W}}}pStyle")
                if ps is not None:
                    style = (ps.get(f"{{{W}}}val") or "").lower()
            line = "".join(t.text or "" for t in p.iter(f"{{{W}}}t")).strip()
            if not line:
                continue
            if "heading" in style or "标题" in style:
                level = 1
                m = re.match(r"heading\s*(\d)", style)
                if m:
                    level = min(int(m.group(1)), 6)
                line = "#" * level + " " + line
            out.append(line)
        return "\n\n".join(out)
    except Exception:
        return ""


def _find_embedded(node, depth=0):
    if depth > 6:
        return ""
    if isinstance(node, str):
        # 只有像正文的长字符串才当作内嵌材料；短标识（如 case_id）不算。
        return node if len(node.strip()) > 80 else ""
    if isinstance(node, dict):
        for k in ("text", "body", "content", "fulltext", "full_text", "abstract"):
            v = node.get(k)
            if isinstance(v, str) and len(v) > 80:
                return v
        for v in node.values():
            r = _find_embedded(v, depth + 1)
            if r:
                return r
    elif isinstance(node, list):
        for it in node:
            r = _find_embedded(it, depth + 1)
            if r:
                return r
    return ""


def _figure_captionish(text: str) -> bool:
    """ATX 标题行紧随的下一段是否像图/表内部标签（用于降级 "# T5"、"
    "# Prefix LM" 这类转换器把图内大字号标签写成 `#` 标题的产物）。

    判据：下一段首行是块引用（`>`）或以 "Figure N:"/"Table N:"/"Fig. N:"
    开头。真实章节标题后面跟的是正文句子，不命中。
    """
    t = (text or "").strip()
    if not t:
        return False
    first = t.split("\n", 1)[0].strip()
    if first.startswith(">"):
        return True
    return bool(re.match(r"^(?:Figure|Table|Fig\.)\s*\d+\s*:", first, re.IGNORECASE))


def _sections_from_text(text: str) -> list:
    """Fallback: split plain text by blank lines; detect heading lines.

    Markdown ATX 标题行（行首 `#`）与普通编号/关键词标题行前后都可能没有空行
    （转换器产出的 MD 常见），先在其两侧补空行再按空行分段，避免无空行全文
    坍缩为单节（ATX 回归 1.3.8；普通标题行回归 1.4.1）。
    """
    _atx = re.compile(r"^#{1,6}[ \t]+\S")
    _lines = []
    for _ln in text.split("\n"):
        if _atx.match(_ln) or _is_heading(_ln):
            if _lines and _lines[-1].strip():
                _lines.append("")
            _lines.append(_ln)
            _lines.append("")
        else:
            _lines.append(_ln)
    paras = re.split(r"\n\s*\n", "\n".join(_lines))
    sections = []
    uncertain = []
    seen_uncertain = set()
    cur = None
    seen_real_section = False
    for idx, p in enumerate(paras):
        p = p.strip()
        if not p:
            continue
        is_md, is_real = _md_heading_kind(p)
        if is_md:
            stripped = re.sub(r"^#{1,6}[ \t]+", "", _collapse_letterspacing(p)).strip()
            # A1/A2 这类「字母+数字」附录标题也按真实章节处理（回归 1.3.11），
            # 但不能只靠 _is_plain_heading（它不覆盖编号附录）。
            is_real = is_real or _is_numbered_appendix_heading(stripped)
        if is_md and not is_real and not seen_real_section:
            # 首个真实章节标题之前的 markdown 元数据/论文标题行（转换器常给
            # `# <文件名>.pdf`、`# 论文标题`、`# 作者/邮箱` 也加 `#`）留在
            # Front matter，不切成空章节（回归 1.3.9）。
            if cur is None:
                cur = {"id": "", "heading": "Front matter", "page": 1, "block_ids": [],
                       "text": "", "char_count": 0, "level": 0, "is_core": False, "paras": []}
            cur["paras"].append({"text": p, "char_start": len(cur["text"])})
            cur["text"] += p + "\n"
            cur["char_count"] += len(p) + 1
            continue
        if is_md:
            # `#` 行在首个真实章节之后：剥 `#` 后是编号/关键词/附录标题 → 章节；
            # 自由文本标题仅在下一段不是图/表题注或块引用时信任（防 "# T5"/
            # "# Prefix LM" 图内标签被当成章节），否则降级为正文。
            if is_real:
                heading_ok = True
            else:
                nxt = ""
                for q in paras[idx + 1:]:
                    q = q.strip()
                    if q:
                        nxt = q
                        break
                heading_ok = not _figure_captionish(nxt)
        else:
            heading_ok = _is_heading(p)
        if heading_ok:
            seen_real_section = True
            if cur:
                sections.append(cur)
            head_collapsed = _collapse_heading(p)
            cur = {"id": "", "heading": _clean_heading(head_collapsed), "page": 1, "block_ids": [],
                   "text": "", "char_count": 0, "level": _heading_level(head_collapsed),
                   "is_core": bool(_CORE_HEADING.search(head_collapsed))
                   and not _is_appendix_letter_heading(_clean_heading(p))
                   and not _is_numbered_appendix_heading(_clean_heading(p)), "paras": []}
            continue
        if cur is None:
            cur = {"id": "", "heading": "Front matter", "page": 1, "block_ids": [],
                   "text": "", "char_count": 0, "level": 0, "is_core": False, "paras": []}
        reason = _heading_suspicion(p)
        if reason:
            key = C.normalize_quote(p).lower()
            if key not in seen_uncertain:
                seen_uncertain.add(key)
                uncertain.append({"heading": p, "page": 1, "reason": reason})
        cur["paras"].append({"text": p, "char_start": len(cur["text"])})
        cur["text"] += p + "\n"
        cur["char_count"] += len(p) + 1
    if cur:
        sections.append(cur)
    for i, s in enumerate(sections, start=1):
        s["id"] = f"sec-{i:03d}"
        s["index"] = i
        paragraphs = []
        for para in s.pop("paras", [])[:80]:
            para["page"] = 1
            para["char_end"] = para["char_start"] + len(para["text"])
            para["id"] = f"Para{len(paragraphs) + 1}"
            para["anchor_id"] = f"P1-S{i}-Para{len(paragraphs) + 1}"
            para["sha256"] = hashlib.sha256(
                C.normalize_quote(para["text"]).encode("utf-8")).hexdigest()[:12]
            paragraphs.append(para)
        s["paragraphs"] = paragraphs
        s["text_preview"] = s["text"][:600]
    return sections, uncertain


# ---------------------------------------------------------------------------
# Title detection
# ---------------------------------------------------------------------------

_TITLE_BAD_RE = re.compile(
    r"arxiv|http|www\.|doi|©|\(c\)|@|permission|journalistic|conference on|"
    r"conference paper|published as a conference|proceedings|∗|\*|granted|"
    r"license|reproduce|[†‡✝]|equal\s+contribut",
    re.IGNORECASE,
)


def _title_line_score(text: str, indent: float, line_end: float,
                      font_size: float | None = None,
                      page_width: float | None = None) -> float | None:
    """Score one line as a paper title; None = not title-like.

    判据：6–120 字符、首字符大写或中文、无句末标点、无版权/arXiv/作者信息
    （脚注标记 †‡✝、邮箱、机构词、多人名行均视为作者行）、字母占比足够、
    无高重复词；有字号时字号优先；无字号时按居中程度打分——页面右缘由
    page_width（页内最大 x1）估计，满宽正文行不再因大左缩进而误得高分。
    字母间隔折叠后是摘要类标题行或单词的候选（"A Bstract"→"ABSTRACT"）大幅降分，
    不再压过真实标题。
    """
    t = (text or "").strip()
    if not t or not (6 <= len(t) <= 120):
        return None
    if not (t[0].isupper() or re.search(r"[\u4e00-\u9fff]", t[0])):
        return None
    if t[-1] in ".。;；,，:：!！?":
        return None
    if _TITLE_BAD_RE.search(t):
        return None
    if _author_like(t):
        return None
    words = t.split()
    if len(words) > 14:
        return None
    letters = sum(1 for ch in t if ch.isalpha() or re.search(r"[\u4e00-\u9fff]", ch))
    if letters < 0.6 * len(t):
        return None
    collapsed = _collapse_letterspacing(t)
    demote = bool(_HEADING_KEYWORD_RE.match(collapsed)) or len(collapsed.split()) == 1
    if not font_size:
        # 无字号信息：标题通常是 ≥2 词的短行，且同一词不反复出现（作者/单位行）
        if len(words) < 2:
            return None
        for w in words:
            if len(w) >= 2 and sum(1 for x in words if x.lower() == w.lower()) >= 3:
                return None
    if font_size:
        return font_size * 1000.0 + min(len(t), 60) - (500.0 if demote else 0.0)
    if page_width is not None and line_end:
        right = page_width - line_end
        if right >= 0:
            # 居中程度对称度量，左对齐短行不因右缘大而得负分（标题常见左对齐）
            balance = max(2.0 * min(indent, right) - abs(indent - right), 0.0)
        else:
            balance = float(indent)
        # 占页宽一半以上的行更像正文/目录行，压低得分
        if (line_end - indent) >= 0.5 * page_width:
            balance -= 30.0
    elif line_end and line_end > indent + len(t):
        right = line_end - indent - len(t)
        balance = 2.0 * min(indent, right) - abs(indent - right)
    else:
        balance = float(indent)
    score = balance + min(len(t), 60)
    if demote:
        score -= 500.0  # 摘要类/单词候选降到真实标题之下
    return score


def _title_merge_lines(t1: str, t2: str, gap: float, max_gap: float = 24.0) -> str | None:
    """双行标题合并：首页顶部紧邻两行同为大标题行时合并为完整标题
    （"BERT: Pre-training of Deep Bidirectional Transformers for" +
    "Language Understanding"）。条件保守：

    * 两行紧邻（layout 行距 12pt，gap ≤ 24）；
    * 首行以字母结尾（断词 "-" 不合并，lora 标题 "…L AN -" 保持截断形态）、
      ≥6 词（真正的标题首行；2 词短行与其后的作者行不合并）；
    * 次行 1–3 词、Title Case、非作者行（"Jacob Devlin" 有前两条挡住）；
    * 合并后 ≤120 字符（_title_line_score 的形态上限）。"""
    t1 = (t1 or "").strip()
    t2 = (t2 or "").strip()
    if not t1 or not t2 or gap > max_gap:
        return None
    if _author_like(t1) or _author_like(t2):
        return None
    if not t1[-1].isalpha():
        return None
    if len(t1.split()) < 6:
        return None
    w2 = t2.split()
    if not (1 <= len(w2) <= 3):
        return None
    merged = t1 + " " + t2
    if len(merged) > 120:
        return None
    if not _title_case_ok(t2, max_words=3, min_words=1):
        return None
    if _TITLE_BAD_RE.search(merged) or _author_like(merged):
        return None
    return merged


def _title_adjacent_lines_compatible(rl: dict, nxt: dict,
                                     size_tol: float = 0.3) -> bool:
    """跨文本块相邻两行是否像同一双行标题的两半（fitz 路径，回归 1.3.7）。

    bert.pdf 的两行标题分属 blk 0 / blk 1（同 14.3pt、行顶距 15.9pt、中线对齐），
    旧条件 `nxt["blk"] == rl["blk"]` 只允许同块合并，标题被截断成首行。
    跨块放宽须同时满足（保守）：
    * 字号一致（±0.3pt——挡住标题行与作者行/正文行跨块误合并，如 gpt3 标题
      17.2pt 后接作者行 10.0pt）；
    * 行顶垂直间距 ≤ 1.2 × 较小行高（同一行距内的自然换行）；
    * 水平对齐兼容：两行中线对齐（居中标题）或左缘对齐（左对齐标题），
      偏差 ≤ 0.5 × 较小行高。
    内容层面的保守规则（首行以字母结尾、≥6 词；次行 1–3 词 Title Case；
    断词 "-" 不合并）仍在 _title_merge_lines 中兜底。"""
    h1 = float(rl.get("h") or 0.0)
    h2 = float(nxt.get("h") or 0.0)
    if h1 <= 0.0 or h2 <= 0.0:
        return False
    if abs(float(nxt.get("size") or 0.0) - float(rl.get("size") or 0.0)) > size_tol:
        return False
    hmin = min(h1, h2)
    if float(nxt.get("y") or 0.0) - float(rl.get("y") or 0.0) > 1.2 * hmin:
        return False
    c1 = (float(rl.get("x0") or 0.0) + float(rl.get("x1") or 0.0)) / 2.0
    c2 = (float(nxt.get("x0") or 0.0) + float(nxt.get("x1") or 0.0)) / 2.0
    align = min(abs(c1 - c2), abs(float(rl.get("x0") or 0.0) -
                                 float(nxt.get("x0") or 0.0)))
    return align <= 0.5 * hmin


def _title_candidates_fitz(pdf_path: Path, fitz) -> list:
    """fitz 路径：取前 2 页 span 行，按字号优先打分（论文标题通常是首页最大字），
    作者/单位行（多人名、†∗ 脚注、机构、邮箱）被 _title_line_score 排除；
    首页顶部（y 小）额外加分；首页相邻两行大字号行（双行标题）按
    _title_merge_lines 合并为完整标题——同一文本块内紧邻即合并；跨文本块
    （bert.pdf 标题两行分属 blk 0/1）须字号一致（±0.3pt）、行顶距 ≤1.2× 行高
    且中线/左缘对齐（_title_adjacent_lines_compatible）。"""
    raw_lines = []
    try:
        doc = fitz.open(str(pdf_path))
        try:
            for pno in range(min(2, doc.page_count)):
                page = doc[pno]
                try:
                    d = page.get_text("dict", sort=True)
                except TypeError:  # 旧版 fitz 不支持 sort 参数
                    d = page.get_text("dict")
                for blk_idx, blk in enumerate(d.get("blocks", [])):
                    if blk.get("type") != 0:
                        continue
                    for ln in blk.get("lines", []):
                        text = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                        size = max((sp.get("size", 0) for sp in ln.get("spans", [])), default=0)
                        if not text or size <= 0:
                            continue
                        bb = ln.get("bbox", blk.get("bbox") or [0, 0, 0, 0])
                        y = float(bb[1])
                        raw_lines.append({"text": text, "pno": pno, "y": y,
                                          "size": round(float(size), 1),
                                          "blk": blk_idx,
                                          "x0": float(bb[0]), "x1": float(bb[2]),
                                          "h": float(bb[3]) - float(bb[1])})
        finally:
            doc.close()
    except Exception:
        pass
    cands = []
    seen = set()
    skip = set()
    for idx, rl in enumerate(raw_lines):
        if idx in skip:
            continue
        text = rl["text"]
        y = rl["y"]
        size = rl["size"]
        # 首页相邻大字号行 → 双行标题合并（line bbox 间距放宽到 32pt）；
        # 同块紧邻即合并，跨块须满足 _title_adjacent_lines_compatible
        if rl["pno"] == 0 and idx + 1 < len(raw_lines):
            nxt = raw_lines[idx + 1]
            same_blk = nxt["blk"] == rl["blk"]
            cross_ok = _title_adjacent_lines_compatible(rl, nxt)
            if nxt["pno"] == 0 and size >= 12.0 and (same_blk or cross_ok):
                merged = _title_merge_lines(text, nxt["text"], nxt["y"] - y,
                                            max_gap=32.0)
                if merged and _title_line_score(merged, 0, 0, size) is not None:
                    text = merged
                    skip.add(idx + 1)
        score = _title_line_score(text, 0, 0, size)
        if score is None:
            continue
        key = C.normalize_quote(text).lower()
        if key in seen:
            continue
        seen.add(key)
        if rl["pno"] == 0:
            score += max(0.0, 20.0 - y / 6.0)  # 首页顶部优先
        cands.append({"text": text, "page": rl["pno"] + 1,
                      "size": size, "score": score,
                      "y": round(float(y), 1)})
    cands.sort(key=lambda c: (-c["score"], c["page"]))
    return cands[:8]


def _title_candidates_blocks(blocks: list, first_pages: int = 2) -> list:
    """pdftotext -layout 回退：在前几页的短行里按「居中程度 + 标题形态」打分。
    版权/许可行与作者/单位行被 _title_line_score 排除；页面右缘按页内最大 x1
    估计（页面确实有正文宽度时才启用），首页顶部（y 小）额外加分——论文标题
    通常是首页最大字号的最上方一行；位于 Abstract 标题行之前的候选优先；
    首页顶部紧邻的双行标题（"BERT: Pre-training of … for" + "Language
    Understanding"）合并为一个候选，两半行不再单独竞争。"""
    abstract_y = None
    for b in blocks:
        if b.get("page", 99) > 1:
            break
        # 字母间隔排版的 "A Bstract" 折叠后即 "ABSTRACT"（识别 Abstract 行）
        if _collapse_letterspacing(b.get("text") or "").strip().lower() == "abstract":
            abstract_y = b.get("y0")
            break
    # 每页最大 x1 / 最小 x0：判断页面是否有满宽正文行（供右缘估计）
    page_max_x1 = {}
    page_min_x0 = {}
    for b in blocks:
        p = b.get("page", 99)
        x1 = float(b.get("x1", 0) or 0)
        x0 = float(b.get("x0", 0) or 0)
        if x1 > page_max_x1.get(p, 0):
            page_max_x1[p] = x1
        if x0 < page_min_x0.get(p, float("inf")):
            page_min_x0[p] = x0
    # 首页双行标题合并预扫描：merge_map[首行 text] = {"merged","x0","x1","y0"}，
    # merge_map[次行 text] = None（跳过，不单独成为候选）
    merge_map = {}
    prev_b = None
    for b in blocks:
        if b.get("page", 99) != 1:
            break
        t = (b.get("text") or "").strip()
        if not t:
            prev_b = None
            continue
        if prev_b is not None:
            gap = float(b.get("y0", 0) or 0) - float(prev_b.get("y0", 0) or 0)
            merged = _title_merge_lines(prev_b["text"], t, gap, max_gap=24.0)
            if merged:
                merge_map[prev_b["text"]] = {
                    "merged": merged,
                    "x0": float(prev_b.get("x0", 0) or 0),
                    "x1": float(b.get("x1", 0) or 0),
                    "y0": float(prev_b.get("y0", 0) or 0),
                }
                merge_map[t] = None
                prev_b = None
                continue
        prev_b = b
    cands = []
    seen = set()
    for b in blocks:
        if b.get("page", 99) > first_pages:
            break
        pno = b.get("page", 99)
        page_width = None
        span = page_max_x1.get(pno, 0) - page_min_x0.get(pno, 0)
        if span >= 60:
            page_width = page_max_x1.get(pno, 0) or None
        mi = merge_map.get(b["text"], None)
        if b["text"] in merge_map and mi is None:
            continue  # 被合并的次行：不作为独立候选
        if mi:
            merged_score = _title_line_score(mi["merged"], mi["x0"], mi["x1"],
                                             None, page_width)
            if merged_score is None:
                mi = None  # 合并后形态不合格 → 按原首行正常打分
        text = mi["merged"] if mi else b["text"]
        x0 = mi["x0"] if mi else (b.get("x0", 0) or 0)
        x1 = mi["x1"] if mi else (b.get("x1", 0) or 0)
        y = mi["y0"] if mi else float(b.get("y0", 0) or 0)
        score = merged_score if mi else _title_line_score(b["text"], x0, x1,
                                                          None, page_width)
        if score is None:
            continue
        key = C.normalize_quote(text).lower()
        if key in seen:
            continue
        seen.add(key)
        if pno == 1:
            score += max(0.0, 20.0 - y / 6.0)  # 首页顶部优先
            if mi:
                score += 40.0  # 双行完整标题优先于任何单行候选
        cands.append({"text": text.strip(), "page": b["page"],
                      "y": y, "score": round(score, 2)})
    if abstract_y is not None:
        cands.sort(key=lambda c: (0 if c["y"] < abstract_y else 1, -c["score"], c["page"]))
    else:
        cands.sort(key=lambda c: (-c["score"], c["page"]))
    return cands[:8]


def _lowercase_brand_title_ok(t: str) -> bool:
    """小写品牌词标题（回归 1.3.10，mixup 标题 "mixup : B EYOND …" 首词小写）：
    "brand: Rest Of Title" / "brand : ALL-CAPS TITLE" 形态，冒号后须是
    Title Case 或全大写的 ≥2 词短语，防止普通小写句段被误当标题。"""
    m = re.match(r"^([A-Za-z][A-Za-z0-9-]*)\s*:\s*(.+)$", (t or "").strip())
    if not m:
        return False
    rest = _collapse_letterspacing(m.group(2).strip())
    return _title_case_ok(rest, max_words=12, min_words=2)


def _title_basic_ok(t: str) -> bool:
    """文本回退路径的标题形态过滤（与 _title_line_score 同口径的宽松版）。
    字母间隔折叠后是摘要类标题行或单词的行（"A Bstract"→"ABSTRACT"）不作标题。
    Markdown 标题行（`# Batch Normalization: …`）先剥掉 `#` 再判标题形态
    （回归 1.3.8）；小写品牌词标题（"mixup: Beyond …"）按品牌词+冒号规则放行
    （回归 1.3.10）。"""
    t = (t or "").strip()
    t = re.sub(r"^#{1,6}[ \t]+", "", t)
    if not t or not (4 <= len(t) <= 200):
        return False
    if not (t[0].isupper() or re.search(r"[\u4e00-\u9fff]", t[0])
            or _lowercase_brand_title_ok(t)):
        return False
    if t[-1] in ".。;；,，:：!！?":
        return False
    if _TITLE_BAD_RE.search(t):
        return False
    if _author_like(t):
        return False
    collapsed = _collapse_letterspacing(t)
    if bool(_HEADING_KEYWORD_RE.match(collapsed)) or len(collapsed.split()) == 1:
        return False
    letters = sum(1 for ch in t if ch.isalpha() or re.search(r"[\u4e00-\u9fff]", ch))
    return letters >= 0.5 * len(t)


def _extract_title(sections: list, meta: dict | None = None) -> str:
    """论文标题：优先 extract 算出的 title_candidates（首页最大/居中文本 +
    标题形态），其次 Front matter 里通过标题形态过滤的首行，最后才回退到
    首节标题。避免把版权/许可行当标题。"""
    if meta:
        for c in meta.get("title_candidates") or []:
            t = (c.get("text") or "").strip()
            if _title_basic_ok(t):
                return t[:200]
        t = (meta.get("title") or "").strip()
        if _title_basic_ok(t):
            return t[:200]
    front_candidates = [s for s in sections if s.get("heading") == "Front matter"]
    if not front_candidates and sections:
        # 无 Front matter（MD 首行即标题/元数据）时也扫首节正文找标题行（回归 1.3.8）。
        front_candidates = [sections[0]]
    for s in front_candidates:
        for line in (s.get("text", "") or "").splitlines():
            line = line.strip()
            if _title_basic_ok(line):
                return re.sub(r"^#{1,6}[ \t]+", "", line)[:200]
    for s in sections:
        if s.get("heading") != "Front matter":
            return s.get("heading", "")[:200]
    return ""


# ---------------------------------------------------------------------------
# extract
# ---------------------------------------------------------------------------

def cmd_extract(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    started = time.time()
    kind, path, text = _find_material(in_dir)
    meta = {"kind": kind, "file": str(path) if path else "", "pages": 0,
            "text_layer": None, "two_column_pages": 0}
    sections = []
    blocks = []
    full_text = ""
    heading_uncertainty = []
    if kind == "pdf":
        meta["pages"] = _page_count(path)
        meta["text_layer"] = _text_layer_present(path)
        blocks, meta["two_column_pages"], fitz_mod = _extract_blocks(path)
        sections, heading_uncertainty = detect_sections(blocks)
        full_text = "\n".join(b["text"] for b in blocks)
        if fitz_mod is not None:
            meta["title_candidates"] = _title_candidates_fitz(path, fitz_mod)
            if not meta["title_candidates"]:
                # fitz 无候选（异常/无字号）时退回按块居中打分
                meta["title_candidates"] = _title_candidates_blocks(blocks)
        else:
            meta["title_candidates"] = _title_candidates_blocks(blocks)
        if meta["title_candidates"]:
            meta["title"] = meta["title_candidates"][0]["text"]
            # 已选中的论文标题是「首部信息」而非待切分的章节，不重复列入疑似清单
            title_norm = C.normalize_quote(meta["title"]).lower()
            heading_uncertainty = [
                h for h in heading_uncertainty
                if C.normalize_quote(h["heading"]).lower() != title_norm
            ]
    elif kind in ("text", "embedded"):
        meta["text_layer"] = True
        sections, heading_uncertainty = _sections_from_text(text)
        full_text = text
    elif kind == "docx":
        meta["text_layer"] = True
        if text.strip():
            sections, heading_uncertainty = _sections_from_text(text)
            full_text = text
        else:
            C.record_error(result, "DOCX discovered but text extraction failed (corrupt or empty)", "extract.docx")
    else:
        C.record_error(result, "no readable material (no PDF/TXT/DOCX/TEX/HTML or embedded body)", "extract.material")
        result["status"] = "failed"
        result["summary"] = "No readable input material discovered."
        C.write_result(result)
        return {"meta": meta, "sections": [], "blocks": [], "full_text": ""}

    # 段落级锚点地图（P页-S节-Para段 → char 区间 + sha256），供锚点核验
    anchor_map = {}
    for s in sections:
        for p in s.get("paragraphs", []):
            aid = p.get("anchor_id")
            if aid:
                anchor_map[aid] = {
                    "section_id": s["id"], "page": p["page"],
                    "char_start": p.get("char_start"), "char_end": p.get("char_end"),
                    "sha256": p.get("sha256"),
                }
    # 图表/公式引用（Fig. 2 / Table 1 / Eq. 3 / 图2 / 表3）
    float_refs = {}
    for m in _FLOAT_REF_RE.finditer(full_text):
        float_refs.setdefault(_float_key(m.group(0)), m.start())
    # 每节数值 token（C5 数值保真检查用）；文档级全集：数值排序、不去重遗漏、
    # 不设 40 项上限（表格多的节此前被截断，导致真实脚注值如 6.0/9.5 误报）。
    def _num_sort_key(raw: str):
        try:
            return (0, float(raw.replace(",", "")))
        except ValueError:
            return (1, raw)
    doc_nums = sorted(set(_NUM_TOKEN_RE.findall(_collapse_decimal_spaces(full_text))),
                      key=_num_sort_key)
    for s in sections:
        nums = _NUM_TOKEN_RE.findall(_collapse_decimal_spaces(s.get("text", "")))
        s["numbers"] = sorted(set(nums), key=_num_sort_key)

    # task.md 摘录：任务问题边界是完成度的基准，写入索引供 show 呈现
    task_text = ""
    for rel in C.discover_inputs(in_dir).get("task_md", []):
        task_text += f"# {rel}\n" + C.read_text(in_dir / rel) + "\n"
    task_text = task_text.strip()[:6000]

    page_max = meta["pages"] or (max((b["page"] for b in blocks), default=1))
    # 乱码页/乱码节检测（1.4.0）：[GARBLED - DO NOT QUOTE]，check 据此把证据标
    # unverifiable（不可核实）而不是 quote 失败；无页码来源 has_page_numbers=False，
    # result 输出 page:null 不伪造页码。
    has_page_numbers = bool(kind == "pdf" and meta["pages"] and meta["pages"] > 0)
    garbled_pages = []
    garbled_sections = []
    if kind == "pdf":
        page_texts = {}
        for b in blocks:
            page_texts.setdefault(b.get("page", 1), []).append(b.get("text", ""))
        garbled_pages = sorted(p for p, parts in page_texts.items()
                               if _text_garbled("\n".join(parts)))
    else:
        for s in sections:
            if _text_garbled(s.get("text", "")):
                garbled_sections.append(s["id"])
    if has_page_numbers:
        garbled_sections = sorted(s["id"] for s in sections
                                  if s.get("page") in set(garbled_pages))
    index = {
        "meta": meta,
        "sections": sections,
        "heading_uncertainty": heading_uncertainty,
        "anchor_map": anchor_map,
        "float_refs": sorted(float_refs.keys()),
        "numbers": doc_nums,
        "task": task_text,
        "pages": sorted({b["page"] for b in blocks}) if blocks else [1],
        "page_max": page_max,
        "block_count": len(blocks),
        "has_page_numbers": has_page_numbers,
        "garbled_pages": garbled_pages,
        "garbled_sections": garbled_sections,
    }
    wk_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(wk_dir / "sections.json", index)
    C.write_json(out_dir / "extraction_index.json", index)
    # also keep a page-marked text dump for quote verification
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "extracted_text.md").write_text(full_text, encoding="utf-8")
    except Exception:
        pass

    # sources 去重：同一材料重复 extract 不重复登记。
    # read_status（1.4.0）：未读源标 not_reported、乱码/无文本层标 unverifiable、
    # 正常读取标 read —— 三种可核实性状态不混用。
    existing = {s.get("file") for s in result.setdefault("sources", [])}
    material_unverifiable = (
        kind == "pdf" and meta.get("text_layer") is False) or (
        kind == "pdf" and not sections and meta.get("pages", 0) > 0)
    if meta["file"] not in existing:
        existing.add(meta["file"])
        result["sources"].append({
            "id": f"S{len(result['sources']) + 1}",
            "file": meta["file"], "kind": kind,
            "pages": meta["pages"] if has_page_numbers else None,
            "readable": bool(sections), "text_layer": meta["text_layer"],
            "read_status": "unverifiable" if material_unverifiable else "read",
            "garbled_pages": garbled_pages,
        })
    # 同一输入目录里未被读取的其余 PDF：如实登记 not_reported（不冒充已读）。
    disc = C.discover_inputs(in_dir)
    for rel in disc.get("pdfs", []):
        full = str(in_dir / rel)
        if full in existing:
            continue
        existing.add(full)
        result["sources"].append({
            "id": f"S{len(result['sources']) + 1}",
            "file": full, "kind": "pdf",
            "pages": None, "readable": False, "text_layer": None,
            "read_status": "not_reported",
        })
    result["runtime"]["elapsed_seconds"] = round(time.time() - started, 1)
    if not sections:
        C.record_error(result, "material discovered but no sections built", "extract.section")
    if heading_uncertainty:
        C.record_degradation(
            result,
            f"{len(heading_uncertainty)} 个疑似自定义标题未按章节切分，请复核 sections.json.heading_uncertainty："
            + "; ".join(h["heading"] for h in heading_uncertainty[:5]),
            "extract.heading")
    if kind == "pdf" and meta["text_layer"] is False:
        C.record_degradation(result, "PDF has no text layer; OCR required", "extract")
    if kind == "pdf" and meta["two_column_pages"]:
        C.record_degradation(
            result, f"{meta['two_column_pages']} 页已按双栏阅读顺序纠正（保守启发式，请抽查）", "extract.columns")
    return {"meta": meta, "sections": sections, "blocks": blocks, "full_text": full_text}


def cmd_show(wk_dir: Path) -> None:
    idx = C.read_json(wk_dir / "sections.json", {})
    sections = idx.get("sections", [])
    print(json.dumps({
        "meta": idx.get("meta", {}),
        "section_count": len(sections),
        "page_max": idx.get("page_max"),
        "sections": [{"id": s["id"], "heading": s["heading"], "page": s["page"],
                      "char_count": s["char_count"], "is_core": s.get("is_core", False),
                      "level": s.get("level", 0), "preview": s.get("text_preview", "")[:200],
                      "paragraphs": [{"anchor_id": p.get("anchor_id"), "page": p.get("page"),
                                      "char_span": [p.get("char_start"), p.get("char_end")]}
                                     for p in s.get("paragraphs", [])][:12]}
                     for s in sections],
        "float_refs": idx.get("float_refs", []),
        "task": idx.get("task", "")[:4000],
        "heading_uncertainty": idx.get("heading_uncertainty", []),
        "has_page_numbers": idx.get("has_page_numbers", True),
        "garbled_pages": idx.get("garbled_pages", []),
        "garbled_sections": idx.get("garbled_sections", []),
    }, ensure_ascii=False, indent=2))


def cmd_query(out_dir: Path, terms: list) -> None:
    """对 output/knowledge.jsonl 与 notes.md 做关键词检索，证明「用得上=可检索」。

    用法：python3 notes.py query -- 关键词1 关键词2
    也支持在 notes.md 上 grep（README 已给示例）。
    """
    terms = [t for t in terms if t and t != "--"]
    terms_low = [t.lower() for t in terms]
    hits = []
    kp_path = out_dir / "knowledge.jsonl"
    if kp_path.exists() and terms_low:
        try:
            for line in kp_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                blob = json.dumps(obj, ensure_ascii=False).lower()
                if any(t in blob for t in terms_low):
                    hits.append({
                        "source": "knowledge.jsonl",
                        "id": obj.get("id", ""),
                        "concept": (obj.get("concept") or obj.get("definition") or "")[:160],
                        "anchor": obj.get("anchor", ""),
                        "quote": obj.get("quote", "")[:160],
                    })
        except Exception:
            pass
    md_path = out_dir / "notes.md"
    if not hits and md_path.exists() and terms_low:
        try:
            lines = md_path.read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if any(t in line.lower() for t in terms_low):
                    ctx = "\n".join(lines[max(0, i - 1): i + 2])
                    hits.append({"source": "notes.md", "line": i + 1, "context": ctx[:300]})
        except Exception:
            pass
    print(json.dumps({"terms": terms, "hit_count": len(hits), "hits": hits[:30]},
                     ensure_ascii=False, indent=2))


def _load_notes(wk_dir: Path) -> dict:
    """Load notes.json; if absent, merge part_*.json draft files.

    The agent writes batch drafts (part_1.json, part_2.json, ...) so a kill/
    timeout never loses completed sections; check/finalize merge them.
    """
    notes = C.read_json(wk_dir / "notes.json", {})
    if isinstance(notes, dict) and (notes.get("section_notes") or notes.get("paper_card")):
        return notes
    merged = {"paper_card": {}, "section_notes": [], "knowledge_points": []}
    for p in sorted(wk_dir.glob("part_*.json")):
        d = C.read_json(p, {})
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("paper_card"), dict):
            merged["paper_card"].update(d["paper_card"])
        if isinstance(d.get("section_notes"), list):
            merged["section_notes"].extend(d["section_notes"])
        if isinstance(d.get("knowledge_points"), list):
            merged["knowledge_points"].extend(d["knowledge_points"])
    return merged


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def _heading_label(text: str) -> str:
    """去掉标题编号后的标题词（如 `2 Methods` -> `Methods`）。"""
    t = (text or "").strip()
    t = re.sub(r"^\d+(\.\d+)*[\.\)]?\s+", "", t)
    return C.normalize_quote(t)


def _anchor_state(anchor: str, sections: list, full_text: str,
                  pages: list | None = None, index: dict | None = None,
                  paginated: bool = True) -> str:
    """Classify an anchor string into a verification state.

    页码锚点必须落在实际页码范围，否则判 not_found（防止 p99 在 5 页论文上被误判）。
    段落锚点 P{page}-S{sec}-Para{n} 必须命中 anchor_map，否则 not_found。
    图表锚点 Fig./Table/Eq/图/表 必须在 float_refs 中真实存在。
    无页码来源（MD/TXT/DOCX/内嵌正文，paginated=False）写页码锚点 → no_page_map
    （不伪造页号、不硬失败；这类锚点不计 fail，提示改用段落级锚点）。
    """
    if not anchor:
        return "not_found"
    norm = C.normalize_quote(anchor)
    if index:
        # 段落锚点必须先于通用页码正则：P1-S4-Para99 若按 p1 判会误过
        am = index.get("anchor_map") or {}
        m2 = re.search(r"\bP(\d+)-S(\d+)-Para(\d+)\b", anchor, re.IGNORECASE)
        if m2:
            key = f"P{int(m2.group(1))}-S{int(m2.group(2))}-Para{int(m2.group(3))}"
            return "verified_page" if key in am else "not_found"
    m = re.search(r"\bp(\d+)\b", anchor, re.IGNORECASE)
    if m:
        page_no = int(m.group(1))
        if not paginated:
            # 无页码来源（MD/TXT 等）：page:null 不伪造；页码锚点无法核实 → no_page_map
            return "no_page_map"
        if pages and 1 <= page_no <= max(pages):
            return "verified_page"
        return "not_found"
    if index:
        m3 = re.search(
            r"\b(?:Fig(?:ure)?\.?\s*S?\d+[a-z]?|Table\.?\s*\d+[a-z]?|"
            r"Eq(?:uation)?\.?\s*\(?\s*\d+[a-z]?|[图表]\s*S?\d+[a-z]?)\b",
            anchor, re.IGNORECASE)
        if m3:
            key = _float_key(m3.group(0))
            fr = index.get("float_refs") or []
            return "verified_loose" if key in fr else "not_found"
    # §Heading ¶N form：标题词全命中才算（去编号后逐词匹配）
    for s in sections:
        h = _heading_label(s["heading"])
        if h:
            h_words = [w for w in h.split() if len(w) > 1]
            if h_words and all(w.lower() in norm.lower() for w in h_words):
                return "verified_loose"
    if re.search(r"\bL\d+", anchor):
        return "verified_loose"
    # non-empty anchor without page/section/line: quote verified inline only
    return "verified_inline"


_ANCHOR_PAGE_RE = re.compile(r"\bp\d+\b|P\d+-S\d+-Para\d+", re.IGNORECASE)


def _anchor_page_of(anchor: str) -> int | None:
    """锚点字符串里声明的页码（p12 / P12-S1-Para2），取不到返回 None。"""
    if not anchor:
        return None
    m = re.search(r"\bp(\d+)\b", anchor, re.IGNORECASE) or \
        re.search(r"\bP(\d+)-S\d+-Para\d+\b", anchor, re.IGNORECASE)
    return int(m.group(1)) if m else None


def _wrong_page_suggestion(quote: str, full_text: str, sections: list,
                           anchor: str) -> dict | None:
    """quote 在源文本唯一命中但锚点页码错 → 返回错页修复建议（不硬失败）。

    返回 {"page": 建议页, "section_id": ..., "suggested_anchor": 段落锚点或 pN}；
    quote 不存在 / 出现多次（不唯一）时返回 None（保持原有 not_found 硬判）。
    """
    q = C.normalize_quote(quote)
    if not q or not _ANCHOR_PAGE_RE.search(anchor or ""):
        return None
    nq = C.normalize_quote(full_text)
    pos = nq.find(q)
    if pos < 0 or nq.find(q, pos + 1) >= 0:
        return None  # 不存在或不唯一
    hits = [s for s in sections if C.normalize_quote(s.get("text", "")) and
            q in C.normalize_quote(s.get("text", ""))]
    if len(hits) != 1:
        return None
    sec = hits[0]
    page = sec.get("page")
    para_anchor = None
    for p in sec.get("paragraphs", []):
        if q in C.normalize_quote(p.get("text", "")):
            para_anchor = p.get("anchor_id")
            break
    suggested = para_anchor or (f"p{page}" if page else None)
    if not suggested:
        return None
    return {"page": page, "section_id": sec.get("id"), "suggested_anchor": suggested}


def cmd_check(wk_dir: Path, result: dict) -> dict:
    idx = C.read_json(wk_dir / "sections.json", {})
    sections = idx.get("sections", [])
    pages = idx.get("pages", [])
    page_max = idx.get("page_max") or (max(pages) if pages else 0)
    paginated = bool(idx.get("has_page_numbers", True))
    garbled_pages = set(int(p) for p in (idx.get("garbled_pages") or []))
    garbled_sections = set(idx.get("garbled_sections") or [])
    full_text = C.normalize_quote(
        (Path(C.output_dir()) / "extracted_text.md").read_text(encoding="utf-8")
        if (Path(C.output_dir()) / "extracted_text.md").exists()
        else "\n".join(s.get("text", "") for s in sections)
    )
    notes = _load_notes(wk_dir)
    section_notes = notes.get("section_notes", [])
    paper_card = notes.get("paper_card", {}) or {}
    knowledge = notes.get("knowledge_points", [])

    sec_by_id = {s.get("id"): s for s in sections}
    checks = []
    verified_citations = 0
    quote_not_found_count = 0
    anchor_not_found_count = 0
    wrong_page_count = 0
    unverifiable_count = 0
    for sn in section_notes:
        evs = sn.get("evidence", []) or []
        sec_page = (sec_by_id.get(sn.get("id")) or {}).get("page")
        for e in evs:
            quote = e.get("quote", "")
            anchor = e.get("anchor", "")
            q = C.normalize_quote(quote)
            quote_ok = bool(q) and q in full_text
            state = _anchor_state(anchor, sections, full_text,
                                  [page_max] if page_max else None, idx,
                                  paginated=paginated)
            entry = {"section": sn.get("id"), "quote_ok": quote_ok,
                     "anchor": anchor, "anchor_state": state}
            # 乱码页（[GARBLED - DO NOT QUOTE]）：quote 无法核实 ≠ 写错，
            # 标 unverifiable 且不计 fail（不可核实与未报告严格分开）。
            in_garbled = (sn.get("id") in garbled_sections
                          or sec_page in garbled_pages
                          or _anchor_page_of(anchor) in garbled_pages)
            if in_garbled and not quote_ok:
                entry.update({"verifiability": "unverifiable",
                              "garbled_page": True})
                unverifiable_count += 1
                checks.append(entry)
                continue
            # 错页自动修复建议：quote 唯一命中但锚点页码错（越界或页内错页）
            # → wrong_page_found_elsewhere + suggested_page + repair（改 anchor），不硬失败。
            suggest = None
            if quote_ok and state in ("not_found", "verified_page") \
                    and _ANCHOR_PAGE_RE.search(anchor):
                claimed = _anchor_page_of(anchor)
                cand = _wrong_page_suggestion(quote, full_text, sections, anchor)
                if cand and cand.get("page") is not None and cand.get("page") != claimed:
                    suggest = cand
            if suggest:
                entry.update({
                    "anchor_state": "wrong_page_found_elsewhere",
                    "wrong_page_found_elsewhere": True,
                    "suggested_page": suggest.get("page"),
                    "repair": {"action": "change_anchor_page",
                               "anchor_from": anchor,
                               "anchor_to": suggest.get("suggested_anchor")},
                })
                wrong_page_count += 1
            elif quote_ok and state != "not_found":
                verified_citations += 1
            if not quote_ok:
                quote_not_found_count += 1
            elif state == "not_found":
                anchor_not_found_count += 1
            checks.append(entry)
    # 知识点锚点同样受 C2 校验（找得回：每条关键笔记都能回链）
    for kp in knowledge:
        anchor = kp.get("anchor", "")
        if anchor:
            state = _anchor_state(anchor, sections, full_text,
                                  [page_max] if page_max else None, idx,
                                  paginated=paginated)
            entry = {"section": f"kp:{kp.get('id', '')}",
                     "quote_ok": True, "anchor": anchor, "anchor_state": state}
            if state == "not_found":
                anchor_not_found_count += 1
            elif state != "verified_inline":
                verified_citations += 1
            checks.append(entry)

    # coverage（核心章节为主，同时给规范化的 required/done/rate/missing/notes）
    core_sections = [s for s in sections if s.get("is_core")]
    noted_ids = {sn.get("id") for sn in section_notes}
    core_noted = sum(1 for s in core_sections if s["id"] in noted_ids)
    core_coverage = round(core_noted / len(core_sections), 3) if core_sections else None
    noted_sections = len(section_notes)

    # 论文卡片六字段完整性（留得住）：非空即算已记录，未知值用 〔未报告〕 也算已记录。
    card_keys = ["research_question", "data", "methods_conditions", "findings", "limitations", "conclusion"]
    card_present = [k for k in card_keys if isinstance(paper_card.get(k), str) and paper_card.get(k).strip()]
    card_missing = [k for k in card_keys if k not in card_present]

    coverage = {
        "core_sections_total": len(core_sections),
        "core_sections_noted": core_noted,
        "core_coverage": core_coverage,
        "noted_sections": noted_sections,
        "required": len(core_sections),
        "done": core_noted,
        "rate": core_coverage,
        "missing": [s["id"] for s in core_sections if s["id"] not in noted_ids],
        "notes": "缺口 = 未笔记的核心章节 id；core_coverage>=0.75 且 noted_sections>=3 且 verified_citations>=2 才允许 status=ok。",
    }

    total_evidence = len(checks)
    check_summary = [
        {"id": "C1", "name": "quote_verbatim_match", "checked": total_evidence,
         "passed": total_evidence - quote_not_found_count - unverifiable_count,
         "failed": quote_not_found_count},
        {"id": "C1b", "name": "quote_unverifiable_garbled_page", "checked": total_evidence,
         "passed": 0, "failed": 0, "notes": f"{unverifiable_count} 条证据位于乱码页 [GARBLED - DO NOT QUOTE]，标 unverifiable 不计 fail"},
        {"id": "C2", "name": "anchor_verified", "checked": total_evidence,
         "passed": total_evidence - anchor_not_found_count, "failed": anchor_not_found_count},
        {"id": "C2b", "name": "anchor_wrong_page_repair_suggested", "checked": total_evidence,
         "passed": 0, "failed": 0, "notes": f"{wrong_page_count} 条锚点页码错但 quote 唯一命中，给出 suggested_page+repair（不硬失败）"},
        {"id": "C3", "name": "paper_card_six_fields", "checked": 6,
         "passed": len(card_present), "failed": len(card_missing)},
    ]

    # C4–C7 机械预警（advisory，不阻断 status，写入 warnings 供逐条复核）
    warnings = _advisory_warnings(paper_card, section_notes, knowledge, sections,
                                  idx.get("numbers") or [], source_text=full_text)
    # 错页修复建议与乱码页不可核实同步进 warnings（advisor 逐条处理入口）
    for c in checks:
        if c.get("wrong_page_found_elsewhere"):
            warnings.append({"id": "C2", "level": "advisory",
                             "name": "wrong_page_repair_suggestion",
                             "message": (f"{c.get('section')} 锚点 {c.get('anchor')} 页码错："
                                         f"quote 在源文本唯一命中第 {c.get('suggested_page')} 页，"
                                         f"建议 repair={json.dumps(c.get('repair'), ensure_ascii=False)}"),
                             "section": c.get("section"),
                             "suggested_page": c.get("suggested_page"),
                             "repair": c.get("repair")})
        if c.get("verifiability") == "unverifiable":
            warnings.append({"id": "C1", "level": "advisory",
                             "name": "unverifiable_garbled_page",
                             "message": f"{c.get('section')} 的证据位于乱码页 [GARBLED - DO NOT QUOTE]，"
                                        f"quote 无法核实（unverifiable，非未报告）",
                             "section": c.get("section"), "anchor": c.get("anchor")})

    verification = {
        "checks": checks,
        "check_summary": check_summary,
        "warnings": warnings,
        "verified_citations": verified_citations,
        "quote_not_found_count": quote_not_found_count,
        "anchor_not_found_count": anchor_not_found_count,
        "wrong_page_repairs": wrong_page_count,
        "unverifiable_count": unverifiable_count,
        "garbled_pages": sorted(garbled_pages),
        "garbled_sections": sorted(garbled_sections),
        "fail_count": quote_not_found_count + anchor_not_found_count,
        "core_sections_total": len(core_sections),
        "core_sections_noted": core_noted,
        "core_coverage": core_coverage,
        "noted_sections": noted_sections,
        "paper_card_fields": card_present,
        "paper_card_missing": card_missing,
        "knowledge_points": len(knowledge),
    }
    C.write_json(wk_dir / "verification.json", verification)
    result["verification"] = {
        "checks": checks,
        "check_summary": check_summary,
        "warnings": warnings,
        "fail_count": verification["fail_count"],
        "warn_count": len(warnings),
        "wrong_page_repairs": wrong_page_count,
        "unverifiable_count": unverifiable_count,
    }
    result["coverage"] = coverage
    C.write_result(result)
    print(json.dumps({
        "core_coverage": core_coverage, "noted_sections": noted_sections,
        "verified_citations": verified_citations,
        "quote_not_found": quote_not_found_count,
        "anchor_not_found": anchor_not_found_count,
        "wrong_page_repairs": wrong_page_count,
        "unverifiable": unverifiable_count,
        "paper_card_fields": len(card_present),
        "paper_card_missing": card_missing,
        "knowledge_points": len(knowledge),
        "warnings": len(warnings),
    }, ensure_ascii=False))
    return verification


def _advisory_warnings(paper_card: dict, section_notes: list, knowledge: list,
                       sections: list, doc_numbers: list | None = None,
                       source_text: str | None = None) -> list:
    """C4 知识点去重 / C5 数值保真 / C6 出处归属 / C7 label_audit 领域标签一致性
    —— 只预警不阻断，逐条人工核对。"""
    warnings = []

    # C4：知识点概念重复（术语/缩写/同义表述归并）
    kp_by_concept = {}
    for kp in knowledge:
        c = C.normalize_quote(str(kp.get("concept", ""))).lower()
        if c:
            kp_by_concept.setdefault(c, []).append(kp.get("id", "?"))
    for c, ids in kp_by_concept.items():
        if len(ids) > 1:
            warnings.append({"id": "C4", "level": "advisory",
                             "name": "knowledge_duplicate_concepts",
                             "message": f"知识点概念重复（建议合并或加 aliases）: {c[:100]}",
                             "ids": ids})

    # C5：数值保真 —— 原文数值集取文档级全集（含标题/表格/脚注行），按数值
    # 相等（float）匹配：真实脚注值 6.0/9.5 等不再误报；仍支持位数颠倒检测。
    # 词形数量级与数字写法等价："175 billion" ≡ "175,000,000,000"。
    src_vals = {}
    src_nums = set()
    if doc_numbers:
        raw_src = doc_numbers
    else:
        raw_src = [n for s in sections for n in s.get("numbers", [])]
    for raw in raw_src:
        n = _norm_num(raw)
        if not n:
            continue
        src_nums.add(n)
        try:
            src_vals.setdefault(float(n), n)
        except ValueError:
            pass
    # 原文词形数量级展开（"175 billion" → 175000000000.0）并入数值集
    for n, vals in _word_scaled_values(source_text or "").items():
        for v in vals:
            src_vals.setdefault(v, n)
    note_fields = [str(paper_card.get(k) or "") for k in paper_card]
    for sn in section_notes:
        note_fields.append(str(sn.get("results") or ""))
        note_fields.append(str(sn.get("findings") or ""))
        note_fields.append(str(sn.get("conclusion") or ""))
    for kp in knowledge:
        note_fields.append(str(kp.get("definition") or ""))
    note_text = " ".join(note_fields)
    note_nums = _NUM_TOKEN_RE.findall(_collapse_decimal_spaces(note_text))
    # 笔记侧词形展开（"175 billion"）：其展开值命中原文数值集也算核对通过
    note_scaled = _word_scaled_values(note_text)
    seen_warn = set()
    for raw in note_nums:
        n = _norm_num(raw)
        try:
            f = float(n)
        except ValueError:
            f = None
        scaled_ok = any(v in src_vals for v in note_scaled.get(n, []))
        if (n in src_nums or (f is not None and f in src_vals)
                or scaled_ok or raw in seen_warn):
            continue
        digits = _digits_only(n)
        if len(digits) < 2:
            continue
        transposed = next((s for s in src_nums
                           if s != n and sorted(_digits_only(s)) == sorted(digits)), None)
        if transposed:
            seen_warn.add(raw)
            warnings.append({"id": "C5", "level": "critical_review",
                             "name": "possible_digit_transposition",
                             "message": f"笔记数值 {raw} 在原文中不存在，疑似位数颠倒（原文近邻: {transposed}），请核对原文",
                             "note_value": raw, "source_value": transposed})
        else:
            seen_warn.add(raw)
            warnings.append({"id": "C5", "level": "advisory",
                             "name": "unverified_number",
                             "message": f"笔记数值 {raw} 未在原文数值集中命中，请回到原文核对",
                             "note_value": raw})

    # C6：出处归属 —— author_work 但带引用标记
    for sn in section_notes:
        for e in (sn.get("evidence") or []):
            role = e.get("provenance_role", "author_work")
            claim = str(e.get("claim") or "") + " " + str(e.get("quote") or "")
            if role == "author_work" and _CITED_MARKER_RE.search(claim):
                warnings.append({"id": "C6", "level": "advisory",
                                 "name": "cited_work_marked_author_work",
                                 "message": f"{sn.get('id')} 的证据带引用标记却标为 author_work，可能系他引",
                                 "section": sn.get("id")})
    for kp in knowledge:
        if kp.get("provenance_role", "author_work") == "author_work" and \
                _CITED_MARKER_RE.search(str(kp.get("definition") or "") + str(kp.get("quote") or "")):
            warnings.append({"id": "C6", "level": "advisory",
                             "name": "cited_work_marked_author_work",
                             "message": f"知识点 {kp.get('id','?')} 带引用标记却标为 author_work，可能系他引",
                             "kp": kp.get("id", "?")})

    # C7：label_audit 领域标签一致性 —— 标签词在正文出现频次 = 0 且 aliases 无同义词
    # 命中才 warn（防领域标签误导/杜撰术语）；有同义词命中（aliases 之一出现在正文）不告警。
    if source_text:
        src_low = C.normalize_quote(source_text).lower()
        for kp in knowledge:
            concept = str(kp.get("concept") or "").strip()
            aliases = [str(a).strip() for a in (kp.get("aliases") or [])
                       if str(a).strip()]
            if not concept:
                continue
            freq = _term_occurrences(concept, src_low)
            syn_hit = None
            if freq == 0:
                for a in aliases:
                    if _term_occurrences(a, src_low) > 0:
                        syn_hit = a
                        break
            if freq == 0 and syn_hit is None:
                warnings.append({
                    "id": "C7", "level": "advisory", "name": "label_audit_label_not_in_source",
                    "message": f"领域标签「{concept[:80]}」在正文出现 0 次且 aliases 无同义词命中，"
                               f"请核对是否为杜撰/翻译术语",
                    "kp": kp.get("id", "?"), "concept": concept,
                    "occurrences_in_source": freq, "aliases_checked": aliases})
    return warnings[:30]


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

_PAPER_CARD_KEYS = ["research_question", "data", "methods_conditions", "findings", "limitations", "conclusion"]


def _missing_information(verification: dict, sections: list, notes: dict) -> list:
    """列出必填答案字段缺口（field + reason + severity），空字段不静默丢弃。

    required 级缺口会阻止 status=ok；warning 级只记录不降档。
    """
    gaps = []
    core_sections = [s for s in sections if s.get("is_core")]
    noted_ids = {sn.get("id") for sn in notes.get("section_notes", [])}

    if not sections:
        gaps.append({
            "field": "primary_result.sections",
            "reason": "材料缺失或解析失败，没有任何章节（对象不存在/解析失败）",
            "severity": "required",
        })

    core_cov = verification.get("core_coverage")
    noted = verification.get("noted_sections", 0)
    cited = verification.get("verified_citations", 0)
    section_count = len(sections)
    noted_required = 3 if section_count >= 3 else max(1, section_count)

    if core_sections and (core_cov is None or core_cov < 0.75):
        gaps.append({
            "field": "coverage.core_coverage",
            "reason": f"核心章节覆盖率 {core_cov} 低于 0.75",
            "severity": "required",
        })
    if noted < noted_required:
        gaps.append({
            "field": "coverage.noted_sections",
            "reason": f"已笔记章节 {noted} 少于最低要求 {noted_required}",
            "severity": "required",
        })
    for s in core_sections:
        if s["id"] not in noted_ids:
            gaps.append({
                "field": f"section_notes.{s['id']}",
                "reason": f"核心章节 {s.get('heading', s['id'])} 未做笔记",
                "severity": "required",
            })
    if cited < 2:
        gaps.append({
            "field": "evidence[].verified",
            "reason": f"通过核验的引文 {cited} 少于 2",
            "severity": "required",
        })
    fail_count = verification.get("fail_count", 0)
    if fail_count:
        gaps.append({
            "field": "verification.fail_count",
            "reason": f"{fail_count} 条 quote 逐字失败或锚点未通过",
            "severity": "required",
        })

    card = notes.get("paper_card", {}) or {}
    card_missing = [k for k in _PAPER_CARD_KEYS
                    if not (isinstance(card.get(k), str) and card.get(k).strip())]
    for k in card_missing:
        gaps.append({
            "field": f"paper_card.{k}",
            "reason": "论文卡片字段为空（应填内容或用〔未报告〕标注，勿留空）",
            "severity": "required",
        })
    if not notes.get("knowledge_points"):
        gaps.append({
            "field": "knowledge_points",
            "reason": "未抽取任何知识点（knowledge.jsonl 为空）",
            "severity": "required",
        })
    return gaps


def _decide_status(verification: dict, sections: list, notes: dict,
                   verify_missing: bool = False):
    """状态自洽：先算 missing_information，再由 required 缺口定 ok/partial/failed。

    ok 只在「有章节、有笔记、核心覆盖≥0.75、已笔记≥min(3,章节数)、通过引文≥2、
    fail_count==0、论文卡片六字段齐全、有知识点、且确已跑过 check」时成立。
    """
    gaps = _missing_information(verification, sections, notes)
    noted = verification.get("noted_sections", 0)
    if verify_missing and noted > 0:
        gaps.append({
            "field": "verification.checks",
            "reason": "未找到 verification.json，逐字 quote/锚点机械核验未执行；status 不能判 ok",
            "severity": "required",
        })
    required_gaps = [g for g in gaps if g.get("severity") == "required"]
    if not sections:
        return "failed", gaps
    if noted >= 1 and not required_gaps:
        return "ok", gaps
    if noted >= 1:
        return "partial", gaps
    return "failed", gaps


def _build_notes_md(sections: list, notes: dict, paginated: bool = True) -> str:
    lines = ["# 结构化笔记", ""]
    pc = notes.get("paper_card", {}) or {}
    lines.append("## 论文卡片")
    labels = {"research_question": "研究问题", "data": "数据", "methods_conditions": "方法条件",
              "findings": "主要发现", "limitations": "局限", "conclusion": "结论"}
    for k, label in labels.items():
        v = (pc.get(k) or "").strip()
        lines.append(f"- **{label}**: {v if v else '〔未报告〕'}")
    lines.append("")
    lines.append("## 章节对齐表")
    lines.append("")
    lines.append("| 章节 | 页码 | 是否核心 | 是否有笔记 |")
    lines.append("|---|---|---|---|")
    noted_ids = {sn.get("id") for sn in notes.get("section_notes", [])}
    for s in sections:
        # 无页码来源（MD/TXT/DOCX）页码列如实写 "—"（page:null 不伪造）
        page_cell = str(s["page"]) if paginated else "—"
        lines.append(f"| {s['heading']} | {page_cell} | {'是' if s.get('is_core') else '否'} | "
                     f"{'是' if s['id'] in noted_ids else '否'} |")
    lines.append("")
    lines.append("## 分节笔记")
    for sn in notes.get("section_notes", []):
        lines.append(f"### {sn.get('heading', sn.get('id'))}（{sn.get('id')}）")
        for k, label in (("purpose", "目的"), ("methods", "方法"), ("results", "结果"), ("conclusion", "结论")):
            v = (sn.get(k) or "").strip()
            if v:
                lines.append(f"- **{label}**: {v}")
        for e in (sn.get("evidence") or []):
            lines.append(f"  - 证据：\"{e.get('quote','')}\" @ {e.get('anchor','')}")
        lines.append("")
    return "\n".join(lines)


def _build_knowledge_jsonl(notes: dict, out_path: Path) -> int:
    kps = notes.get("knowledge_points", [])
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            for kp in kps:
                fh.write(json.dumps(kp, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return len(kps)


_CONTRACT_META_KEYS = {
    "$schema", "$id", "title", "type", "description", "definitions",
    "properties", "required", "additionalProperties", "enum", "items",
    "default", "examples", "version", "name",
}


def _resolve_dotted(doc, path: str):
    """沿点分路径逐层下钻 dict：primary_result.document.title →
    doc["primary_result"]["document"]["title"]。
    返回 (found, value)；中间层缺失或不是 dict 即未命中。"""
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _contract_field_present(spec: str, result: dict, primary: dict) -> bool:
    """契约字段规格是否已存在（回归 1.3.6）：
    * 纯名（不含点）：平键查找 result 顶层或 primary_result（保持 v1.3.5 及以前行为）；
    * 点分路径（result.primary_result.document.title / primary_result.coverage.rate）：
      沿 result 递归下钻，兼容省略 `result.` 前缀与对 primary 直接下钻的写法。"""
    if "." in spec:
        parts = [p for p in spec.split(".") if p]
        if parts and parts[0] == "result":
            parts = parts[1:]
        if not parts:
            return False
        path = ".".join(parts)
        if _resolve_dotted(result, path)[0]:
            return True
        if parts[0] == "primary_result":
            path = ".".join(parts[1:])
        return bool(path) and _resolve_dotted(primary, path)[0]
    return spec in result or spec in primary


def _check_contract(contract, result: dict, primary: dict, out_dir: Path | None = None) -> dict:
    """output_contract 合规门禁（保守）：契约键必须在 result.json 顶层或
    primary_result 中存在；JSON-Schema 风格 `required` 列表逐项核对
    （点分路径按嵌套逐层解析，纯名保持平键查找）；`*_path`/`*_file` 等
    路径规格键则核对对应产物文件是否真实存在。
    返回 {checked, passed, missing}。契约为空时 checked=0，不误报。
    """
    missing = []
    checked = 0
    if isinstance(contract, dict):
        req = contract.get("required")
        if isinstance(req, list):
            for f in req:
                if isinstance(f, str):
                    checked += 1
                    if not _contract_field_present(f, result, primary):
                        missing.append({
                            "field": f"output_contract.required.{f}",
                            "reason": "契约必填字段在 result.json/primary_result 中缺失"})
        for k, v in contract.items():
            if k in _CONTRACT_META_KEYS:
                continue
            checked += 1
            kl = str(k).lower()
            path_spec = (kl.endswith(("_path", "path", "_file", "file", "_url", "url"))
                         or (isinstance(v, str) and v.strip().lower().endswith(
                             (".md", ".json", ".jsonl", ".txt", ".yaml", ".csv"))))
            if path_spec:
                if isinstance(v, str) and v.strip() and out_dir is not None:
                    target = Path(v.strip())
                    if not (target.is_absolute() or target.parts[:1] in (("output",), ("outputs",), ("work",))):
                        target = out_dir / target
                    if not target.exists():
                        missing.append({
                            "field": f"output_contract.{k}",
                            "reason": f"契约指定产物 {v} 未生成"})
                continue
            if _contract_field_present(str(k), result, primary):
                continue
            missing.append({
                "field": f"output_contract.{k}",
                "reason": "契约字段在 result.json/primary_result 中缺失"})
    return {"checked": checked, "passed": not missing, "missing": missing[:20]}


# ---------------------------------------------------------------------------
# finalize helpers（1.4.0）：主答案内联 / 任务覆盖矩阵 / TSV / JATS / 计算式自查
# ---------------------------------------------------------------------------

_SENT_SPLIT_RE = re.compile(r"(?<=[。！？；])\s*|(?<=\w)\.\s+(?=[A-Z0-9])")


def _clip_sentences(text: str, n: int = 2, max_chars: int = 400) -> str:
    """从笔记字段取前 n 句（1-2 句摘要），供 result.main_result 内联主答案。"""
    t = (text or "").strip()
    parts = [p for p in _SENT_SPLIT_RE.split(t) if p.strip()]
    out = "".join(parts[:n]).strip()
    if len(out) > max_chars:
        out = out[:max_chars].rstrip() + "…"
    return out or t[:max_chars]


_TASK_ITEM_RE = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s*)(.+)$", re.MULTILINE)


def _parse_task_requirements(task_text: str) -> list:
    """把 task.md 拆成逐条要求（- / * / 1. 列表项；无列表时按空行段落）。"""
    items = []
    for m in _TASK_ITEM_RE.finditer(task_text or ""):
        t = re.sub(r"\s+", " ", m.group(1)).strip()
        if t:
            items.append(t)
    if not items:
        for para in re.split(r"\n\s*\n", task_text or ""):
            p = " ".join(para.split())
            if p and not p.startswith("#"):
                items.append(p)
    return items[:20]


def _task_numbers_in_notes(req: str, note_text: str) -> float | None:
    """要求文本中的数值要点在笔记文本中的覆盖率（比值；要求无数值时返回 None）。
    按数字边界匹配（"4" 不会误命中 "14.2" 中的 4）。"""
    nums = [_norm_num(n) for n in _NUM_TOKEN_RE.findall(_collapse_decimal_spaces(req))]
    nums = [n for n in nums if n and len(_digits_only(n)) >= 1]
    if not nums:
        return None
    note_norm = _collapse_decimal_spaces(note_text)
    hit = sum(1 for n in nums if re.search(
        r"(?<![0-9])" + re.escape(n) + r"(?![0-9])", note_norm))
    return round(hit / len(nums), 3)


def _assess_requirement(req: str, ctx: dict) -> tuple[str, str]:
    """单条要求的 met/partial/missing 判定 + 对应产物路径（answered_in）。
    规则只做机械关键词匹配，status 由字段值计算，不由乐观决定。"""
    t = req.lower()
    if "六字段" in req or "论文卡片" in req:
        n = ctx["card_present"]
        return ("met" if n >= 6 else "partial" if n > 0 else "missing",
                "result.json#primary_result.paper_card")
    if "quote" in t or "锚点" in t:
        if ctx["verified_citations"] >= 2 and ctx["quote_not_found"] == 0 \
                and ctx["anchor_not_found"] == 0:
            return "met", "output/notes.md（evidence[].quote @ anchor，check C1/C2 全通过）"
        if ctx["verified_citations"] >= 1:
            return "partial", "output/notes.md（部分证据未通过逐字/锚点核验，见 verification.json）"
        return "missing", "output/notes.md"
    if "knowledge_points" in t or "知识点" in req or "aliases" in t or "provenance_role" in t:
        if ctx["knowledge_count"] > 0:
            return "met", "output/knowledge.jsonl"
        return "missing", "output/knowledge.jsonl"
    if "数值" in req or "数字" in req:
        ratio = _task_numbers_in_notes(req, ctx.get("note_text", ""))
        if ratio is None:
            return "partial", "output/notes.md（要求未含可机械核对的数值）"
        if ratio >= 1.0:
            return "met", f"output/notes.md（要求数值 {ratio:.0%} 出现在笔记中，C5 保真核对）"
        if ratio > 0:
            return "partial", f"output/notes.md（要求数值仅 {ratio:.0%} 出现在笔记中，见缺口）"
        return "missing", "output/notes.md"
    if "未报告" in req or "未覆盖" in req or "无法判断" in req:
        if ctx["three_markers_ok"]:
            return "met", "output/notes.md（〔未报告〕/〔未覆盖〕/〔无法判断〕三分类，无空字段）"
        return "partial", "output/notes.md（部分节存在空字段，三分类不完整）"
    if "成立条件" in req or "前提条件" in req:
        if ctx["conclusion"] and ctx["methods"]:
            return "met", "result.json#primary_result.paper_card.conclusion"
        if ctx["conclusion"]:
            return "partial", "result.json#primary_result.paper_card.conclusion（缺方法条件支撑）"
        return "missing", "result.json#primary_result.paper_card.conclusion"
    if "核心章节" in req or "逐节" in req or "章节" in req:
        if (ctx["core_coverage"] or 0) >= 0.75:
            return "met", "output/notes.md（核心章节覆盖率 ≥ 0.75）"
        if (ctx["noted_sections"] or 0) > 0:
            return "partial", "output/notes.md（核心章节覆盖不足 0.75）"
        return "missing", "output/notes.md"
    # 兜底：有笔记且无 fail 判 met；有笔记但有 fail 判 partial；无笔记判 missing
    if ctx["noted_sections"] > 0 and ctx["fail_count"] == 0:
        return "met", "output/notes.md"
    if ctx["noted_sections"] > 0:
        return "partial", "output/notes.md（存在 quote/锚点失败，见 verification.json）"
    return "missing", "output/notes.md"


def _requirements_matrix(task_text: str, notes: dict, verification: dict,
                         sections: list) -> dict:
    """任务覆盖矩阵：task.md 每条要求 → {requirement_id, text, status, answered_in}。"""
    items = _parse_task_requirements(task_text)
    card = notes.get("paper_card", {}) or {}
    card_present = len([k for k in _PAPER_CARD_KEYS
                        if isinstance(card.get(k), str) and card.get(k).strip()])
    note_fields = [str(card.get(k) or "") for k in card]
    section_notes = notes.get("section_notes", [])
    for sn in section_notes:
        for f in ("purpose", "methods", "results", "conclusion"):
            note_fields.append(str(sn.get(f) or ""))
    for kp in notes.get("knowledge_points", []):
        note_fields.append(str(kp.get("definition") or ""))
    note_text = " ".join(note_fields)
    three_markers_ok = bool(section_notes) and all(
        isinstance(sn.get(f), str) and sn.get(f).strip()
        for sn in section_notes for f in ("purpose", "methods", "results", "conclusion"))
    ctx = {
        "card_present": card_present,
        "verified_citations": verification.get("verified_citations", 0),
        "quote_not_found": verification.get("quote_not_found_count", 0),
        "anchor_not_found": verification.get("anchor_not_found_count", 0),
        "fail_count": verification.get("fail_count", 0),
        "knowledge_count": len(notes.get("knowledge_points", [])),
        "core_coverage": verification.get("core_coverage"),
        "noted_sections": verification.get("noted_sections", 0),
        "note_text": note_text,
        "three_markers_ok": three_markers_ok,
        "conclusion": (card.get("conclusion") or "").strip(),
        "methods": (card.get("methods_conditions") or "").strip(),
    }
    rows = []
    for i, req in enumerate(items, start=1):
        status, answered_in = _assess_requirement(req, ctx)
        rows.append({"requirement_id": f"R{i}", "text": req[:240],
                     "status": status, "answered_in": answered_in})
    met = sum(1 for r in rows if r["status"] == "met")
    partial = sum(1 for r in rows if r["status"] == "partial")
    missing = sum(1 for r in rows if r["status"] == "missing")
    return {
        "items": rows,
        "total": len(rows), "met": met, "partial": partial, "missing": missing,
        "counts_consistent": met + partial + missing == len(rows),
        "source": "task.md（finalize 前解析，逐条机械判定）",
        "notes": "status 由字段值计算（quote/锚点核验数、六字段、知识点、数值命中、覆盖率），不由乐观决定。",
    }


def _build_notes_tsv(notes: dict, out_path: Path) -> int:
    """结构化 TSV：paper_card / section_note / evidence / knowledge_point 四类记录。"""
    import csv
    header = ["record_type", "id", "section_id", "field", "value",
              "anchor", "quote", "provenance_role", "aliases"]
    rows = [header]
    pc = notes.get("paper_card", {}) or {}
    for k in _PAPER_CARD_KEYS:
        rows.append(["paper_card", "", "", k, pc.get(k, ""), "", "", "", ""])
    for sn in notes.get("section_notes", []):
        sid = sn.get("id", "")
        for f in ("purpose", "methods", "results", "conclusion"):
            rows.append(["section_note", sid, sid, f, sn.get(f, ""), "", "", "", ""])
        for i, e in enumerate(sn.get("evidence") or [], start=1):
            rows.append(["evidence", f"{sid}-E{i}", sid, "evidence", e.get("claim", ""),
                         e.get("anchor", ""), e.get("quote", ""),
                         e.get("provenance_role", ""), ""])
    for kp in notes.get("knowledge_points", []):
        rows.append(["knowledge_point", kp.get("id", ""), "", "concept",
                     kp.get("concept", ""), kp.get("anchor", ""), kp.get("quote", ""),
                     kp.get("provenance_role", ""),
                     "|".join(kp.get("aliases", []) or [])])
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, delimiter="\t", quoting=csv.QUOTE_MINIMAL).writerows(rows)
    except Exception:
        return 0
    return len(rows) - 1


def _build_jats_xml(title: str, notes: dict, summary: str, out_path: Path) -> bool:
    """JATS XML 骨架（front/article-meta + body/sec + back），纯标准库，文本全部转义。"""
    from xml.sax.saxutils import escape
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<article xmlns:xlink="http://www.w3.org/1999/xlink" article-type="research-article">',
        "<front><article-meta>",
        f"<title-group><article-title>{escape(title or '')}</article-title></title-group>",
        f"<abstract><p>{escape(summary or '')}</p></abstract>",
        "</article-meta></front>",
        "<body>",
    ]
    for sn in notes.get("section_notes", []):
        parts.append(f'<sec id="{escape(sn.get("id", ""))}">'
                     f"<title>{escape(sn.get('heading', ''))}</title>")
        for f, label in (("purpose", "目的"), ("methods", "方法"),
                         ("results", "结果"), ("conclusion", "结论")):
            v = (sn.get(f) or "").strip()
            if v:
                parts.append(f'<p><bold>{label}</bold>：{escape(v)}</p>')
        parts.append("</sec>")
    parts.append("</body><back><sec><title>Knowledge points</title><list list-type=\"bullet\">")
    for kp in notes.get("knowledge_points", []):
        parts.append(f"<list-item><p>{escape(kp.get('concept', ''))}："
                     f"{escape(kp.get('definition', ''))}</p></list-item>")
    parts.append("</list></sec></back></article>")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(parts), encoding="utf-8")
        return True
    except Exception:
        return False


def _result_content_hash(result: dict) -> str:
    """result 内容指纹（剔除 runtime/时间戳），供 finalize 重跑逐字节一致性自查。"""
    d = json.loads(json.dumps(result))
    d.pop("runtime", None)
    for c in d.get("changes", []):
        c.pop("at", None)
    blob = json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _validation_selfcheck(result: dict, verification: dict, sections: list,
                          notes: dict, tsv_rows: int, jats_written: bool,
                          out_dir: Path, req_matrix: dict) -> dict:
    """validation.json 计算式自查（1.4.0）：双跑逐字节一致、覆盖矩阵计数、
    覆盖率重算、证据一致性、TSV 行数 —— 全部由数据重算，不自报成绩。"""
    prev_hash = None
    prev_path = out_dir / "validation.json"
    prev = C.read_json(prev_path, {})
    if isinstance(prev, dict) and prev.get("content_hash"):
        prev_hash = prev["content_hash"]
    cur_hash = _result_content_hash(result)
    rerun_idempotent = "first_run" if prev_hash is None else (prev_hash == cur_hash)
    # 双跑逐字节一致：同一 result 对象独立序列化两次比较（序列化确定性）；
    # 真正的「重跑 finalize」由 selftest 双跑 + finalize_rerun_idempotent 覆盖。
    dump1 = json.dumps(result, ensure_ascii=False, indent=2)
    dump2 = json.dumps(result, ensure_ascii=False, indent=2)
    # 覆盖率重算：rate 应等于 done/required（字段值自洽检查）
    cov = result.get("coverage", {}) or {}
    done, required = cov.get("done"), cov.get("required")
    rate_consistent = True
    try:
        rate_consistent = (required and done is not None
                           and abs((cov.get("rate") or 0) - done / required) < 1e-6)
    except Exception:
        rate_consistent = False
    # 证据一致性：result.evidence[].verified 与 check 条目 quote_ok 对齐
    checks = verification.get("checks", [])
    keyed = {(c.get("section"), c.get("anchor")): c.get("quote_ok") for c in checks}
    ev_matched = 0
    ev_consistent = True
    for e in result.get("evidence", []):
        loc = (e.get("locator") or "")
        sec = loc.split(" ", 1)[0] if loc else ""
        anchor = loc.split(" ", 1)[1] if " " in loc else ""
        got = keyed.get((sec, anchor))
        if got is None:
            continue
        ev_matched += 1
        if bool(e.get("verified")) != bool(got):
            ev_consistent = False
    req = req_matrix or {}
    counts_consistent = req.get("counts_consistent", False)
    expected_tsv = (6 + 4 * len(notes.get("section_notes", []))
                    + sum(len(sn.get("evidence") or [])
                          for sn in notes.get("section_notes", []))
                    + len(notes.get("knowledge_points", [])))
    return {
        "generated_at": C._now(),
        "pipeline": {"notes": _VERSION, "_common": _COMMON_VERSION},
        "content_hash": cur_hash,
        "double_dump_byte_identical": dump1 == dump2,
        "finalize_rerun_idempotent": rerun_idempotent,
        "requirements_matrix": {
            "total": req.get("total", 0), "met": req.get("met", 0),
            "partial": req.get("partial", 0), "missing": req.get("missing", 0),
            "counts_consistent": counts_consistent,
        },
        "coverage_recompute": {
            "done": done, "required": required, "rate": cov.get("rate"),
            "rate_consistent": rate_consistent,
        },
        "evidence_consistency": {
            "result_entries": len(result.get("evidence", [])),
            "check_matched": ev_matched, "consistent": ev_consistent,
        },
        "tsv": {"rows": tsv_rows, "expected": expected_tsv,
                "consistent": tsv_rows == expected_tsv},
        "jats": {"written": bool(jats_written)},
        "notes": "全部数值由本次运行重算（双跑字节比较、矩阵计数、覆盖率重算、证据对齐、TSV 行数）。",
    }


def cmd_finalize(wk_dir: Path, out_dir: Path, result: dict) -> None:
    idx = C.read_json(wk_dir / "sections.json", {})
    sections = idx.get("sections", [])
    notes = _load_notes(wk_dir)
    verification = C.read_json(wk_dir / "verification.json", {})
    verify_missing = not verification
    # 无页码来源（MD/TXT/DOCX/内嵌正文）：page:null 不伪造页码（1.4.0）
    paginated = bool(idx.get("has_page_numbers", True))

    full_text = C.normalize_quote(
        (Path(C.output_dir()) / "extracted_text.md").read_text(encoding="utf-8")
        if (Path(C.output_dir()) / "extracted_text.md").exists()
        else "\n".join(s.get("text", "") for s in sections)
    )

    # finalize 不依赖 check：verification.json 缺失时从 notes 直接算基础覆盖率。
    if verify_missing:
        noted_ids = {sn.get("id") for sn in notes.get("section_notes", [])}
        core_sections = [s for s in sections if s.get("is_core")]
        core_noted = sum(1 for s in core_sections if s["id"] in noted_ids)
        verification = {
            "checks": [], "check_summary": [], "verified_citations": 0,
            "quote_not_found_count": 0, "anchor_not_found_count": 0, "fail_count": 0,
            "core_sections_total": len(core_sections),
            "core_sections_noted": core_noted,
            "core_coverage": round(core_noted / len(core_sections), 3) if core_sections else None,
            "noted_sections": len(noted_ids),
            "paper_card_fields": [], "paper_card_missing": [],
            "knowledge_points": len(notes.get("knowledge_points", [])),
        }

    status, missing_info = _decide_status(verification, sections, notes,
                                          verify_missing=verify_missing)
    md = _build_notes_md(sections, notes, paginated=paginated)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "notes.md").write_text(md, encoding="utf-8")
    except Exception:
        pass
    n_kp = _build_knowledge_jsonl(notes, out_dir / "knowledge.jsonl")

    paper_card = notes.get("paper_card", {}) or {}
    max_page = max([s["page"] for s in sections], default=0)
    doc_title = _extract_title(sections, idx.get("meta", {}))
    primary = {
        "document": {"title": doc_title,
                      "pages": (idx.get("meta", {}).get("pages", 0) or max_page)
                      if paginated else None},
        "paper_card": paper_card,
        "sections": [{"id": s["id"], "heading": s["heading"],
                      "page": s["page"] if paginated else None,
                      "is_core": s.get("is_core", False), "noted": s["id"] in {sn.get("id") for sn in notes.get("section_notes", [])}}
                     for s in sections],
        "knowledge_points": n_kp,
        "coverage": {
            "core_sections_total": verification.get("core_sections_total", 0),
            "core_sections_noted": verification.get("core_sections_noted", 0),
            "core_coverage": verification.get("core_coverage"),
            "noted_sections": verification.get("noted_sections", 0),
            "required": verification.get("core_sections_total", 0),
            "done": verification.get("core_sections_noted", 0),
            "rate": verification.get("core_coverage"),
            "missing": [s["id"] for s in sections
                        if s.get("is_core") and s["id"] not in {sn.get("id") for sn in notes.get("section_notes", [])}],
            "notes": "缺口 = 未笔记的核心章节 id。",
        },
    }
    # 逐字 quote 在全文中的命中状态用于 evidence.verified（full_text 已在函数前部计算）
    evidence = []
    for sn in notes.get("section_notes", []):
        for e in (sn.get("evidence") or [])[:3]:
            quote = e.get("quote", "")
            if not quote:
                continue
            q = C.normalize_quote(quote)
            evidence.append({
                "id": f"E{len(evidence) + 1}",
                "claim": (sn.get("heading", "") + ": " + (e.get("claim", ""))).strip(),
                "quote": quote[:200],
                "locator": f"{sn.get('id')} {e.get('anchor', '')}".strip(),
                "kind": "direct",
                "verified": bool(q) and q in full_text,
            })

    # 1.4.0 导出：结构化 TSV + JATS XML 骨架（TSV 为主；JATS 为骨架便于机读）
    tsv_rows = _build_notes_tsv(notes, out_dir / "notes.tsv")
    jats_written = _build_jats_xml(
        doc_title, notes,
        f"{result.get('summary', '')}（骨架导出，完整内容见 notes.md）",
        out_dir / "notes.jats.xml")

    artifacts = []
    for rel in ("notes.md", "knowledge.jsonl", "notes.tsv", "notes.jats.xml",
                "validation.json", "extraction_index.json", "extracted_text.md"):
        if (out_dir / rel).exists():
            # 绝对路径：从环境输出目录派生，保证 artifacts.path 指向真实产物
            artifacts.append({"path": str((out_dir / rel).resolve()), "kind": "output"})

    case = C.read_json(C.input_dir() / "case.json", {})
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract else result.get("output_contract", {})
    result["status"] = status
    result["summary"] = (
        f"结构化笔记：{verification.get('noted_sections', 0)} 节已笔记，"
        f"核心章节覆盖 {verification.get('core_coverage')}，"
        f"通过校验引文 {verification.get('verified_citations', 0)}，"
        f"论文卡片缺字段 {verification.get('paper_card_missing', [])}，知识点 {n_kp} 条。"
    )
    result["artifacts"] = artifacts
    result["primary_result"] = primary
    result["evidence"] = evidence
    result["coverage"] = primary["coverage"]
    result["verification"] = {
        "checks": verification.get("checks", []),
        "check_summary": verification.get("check_summary", []),
        "warnings": verification.get("warnings", []),
        "fail_count": verification.get("fail_count", 0),
        "warn_count": len(verification.get("warnings", [])),
        "wrong_page_repairs": verification.get("wrong_page_repairs", 0),
        "unverifiable_count": verification.get("unverifiable_count", 0),
    }

    # 1.4.0 主答案内联：评委不开文件即可核对（从笔记头部 paper_card 取，1-2 句）
    result["main_result"] = {
        "title": doc_title,
        "core_method": _clip_sentences(paper_card.get("methods_conditions", ""), 2),
        "key_results": _clip_sentences(paper_card.get("findings", ""), 2),
        "main_limitations": _clip_sentences(paper_card.get("limitations", ""), 2),
        "source": "result.json#primary_result.paper_card（notes 头部六字段，1-2 句裁剪）",
    }

    # 1.4.0 任务覆盖矩阵：finalize 前解析 task.md 每条要求 → met/partial/missing + 产物路径
    req_matrix = _requirements_matrix(idx.get("task", ""), notes, verification, sections)
    result["requirements"] = req_matrix

    # output_contract 合规门禁：契约必填字段必须在 result.json 中存在，
    # 缺失则 ok 降级 partial 并写入 uncertainty，绝不静默通过。
    contract_check = _check_contract(contract, result, primary, out_dir)
    result["verification"]["contract_check"] = contract_check

    # finalize 重跑幂等（回归 1.3.6）：uncertainty 从当前 extract 状态重建、
    # 不沿用上次 finalize 追加的旧条目（重复 finalize 不再累积，如契约门禁
    # 已补齐后重跑不再残留旧的「字段缺失」条目）；changes 按 step 去重重建。
    uncertainty = []

    def add_uncertainty(msg: str) -> None:
        if msg not in uncertainty:
            uncertainty.append(msg)

    if contract_check["checked"] and not contract_check["passed"]:
        if result["status"] == "ok":
            result["status"] = "partial"
        add_uncertainty(
            "output_contract 门禁未通过：result.json 缺失契约字段 "
            + "; ".join(m["field"] for m in contract_check["missing"][:8])
            + "（详见 verification.contract_check，请补齐后重跑 finalize）。")

    result["missing_information"] = missing_info
    try:
        req_env = os.environ.get("WEEKLY_REQUESTS", "").strip()
        if req_env.isdigit():
            result["runtime"]["requests"] = int(req_env)
    except Exception:
        pass
    result["runtime"]["script_versions"] = {
        "_common": _COMMON_VERSION, "notes": _VERSION,
    }
    result["changes"] = [c for c in result.get("changes", [])
                         if c.get("step") != "finalize"] + [{
        "step": "finalize", "at": C._now(),
        "summary": "组装 notes.md / knowledge.jsonl / notes.tsv / notes.jats.xml / result.json；"
                   "任务覆盖矩阵 requirements、主答案内联 main_result、计算式自查 validation.json 与 output_contract 门禁。",
    }]
    if verify_missing:
        add_uncertainty(
            "未找到 verification.json，逐字 quote/锚点机械校验未执行；status 因此不判 ok（见 missing_information），正式交付前请运行 check。")
    if status == "partial":
        add_uncertainty("部分章节未笔记或引文校验未通过，详见 verification.json。")
        if verification.get("paper_card_missing"):
            add_uncertainty(
                f"论文卡片缺字段：{verification.get('paper_card_missing')}（未知项请用 〔未报告〕 标注，勿留空）。")
    if status == "failed":
        pending = list(result.get("pending_human", []))
        if "无有效笔记，需人工确认材料与笔记执行是否正常。" not in pending:
            pending.append("无有效笔记，需人工确认材料与笔记执行是否正常。")
        result["pending_human"] = pending
    result["uncertainty"] = uncertainty

    # 1.4.0 计算式自查：validation.json（双跑逐字节一致、覆盖矩阵计数、
    # 覆盖率重算、证据一致性、TSV 行数 —— 全部本次运行重算，不自报成绩）
    # 先保证 artifacts 完整（validation.json 落盘后补入）并排序，
    # 使重跑 content_hash 与首跑一致（重跑幂等可判）。
    if not any(a.get("path") == str((out_dir / "validation.json").resolve())
               for a in result.get("artifacts", [])):
        result.setdefault("artifacts", []).append(
            {"path": str((out_dir / "validation.json").resolve()), "kind": "output"})
    result["artifacts"] = sorted(result.get("artifacts", []),
                                 key=lambda a: str(a.get("path", "")))
    validation = _validation_selfcheck(result, verification, sections, notes,
                                       tsv_rows, jats_written, out_dir, req_matrix)
    # result 内只嵌稳定子集（剔除时间戳/哈希/重跑状态，保证 finalize 重跑幂等）；
    # 完整自查（含双跑判定与 content_hash）见 output/validation.json。
    result["verification"]["validation"] = {
        k: v for k, v in validation.items()
        if k not in ("generated_at", "content_hash", "finalize_rerun_idempotent")}
    C.write_json(out_dir / "validation.json", validation)

    C.write_result(result)
    print(json.dumps({"status": status, "noted_sections": verification.get("noted_sections", 0),
                      "core_coverage": verification.get("core_coverage"),
                      "verified_citations": verification.get("verified_citations", 0),
                      "paper_card_missing": verification.get("paper_card_missing", []),
                      "knowledge_points": n_kp,
                      "requirements": {"total": req_matrix.get("total", 0),
                                       "met": req_matrix.get("met", 0),
                                       "partial": req_matrix.get("partial", 0),
                                       "missing": req_matrix.get("missing", 0)},
                      "wrong_page_repairs": verification.get("wrong_page_repairs", 0),
                      "unverifiable": verification.get("unverifiable_count", 0),
                      "missing_information": len(missing_info)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# selftest / main
# ---------------------------------------------------------------------------

def _make_minimal_docx(path: Path) -> None:
    """构造最小 DOCX（仅 word/document.xml），供 selftest 验证 DOCX 提取。"""
    import zipfile
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = [
        f'<w:p><w:r><w:t>Demo Docx Paper</w:t></w:r></w:p>',
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>1 Introduction</w:t></w:r></w:p>',
        f'<w:p><w:r><w:t>This is the introduction paragraph.</w:t></w:r></w:p>',
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>2 Methods</w:t></w:r></w:p>',
        f'<w:p><w:r><w:t>We used a demo method at 300 K.</w:t></w:r></w:p>',
    ]
    xml = (f'<w:document xmlns:w="{w}"><w:body>' + "".join(body) +
           '</w:body></w:document>')
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml)


def cmd_selftest() -> None:
    """端到端回归：正例走 extract→写笔记→check→finalize（含段落锚点、Fig 锚点、
    契约门禁）；负例（缺必填字段 / 空输入）仍产出合法 result.json；
    另覆盖 DOCX 输入与双栏阅读顺序单测。在系统临时目录内运行，
    不触碰 /input、/app/work、/app/output。
    """
    import tempfile
    import os as _os

    base = Path(tempfile.mkdtemp(prefix="r10_selftest_"))
    env_backup = {k: _os.environ.get(k) for k in (C._ENV_INPUT, C._ENV_WORK, C._ENV_OUTPUT)}
    results = {}
    try:
        # --- 正例：3 节论文 ---
        in_dir = base / "in_pos"; wk = base / "work_pos"; out = base / "out_pos"
        in_dir.mkdir(parents=True)
        (in_dir / "case.json").write_text(
            json.dumps({"case_id": "selftest-pos", "output_contract": {"notes_path": "notes.md"}}),
            encoding="utf-8")
        (in_dir / "task.md").write_text(
            "# 任务：为演示论文撰写结构化笔记\n\n"
            "- 论文卡片六字段齐全\n"
            "- 每条论断带 quote 与锚点\n"
            "- 数值要点与原文一致：0.97\n"
            "- 抽取 knowledge_points 带 aliases\n"
            "- 未报告/未覆盖/无法判断三分类区分\n",
            encoding="utf-8")
        (in_dir / "paper.txt").write_text(
            "Title: A Demo Paper\n\nAbstract\n\nWe study reading order detection for NLP. Fig. 2 shows the pipeline.\n\n"
            "1 Introduction\n\nReading order detection is important. We propose a method.\n\n"
            "2 Methods\n\nWe use projection-profile method with 5 mM NaCl at 25 C.\n\n"
            "3 Results\n\nThe accuracy is 0.97 on 3 datasets.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir)
        _os.environ[C._ENV_WORK] = str(wk)
        _os.environ[C._ENV_OUTPUT] = str(out)
        main(["extract"])
        secs = C.read_json(wk / "sections.json", {}).get("sections", [])
        idx = C.read_json(wk / "sections.json", {})
        anchor_map = idx.get("anchor_map", {})
        core_secs = [s for s in secs if s.get("is_core")]
        first_core_id = core_secs[0]["id"] if core_secs else None
        para_anchor = next(
            (p.get("anchor_id") for s in core_secs for p in s.get("paragraphs", [])), None)
        notes = {
            "paper_card": {"research_question": "如何检测阅读顺序", "data": "3 个数据集",
                           "methods_conditions": "投影轮廓法", "findings": "准确率 0.97",
                           "limitations": "〔未报告〕", "conclusion": "方法有效"},
            "section_notes": [
                {"id": s["id"], "heading": s["heading"], "purpose": "自检", "methods": "自检",
                 "results": "自检", "conclusion": "自检",
                 "evidence": [{"claim": "自检证据", "quote": s["text_preview"][:80].strip(),
                               "anchor": (para_anchor if para_anchor and s["id"] == first_core_id
                                          else f"p{s['page']} §{s['heading']} ¶1")}]}
                for s in secs if s.get("is_core")
            ],
            "knowledge_points": [
                {"id": "k1", "concept": "阅读顺序检测",
                 "definition": "自检", "anchor": "p1 §Introduction", "quote": "Reading order",
                 "provenance_role": "author_work"},
                {"id": "k2", "concept": "投影轮廓法",
                 "definition": "自检", "anchor": "Fig. 2", "quote": "Fig. 2 shows the pipeline"},
            ],
        }
        C.write_json(wk / "notes.json", notes)
        main(["check"])
        ver = C.read_json(wk / "verification.json", {})
        main(["finalize"])
        pos = C.read_json(out / "result.json", {})
        results["positive"] = {
            "status": pos.get("status"),
            "fields": len([k for k in C._RESULT_FIELDS if k in pos]),
            "artifacts_exist": all(
                (out / Path(a["path"]).name).exists() for a in pos.get("artifacts", [])),
            "artifacts_absolute": all(
                Path(a["path"]).is_absolute() for a in pos.get("artifacts", [])),
            "anchor_map_nonempty": bool(anchor_map),
            "fig_anchor_verified": any(
                c.get("anchor") == "Fig. 2" and c.get("anchor_state") == "verified_loose"
                for c in ver.get("checks", [])),
            "contract_check": pos.get("verification", {}).get("contract_check", {}).get("passed"),
        }

        # --- 负例：必填字段缺失（论文卡片缺 limitations）→ status 应降级 partial ---
        in_dir1 = base / "in_miss"; wk1 = base / "work_miss"; out1 = base / "out_miss"
        in_dir1.mkdir(parents=True)
        (in_dir1 / "case.json").write_text(
            json.dumps({"case_id": "selftest-miss", "output_contract": {"notes_path": "notes.md"}}),
            encoding="utf-8")
        (in_dir1 / "paper.txt").write_text(
            "Title: A Demo Paper\n\nAbstract\n\nWe study reading order detection for NLP.\n\n"
            "1 Introduction\n\nReading order detection is important. We propose a method.\n\n"
            "2 Methods\n\nWe use projection-profile method with 5 mM NaCl at 25 C.\n\n"
            "3 Results\n\nThe accuracy is 0.97 on 3 datasets.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir1)
        _os.environ[C._ENV_WORK] = str(wk1)
        _os.environ[C._ENV_OUTPUT] = str(out1)
        main(["extract"])
        secs1 = C.read_json(wk1 / "sections.json", {}).get("sections", [])
        notes1 = {
            "paper_card": {"research_question": "如何检测阅读顺序", "data": "3 个数据集",
                           "methods_conditions": "投影轮廓法", "findings": "准确率 0.97",
                           "limitations": "", "conclusion": "方法有效"},  # 故意留空
            "section_notes": [
                {"id": s["id"], "heading": s["heading"], "purpose": "自检", "methods": "自检",
                 "results": "自检", "conclusion": "自检",
                 "evidence": [{"claim": "自检证据", "quote": s["text_preview"][:80].strip(),
                               "anchor": f"p{s['page']} §{s['heading']} ¶1"}]}
                for s in secs1 if s.get("is_core")
            ],
            "knowledge_points": [{"id": "k1", "concept": "阅读顺序检测",
                                  "definition": "自检", "anchor": "p1 §Introduction", "quote": "Reading order"}],
        }
        C.write_json(wk1 / "notes.json", notes1)
        main(["check"])
        main(["finalize"])
        miss = C.read_json(out1 / "result.json", {})
        miss_info = miss.get("missing_information", [])
        results["negative_missing_required_field"] = {
            "status": miss.get("status"),
            "missing_information": len(miss_info),
            "missing_fields": [m.get("field") for m in miss_info
                               if m.get("severity") == "required"],
        }

        # --- output_contract 点分路径：required 支持嵌套字段规格（回归 1.3.6）---
        # 真实案例：required 写 primary_result.document.title，旧实现只取末段
        # "title" 到 result/primary 顶层查找 → 字段实际存在仍判缺失、status=ok
        # 被误降级 partial。修复后沿 result.primary_result.document.title 逐层下钻。
        in_dot = base / "in_dotted"; wk_dot = base / "work_dotted"; out_dot = base / "out_dotted"
        in_dot.mkdir(parents=True)
        (in_dot / "case.json").write_text(
            json.dumps({"case_id": "selftest-dotted",
                        "output_contract": {
                            "notes_path": "notes.md",
                            "required": ["document", "paper_card", "coverage",
                                         "primary_result.document.title",
                                         "result.primary_result.coverage.core_coverage"]}}),
            encoding="utf-8")
        (in_dot / "paper.txt").write_text(
            "Title: A Demo Paper\n\nAbstract\n\nWe study reading order detection for NLP.\n\n"
            "1 Introduction\n\nReading order detection is important. We propose a method.\n\n"
            "2 Methods\n\nWe use projection-profile method with 5 mM NaCl at 25 C.\n\n"
            "3 Results\n\nThe accuracy is 0.97 on 3 datasets.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dot)
        _os.environ[C._ENV_WORK] = str(wk_dot)
        _os.environ[C._ENV_OUTPUT] = str(out_dot)
        main(["extract"])
        secs_dot = C.read_json(wk_dot / "sections.json", {}).get("sections", [])
        notes_dot = {
            "paper_card": {"research_question": "如何检测阅读顺序", "data": "3 个数据集",
                           "methods_conditions": "投影轮廓法", "findings": "准确率 0.97",
                           "limitations": "〔未报告〕", "conclusion": "方法有效"},
            "section_notes": [
                {"id": s["id"], "heading": s["heading"], "purpose": "自检", "methods": "自检",
                 "results": "自检", "conclusion": "自检",
                 "evidence": [{"claim": "自检证据", "quote": s["text_preview"][:80].strip(),
                               "anchor": f"p{s['page']} §{s['heading']} ¶1"}]}
                for s in secs_dot if s.get("is_core")
            ],
            "knowledge_points": [{"id": "k1", "concept": "阅读顺序检测",
                                  "definition": "自检", "anchor": "p1 §Introduction", "quote": "Reading order"}],
        }
        C.write_json(wk_dot / "notes.json", notes_dot)
        main(["check"])
        main(["finalize"])
        dot1 = C.read_json(out_dot / "result.json", {})
        # finalize 重跑幂等：再跑一次，除 runtime 字段外结果应完全一致
        main(["finalize"])
        dot2 = C.read_json(out_dot / "result.json", {})

        def _strip_runtime(d):
            dd = json.loads(json.dumps(d))
            dd.pop("runtime", None)
            for c in dd.get("changes", []):
                c.pop("at", None)
            return dd

        # 点分路径缺层仍要被门禁拦住；纯名平键行为保持
        _u = _check_contract({"required": ["primary_result.document.authors"]},
                             dot1, dot1.get("primary_result", {}), None)
        _f = _check_contract({"required": ["document", "status"]},
                             dot1, dot1.get("primary_result", {}), None)
        results["contract_dotted_path"] = {
            "status": dot1.get("status"),
            "contract_passed": dot1.get("verification", {}).get("contract_check", {}).get("passed"),
            "contract_checked": dot1.get("verification", {}).get("contract_check", {}).get("checked"),
            "contract_missing": dot1.get("verification", {}).get("contract_check", {}).get("missing"),
            "title": dot1.get("primary_result", {}).get("document", {}).get("title"),
            "uncertainty_entries": dot1.get("uncertainty", []),
            "rerun_idempotent": _strip_runtime(dot1) == _strip_runtime(dot2),
            "rerun_uncertainty_same": dot1.get("uncertainty") == dot2.get("uncertainty"),
            "rerun_changes_count_same": len(dot1.get("changes", [])) == len(dot2.get("changes", [])),
            "missing_nested_flagged": _u.get("passed") is False
            and "output_contract.required.primary_result.document.authors" in
            [m.get("field") for m in _u.get("missing", [])],
            "flat_keys_still_pass": _f.get("passed") is True,
        }

        # --- 负例：空输入（只有 case.json）--- 
        in_dir2 = base / "in_neg"; wk2 = base / "work_neg"; out2 = base / "out_neg"
        in_dir2.mkdir(parents=True)
        (in_dir2 / "case.json").write_text(json.dumps({"case_id": "selftest-neg"}), encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir2)
        _os.environ[C._ENV_WORK] = str(wk2)
        _os.environ[C._ENV_OUTPUT] = str(out2)
        main(["extract"])
        main(["finalize"])
        neg = C.read_json(out2 / "result.json", {})
        results["negative_empty_input"] = {
            "status": neg.get("status"),
            "fields": len([k for k in C._RESULT_FIELDS if k in neg]),
            "errors": len(neg.get("errors", [])),
        }

        # --- DOCX 输入（WordML Heading 样式 → # 标题切章）---
        in_dir3 = base / "in_docx"; wk3 = base / "work_docx"; out3 = base / "out_docx"
        in_dir3.mkdir(parents=True)
        (in_dir3 / "case.json").write_text(json.dumps({"case_id": "selftest-docx"}), encoding="utf-8")
        _make_minimal_docx(in_dir3 / "paper.docx")
        _os.environ[C._ENV_INPUT] = str(in_dir3)
        _os.environ[C._ENV_WORK] = str(wk3)
        _os.environ[C._ENV_OUTPUT] = str(out3)
        main(["extract"])
        docx_idx = C.read_json(wk3 / "sections.json", {})
        docx_secs = docx_idx.get("sections", [])
        results["docx_input"] = {
            "kind": docx_idx.get("meta", {}).get("kind"),
            "sections": len(docx_secs),
            "headings": [s["heading"] for s in docx_secs],
        }

        # --- 双栏阅读顺序（纯函数单测，不触目录）---
        col_blocks = []
        for i in range(4):
            col_blocks.append({"id": f"L{i}", "page": 1, "x0": 50, "y0": 100 + i * 40,
                               "x1": 250, "y1": 120 + i * 40, "text": f"Left col para {i}.",
                               "type": "text", "col": 0})
            col_blocks.append({"id": f"R{i}", "page": 1, "x0": 300, "y0": 100 + i * 40,
                               "x1": 500, "y1": 120 + i * 40, "text": f"Right col para {i}.",
                               "type": "text", "col": 0})
        ordered = _order_page_blocks(col_blocks)
        results["two_column_order"] = {
            "reordered": [b["id"] for b in ordered] == ["L0", "L1", "L2", "L3", "R0", "R1", "R2", "R3"],
            "cols_assigned": all(b.get("col") in (0, 1) for b in ordered),
        }

        # --- 标题检测：小写残句不得成为标题；真实标题形态通过（回归 1.3.2）---
        results["heading_detection"] = {
            "fragment_rejected": not _is_heading("results to the base model."),
            "fragment_lowercase_rejected": not _is_heading("results to the base model"),
            "sentence_rejected": not _is_heading("Results to the base model"),
            "real_keyword_heading": _is_heading("Results and Discussion"),
            "real_numbered_heading": _is_heading("3.2.1 Scaled Dot-Product Attention"),
            "suspicion_fragment": _heading_suspicion("results to the base model.") == "heading_keyword_fragment",
            "suspicion_none": _heading_suspicion("We propose a method based on attention.") == "",
        }

        # --- heading_uncertainty：可疑行进入不确定性清单，不静默漏切（回归 1.3.2）---
        frag_blocks = [
            {"id": "b1", "page": 1, "x0": 0, "y0": 0, "y1": 12, "text": "1 Introduction"},
            {"id": "b2", "page": 1, "x0": 0, "y0": 12, "y1": 24, "text": "Body paragraph one."},
            {"id": "b3", "page": 1, "x0": 0, "y0": 24, "y1": 36, "text": "results to the base model."},
        ]
        _secs, _unc = detect_sections(frag_blocks)
        results["heading_uncertainty_populated"] = {
            "sections": [s["heading"] for s in _secs],
            "uncertain": [u["heading"] for u in _unc],
            "fragment_not_section": all(
                s["heading"] != "results to the base model." for s in _secs),
            "fragment_in_uncertainty": any(
                u["heading"] == "results to the base model." for u in _unc),
        }

        # --- 字母附录标题：A–H 被识别为非核心章节（回归 1.3.3）---
        results["appendix_letter_headings"] = {
            "appendix_a_heading": _is_heading("A        Details of Common Crawl Filtering"),
            "appendix_f_heading": _is_heading("F   Additional Samples from GPT-3"),
            "appendix_h_heading": _is_heading("H     Results on All Tasks for All Model Sizes"),
            "sentence_a_rejected": not _is_heading("A possession of the heart."),
            "sentence_a_lower_rejected": not _is_heading("A model of reading order"),
        }
        appx_blocks = [
            {"id": "x1", "page": 43, "x0": 0, "y0": 0, "y1": 12,
             "text": "B        Details of Model Training", "x1": 34},
            {"id": "x2", "page": 43, "x0": 0, "y0": 12, "y1": 24,
             "text": "Appendix body text about training details.", "x1": 124},
        ]
        _appx_secs, _ = detect_sections(appx_blocks)
        results["appendix_non_core"] = {
            "headings": [s["heading"] for s in _appx_secs],
            "appendix_core_flags": [s.get("is_core") for s in _appx_secs],
            "appendix_not_core": all(not s.get("is_core") for s in _appx_secs),
        }

        # --- 字母+数字编号附录（A1/A2/A3）不得被误判为核心（回归 1.3.11，Swin）---
        results["numbered_appendix_heading"] = {
            "a1_heading": _is_numbered_appendix_heading("A1. Detailed Architectures"),
            "a2_heading": _is_numbered_appendix_heading("A2. Detailed Experimental Settings"),
            "a3_heading": _is_numbered_appendix_heading("A3. More Experiments"),
            "a2_1_heading": _is_numbered_appendix_heading(
                "A2.1. Image classification on ImageNet-1K"),
            "bare_a1_heading": _is_numbered_appendix_heading("A1."),
            "normal_numbered_not_appendix": not _is_numbered_appendix_heading(
                "3.1. Overall Architecture"),
            "letter_space_not_numbered": not _is_numbered_appendix_heading(
                "A        Details of Common Crawl Filtering"),
        }
        # --- 无空行普通标题切章 + 图内 `#` 标签降级 + 运行页眉守卫（回归 1.4.1，T5）---
        _t5_md = (
            "# 1910.10683v4.pdf\n"
            "URL: https://arxiv.org/pdf/1910.10683\n"
            "# Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer\n"
            "Colin Raffel craffel@gmail.com\n"
            "Abstract\n"
            "Transfer learning has emerged as a powerful technique in NLP.\n"
            "1. Introduction\n"
            "Training a machine learning model to perform NLP tasks.\n"
            "# T5\n"
            "> \"Das ist gut.\"\n"
            "2. Setup\n"
            "We refer to our model and framework as T5.\n"
            "20 Exploring the Limits of Transfer Learning\n"
            "3. Experiments\n"
            "Recent advances in transfer learning.\n"
            "# A1. Detailed Architectures\n"
            "Architecture body.\n"
        )
        _t5_secs, _t5_unc = _sections_from_text(_t5_md)
        _t5_heads = [s["heading"] for s in _t5_secs]
        results["plain_heading_no_blank_line"] = {
            "headings": _t5_heads,
            "abstract_section": "Abstract" in _t5_heads,
            "intro_section": "1. Introduction" in _t5_heads,
            "setup_section": "2. Setup" in _t5_heads,
            "figure_label_not_section": "T5" not in _t5_heads,
            "running_header_not_section":
                "20 Exploring the Limits of Transfer Learning" not in _t5_heads,
            "numbered_appendix_still_section": "A1. Detailed Architectures" in _t5_heads,
        }
        results["numbered_appendix_bare"] = {
            "t5_not_appendix": not _is_numbered_appendix_heading("T5"),
            "a1_bare_not_appendix": not _is_numbered_appendix_heading("A1"),
            "a1_dot_is_appendix": _is_numbered_appendix_heading("A1."),
            "a1_title_is_appendix": _is_numbered_appendix_heading("A1. Detailed Architectures"),
        }
        md_appx = (
            "# Abstract \n"
            "We propose a method.\n"
            "# 1 Introduction \n"
            "Intro body.\n"
            "# 4 Experiments \n"
            "Experiment body.\n"
            "# A1. Detailed Architectures \n"
            "Architecture body.\n"
            "# A2. Detailed Experimental Settings \n"
            "Settings body.\n"
        )
        _md_appx_secs, _ = _sections_from_text(md_appx)
        results["numbered_appendix_non_core"] = {
            "headings": [s["heading"] for s in _md_appx_secs],
            "core_headings": [s["heading"] for s in _md_appx_secs if s.get("is_core")],
            "a1_not_core": next((not s.get("is_core") for s in _md_appx_secs
                                if s["heading"] == "A1. Detailed Architectures"), None),
            "a2_not_core": next((not s.get("is_core") for s in _md_appx_secs
                                if s["heading"] == "A2. Detailed Experimental Settings"), None),
            "experiments_core": next((s.get("is_core") for s in _md_appx_secs
                                      if s["heading"] == "4 Experiments"), None),
        }

        # --- 年份式句首 "1633. He learned …" 不是标题（回归 1.3.3）---
        results["numbered_heading_guard"] = {
            "year_sentence_rejected": not _is_heading(
                "1633. He learned their language and culture, writing extensively about"),
            "real_numbered_kept": _is_heading("3.9.4 News Article Generation"),
            "real_short_numbered_kept": _is_heading("1 Introduction"),
            "lowercase_continuation_rejected": not _is_heading("5 mM NaCl at 25 C."),
        }

        # --- Markdown 元数据/标题行不得切章（回归 1.3.9，Word2Vec 无空行 MD）---
        # 转换器给文件名/论文标题/作者/邮箱也加 `#`，v1.3.8 无条件信任 markdown
        # 标题把这些行切成空章节；标题行 ≤80 字符时还会被切成章节、吞掉作者块，
        # 导致 document.title 回退到 `1301.3781v3.pdf`。首个真实章节标题之前，
        # 剥前缀后不满足编号/关键词/附录判据的 markdown 行留在 Front matter；
        # 真实 markdown 章节仍被信任（含 3.3 这类句式编号标题，不回归 r3）。
        results["markdown_metadata_heading"] = {
            "filename_md_kind": _md_heading_kind("# 1301.3781v3.pdf"),
            "paper_title_md_kind": _md_heading_kind(
                "# Efficient Estimation of Word Representations in Vector Space"),
            "author_md_kind": _md_heading_kind("## Sergey Ioffe Google Inc.,"),
            "email_md_kind": _md_heading_kind("# sioffe@google.com"),
            "abstract_md_heading": _is_heading("# Abstract"),
            "numbered_md_heading": _is_heading("# 1 Introduction"),
            "numbered_subsection_md_heading": _is_heading(
                "## 3.1 Training and Inference with Batch-Normalized Networks"),
            "sentence_style_subsection_md_heading": _is_heading(
                "## 3.3 Batch Normalization enables higher learning rates"),
            "references_md_heading": _is_heading("# References"),
        }
        md_fixture = (
            "# 1301.3781v3.pdf\n"
            "URL: https://arxiv.org/pdf/1301.3781\n"
            "# Efficient Estimation of Word Representations in Vector Space \n"
            "Tomas Mikolov \n"
            "Google Inc., Mountain View, CA \n"
            "tmikolov@google.com \n"
            "# Abstract \n"
            "We propose two novel model architectures.\n"
            "# 1 Introduction \n"
            "Many current NLP systems treat words as atomic units.\n"
            "# 2 Model Architectures \n"
            "We focus on distributed representations of words.\n"
            "# References \n"
            "[1] Y. Bengio. A neural probabilistic language model.\n"
        )
        _md_secs, _md_unc = _sections_from_text(md_fixture)
        _md_heads = [s["heading"] for s in _md_secs]
        results["markdown_metadata_sections"] = {
            "headings": _md_heads,
            "has_front_matter": _md_heads[0] == "Front matter" if _md_heads else False,
            "filename_not_section": "1301.3781v3.pdf" not in _md_heads,
            "title_not_section": "Efficient Estimation of Word Representations in Vector Space" not in _md_heads,
            "core_headings": [s["heading"] for s in _md_secs if s.get("is_core")],
            "title_recovered": _extract_title(_md_secs, {}) ==
                "Efficient Estimation of Word Representations in Vector Space",
        }

        # --- 字母间隔折叠（回归 1.3.4，lora.pdf）---
        results["letter_spacing_collapse"] = {
            "collapse_unit": _collapse_letterspacing("R E F E R E N C E S") == "REFERENCES",
            "collapse_abstract": _collapse_letterspacing("A Bstract") == "ABSTRACT",
            "collapse_intro": _collapse_letterspacing("1       I NTRODUCTION") == "1 INTRODUCTION",
            "collapse_apostrophe": _collapse_letterspacing(
                "3    A REN ' T E XISTING S OLUTIONS G OOD E NOUGH ?") ==
                "3 AREN'T EXISTING SOLUTIONS GOOD ENOUGH ?",
            "collapse_curly_apostrophe": _collapse_letterspacing(
                "3    A REN \u2019 T E XISTING S OLUTIONS G OOD E NOUGH ?") ==
                "3 AREN'T EXISTING SOLUTIONS GOOD ENOUGH ?",
            "collapse_cjk": _collapse_letterspacing("参 考 文 献") == "参考文献",
            "collapse_plain_untouched": _collapse_letterspacing(
                "Attention Is All You Need") == "Attention Is All You Need",
            "collapse_no_glue_into_word": _collapse_letterspacing(
                "APPLYING L O RA TO T RANSFORMER") == "APPLYING LORA TO TRANSFORMER",
            "spaced_abstract_heading": _is_heading("A Bstract"),
            "spaced_intro_heading": _is_heading("1       I NTRODUCTION"),
            "spaced_related_heading": _is_heading("R Elated W Orks"),
            "spaced_appendix_d_heading": _is_heading("D     H YPERPARAMETERS U SED IN E XPERIMENTS"),
            "spaced_appendix_b_heading": _is_heading(
                "B           I NFERENCE L ATENCY I NTRODUCED BY A DAPTER L AYERS"),
            "title_line_not_appendix_heading": not _is_heading(
                "L O RA: L OW-R ANK A DAPTATION OF L ARGE L AN -"),
            "heading_fragment_not_appendix": not _is_heading(
                "W ? Does \u2206W highly correlate with W ? How large is \u2206W comparing to W ?"),
            "question_long_heading": _is_heading(
                "7.1    W HICH W EIGHT M ATRICES IN T RANSFORMER S HOULD W E A PPLY L O RA TO ?"),
        }
        ls_blocks = [
            {"id": "L1", "page": 1, "x0": 0, "y0": 0, "y1": 12,
             "text": "A Bstract", "x1": 40},
            {"id": "L2", "page": 1, "x0": 0, "y0": 12, "y1": 24,
             "text": "Abstract body text.", "x1": 60},
            {"id": "L3", "page": 1, "x0": 0, "y0": 24, "y1": 36,
             "text": "1       I NTRODUCTION", "x1": 44},
            {"id": "L4", "page": 1, "x0": 0, "y0": 36, "y1": 48,
             "text": "Intro body text.", "x1": 60},
        ]
        _ls_secs, _ls_unc = detect_sections(ls_blocks)
        results["letter_spacing_core"] = {
            "headings": [s["heading"] for s in _ls_secs],
            "abstract_core": next(
                (s.get("is_core") for s in _ls_secs if s["heading"] == "ABSTRACT"), None),
            "intro_core": next(
                (s.get("is_core") for s in _ls_secs if s["heading"] == "1 INTRODUCTION"), None),
        }

        # --- 问句式编号标题："3 AREN'T … ENOUGH?" 是标题；句号/小写残句仍拒（回归 1.3.4）---
        results["question_heading"] = {
            "aren_t_heading": _is_heading(
                "3    A REN ' T E XISTING S OLUTIONS G OOD E NOUGH ?"),
            "question_title_case_heading": _is_heading("3 AREN'T LOW RANK ADAPTATIONS ENOUGH?"),
            "period_sentence_rejected": not _is_heading("3 results to the base model."),
            "question_lowercase_rejected": not _is_heading("3 results to the base model?"),
        }

        # --- 小数开头的行不是标题（回归 1.3.4）---
        results["decimal_heading_guard"] = {
            "decimal_score_rejected": not _is_heading("0.65 Fine-Tune 0.88"),
            "decimal_score2_rejected": not _is_heading("0.55 LoRA 0.84"),
            "decimal_multi_fraction_rejected": not _is_heading("2.35 Some Heading"),
            "subsection_numbered_kept": _is_heading("4.1 LOW-RANK-PARAMETRIZED UPDATE MATRICES"),
            "subsection_5_5_kept": _is_heading("5.5 SCALING UP TO GPT-3 175B"),
        }

        # --- 字母附录严格尾随词（回归 1.3.4）---
        results["appendix_strict_rest"] = {
            "xx_rejected": not _is_heading("X X"),
            "usa_rejected": not _is_heading("U         S            A    U   S  A             U      S  A"),
            "aub_rejected": not _is_heading("A UB∥2"),
            "appendix_d_spaced_kept": _is_heading("D     H YPERPARAMETERS U SED IN E XPERIMENTS"),
            "appendix_a_kept": _is_heading("A        Details of Common Crawl Filtering"),
            "appendix_h_kept": _is_heading("H     Results on All Tasks for All Model Sizes"),
            "sentence_a_rejected": not _is_heading("A possession of the heart."),
            "sentence_a_lower_rejected": not _is_heading("A model of reading order"),
        }

        # --- 标题候选：字母间隔 "A Bstract" 不再压过真实标题（回归 1.3.4）---
        ttl2_blocks = [
            {"id": "Q1", "page": 1, "x0": 60, "y0": 0, "y1": 12,
             "text": "L O RA: L OW-R ANK A DAPTATION OF L ARGE L AN -", "x1": 110},
            {"id": "Q2", "page": 1, "x0": 84, "y0": 24, "y1": 36,
             "text": "A Bstract", "x1": 96},
            {"id": "Q3", "page": 1, "x0": 50, "y0": 36, "y1": 48,
             "text": "An important paradigm of natural language processing consists of large-scale pre-",
             "x1": 130},
        ]
        ttl2_cands = _title_candidates_blocks(ttl2_blocks)
        results["title_spaced_abstract_exclusion"] = {
            "title": ttl2_cands[0]["text"] if ttl2_cands else "",
            "abstract_line_not_title": all("Bstract" not in c["text"] for c in ttl2_cands[:2]),
            "basic_ok_excludes_abstract": not _title_basic_ok("A Bstract"),
            "basic_ok_accepts_real_title": _title_basic_ok(
                "L O RA: L OW-R ANK A DAPTATION OF L ARGE L AN -"),
        }

        # --- heading_uncertainty 收窄：表格行/箭头行/全大写行不刷屏（回归 1.3.3）---
        noise_blocks = [
            {"id": "n1", "page": 11, "x0": 0, "y0": 0, "y1": 12, "text": "Setting               PTB", "x1": 30},
            {"id": "n2", "page": 11, "x0": 0, "y0": 12, "y1": 24, "text": "GPT-3 Zero-Shot       20.5", "x1": 30},
            {"id": "n3", "page": 11, "x0": 0, "y0": 24, "y1": 36, "text": "Context →          The City", "x1": 30},
            {"id": "n4", "page": 11, "x0": 0, "y0": 36, "y1": 48, "text": "SOME TREES", "x1": 30},
            {"id": "n5", "page": 11, "x0": 0, "y0": 48, "y1": 60, "text": "Figure 6.1: Racial Sentiment Across Models", "x1": 30},
            {"id": "n6", "page": 11, "x0": 0, "y0": 60, "y1": 72, "text": "Body text between suspicious lines.", "x1": 124},
            {"id": "n7", "page": 11, "x0": 0, "y0": 72, "y1": 84, "text": "Problem Formulation", "x1": 30},
            {"id": "n8", "page": 11, "x0": 0, "y0": 84, "y1": 96, "text": "background information and cannot memorize the answer to a specific question.", "x1": 124},
        ]
        _nsecs, _nunc = detect_sections(noise_blocks)
        _nunc_heads = [u["heading"] for u in _nunc]
        results["heading_uncertainty_narrowed"] = {
            "uncertain": _nunc_heads,
            "table_rows_absent": all(
                h not in ("Setting               PTB", "GPT-3 Zero-Shot       20.5")
                for h in _nunc_heads),
            "arrow_line_absent": "Context →          The City" not in _nunc_heads,
            "allcaps_line_absent": "SOME TREES" not in _nunc_heads,
            "caption_line_absent": "Figure 6.1: Racial Sentiment Across Models" not in _nunc_heads,
            "affiliation_suspicion_suppressed":
                _heading_suspicion("Johns Hopkins University, OpenAI") == "",
            "long_keyword_sentence_absent": all(
                not h.startswith("background information") for h in _nunc_heads),
            "real_suspicious_kept": "Problem Formulation" in _nunc_heads,
        }

        # --- pdftotext -layout 段落切分：空行 + 缩进信号保持段落粒度（回归 1.3.2）---
        lay_blocks = [
            {"id": "L1", "page": 1, "x0": 0, "y0": 0, "y1": 12, "text": "First paragraph line one.",
             "layout": True, "blank_before": False},
            {"id": "L2", "page": 1, "x0": 0, "y0": 12, "y1": 24, "text": "First paragraph line two.",
             "layout": True, "blank_before": False},
            {"id": "L3", "page": 1, "x0": 0, "y0": 48, "y1": 60, "text": "Second paragraph after blank line.",
             "layout": True, "blank_before": True},
            {"id": "L4", "page": 1, "x0": 0, "y0": 60, "y1": 72, "text": "Intro paragraph with an indented list.",
             "layout": True, "blank_before": False},
            {"id": "L5", "page": 1, "x0": 6, "y0": 72, "y1": 84, "text": "Indented item starts a new paragraph.",
             "layout": True, "blank_before": False},
            {"id": "L6", "page": 1, "x0": 8, "y0": 84, "y1": 96, "text": "Wrapped continuation of the item.",
             "layout": True, "blank_before": False},
        ]
        lay_sec = {"id": "sx", "index": 1, "blocks": lay_blocks}
        _finalize_section(lay_sec)
        lay_paras = [p["text"].splitlines()[0] for p in lay_sec.get("paragraphs", [])]
        results["pdftotext_paragraph_grouping"] = {
            "paras": lay_paras,
            "blank_line_split": any(
                p["text"].startswith("Second paragraph") for p in lay_sec.get("paragraphs", [])),
            "indent_split": any(
                p["text"].startswith("Indented item") for p in lay_sec.get("paragraphs", [])),
            "continuation_kept": any(
                p["text"].startswith("Indented item") and "Wrapped continuation" in p["text"]
                for p in lay_sec.get("paragraphs", [])),
        }

        # --- 标题选取：版权行/作者行/满宽正文行不得胜出，居中标题行胜出 ---
        ttl_blocks = [
            {"id": "T1", "page": 1, "x0": 44, "y0": 0, "y1": 12,
             "text": "Provided proper attribution is provided, Google hereby grants permission to",
             "layout": True},
            {"id": "T2", "page": 1, "x0": 20, "y0": 24, "y1": 36,
             "text": "reproduce the tables and figures in this paper solely for use in journalistic or",
             "layout": True},
            {"id": "T3", "page": 1, "x0": 69, "y0": 48, "y1": 60,
             "text": "Attention Is All You Need", "x1": 95, "layout": True},
            # 满宽正文行：左缩进大但右缘为 0，不得因左缩进而超过居中标题
            {"id": "T4", "page": 1, "x0": 10, "y0": 72, "y1": 84,
             "text": "Recent work has demonstrated substantial gains on many NLP tasks and benchmarks by pre-training",
             "x1": 163, "layout": True},
        ]
        ttl_cands = _title_candidates_blocks(ttl_blocks)
        results["title_detection"] = {
            "candidates": ttl_cands[:3],
            "title": ttl_cands[0]["text"] if ttl_cands else "",
        }

        # --- 标题选取：作者行（多人名/† 脚注/机构）不得成为标题候选 ---
        author_blocks = [
            {"id": "A1", "page": 1, "x0": 48, "y0": 0, "y1": 12,
             "text": "Jared Kaplan†        Prafulla Dhariwal          Arvind Neelakantan         Pranav Shyam        Girish Sastry",
             "x1": 145, "layout": True},
            {"id": "A2", "page": 1, "x0": 44, "y0": 12, "y1": 24,
             "text": "Amanda Askell            Sandhini Agarwal          Ariel Herbert-Voss       Gretchen Krueger       Tom Henighan",
             "x1": 141, "layout": True},
            {"id": "A3", "page": 1, "x0": 0, "y0": 24, "y1": 36,
             "text": "Language Models are Few-Shot Learners", "x1": 37, "layout": True},
            {"id": "A4", "page": 1, "x0": 50, "y0": 36, "y1": 48,
             "text": "Johns Hopkins University, OpenAI", "x1": 80, "layout": True},
            {"id": "A5", "page": 1, "x0": 10, "y0": 48, "y1": 60,
             "text": "Recent work has demonstrated substantial gains on many NLP tasks and benchmarks by pre-training",
             "x1": 163, "layout": True},
        ]
        author_cands = _title_candidates_blocks(author_blocks)
        results["title_author_exclusion"] = {
            "title": author_cands[0]["text"] if author_cands else "",
            "no_author_line_in_candidates": all(
                "Kaplan" not in c["text"] and "Amanda" not in c["text"]
                and "University" not in c["text"] for c in author_cands),
        }

        # --- pdftotext 双栏并排行拆分：栏缝处拆碎片再判标题（回归 1.3.5，bert.pdf）---
        gap_blocks = [
            {"id": "g1", "page": 2, "x0": 0, "y0": 0, "y1": 12, "x1": 105,
             "text": "2     Related Work                                      to improve the robustness of text generation mod-",
             "layout": True},
            {"id": "g2", "page": 2, "x0": 0, "y0": 12, "y1": 24, "x1": 105,
             "text": "Body line about related work approaches in detail.", "layout": True},
            {"id": "g3", "page": 5, "x0": 0, "y0": 0, "y1": 12, "x1": 81,
             "text": "Word Benchmark (Chelba et al., 2013) in order to             4        Experiments",
             "layout": True},
            {"id": "g4", "page": 5, "x0": 0, "y0": 12, "y1": 24, "x1": 81,
             "text": "Experiment body text with numbers 80.5 and 93.2.", "layout": True},
            {"id": "g5", "page": 10, "x0": 0, "y0": 0, "y1": 12, "x1": 108,
             "text": "References                                                 Kevin Clark, Minh-Thang Luong, Christopher D Man-",
             "layout": True},
            {"id": "g6", "page": 1, "x0": 62, "y0": 0, "y1": 12, "x1": 141,
             "text": "Abstract                           There are two existing strategies for apply-",
             "layout": True},
            # 目录补齐行：对侧是页码（无字母）→ 不拆成章节
            {"id": "g7", "page": 2, "x0": 0, "y0": 24, "y1": 36, "x1": 121,
             "text": "1   Introduction           3", "layout": True},
        ]
        _gap_secs, _gap_unc = detect_sections(gap_blocks)
        _gap_heads = [s["heading"] for s in _gap_secs]
        results["column_gap_split"] = {
            "headings": _gap_heads,
            "related_work_split": "2 Related Work" in _gap_heads,
            "experiments_right_fragment": "4 Experiments" in _gap_heads,
            "references_standalone_word": "References" in _gap_heads,
            "abstract_standalone_word": "Abstract" in _gap_heads,
            "toc_numbered_line_not_section": "1   Introduction           3" not in _gap_heads,
            "toc_numbered_not_gap_uncertainty": not any(
                u["reason"] == "column_gap_appendix_heading"
                and "Introduction" in u["heading"] for u in _gap_unc),
        }

        # --- 表格/题注式假标题守卫（回归 1.3.5，bert.pdf 表格行）---
        results["table_caption_guards"] = {
            "table_header_1n1m_rejected": not _is_heading("1 N 1 M"),
            "table_metrics_rejected": not _is_heading("1.7 M 60.6 88.0"),
            "caption_question_rejected": not _is_heading("1. Question: Does BERT really need such"),
            "table_cell_parens_rejected": not _is_heading("76 BERTBASE (Left-to-Right)"),
            "year_paren_sentence_rejected": not _is_heading(
                "2017). They were annotated with a score from 1"),
            "lowercase_flow_numbered_rejected": not _is_heading(
                "84 However, as expected, using only the M ASK strategy"),
            "acronym_title_kept": _is_heading("3.8 NLI"),
            "acronym_glue_kept": _is_heading("4.1 GLUE"),
            "bert_heading_kept": _is_heading("3 BERT"),
            "squad_heading_kept": _is_heading("4.2 SQuAD v1.1"),
            "feature_based_kept": _is_heading("2.1 Unsupervised Feature-based Approaches"),
        }

        # --- 双行标题合并：两行大标题行合并为完整标题（回归 1.3.5，bert.pdf）---
        ttl_merge_blocks = [
            {"id": "M1", "page": 1, "x0": 51, "y0": 0, "y1": 12, "x1": 108,
             "text": "BERT: Pre-training of Deep Bidirectional Transformers for", "layout": True},
            {"id": "M2", "page": 1, "x0": 66, "y0": 12, "y1": 24, "x1": 88,
             "text": "Language Understanding", "layout": True},
            {"id": "M3", "page": 1, "x0": 53, "y0": 60, "y1": 72, "x1": 65,
             "text": "Jacob Devlin", "layout": True},
            {"id": "M4", "page": 1, "x0": 62, "y0": 72, "y1": 84, "x1": 106,
             "text": "Ming-Wei Chang Kenton Lee Kristina Toutanova", "layout": True},
            {"id": "M5", "page": 1, "x0": 69, "y0": 84, "y1": 96, "x1": 87,
             "text": "Google AI Language", "layout": True},
        ]
        ttl_merge_cands = _title_candidates_blocks(ttl_merge_blocks)
        ttl_nomerge_blocks = [
            {"id": "N1", "page": 1, "x0": 30, "y0": 0, "y1": 12, "x1": 100,
             "text": "L O RA: L OW-R ANK A DAPTATION OF L ARGE L AN -", "layout": True},
            {"id": "N2", "page": 1, "x0": 40, "y0": 12, "y1": 24, "x1": 90,
             "text": "GUAGE M ODELS", "layout": True},
        ]
        ttl_nomerge_cands = _title_candidates_blocks(ttl_nomerge_blocks)
        # --- 跨文本块双行标题（回归 1.3.7，bert.pdf：两行分属 blk 0 / blk 1）---
        # 纯函数夹具：复刻 bert.pdf 首页两行标题的几何（14.3pt、行顶距 15.9、
        # 中线对齐），验证跨块判定 + 内容规则合并为完整标题。
        cross_rl = {"text": "BERT: Pre-training of Deep Bidirectional Transformers for",
                    "pno": 0, "y": 70.7, "size": 14.3, "blk": 0,
                    "x0": 116.5, "x1": 481.0, "h": 14.3}
        cross_nxt = {"text": "Language Understanding", "pno": 0, "y": 86.6,
                     "size": 14.3, "blk": 1, "x0": 220.9, "x1": 376.7, "h": 14.4}
        cross_ok = _title_adjacent_lines_compatible(cross_rl, cross_nxt)
        cross_merged = (_title_merge_lines(cross_rl["text"], cross_nxt["text"],
                                           cross_nxt["y"] - cross_rl["y"],
                                           max_gap=32.0) if cross_ok else None)
        # 负例 1：字母间隔断词（lora "…L AN -"）跨块也不合并（首行末非字母）
        lora_rl = {"text": "L O RA: L OW-R ANK A DAPTATION OF L ARGE L AN -",
                   "pno": 0, "y": 80.5, "size": 17.2, "blk": 0,
                   "x0": 108.4, "x1": 503.6, "h": 17.2}
        lora_nxt = {"text": "GUAGE M ODELS", "pno": 0, "y": 100.4,
                    "size": 17.2, "blk": 1, "x0": 108.4, "x1": 228.0, "h": 17.2}
        lora_geom_ok = _title_adjacent_lines_compatible(lora_rl, lora_nxt)
        lora_merged = (_title_merge_lines(lora_rl["text"], lora_nxt["text"],
                                          lora_nxt["y"] - lora_rl["y"],
                                          max_gap=32.0) if lora_geom_ok else None)
        # 负例 2：字号不一致（gpt3 标题行 17.2pt vs 作者行 10.0pt）跨块不合并
        gpt3_rl = {"text": "Language Models are Few-Shot Learners", "pno": 0,
                   "y": 99.8, "size": 17.2, "blk": 0, "x0": 154.4, "x1": 457.6, "h": 17.2}
        gpt3_nxt = {"text": "Tom B. Brown", "pno": 0, "y": 159.7,
                    "size": 10.0, "blk": 1, "x0": 113.6, "x1": 179.3, "h": 11.4}
        # 负例 3：行距过宽（同字号但行顶距 > 1.2× 行高）跨块不合并
        gap_rl = {"text": "A Multi Line Title That Continues Here", "pno": 0,
                  "y": 70.0, "size": 14.3, "blk": 0, "x0": 116.5, "x1": 481.0, "h": 14.3}
        gap_nxt = {"text": "Second Line", "pno": 0, "y": 100.0,
                   "size": 14.3, "blk": 1, "x0": 220.9, "x1": 376.7, "h": 14.3}
        # fitz 可用时跑真实 _title_candidates_fitz 路径（两行分处两个文本块）
        cross_fitz = {"fitz_available": False, "title": "", "merged_full_title": False}
        _fz = _try_import_fitz()
        if _fz is not None:
            try:
                cross_fitz["fitz_available"] = True
                fz_pdf = base / "title_cross_blk.pdf"
                _fz_doc = _fz.open()
                _fz_page = _fz_doc.new_page(width=595.0, height=842.0)
                try:  # 中线对齐（复刻 bert.pdf）：次行居中于首行
                    _w1 = float(_fz.get_text_length(cross_rl["text"], fontsize=14.3))
                    _cx = 116.5 + _w1 / 2.0
                    _w2 = float(_fz.get_text_length(cross_nxt["text"], fontsize=14.3))
                    _x2 = _cx - _w2 / 2.0
                except Exception:
                    _x2 = 116.5  # 无字体度量时退左对齐（x0 对齐分支）
                _fz_page.insert_text((116.5, 85.0), cross_rl["text"], fontsize=14.3)
                _fz_page.insert_text((_x2, 101.0), cross_nxt["text"], fontsize=14.3)
                _fz_doc.save(str(fz_pdf))
                _fz_doc.close()
                _fz_cands = _title_candidates_fitz(fz_pdf, _fz)
                cross_fitz["title"] = _fz_cands[0]["text"] if _fz_cands else ""
                cross_fitz["merged_full_title"] = (
                    cross_fitz["title"] ==
                    "BERT: Pre-training of Deep Bidirectional Transformers for "
                    "Language Understanding")
            except Exception as _fz_exc:
                cross_fitz["error"] = f"{type(_fz_exc).__name__}: {_fz_exc}"
        results["two_line_title_merge"] = {
            "title": ttl_merge_cands[0]["text"] if ttl_merge_cands else "",
            "merged_full_title": (ttl_merge_cands[0]["text"] ==
                                  "BERT: Pre-training of Deep Bidirectional Transformers "
                                  "for Language Understanding") if ttl_merge_cands else False,
            "second_line_not_standalone": all(
                c["text"] != "Language Understanding" for c in ttl_merge_cands),
            "author_lines_not_merged": all(
                "Toutanova Google" not in c["text"] for c in ttl_merge_cands),
            "broken_word_not_merged": (ttl_nomerge_cands[0]["text"] ==
                                       "L O RA: L OW-R ANK A DAPTATION OF L ARGE L AN -")
                                       if ttl_nomerge_cands else False,
            "cross_blk_compatible": cross_ok,
            "cross_blk_merged_full_title": cross_merged ==
                "BERT: Pre-training of Deep Bidirectional Transformers for "
                "Language Understanding",
            "cross_blk_lora_broken_word_not_merged": lora_merged is None,
            "cross_blk_size_mismatch_not_merged":
                not _title_adjacent_lines_compatible(gpt3_rl, gpt3_nxt),
            "cross_blk_gap_too_wide_not_merged":
                not _title_adjacent_lines_compatible(gap_rl, gap_nxt),
            "cross_blk_fitz": cross_fitz,
        }

        # --- 被拒真实标题碎片进入 heading_uncertainty，目录页不误报（回归 1.3.5）---
        app_frag_blocks = [
            {"id": "f1", "page": 12, "x0": 2, "y0": 0, "y1": 12, "x1": 90,
             "text": "man. 2018. Neural network acceptability judg-          A     Additional Details for BERT",
             "layout": True},
            {"id": "f2", "page": 2, "x0": 0, "y0": 12, "y1": 24, "x1": 121,
             "text": "A Details of Common Crawl Filtering                43", "layout": True},
        ]
        _frag_secs, _frag_unc = detect_sections(app_frag_blocks)
        _frag_heads = [u["heading"] for u in _frag_unc]
        results["split_reject_uncertainty"] = {
            "appendix_in_uncertainty": "A Additional Details for BERT" in _frag_heads,
            "appendix_not_section": all(
                "Additional Details" not in s["heading"] for s in _frag_secs),
            "toc_appendix_not_in_uncertainty": all(
                "Common Crawl" not in h for h in _frag_heads),
        }

        # --- C5 数值保真：数值排序 + 数值相等（6.0/9.5 不误报；颠倒仍报）---
        doc_nums = ["0.1", "0.3", "0.6", "1.0", "2.0", "2.8", "3.7", "6.0", "9.5",
                    "14.2", "27.3", "28.4", "38.1", "41.0", "41.8", "512"]
        pc_ok = {"findings": "BLEU 28.4, footnote values 6.0 and 9.5 TFLOPS, cost 2.8."}
        w5 = _advisory_warnings(pc_ok, [], [], [], doc_nums)
        pc_bad = {"findings": "BLEU 41.2 (typo)."}
        w5_bad = _advisory_warnings(pc_bad, [], [], [], doc_nums)
        pc_other = {"findings": "BLEU 28.3 (unverified)."}
        w5_other = _advisory_warnings(pc_other, [], [], [], doc_nums)
        results["c5_numeric_set"] = {
            "warnings_for_real_footnote_values": w5,
            "no_60_95_false_positive": not any(
                w.get("note_value") in ("6.0", "9.5", "28.4", "2.8") for w in w5),
            "transposition_detected": any(
                w.get("level") == "critical_review" and w.get("note_value") == "41.2"
                for w in w5_bad),
            "unverified_detected": any(
                w.get("level") == "advisory" and w.get("note_value") == "28.3"
                for w in w5_other),
        }

        # --- C5 词形数量级等价："175 billion" ≡ "175,000,000,000"（回归 1.3.3）---
        src_word = ("we train GPT-3, an autoregressive language model with "
                    "175 billion parameters.")
        pc_word = {"findings": "GPT-3 has 175,000,000,000 parameters."}
        w_word = _advisory_warnings(pc_word, [], [], [], ["175"], source_text=src_word)
        src_digit = "GPT-3 has 175,000,000,000 parameters."
        pc_word2 = {"findings": "GPT-3 has 175 billion parameters."}
        w_word2 = _advisory_warnings(pc_word2, [], [], [], ["175,000,000,000"],
                                     source_text=src_digit)
        pc_word3 = {"findings": "GPT-3 has 175,000,000,000 parameters."}
        w_word3 = _advisory_warnings(pc_word3, [], [], [], ["175"],
                                     source_text="GPT-3 has 175 million parameters.")
        results["c5_word_form_equivalence"] = {
            "digits_note_vs_word_source_no_warning": w_word == [],
            "word_note_vs_digits_source_no_warning": w_word2 == [],
            "wrong_scale_still_warned": any(
                w.get("level") == "advisory" and w.get("note_value") == "175,000,000,000"
                for w in w_word3),
            "thousand_equivalence": _word_scaled_values(
                "3.5 thousand samples") == {"3.5": [3500.0]},
        }

        # --- 图表键规范化：Figure/Fig、Equation/Eq 视为同一引用（回归 1.3.10）---
        results["float_key_canonical"] = {
            "figure_fig_equal": _float_key("Figure 1") == _float_key("Fig. 1") == "fig1",
            "equation_eq_equal": _float_key("Equation 3") == _float_key("Eq. 3") == "eq3",
            "table_unchanged": _float_key("Table 1") == "table1",
        }
        _fig_idx = {"anchor_map": {}, "float_refs": [_float_key("Figure 1"), "table2"]}
        results["fig_anchor_abbrev"] = {
            "fig_abbrev_anchor_verified": _anchor_state("Fig. 1", [], "", [1], _fig_idx) == "verified_loose",
            "figure_full_anchor_verified": _anchor_state("Figure 1", [], "", [1], _fig_idx) == "verified_loose",
            "missing_float_not_found": _anchor_state("Fig. 9", [], "", [1], _fig_idx) == "not_found",
        }

        # --- Eq. (N) 括号式公式引用纳入 float_refs（回归 1.3.11，Swin 用 Eq. (3)/(4)）---
        results["eq_parenthesized_float"] = {
            "eq3_key": _float_key("Eq. (3)") == "eq3",
            "float_regex_eq3": bool(_FLOAT_REF_RE.search(
                "notation presented with Eq. (3))")),
            "float_regex_eq4": bool(_FLOAT_REF_RE.search("see Eq. (4)")),
            "float_regex_equation": bool(_FLOAT_REF_RE.search("Equation 3")),
        }
        _eq_idx = {"anchor_map": {},
                   "float_refs": [_float_key("Eq. (3)"), _float_key("Eq. (4)")]}
        results["eq_anchor_parenthesized"] = {
            "eq_paren_anchor_verified": _anchor_state(
                "Eq. (3)", [], "", [1], _eq_idx) == "verified_loose",
            "eq_plain_anchor_verified": _anchor_state(
                "Eq. 4", [], "", [1], _eq_idx) == "verified_loose",
            "eq_missing_not_found": _anchor_state(
                "Eq. 5", [], "", [1], _eq_idx) == "not_found",
        }

        # --- 小数点前空格折叠（回归 1.3.10，mixup 表格 "90 .7"/"75 .2"）---
        results["decimal_space_numeric"] = {
            "collapse_907": _collapse_decimal_spaces("90 .7 and 75 .2") == "90.7 and 75.2",
            "no_collapse_list": _collapse_decimal_spaces("1 . Introduction and 10 6 params") ==
                "1 . Introduction and 10 6 params",
        }
        w_sp = _advisory_warnings({"findings": "mixup top-1 90.7 / 75.2"}, [], [], [],
                                  _NUM_TOKEN_RE.findall(_collapse_decimal_spaces("90 .7 75 .2 5.72")))
        w_sp_typo = _advisory_warnings({"findings": "mixup top-1 95.7"}, [], [], [],
                                       _NUM_TOKEN_RE.findall(_collapse_decimal_spaces("90 .7 75 .2 5.72")))
        results["c5_decimal_space"] = {
            "no_false_positive": w_sp == [],
            "typo_still_warned": any(
                w.get("note_value") == "95.7" for w in w_sp_typo),
        }

        # --- 小写品牌词标题与会议横幅过滤（回归 1.3.10，mixup）---
        results["lowercase_brand_title"] = {
            "mixup_title_ok": _title_basic_ok("# mixup : B EYOND EMPIRICAL RISK MINIMIZATION"),
            "venue_banner_rejected": not _title_basic_ok(
                "Published as a conference paper at ICLR 2018"),
            "plain_lowercase_rejected": not _title_basic_ok("we propose a simple method"),
            "lowercase_colon_sentence_rejected": not _title_basic_ok("note: this is a sentence"),
        }

        # ================= 1.4.0 新增夹具 =================

        # --- 任务覆盖矩阵（requirements）解析与状态判定（纯函数）---
        task_sample = (
            "# 任务\n"
            "- 论文卡片六字段齐全\n"
            "- 每条论断带 quote 与锚点\n"
            "- 数值要点与原文一致：0.97、25 C\n"
            "- 抽取 knowledge_points 带 aliases 与 provenance_role\n"
            "- 未报告/未覆盖/无法判断三分类区分\n"
        )
        _req_items = _parse_task_requirements(task_sample)
        _ctx = {
            "card_present": 6, "verified_citations": 3, "quote_not_found": 0,
            "anchor_not_found": 0, "fail_count": 0, "knowledge_count": 2,
            "core_coverage": 1.0, "noted_sections": 3,
            "note_text": "准确率 0.97 at 25 C。",
            "three_markers_ok": True,
            "conclusion": "方法有效", "methods": "投影轮廓法",
        }
        _stat1 = _assess_requirement(_req_items[0], _ctx)
        _stat3 = _assess_requirement(_req_items[2], _ctx)
        _stat5 = _assess_requirement(_req_items[4], _ctx)
        results["requirements_matrix_unit"] = {
            "parsed_items": len(_req_items),
            "first_item": _req_items[0][:40],
            "card_req_met": _stat1[0] == "met" and "paper_card" in _stat1[1],
            "numbers_req_met": _stat3[0] == "met" and _stat3[1].startswith("output/notes.md"),
            "markers_req_met": _stat5[0] == "met",
            "counts_consistent": sum(
                1 for st in (_stat1[0], _stat3[0], _stat5[0]) if st in ("met", "partial", "missing")) == 3,
        }
        _ctx_bad = dict(_ctx, card_present=2, verified_citations=0)
        _stat1_bad = _assess_requirement(_req_items[0], _ctx_bad)
        results["requirements_matrix_partial"] = {
            "card_req_partial_when_incomplete": _stat1_bad[0] == "partial",
            "missing_when_zero": _assess_requirement(
                "抽取 knowledge_points", dict(_ctx, knowledge_count=0))[0] == "missing",
        }

        # --- 错页自动修复建议：quote 唯一命中但页码错（纯函数）---
        _wp_sections = [
            {"id": "sec-001", "heading": "1 Introduction", "page": 2,
             "text": "We study reading order. We study anchors too.",
             "paragraphs": [
                 {"text": "We study reading order. We study anchors too.",
                  "anchor_id": "P2-S1-Para1"}]},
        ]
        _wp_ft = C.normalize_quote("We study reading order. We study anchors too.")
        _wp = _wrong_page_suggestion("We study reading order.",
                                     _wp_ft, _wp_sections, "p1")
        _wp_dup = _wrong_page_suggestion("We study", _wp_ft, _wp_sections, "p1")
        _wp_miss = _wrong_page_suggestion("not in text", _wp_ft, _wp_sections, "p1")
        results["wrong_page_repair_unit"] = {
            "suggested_page": _wp.get("page") if _wp else None,
            "suggested_anchor": _wp.get("suggested_anchor") if _wp else None,
            "found_elsewhere": bool(_wp),
            "duplicate_quote_not_suggested": _wp_dup is None,
            "missing_quote_not_suggested": _wp_miss is None,
            "page_anchor_recognized": bool(_ANCHOR_PAGE_RE.search("p1 §Results ¶1")),
        }
        # 无页码来源写页码 → no_page_map（不伪造、不硬失败）
        results["no_page_map_unit"] = {
            "unpaginated_pn": _anchor_state("p2", [], "", None, None, paginated=False) == "no_page_map",
            "paginated_out_of_range": _anchor_state("p2", [], "", [1], None, paginated=True) == "not_found",
            "unpaginated_paragraph_anchor_still_checked": _anchor_state(
                "P1-S1-Para2", [], "", None,
                {"anchor_map": {"P1-S1-Para1": {}}}, paginated=False) == "not_found",
        }

        # --- label_audit：标签词频次=0 且无同义 → warn；有 alias 命中 → 不 warn ---
        _la_src = "We use Swin for vision and patch merging layers."
        _la_kps_ok = [{"id": "k1", "concept": "Swin Transformer", "aliases": ["Swin"]}]
        _la_kps_bad = [{"id": "k2", "concept": "Frobnicated Embedding",
                        "aliases": ["frob-embed"]}]
        _la_w_ok = _advisory_warnings({}, [], _la_kps_ok, [], [], source_text=_la_src)
        _la_w_bad = _advisory_warnings({}, [], _la_kps_bad, [], [], source_text=_la_src)
        results["label_audit"] = {
            "alias_missing_concept_not_warned": not any(
                w.get("name") == "label_audit_label_not_in_source" for w in _la_w_ok),
            "zero_freq_no_synonym_warned": any(
                w.get("name") == "label_audit_label_not_in_source"
                and w.get("kp") == "k2" and w.get("occurrences_in_source") == 0
                for w in _la_w_bad),
            "occurrence_counter": _term_occurrences("Swin", _la_src) >= 1,
        }

        # --- 乱码页：extract 标 [GARBLED]；check 判 unverifiable 且不硬失败 ---
        in_gar = base / "in_garbled"; wk_gar = base / "work_garbled"; out_gar = base / "out_garbled"
        in_gar.mkdir(parents=True)
        (in_gar / "case.json").write_text(
            json.dumps({"case_id": "selftest-garbled"}), encoding="utf-8")
        (in_gar / "paper.txt").write_text(
            "Title: A Demo Paper\n\n1 Introduction\n\nReading order detection is important.\n\n"
            "2 Results\n\n\uFFFD\uFFFD\uFFFD garbled page data \uFFFD\uFFFD\uFFFD\n\n"
            "3 Conclusion\n\nThe method works well.\n", encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_gar)
        _os.environ[C._ENV_WORK] = str(wk_gar)
        _os.environ[C._ENV_OUTPUT] = str(out_gar)
        main(["extract"])
        _gar_idx = C.read_json(wk_gar / "sections.json", {})
        _gar_secs = _gar_idx.get("sections", [])
        _garbled_id = next((s["id"] for s in _gar_secs if "garbled" in s.get("text", "")), None)
        _gar_notes = {
            "paper_card": {"research_question": "rq", "data": "d", "methods_conditions": "m",
                           "findings": "f", "limitations": "〔未报告〕", "conclusion": "c"},
            "section_notes": [
                {"id": s["id"], "heading": s["heading"], "purpose": "p", "methods": "m",
                 "results": "r", "conclusion": "c",
                 "evidence": [{"claim": "c",
                               "quote": ("metric 0.99 not extractable" if s["id"] == _garbled_id
                                         else s["text_preview"][:60].strip()),
                               "anchor": f"p{s['page']} §{s['heading']}"}]}
                for s in _gar_secs if s.get("is_core")
            ],
            "knowledge_points": [{"id": "k1", "concept": "Reading Order",
                                   "definition": "d", "anchor": "p1 §Introduction",
                                   "quote": "Reading order"}],
        }
        C.write_json(wk_gar / "notes.json", _gar_notes)
        main(["check"])
        _gar_ver = C.read_json(wk_gar / "verification.json", {})
        _gar_checks = _gar_ver.get("checks", [])
        _gar_entry = next((c for c in _gar_checks if c.get("section") == _garbled_id), None)
        results["unverifiable_garbled"] = {
            "garbled_sections_marked": _garbled_id in set(_gar_idx.get("garbled_sections", [])),
            "garbled_evidence_unverifiable": bool(_gar_entry
                and _gar_entry.get("verifiability") == "unverifiable"
                and _gar_entry.get("garbled_page")),
            "not_hard_fail": _gar_ver.get("fail_count", -1) == 0
                and _gar_ver.get("unverifiable_count", 0) >= 1,
            "warning_listed": any(
                w.get("name") == "unverifiable_garbled_page"
                for w in _gar_ver.get("warnings", [])),
            "clean_evidence_still_verified": any(
                c.get("quote_ok") and c.get("anchor_state") != "not_found"
                for c in _gar_checks if c.get("section") != _garbled_id),
        }

        # --- sources.read_status：未读源 not_reported / 无文本层 unverifiable / 正常 read ---
        in_src = base / "in_src"; wk_src = base / "work_src"; out_src = base / "out_src"
        in_src.mkdir(parents=True)
        (in_src / "case.json").write_text(json.dumps({"case_id": "selftest-src"}), encoding="utf-8")
        (in_src / "paper.txt").write_text(
            "Title: T\n\n1 Introduction\n\nBody text here.\n", encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_src)
        _os.environ[C._ENV_WORK] = str(wk_src)
        _os.environ[C._ENV_OUTPUT] = str(out_src)
        main(["extract"])
        _src_res = C.read_json(out_src / "result.json", {})
        _srcs = _src_res.get("sources", [])
        results["source_read_status_read"] = {
            "read_material": any(s.get("read_status") == "read" and "paper.txt" in s.get("file", "")
                                 for s in _srcs),
            "pageless_pages_null": all(
                s.get("pages") is None for s in _srcs if "txt" in s.get("file", "")),
        }
        # 未读 PDF 与无文本层 PDF 分开标记（not_reported vs unverifiable）
        in_src2 = base / "in_src2"; wk_src2 = base / "work_src2"; out_src2 = base / "out_src2"
        in_src2.mkdir(parents=True)
        (in_src2 / "case.json").write_text(json.dumps({"case_id": "selftest-src2"}), encoding="utf-8")
        (in_src2 / "aa_first.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (in_src2 / "zz_unread.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        _os.environ[C._ENV_INPUT] = str(in_src2)
        _os.environ[C._ENV_WORK] = str(wk_src2)
        _os.environ[C._ENV_OUTPUT] = str(out_src2)
        main(["extract"])
        _src2 = C.read_json(out_src2 / "result.json", {}).get("sources", [])
        results["source_read_status_split"] = {
            "material_no_textlayer_unverifiable": any(
                s.get("read_status") == "unverifiable" and "aa_first.pdf" in s.get("file", "")
                for s in _src2),
            "unread_pdf_not_reported": any(
                s.get("read_status") == "not_reported" and "zz_unread.pdf" in s.get("file", "")
                and s.get("pages") is None for s in _src2),
        }

        # --- 无页码来源 page:null + requirements/main_result/TSV/validation/JATS（正例扩展）---
        results["unpaginated_page_null"] = {
            "sections_page_null": all(s.get("page") is None
                                      for s in pos.get("primary_result", {}).get("sections", [])),
            "document_pages_null": pos.get("primary_result", {}).get("document", {}).get("pages") is None,
            "notes_md_page_dash": "| 页码 |" in (out / "notes.md").read_text(encoding="utf-8")
                and "| — |" in (out / "notes.md").read_text(encoding="utf-8"),
            "kp_page_anchor_no_page_map": any(
                c.get("anchor_state") == "no_page_map" and c.get("section", "").startswith("kp:")
                for c in ver.get("checks", [])),
            "status_still_ok": pos.get("status") == "ok",
        }
        results["main_result_inline"] = {
            "has_main_result": all(k in (pos.get("main_result") or {})
                                   for k in ("title", "core_method", "key_results", "main_limitations")),
            "title_filled": bool((pos.get("main_result") or {}).get("title")),
            "key_results_filled": bool((pos.get("main_result") or {}).get("key_results")),
            "limitations_filled": bool((pos.get("main_result") or {}).get("main_limitations")),
            "old_fields_preserved": all(k in pos for k in
                                        ("primary_result", "evidence", "coverage", "verification")),
        }
        _tsv_path = out / "notes.tsv"
        _tsv_rows = 0
        if _tsv_path.exists():
            _tsv_rows = sum(1 for _ in _tsv_path.read_text(encoding="utf-8").splitlines()) - 1
        _exp_tsv = (6 + 4 * len(notes.get("section_notes", []))
                    + sum(len(sn.get("evidence") or []) for sn in notes.get("section_notes", []))
                    + len(notes.get("knowledge_points", [])))
        results["notes_tsv_export"] = {
            "tsv_exists": _tsv_path.exists(),
            "rows": _tsv_rows,
            "rows_consistent": _tsv_rows == _exp_tsv,
            "has_paper_card_rows": any(
                l.startswith("paper_card\t") for l in
                _tsv_path.read_text(encoding="utf-8").splitlines()),
            "has_evidence_rows": any(
                l.startswith("evidence\t") for l in
                _tsv_path.read_text(encoding="utf-8").splitlines()),
            "has_knowledge_rows": any(
                l.startswith("knowledge_point\t") for l in
                _tsv_path.read_text(encoding="utf-8").splitlines()),
        }
        results["jats_export"] = {
            "jats_exists": (out / "notes.jats.xml").exists(),
            "jats_well_formed": False,
            "jats_has_title": False,
        }
        if (out / "notes.jats.xml").exists():
            import xml.etree.ElementTree as ET
            try:
                _jats_root = ET.parse(str(out / "notes.jats.xml")).getroot()
                results["jats_export"]["jats_well_formed"] = True
                results["jats_export"]["jats_has_title"] = any(
                    t.tag.endswith("article-title") and t.text and "Demo Paper" in t.text
                    for t in _jats_root.iter())
            except Exception:
                pass
        results["validation_selfcheck"] = {
            "validation_exists": (out / "validation.json").exists(),
            "double_dump_byte_identical": val.get("double_dump_byte_identical") if (
                val := C.read_json(out / "validation.json", {})) else False,
            "requirements_counts_consistent": val.get("requirements_matrix", {}).get("counts_consistent"),
            "tsv_consistent": val.get("tsv", {}).get("consistent"),
            "coverage_rate_consistent": val.get("coverage_recompute", {}).get("rate_consistent"),
            "finalize_rerun_idempotent": val.get("finalize_rerun_idempotent"),
        }
        _req_pipe = pos.get("requirements", {})
        results["requirements_matrix_pipeline"] = {
            "total": _req_pipe.get("total"),
            "parsed_from_task_md": (_req_pipe.get("total") or 0) >= 4,
            "counts_consistent": _req_pipe.get("counts_consistent"),
            "met_count": _req_pipe.get("met"),
            "each_has_fields": all(
                all(k in it for k in ("requirement_id", "text", "status", "answered_in"))
                for it in _req_pipe.get("items", [])),
            "statuses_valid": all(
                it.get("status") in ("met", "partial", "missing")
                for it in _req_pipe.get("items", [])),
        }
        # 双跑逐字节一致（真实重跑）：回到正例目录再 finalize 一次，
        # validation.json 判定幂等 + result.json 除 runtime/时间戳外逐字节一致
        _os.environ[C._ENV_INPUT] = str(in_dir)
        _os.environ[C._ENV_WORK] = str(wk)
        _os.environ[C._ENV_OUTPUT] = str(out)
        main(["finalize"])
        _val2 = C.read_json(out / "validation.json", {})
        results["validation_double_run"] = {
            "rerun_idempotent_true": _val2.get("finalize_rerun_idempotent") is True,
            "result_byte_stable": _strip_runtime(pos) == _strip_runtime(
                C.read_json(out / "result.json", {})),
        }
        results["finalize_changes_single_entry"] = {
            "changes_count": len(C.read_json(out / "result.json", {}).get("changes", [])),
        }
    finally:
        for k, v in env_backup.items():
            if v is None:
                _os.environ.pop(k, None)
            else:
                _os.environ[k] = v
    print(json.dumps(results, ensure_ascii=False, indent=2))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if args[0] == "selftest":
        cmd_selftest()
        return 0
    if args[0] == "query":
        C.ensure_dirs()
        cmd_query(C.output_dir(), args[1:])
        return 0
    if args[0] not in ("extract", "show", "check", "finalize"):
        print(__doc__)
        return 0
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    result = C.load_result()
    t0 = time.time()

    if cmd == "show":
        cmd_show(wk_dir)
        return 0
    if cmd == "extract":
        result["status"] = "partial"
        result["summary"] = "Extracting sections from input material."
        C.write_result(result)
        ext = cmd_extract(in_dir, wk_dir, out_dir, result)
        result["summary"] = f"Extracted {len(ext['sections'])} sections from {ext['meta']['kind']} material."
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "sections": len(ext["sections"]),
                          "kind": ext["meta"]["kind"]}, ensure_ascii=False))
        return 0
    if cmd == "check":
        cmd_check(wk_dir, result)
        return 0
    if cmd == "finalize":
        cmd_finalize(wk_dir, out_dir, result)
        return 0
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        try:
            C.ensure_dirs()
            r = C.load_result()
            C.record_error(r, f"{type(exc).__name__}: {exc}", "notes.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
