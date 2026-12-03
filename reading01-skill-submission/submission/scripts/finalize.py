#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Assemble result.json (17 base fields plus dual status and contract mirrors).

Verifies quotes and physical pages, source-checks numbers in required answers,
validates table row/column/value evidence, and keeps parsing status separate
from case completion.  The input output_contract is passed through unchanged.

Usage:
  python3 finalize.py
"""

from __future__ import annotations

import ast
import copy
import json
import re
import sys
import time
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path

import _common as C


def _load_case(in_dir: Path) -> dict:
    disc = C.discover_inputs(in_dir)
    if disc["case_json"]:
        return C.read_json(in_dir / disc["case_json"][0], {}) or {}
    return {}


def _match_quote(quote: str, corpus: str) -> bool:
    if not quote or not corpus:
        return False
    return C.normalize_quote(quote) in C.normalize_quote_corpus(corpus)


def _deck_is_required(in_dir: Path, contract: dict) -> bool:
    text = json.dumps(contract, ensure_ascii=False).lower()
    disc = C.discover_inputs(in_dir)
    for task in disc.get("task_md", []):
        text += "\n" + C.read_text(in_dir / task).lower()
    if re.search(r"(?:不需要|无需|不要|optional|not required)[^。\n]{0,20}(?:ppt|幻灯片|演示)", text):
        return False
    return bool(re.search(r"\.pptx\b|deck_path|slides?|pptx?|幻灯片|演示文稿", text))


def _build_primary_result(parsed: dict, out_dir: Path) -> dict:
    meta = parsed.get("title_meta", {})
    blocks = parsed.get("blocks", [])
    # ordered block list (column-major reading order as produced by parse_pdf)
    order = {b["id"]: i for i, b in enumerate(blocks)}

    def _section_paragraphs(section: dict, next_section: dict | None) -> list:
        start = order.get(section.get("block"))
        if start is None:
            return []
        end = order.get(next_section.get("block")) if next_section else None
        out = []
        for b in blocks[start + 1: end if end is not None else len(blocks)]:
            if b.get("chrome") or b["type"] not in ("text", "caption", "formula"):
                continue
            t = b["text"].strip()
            if not t:
                continue
            out.append({
                "text": t, "page": b["page"], "block": b["id"],
                "col": b.get("col", 0),
                "bbox": [b.get("x0"), b.get("y0"), b.get("x1"), b.get("y1")],
            })
        return out

    sections_out = []
    sections = parsed.get("sections", [])
    for i, s in enumerate(sections):
        nxt = sections[i + 1] if i + 1 < len(sections) else None
        sections_out.append({
            "heading": s["heading"], "page": s["page"], "level": s.get("level", 1),
            "block": s.get("block", ""), "synthetic": bool(s.get("synthetic")),
            "paragraphs": _section_paragraphs(s, nxt),
        })

    tables = []
    for t in parsed.get("tables", []):
        tables.append({
            "id": t["id"], "page": t["page"], "caption": t.get("caption", ""),
            "caption_block": t.get("caption_block", ""),
            "caption_blocks": t.get("caption_blocks", []),
            "bbox": t.get("bbox"), "method": t.get("method", ""),
            "confidence": t.get("confidence", ""),
            "ncols": t.get("ncols"),
            "rows": t.get("rows"), "text": t.get("text", ""),
            "cells": t.get("cells"),
            "cell_semantics": t.get("cell_semantics", ""),
            "spans": t.get("spans", []),
            "continuation_group": t.get("continuation_group"),
            "continuation_part": t.get("continuation_part"),
            "continuation_pages": t.get("continuation_pages", []),
            "note": t.get("note", ""),
        })
    figures = []
    for f in parsed.get("figures", []):
        figures.append({
            "id": f["id"], "page": f["page"], "caption": f.get("caption", ""),
            "bbox": f.get("bbox"), "method": f.get("method", ""),
            "confidence": f.get("confidence", ""), "block": f.get("block", ""),
        })

    document = {
        "title": meta.get("title", ""),
        "authors": meta.get("authors", ""),
        "affiliations": meta.get("affiliations", ""),
        "abstract": meta.get("abstract", ""),
        "metadata_locators": meta.get("locators", {}),
        "pages": parsed.get("source", {}).get("pages", 0),
        "sections": sections_out,
        "block_count": len(blocks),
        "blocks": [{"id": b.get("id"), "page": b.get("page"), "type": b.get("type"),
                    "col": b.get("col", 0), "text": b.get("text", ""),
                    "bbox": [b.get("x0"), b.get("y0"), b.get("x1"), b.get("y1")],
                    "chrome": b.get("chrome"), "ocr": b.get("ocr", False)}
                   for b in blocks],
        "tables": tables,
        "figures": figures,
        "formulas": [{"id": e["id"], "page": e["page"], "number": e.get("number"),
                      "unlabeled": e.get("unlabeled", e.get("number") is None),
                      "text": e.get("text", ""), "normalized_text": e.get("normalized_text", ""),
                      "raw_text": e.get("raw_text", ""), "block": e.get("block", ""),
                      "number_block": e.get("number_block", ""),
                      "blocks": e.get("blocks", []), "components": e.get("components", []),
                      "bbox": e.get("bbox"),
                      "symbol_repairs": e.get("symbol_repairs", []), "caveat": e.get("caveat", "")}
                     for e in parsed.get("formulas", [])],
        "footnotes": [{"id": n["id"], "page": n["page"], "text": n.get("text", ""),
                       "block": n.get("block", ""), "blocks": n.get("blocks", [])}
                      for n in parsed.get("footnotes", [])],
        "references": [{"id": r["id"], "page": r["page"], "text": r.get("text", ""),
                        "raw_text": r.get("raw_text", r.get("text", "")),
                        "normalization": r.get("normalization", ""),
                        "block": r.get("block", ""), "blocks": r.get("blocks", [])}
                       for r in parsed.get("references", [])],
        "chrome_counts": parsed.get("chrome_counts", {}),
    }
    primary = {
        "document": document,
        "document_structure": _build_document_structure(parsed),
        "extracted_text_path": str(out_dir / "extracted_text.md"),
        "extracted_chrome_path": str(out_dir / "extracted_chrome.md"),
    }
    if (out_dir / "deck.pptx").exists():
        primary["deck_path"] = str(out_dir / "deck.pptx")
    if (out_dir / "evidence_map.json").exists():
        primary["evidence_map_path"] = str(out_dir / "evidence_map.json")
    return primary


def _build_document_structure(parsed: dict) -> dict:
    """Compact, page-addressable inventory of every document-level element.

    This mirrors the rubric's completeness axis without forcing a particular
    task answer shape.  Empty lists are observations, not fabricated content.
    """
    meta = parsed.get("title_meta", {}) or {}
    # parse_pdf stores this as `locators`; accept `metadata_locators` too so the
    # inventory remains compatible with earlier parsed.json snapshots.
    locators = meta.get("locators") or meta.get("metadata_locators") or {}

    def locator(name: str) -> dict:
        item = locators.get(name, {}) if isinstance(locators, dict) else {}
        return {"page": item.get("page") if isinstance(item, dict) else None,
                "blocks": item.get("blocks", []) if isinstance(item, dict) else []}

    sections = [{"heading": s.get("heading", ""), "page": s.get("page"),
                 "level": s.get("level", 1), "block": s.get("block", "")}
                for s in parsed.get("sections", [])]
    tables = [{"id": t.get("id", ""), "page": t.get("page"),
               "caption": t.get("caption", ""), "columns": t.get("ncols"),
               "rows": len(t.get("rows") or []),
               "continuation_pages": t.get("continuation_pages", [])}
              for t in parsed.get("tables", [])]
    figures = [{"id": f.get("id", ""), "page": f.get("page"),
                "caption": f.get("caption", ""), "method": f.get("method", "")}
               for f in parsed.get("figures", [])]
    formulas = [{"id": e.get("id", ""), "page": e.get("page"),
                 "number": e.get("number"),
                 "unlabeled": e.get("unlabeled", e.get("number") is None),
                 "text": e.get("text", ""),
                 "raw_text": e.get("raw_text", ""),
                 "components": len(e.get("components", []))}
                for e in parsed.get("formulas", [])]
    references = [{"id": r.get("id", ""), "page": r.get("page")}
                  for r in parsed.get("references", [])]
    footnotes = [{"id": n.get("id", ""), "page": n.get("page"),
                  "text": n.get("text", "")}
                 for n in parsed.get("footnotes", [])]
    chrome = {}
    for block in parsed.get("blocks", []):
        kind = block.get("chrome")
        if kind:
            entry = chrome.setdefault(str(kind), {"count": 0, "pages": []})
            entry["count"] += 1
            if block.get("page") not in entry["pages"]:
                entry["pages"].append(block.get("page"))
    return {
        "pages": parsed.get("source", {}).get("pages", 0),
        "title": {"value": meta.get("title", ""), **locator("title")},
        "authors": {"value": meta.get("authors", ""), **locator("authors")},
        "affiliations": {"value": meta.get("affiliations", ""), **locator("affiliations")},
        "abstract": {"value": meta.get("abstract", ""), **locator("abstract")},
        "sections": sections,
        "tables": tables,
        "figures": figures,
        "formulas": formulas,
        "references": references,
        "footnotes": footnotes,
        "headers_footers": chrome,
    }


def _build_evidence(parsed: dict, corpus: str, chrome_corpus: str = "") -> list:
    ev = []
    block_text = {b.get("id", ""): b.get("text", "") for b in parsed.get("blocks", [])}
    for s in parsed.get("sections", []):
        if s.get("synthetic"):
            continue
        # Quote the verbatim source block, not the de-spaced display heading:
        # letterspaced headings ("1 I NTRODUCTION") never match their cleaned
        # label ("1 INTRODUCTION") and would fail the verbatim-quote check.
        block_id = s.get("block", "")
        quote = str(block_text.get(block_id, "")).strip() or s["heading"]
        ev.append({
            "id": f"E{len(ev)+1}", "claim": f"章节：{s['heading']}",
            "quote": quote, "locator": f"paper p.{s['page']} [{block_id}]",
            "blocks": [block_id] if block_id else [],
            "kind": "direct", "verified": _match_quote(quote, corpus),
        })
    for t in parsed.get("tables", []):
        rows = t.get("rows") or []
        # 优先第一个 caption 原块（单块连续文本，逐字可核验）；整段 caption 常跨多块，
        # 合成串无法在任一原块内连续命中，会造成 verified 恒 false。
        cap_blocks = t.get("caption_blocks", []) or ([t.get("caption_block")] if t.get("caption_block") else [])
        quote = next((str(block_text.get(cb, "")).strip() for cb in cap_blocks
                      if str(block_text.get(cb, "")).strip()), "")
        if quote:
            # A caption block may end with a line-break hyphen fragment ("meth-");
            # verification normalises it away against the next line, so trim it.
            quote = re.sub(r"-\s*$", "", quote).strip() or quote
        if not quote and t.get("caption"):
            quote = t["caption"]
        if not quote:
            first_cell = ""
            for row in rows or []:
                for cell in (row or []):
                    if str(cell).strip():
                        first_cell = str(cell).strip()
                        break
                if first_cell:
                    break
            if first_cell:
                quote = first_cell[:160]
            elif t.get("text"):
                quote = t["text"].splitlines()[0][:160]
            else:
                quote = f"Table {t['id']}"
        ev.append({
            "id": f"E{len(ev)+1}", "claim": f"表格：{t['id']} (p.{t['page']})",
            "quote": quote, "locator": f"paper p.{t['page']} table {t['id']}",
            "blocks": cap_blocks,
            "kind": "derived", "verified": _match_quote(quote, corpus),
        })
    for f in parsed.get("figures", []):
        caption = (f.get("caption") or "").strip()
        if not caption:
            # A figure without a detected caption is still located via its bbox
            # in primary_result.document.figures; there is no verbatim quote to
            # check, so do not fabricate one.
            continue
        cap_blocks = f.get("caption_blocks", []) or ([f.get("caption_block")] if f.get("caption_block") else [])
        quote = next((str(block_text.get(cb, "")).strip() for cb in cap_blocks
                      if str(block_text.get(cb, "")).strip()), caption)
        if quote:
            quote = re.sub(r"-\s*$", "", quote).strip() or quote
        ev.append({
            "id": f"E{len(ev)+1}", "claim": f"图注：{caption[:80]}",
            "quote": quote, "locator": f"paper p.{f['page']} figure {f['id']}",
            "blocks": cap_blocks,
            "kind": "direct", "verified": _match_quote(quote, corpus),
        })
    for e in parsed.get("formulas", [])[:30]:
        # Structural evidence must quote an actual source block. normalized_text
        # may contain a heuristic symbol repair (e.g. X -> ∑) and cannot itself
        # be required to occur verbatim in the PDF extraction.
        quote = block_text.get(e.get("block", ""), "").strip() or e.get("text", "")
        ev.append({
            "id": f"E{len(ev)+1}", "claim": f"公式：{quote[:60]}",
            "quote": quote, "locator": f"paper p.{e['page']} [{e.get('block','')}]",
            "blocks": e.get("blocks", []) or ([e.get("block")] if e.get("block") else []),
            "kind": "direct", "verified": _match_quote(quote, corpus),
        })
    for n in parsed.get("footnotes", [])[:20]:
        quote = n.get("quote", n.get("text", ""))
        ev.append({
            "id": f"E{len(ev)+1}", "claim": f"脚注：{quote[:60]}",
            "quote": quote, "locator": f"paper p.{n['page']} [{n.get('block','')}]",
            "blocks": n.get("blocks", []) or ([n.get("block")] if n.get("block") else []),
            "kind": "direct", "verified": _match_quote(quote, chrome_corpus),
        })
    for item in ev:
        # Automatic structural evidence is not an Agent answer and must not be
        # subjected to answer-number or table-cell provenance rules.
        item["source"] = "finalize.structure"
    return ev


def _build_coverage(parsed: dict) -> dict:
    required = ["标题", "作者", "单位", "摘要", "章节", "正文段落", "表格", "图表位置",
                "图表题注", "公式", "公式编号", "参考文献", "页眉页脚处理", "脚注"]
    have = []
    meta = parsed.get("title_meta", {})
    if meta.get("title"):
        have.append("标题")
    if meta.get("authors"):
        have.append("作者")
    if meta.get("affiliations"):
        have.append("单位")
    if meta.get("abstract"):
        have.append("摘要")
    if any(not s.get("synthetic") for s in parsed.get("sections", [])):
        have.append("章节")
    if any(s.get("paragraphs") for s in parsed.get("sections", [])) or any(
            b["type"] in ("text", "caption") for b in parsed.get("blocks", [])):
        have.append("正文段落")
    if parsed.get("tables"):
        have.append("表格")
    if any(f.get("bbox") for f in parsed.get("figures", [])) or parsed.get("tables"):
        have.append("图表位置")
    if any(f.get("caption") for f in parsed.get("figures", [])) or any(
            t.get("caption") for t in parsed.get("tables", [])):
        have.append("图表题注")
    if parsed.get("formulas"):
        have.append("公式")
    if any(e.get("number") for e in parsed.get("formulas", [])):
        have.append("公式编号")
    if parsed.get("references"):
        have.append("参考文献")
    cc = parsed.get("chrome_counts", {})
    if cc.get("header") or cc.get("footer") or cc.get("page_number"):
        have.append("页眉页脚处理")
    if parsed.get("footnotes"):
        have.append("脚注")
    have = list(dict.fromkeys(have))  # de-dup
    missing = [r for r in required if r not in have]
    done = len(have)
    return {"required": len(required), "done": done,
            "rate": round(done / len(required), 3) if required else 0,
            "missing": missing, "notes": ""}


def _build_missing_information(parsed: dict, missing: list) -> list:
    """List which required answer fields are empty and why.

    Required fields come from the completeness rubric (title / authors /
    affiliations / abstract / sections / paragraphs / tables / figures+table
    captions / formulas / formula numbers / references / header-footer-page
    handling / footnotes). An empty required field is never silently dropped:
    it is reported here with a concrete reason and downgrades status to
    `partial` (or `failed` when nothing was parsed at all).
    """
    reasons = {
        "标题": "未检测到论文标题（首页元数据提取失败或原文未报告）",
        "作者": "未检测到作者（首页元数据提取失败或原文未报告）",
        "单位": "未检测到作者单位（首页元数据提取失败或原文未报告）",
        "摘要": "未检测到摘要（首页元数据提取失败或原文未报告）",
        "章节": "未检测到章节层级（标题识别失败或原文无章节）",
        "正文段落": "未提取到正文段落（无文字层或解析失败）",
        "表格": "未检测到表格（原文未报告或表格解析失败）",
        "图表位置": "未检测到图表（原文未报告或图表定位失败）",
        "图表题注": "未检测到图表题注（原文未报告或题注识别失败）",
        "公式": "未检测到公式（原文未报告或公式识别失败）",
        "公式编号": "未检测到公式编号（原文未报告或公式识别失败）",
        "参考文献": "未检测到参考文献（原文未报告或参考文献识别失败）",
        "页眉页脚处理": "未检测到页眉/页脚/页码（原文未报告或版面识别失败）",
        "脚注": "未检测到脚注（原文未报告或脚注识别失败）",
    }
    out = []
    if not parsed.get("blocks") and not parsed.get("source", {}).get("file"):
        out.append({
            "field": "pdf", "required": True, "value": None,
            "reason": "材料缺失：未发现输入 PDF",
        })
    for m in missing:
        out.append({
            "field": m, "required": True, "value": None,
            "reason": reasons.get(m, "未检测到该结构（原文未报告或解析失败）"),
        })
    return out


_CONTRACT_VALUE_MISSING = object()


def _has_contract_value(value) -> bool:
    """Return whether an Agent supplied a meaningful, non-empty value.

    Numeric zero and False are valid answers; empty strings/containers and null
    are not.  In particular, finalize never manufactures a value to satisfy the
    contract.
    """
    if value is _CONTRACT_VALUE_MISSING or value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple, set)):
        return bool(value)
    return True


def _system_contract_value_valid(field: str, value) -> bool:
    if value is _CONTRACT_VALUE_MISSING or value is None:
        return False
    if field == "case_id":
        return bool(str(value).strip())
    if field == "status":
        return value in ("ok", "partial", "failed")
    if field == "case_status":
        return value in ("complete", "incomplete", "blocked", "failed")
    # Empty arrays/objects are valid system observations (e.g. errors=[]).
    # A contract summary may be empty at this pre-finalization check; finalize
    # writes the real run summary before serializing the result.
    return True


def _primary_contract_value(primary: dict, requested_key: str):
    """Resolve a required key below primary_result, including dotted paths."""
    key = requested_key.strip()
    for prefix in ("result.primary_result.", "primary_result.", "result."):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    if key in ("result", "primary_result"):
        return primary
    value = primary
    for part in key.split(".") if key else []:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return _CONTRACT_VALUE_MISSING
    return value


def _contract_field_name(requested_key: str) -> str:
    key = requested_key.strip()
    if key == "result":
        return "primary_result"
    if key.startswith("result."):
        key = key[len("result."):]
    if key == "primary_result" or key.startswith("primary_result."):
        return key
    return f"primary_result.{key}" if key else "primary_result"


def _contract_required_keys(contract: dict) -> list[str]:
    raw_keys = contract.get("required_keys", [])
    if isinstance(raw_keys, str):
        raw_keys = [raw_keys]
    if not isinstance(raw_keys, list) or not raw_keys:
        # Also accept the common JSON-Schema-shaped contract used by cases:
        # {"required": ["answer"], "properties": {...}}.
        raw_keys = contract.get("required", [])
    if not isinstance(raw_keys, list):
        return []
    return [key.strip() for key in raw_keys if isinstance(key, str) and key.strip()]


def _relative_contract_path(requested_key: str) -> list[str]:
    key = requested_key.strip()
    for prefix in ("result.primary_result.", "primary_result.", "result."):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    if key in ("result", "primary_result"):
        return []
    return [part for part in key.split(".") if part]


def _path_value(root, parts: list[str]):
    value = root
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return _CONTRACT_VALUE_MISSING
    return value


def _mirror_contract_values(result: dict, primary: dict, contract: dict) -> dict:
    """Mirror required answers at the result root without replacing system fields."""
    reserved = set(C._RESULT_FIELDS) | {"parse", "case_status"}
    checked = passed = 0
    issues = []
    for requested in _contract_required_keys(contract):
        parts = _relative_contract_path(requested)
        if not parts:
            continue
        checked += 1
        value = _path_value(primary, parts)
        existing = _path_value(result, parts)
        if parts[0] in reserved:
            if not _system_contract_value_valid(parts[0], existing):
                issues.append({"field": ".".join(parts), "reason": "合同要求的保留系统字段不存在或状态值无效"})
            elif parts[0] in ("case_id", "summary") and value is not _CONTRACT_VALUE_MISSING and existing != value:
                issues.append({"field": ".".join(parts),
                               "reason": "合同保留字段与 primary_result 中明确提供的值不一致"})
            else:
                # System-owned fields are validated at the root; no Agent mirror
                # is needed and an empty errors/uncertainty array is valid.
                passed += 1
            continue
        if value is _CONTRACT_VALUE_MISSING:
            issues.append({"field": ".".join(parts), "reason": "合同根镜像失败：primary_result 中无此值"})
            continue
        # Parent/child requirements may arrive in either order.  An already
        # correct mirrored descendant needs no traversal or mutation.
        if existing == value:
            passed += 1
            continue
        cursor = result
        conflict = False
        for index, part in enumerate(parts[:-1]):
            next_is_index = parts[index + 1].isdigit()
            if isinstance(cursor, dict):
                child = cursor.get(part)
                if child is None:
                    child = [] if next_is_index else {}
                    cursor[part] = child
            elif isinstance(cursor, list) and part.isdigit():
                position = int(part)
                while len(cursor) <= position:
                    cursor.append(None)
                child = cursor[position]
                if child is None:
                    child = [] if next_is_index else {}
                    cursor[position] = child
            else:
                conflict = True
                break
            if not isinstance(child, (dict, list)):
                conflict = True
                break
            cursor = child
        last = parts[-1]
        if not conflict:
            if isinstance(cursor, dict):
                cursor[last] = value
            elif isinstance(cursor, list) and last.isdigit():
                position = int(last)
                while len(cursor) <= position:
                    cursor.append(None)
                cursor[position] = value
            else:
                conflict = True
        if conflict:
            issues.append({"field": ".".join(parts), "reason": "合同根镜像路径与现有非标量值冲突"})
            continue
        passed += 1
    return {"checked": checked, "passed": passed, "failed": checked - passed, "issues": issues}


def _evidence_page(item: dict, total_pages: int):
    raw = item.get("page")
    if isinstance(raw, int) and not isinstance(raw, bool):
        page = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        page = int(raw.strip())
    else:
        match = re.search(r"\bpaper\s+p\.(\d+)\b", str(item.get("locator", "")), re.IGNORECASE)
        page = int(match.group(1)) if match else None
    if page is None or page < 1 or (total_pages > 0 and page > total_pages):
        return None
    return page


def _quote_location_valid(item: dict, parsed: dict, page: int) -> bool:
    """Match a quote in one block, or in an explicitly listed block sequence."""
    page_blocks = [block for block in parsed.get("blocks", []) if block.get("page") == page]
    known = {str(block.get("id")): block for block in page_blocks}
    block_ids = []
    if item.get("block"):
        block_ids.append(str(item["block"]))
    if isinstance(item.get("blocks"), list):
        block_ids.extend(str(value) for value in item["blocks"])
    match = re.search(r"\[([A-Za-z0-9_-]+)\]", str(item.get("locator", "")))
    if match:
        block_ids.append(match.group(1))
    block_ids = list(dict.fromkeys(block_ids))
    quote = item.get("quote", "")
    if not quote:
        return False
    if block_ids:
        if not all(block_id in known for block_id in block_ids):
            return False
        # Preserve document order and permit only explicitly addressed blocks.
        selected = [known[block_id] for block_id in block_ids]
        ordered_ids = {str(block.get("id")) for block in selected}
        ordered = [block for block in page_blocks if str(block.get("id")) in ordered_ids]
        return _match_quote(quote, "\n".join(str(block.get("text", "")) for block in ordered))
    # Without a block locator, a quote must be continuous within one original
    # block; joining arbitrary blocks on the page would permit fabricated text.
    return any(_match_quote(quote, str(block.get("text", ""))) for block in page_blocks)


# Latin identifiers containing digits (F1, v42, GPT-4) are atomic identifiers,
# not bare numbers.  Chinese-adjacent digits remain ordinary numeric tokens.
_NUMBER_RE = re.compile(r"[-+\u2212]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?[%‰‱]?")
_IDENTIFIER_RE = re.compile(r"(?<![\d.])[A-Za-z][A-Za-z0-9_]*(?:[-_][A-Za-z0-9]+)*")


def _numeric_tokens(value) -> Counter:
    if value is _CONTRACT_VALUE_MISSING or value is None:
        return Counter()
    if isinstance(value, bool):
        return Counter()
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[–—―−]", "-", text)
    text = re.sub(r"(?<=\d)\s+([%‰‱])", r"\1", text)
    tokens = Counter()
    masked = list(text)
    for match in _IDENTIFIER_RE.finditer(text):
        token = match.group(0)
        if any(char.isdigit() for char in token):
            tokens[("id", token.lower())] += 1
            for index in range(match.start(), match.end()):
                masked[index] = " "
    numeric_text = "".join(masked)
    for match in _NUMBER_RE.finditer(numeric_text):
        token = match.group(0).replace(",", "")
        suffix = token[-1] if token and token[-1] in "%‰‱" else ""
        if suffix:
            token = token[:-1]
        try:
            decimal_value = Decimal(token)
            # Decimal.normalize() uses the active context and otherwise rounds
            # integers longer than 28 digits, conflating distinct source values.
            with localcontext() as context:
                context.prec = max(50, len(decimal_value.as_tuple().digits) + 2)
                number = str(decimal_value.normalize())
        except (InvalidOperation, ValueError):
            continue
        tokens[("number", number + suffix)] += 1
    return tokens


def _missing_numbers(expected: Counter, quoted: Counter) -> list[str]:
    missing = expected - quoted
    return [(token if kind == "id" else token) for (kind, token), count in missing.items()
            for _ in range(count)]


def _decimal_arithmetic_matches(derivation: str, answer) -> bool:
    """Safely recompute simple arithmetic with exact rational operations.

    Decimal parses every literal exactly, then Fraction avoids context rounding.
    Only numeric literals, parentheses, unary signs, and + - * / are accepted.
    Extreme exponents and all other transformations remain unverified.
    """
    if not isinstance(derivation, str) or len(derivation) > 300:
        return False
    expression = derivation.split("=", 1)[0].strip()
    expression = unicodedata.normalize("NFKC", expression)
    expression = re.sub(r"[–—―−]", "-", expression).replace("×", "*").replace("÷", "/")
    tokens = list(_numeric_tokens(answer).items())
    if len(tokens) != 1 or tokens[0][1] != 1:
        return False
    (kind, token), _count = tokens[0]
    if kind != "number" or token[-1:] in ("%", "‰", "‱"):
        return False

    def exact_literal(text):
        value = Decimal(text)
        if not value.is_finite() or abs(value.adjusted()) > 10000:
            raise ValueError("extreme numeric exponent")
        return Fraction(value)

    try:
        expected = exact_literal(token)
        tree = ast.parse(expression, mode="eval")

        def evaluate(node):
            if isinstance(node, ast.Expression):
                return evaluate(node.body)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return exact_literal(ast.get_source_segment(expression, node) or str(node.value))
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                value = evaluate(node.operand)
                return value if isinstance(node.op, ast.UAdd) else -value
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                left, right = evaluate(node.left), evaluate(node.right)
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                return left / right
            raise ValueError("unsupported arithmetic")

        return evaluate(tree) == expected
    except (ArithmeticError, SyntaxError, ValueError, TypeError, InvalidOperation):
        return False


def _declared_unavailable(value) -> str:
    if isinstance(value, dict) and value.get("status") in ("not_reported", "cannot_determine"):
        return value["status"]
    return ""


def _absence_search_ok(item: dict, parsed: dict, corpus: str, chrome_corpus: str) -> bool:
    """Verify only the declared literal search, never a semantic proof of absence."""
    terms = item.get("search_terms")
    if (not isinstance(terms, list) or not terms or item.get("quote")
            or not str(item.get("search_scope", "")).strip()
            or not str(item.get("locator", "")).strip()):
        return False
    haystack = C.normalize_quote_corpus(corpus + "\n" + chrome_corpus).casefold()
    return all(C.normalize_quote(str(term)).casefold() not in haystack
               for term in terms if str(term).strip()) and all(str(term).strip() for term in terms)


def _scalar_leaves(value, prefix: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], object]]:
    if isinstance(value, dict):
        return [leaf for key, child in value.items()
                for leaf in _scalar_leaves(child, prefix + (str(key),))]
    if isinstance(value, list):
        return [leaf for index, child in enumerate(value)
                for leaf in _scalar_leaves(child, prefix + (str(index),))]
    return [(prefix, value)]


def _evidence_field_covers(item_field, target_parts: list[str]) -> bool:
    """Accept an exact field link or a verified parent-level link.

    The topic rubric asks for evidence on key conclusions, not one document per
    scalar leaf.  Numeric and table checks below still run per target, so a
    parent quote is usable only when it contains the answer's own numbers.
    """
    if not isinstance(item_field, str):
        return False
    parts = _relative_contract_path(item_field)
    return parts == target_parts or (len(parts) < len(target_parts)
                                     and target_parts[:len(parts)] == parts)


def _check_answer_evidence(primary: dict, evidence: list, contract: dict,
                           generated_primary: dict) -> dict:
    """Require exact leaf-level evidence links and source all numbers/identifiers."""
    checked = passed = 0
    issues = []
    custom = [item for item in evidence if isinstance(item, dict)
              and item.get("source") != "finalize.structure"]
    for requested in _contract_required_keys(contract):
        parts = _relative_contract_path(requested)
        if parts and parts[0] in set(C._RESULT_FIELDS) | {"parse", "case_status"}:
            if not (parts[0] == "summary" and _path_value(primary, parts) is not _CONTRACT_VALUE_MISSING):
                continue
        actual = primary if not parts else _path_value(primary, parts)
        parser_value = primary if not parts else _path_value(generated_primary, parts)
        if actual is _CONTRACT_VALUE_MISSING:
            checked += 1
            issues.append({"field": ".".join(parts), "reason": "必填答案为空，无法建立答案证据链"})
            continue
        # A scalar parser-owned artifact/path needs no paper-answer evidence.
        if (parser_value is not _CONTRACT_VALUE_MISSING and actual == parser_value
                and not isinstance(actual, (dict, list))):
            continue
        unavailable = _declared_unavailable(actual)
        if unavailable:
            checked += 1
            field = ".".join(parts)
            linked = [item for item in custom
                      if _evidence_field_covers(item.get("field"), parts)
                      and item.get("verified")]
            required_shape = (str(actual.get("reason", "")).strip()
                              and str(actual.get("search_scope", "")).strip()
                              and isinstance(actual.get("search_terms"), list)
                              and bool(actual["search_terms"]))
            if unavailable == "not_reported":
                linked = [item for item in linked if item.get("kind") == "absence"]
            if required_shape and linked:
                passed += 1
            else:
                issues.append({"field": field,
                               "reason": "声明未报告/无法判断须含 reason、search_scope、search_terms，并有关联验证证据"})
            continue
        leaves = _scalar_leaves(actual)
        targets = [(parts + list(leaf_path), value) for leaf_path, value in leaves]
        if not targets:
            if parser_value is not _CONTRACT_VALUE_MISSING:
                continue  # valid observed empty parser collection
            checked += 1
            issues.append({"field": ".".join(parts), "reason": "必填答案为空容器，无法建立答案证据链"})
            continue
        for target_parts, target_value in targets:
            # Apply the parser exemption to each leaf, not to an entire parent
            # such as document; Agent-added descendants remain answer-owned.
            parser_leaf = _path_value(generated_primary, target_parts)
            if parser_leaf is not _CONTRACT_VALUE_MISSING and parser_leaf == target_value:
                continue
            checked += 1
            field = ".".join(target_parts)
            linked = [item for item in custom
                      if _evidence_field_covers(item.get("field"), target_parts)]
            linked_verified = [item for item in linked if item.get("verified")]
            if not linked_verified:
                issues.append({"field": field,
                               "reason": "必填答案叶节点缺少经连续 quote 与物理页码验证的 evidence.field 关联"})
                continue
            quoted = Counter()
            for item in linked_verified:
                quoted.update(_numeric_tokens(item.get("quote", "")))
            expected = _numeric_tokens(target_value)
            missing = _missing_numbers(expected, quoted)
            derived_items = [item for item in linked_verified if item.get("kind") == "derived"]
            derived_ok = True
            for item in derived_items:
                operands = item.get("operands")
                if not isinstance(operands, list) or not str(item.get("derivation", "")).strip():
                    derived_ok = False
                    break
                operand_tokens = Counter()
                for operand in operands:
                    operand_tokens.update(_numeric_tokens(operand))
                if (operand_tokens - _numeric_tokens(item.get("quote", ""))
                        or not _decimal_arithmetic_matches(item.get("derivation", ""), target_value)):
                    derived_ok = False
                    break
            if missing:
                specialized = [item for item in linked_verified
                               if item.get("kind") in ("translation", "derived")]
                # Translation permits localized numeric words; derived evidence
                # has already undergone unconditional operand/arithmetic checks.
                if specialized and derived_ok:
                    missing = []
            value_mismatch = False
            for item in linked_verified:
                if "value" not in item:
                    continue
                evidence_tokens = _numeric_tokens(item["value"])
                if expected or evidence_tokens:
                    value_mismatch = value_mismatch or evidence_tokens != expected
                else:
                    actual_text = C.normalize_quote(str(target_value))
                    evidence_text = C.normalize_quote(str(item["value"]))
                    value_mismatch = value_mismatch or not actual_text or actual_text != evidence_text
            for item in linked:
                item["answer_numbers_verified"] = not missing and not value_mismatch and derived_ok
            if missing:
                issues.append({"field": field, "reason": "答案数字/标识符未在关联 quote 中找到，或派生操作数/精确算术未通过",
                               "missing_numbers": missing})
                continue
            if not derived_ok:
                issues.append({"field": field, "reason": "派生证据的操作数未全部来自 quote，或精确算术结果不等于答案"})
                continue
            if value_mismatch:
                issues.append({"field": field, "reason": "答案叶节点值与 evidence.value 不一致"})
                continue
            passed += 1
    return {"checked": checked, "passed": passed, "failed": checked - passed, "issues": issues}


def _match_table_label(rows: list, label: str, column: bool = False):
    target = C.normalize_quote(label)
    if not target:
        return None
    candidates = []
    if column:
        if not rows:
            return None
        for index, cell in enumerate(rows[0]):
            normalized = C.normalize_quote(str(cell or ""))
            if normalized == target or target in normalized:
                candidates.append(index)
    else:
        for index, row in enumerate(rows):
            for cell in row:
                normalized = C.normalize_quote(str(cell or ""))
                if normalized == target or target in normalized:
                    candidates.append(index)
                    break
    return candidates[0] if len(candidates) == 1 else None


def _table_evidence_results(evidence: list, parsed: dict, primary: dict, contract: dict) -> list[dict]:
    results = []
    required = ("table", "row", "column", "value")
    for item in evidence:
        if not isinstance(item, dict) or item.get("source") == "finalize.structure":
            continue
        if not any(key in item for key in ("table", "row", "column")):
            continue
        present = [key for key in required if key in item]
        result = {"id": item.get("id"), "passed": False, "reason": ""}
        results.append(result)
        if len(present) != 4:
            result["reason"] = "表格答案证据必须同时提供 table、row、column、value"
            continue
        if not _has_contract_value(item["value"]):
            result["reason"] = "表格答案 evidence.value 不得为空"
            continue
        table_needle = str(item["table"])
        candidates = [t for t in parsed.get("tables", [])
                      if str(t.get("id")) == table_needle
                      or table_needle in str(t.get("caption", ""))]
        if len(candidates) != 1:
            result["reason"] = "表格 ID/caption 未找到或匹配不唯一"
            continue
        table = candidates[0]
        rows = table.get("rows") or []
        row_spec, col_spec = item["row"], item["column"]
        row_index = row_spec if isinstance(row_spec, int) and not isinstance(row_spec, bool) else None
        col_index = col_spec if isinstance(col_spec, int) and not isinstance(col_spec, bool) else None
        if row_index is None and isinstance(row_spec, str):
            row_index = _match_table_label(rows, row_spec)
        if col_index is None and isinstance(col_spec, str):
            col_index = _match_table_label(rows, col_spec, column=True)
        if row_index is None or col_index is None:
            result["reason"] = "row/column 标签未找到或匹配不唯一；整数索引按 0 基解释"
            continue
        if not (0 <= row_index < len(rows) and isinstance(rows[row_index], list)
                and 0 <= col_index < len(rows[row_index])):
            result["reason"] = "row/column 索引超出表格网格"
            continue
        cell = str(rows[row_index][col_index] or "")
        expected = _numeric_tokens(item["value"])
        numeric_ok = bool(expected) and not (expected - _numeric_tokens(cell))
        normalized_value = C.normalize_quote(str(item["value"]))
        text_ok = not expected and bool(normalized_value) and normalized_value in C.normalize_quote(cell)
        if not (numeric_ok or text_ok):
            result["reason"] = f"表格单元格为 {cell!r}，与答案 value={item['value']!r} 不一致"
            continue
        field = item.get("field")
        if isinstance(field, str) and field.strip():
            parts = _relative_contract_path(field)
            actual = _path_value(primary, parts)
            if actual is _CONTRACT_VALUE_MISSING:
                result["reason"] = "表格证据关联的必填答案不存在"
                continue
            if not isinstance(actual, (dict, list)):
                actual_numbers = _numeric_tokens(actual)
                evidence_numbers = _numeric_tokens(item["value"])
                if actual_numbers or evidence_numbers:
                    consistent = actual_numbers == evidence_numbers
                else:
                    actual_text = C.normalize_quote(str(actual))
                    consistent = bool(actual_text) and actual_text == normalized_value
                if not consistent:
                    result["reason"] = "合同答案值与表格 evidence.value 不一致"
                    continue
        result["passed"] = True
        result["page"] = table.get("page")
        item["table_verified"] = True
    by_id = {result.get("id"): result for result in results}
    for requested in _contract_required_keys(contract):
        parts = _relative_contract_path(requested)
        actual = _path_value(primary, parts)
        if not isinstance(actual, (dict, list)):
            continue
        linked = [item for item in evidence if isinstance(item, dict)
                  and isinstance(item.get("field"), str)
                  and _relative_contract_path(item["field"]) == parts
                  and all(key in item for key in required)]
        if not linked or not all(item.get("table_verified") for item in linked):
            continue
        actual_numbers = _numeric_tokens(actual)
        evidence_numbers = Counter()
        for item in linked:
            evidence_numbers.update(_numeric_tokens(item["value"]))
        mismatched = actual_numbers != evidence_numbers
        if not actual_numbers:
            normalized_actual = C.normalize_quote(json.dumps(actual, ensure_ascii=False))
            mismatched = any(C.normalize_quote(str(item["value"])) not in normalized_actual
                             for item in linked)
        if mismatched:
            for item in linked:
                item["table_verified"] = False
                result = by_id.get(item.get("id"))
                if result is not None:
                    result["passed"] = False
                    result["reason"] = "复合合同答案与全部表格 evidence.value 的数字/文本覆盖不一致"
    for item in evidence:
        if isinstance(item, dict) and any(key in item for key in ("table", "row", "column")):
            item.setdefault("table_verified", False)
    return results


def _check_output_contract(contract: dict, primary: dict, out_dir: Path,
                           parser_owned: dict | None = None, result_root: dict | None = None) -> dict:
    """Check Agent-owned fields and files without creating placeholder output.

    ``required_keys`` are rooted at ``primary_result`` for compatibility with
    the existing contract.  Dotted paths (optionally prefixed by
    ``primary_result.``) address nested Agent answers.  ``notes_path`` and
    string entries in ``required_files`` name real, non-empty output files.
    """
    missing = []
    uncertainties = []
    produced_files = []
    checked = 0

    raw_keys = _contract_required_keys(contract)
    for index, raw_key in enumerate(raw_keys):
        checked += 1
        field = _contract_field_name(raw_key)
        parts = _relative_contract_path(raw_key)
        if parts and parts[0] in set(C._RESULT_FIELDS) | {"parse", "case_status"} and result_root is not None:
            if _system_contract_value_valid(parts[0], _path_value(result_root, parts)):
                continue
        if _has_contract_value(_primary_contract_value(primary, raw_key)):
            continue
        # Parser-owned empty collections are valid observed results (e.g. no
        # table detected), unlike an empty Agent-authored required answer.
        parser_value = _path_value(parser_owned, parts) if parser_owned is not None else _CONTRACT_VALUE_MISSING
        if (parser_value is not _CONTRACT_VALUE_MISSING
                and isinstance(parser_value, (list, dict, str)) and not _has_contract_value(parser_value)):
            continue
        locator = f"output_contract.required_keys[{index}]"
        reason = f"契约要求 {field} 为非空值，但 Agent 未提供；未自动补造该字段"
        missing.append({"field": field, "required": True, "value": None, "reason": reason})
        uncertainties.append({"id": f"contract-field:{field}", "reason": reason,
                              "locator": locator, "source": "finalize.output_contract"})

    file_requirements = []
    notes_path = contract.get("notes_path")
    if isinstance(notes_path, str) and notes_path.strip():
        file_requirements.append(("notes_path", notes_path.strip()))
    raw_files = contract.get("required_files", [])
    if isinstance(raw_files, str):
        raw_files = [raw_files]
    if isinstance(raw_files, list):
        for index, raw_file in enumerate(raw_files):
            if isinstance(raw_file, dict):
                raw_file = raw_file.get("path")
            if isinstance(raw_file, str) and raw_file.strip():
                file_requirements.append((f"required_files[{index}]", raw_file.strip()))

    seen_files = set()
    for contract_key, raw_path in file_requirements:
        if raw_path in seen_files:
            continue
        seen_files.add(raw_path)
        checked += 1
        path = Path(raw_path)
        if not path.is_absolute():
            path = out_dir / path
        try:
            resolved = path.resolve()
            resolved.relative_to(out_dir.resolve())
        except (OSError, ValueError):
            resolved = None
        exists = resolved is not None and resolved.is_file() and resolved.stat().st_size > 0
        if exists:
            produced_files.append((resolved, "markdown" if resolved.suffix.lower() in (".md", ".markdown") else "file"))
            continue
        field = f"artifact:{raw_path}"
        locator = f"output_contract.{contract_key}"
        reason = (f"契约文件 {raw_path} 不存在、为空或越出输出目录；未自动创建或补造内容")
        missing.append({"field": field, "required": True, "value": None, "reason": reason})
        uncertainties.append({"id": f"contract-file:{raw_path}", "reason": reason,
                              "locator": locator, "source": "finalize.output_contract"})

    return {"checked": checked, "failed": len(missing), "missing": missing,
            "uncertainty": uncertainties, "produced_files": produced_files}


def _derive_evidence_context(item: dict, parsed: dict, page) -> None:
    """Attach the containing block text to a verified Agent answer quote.

    `context` is computed by the script from the parsed block in which the
    quote was found (never claimed by the model): it lets a reviewer read the
    quote's immediate surroundings without re-rendering the PDF.
    """
    if item.get("context") or not page:
        return
    quote = C.normalize_quote(item.get("quote", ""))
    if not quote:
        return
    for block in parsed.get("blocks", []):
        if block.get("page") != page:
            continue
        text = C.normalize_quote(block.get("text", ""))
        if text and quote in text:
            item["context"] = {
                "page": page,
                "block": block.get("id"),
                "sentence": str(block.get("text", ""))[:600],
                "bbox": [block.get("x0"), block.get("y0"), block.get("x1"), block.get("y1")],
            }
            return


def main():
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    result = C.load_result()
    t0 = time.time()

    case_paths = C.discover_inputs(in_dir)["case_json"]
    if case_paths:
        raw_case = C.read_json(in_dir / case_paths[0], None)
        if not isinstance(raw_case, dict):
            C.record_error(result, "case.json is missing, unreadable, or not a JSON object", "finalize.input")
    case = _load_case(in_dir)
    initial_case_id = C.find_case_id(case)
    if initial_case_id == "unknown":
        initial_case_id = Path(in_dir).name or "unknown"
    result["case_id"] = initial_case_id
    result["output_contract"] = C.find_output_contract(case) or {}
    parsed = C.read_json(wk_dir / "parsed.json")
    if parsed is None:
        if not any(isinstance(e, dict) and e.get("where") == "finalize"
                   and e.get("message") == "work/parsed.json missing"
                   for e in result.get("errors", [])):
            C.record_error(result, "work/parsed.json missing", "finalize")
        result["status"] = "failed"
        result["parse"] = {"status": "failed", "pages": 0, "blocks": 0}
        result["case_status"] = "failed"
        result["summary"] = "No parsed structure available."
        result["missing_information"] = [{
            "field": "parsed", "required": True, "value": None,
            "reason": "材料缺失/解析失败：work/parsed.json 不存在",
        }]
        C.write_result(result)
        print(json.dumps({"status": "failed", "reason": "no parsed.json"}))
        return 0

    case_id = C.find_case_id(case)
    if case_id == "unknown":
        case_id = Path(in_dir).name or "unknown"
    contract = C.find_output_contract(case) or {}

    result["case_id"] = case_id
    result["output_contract"] = contract
    # Keep task-specific answers/translations added by the Agent.  Rebuild only
    # the deterministic parser-owned fields instead of erasing them at finalize.
    old_primary = result.get("primary_result", {}) if isinstance(result.get("primary_result"), dict) else {}
    generated_primary = _build_primary_result(parsed, out_dir)
    parser_owned_primary = copy.deepcopy(generated_primary)
    old_document = old_primary.get("document", {}) if isinstance(old_primary.get("document"), dict) else {}
    generated_primary["document"] = {**old_document, **generated_primary["document"]}
    result["primary_result"] = {**old_primary, **generated_primary}
    contract_summary = result["primary_result"].get("summary") if any(
        _relative_contract_path(key) == ["summary"] for key in _contract_required_keys(contract)) else None
    if _has_contract_value(contract_summary):
        result["summary"] = contract_summary
    mirror_check = _mirror_contract_values(result, result["primary_result"], contract)
    contract_check = _check_output_contract(contract, result["primary_result"], out_dir,
                                            parser_owned_primary, result)

    corpus = C.read_text(out_dir / "extracted_text.md")
    chrome_corpus = C.read_text(out_dir / "extracted_chrome.md")
    old_evidence = result.get("evidence", []) if isinstance(result.get("evidence"), list) else []
    # Parser-owned structure evidence is rebuilt from the current parsed.json on
    # every run; keeping a stale copy from a previous parse would re-verify
    # removed sections / outdated quotes.  Only Agent-authored evidence survives.
    old_evidence = [e for e in old_evidence
                    if isinstance(e, dict) and e.get("source") != "finalize.structure"]
    evidence = []
    seen = set()
    for item in old_evidence + _build_evidence(parsed, corpus, chrome_corpus):
        if not isinstance(item, dict):
            continue
        item.setdefault("claim", f"Agent answer: {item.get('field', 'unscoped')}")
        item.setdefault("kind", "direct")
        item.setdefault("locator", f"paper p.{item['page']}" if item.get("page") is not None else "")
        key = json.dumps({name: item.get(name) for name in
                          ("claim", "quote", "locator", "field", "table", "row", "column", "value")},
                         ensure_ascii=False, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        item["id"] = f"E{len(evidence)+1}"
        page = _evidence_page(item, int(parsed.get("source", {}).get("pages", 0) or 0))
        if item.get("kind") == "absence":
            target = (_path_value(result["primary_result"], _relative_contract_path(item.get("field", "")))
                      if isinstance(item.get("field"), str) else _CONTRACT_VALUE_MISSING)
            location_ok = (_declared_unavailable(target) == "not_reported"
                           and _absence_search_ok(item, parsed, corpus, chrome_corpus))
        else:
            if page is not None:
                item["page"] = page
            # Quotes must be continuous within original block text on the claimed
            # physical page.  Generated PAGE markers and other pages are excluded.
            location_ok = page is not None and _quote_location_valid(item, parsed, page)
        item["verified"] = bool(location_ok)
        if item["verified"] and item.get("source") != "finalize.structure":
            _derive_evidence_context(item, parsed, page)
        evidence.append(item)
    result["evidence"] = evidence
    answer_check = _check_answer_evidence(result["primary_result"], evidence, contract, parser_owned_primary)
    table_results = _table_evidence_results(evidence, parsed, result["primary_result"], contract)

    # sources
    src = parsed.get("source", {})
    result["sources"] = [{
        "id": "S1", "file": src.get("file", ""), "kind": "pdf",
        "pages": src.get("pages", 0), "readable": bool(parsed.get("blocks")),
        "text_layer": src.get("text_layer", False), "ocr": src.get("ocr", False),
        "text_backend": src.get("text_backend", "unknown"),
        "sha256": src.get("sha256", ""), "bytes": src.get("bytes", 0),
    }]

    result["coverage"] = _build_coverage(parsed)

    # verification
    checks = []
    total_ev = len(evidence)
    verified = sum(1 for e in evidence if e.get("verified"))
    checks.append({"id": "C1", "name": "quote 逐字匹配与物理页码范围", "checked": total_ev,
                   "passed": verified, "failed": total_ev - verified})
    files = [out_dir / "result.json", out_dir / "extracted_text.md", out_dir / "extracted_chrome.md"]
    present = [f for f in files if f.exists()]
    checks.append({"id": "C2", "name": "核心解析产物存在", "checked": len(files),
                   "passed": len(present), "failed": len(files) - len(present)})
    fields_ok = all(key in result for key in C._RESULT_FIELDS)
    contract_ok = result.get("output_contract") == contract
    checks.append({"id": "C3", "name": "17 基础字段、合同回填与答案根镜像",
                   "checked": 2 + mirror_check["checked"],
                   "passed": int(fields_ok) + int(contract_ok) + mirror_check["passed"],
                   "failed": int(not fields_ok) + int(not contract_ok) + mirror_check["failed"]})
    structural_missing = result["coverage"].get("missing", [])
    checks.append({"id": "C4", "name": "结构覆盖诊断（未检出不等同于原文缺失）",
                   "checked": result["coverage"].get("required", 0),
                   "passed": result["coverage"].get("done", 0),
                   "failed": 0, "warnings": len(structural_missing)})
    checks.append({"id": "C5", "name": "Agent 契约字段与文件产物履行",
                   "checked": contract_check["checked"],
                   "passed": contract_check["checked"] - contract_check["failed"],
                   "failed": contract_check["failed"]})
    checks.append({"id": "C6", "name": "必填答案证据关联与数字溯源",
                   "checked": answer_check["checked"], "passed": answer_check["passed"],
                   "failed": answer_check["failed"]})
    table_passed = sum(1 for item in table_results if item["passed"])
    checks.append({"id": "C7", "name": "表格答案 table/row/column/value 一致性",
                   "checked": len(table_results), "passed": table_passed,
                   "failed": len(table_results) - table_passed})
    # 模型复审 change_log：解析异常项由 Agent 复核（confirmed/corrected/dismissed）。
    # 未复核项只记 warning，不判失败——它提醒人工复核，而非阻断提交。
    changes = result.get("changes", []) if isinstance(result.get("changes"), list) else []
    changes = [c for c in changes if isinstance(c, dict)]
    pending_changes = [c for c in changes if c.get("status") == "pending_review"]
    bad_changes = [c for c in changes
                   if c.get("status") not in ("pending_review", "confirmed", "corrected", "dismissed")]
    checks.append({"id": "C8", "name": "模型复审 change_log（解析异常项复核状态）",
                   "checked": len(changes), "passed": len(changes) - len(pending_changes) - len(bad_changes),
                   "failed": 0, "warnings": len(pending_changes) + len(bad_changes)})
    fail_count = sum(c["failed"] for c in checks)
    warn_count = sum(c.get("warnings", 0) for c in checks)
    result["verification"] = {"checks": checks, "fail_count": fail_count, "warn_count": warn_count}

    # Advertise only files that actually exist; core text artifacts were missing
    # from V0's artifact list even after successful extraction.
    for path, kind in (((out_dir / "result.json", "json"),
                        (out_dir / "extracted_text.md", "markdown"),
                        (out_dir / "extracted_chrome.md", "markdown"))
                       + tuple(contract_check["produced_files"])):
        if path.is_file():
            result.setdefault("artifacts", []).append({"path": str(path), "kind": kind})
    # One entry per real file, spelled consistently: deduplicate on the
    # resolved path and rewrite every path to the resolved form, so a symlinked
    # output directory can never list the same artifact twice under two
    # spellings (the raw path and the resolved path are both valid strings for
    # one file).
    unique_artifacts = []
    seen_paths = set()
    for item in result.get("artifacts", []):
        if isinstance(item, dict) and item.get("path"):
            try:
                key = str(Path(item["path"]).resolve())
            except OSError:
                key = str(item["path"])
            if key not in seen_paths:
                seen_paths.add(key)
                item["path"] = key
                unique_artifacts.append(item)
    result["artifacts"] = unique_artifacts

    # honest status: derived from actual required-field values + verification,
    # never from optimism. `ok` requires every required answer field to be
    # non-empty AND evidence checks to pass; any empty required field or a
    # failed check downgrades to `partial`; total parse failure is `failed`.
    # Generic 14-category coverage is diagnostic, not a universal task contract.
    # Only actual input loss and explicit output_contract requirements belong in
    # required missing_information.
    missing_info = _build_missing_information(parsed, [])
    missing_info += contract_check["missing"]
    result["missing_information"] = missing_info
    result["coverage"]["notes"] = (
        f"{len(missing_info)} 项必填字段或契约产物缺失（详见 missing_information）"
        if missing_info else "必填字段与契约产物全部齐备"
    )
    errors = result.get("errors", [])
    degradations = result.get("degradations", [])
    parser_errors = [e for e in errors if str(e.get("where", "")).startswith("parse")]
    deck_required = _deck_is_required(in_dir, contract)
    case_errors = errors if deck_required else [
        e for e in errors if not str(e.get("where", "")).startswith(("build_deck", "render_preview"))]
    if not parsed.get("blocks"):
        parse_status = "failed"
    elif parser_errors:
        parse_status = "partial"
    else:
        parse_status = "ok"
    result["parse"] = {"status": parse_status, "pages": src.get("pages", 0),
                       "blocks": len(parsed.get("blocks", []))}
    if parse_status == "failed":
        case_status = "failed"
    elif contract_check["failed"]:
        case_status = "blocked"
    elif case_errors or fail_count > 0 or missing_info:
        case_status = "incomplete"
    else:
        case_status = "complete"
    result["case_status"] = case_status
    if parse_status == "failed":
        status = "failed"
    elif parse_status == "ok" and case_status == "complete":
        status = "ok"
    else:
        status = "partial"
    result["status"] = status

    if not _has_contract_value(contract_summary):
        scope = src.get("page_scope")
        scope_text = f"，按解析预算只解析 {len(scope)} 页（{scope}）" if scope else ""
        result["summary"] = (
            f"解析 {src.get('pages', 0)} 页{scope_text}、{len(parsed.get('blocks', []))} 个区块；"
            f"parse.status={parse_status}，case_status={case_status}；"
            f"结构覆盖 {result['coverage']['done']}/{result['coverage']['required']}，"
            f"证据核验 {verified}/{total_ev}。"
        )

    # Preserve Agent-reported uncertainty and add concrete geometry caveats.
    finalize_sources = {"finalize.output_contract", "finalize.root_mirror",
                        "finalize.answer_evidence", "finalize.table_evidence", "finalize.quote"}
    uncertainty = [item for item in result.get("uncertainty", [])
                   if isinstance(item, dict) and item.get("source") not in finalize_sources] \
        if isinstance(result.get("uncertainty"), list) else []
    uncertainty += [
        {"id": e["id"], "reason": "quote 未在提取文本中逐字匹配或物理页码无效，需人工复核",
         "locator": e.get("locator", ""), "source": "finalize.quote"}
        for e in evidence if not e.get("verified")
    ]
    for table in parsed.get("tables", []):
        if table.get("spans"):
            uncertainty.append({"id": table["id"], "reason": table.get("note", "合并单元格为几何推断"),
                                "locator": f"paper p.{table['page']} table {table['id']}"})
    for formula in parsed.get("formulas", []):
        if formula.get("symbol_repairs"):
            uncertainty.append({"id": formula["id"], "reason": "公式含跨 block 片段或启发式处理；raw_text 保留全部原提取片段，normalized_text 可能为空",
                                "locator": f"paper p.{formula['page']} [{formula.get('block', '')}]"})
    for item in evidence:
        if item.get("kind") == "absence" and item.get("verified"):
            uncertainty.append({"id": item["id"],
                                "reason": "仅验证声明检索词未在提取正文中出现，不构成语义不存在的证明",
                                "locator": item.get("locator", "")})
    for reference in parsed.get("references", []):
        if reference.get("normalization"):
            uncertainty.append({"id": reference["id"], "reason": reference["normalization"],
                                "locator": f"paper p.{reference['page']} [{reference.get('block', '')}]"})
    for figure in parsed.get("figures", []):
        if figure.get("method") == "caption-only":
            uncertainty.append({"id": figure["id"], "reason": "仅检测到图注，图形区域 bbox 未恢复",
                                "locator": f"paper p.{figure['page']} [{figure.get('block', '')}]"})
    # Append finalize-owned diagnostics after parser caveats on every run so
    # exact array ordering, not just membership, remains idempotent.
    uncertainty += [{"id": f"root-mirror:{issue['field']}", "reason": issue["reason"],
                     "locator": f"primary_result.{issue['field']}", "source": "finalize.root_mirror"}
                    for issue in mirror_check["issues"]]
    uncertainty += [{"id": f"answer-evidence:{issue['field']}",
                     "reason": issue["reason"] + (
                         "：" + ", ".join(issue.get("missing_numbers", []))
                         if issue.get("missing_numbers") else ""),
                     "locator": f"primary_result.{issue['field']}", "source": "finalize.answer_evidence"}
                    for issue in answer_check["issues"]]
    uncertainty += [{"id": f"table-evidence:{item.get('id')}", "reason": item["reason"],
                     "source": "finalize.table_evidence"}
                    for item in table_results if not item["passed"]]
    uncertainty += contract_check["uncertainty"]
    unique_uncertainty = []
    seen_uncertainty = set()
    for item in uncertainty:
        if not isinstance(item, dict):
            continue
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen_uncertainty:
            seen_uncertainty.add(key)
            unique_uncertainty.append(item)
    result["uncertainty"] = unique_uncertainty

    # pending_human for missing structures; exact de-duplication keeps repeated
    # finalize calls idempotent, including the all-structures-missing failure.
    pending = result.get("pending_human", []) if isinstance(result.get("pending_human"), list) else []
    if parse_status != "ok":
        for m in result["coverage"].get("missing", []):
            pending.append({"item": m, "action": f"检查原文是否包含「{m}」；若缺失，在 notes 中说明"})
    unique_pending = []
    seen_pending = set()
    for item in pending:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen_pending:
            seen_pending.add(key)
            unique_pending.append(item)
    result["pending_human"] = unique_pending

    # runtime
    previous_elapsed = result.get("runtime", {}).get("elapsed_seconds", 0)
    result["runtime"]["elapsed_seconds"] = round(float(previous_elapsed) + time.time() - t0, 1)
    result["runtime"]["finalize_seconds"] = round(time.time() - t0, 1)
    result["runtime"]["script_versions"] = {
        "_common": "1.10.11", "parse_pdf": "1.10.11", "finalize": "1.10.11",
    }

    C.write_result(result)
    print(json.dumps({"status": status, "case_id": case_id, "evidence": total_ev,
                      "verified": verified, "coverage": result["coverage"]["rate"],
                      "fail_count": fail_count}, ensure_ascii=False))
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
            r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
