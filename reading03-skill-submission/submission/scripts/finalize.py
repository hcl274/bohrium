#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""finalize.py — 组装双语对照译文、术语表与 17 字段 result.json（无条件导出）。

读取 work/ 下的 segments.json、glossary.json、translations.json、verification.json，
产出：
  output/translation.md  段号 + 原文 + 译文 + 依据（段落级双语对照）
  output/glossary.csv    源词 / 锁定译名 / 状态 / 证据段号 / quote
  output/result.json     17 字段 + output_contract 原样回填 + case_id

状态判定（诚实，由实际字段值计算，不因"无报错"而乐观）：
  ok      所有必填答案字段非空：有段落、每段译文非空、coverage_rate==1.0、
          fail_count==0、evidence 全部 verified==true、锁定术语都有逐字 quote，
          且机械核验（verification.json）确已执行。
  partial 有译文，但存在 missing_information 中列出的必填字段缺口（部分未译/
          机械核验失败/证据未通过/核验未执行）。
  failed  无任何有效译文（材料缺失或完全未翻译）。

missing_information 列出所有必填字段缺口及原因，空字段不静默丢弃。

无论前置步骤是否成功，本脚本都无条件导出合法 result.json（"finalize 不依赖前序成功"）。

用法：python3 finalize.py [run]
"""

from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path

import _common as C
from verify import verify_current

_SCRIPT_VERSIONS = {
    "_common": "1.1.0",
    "prepare": "1.1.0",
    "verify": "1.3.0",
    "finalize": "1.3.0",
}


_SECTION_NUM_RE = re.compile(r"^\s*\d+(?:[.\-]\d+)*\.?\s*\S{0,40}$")
_SECTION_WORD_RE = re.compile(
    r"^\s*(abstract|introduction|methods?|results?|discussion|conclusions?|"
    r"references|acknowledg?e?ments?|摘要|引言|方法|结果|讨论|结论|参考文献|致谢)\s*$",
    re.IGNORECASE,
)


def _title_from(segments: list) -> str:
    # 优先取首个「不像章节编号/章节词」的 heading/text 段，避免把「1 Introduction」当标题。
    candidates = [s for s in segments[:12]
                  if s.get("type") in ("heading", "text") and len(s["text"].strip()) > 8]
    for s in candidates:
        t = s["text"].strip()
        if not _SECTION_NUM_RE.match(t) and not _SECTION_WORD_RE.match(t):
            return t[:200]
    for s in candidates:
        return s["text"][:200]
    return segments[0]["text"][:200] if segments else ""


def build_translation_md(segments: list, tid_map: dict) -> str:
    lines = ["# 双语对照译文（段落级）", ""]
    pages = sorted({s["page"] for s in segments})
    for page in pages:
        lines.append(f"## 第 {page} 页")
        lines.append("")
        for s in segments:
            if s["page"] != page:
                continue
            t = tid_map.get(s["id"], {})
            zh = (t.get("zh") or "").strip() or "〔待补:未译〕"
            note = (t.get("note") or "").strip()
            basis = (t.get("basis") or "").strip()
            lines.append(f"### {s['id']}（{s['type']}）")
            lines.append(f"**原文**: {s['text']}")
            lines.append(f"**译文**: {zh}")
            if note:
                lines.append(f"**说明**: {note}")
            if basis:
                lines.append(f"**译法依据**: {basis}")
            lines.append("")
    return "\n".join(lines)


def build_glossary_csv(glossary: list, path: Path) -> str:
    rows = []
    for g in glossary:
        ev = g.get("evidence", {}) or {}
        rows.append({
            "source": g.get("source", ""),
            "target": g.get("target", ""),
            "status": g.get("status", ""),
            "evidence_id": ev.get("id", ""),
            "quote": ev.get("quote", ""),
        })
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["source", "target", "status", "evidence_id", "quote"])
            w.writeheader()
            w.writerows(rows)
    except Exception:
        pass
    return str(path)



def _locked_term_evidence(term, segments_by_id):
    evidence = term.get("evidence") or {}
    unit = segments_by_id.get(evidence.get("id"))
    quote = C.normalize_quote(evidence.get("quote") or "")
    return bool(unit and quote and evidence.get("page") in (None, unit["page"])
                and quote in C.normalize_quote(unit["text"]))


def build_evidence(segments, tid_map, glossary, verification, max_evidence=40):
    """Report source locations and the same mechanical checks as the final status."""
    evidence = []
    checks_by_id = {check["id"]: check for check in verification["checks"]}
    segments_by_id = {s["id"]: s for s in segments}
    for term in glossary:
        if term.get("status") != "locked" or not term.get("target"):
            continue
        ev = term.get("evidence") or {}
        evidence.append({
            "id": f"E{len(evidence) + 1}",
            "claim": f"术语 {term['source']} → {term['target']}（锁定译名）",
            "quote": (ev.get("quote") or "")[:200],
            "locator": f"segment {ev.get('id', '')}, page {ev.get('page', '')}",
            "kind": "direct", "verified": _locked_term_evidence(term, segments_by_id),
        })
    for segment in segments:
        sid = segment["id"]
        zh = (tid_map.get(sid, {}).get("zh") or "").strip()
        if not zh or re.search(r"〔待补:|〔未译:", zh):
            continue
        check = checks_by_id[sid]
        evidence.append({
            "id": f"E{len(evidence) + 1}",
            "claim": f"段落 {sid} 的译文已产出，保真检查见 verification。",
            "quote": segment["text"][:200],
            "locator": f"segment {sid}, page {segment['page']}",
            "kind": "direct",
            "verified": check["pass"] and not any(
                warning.startswith("unit_unverified=") for warning in check["warnings"]),
        })
    return evidence[:max_evidence]


def build_primary_result(segments: list, tid_map: dict, glossary: list, meta: dict, coverage: dict) -> dict:
    unit_index = [
        {"id": s["id"], "page": s["page"], "type": s["type"], "src_chars": s.get("src_chars", len(s["text"]))}
        for s in segments
    ]
    glossary_out = [
        {"src": g.get("source", ""), "tgt": g.get("target", ""), "status": g.get("status", "")}
        for g in glossary
    ]
    return {
        "document": {"title": _title_from(segments), "pages": meta.get("pages", 0) or len({s["page"] for s in segments})},
        "unit_index": unit_index,
        "glossary": glossary_out,
        "coverage": coverage,
        "placeholder_semantics": {
            "not_done": "〔待补:…〕 未做",
            "script_placeholder": "〔未译:…〕 脚本占位",
            "unsure": "〔存疑:…〕 已译但不确信",
        },
    }


def _read_case(in_dir: Path) -> dict:
    """递归发现 case.json（与 prepare 的 discover_inputs 一致），避免只认根路径。"""
    root_case = C.read_json(in_dir / "case.json", {})
    if root_case:
        return root_case
    for rel in C.discover_inputs(in_dir).get("case_json", []):
        case = C.read_json(in_dir / rel, {})
        if case:
            return case
    return {}


def main(argv=None):
    C.ensure_dirs()
    wk_dir, out_dir = C.work_dir(), C.output_dir()
    result = C.load_result()
    t0 = time.time()

    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    meta = segments_data.get("meta", {})
    glossary_data = C.read_json(wk_dir / "glossary.json", {})
    glossary = glossary_data.get("glossary", [])
    translations_data = C.read_json(wk_dir / "translations.json", {})
    translations = translations_data.get("translations", [])
    verification = verify_current(segments, translations, glossary)
    C.write_json(wk_dir / "verification.json", verification)
    coverage = verification["coverage"]
    fail_count = verification["fail_count"]
    warn_count = verification["warn_count"]
    basis_missing = verification["basis_missing"]
    tid_map = {t.get("id"): t for t in translations if isinstance(t, dict)}
    has_translation = any(
        (tid_map.get(s["id"], {}).get("zh") or "").strip()
        and not re.search(r"〔待补:|〔未译:", tid_map[s["id"]]["zh"])
        for s in segments
    )

    # unconditional outputs
    translation_md = build_translation_md(segments, tid_map)
    md_path = out_dir / "translation.md"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        md_path.write_text(translation_md, encoding="utf-8")
    except Exception:
        pass
    csv_path = build_glossary_csv(glossary, out_dir / "glossary.csv")

    evidence = build_evidence(segments, tid_map, glossary, verification)
    primary = build_primary_result(segments, tid_map, glossary, meta, coverage)

    # 状态自洽：先算必填字段缺口（missing_information），再由缺口定 status。
    # ok 只在「有材料、有译文、全覆盖、机械核验通过、证据通过、锁定术语有 quote、
    # 且确已跑过 verify」时成立；绝不因"无报错"而乐观。
    units_total = coverage.get("units_total", len(segments))
    units_translated = coverage.get("units_translated", 0)
    coverage_rate = coverage.get("coverage_rate")
    missing_info = []

    if not segments:
        missing_info.append({
            "field": "primary_result.unit_index",
            "reason": "材料缺失或解析失败，没有任何段落单元（对象不存在/解析失败）",
            "severity": "required",
        })
    for s in segments:
        t = tid_map.get(s["id"], {})
        zh = (t.get("zh") or "").strip()
        if not zh or re.search(r"〔待补:|〔未译:", zh):
            missing_info.append({
                "field": f"translations.{s['id']}",
                "reason": "该段无有效译文（未译/占位未完成）",
                "severity": "required",
            })
    if fail_count:
        missing_info.append({
            "field": "verification.fail_count",
            "reason": f"{fail_count} 段机械核验失败（数字/单位/引用标记/公式编号缺失或占位未完成）",
            "severity": "required",
        })
    unverified = [e.get("id", "?") for e in evidence
                  if isinstance(e, dict) and e.get("verified") is False]
    if unverified:
        missing_info.append({
            "field": "evidence[].verified",
            "reason": f"存在未通过核验的证据：{unverified[:10]}（quote 无法在原文逐字命中或关键标记缺失）",
            "severity": "required",
        })
    segments_by_id = {s["id"]: s for s in segments}
    no_quote = [g.get("source", "?") for g in glossary
                if g.get("status") == "locked" and not _locked_term_evidence(g, segments_by_id)]
    if no_quote:
        missing_info.append({
            "field": "glossary[].evidence.quote",
            "reason": f"锁定术语缺少可在所引段落核对的原文引句：{no_quote[:10]}",
            "severity": "required",
        })
    glossary_checks = verification["glossary_consistency"]
    if glossary_checks["consistent"] < glossary_checks["total"]:
        missing_info.append({
            "field": "verification.glossary_consistency",
            "reason": "部分锁定术语未在对应段落使用指定译名。",
            "severity": "required",
        })
    if basis_missing:
        missing_info.append({
            "field": "translations[].basis",
            "reason": f"{len(basis_missing)} 段已译但未写译法依据：{basis_missing[:10]}",
            "severity": "warning",
        })

    required_gaps = [g for g in missing_info if g.get("severity") == "required"]
    if units_total and units_translated == units_total and not required_gaps:
        status = "ok"
    elif has_translation:
        status = "partial"
    else:
        status = "failed"

    locked_count = sum(1 for g in glossary if g.get("status") == "locked")
    glossary_ratio = verification.get("glossary_consistency", {}).get("ratio")
    summary = (
        f"双语对照翻译：{units_translated}/{units_total} 段完成，"
        f"术语表 {len(glossary)} 条（锁定 {locked_count} 条，一致率 {glossary_ratio}），"
        f"机械核验 fail {fail_count}、warn {warn_count}、缺译法依据 {len(basis_missing)} 段。"
        f"覆盖率 {coverage_rate}。"
    )

    # artifacts list
    artifacts = []
    for rel in ("translation.md", "glossary.csv", "extracted_text.md"):
        p = out_dir / rel
        if p.exists():
            artifacts.append({"path": f"outputs/{rel}", "kind": "output"})

    # case_id + output_contract passthrough
    case = _read_case(C.input_dir())
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract else result.get("output_contract", {})

    result["status"] = status
    result["summary"] = summary
    result["artifacts"] = artifacts
    result["primary_result"] = primary
    result["evidence"] = evidence
    result["coverage"] = coverage
    result["verification"] = {
        "checks": verification.get("checks", []),
        "check_summary": verification.get("check_summary", []),
        "fail_count": fail_count,
        "warn_count": warn_count,
        "basis_missing": basis_missing,
        "failed_segments": verification["failed_segments"],
        "glossary_consistency": verification.get("glossary_consistency", {}),
    }
    segments_out = [
        {"id": s["id"], "page": s["page"], "source": s["text"],
         "translation": tid_map.get(s["id"], {}).get("zh", ""),
         "basis": tid_map.get(s["id"], {}).get("basis", "")}
        for s in segments
    ]
    if isinstance(contract, dict):
        specs = contract.get("properties", contract)
        if not isinstance(specs, dict):
            specs = {}
        fields = contract.get("required_keys", contract.get("required", contract.get("fields", list(specs))))
    else:
        fields = contract if isinstance(contract, list) else []
        specs = {}
    contract_values = {
        "translations": segments_out if has_translation else [],
        "translation_path": str(md_path) if has_translation and md_path.is_file() else None,
        "glossary": glossary, "segments": segments_out,
    }
    for field in fields if isinstance(fields, list) else ():
        if not isinstance(field, str) or field in ("fields", "properties", "required", "required_keys", "type"):
            continue
        spec = specs.get(field)
        expected = spec.get("type") if isinstance(spec, dict) else spec
        if field in ("translation", "bilingual_translation"):
            value = segments_out if expected == "array" else translation_md
            result[field] = value if has_translation else ([] if expected == "array" else "")
        elif field in contract_values:
            result[field] = contract_values[field]
        elif field not in result:
            result[field] = None
        if result[field] is None or result[field] in ("", [], {}):
            missing_info.append({"field": field, "severity": "required",
                                 "reason": "案例要求的字段缺少可用结果。"})
            if status == "ok":
                status = result["status"] = "partial"
    result["missing_information"] = missing_info
    result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
    result["runtime"]["script_versions"] = _SCRIPT_VERSIONS
    result.setdefault("changes", []).append({
        "step": "finalize", "at": C._now(),
        "summary": "组装 translation.md / glossary.csv / result.json 并做状态判定。",
    })
    if status == "partial":
        result.setdefault("uncertainty", []).append(
            "部分段落未完成或有机械核验失败项，详见 verification.failed_segments 与占位符标记。")
        if basis_missing:
            result.setdefault("uncertainty", []).append(
                f"{len(basis_missing)} 段已译但未写译法依据，见 verification.basis_missing。")
    if glossary_ratio is not None and glossary_ratio < 1.0:
        result.setdefault("uncertainty", []).append(
            f"锁定术语一致率 {glossary_ratio} < 1.0，见 verification.glossary_consistency；"
            "请核对未一致段并统一译名后再交付。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效译文，需人工确认输入材料与翻译执行是否正常。")
    C.write_result(result)

    print(json.dumps({
        "status": status, "units_total": units_total, "units_translated": units_translated,
        "coverage_rate": coverage_rate, "fail_count": fail_count, "warn_count": warn_count,
        "glossary_locked": locked_count, "evidence": len(evidence),
        "basis_missing": len(basis_missing),
        "missing_information": len(missing_info),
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "finalize.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
