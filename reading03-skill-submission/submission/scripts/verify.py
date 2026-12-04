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
  S10 占位符守恒 — 译文使用 ⟪Pn⟫ 时先按 mask_map 回填再核验；缺失/多余占位符计 failure
  S11 source_hash — 译文条目携带的段级 sha256 与源段不一致计 failure（漏携带计 warning）
  S12 长度比     — 方向感知阈值（en2zh: 0.2–1.5；zh2en: 0.45–3.5），越界计 warning
  S13 hedge/否定 — 双语词表计数比对（hedge 差≥3、否定差≥4）计 warning（机械提示）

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
from pathlib import Path

import _common as C

_PLACEHOLDER_NOT_DONE = re.compile(r"〔待补:|〔未译:")
_PLACEHOLDER_UNSURE = re.compile(r"〔存疑:")

# --- v1.4.0：长度比与语气（hedge/否定）双语计数 -----------------------------
_HEDGE_EN_RE = re.compile(
    r"\b(?:may|might|could|would|possibly|likely|perhaps|probably|potentially|"
    r"approximately|roughly|about|suggest(?:s|ed|ing)?)\b", re.IGNORECASE)
_HEDGE_ZH_RE = re.compile(r"可能|也许|或许|大概|大约|约|似乎|潜在")
_NEG_EN_RE = re.compile(
    r"\b(?:no|not|none|neither|nor|never|without|unable|cannot|can't|couldn't|"
    r"don't|doesn't|absence|absent|lacks?|lacking|fail(?:s|ed|ure)?|impossible|"
    r"unlikely|except|non-)\b", re.IGNORECASE)
# 中文否定按多字词计，避免单字噪声：「不同」「理想情况下」的 不/无 不是否定。
# 未来 的 未 排除；无监督/无标签 的 无 与英文 un-/non- 前缀同样不计（对照口径）。
_NEG_ZH_RE = re.compile(r"没有|不会|不能|不可|不可能|无法|无需|不需要|不是|并非|"
                        r"不再|未能|未(?!来)|缺乏|缺少|失败|难以|从不|毫不")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")

_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b")
# S4/S5/S5b 的数字与单位核验核心在 _common.py（verify 与 finalize 共用同一份
# 量级缩放等价逻辑，见 C.missing_number_tokens / C.compute_unit_equivalence）：
#   S4  数字 token 整词比对 + 千分位归一化（10,000↔10000 不误报，水印 "2106"
#       中的 "10" 不掩盖 10,000→9,000，175B→176B 可捕获）；
#   S4  量级改写容忍（×10^k，k=±1..3）：4.5 million↔450 万、175 billion↔
#       1750 亿、110M↔0.11B、36M↔0.036B 合法；36M→360M 同后缀改数、
#       裸数字 36→360 必须捕获；
#   S5/S5b 单位后缀保留或精确换算（5 mg↔0.005 g、25 °C↔298.15 K 合法）。
_CITE_RE = re.compile(r"[\[［]\d+(?:\s*[-–,]\s*\d+)*[\]］]")
_FORMULA_NUM_RE = re.compile(r"[\(\（]\d+(?:\.\d+)?[\)\）]")

# --- 保护令牌（必须逐字保留） ----------------------------------------------
_URL_RE = re.compile(r"https?://[^\s\)\]\},;]+")
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\)\]\},;]+")
_EMAIL_RE = re.compile(
    r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b"
    r"|\{[^{}@\s][^{}@]*\}@[\w-]+\.[\w.-]{2,}\b"
)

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

# 术语出现判定的整词匹配缓存（v1.3.10：避免 "ODE" 子串命中 "models"/"decoders"）。
_TERM_OCCURRENCE_RE = {}


def _term_occurrence_re(source: str):
    """锁定术语在原文中的「整词」出现模式（允许末词复数 s/es）。

    v1.3.10：S7 术语一致率的出现判定此前用裸子串 `term in text`，
    短缩写（如 "ODE"）会命中 "models"/"decoders"/"code"/"nodes" 等无关英文词，
    导致这些段落被要求出现目标译名而误报术语不一致。现在按整词（词边界）匹配：
    "ODE" 只命中 "ODE"/"ODEs"/"ODE-Net"，不再命中 "models"；多词术语仍支持
    末词复数（"neural network" → "neural networks"）。
    """
    src = (source or "").strip()
    if src in _TERM_OCCURRENCE_RE:
        return _TERM_OCCURRENCE_RE[src]
    words = [re.escape(w) for w in src.split() if w]
    if not words:
        pat = re.compile(r"(?!)")
    else:
        words[-1] = words[-1] + r"(?:s|es)?"
        pat = re.compile(
            r"(?<![A-Za-z0-9])" + r"\s+".join(words) + r"(?![A-Za-z0-9])",
            re.IGNORECASE,
        )
    _TERM_OCCURRENCE_RE[src] = pat
    return pat


def _num_equal(a: str, b: str) -> bool:
    return C.num_equal(a, b)


def _cite_tokens(text: str) -> list:
    return _CITE_RE.findall(text or "")


def _formula_num_tokens(text: str) -> list:
    return _FORMULA_NUM_RE.findall(text or "")


def _norm_marker_text(text: str) -> str:
    """归一化引用/公式编号标记：去空白 + 全角括号/方括号 → 半角。

    v1.3.11：S6 此前只做去空白比较，未归一化全角/半角括号——中文译文常见
    「（2017）」「［16,17］」全角写法，与原文半角「(2017)」「[16,17]」语义等价，
    却被误判为 formula_numbers_missing / citations_missing。统一归一化后比较。
    """
    t = re.sub(r"\s+", "", text or "")
    return t.replace("［", "[").replace("］", "]").replace("（", "(").replace("）", ")")


def _protected_tokens(text: str) -> list:
    out = []
    for regex in (_URL_RE, _DOI_RE, _EMAIL_RE):
        for m in regex.finditer(text or ""):
            token = re.sub(r"[.,;:!?\"'（）)\]]+$", "", m.group(0))
            if token:
                out.append(token)
    return out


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


def _count_neg(text: str) -> int:
    return len(_NEG_RE.findall(text or ""))


def _hedge_counts(src: str, zh: str) -> tuple:
    """(src_hedge, zh_hedge) 双语 hedge 词计数（may/might/… vs 可能/也许/…）。"""
    return len(_HEDGE_EN_RE.findall(src or "")), len(_HEDGE_ZH_RE.findall(zh or ""))


def _neg_counts(src: str, zh: str) -> tuple:
    """(src_neg, zh_neg) 双语否定词计数（not/no/… vs 不/无/未/…，机械计数）。"""
    return len(_NEG_EN_RE.findall(src or "")), len(_NEG_ZH_RE.findall(zh or ""))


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
    # v1.3.6：核心逻辑移入 _common.compute_unit_equivalence，与 finalize 共用。
    unit_equiv_values, unit_notes = C.compute_unit_equivalence(src, zh)
    warnings.extend(unit_notes)

    # S4 数字（千分位归一化后按整词 token 比对：Decimal 数值相等才算保留；
    # 不再做任意子串包含，水印 "2106" 含 "10" 不会掩盖 10,000→9,000 的改数，
    # 175B→176B 这类紧凑数字也能被捕获，28.5↔28.4 照常捕获；
    # 单位等价换算的数值差由 S5b 记录，量级词改写（175 billion→1750 亿、
    # 4.5 million→450 万）不误报；v1.3.4：×10^k 缩放要求译文候选同样携带
    # 同类显式量级（单位后缀/量级词）；v1.3.5：同后缀缩放非法（36M↔0.036B
    # 合法；36M→360M 必须捕获；裸数字 36→360 照常捕获）；
    # v1.3.6：核心逻辑移入 _common.missing_number_tokens，与 finalize 共用）。
    missing_nums = C.missing_number_tokens(src, zh, unit_equiv_values=unit_equiv_values)
    if missing_nums:
        failures.append(f"numbers_missing={missing_nums[:5]}")

    # S4b 组间数值调换
    swaps = _swap_problems(src, zh)
    if swaps:
        failures.append(f"number_label_swap={swaps[:4]}")

    # S6 引用/公式编号（空格差异不误报，如 [1,2] 与 [1, 2] 等价）
    zh_marker_norm = _norm_marker_text(zh)
    missing_cites = [c for c in _cite_tokens(src) if _norm_marker_text(c) not in zh_marker_norm]
    if missing_cites:
        failures.append(f"citations_missing={missing_cites[:5]}")
    missing_fnum = [f for f in _formula_num_tokens(src) if _norm_marker_text(f) not in zh_marker_norm]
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

    # S12 长度比（v1.4.0，方向感知；疑似漏译/扩写 → warning，机械提示）：
    #  en→zh（原文以拉丁字母为主）：中文天然更紧凑，正常比 0.26–0.7，
    #    <0.2 或 >1.5 才警告（<0.45 对英译中会全线误报）；
    #  zh→en（原文含 CJK）：沿用 0.45–3.5 区间（Mahirus 口径的镜像）。
    #  过短段落（标题/图注 <40 字符）与公式/参考文献段不参与。
    if seg_type not in ("formula", "ref") and len(src) >= 40 and zh:
        ratio = len(zh) / len(src)
        src_cjk = len(_CJK_CHAR_RE.findall(src))
        lo, hi = (0.45, 3.5) if src_cjk > 0 else (0.2, 1.5)
        if ratio < lo or ratio > hi:
            warnings.append(f"length_ratio_off={ratio:.2f}")

    # S13 hedge/否定双语计数比对（v1.4.0；差值大 → warning，机械提示）：
    # hedge 差 ≥3、否定差 ≥4 才警告（中文否定字噪声大，阈值放宽；S9 已覆盖
    # 原文有否定而译文完全没有的场景）。
    if seg_type not in ("formula", "ref"):
        he, hz = _hedge_counts(src, zh)
        if abs(he - hz) >= 3:
            warnings.append(f"hedge_shift={he}->{hz}")
        ne, nz = _neg_counts(src, zh)
        if abs(ne - nz) >= 4:
            warnings.append(f"negation_shift={ne}->{nz}")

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
        occur_re = _term_occurrence_re(src_term)
        hits = 0
        consistent_hits = 0
        mismatches = []
        for s in segments:
            if s.get("type") in ("formula", "ref"):
                continue
            zh = C.translation_text(tid_map.get(s["id"]))
            # 尚未翻译的段落（无译文或待补/未译占位）不参与术语一致率判定：
            # S7 语义是「术语出现的每段*译文*内出现」，未译段没有译文可核对，
            # 不能计为术语不一致（否则部分翻译的文档会因未译段而全线误报）。
            if not zh or _PLACEHOLDER_NOT_DONE.search(zh):
                continue
            # v1.3.10：整词匹配，短缩写不再命中无关英文词的内部子串。
            if occur_re.search(s["text"]):
                hits += 1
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
    skipped_segments = []
    missing_hash_segments = []
    done_count, not_done_count = 0, 0
    basis_missing = []

    for s in segments:
        sid = s["id"]
        t = tid_map.get(sid)
        zh = C.translation_text(t)
        basis = (t.get("basis") or "").strip() if isinstance(t, dict) else ""
        entry_status = (t.get("status") or "").strip() if isinstance(t, dict) else ""
        has_translation = bool(zh)
        is_not_done = bool(_PLACEHOLDER_NOT_DONE.search(zh)) if zh else False

        # v1.4.0：显式跳过（status=skipped）豁免 no_translation 硬失败——不进
        # failed_segments、不压 fail_count（不逼 agent 重译已声明跳过的段落），
        # 但仍计未完成与覆盖率缺口（finalize 里如实记录）。
        if not has_translation and entry_status == "skipped":
            not_done_count += 1
            skipped_segments.append(sid)
            checks.append({"id": sid, "pass": True,
                           "failures": [], "warnings": ["explicit_skip"]})
            continue

        if not has_translation:
            not_done_count += 1
            failed_segments.append(sid)
            checks.append({"id": sid, "pass": False,
                           "failures": ["no_translation"], "warnings": []})
            failures += 1
            continue

        seg_type = s.get("type", "text")

        # v1.4.0：占位符回填。译文只要使用任意 ⟪Pn⟫（agent 走上遮蔽路径），
        # 就先按 mask_map 回填再核验，并对缺失/多余占位符计 failure；
        # 译文完全不使用占位符时走旧路径（译后 S4–S9 核验兜底，行为与 ≤1.3.11 一致）。
        missing_ph, unknown_ph = [], []
        if s.get("mask_map") and C.PH_RE.search(zh):
            zh, missing_ph, unknown_ph = C.unmask_translation(zh, s.get("mask_map"))

        chk = check_segment(s["text"], zh, seg_type, has_basis=bool(basis),
                            protected_extra=s.get("protected"))
        if missing_ph:
            chk["failures"].append(f"masked_token_missing={missing_ph[:5]}")
        if unknown_ph:
            chk["failures"].append(f"masked_token_unknown={unknown_ph[:5]}")

        # v1.4.0：段级 source_hash 账本。译文条目携带的 source_hash 与当前源段
        # 指纹不一致（翻译对象是另一段/旧版本）→ failure；未携带不压 warn_count，
        # 计入 verification.source_hash_missing（清单应逐段携带，旧流程兼容不硬失败）。
        seg_hash = s.get("source_hash") or ""
        entry_hash = (t.get("source_hash") or "").strip() if isinstance(t, dict) else ""
        if seg_hash:
            if entry_hash and entry_hash != seg_hash:
                chk["failures"].append("source_hash_mismatch")
            elif not entry_hash:
                missing_hash_segments.append(sid)

        # v1.4.1：masked_token_missing/unknown 与 source_hash_mismatch 是追加在
        # check_segment 返回之后的硬失败，必须重算 pass——否则只写入 checks[].failures
        # 却不进 fail_count/failed_segments，agent 按 failed_segments 重译时漏掉错段。
        chk["pass"] = not chk["failures"]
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
        "skipped": skipped_segments,
        "notes": ("缺口 = 无译文或机械核验未通过的段落；只有这些段全部补齐且 fail_count==0 "
                  "才允许 status=ok。显式 skipped 段落计入未完成但不计 fail。"),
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
        {"id": "S10", "name": "masked_placeholders_preserved", "checked": units_total,
         "passed": units_total - _count("masked_token_missing") - _count("masked_token_unknown"),
         "failed": _count("masked_token_missing") + _count("masked_token_unknown")},
        {"id": "S11", "name": "source_hash_ledger", "checked": units_total,
         "passed": units_total - _count("source_hash_mismatch"),
         "failed": _count("source_hash_mismatch"),
         "missing_hashes": len(missing_hash_segments)},
        {"id": "S12", "name": "length_ratio_review", "checked": units_total,
         "passed": units_total - _wcount("length_ratio_off"), "failed": 0},
        {"id": "S13", "name": "hedge_negation_shift_review", "checked": units_total,
         "passed": units_total - _wcount("hedge_shift") - _wcount("negation_shift"),
         "failed": 0},
    ]

    verification = {
        "checks": checks,
        "check_summary": check_summary,
        "fail_count": failures,
        "warn_count": warnings,
        "failed_segments": failed_segments,
        "skipped_segments": skipped_segments,
        "source_hash_missing": missing_hash_segments,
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
        "skipped_segments": skipped_segments,
        "source_hash_missing": missing_hash_segments,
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
