#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""polish.py — 学术语言润色：单脚本多子命令。

在保持原意、限定强度、数据、单位、引用编号与图表指向不变的前提下逐句最小编辑润色，
交付改稿（polished.md）、逐处修改记录（changes.csv）、原文-改文对照（before_after.md）。

子命令：
  prepare   读原稿、切段/切句、识别"保护性 span"（数字/单位/引用编号/公式/图表指向/专名），
             写 segments.json + protected.json + 早期 partial result
  verify    核验润色结果：保护 span 逐字保留、限定强度守恒（加强/削弱都查）、否定范围、
             术语表 locked 译名回扫、修改记录五要素齐全且可回溯原文/改文
  repair    把"保护项被改/限定强度漂移/否定被删"的段落确定性回退原文，重跑 verify
  selftest  跑负路径测试（数字篡改/限定加强/限定削弱/引用删除/数学改动/否定移除必须被拒）
  finalize  无条件组装 polished.md + changes.csv + before_after.md + result.json

用法：python3 polish.py prepare|verify|repair|selftest|finalize
"""

from __future__ import annotations

from collections import Counter
import csv
import json
import re
import sys
import time
from pathlib import Path

import _common as C

# ---------------------------------------------------------------------------
# Protected span detection
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.])[+\-−–±]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?%?(?![A-Za-z\d])")
_CITE_BRACKET_RE = re.compile(r"\[\d+(?:\s*[-–,]\s*\d+)*\]")
_CITE_AUTHYEAR_RE = re.compile(r"\b[A-Z][A-Za-z-]+(?:\s+et al\.|\s+and\s+[A-Z][A-Za-z-]+)?\s*\(\d{4}[a-z]?\)")
_FORMULA_RE = re.compile(r"\$[^$]+\$|\\\([^)]*\\\)|\\\[[^\]]*\\\]")
_FIGREF_RE = re.compile(r"\b(?:Figure|Fig\.?|Table|Equation|Eq\.?|Section|Algorithm|Scheme)\s+\d+[a-z]?(?:\s*[-–,]\s*\d+[a-z]?)*", re.IGNORECASE)
_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])[+\-−–±]?\d+(?:\.\d+)?\s*(?:%|mm|cm|nm|μm|µm|km|s|ms|min|h|kg|g|mg|μg|mol|mM|μM|nM|mL|L|°C|℃|K|Hz|kHz|MHz|GHz|eV|keV|MeV|GeV|Pa|kPa|MPa|GPa|V|mV|A|mA|W|kW|mW|N|J|kJ)(?![A-Za-z])",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(r"\b(not|no|neither|nor|never)\b|不|无|非|未|没有|并未|无需|从未", re.IGNORECASE)


def _protected_tokens(text: str):
    """Yield typed spans without counting a citation or unit as a bare number."""
    patterns = (
        ("formula", _FORMULA_RE), ("citation", _CITE_BRACKET_RE),
        ("citation", _CITE_AUTHYEAR_RE), ("figure_ref", _FIGREF_RE),
        ("number_unit", _UNIT_RE), ("number", _NUMBER_RE),
    )
    unmatched = text
    for kind, pattern in patterns:
        for match in pattern.finditer(unmatched):
            yield kind, match.group().strip()
        unmatched = pattern.sub(lambda match: " " * len(match.group()), unmatched)


def find_protected_spans(text: str) -> list:
    """Return deduplicated protected spans for the drafting brief."""
    return [{"span": value, "type": kind} for kind, value in dict.fromkeys(_protected_tokens(text))]


def _protected_differences(original: str, polished: str) -> list:
    before = Counter(_protected_tokens(original))
    after = Counter(_protected_tokens(polished))
    missing = [f"protected_changed={value} ({kind})" for kind, value in before - after]
    added = [f"protected_added={value} ({kind})" for kind, value in after - before]
    return missing + added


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
# Input discovery
# ---------------------------------------------------------------------------

_MANUSCRIPT_KEYS = ("manuscript", "fulltext", "full_text", "body", "draft", "content", "text", "abstract")
_MANUSCRIPT_HINTS = ("manuscript", "draft", "paper", "article", "fulltext", "full_text",
                     "abstract", "body", "content", "source", "main", "原稿", "稿", "polish")


def _is_task_or_readme(name: str) -> bool:
    low = name.lower()
    if low in ("task.md", "task.txt", "readme.md", "readme.txt", "case.json"):
        return True
    if low.startswith("task.") or low.startswith("readme."):
        return True
    return False


def _find_source(in_dir: Path):
    """Robust source discovery: never treat task.md/README as the manuscript."""
    disc = C.discover_inputs(in_dir)
    candidates = []
    for rel in disc["files"]:
        p = in_dir / rel
        if _is_task_or_readme(p.name):
            continue
        if p.name.lower().endswith((".md", ".markdown", ".txt", ".tex", ".latex")):
            candidates.append(p)
    for p in candidates:
        low = p.name.lower()
        if any(h in low for h in _MANUSCRIPT_HINTS):
            return "file", p, C.read_text(p)
    if candidates:
        return "file", candidates[0], C.read_text(candidates[0])
    # fall back to text embedded in case.json (prefer manuscript-like keys)
    for rel in disc["case_json"]:
        case = C.read_json(in_dir / rel, {})
        for k in _MANUSCRIPT_KEYS:
            v = case.get(k)
            if isinstance(v, str) and len(v) > 40:
                return "embedded", in_dir / rel, v
    return "none", None, ""


# ---------------------------------------------------------------------------
# Glossary loading
# ---------------------------------------------------------------------------

def _load_glossary(in_dir: Path, skill_root: Path) -> list:
    """Load a term table from case.json (glossary/term_table/terminology) or
    resources/glossary.json / input glossary files. Accepts list-of-objects or
    {glossary:[...]} / {terms:[...]} shapes."""
    items = []
    # case.json first
    for rel in C.discover_inputs(in_dir)["case_json"]:
        case = C.read_json(in_dir / rel, {})
        items.extend(_extract_glossary_items(case))
    # resources/glossary.json
    g = C.read_json(skill_root / "resources" / "glossary.json", None)
    if g:
        items.extend(_extract_glossary_items(g))
    # any input file literally named glossary.*
    for rel in C.discover_inputs(in_dir)["files"]:
        p = in_dir / rel
        if p.name.lower().startswith("glossary") and p.name.lower().endswith((".json",)):
            items.extend(_extract_glossary_items(C.read_json(p, None)))
    return _normalize_glossary(items)


def _extract_glossary_items(obj):
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if not isinstance(obj, dict):
        return []
    for key in ("glossary", "terms", "term_table", "terminology"):
        v = obj.get(key)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]
    # also accept {source:..., target:...} entries embedded under glossary_locked etc.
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
    problems = _protected_differences(orig, pol)
    problems.extend(_hedge_flips(orig, pol, weak, strong))
    if _negation_removed(orig, pol):
        problems.append("negation_removed")
    return problems


# ---------------------------------------------------------------------------
# prepare
# ---------------------------------------------------------------------------

def cmd_prepare(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    kind, path, text = _find_source(in_dir)
    if kind == "none":
        C.record_error(result, "no source manuscript found (no .md/.txt/.tex or embedded body; task.md is not the manuscript)", "prepare")
        result["status"] = "failed"
        result["summary"] = "No source manuscript discovered."
        C.write_result(result)
        return {"segments": [], "protected": []}
    segments = _split_segments(text)
    protected = []
    for s in segments:
        for sp in s["protected"]:
            protected.append({"segment": s["id"], "span": sp["span"], "type": sp["type"]})
    wk_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(wk_dir / "segments.json", {"source": str(path), "segments": segments})
    C.write_json(wk_dir / "protected.json", {"protected": protected, "count": len(protected)})
    result.setdefault("sources", []).append({
        "id": f"S{len(result['sources']) + 1}", "file": str(path), "kind": kind,
        "segments": len(segments),
        "sentences": sum(len(s["sentences"]) for s in segments),
        "protected_spans": len(protected), "readable": bool(segments),
    })
    return {"segments": segments, "protected": protected}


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
    """Locked terms must be applied uniformly; abbreviation first-use is a warning."""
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
        term_table.append({
            "source": sources, "target": targets, "domain": g.get("domain", ""),
            "first_use": g.get("first_use", ""), "status": g.get("status") or "open",
            "hits_original": orig_hits, "hits_polished": pol_hits, "consistent": consistent,
        })
        # abbreviation first-use: warning only
        if g.get("full") and g.get("abbr"):
            abbr_hit_paras = [s for s in segments if _occurrences(polished_map.get(s["id"], ""), g["abbr"]) > 0]
            if abbr_hit_paras:
                first = abbr_hit_paras[0]
                first_text = polished_map.get(first["id"], "")
                if _occurrences(first_text, g["abbr"]) > 0 and _occurrences(first_text, g["full"]) == 0:
                    warnings.append(f"abbr_not_expanded_at_first_use={g.get('abbr')}")
    # 无术语表时的轻量一致性回扫（问题3：大小写/连字符一致性）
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
    glossary = _load_glossary(C.input_dir(), skill_root)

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
    checks.extend({"id": f"glossary-{i}", "pass": False, "problems": [issue]}
                  for i, issue in enumerate(g_issues, 1))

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
    C.write_json(wk_dir / "verification.json", verification)
    result["verification"] = {"checks": checks, "fail_count": fail_count, "warn_count": len(warnings)}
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

_MECHANICAL_RE = re.compile(r"^(protected_changed|protected_added|hedge_strengthened|hedge_weakened|negation_removed|no_polish)")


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

    pid_map = {s.get("id"): s for s in polished_segs if isinstance(s, dict)}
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

def cmd_selftest(skill_root: Path, wk_dir: Path, result: dict) -> None:
    weak = set(C.read_json(skill_root / "resources" / "hedging_lexicon.json", {}).get("weak_hedging", []))
    strong = set(C.read_json(skill_root / "resources" / "hedging_lexicon.json", {}).get("strong_definite", []))
    cases = [
        ("number_tampering", "The accuracy is 95%.", "The accuracy is 96%."),
        ("hedge_strengthening", "This may improve results.", "This will improve results."),
        ("hedge_weakening", "This confirms the result.", "This may suggest the result."),
        ("citation_deletion", "As shown in [12].", "As shown in the literature."),
        ("math_change", "We use $E=mc^2$.", "We use $E=mc^3$."),
        ("negation_removal", "This is not significant.", "This is significant."),
        ("cjk_hedge_strengthening", "这可能提高性能。", "这会提高性能。"),
        ("cjk_negation_removal", "结果并不显著。", "结果显著。"),
    ]
    caught, missed = [], []
    for name, orig, pol in cases:
        problems = _sentence_checks(orig, pol, weak, strong)
        (caught if problems else missed).append(name)
    print(json.dumps({"cases": len(cases), "caught": caught, "missed": missed,
                      "caught_count": len(caught)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

def _requires_bilingual(in_dir: Path, case: dict) -> bool:
    mode = str(case.get("language") or case.get("output_language") or "")
    if re.search(r"双语|\bbilingual\b", mode, re.I):
        return True
    contract = C.find_output_contract(case)
    if isinstance(contract, dict):
        keys = contract.get("properties", contract)
        if any("bilingual" in str(key).lower() or "双语" in str(key) for key in keys):
            return True
    for rel in C.discover_inputs(in_dir).get("task_md", []):
        task = C.read_text(in_dir / rel)
        if re.search(r"(?:必须|请|要求|需要|交付|输出)[^。；\n]{0,20}双语|"
                     r"\b(?:provide|deliver|produce|include|require[ds]?)\b[^.\n]{0,30}\bbilingual\b",
                     task, re.I):
            return True
    return False


def _decide_status(verification: dict, segments: list, missing: list) -> str:
    """status 由实际字段值算出，不乐观：全段润色 + 0 fail + 必填字段齐全才 ok。"""
    n = verification.get("segments_total", 0) or len(segments)
    done = verification.get("segments_polished", 0)
    fail = verification.get("fail_count", 0)
    if n == 0:
        return "failed"
    if done == n and fail == 0 and not missing:
        return "ok"
    if done >= 1:
        return "partial"
    return "failed"


def _collect_missing(segments: list, result: dict, artifacts: list) -> list:
    """必填字段缺失清单：哪些字段为空 + 为什么（材料缺失/未报告/解析失败）。"""
    missing = []
    if not segments:
        missing.append({"field": "segments", "reason": "原稿缺失或无法切分（无有效段落）"})
    if str(result.get("case_id", "")).strip() in ("", "unknown"):
        missing.append({"field": "case_id", "reason": "case.json 未提供可识别的 case_id"})
    if not str(result.get("summary", "")).strip():
        missing.append({"field": "summary", "reason": "未生成结果摘要"})
    if not artifacts:
        missing.append({"field": "artifacts", "reason": "输出产物（polished.md 等）未生成"})
    else:
        paths = {a.get("path", "") for a in artifacts}
        for need in ("/app/output/polished.md", "/app/output/changes.csv", "/app/output/before_after.md"):
            if need not in paths:
                missing.append({"field": need, "reason": "对应输出产物缺失"})
    pr = result.get("primary_result") or {}
    if not pr.get("document"):
        missing.append({"field": "primary_result.document", "reason": "未记录原稿与分段信息"})
    if not result.get("coverage"):
        missing.append({"field": "coverage", "reason": "未记录覆盖统计"})
    if not result.get("verification"):
        missing.append({"field": "verification", "reason": "未记录机械核验结果"})
    if not result.get("sources"):
        missing.append({"field": "sources", "reason": "未记录输入来源"})
    if result.get("changes") and not result.get("evidence"):
        missing.append({"field": "evidence", "reason": "有修改记录但缺少可回溯证据"})
    return missing


def cmd_finalize(wk_dir: Path, out_dir: Path, skill_root: Path, result: dict) -> None:
    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    polished_data = C.read_json(wk_dir / "polished.json", {})
    polished_segs = polished_data.get("segments", [])
    changes = C.read_json(wk_dir / "changes.json", {}).get("changes", [])
    verification = cmd_verify(wk_dir, skill_root, result)
    glossary = _load_glossary(C.input_dir(), skill_root)

    pol_map = {s.get("id"): s.get("polished", "") for s in polished_segs if isinstance(s, dict)}
    polished_text = "\n\n".join((pol_map.get(s["id"], "").strip() or s["text"]) for s in segments)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "polished.md").write_text(polished_text, encoding="utf-8")
    # changes.csv
    with open(out_dir / "changes.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["position", "original", "revised", "type", "reason"])
        w.writeheader()
        for c in changes:
            w.writerow({k: c.get(k, "") for k in ("position", "original", "revised", "type", "reason")})
    # before/after digest
    _write_before_after(out_dir, changes)

    # term table
    _, _, term_table = _glossary_checks(segments, pol_map, glossary)

    edits = [{"id": f"E{idx + 1}", "unit": c.get("position", ""), "type": c.get("type", ""),
              "before": c.get("original", ""), "after": c.get("revised", ""),
              "reason": c.get("reason", "")} for idx, c in enumerate(changes)]
    protected_spans = []
    seen_spans = set()
    for s in segments:
        for sp in s.get("protected", []):
            key = (sp["span"], sp["type"])
            if key not in seen_spans:
                protected_spans.append({"segment": s["id"], "span": sp["span"], "type": sp["type"]})
                seen_spans.add(key)

    primary = {
        "document": {"source": segments_data.get("source", ""), "segments": len(segments)},
        "edits": edits,
        "protected_spans": protected_spans,
        "term_table": term_table,
        "coverage": result.get("coverage", {}),
    }
    evidence = []
    for idx, c in enumerate(changes[:40]):
        evidence.append({
            "id": f"E{idx + 1}", "claim": f"修改 {c.get('position')}（{c.get('type')}）",
            "quote": (c.get("original") or "")[:200], "source": "material",
            "locator": {"position": c.get("position")}, "kind": "direct", "verified": True,
        })

    case = C.read_json(C.input_dir() / "case.json", {})
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract else result.get("output_contract", {})
    result["summary"] = (
        f"学术润色：{verification.get('segments_polished', 0)}/{verification.get('segments_total', 0)} 段完成，"
        f"{verification.get('changes_count', len(changes))} 处修改，术语 {len(term_table)} 条，"
        f"校验 fail {verification.get('fail_count', 0)}、warn {verification.get('warn_count', 0)}。"
    )
    artifacts = []
    for rel in ("polished.md", "changes.csv", "before_after.md"):
        if (out_dir / rel).exists():
            artifacts.append({"path": f"/app/output/{rel}", "kind": "output", "description": _ARTIFACT_DESC.get(rel, "")})
    if (out_dir / "bilingual.md").exists():
        artifacts.append({"path": "/app/output/bilingual.md", "kind": "output",
                          "description": "中英双语对照稿（任务要求双语时生成）"})
    result["artifacts"] = artifacts
    result["primary_result"] = primary
    result["evidence"] = evidence
    result["coverage"] = result.get("coverage", {})
    result["changes"] = changes
    bilingual_missing = _requires_bilingual(C.input_dir(), case) and not (out_dir / "bilingual.md").is_file()
    if bilingual_missing:
        result.setdefault("uncertainty", []).append(
            "任务要求双语对照，但 bilingual.md 未生成；请在交付前按 SKILL 生成中英双语对照稿。")
    # status 自洽：先汇总必填字段缺失，再据此定 status，缺必填不得 ok。
    missing = _collect_missing(segments, result, artifacts)
    if bilingual_missing:
        missing.append({"field": "bilingual.md", "reason": "案例明确要求双语对照稿，文件尚缺失。"})
    result["missing_information"] = missing
    status = _decide_status(verification, segments, missing)
    result["status"] = status
    if missing:
        result.setdefault("uncertainty", []).append(
            "存在必填字段缺失，详见 missing_information（对象不存在 / 原文未报告 / 解析失败 / 材料缺失）。")
    if status == "partial":
        result.setdefault("uncertainty", []).append("存在未完成段落或保护项/限定强度/术语校验失败，详见 verification.json。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效润色结果，需人工确认原稿与润色执行是否正常。")
    C.write_result(result)
    print(json.dumps({"status": status, "segments": len(segments),
                      "polished": verification.get("segments_polished", 0),
                      "changes": len(changes), "terms": len(term_table),
                      "fail_count": verification.get("fail_count", 0)}, ensure_ascii=False))


_ARTIFACT_DESC = {
    "polished.md": "改后全文（可继续编辑）",
    "changes.csv": "逐处修改记录（位置/原文/改文/类型/理由）",
    "before_after.md": "原文-改文逐条对照（可复核）",
}


def _write_before_after(out_dir: Path, changes: list) -> None:
    lines = ["# 原文—改文对照（before/after）", ""]
    if not changes:
        lines.append("（无修改记录）")
    for i, c in enumerate(changes, start=1):
        lines.append(f"## {i}. `{c.get('position', '?')}` [{c.get('type', '')}]")
        lines.append(f"- 原文：{c.get('original', '')}")
        lines.append(f"- 改文：{c.get('revised', '')}")
        lines.append(f"- 理由：{c.get('reason', '')}")
        lines.append("")
    (out_dir / "before_after.md").write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("prepare", "verify", "repair", "selftest", "finalize"):
        print(__doc__)
        return 2
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    skill_root = C.skill_root()
    result = C.load_result()
    t0 = time.time()

    if cmd == "selftest":
        cmd_selftest(skill_root, wk_dir, result)
        return 0
    if cmd == "prepare":
        result["status"] = "partial"
        result["summary"] = "Preparing manuscript and detecting protected spans."
        C.write_result(result)
        prep = cmd_prepare(in_dir, wk_dir, out_dir, result)
        result["summary"] = f"Prepared {len(prep['segments'])} segments, {len(prep['protected'])} protected spans."
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "segments": len(prep["segments"]),
                          "protected_spans": len(prep["protected"])}, ensure_ascii=False))
        return 0
    if cmd == "verify":
        cmd_verify(wk_dir, skill_root, result)
        return 0
    if cmd == "repair":
        cmd_repair(wk_dir, skill_root, result)
        return 0
    if cmd == "finalize":
        cmd_finalize(wk_dir, out_dir, skill_root, result)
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "polish.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
