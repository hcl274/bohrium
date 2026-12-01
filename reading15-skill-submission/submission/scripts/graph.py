#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""graph.py — 文献知识图谱构建：单脚本多子命令。

从两篇论文（JATS 段落输入，非 PDF）抽取实体与关系、绑定证据、支持查询，
输出带 source_id + paragraph_id + 逐字 quote 的可查询图谱。

关键保证：
  * 每个节点/边必须在「其自称的 source_id + paragraph_id」段落里逐字包含 quote
    （而非在任意一篇里出现就算通过），防止把第一篇的原文套到第二篇。
  * source_id 通过 corpus-manifest 的 DOI/标识解析，不按文件顺序猜测。
  * 关系方向、evidence_strength、实体/关系词表、查询结果可解析均做机械校验。

子命令：
  extract   读取 corpus-manifest.json + material.json + primary/secondary-material.json，
            构建统一段落库（source_id + paragraph_id + text），写 segments.json + corpus.json
  check     校验 graph.json / part_*.json（节点/边/对齐/查询），产出 detail verification.json
  selftest  跑负例夹具（含跨篇误归因反例）
  finalize  无条件组装 graph.json + annotations.jsonl + result.json，按规则定 status

用法：python3 graph.py extract|check|selftest|finalize
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import _common as C

# ---------------------------------------------------------------------------
# Input discovery (JATS-style JSON, NOT PDF)
# ---------------------------------------------------------------------------

_ALIASES_TEXT = ("text", "content", "body", "paragraph", "value", "section_text")
_ALIASES_PID = ("paragraph_id", "para_id", "paragraphId", "paraId", "@id", "xml:id", "pid", "ref", "id")
_ALIASES_SID = ("source_id", "paper_id", "doi", "document_doi", "article_doi", "article_id", "identifier")


def _key_norm(k) -> str:
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def _get_first(obj, keys):
    """Case/punctuation-insensitive first non-empty scalar for any of the alias keys."""
    if not isinstance(obj, dict):
        return None
    wanted = {_key_norm(k) for k in keys}
    for k, v in obj.items():
        if _key_norm(k) in wanted and isinstance(v, (str, int, float)) and str(v).strip():
            return v
    return None


def _looks_like_doi(v: str) -> bool:
    return bool(re.search(r"(^10\.\d{4,}/|doi[:.]|://|\bdoi\b)", str(v).strip(), re.I))


def _load_json(p: Path):
    return C.read_json(p, None)


def _find_papers(in_dir: Path) -> list:
    """Read corpus-manifest.json; return list of paper records."""
    papers = []
    for name in ("corpus-manifest.json", "manifest.json"):
        p = in_dir / name
        d = _load_json(p)
        if isinstance(d, dict):
            for key in ("papers", "corpus", "documents", "items", "manifests"):
                if isinstance(d.get(key), list):
                    papers = d[key]
                    break
            if not papers and any(isinstance(v, list) for v in d.values()):
                for v in d.values():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        papers = v
                        break
        elif isinstance(d, list):
            papers = d
        if papers:
            break
    return papers


def _canonical_sid(p: dict) -> str:
    if not isinstance(p, dict):
        return ""
    for k in ("doi", "id", "source_id", "paper_id", "identifier"):
        v = p.get(k)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v).strip()
    return ""


def _find_paragraphs(obj, out: list, source_id: str, depth: int = 0) -> None:
    """Recursively find paragraph-like dicts and attach the correct source_id.

    A paragraph dict is anything with a text/content/body field. The paragraph_id
    comes from JATS-style id keys; the source_id comes from explicit source keys
    or is inherited from the enclosing paper. We do NOT let a paragraph-level
    `id` (e.g. ``S1-P1``) be mistaken for a source DOI.
    """
    if depth > 8:
        return
    if isinstance(obj, list):
        for it in obj:
            _find_paragraphs(it, out, source_id, depth + 1)
        return
    if not isinstance(obj, dict):
        return

    text = _get_first(obj, _ALIASES_TEXT)
    if isinstance(text, str):
        text = text.strip()

    sid = _get_first(obj, _ALIASES_SID)
    if sid is None:
        # Fall back to `id`/`@id` only when it looks like an identifier/DOI.
        rid = _get_first(obj, ("id", "@id"))
        if rid is not None and _looks_like_doi(str(rid)):
            sid = rid
    sid = str(sid).strip() if sid is not None else source_id

    if text and len(text) >= 20:
        pid = _get_first(obj, _ALIASES_PID)
        pid = str(pid).strip() if pid is not None else f"para-{len(out) + 1}"
        out.append({"source_id": sid, "paragraph_id": pid, "text": text})

    for v in obj.values():
        _find_paragraphs(v, out, sid if isinstance(v, (dict, list)) else source_id, depth + 1)


def _resolve_file_sid(d, papers: list, fallback: str) -> str:
    """Resolve a material file's source_id by matching its root identifier to the manifest."""
    if not isinstance(d, dict):
        return fallback
    root_id = None
    for k in _ALIASES_SID:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            root_id = v.strip()
            break
    if root_id is None:
        rid = d.get("id")
        if isinstance(rid, str) and _looks_like_doi(rid):
            root_id = rid.strip()
    if root_id is None:
        return fallback
    for p in papers:
        if not isinstance(p, dict):
            continue
        for f in ("doi", "id", "source_id", "paper_id", "identifier"):
            v = p.get(f)
            if isinstance(v, (str, int)) and str(v).strip() == root_id:
                return _canonical_sid(p) or root_id
    return root_id if _looks_like_doi(root_id) else fallback


def _read_material_files(in_dir: Path) -> list:
    """Read corpus manifest + primary/secondary + merged index into unified paragraphs."""
    papers = _find_papers(in_dir)
    canon_papers = [p for p in papers if isinstance(p, dict)]
    default_p1 = _canonical_sid(canon_papers[0]) if canon_papers else "paper-1"
    default_p2 = _canonical_sid(canon_papers[1]) if len(canon_papers) > 1 else "paper-2"

    paragraphs = []
    for fname, fallback in (("primary-material.json", default_p1),
                            ("secondary-material.json", default_p2)):
        p = in_dir / fname
        if not p.exists():
            continue
        d = _load_json(p)
        sid = _resolve_file_sid(d, canon_papers, fallback)
        _find_paragraphs(d, paragraphs, sid)

    # merged index carries explicit per-paragraph source_id.
    p = in_dir / "material.json"
    if p.exists():
        d = _load_json(p)
        _find_paragraphs(d, paragraphs, "")

    # any other JSON with paragraphs (not case/config/manifest)
    if not paragraphs:
        for f in sorted(in_dir.glob("*.json")):
            if f.name in ("case.json", "config.json", "corpus-manifest.json", "manifest.json"):
                continue
            d = _load_json(f)
            if isinstance(d, (dict, list)):
                _find_paragraphs(d, paragraphs, "")

    # Deduplicate identical records while retaining ambiguous conflicting anchors.
    seen, unique = set(), []
    for para in paragraphs:
        key = (para["source_id"], para["paragraph_id"], para["text"])
        if key not in seen:
            seen.add(key)
            unique.append(para)
    return unique


# ---------------------------------------------------------------------------
# extract
# ---------------------------------------------------------------------------

def cmd_extract(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    started = time.time()
    papers = _find_papers(in_dir)
    paragraphs = _read_material_files(in_dir)
    sources = sorted({p["source_id"] for p in paragraphs}) or ["unknown"]

    segments = []
    for i, p in enumerate(paragraphs, start=1):
        segments.append({"id": f"seg-{i:04d}", "source_id": p["source_id"],
                         "paragraph_id": p["paragraph_id"], "text": p["text"]})

    corpus = {
        "papers": papers,
        "sources": sources,
        "paragraph_count": len(paragraphs),
        "paragraphs": segments,
    }
    wk_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(wk_dir / "segments.json", corpus)
    out_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(out_dir / "corpus.json", corpus)
    full_text = "\n".join(p["text"] for p in paragraphs)
    try:
        (out_dir / "extracted_text.md").write_text(full_text, encoding="utf-8")
    except Exception:
        pass

    # per-paper source metadata (DOI/authors/license come from the manifest)
    for i, sid in enumerate(sources, start=1):
        meta = {}
        for p in papers:
            if isinstance(p, dict) and (_canonical_sid(p) or "") == sid:
                meta = p
                break
        result.setdefault("sources", []).append({
            "id": f"S{i}", "file": "primary-material.json" if i == 1 else
                   ("secondary-material.json" if i == 2 else "material.json"),
            "kind": "jats_text",
            "doi": meta.get("doi") if isinstance(meta, dict) else None,
            "title": meta.get("title") if isinstance(meta, dict) else None,
            "authors": meta.get("authors", []) if isinstance(meta, dict) else [],
            "license": meta.get("license") if isinstance(meta, dict) else None,
            "paragraph_count": sum(1 for p in paragraphs if p["source_id"] == sid),
            "readable": True,
        })
    result["runtime"]["elapsed_seconds"] = round(time.time() - started, 1)
    if not paragraphs:
        C.record_error(result, "no paragraphs extracted from material files", "extract")
        result["status"] = "failed"
        result["summary"] = "No readable paragraphs found in material files."
        C.write_result(result)
    return corpus


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def _load_graph(wk_dir: Path) -> dict:
    data = C.read_json(wk_dir / "graph.json", {})
    if isinstance(data, dict) and (data.get("nodes") or data.get("edges")):
        return data
    merged = {"nodes": [], "edges": [], "alignments": [], "queries": []}
    for p in sorted(wk_dir.glob("part_*.json")):
        d = C.read_json(p, {})
        if not isinstance(d, dict):
            continue
        for k in ("nodes", "edges", "alignments", "queries"):
            if isinstance(d.get(k), list):
                merged[k].extend(d[k])
    return merged


def _build_para_map(corpus: dict):
    para_map = {}
    for s in corpus.get("paragraphs", []):
        if not isinstance(s, dict):
            continue
        key = (s.get("source_id"), s.get("paragraph_id"))
        text = C.normalize_quote(s.get("text", ""))
        if key in para_map and para_map[key] != text:
            # A source/paragraph pair must uniquely identify its content.
            para_map[key] = ""
        else:
            para_map[key] = text
    return para_map


def _quote_ok(q: str, sid, pid, para_map: dict) -> bool:
    if not q:
        return False
    key = (sid, pid)
    if key not in para_map:
        return False
    quote = C.normalize_quote(q)
    return bool(quote and quote in para_map[key])


def _validate(graph: dict, corpus: dict, vocab: dict):
    """Return (checks, warnings). Each check: {id, kind, pass, problems}."""
    entity_vocab = set(vocab.get("entity_types", {}).keys())
    relation_vocab = set(vocab.get("relation_types", {}).keys())
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    alignments = graph.get("alignments", [])
    queries = graph.get("queries", [])

    para_map = _build_para_map(corpus)
    known_sources = {s.get("source_id") for s in corpus.get("paragraphs", [])}
    node_ids = {n.get("id") for n in nodes if isinstance(n, dict)}
    edge_ids = {e.get("id") for e in edges if isinstance(e, dict)}

    checks = []
    warnings = []
    seen = set()

    def check_item(item, kind, required, problems, extras=None, item_id=None):
        iid = item_id if item_id is not None else item.get("id")
        if iid is not None:
            if iid in seen:
                problems.append("duplicate_id")
            seen.add(iid)
        for f in required:
            if not item.get(f):
                problems.append(f"missing_{f}")
        if extras:
            extras(item, problems)
        checks.append({"id": iid, "kind": kind, "pass": not problems, "problems": problems})

    for n in nodes:
        if not isinstance(n, dict):
            continue
        problems = []

        def node_extras(n, problems):
            if n.get("type") and n["type"] not in entity_vocab:
                problems.append(f"unmapped_entity_type={n.get('type')}")
            sid, pid = n.get("source_id"), n.get("paragraph_id")
            if sid and sid not in known_sources:
                problems.append(f"unknown_source_id={sid}")
            if sid and pid and (sid, pid) not in para_map:
                problems.append(f"unknown_paragraph={sid}:{pid}")
            q = n.get("quote")
            if sid and pid and q and (sid, pid) in para_map and not _quote_ok(q, sid, pid, para_map):
                problems.append("bad_quote_or_misattributed")
        check_item(n, "node", ("id", "name", "type", "source_id", "paragraph_id", "quote"), problems, node_extras)

    for e in edges:
        if not isinstance(e, dict):
            continue
        problems = []

        def edge_extras(e, problems):
            if e.get("relation") and e["relation"] not in relation_vocab:
                problems.append(f"unmapped_relation={e.get('relation')}")
            for end in ("source", "target"):
                v = e.get(end)
                if v and v not in node_ids:
                    problems.append(f"unresolved_{end}={v}")
            if e.get("evidence_strength") and e["evidence_strength"] not in ("direct", "indirect"):
                problems.append(f"bad_evidence_strength={e.get('evidence_strength')}")
            if e.get("direction") and e["direction"] != f"{e.get('source')} -> {e.get('target')}":
                problems.append("direction_mismatch")
            sid, pid = e.get("source_id"), e.get("paragraph_id")
            if sid and sid not in known_sources:
                problems.append(f"unknown_source_id={sid}")
            if sid and pid and (sid, pid) not in para_map:
                problems.append(f"unknown_paragraph={sid}:{pid}")
            q = e.get("quote")
            if sid and pid and q and (sid, pid) in para_map and not _quote_ok(q, sid, pid, para_map):
                problems.append("bad_quote_or_misattributed")
        check_item(e, "edge", ("id", "source", "target", "relation", "direction", "source_id", "paragraph_id", "quote", "evidence_strength"),
                   problems, edge_extras)

    for a in alignments:
        if not isinstance(a, dict):
            continue
        problems = []

        def align_extras(a, problems):
            for end in ("node_a", "node_b"):
                v = a.get(end)
                if v and v not in node_ids:
                    problems.append(f"unresolved_{end}={v}")
            if a.get("kind") and a["kind"] not in ("same_as", "conflict", "distinct"):
                problems.append(f"bad_alignment_kind={a.get('kind')}")
            if not a.get("basis"):
                problems.append("missing_basis")
            # optional alignment evidence quote: verify if structured enough
            ev = a.get("evidence")
            if isinstance(ev, dict):
                q, sid, pid = ev.get("quote"), ev.get("source_id"), ev.get("paragraph_id")
                if any((q, sid, pid)) and not (sid and pid and _quote_ok(q, sid, pid, para_map)):
                    problems.append("bad_quote_or_misattributed")
        check_item(a, "alignment", ("node_a", "node_b", "kind", "basis"), problems, align_extras,
                   item_id=f"{a.get('node_a')}|{a.get('node_b')}")

    if len(queries) < 3:
        checks.append({"id": "queries", "kind": "query", "pass": False,
                       "problems": [f"need_3_queries_got_{len(queries)}"]})
    for q in queries:
        if not isinstance(q, dict):
            continue
        problems = []

        def query_extras(q, problems):
            for r in (q.get("results") or []):
                if r not in node_ids and r not in edge_ids:
                    problems.append(f"unresolved_result={r}")
            for ev in (q.get("evidence") or []):
                if isinstance(ev, dict):
                    eq, sid, pid = ev.get("quote"), ev.get("source_id"), ev.get("paragraph_id")
                    if not (sid and pid and _quote_ok(eq, sid, pid, para_map)):
                        problems.append("query_evidence_bad_quote_or_misattributed")
        check_item(q, "query", ("id", "question", "results"), problems, query_extras)

    # warnings: non-fatal quality signals
    if len(known_sources) >= 2 and not alignments:
        warnings.append({"id": "alignments", "problem": "no_cross_paper_alignment",
                         "hint": "两篇论文应至少记录一组 same_as/conflict/distinct 对齐判定"})
    for e in edges:
        if isinstance(e, dict) and e.get("evidence_strength") == "indirect":
            if not e.get("conditions"):
                warnings.append({"id": e.get("id"), "problem": "indirect_without_conditions",
                                 "hint": "indirect 证据应注明适用条件/不确定来源"})
    # 同名实体跨来源出现但无对齐判定 → 提示需人工判定，不自动合并（防误合并）
    name_groups = {}
    for n in nodes:
        if isinstance(n, dict) and n.get("name"):
            key = C.normalize_quote(n["name"]).lower()
            name_groups.setdefault(key, []).append(n)
    aligned_pairs = set()
    for a in alignments:
        if isinstance(a, dict):
            aligned_pairs.add((a.get("node_a"), a.get("node_b")))
            aligned_pairs.add((a.get("node_b"), a.get("node_a")))
    for key, group in name_groups.items():
        if len(group) < 2:
            continue
        if len({n.get("source_id") for n in group}) < 2:
            continue
        pair = (group[0].get("id"), group[1].get("id"))
        if pair not in aligned_pairs:
            warnings.append({
                "id": group[0].get("id"), "problem": "same_name_different_source_needs_alignment",
                "hint": f"同名实体 {key} 跨来源出现，需人工判定 same_as/conflict/distinct，勿自动合并",
            })
    return checks, warnings


def _contract_checks(checks: list) -> list:
    out = []
    for c in checks:
        out.append({
            "id": c.get("id"),
            "name": c.get("kind", "item"),
            "checked": 1,
            "passed": 1 if c["pass"] else 0,
            "failed": 0 if c["pass"] else 1,
            "problems": c.get("problems", []),
        })
    return out


def _coverage_of(graph: dict, checks: list, n_sources: int) -> dict:
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    alignments = graph.get("alignments", [])
    queries = graph.get("queries", [])
    required = [
        ("nodes_present", len(nodes) >= 1),
        ("edges_present", len(edges) >= 1),
        ("queries_at_least_3", len(queries) >= 3),
        ("cross_paper_alignment_recorded", (n_sources < 2) or len(alignments) >= 1),
        ("every_edge_evidence_strength_marked",
         all(isinstance(e, dict) and e.get("evidence_strength") in ("direct", "indirect") for e in edges)),
        ("per_item_source_attribution",
         all(isinstance(x, dict) and x.get("source_id") and x.get("paragraph_id") for x in nodes + edges)),
    ]
    done = sum(1 for _, ok in required if ok)
    missing = [name for name, ok in required if not ok]
    fail = sum(1 for c in checks if not c["pass"])
    return {
        "required": len(required),
        "done": done,
        "rate": round(done / len(required), 3) if required else 0.0,
        "missing": missing,
        "notes": f"{len(nodes)} 节点 / {len(edges)} 边 / {len(alignments)} 对齐 / {len(queries)} 查询；结构校验 fail {fail}。",
    }


def _run_check(wk_dir: Path, skill_root: Path) -> dict:
    corpus = C.read_json(wk_dir / "segments.json", {})
    vocab = C.read_json(skill_root / "resources" / "vocab.json", {})
    graph = _load_graph(wk_dir)
    checks, warnings = _validate(graph, corpus, vocab)
    fail_count = sum(1 for c in checks if not c["pass"])
    verification = {
        "checks": checks,
        "warnings": warnings,
        "node_count": len(graph.get("nodes", [])),
        "edge_count": len(graph.get("edges", [])),
        "alignment_count": len(graph.get("alignments", [])),
        "query_count": len(graph.get("queries", [])),
        "source_count": len(corpus.get("sources", [])),
        "fail_count": fail_count,
        "warn_count": len(warnings),
        "issues": [p for c in checks for p in c.get("problems", [])][:40],
    }
    C.write_json(wk_dir / "verification.json", verification)
    return verification


def cmd_check(wk_dir: Path, skill_root: Path, result: dict) -> dict:
    verification = _run_check(wk_dir, skill_root)
    graph = _load_graph(wk_dir)
    checks = verification["checks"]
    result["verification"] = {
        "checks": _contract_checks(checks),
        "fail_count": verification["fail_count"],
        "warn_count": verification["warn_count"],
        "warnings": verification["warnings"],
    }
    result["coverage"] = _coverage_of(graph, checks, verification["source_count"])
    C.write_result(result)
    print(json.dumps({"nodes": verification["node_count"], "edges": verification["edge_count"],
                      "alignments": verification["alignment_count"], "queries": verification["query_count"],
                      "fail_count": verification["fail_count"],
                      "warn_count": verification["warn_count"],
                      "issues": verification["issues"][:20]}, ensure_ascii=False))
    return verification


# ---------------------------------------------------------------------------
# selftest / demo
# ---------------------------------------------------------------------------

def cmd_selftest(skill_root: Path, wk_dir: Path, result: dict) -> None:
    vocab = C.read_json(skill_root / "resources" / "vocab.json", {})
    corpus1 = {"paragraphs": [
        {"source_id": "10.1000/p1", "paragraph_id": "S1-P1", "text": "Alpha uses method X for task A."},
        {"source_id": "10.2000/p2", "paragraph_id": "S2-P1", "text": "Beta uses method Y for task B."},
    ]}
    cases = [
        ("fabricated_quote", {"nodes": [{"id": "n-0001", "name": "M", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "not in the paper"}]}, "bad_quote_or_misattributed"),
        ("unmapped_relation", {"nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"}],
                                "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "invented_rel", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"}]}, "unmapped_relation"),
        ("missing_field", {"nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]}, "missing_quote"),
        ("few_queries", {"nodes": [], "edges": [], "alignments": [], "queries": [{"id": "q1", "question": "?", "results": []}]}, "need_3_queries"),
        ("cross_paper_misattribution", {
            "nodes": [
                {"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"},
            ],
            "edges": [
                {"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses", "direction": "n-0001 -> n-0002",
                 "source_id": "10.2000/p2", "paragraph_id": "S2-P1",
                 "quote": "Alpha uses method X for task A.", "evidence_strength": "direct"},
            ],
            "alignments": [], "queries": [
                {"id": "q1", "question": "x", "results": ["n-0001"]},
                {"id": "q2", "question": "x", "results": ["n-0002"]},
                {"id": "q3", "question": "x", "results": ["n-0001", "n-0002"]},
            ],
        }, "bad_quote_or_misattributed"),
    ]
    caught, missed = [], []
    for name, graph, _expect in cases:
        checks, _w = _validate(graph, corpus1, vocab)
        failing = [c for c in checks if not c["pass"]]
        (caught if failing else missed).append(name)

    print(json.dumps({
        "cases": len(cases), "caught": caught, "missed": missed, "caught_count": len(caught),
    }, ensure_ascii=False))


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

_FIELD_REASONS = {
    ("node", "id"): ("node.id", "节点 id 缺失"),
    ("node", "name"): ("node.name", "节点名称缺失"),
    ("node", "type"): ("node.type", "节点类型缺失"),
    ("node", "source_id"): ("node.source_id", "节点来源缺失"),
    ("node", "paragraph_id"): ("node.paragraph_id", "节点段落定位缺失"),
    ("node", "quote"): ("node.quote", "节点引文缺失"),
    ("edge", "id"): ("edge.id", "边 id 缺失"),
    ("edge", "source"): ("edge.source", "边起点缺失"),
    ("edge", "target"): ("edge.target", "边终点缺失"),
    ("edge", "relation"): ("edge.relation", "边关系缺失"),
    ("edge", "source_id"): ("edge.source_id", "边来源缺失"),
    ("edge", "paragraph_id"): ("edge.paragraph_id", "边段落定位缺失"),
    ("edge", "quote"): ("edge.quote", "边引文缺失"),
    ("alignment", "node_a"): ("alignment.node_a", "对齐节点 A 缺失"),
    ("alignment", "node_b"): ("alignment.node_b", "对齐节点 B 缺失"),
    ("alignment", "kind"): ("alignment.kind", "对齐类型缺失"),
    ("alignment", "basis"): ("alignment.basis", "对齐依据缺失"),
    ("query", "id"): ("query.id", "查询 id 缺失"),
    ("query", "question"): ("query.question", "查询问题缺失"),
    ("query", "results"): ("query.results", "查询结果缺失"),
}


def _missing_information(graph: dict, verification: dict, n_sources: int) -> list:
    """列出哪些必填字段为空/缺失 + 为什么（空字段不静默丢弃）。"""
    missing = []
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    alignments = graph.get("alignments", [])
    if not nodes:
        missing.append({"field": "nodes", "reason": "未产出任何节点（材料缺失/解析失败或未写 part 草稿）"})
    if nodes and not edges:
        missing.append({"field": "edges", "reason": "未产出任何边（未抽取关系/未写 part 草稿）"})
    seen = set()
    for c in verification.get("checks", []):
        if c.get("pass"):
            continue
        for p in c.get("problems", []):
            if p.startswith("missing_"):
                field = p[len("missing_"):]
                key = (c.get("kind"), field)
                if key in _FIELD_REASONS and key not in seen:
                    seen.add(key)
                    fld, reason = _FIELD_REASONS[key]
                    missing.append({"field": fld, "reason": reason, "detail": f"{c.get('kind')} id={c.get('id')}"})
            elif p.startswith("need_3_queries"):
                if "queries" not in seen:
                    seen.add("queries")
                    missing.append({"field": "queries", "reason": "查询不足 3 个", "detail": p})
    if n_sources >= 2 and not alignments:
        missing.append({"field": "alignments", "reason": "两篇论文未记录任何跨篇对齐判定（same_as/conflict/distinct）"})
    return missing


def _decide_status(verification: dict, coverage: dict, missing: list) -> str:
    """status 由实际字段值算出，而非「无报错即 ok」。

    ok      = 节点 ≥ 4 且边 ≥ 3 且查询 ≥ 3 且 fail 0 且覆盖率全部满足 且 无必填字段缺失
    partial = 有至少 1 个节点但不满足 ok（字段缺失/校验失败/覆盖率缺口/数量不足）
    failed  = 无有效节点（未解析/未产出答案）
    """
    n = verification.get("node_count", 0)
    e = verification.get("edge_count", 0)
    q = verification.get("query_count", 0)
    fail = verification.get("fail_count", 0)
    if n == 0:
        return "failed"
    if n >= 4 and e >= 3 and q >= 3 and fail == 0 and coverage.get("done", 0) == coverage.get("required", 0) and not missing:
        return "ok"
    return "partial"


def cmd_finalize(wk_dir: Path, out_dir: Path, skill_root: Path, result: dict) -> None:
    graph = _load_graph(wk_dir)
    verification = _run_check(wk_dir, skill_root)
    coverage = _coverage_of(graph, verification.get("checks", []), verification.get("source_count", 0))
    missing = _missing_information(graph, verification, verification.get("source_count", 0))
    status = _decide_status(verification, coverage, missing)

    out_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(out_dir / "graph.json", graph)

    # annotations.jsonl: one line per node/edge/alignment
    ann_lines = 0
    try:
        with open(out_dir / "annotations.jsonl", "w", encoding="utf-8") as fh:
            for n in graph.get("nodes", []):
                fh.write(json.dumps({"kind": "node", "id": n.get("id"), "name": n.get("name"),
                                     "type": n.get("type"), "source_id": n.get("source_id"),
                                     "paragraph_id": n.get("paragraph_id"), "quote": n.get("quote")},
                                    ensure_ascii=False) + "\n")
                ann_lines += 1
            for e in graph.get("edges", []):
                fh.write(json.dumps({"kind": "edge", "id": e.get("id"), "source": e.get("source"),
                                     "target": e.get("target"), "relation": e.get("relation"),
                                     "direction": e.get("direction"), "conditions": e.get("conditions"),
                                     "source_id": e.get("source_id"), "paragraph_id": e.get("paragraph_id"),
                                     "quote": e.get("quote"), "evidence_strength": e.get("evidence_strength")},
                                    ensure_ascii=False) + "\n")
                ann_lines += 1
            for a in graph.get("alignments", []):
                fh.write(json.dumps({"kind": "alignment", "node_a": a.get("node_a"), "node_b": a.get("node_b"),
                                     "align_kind": a.get("kind"), "basis": a.get("basis"), "evidence": a.get("evidence")},
                                    ensure_ascii=False) + "\n")
                ann_lines += 1
    except Exception:
        pass

    primary = {
        "nodes": graph.get("nodes", []),
        "edges": graph.get("edges", []),
        "alignments": graph.get("alignments", []),
        "queries": graph.get("queries", []),
        "coverage": coverage,
    }

    # result.evidence: contract-compliant {id, claim, quote, locator(string), kind, verified}
    evidence = []
    node_ok = {c["id"]: c["pass"] for c in verification.get("checks", []) if c.get("kind") == "node"}
    edge_ok = {c["id"]: c["pass"] for c in verification.get("checks", []) if c.get("kind") == "edge"}
    for n in graph.get("nodes", []):
        if n.get("quote"):
            evidence.append({
                "id": n.get("id"),
                "claim": f"节点 {n.get('id')} ({n.get('type')})",
                "quote": n["quote"][:200],
                "locator": f"{n.get('source_id')} {n.get('paragraph_id')}",
                "kind": "direct",
                "verified": bool(node_ok.get(n.get("id"), False)),
            })
    for e in graph.get("edges", []):
        if e.get("quote"):
            evidence.append({
                "id": e.get("id"),
                "claim": f"边 {e.get('id')} ({e.get('relation')})",
                "quote": e["quote"][:200],
                "locator": f"{e.get('source_id')} {e.get('paragraph_id')}",
                "kind": "direct" if e.get("evidence_strength") != "indirect" else "derived",
                "verified": bool(edge_ok.get(e.get("id"), False)),
            })

    case = C.read_json(C.input_dir() / "case.json", {})
    if not case:
        disc = C.discover_inputs(C.input_dir())
        for rel in disc["case_json"]:
            case = C.read_json(C.input_dir() / rel, {})
            break
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract is not None else {}
    result["status"] = status
    result["missing_information"] = missing
    result["summary"] = (
        f"知识图谱：{verification.get('node_count', len(graph.get('nodes', [])))} 节点，"
        f"{verification.get('edge_count', len(graph.get('edges', [])))} 边，"
        f"{verification.get('query_count', len(graph.get('queries', [])))} 查询，"
        f"结构校验 fail {verification.get('fail_count', 0)}，覆盖率 {coverage['done']}/{coverage['required']}，"
        f"缺必填字段 {len(missing)} 项。"
    )
    artifacts = []
    for rel, desc in (("graph.json", "节点/边/对齐/查询"), ("annotations.jsonl", "一行一条节点/边/对齐证据"),
                      ("corpus.json", "统一段落库"), ("extracted_text.md", "抽取正文")):
        if (out_dir / rel).exists():
            artifacts.append({"path": f"outputs/{rel}", "kind": "output", "description": desc})
    result["artifacts"] = artifacts
    result["primary_result"] = primary
    result["evidence"] = evidence
    result["coverage"] = coverage
    result["verification"] = {
        "checks": _contract_checks(verification.get("checks", [])),
        "fail_count": verification.get("fail_count", 0),
        "warn_count": verification.get("warn_count", 0),
        "warnings": verification.get("warnings", []),
    }
    result["runtime"]["script_versions"] = {"graph.py": "1.1.0"}
    result.setdefault("changes", []).append({
        "where": "sources", "message": "每节点/边独立绑定 source_id + paragraph_id（JATS 段落 ID，非 PDF 页码）",
    })
    if status == "partial":
        result.setdefault("uncertainty", []).append("存在结构校验失败项或覆盖率缺口，详见 verification/coverage。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效图谱，需人工确认材料与抽取执行是否正常。")
    C.fill_contract(result, {**primary, "graph": graph, "knowledge_graph": graph})
    status = result["status"]
    C.write_result(result)
    print(json.dumps({"status": status, "nodes": len(graph.get("nodes", [])),
                      "edges": len(graph.get("edges", [])), "queries": len(graph.get("queries", [])),
                      "fail_count": verification.get("fail_count", 0),
                      "coverage": coverage}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    valid = ("extract", "check", "selftest", "finalize")
    if not args or args[0] not in valid:
        print(__doc__)
        return 0
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    skill_root = C.skill_root()
    result = C.load_result()
    t0 = time.time()

    if cmd == "selftest":
        cmd_selftest(skill_root, wk_dir, result)
        return 0
    if cmd == "extract":
        result["status"] = "partial"
        result["summary"] = "Extracting paragraphs from material files."
        C.write_result(result)
        corpus = cmd_extract(in_dir, wk_dir, out_dir, result)
        result["summary"] = f"Extracted {corpus['paragraph_count']} paragraphs from {len(corpus['sources'])} sources."
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "paragraphs": corpus["paragraph_count"],
                          "sources": corpus["sources"]}, ensure_ascii=False))
        return 0
    if cmd == "check":
        cmd_check(wk_dir, skill_root, result)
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "graph.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
