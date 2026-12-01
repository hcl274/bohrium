#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 译文机械核验（数字/单位/引用标记/公式编号/组间数值调换/保护令牌/术语一致性/译法依据/否定极性）。

读取：
  work/segments.json      原文段落单元
  work/glossary.json      术语表（locked 条目才有约束力）
  work/translations.json  agent 写的译文 {translations:[{id, zh|target, status, note, basis}]}

产出：
  work/verification.json  {checks, check_summary, fail_count, warn_count,
                           failed_segments, glossary_consistency, coverage,
                           basis_missing}
  output/result.json      更新 verification / coverage

核验只做"机械可判"的项，不评价译文是否通顺：
  S4  数字      — 原文每个数字 token 都出现在译文（防漏译/改数字）；千分位等写法归一化后按整词 token 比对（10,000↔10000 不误报，水印 "2106" 中的 "10" 不掩盖 10,000→9,000，175B→176B 可捕获）
  S4b 组间调换  — 同段出现 ≥2 个"标签+数值"对（Group A/B、Model 1/2 等）时，标签在译文中的后继数值不得与原文互换（跨组调换检测）
  S5  单位      — 原文"数字+单位"组合的单位后缀仍出现在译文（缺单位记 warning）
  S5b 单位等价  — 缺单位后缀时用精确换算（fractions/Decimal 标度、°C↔K 偏移）验证是否为等价换算；等价则记 unit_converted_equivalent 提示而非误报
  S6  引用/公式编号 — [N]、(N) 标记保留
  S6b 保护令牌  — URL / DOI / 邮箱逐字保留，缺失计 failure
  S7  术语      — locked 术语的目标译名在同一段译文内出现（逐段映射；公式/参考文献段原文保留，不参与判定）
  S8  译法依据  — 非公式/参考文献段必须有 basis 或存疑标记，否则记 warning
  S9  否定极性  — 原文含否定词而译文完全无否定词时记 warning（机械可判的极性提示，不评语义）

占位符语义（与 SKILL.md 一致）：
  〔待补:…〕未做 / 〔未译:…〕脚本占位 → 计入未完成（fail coverage）
  〔存疑:…〕已译但不确信 → 通过但记 warning

用法：python3 verify.py [run]
"""

from __future__ import annotations

import json
import re
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

import _common as C

_PLACEHOLDER_NOT_DONE = re.compile(r"〔待补:|〔未译:")
_PLACEHOLDER_UNSURE = re.compile(r"〔存疑:")

_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b")
# S4 整词数字 token：千分位分组整体捕获（10,000 是一个 token 而非 "10"；
# 逗号后可带空格："56, 355" 也是同一组；纯空格序列不按分组合并，
# 避免表格单元格 "20 20 100 128" 被误并），紧贴字母的紧凑数字
# （175B 的 175）也按 token 提取，避免 \b 边界漏报。
_NUM_TOKEN_RE = re.compile(
    r"\d{1,3}(?:,\s*\d{3})+(?:\.\d+)?(?:[eE][+-]?\d+)?"
    r"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
)
# 量级词：175 billion -> 1750 亿 这类合法改写，数值按 ×10^k 缩放后视为保留
# （v1.3.4 起实际判定走 _has_scale_word_after：中文量级词允许黏连"亿参数"，
#  且缩放要求译文候选同样带同类显式量级；本正则保留供向后兼容引用。）
_MAG_AFTER_RE = re.compile(
    r"^\s*(?:billions?|trillions?|millions?|thousands?|hundreds?|"
    r"亿|万|兆|千|百|十)\b",
    re.IGNORECASE,
)
# 复合单位放前面，避免被单字符单位（如 m、s）提前截断；补裸 C（摄氏）与常见复合单位。
_UNIT_PATTERN = (
    r"\b\d+(?:\.\d+)?\s*(?:"
    r"m/s|km/h|g/L|mg/L|mol/L|kW·h|kWh|W/m2|W/m²|J/kg|N·m|mPa·s|mm/s|cm/s|"
    r"%|mm|cm|nm|μm|µm|km|s|ms|min|h|kg|g|mg|μg|µg|mol|mM|μM|µm|mL|L|°C|C|K|"
    r"Hz|kHz|MHz|GHz|eV|keV|MeV|GeV|Pa|kPa|MPa|V|mV|A|mA|W|kW|N|J|M|G|T|bit|byte|B"
    r")\b"
)
_UNIT_RE = re.compile(_UNIT_PATTERN, re.IGNORECASE)
_CITE_RE = re.compile(r"\[\d+(?:\s*[-–,]\s*\d+)*\]")
_FORMULA_NUM_RE = re.compile(r"[\(\（]\d+(?:\.\d+)?[\)\）]")

# --- 保护令牌（必须逐字保留） ----------------------------------------------
_URL_RE = re.compile(r"https?://[^\s\)\]\},;]+")
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\)\]\},;]+")
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")

# --- 组间数值调换：标签 + 紧随数值（英文标签 + 中文组标签） ---------------------
_SWAP_LABEL_RE = re.compile(
    r"\b(Group|Model|Method|Approach|Dataset|Condition|Arm|Cohort|Scenario|Trial|"
    r"Class|Type|Stage|Panel|Case|Scheme|Algorithm|Equation|Eq\.?|Figure|Fig\.?|Table)"
    r"\s+[A-Za-z0-9]{0,3}\b"
    r"|(?:对照组|实验组|干预组|安慰剂组|甲组|乙组|丙组|[AB]\s*组|模型\s*[一二三四五\d]|方法\s*[一二三四五\dAB])",
    re.IGNORECASE,
)

# --- 否定极性（英文词边界 + 中文否定字，纯机械提示） -------------------------
_NEG_RE = re.compile(
    r"\b(no|not|none|neither|nor|never|without|unable|cannot|can't|couldn't|don't|doesn't|"
    r"absence|absent|lacks?|lacking|fail(?:s|ed|ure)?|impossible|unlikely|except|non-)\b|"
    r"(不|无|未|非|没|缺乏|失败|无法|不能|难以)",
    re.IGNORECASE,
)

# --- 单位换算基数表（value * base[unit] = SI 基准值；m 族与 M 族大小写敏感） ---
_UNIT_BASE = {
    # mass
    "kg": Decimal("1e3"), "g": Decimal("1"), "mg": Decimal("1e-3"),
    "μg": Decimal("1e-6"), "µg": Decimal("1e-6"),
    # volume
    "L": Decimal("1"), "mL": Decimal("1e-3"),
    # length
    "km": Decimal("1e3"), "m": Decimal("1"), "cm": Decimal("1e-2"),
    "mm": Decimal("1e-3"), "μm": Decimal("1e-6"), "µm": Decimal("1e-6"),
    "nm": Decimal("1e-9"),
    # time
    "h": Decimal("3600"), "min": Decimal("60"), "s": Decimal("1"),
    "ms": Decimal("1e-3"),
    # amount
    "mol": Decimal("1"), "mM": Decimal("1e-3"),
    "M": Decimal("1"), "μM": Decimal("1e-6"), "µM": Decimal("1e-6"),
    # electric / energy / pressure / frequency
    "Hz": Decimal("1"), "kHz": Decimal("1e3"), "MHz": Decimal("1e6"), "GHz": Decimal("1e9"),
    "eV": Decimal("1"), "keV": Decimal("1e3"), "MeV": Decimal("1e6"), "GeV": Decimal("1e9"),
    "Pa": Decimal("1"), "kPa": Decimal("1e3"), "MPa": Decimal("1e6"),
    "V": Decimal("1"), "mV": Decimal("1e-3"), "kV": Decimal("1e3"),
    "A": Decimal("1"), "mA": Decimal("1e-3"),
    "W": Decimal("1"), "mW": Decimal("1e-3"), "kW": Decimal("1e3"),
    "J": Decimal("1"), "kJ": Decimal("1e3"),
    # temperature (handled by offset, not scale)
    "°C": None, "C": None, "K": None,
}


def _num_tokens(text: str) -> list:
    return [m.group(0) for m in _NUM_TOKEN_RE.finditer(text or "")]


def _num_tokens_with_pos(text: str) -> list:
    return [(m.group(0), m.end()) for m in _NUM_TOKEN_RE.finditer(text or "")]


def _num_tokens_with_ctx(text: str) -> list:
    """Number tokens plus their right-side context (value, after_text).

    after_text = 数字后的原文，供量级改写核验判断该数字是否同样携带
    显式量级（单位后缀字母 B/K/M/G 或量级词 billion/亿…），
    防止 "110M" 经 ×10^-2 缩放宽到裸数字 "1.1"（SQuAD 1.1 的版本号）。
    """
    return [(m.group(0), (text or "")[m.end():]) for m in _NUM_TOKEN_RE.finditer(text or "")]


_SCALE_WORD_CJK = ("亿", "万", "兆", "千", "百", "十")
# 紧凑单位后缀字母的 10 的幂（K=1e3、M=1e6、G/B=1e9、T=1e12）：
# ×10^k 缩放必须被「不同量级后缀」以 ×10^-k 抵消（真实值不变）才合法。
_SUFFIX_MAG = {"K": 3, "M": 6, "G": 9, "B": 9, "T": 12}


def _has_scale_word_after(after: str) -> bool:
    """数字右侧是否紧跟量级词（billion/trillion/… 或 亿/万/兆/千/百/十）。

    英文量级词要求词边界；中文量级词允许直接黏连（"1750 亿参数" 的 亿）。
    """
    a = (after or "").lstrip()
    for w in _SCALE_WORD_CJK:
        if a.startswith(w):
            return True
    return bool(re.match(
        r"^\s*(billions?|trillions?|millions?|thousands?|hundreds?)\b",
        after or "", re.IGNORECASE))


def _norm_num_text(text: str) -> str:
    """Remove thousands separators so 1,234 / 56, 355 == 1234 / 56355.

    只处理「逗号（可带空格）」分组；纯空格序列（表格单元格 "20 20 100"、
    小数后跟整数 "0.8 338"）不合并，避免把相邻独立数值并成一个 token。
    """
    return re.sub(r"(?<=\d),\s*(?=\d{3}(?:\D|$))", "", text or "")


def _num_token_set(text: str) -> set:
    """Whole numeric tokens of `text` (thousands separators normalized).

    整词集合而非任意子串：水印 "2106" 中的 "10" 不再是 token，
    10,000→9,000 这种改数不会被 "2106" 里恰好出现的 "10" 掩盖。
    """
    norm = _norm_num_text(text or "")
    return {_norm_num_text(m.group(0)) for m in _NUM_TOKEN_RE.finditer(norm)}


def _scaled_in(value: str, zh_ctx: list, kind: str, src_suffix: str | None = None) -> bool:
    """value ×10^k（k=±1..3）是否在译文数字集合中（量级词改写容忍）。

    v1.3.4 起收紧：缩放只在「译文候选数字与原文数字携带同类显式量级」时成立——
      kind == "unit"：原文数字紧贴单位后缀字母（110M 的 M），候选也必须紧贴
                      B/K/M/G 后缀（110M ↔ 0.11B 合法；110M ↔ 1.1 裸数字不合法，
                      不再被 "SQuAD 1.1" 的版本号 1.1 放行）；
      kind == "word"：原文数字后带量级词（175 billion），候选也必须后带量级词
                      （175 billion ↔ 1750 亿 合法）；
    裸数字之间不做任何缩放（只按精确相等比较），避免 1000→1 之类改数被漏报。

    v1.3.5 再收紧（同后缀逃逸）：kind == "unit" 时数值 ×10^k 必须被候选后缀的
    量级差 ×10^-k 抵消（真实值不变）——36M ↔ 0.036B（×10^-3 数值、M→B ×10^3
    量级）合法；36M → 360M（×10 数值、后缀仍是 M）非法，必须捕获。
    """
    try:
        v = Decimal(value)
    except InvalidOperation:
        return False
    for k in (1, 2, 3, -1, -2, -3):
        try:
            scaled = str(v.scaleb(k))
        except Exception:  # noqa: BLE001
            continue
        for w, after in zh_ctx:
            if not _num_equal(scaled, w):
                continue
            if kind == "unit":
                letter = (after or "").lstrip()[:1]
                if letter in _SUFFIX_MAG and src_suffix in _SUFFIX_MAG:
                    if _SUFFIX_MAG[letter] - _SUFFIX_MAG[src_suffix] == -k:
                        return True
            elif kind == "word":
                if _has_scale_word_after(after):
                    return True
    return False


def _unit_tokens(text: str) -> list:
    return [m.group(0) for m in _UNIT_RE.finditer(text or "")]


def _cite_tokens(text: str) -> list:
    return _CITE_RE.findall(text or "")


def _formula_num_tokens(text: str) -> list:
    return _FORMULA_NUM_RE.findall(text or "")


def _protected_tokens(text: str) -> list:
    out = []
    for regex in (_URL_RE, _DOI_RE, _EMAIL_RE):
        for m in regex.finditer(text or ""):
            token = re.sub(r"[.,;:!?\"'（）)\]]+$", "", m.group(0))
            if token:
                out.append(token)
    return out


def _num_equal(a: str, b: str) -> bool:
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return a == b


# ---------------------------------------------------------------------------
# S4b 组间数值调换
# ---------------------------------------------------------------------------

def _swap_pairs(text: str) -> list:
    """标签 + 数值对，如 'Group A achieves 12.4%' -> {label:'Group A', number:'12.4'}.

    数值允许与标签间隔至多约 4 个短词（且在句内、距离 16 字符以内），避免把
    'Table 1: ablation results in 4.2%' 这类表号误当数值对。
    """
    pairs = []
    for m in _SWAP_LABEL_RE.finditer(text or ""):
        label = m.group(0)
        tail = text[m.end():m.end() + 80]
        # 句界切分：小数点不是句号——只有"句点+空白+大写"才算句子结束。
        frag = re.split(r"[?!。！？;；]|\.(?=\s+[A-Z])", tail, maxsplit=1)[0]
        nm = re.match(r"\s*[:：,，=]?\s*(?:(?:[\w%]{1,20}\s+){0,4})?(\d+(?:\.\d+)?)", frag)
        if nm and nm.start(1) <= 16:
            pairs.append({"label": label, "number": nm.group(1)})
    return pairs


def _swap_problems(src: str, zh: str) -> list:
    pairs = _swap_pairs(src)
    if len(pairs) < 2:
        return []
    labels_in_zh = [p for p in pairs if p["label"] in zh]
    if len(labels_in_zh) < 2:
        return []
    # 各标签在 zh 中的全部出现位置，用于截断窗口（防止窗口越过下一个标签）
    positions = []
    for p in pairs:
        for m in re.finditer(re.escape(p["label"]), zh):
            positions.append(m.start())
    positions.sort()
    problems = []
    for p in pairs:
        if p["label"] not in zh:
            continue
        for m in re.finditer(re.escape(p["label"]), zh):
            start = m.end()
            next_start = None
            for pos in positions:
                if pos > start:
                    next_start = pos
                    break
            end = min(start + 30, next_start if next_start is not None else start + 30)
            window = zh[start:end]
            wnums = _NUM_RE.findall(window)
            if not wnums:
                continue
            own_present = any(_num_equal(w, p["number"]) for w in wnums)
            other_present = any(
                _num_equal(w, q["number"]) for q in pairs for w in wnums)
            if not own_present and other_present:
                problems.append(f"{p['label']}:{p['number']}->{wnums[0]}")
            break
    return problems


# ---------------------------------------------------------------------------
# S5b 单位等价换算（避免"5 mg ↔ 0.005 g"这类合法换算被误报）
# ---------------------------------------------------------------------------

def _decimal(text: str):
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _unit_equivalent(src_value: str, src_unit: str, zh_text: str) -> bool:
    base1 = _UNIT_BASE.get(src_unit)
    v1 = _decimal(src_value)
    if v1 is None:
        return False
    if base1 is not None:  # scale equivalence
        for m in _UNIT_RE.finditer(zh_text or ""):
            parts = m.group(0).split()
            if len(parts) < 2:
                continue
            v2 = _decimal(parts[0])
            u2 = parts[-1]
            base2 = _UNIT_BASE.get(u2)
            if v2 is None or base2 is None or base1 is None:
                continue
            try:
                if v1 * base1 == v2 * base2:
                    return True
            except Exception:  # noqa: BLE001
                continue
    # offset equivalence: °C <-> K（273.15）
    if src_unit in ("°C", "C", "K"):
        for m in re.finditer(r"\b\d+(?:\.\d+)?\s*(?:°C|K|C)\b", zh_text or ""):
            parts = m.group(0).split()
            if len(parts) < 2:
                continue
            v2 = _decimal(parts[0])
            if v2 is None:
                continue
            try:
                if src_unit == "K":
                    if v1 - Decimal("273.15") == v2:
                        return True
                else:
                    if v1 + Decimal("273.15") == v2:
                        return True
            except Exception:  # noqa: BLE001
                continue
    return False


def _count_neg(text: str) -> int:
    return len(_NEG_RE.findall(text or ""))


# ---------------------------------------------------------------------------
# Per-segment check
# ---------------------------------------------------------------------------

def check_segment(src: str, zh: str, seg_type: str = "text", has_basis: bool = False,
                  protected_extra=None) -> dict:
    """Mechanical checks for one segment. Returns {pass, failures, warnings}."""
    failures, warnings = [], []
    src, zh = src or "", zh or ""

    # S5/S5b 单位（等价换算不误报）——先算，S4 排除等价换算的数值，
    # 保证 "5 mg ↔ 0.005 g"、"25 °C ↔ 298.15 K" 这类合法换算不被 S4 误报。
    unit_equiv_values = set()
    for u in _unit_tokens(src):
        suffix = u.split()[-1]
        if suffix.lower() in zh.lower():
            continue
        src_value = re.match(r"\d+(?:\.\d+)?", u)
        value = src_value.group(0) if src_value else ""
        if value and _unit_equivalent(value, suffix, zh):
            unit_equiv_values.add(_norm_num_text(value))
            warnings.append(f"unit_converted_equivalent={u}")
        else:
            warnings.append(f"unit_unverified={u}")

    # S4 数字（千分位归一化后按整词 token 比对：Decimal 数值相等才算保留；
    # 不再做任意子串包含，水印 "2106" 含 "10" 不会掩盖 10,000→9,000 的改数，
    # 175B→176B 这类紧凑数字也能被捕获，28.5↔28.4 照常捕获；
    # 单位等价换算的数值差由 S5b 记录，量级词改写（175 billion→1750 亿）不误报；
    # v1.3.4：×10^k 缩放要求译文候选同样携带同类显式量级（单位后缀/量级词），
    # 单位后缀数字不得经缩放匹配裸数字（110M→120M 不再被 "SQuAD 1.1" 放行）；
    # v1.3.5：同后缀缩放非法——单位后缀数字 ×10^k 必须由「不同量级后缀」抵消
    # （36M↔0.036B 合法；36M→360M 同后缀改数必须捕获；裸数字 36→360 照常捕获））
    zh_num_set = _num_token_set(zh)
    zh_num_ctx = _num_tokens_with_ctx(zh)
    missing_nums = []
    for tok, end in _num_tokens_with_pos(src):
        tn = _norm_num_text(tok)
        if tn in unit_equiv_values:
            continue
        if any(_num_equal(tn, w) for w in zh_num_set):
            continue
        mag_after = bool(_has_scale_word_after(src[end:]))
        mag_attached = end < len(src) and src[end] in "BKMG"
        if mag_after or mag_attached:
            kind = "unit" if mag_attached else "word"
            src_suffix = src[end] if mag_attached else None
            if _scaled_in(tn, zh_num_ctx, kind, src_suffix=src_suffix):
                continue
        missing_nums.append(tok)
    if missing_nums:
        failures.append(f"numbers_missing={missing_nums[:5]}")

    # S4b 组间数值调换
    swaps = _swap_problems(src, zh)
    if swaps:
        failures.append(f"number_label_swap={swaps[:4]}")

    # S6 引用/公式编号（空格差异不误报，如 [1,2] 与 [1, 2] 等价）
    zh_cite_norm = re.sub(r"\s+", "", zh)
    missing_cites = [c for c in _cite_tokens(src) if re.sub(r"\s+", "", c) not in zh_cite_norm]
    if missing_cites:
        failures.append(f"citations_missing={missing_cites[:5]}")
    missing_fnum = [f for f in _formula_num_tokens(src) if re.sub(r"\s+", "", f) not in zh_cite_norm]
    if missing_fnum:
        failures.append(f"formula_numbers_missing={missing_fnum[:5]}")

    # S6b 保护令牌（URL/DOI/邮箱逐字保留）
    protected = set(_protected_tokens(src))
    if protected_extra:
        protected.update(str(x) for x in protected_extra if isinstance(x, str) and x)
    missing_prot = [p for p in sorted(protected) if p not in zh]
    if missing_prot:
        failures.append(f"protected_token_missing={missing_prot[:4]}")

    # S8 译法依据
    if seg_type not in ("formula", "ref") and not has_basis:
        warnings.append("basis_missing")

    # S9 否定极性（机械提示；公式/参考文献段原文保留，不参与）
    if seg_type not in ("formula", "ref") and _count_neg(src) > 0 and _count_neg(zh) == 0:
        warnings.append("negation_unverified")

    if _PLACEHOLDER_UNSURE.search(zh):
        warnings.append("translation_uncertain")

    return {
        "pass": not failures,
        "failures": failures,
        "warnings": warnings,
    }


def check_glossary_consistency(segments: list, tid_map: dict, glossary: list) -> dict:
    """逐段映射校验 locked 术语：术语出现的段落，其译文必须含目标译名。

    公式/参考文献段按约定保留原文（zh=原文），不参与术语判定，避免误报。
    """
    locked = [g for g in glossary if g.get("status") == "locked" and g.get("target")]
    if not locked:
        return {"total": 0, "consistent": 0, "ratio": None, "checked_terms": []}
    rows = []
    for g in locked:
        src_term, tgt = g["source"], g["target"]
        tgt_low = tgt.lower()
        hits = 0
        consistent_hits = 0
        mismatches = []
        for s in segments:
            if s.get("type") in ("formula", "ref"):
                continue
            if src_term.lower() in s["text"].lower():
                hits += 1
                zh = C.translation_text(tid_map.get(s["id"]))
                # 大小写不敏感：句首 "Machine learning" 与目标 "machine learning" 等价
                if tgt_low in zh.lower():
                    consistent_hits += 1
                else:
                    mismatches.append(s["id"])
        rows.append({
            "source": src_term, "target": tgt,
            "src_hits": hits, "consistent_hits": consistent_hits,
            "consistent": consistent_hits == hits if hits else True,
            "mismatch_segments": mismatches[:5],
        })
    consistent_count = sum(1 for r in rows if r["consistent"])
    return {
        "total": len(rows),
        "consistent": consistent_count,
        "ratio": round(consistent_count / len(rows), 3) if rows else None,
        "checked_terms": rows,
    }


def main(argv=None):
    C.ensure_dirs()
    wk_dir, out_dir = C.work_dir(), C.output_dir()
    result = C.load_result()
    t0 = time.time()

    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    glossary_data = C.read_json(wk_dir / "glossary.json", {})
    glossary = glossary_data.get("glossary", [])
    translations_data = C.read_json(wk_dir / "translations.json", {})
    translations = translations_data.get("translations", [])

    tid_map = {t.get("id"): t for t in translations if isinstance(t, dict)}
    checks = []
    failures, warnings = 0, 0
    failed_segments = []
    done_count, not_done_count = 0, 0
    basis_missing = []

    for s in segments:
        sid = s["id"]
        t = tid_map.get(sid)
        zh = C.translation_text(t)
        basis = (t.get("basis") or "").strip() if isinstance(t, dict) else ""
        has_translation = bool(zh)
        is_not_done = bool(_PLACEHOLDER_NOT_DONE.search(zh)) if zh else False

        if not has_translation:
            not_done_count += 1
            failed_segments.append(sid)
            checks.append({"id": sid, "pass": False,
                           "failures": ["no_translation"], "warnings": []})
            failures += 1
            continue

        seg_type = s.get("type", "text")
        chk = check_segment(s["text"], zh, seg_type, has_basis=bool(basis),
                            protected_extra=s.get("protected"))
        checks.append({"id": sid, "pass": chk["pass"],
                       "failures": chk["failures"], "warnings": chk["warnings"]})
        if is_not_done:
            not_done_count += 1
            failed_segments.append(sid)
            failures += 1
        elif not chk["pass"]:
            failed_segments.append(sid)
            failures += 1
        else:
            done_count += 1
        if "basis_missing" in chk["warnings"]:
            basis_missing.append(sid)
        warnings += len(chk["warnings"])

    units_total = len(segments)
    coverage_rate = round(done_count / units_total, 3) if units_total else None
    coverage = {
        "units_total": units_total,
        "units_translated": done_count,
        "units_not_done": not_done_count,
        "coverage_rate": coverage_rate,
        # 规范化契约字段：分母 / 已完成 / 比率 / 缺口 / 说明
        "required": units_total,
        "done": done_count,
        "rate": coverage_rate,
        "missing": failed_segments,
        "notes": "缺口 = 无译文或机械核验未通过的段落；只有这些段全部补齐且 fail_count==0 才允许 status=ok。",
    }
    glossary_consistency = check_glossary_consistency(segments, tid_map, glossary)

    # 命名检查汇总（与 SKILL.md 的 S4–S9 自检表互相引用）
    def _count(prefix: str) -> int:
        return sum(1 for c in checks for f in c.get("failures", [])
                   if f == prefix or f.startswith(prefix + "="))

    def _wcount(prefix: str) -> int:
        return sum(1 for c in checks for w in c.get("warnings", [])
                   if w == prefix or w.startswith(prefix + "="))

    check_summary = [
        {"id": "S4", "name": "numbers_preserved", "checked": units_total,
         "passed": units_total - _count("numbers_missing"), "failed": _count("numbers_missing")},
        {"id": "S4b", "name": "number_label_swap", "checked": units_total,
         "passed": units_total - _count("number_label_swap"), "failed": _count("number_label_swap")},
        {"id": "S5", "name": "units_verified_or_equivalent", "checked": units_total,
         "passed": units_total - _wcount("unit_unverified"), "failed": 0},
        {"id": "S5b", "name": "unit_converted_equivalent_review", "checked": units_total,
         "passed": units_total, "failed": 0},
        {"id": "S6", "name": "citations_and_formula_numbers_preserved", "checked": units_total,
         "passed": units_total - _count("citations_missing") - _count("formula_numbers_missing"),
         "failed": _count("citations_missing") + _count("formula_numbers_missing")},
        {"id": "S6b", "name": "protected_tokens_preserved", "checked": units_total,
         "passed": units_total - _count("protected_token_missing"), "failed": _count("protected_token_missing")},
        {"id": "S7", "name": "glossary_consistency",
         "checked": glossary_consistency.get("total", 0),
         "passed": glossary_consistency.get("consistent", 0),
         "failed": glossary_consistency.get("total", 0) - glossary_consistency.get("consistent", 0)},
        {"id": "S8", "name": "basis_present", "checked": units_total,
         "passed": units_total - len(basis_missing), "failed": len(basis_missing)},
        {"id": "S9", "name": "negation_polarity_review", "checked": units_total,
         "passed": units_total - _wcount("negation_unverified"), "failed": 0},
    ]

    verification = {
        "checks": checks,
        "check_summary": check_summary,
        "fail_count": failures,
        "warn_count": warnings,
        "failed_segments": failed_segments,
        "glossary_consistency": glossary_consistency,
        "coverage": coverage,
        "basis_missing": basis_missing,
    }
    C.write_json(wk_dir / "verification.json", verification)

    result["verification"] = {
        "checks": checks,
        "check_summary": check_summary,
        "fail_count": failures,
        "warn_count": warnings,
        "basis_missing": basis_missing,
        "glossary_consistency": glossary_consistency,
    }
    result["coverage"] = coverage
    result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
    # do not set final status here; finalize.py decides ok vs partial.
    C.write_result(result)

    print(json.dumps({
        "units_total": units_total, "units_translated": done_count,
        "fail_count": failures, "warn_count": warnings,
        "failed_segments": failed_segments[:20],
        "glossary_ratio": glossary_consistency.get("ratio"),
        "basis_missing": len(basis_missing),
    }, ensure_ascii=False))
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "verify.crash")
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
