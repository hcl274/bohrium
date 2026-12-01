#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""notes.py — 文献总结与结构化笔记：单脚本多子命令。

把一篇论文变成"与论文自身章节对齐、字段齐备、可回链复核、可继续复用"的笔记。

子命令：
  extract   解析 PDF、识别章节、写 sections.json + extraction_index.json + 早期 partial result
  show      打印章节骨架（供 agent 读结构后逐节笔记）
  check     核验 notes.json（quote 逐字、锚点、覆盖率），写 verification.json
  query     对 output/knowledge.jsonl 做字段化关键词检索（可检索性入口）
  finalize  无条件组装 notes.md + knowledge.jsonl + result.json，按覆盖率规则定 status
  selftest  最小自检（空材料时也能产合法 result.json）

产物：
  output/notes.md              章节对齐表 + 分节笔记 + 证据表
  output/knowledge.jsonl       一行一条知识点
  output/extraction_index.json 切分与页映射（锚点核对用）
  output/result.json           17 字段 + output_contract 回填 + case_id

锚点优先级（见 SKILL.md）：p12 → §Methods ¶3 → L120-134 → 无页不写页码。
锚点状态：verified_page / verified_loose / verified_inline / not_found。
unknown 三分类严格分开：未报告 / 未覆盖 / 无法判断。

用法：python3 notes.py extract|show|check|query|finalize|selftest
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import _common as C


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


def _blocks_from_fitz(pdf_path: Path, fitz) -> list:
    blocks = []
    try:
        doc = fitz.open(str(pdf_path))
        for pno, page in enumerate(doc, start=1):
            for bi, b in enumerate(page.get_text("blocks")):
                if len(b) < 7 or b[6] != 0:
                    continue
                text = (b[4] or "").strip()
                if text:
                    blocks.append({"id": f"U{pno:04d}{bi:03d}", "page": pno,
                                   "x0": round(float(b[0]), 1), "y0": round(float(b[1]), 1),
                                   "x1": round(float(b[2]), 1), "y1": round(float(b[3]), 1),
                                   "text": text, "type": "text", "col": 0})
        doc.close()
    except Exception:
        pass
    return blocks


def _blocks_from_pdftotext_layout(pdf_path: Path) -> list:
    blocks = []
    try:
        rc, out, _ = C.run_cmd(["pdftotext", "-layout", str(pdf_path), "-"], timeout=300)
        if rc != 0:
            return blocks
        for pno, page in enumerate(out.split("\f"), start=1):
            y = 0
            for line in page.splitlines():
                if line.strip():
                    blocks.append({"id": f"U{pno:04d}{y:03d}", "page": pno,
                                   "x0": 0, "y0": y, "x1": 0, "y1": y + 12,
                                   "text": line.strip(), "type": "text", "col": 0})
                y += 12
    except Exception:
        pass
    return blocks


def _extract_blocks(pdf_path: Path) -> list:
    fitz = _try_import_fitz()
    if fitz:
        b = _blocks_from_fitz(pdf_path, fitz)
        if b:
            return b
    return _blocks_from_pdftotext_layout(pdf_path)


# ---------------------------------------------------------------------------
# Section detection
# ---------------------------------------------------------------------------

_HEADING_RE = re.compile(
    r"^\d+(\.\d+)*[\.\)]?\s+\S|"
    r"^(?:Abstract|Introduction|Background|Methods?|Materials?|Results?|"
    r"Discussion|Conclusion|Conclusions|References?|Acknowledgments?|"
    r"Appendix|Supplementary|Related Works?|Experimental Setup|"
    r"摘要|引言|方法|结果|讨论|结论|参考文献|致谢|附录)\b",
    re.IGNORECASE,
)

_CORE_HEADING = re.compile(
    r"Introduction|Background|Methods?|Materials?|Results?|Discussion|Conclusion|"
    r"Experimental|Approach|Proposed|Evaluation|Experiments|Analysis|"
    r"引言|方法|结果|讨论|结论|实验|方法|评估",
    re.IGNORECASE,
)


def _is_heading(text: str) -> bool:
    t = text.strip()
    return bool(_HEADING_RE.match(t)) and len(t) <= 80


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


def detect_sections(blocks: list) -> list:
    """Group ordered blocks into sections separated by headings.

    Returns (sections, heading_uncertainty): 后者记录「像标题但未按标题切分」的行，
    供 Agent 复核章节切分是否漏了自定义标题。
    """
    sections = []
    uncertain = []
    cur = None
    front_matter_done = False
    for b in blocks:
        if _is_heading(b["text"]):
            if cur is not None and cur["block_ids"]:
                sections.append(cur)
            cur = {"id": "", "heading": b["text"].strip(), "page": b["page"],
                   "block_ids": [], "text": "", "char_count": 0,
                   "level": _heading_level(b["text"]),
                   "is_core": bool(_CORE_HEADING.search(b["text"]))}
            front_matter_done = True
            continue
        if cur is None:
            # front matter before the first heading (title/authors/abstract)
            if not front_matter_done:
                cur = {"id": "", "heading": "Front matter", "page": b["page"],
                       "block_ids": [], "text": "", "char_count": 0, "level": 0, "is_core": False}
            else:
                continue
        if not cur["block_ids"] and _looks_like_heading(b["text"]):
            uncertain.append({"heading": b["text"].strip(), "page": b["page"]})
        cur["block_ids"].append(b["id"])
        cur["text"] += b["text"] + "\n"
        cur["char_count"] += len(b["text"])
    if cur is not None and cur["block_ids"]:
        sections.append(cur)

    for i, s in enumerate(sections, start=1):
        s["id"] = f"sec-{i:03d}"
        s["text_preview"] = s["text"][:600]
    return sections, uncertain


def _find_material(in_dir: Path):
    disc = C.discover_inputs(in_dir)
    if disc["pdfs"]:
        return "pdf", in_dir / disc["pdfs"][0], ""
    for rel in disc["files"]:
        p = in_dir / rel
        low = p.name.lower()
        if low.endswith((".txt", ".md", ".markdown")):
            return "text", p, C.read_text(p)
        if low.endswith((".html", ".htm")):
            return "text", p, re.sub(r"<[^>]+>", " ", C.read_text(p))
    for rel in disc["case_json"]:
        case = C.read_json(in_dir / rel, {})
        body = _find_embedded(case)
        if body:
            return "embedded", in_dir / rel, body
    return "none", None, ""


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


def _sections_from_text(text: str) -> list:
    """Fallback: split plain text by blank lines; detect heading lines."""
    paras = re.split(r"\n\s*\n", text)
    sections = []
    uncertain = []
    cur = None
    for p in paras:
        p = p.strip()
        if not p:
            continue
        if _is_heading(p):
            if cur and cur["block_ids"]:
                sections.append(cur)
            cur = {"id": "", "heading": p, "page": 1, "block_ids": [],
                   "text": "", "char_count": 0, "level": _heading_level(p),
                   "is_core": bool(_CORE_HEADING.search(p))}
            continue
        if cur is None:
            cur = {"id": "", "heading": "Front matter", "page": 1, "block_ids": [],
                   "text": "", "char_count": 0, "level": 0, "is_core": False}
        if not cur["block_ids"] and _looks_like_heading(p):
            uncertain.append({"heading": p, "page": 1})
        cur["block_ids"].append(f"P{len(cur['block_ids'])+1}")
        cur["text"] += p + "\n"
        cur["char_count"] += len(p)
    if cur and cur["block_ids"]:
        sections.append(cur)
    for i, s in enumerate(sections, start=1):
        s["id"] = f"sec-{i:03d}"
        s["text_preview"] = s["text"][:600]
    return sections, uncertain


# ---------------------------------------------------------------------------
# extract
# ---------------------------------------------------------------------------

def cmd_extract(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    started = time.time()
    kind, path, text = _find_material(in_dir)
    meta = {"kind": kind, "file": str(path) if path else "", "pages": 0, "text_layer": None}
    sections = []
    blocks = []
    full_text = ""
    if kind == "pdf":
        meta["pages"] = _page_count(path)
        meta["text_layer"] = _text_layer_present(path)
        blocks = _extract_blocks(path)
        sections, heading_uncertainty = detect_sections(blocks)
        full_text = "\n".join(b["text"] for b in blocks)
    elif kind in ("text", "embedded"):
        meta["text_layer"] = True
        sections, heading_uncertainty = _sections_from_text(text)
        full_text = text
    else:
        C.record_error(result, "no readable material (no PDF/TXT/DOCX/HTML or embedded body)", "extract.material")
        result["status"] = "failed"
        result["summary"] = "No readable input material discovered."
        C.write_result(result)
        return {"meta": meta, "sections": [], "blocks": [], "full_text": ""}

    page_text = {}
    for block in blocks:
        page_text.setdefault(str(block["page"]), []).append(block["text"])
    if kind in ("text", "embedded"):
        page_text["1"] = [full_text]
    index = {
        "page_text": {page: "\n".join(texts) for page, texts in page_text.items()},
        "meta": meta,
        "sections": sections,
        "heading_uncertainty": heading_uncertainty,
        "pages": sorted({b["page"] for b in blocks}) if blocks else [1],
        "block_count": len(blocks),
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

    result.setdefault("sources", []).append({
        "id": f"S{len(result['sources']) + 1}",
        "file": meta["file"], "kind": kind, "pages": meta["pages"],
        "readable": bool(sections), "text_layer": meta["text_layer"],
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
    return {"meta": meta, "sections": sections, "blocks": blocks, "full_text": full_text}


def cmd_show(wk_dir: Path) -> None:
    idx = C.read_json(wk_dir / "sections.json", {})
    sections = idx.get("sections", [])
    print(json.dumps({
        "meta": idx.get("meta", {}),
        "section_count": len(sections),
        "sections": [{"id": s["id"], "heading": s["heading"], "page": s["page"],
                      "char_count": s["char_count"], "is_core": s.get("is_core", False),
                      "level": s.get("level", 0), "preview": s.get("text_preview", "")[:200]}
                     for s in sections],
        "heading_uncertainty": idx.get("heading_uncertainty", []),
    }, ensure_ascii=False, indent=2))


def cmd_query(out_dir: Path, terms: list) -> None:
    """对 output/knowledge.jsonl 做字段化关键词检索，证明「用得上=可检索」。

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
    print(json.dumps({"terms": terms, "hit_count": len(hits), "hits": hits},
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


def _anchor_state(anchor: str, sections: list, full_text: str, pages: list | None = None) -> str:
    """Classify an anchor string into a verification state.

    页码锚点必须落在实际页码范围，否则判 not_found（防止 p99 在 5 页论文上被误判）。
    """
    if not anchor:
        return "not_found"
    norm = C.normalize_quote(anchor)
    m = re.search(r"\bp(\d+)\b", anchor, re.IGNORECASE)
    if m:
        page_no = int(m.group(1))
        if pages and page_no in pages:
            return "verified_page"
        return "not_found"
    # §Heading ¶N form：用去编号后的标题词匹配，避免 `1 Methods` 对不上 `§Methods`
    for s in sections:
        h = _heading_label(s["heading"])
        if h and h.lower() in norm.lower():
            return "verified_loose"
    if re.search(r"\bL\d+", anchor):
        return "verified_loose"
    # non-empty anchor without page/section/line: quote verified inline only
    return "verified_inline"


def _evidence_check(evidence: dict, sections: list, full_text: str, index: dict, section_id=None) -> dict:
    quote = C.normalize_quote(evidence.get("quote", ""))
    anchor = evidence.get("anchor", "")
    quote_ok = bool(quote) and quote in full_text
    state = _anchor_state(anchor, sections, full_text, index.get("pages"))
    if state != "not_found" and quote_ok:
        page = re.search(r"\bp(\d+)\b", anchor, re.I)
        heading = re.search(r"§([^¶]+)", anchor)
        page_text = index.get("page_text", {})
        if page and (page_text and quote not in C.normalize_quote(page_text.get(str(int(page[1])), ""))):
            state = "not_found"
        if heading:
            expected = _heading_label(heading[1]).casefold()
            heading_sections = [section for section in sections
                                if _heading_label(section["heading"]).casefold() == expected]
            if not any(quote in C.normalize_quote(section["text"]) for section in heading_sections):
                state = "not_found"
        if section_id is not None:
            if not any(section["id"] == section_id and quote in C.normalize_quote(section["text"])
                       for section in sections):
                state = "not_found"
    return {"quote_ok": quote_ok, "anchor": anchor, "anchor_state": state,
            "verified": quote_ok and state != "not_found"}


def cmd_check(wk_dir: Path, result: dict) -> dict:
    idx = C.read_json(wk_dir / "sections.json", {})
    sections = idx.get("sections", [])
    full_text = C.normalize_quote(
        (Path(C.output_dir()) / "extracted_text.md").read_text(encoding="utf-8")
        if (Path(C.output_dir()) / "extracted_text.md").exists()
        else "\n".join(s.get("text", "") for s in sections)
    )
    notes = _load_notes(wk_dir)
    section_notes = notes.get("section_notes", [])
    paper_card = notes.get("paper_card", {}) or {}
    knowledge = notes.get("knowledge_points", [])

    checks = []
    verified_citations = 0
    quote_not_found_count = 0
    anchor_not_found_count = 0
    def record(item, section_id=None):
        nonlocal verified_citations, quote_not_found_count, anchor_not_found_count
        check = _evidence_check(item, sections, full_text, idx, section_id)
        if check["verified"]:
            verified_citations += 1
        if not check["quote_ok"]:
            quote_not_found_count += 1
        if check["anchor_state"] == "not_found":
            anchor_not_found_count += 1
        checks.append({"section": section_id, "knowledge_id": item.get("id") if section_id is None else None,
                       **check})

    for sn in section_notes:
        for evidence in sn.get("evidence", []) or []:
            record(evidence, sn.get("id"))
    for point in knowledge:
        record(point)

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
         "passed": total_evidence - quote_not_found_count, "failed": quote_not_found_count},
        {"id": "C2", "name": "anchor_verified", "checked": total_evidence,
         "passed": total_evidence - anchor_not_found_count, "failed": anchor_not_found_count},
        {"id": "C3", "name": "paper_card_six_fields", "checked": 6,
         "passed": len(card_present), "failed": len(card_missing)},
    ]

    verification = {
        "checks": checks,
        "check_summary": check_summary,
        "verified_citations": verified_citations,
        "quote_not_found_count": quote_not_found_count,
        "anchor_not_found_count": anchor_not_found_count,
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
        "fail_count": verification["fail_count"],
        "warn_count": 0,
    }
    result["coverage"] = coverage
    C.write_result(result)
    print(json.dumps({
        "core_coverage": core_coverage, "noted_sections": noted_sections,
        "verified_citations": verified_citations,
        "quote_not_found": quote_not_found_count,
        "anchor_not_found": anchor_not_found_count,
        "paper_card_fields": len(card_present),
        "paper_card_missing": card_missing,
        "knowledge_points": len(knowledge),
    }, ensure_ascii=False))
    return verification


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


def _extract_title(sections: list) -> str:
    """从 Front matter 文本取第一行作为论文标题，避免把 'Front matter' 当标题。"""
    for s in sections:
        if s.get("heading") == "Front matter":
            for line in (s.get("text", "") or "").splitlines():
                line = line.strip()
                if line and len(line) >= 4:
                    return line[:200]
    for s in sections:
        if s.get("heading") != "Front matter":
            return s.get("heading", "")[:200]
    return ""


def _build_notes_md(sections: list, notes: dict) -> str:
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
        lines.append(f"| {s['heading']} | {s['page']} | {'是' if s.get('is_core') else '否'} | "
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


def cmd_finalize(wk_dir: Path, out_dir: Path, result: dict) -> None:
    idx = C.read_json(wk_dir / "sections.json", {})
    sections = idx.get("sections", [])
    notes = _load_notes(wk_dir)
    verification = cmd_check(wk_dir, result)
    full_text = C.normalize_quote(
        (out_dir / "extracted_text.md").read_text(encoding="utf-8")
        if (out_dir / "extracted_text.md").exists()
        else "\n".join(section.get("text", "") for section in sections)
    )
    status, missing_info = _decide_status(verification, sections, notes)
    md = _build_notes_md(sections, notes)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "notes.md").write_text(md, encoding="utf-8")
    except Exception:
        pass
    n_kp = _build_knowledge_jsonl(notes, out_dir / "knowledge.jsonl")

    paper_card = notes.get("paper_card", {}) or {}
    max_page = max([s["page"] for s in sections], default=0)
    primary = {
        "document": {"title": _extract_title(sections),
                      "pages": idx.get("meta", {}).get("pages", 0) or max_page},
        "paper_card": paper_card,
        "sections": [{"id": s["id"], "heading": s["heading"], "page": s["page"],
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
        for e in (sn.get("evidence") or [])[:2]:
            quote = e.get("quote", "")
            if not quote:
                continue
            evidence.append({
                "id": f"E{len(evidence) + 1}",
                "claim": (sn.get("heading", "") + ": " + (e.get("claim", ""))).strip(),
                "quote": quote[:200],
                "locator": f"{sn.get('id')} {e.get('anchor', '')}".strip(),
                "kind": "direct",
                "verified": _evidence_check(e, sections, full_text, idx, sn.get("id"))["verified"],
            })

    artifacts = []
    for rel in ("notes.md", "knowledge.jsonl", "extraction_index.json", "extracted_text.md"):
        if (out_dir / rel).exists():
            artifacts.append({"path": f"outputs/{rel}", "kind": "output"})

    case = C.read_json(C.input_dir() / "case.json", {})
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract else result.get("output_contract", {})
    fields = contract if isinstance(contract, list) else []
    if isinstance(contract, dict):
        properties = contract.get("properties")
        fields = list(properties) if isinstance(properties, dict) else contract.get("fields", list(contract))
    if isinstance(fields, list):
        values = {"notes_path": "notes.md", "notes": md, "paper_card": paper_card,
                  "section_notes": notes.get("section_notes", []), "knowledge_points": notes.get("knowledge_points", []),
                  "knowledge_path": "knowledge.jsonl", "evidence": evidence}
        for field in fields:
            if isinstance(field, str) and field in values:
                result[field] = values[field]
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
        "fail_count": verification.get("fail_count", 0),
        "warn_count": 0,
    }
    result["missing_information"] = missing_info
    result["runtime"]["script_versions"] = {
        "_common": "1.1.0", "notes": "1.3.0",
    }
    result.setdefault("changes", []).append({
        "step": "finalize", "at": C._now(),
        "summary": "组装 notes.md / knowledge.jsonl / result.json 并做状态判定。",
    })
    if status == "partial":
        result.setdefault("uncertainty", []).append("部分章节未笔记或引文校验未通过，详见 verification.json。")
        if verification.get("paper_card_missing"):
            result.setdefault("uncertainty", []).append(
                f"论文卡片缺字段：{verification.get('paper_card_missing')}（未知项请用 〔未报告〕 标注，勿留空）。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效笔记，需人工确认材料与笔记执行是否正常。")
    C.write_result(result)
    print(json.dumps({"status": status, "noted_sections": verification.get("noted_sections", 0),
                      "core_coverage": verification.get("core_coverage"),
                      "verified_citations": verification.get("verified_citations", 0),
                      "paper_card_missing": verification.get("paper_card_missing", []),
                      "knowledge_points": n_kp,
                      "missing_information": len(missing_info)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# selftest / main
# ---------------------------------------------------------------------------

def cmd_selftest() -> None:
    """端到端回归：正例走 extract→写笔记→check→finalize；负例（缺必填字段 / 空输入）仍产出合法 result.json。

    负例 missing_required_field 验证：论文卡片六字段缺一（limitations 留空）时，
    status 从 ok 降级为 partial，且 missing_information 列出该缺口。在系统临时目录内
    运行，不触碰 /input、/app/work、/app/output。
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
        (in_dir / "paper.txt").write_text(
            "Title: A Demo Paper\n\nAbstract\n\nWe study reading order detection for NLP.\n\n"
            "1 Introduction\n\nReading order detection is important. We propose a method.\n\n"
            "2 Methods\n\nWe use projection-profile method with 5 mM NaCl at 25 C.\n\n"
            "3 Results\n\nThe accuracy is 0.97 on 3 datasets.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir)
        _os.environ[C._ENV_WORK] = str(wk)
        _os.environ[C._ENV_OUTPUT] = str(out)
        main(["extract"])
        secs = C.read_json(wk / "sections.json", {}).get("sections", [])
        notes = {
            "paper_card": {"research_question": "如何检测阅读顺序", "data": "3 个数据集",
                           "methods_conditions": "投影轮廓法", "findings": "准确率 0.97",
                           "limitations": "〔未报告〕", "conclusion": "方法有效"},
            "section_notes": [
                {"id": s["id"], "heading": s["heading"], "purpose": "自检", "methods": "自检",
                 "results": "自检", "conclusion": "自检",
                 "evidence": [{"claim": "自检证据", "quote": s["text_preview"][:80].strip(),
                               "anchor": f"p{s['page']} §{s['heading']} ¶1"}]}
                for s in secs if s.get("is_core")
            ],
            "knowledge_points": [{"id": "k1", "concept": "阅读顺序检测",
                                  "definition": "自检", "anchor": "p1 §Introduction", "quote": "Reading order"}],
        }
        C.write_json(wk / "notes.json", notes)
        main(["check"])
        main(["finalize"])
        pos = C.read_json(out / "result.json", {})
        results["positive"] = {
            "status": pos.get("status"),
            "fields": len([k for k in C._RESULT_FIELDS if k in pos]),
            "artifacts_exist": all((out / a["path"].split("/", 1)[-1]).exists() for a in pos.get("artifacts", [])),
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
