#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 译文机械核验（数字/单位/引用标记/公式编号/术语一致性/译法依据）。

读取：
  work/segments.json      原文段落单元
  work/glossary.json      术语表（locked 条目才有约束力）
  work/translations.json  agent 写的译文 {translations:[{id, zh, status, note, basis}]}

产出：
  work/verification.json  {checks, check_summary, fail_count, warn_count,
                           failed_segments, glossary_consistency, coverage,
                           basis_missing}
  output/result.json      更新 verification / coverage

核验只做"机械可判"的项，不评价译文是否通顺：
  S4 数字    — 原文每个数字 token 都出现在译文（防漏译/改数字）
  S5 单位    — 原文"数字+单位"组合的单位后缀仍出现在译文（缺单位记 warning）
  S6 引用/公式编号 — [N]、(N) 标记保留
  S7 术语    — locked 术语的目标译名在同一段译文内出现（逐段映射）
  S8 译法依据 — 非公式/参考文献段必须有 basis 或存疑标记，否则记 warning

占位符语义（与 SKILL.md 一致）：
  〔待补:…〕未做 / 〔未译:…〕脚本占位 → 计入未完成（fail coverage）
  〔存疑:…〕已译但不确信 → 通过但记 warning

用法：python3 verify.py [run]
"""

from __future__ import annotations

import json
from collections import Counter
import unicodedata
import re
import sys
import time
from pathlib import Path

import _common as C

_PLACEHOLDER_NOT_DONE = re.compile(r"〔待补:|〔未译:")
_PLACEHOLDER_UNSURE = re.compile(r"〔存疑:")

_NUM_RE = re.compile(r"(?<![\d.])[+−-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+−-]?\d+)?(?![\d.]\d)")
# 复合单位放前面，避免被单字符单位（如 m、s）提前截断；补裸 C（摄氏）与常见复合单位。
_UNIT_PATTERN = (
    r"(?<!\d)[+−-]?\d+(?:\.\d+)?\s*(?:"
    r"m/s|km/h|g/L|mg/L|mol/L|kW·h|kWh|W/m2|W/m²|J/kg|N·m|mPa·s|mm/s|cm/s|"
    r"%|mm|cm|nm|μm|µm|km|s|ms|min|h|kg|g|mg|μg|µg|mol|mM|μM|µm|mL|L|°C|C|K|"
    r"Hz|kHz|MHz|GHz|eV|keV|MeV|GeV|Pa|kPa|MPa|V|mV|A|mA|W|kW|N|J|M|G|T|bit|byte|B"
    r")(?![A-Za-z])"
)
_UNIT_RE = re.compile(_UNIT_PATTERN, re.IGNORECASE)
_CITE_RE = re.compile(r"\[\d+(?:\s*[-–,]\s*\d+)*\]")
_FORMULA_NUM_RE = re.compile(r"[\(\（]\d+(?:\.\d+)?[\)\）]")


def _num_tokens(text: str) -> list:
    return [token.replace("−", "-").replace(",", "")
            for token in _NUM_RE.findall(unicodedata.normalize("NFKC", text or ""))]


def _unit_tokens(text: str) -> list:
    return [m.group(0) for m in _UNIT_RE.finditer(unicodedata.normalize("NFKC", text or ""))]


def _cite_tokens(text: str) -> list:
    return _CITE_RE.findall(text or "")


def _formula_num_tokens(text: str) -> list:
    return _FORMULA_NUM_RE.findall(text or "")


def check_segment(src: str, zh: str, seg_type: str = "text", has_basis: bool = False) -> dict:
    """Mechanical checks for one segment. Returns {pass, failures, warnings}."""
    failures, warnings = [], []
    src, zh = src or "", zh or ""

    source_numbers, translated_numbers = Counter(_num_tokens(src)), Counter(_num_tokens(zh))
    missing_nums = list((source_numbers - translated_numbers).elements())
    extra_nums = list((translated_numbers - source_numbers).elements())
    if missing_nums:
        failures.append(f"numbers_missing={missing_nums[:5]}")
    if extra_nums:
        failures.append(f"numbers_added={extra_nums[:5]}")

    def quantities(text):
        return Counter(re.sub(r"\s+", "", token).replace("−", "-")
                       for token in _unit_tokens(text))

    source_units, translated_units = quantities(src), quantities(zh)
    missing_units = source_units - translated_units
    extra_units = translated_units - source_units
    for quantity in missing_units:
        # Different visible units on the same number are mechanically wrong.
        # A unit written out in Chinese instead needs contextual review.
        quantity_value = _num_tokens(quantity)
        if any(_num_tokens(extra) == quantity_value for extra in extra_units):
            failures.append(f"unit_mismatch={quantity}")
        else:
            warnings.append(f"unit_unverified={quantity}")

    missing_cites = list((Counter(_cite_tokens(src)) - Counter(_cite_tokens(zh))).elements())
    if missing_cites:
        failures.append(f"citations_missing={missing_cites[:5]}")

    missing_fnum = list((Counter(_formula_num_tokens(src)) - Counter(_formula_num_tokens(zh))).elements())
    if missing_fnum:
        failures.append(f"formula_numbers_missing={missing_fnum[:5]}")

    # 可核验性：非公式/参考文献的段落必须写"译法依据"，否则无法复核译法。
    if seg_type not in ("formula", "ref") and not has_basis:
        warnings.append("basis_missing")

    if _PLACEHOLDER_UNSURE.search(zh):
        warnings.append("translation_uncertain")

    return {
        "pass": not failures,
        "failures": failures,
        "warnings": warnings,
    }


def check_glossary_consistency(segments: list, tid_map: dict, glossary: list) -> dict:
    """逐段映射校验 locked 术语：术语出现的段落，其译文必须含目标译名。

    不再用"全篇目标词出现次数 >= 源词出现次数"的宽松口径（那会放过错位译名）。
    """
    locked = [g for g in glossary if g.get("status") == "locked" and g.get("target")]
    if not locked:
        return {"total": 0, "consistent": 0, "ratio": None, "checked_terms": []}
    rows = []
    for g in locked:
        src_term, tgt = g["source"], g["target"]
        hits = 0
        consistent_hits = 0
        mismatches = []
        for s in segments:
            if src_term.lower() in s["text"].lower():
                hits += 1
                t = tid_map.get(s["id"], {})
                zh = (t.get("zh") or "") if isinstance(t, dict) else ""
                if tgt in zh:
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


def verify_current(segments, translations, glossary):
    """Check the current editable values for both verify and finalize."""
    tid_map = {t.get("id"): t for t in translations if isinstance(t, dict)}
    checks = []
    failures, warnings = 0, 0
    ids = Counter(t.get("id") for t in translations if isinstance(t, dict)
                  and isinstance(t.get("id"), str))
    failed_segments = []
    done_count, not_done_count = 0, 0
    basis_missing = []

    for s in segments:
        sid = s["id"]
        t = tid_map.get(sid)
        zh = (t.get("zh") or "") if isinstance(t, dict) else ""
        basis = (t.get("basis") or "").strip() if isinstance(t, dict) else ""
        has_translation = bool(zh.strip())
        is_not_done = bool(_PLACEHOLDER_NOT_DONE.search(zh)) if zh else False

        if not has_translation:
            not_done_count += 1
            failed_segments.append(sid)
            checks.append({"id": sid, "pass": False,
                           "failures": ["no_translation"], "warnings": []})
            failures += 1
            continue

        seg_type = s.get("type", "text")
        chk = check_segment(s["text"], zh, seg_type, has_basis=bool(basis))
        if ids[sid] > 1:
            chk["pass"] = False
            chk["failures"].append("duplicate_translation_id")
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

    # 命名检查汇总（与 SKILL.md 的 S4–S8 自检表互相引用）
    def count_affected(*prefixes):
        return sum(any(measure.partition("=")[0] in prefixes
                       for measure in check["failures"] + check["warnings"])
                   for check in checks)

    unit_failures = count_affected("unit_mismatch", "unit_unverified")
    reference_failures = count_affected("citations_missing", "formula_numbers_missing")
    number_failures = count_affected("numbers_missing", "numbers_added")
    check_summary = [
        {"id": "S4", "name": "numbers_preserved", "checked": units_total,
         "passed": units_total - number_failures, "failed": number_failures},
        {"id": "S5", "name": "units_preserved", "checked": units_total,
         "passed": units_total - unit_failures, "failed": unit_failures},
        {"id": "S6", "name": "citations_and_formula_numbers_preserved", "checked": units_total,
         "passed": units_total - reference_failures, "failed": reference_failures},
        {"id": "S7", "name": "glossary_consistency",
         "checked": glossary_consistency.get("total", 0),
         "passed": glossary_consistency.get("consistent", 0),
         "failed": glossary_consistency.get("total", 0) - glossary_consistency.get("consistent", 0)},
        {"id": "S8", "name": "basis_present", "checked": units_total,
         "passed": units_total - len(basis_missing), "failed": len(basis_missing)},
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
    return verification


def main(argv=None):
    C.ensure_dirs()
    wk_dir = C.work_dir()
    result = C.load_result()
    t0 = time.time()
    segments = C.read_json(wk_dir / "segments.json", {}).get("segments", [])
    translations = C.read_json(wk_dir / "translations.json", {}).get("translations", [])
    glossary = C.read_json(wk_dir / "glossary.json", {}).get("glossary", [])
    verification = verify_current(segments, translations, glossary)
    C.write_json(wk_dir / "verification.json", verification)

    result["verification"] = verification
    result["coverage"] = verification["coverage"]
    result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
    C.write_result(result)

    print(json.dumps({
        "units_total": verification["coverage"]["units_total"],
        "units_translated": verification["coverage"]["units_translated"],
        "fail_count": verification["fail_count"],
        "warn_count": verification["warn_count"],
        "failed_segments": verification["failed_segments"][:20],
        "glossary_ratio": verification["glossary_consistency"].get("ratio"),
        "basis_missing": len(verification["basis_missing"]),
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
