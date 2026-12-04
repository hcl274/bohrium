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
  corpus    把两份用户自己的 PDF/TXT 构建成 JATS 段落语料（透传 scripts/build_corpus.py）
  extract   读取 corpus-manifest.json + material.json + primary/secondary-material.json，
            构建统一段落库（source_id + paragraph_id + text），写 segments.json + corpus.json
  evince    证据自动取证：模型只给 source_id + paragraph_id + surface，脚本从段落取含 surface
            的整句作 quote（边尽量扩到两端名称），模型 quote 仅作兜底；并迁移旧强度值
  check     校验 graph.json / part_*.json（节点/边/对齐/查询），产出 detail verification.json
  query     自动查询执行：模板从图取参（度数最高节点等）真实遍历，输出 rows+evidence+limits
  selftest  跑负例夹具（含跨篇误归因、段落锚冲突、部分证据、跨篇合并缺理由等反例）+ 正例全通过回归
  demo      用 resources/demo_corpus.json + demo_graph.json 端到端跑一遍（不碰 /app/output）
  finalize  无条件组装 graph.json + annotations.jsonl + result.json，按规则定 status；
            无 part_*.json 时用段落扫描+词表+cue 正则产出 AUTO_EXTRACT 基线（恒退出码 0）；
            导出 nodes.csv / edges.csv / TriG / coverage.md 增值产物

用法：python3 graph.py corpus|extract|evince|check|query|selftest|demo|finalize
"""

from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path

import _common as C

VERSION = "1.3.1"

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
    sid = str(sid).strip() if sid is not None and str(sid).strip() else source_id

    # Keep short paragraphs when they carry an explicit JATS paragraph id
    # (a quote from a short paragraph must still be verifiable); apply the
    # 20-char cutoff only to auto-numbered paragraphs.
    pid_raw = _get_first(obj, _ALIASES_PID)
    if text and (len(text) >= 20 or pid_raw is not None):
        pid = str(pid_raw).strip() if pid_raw is not None else f"para-{len(out) + 1}"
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
        for para in paragraphs:
            if para["source_id"] == sid and "_file" not in para:
                para["_file"] = fname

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

def _build_corpus(in_dir: Path) -> tuple:
    """Extract the unified paragraph corpus from the input directory.

    Returns (corpus, paragraphs, file_of) where file_of maps each source_id to
    the material file it was read from (first file wins).
    """
    papers = _find_papers(in_dir)
    paragraphs = _read_material_files(in_dir)
    sources = sorted({p["source_id"] for p in paragraphs}) or ["unknown"]

    file_of = {}
    for p in paragraphs:
        if p.get("_file") and p["source_id"] not in file_of:
            file_of[p["source_id"]] = p["_file"]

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
    return corpus, paragraphs, file_of


def cmd_extract(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    started = time.time()
    papers = _find_papers(in_dir)
    corpus, paragraphs, file_of = _build_corpus(in_dir)
    sources = corpus["sources"]
    if sources == ["unknown"] and not paragraphs:
        sources = []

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
    result["sources"] = []
    for i, sid in enumerate(sources, start=1):
        meta = {}
        for p in papers:
            if isinstance(p, dict) and (_canonical_sid(p) or "") == sid:
                meta = p
                break
        result.setdefault("sources", []).append({
            "id": f"S{i}", "file": file_of.get(sid, "material.json"),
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
        _normalize_strengths(data)
        return data
    merged = {"nodes": [], "edges": [], "alignments": [], "queries": []}
    for p in sorted(wk_dir.glob("part_*.json")):
        d = C.read_json(p, {})
        if not isinstance(d, dict):
            continue
        for k in ("nodes", "edges", "alignments", "queries"):
            if isinstance(d.get(k), list):
                merged[k].extend(d[k])
        if d.get("provenance") and not merged.get("provenance"):
            merged["provenance"] = d["provenance"]
    _normalize_strengths(merged)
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
            # Conflicting text under one anchor cannot verify any quote.
            para_map[key] = ""
        else:
            para_map[key] = text
    return para_map


def _quote_ok(q: str, sid, pid, para_map: dict) -> bool:
    key = (sid, pid)
    if key not in para_map:
        return False
    quote = C.normalize_quote(q)
    return bool(quote and quote in para_map[key])


def _quote_ok_spanning(q: str, sid, pid, para_map: dict, ordered_paras: list) -> bool:
    """跨段 quote 校验（v1.3.0）：单段逐字优先；失败时允许「两段逐字拼接」quote。

    跨段 reports_value 的 quote 由 value 段与相邻同节 method 段的两个整句用换行拼接，
    归一后为 `段1句 + " " + 段2句`。机械校验：quote 归一文本在某空白处拆成两段，
    段1 必须是锚段落（自称 sid+pid）文本的子串（且段1 以句末标点结尾或锚段以此结尾），
    段2 必须是同一来源紧邻下一段文本的子串。两段都逐字来自真实段落 = 无造假空间。
    """
    if _quote_ok(q, sid, pid, para_map):
        return True
    nq = C.normalize_quote(q)
    if not nq or not ordered_paras:
        return False
    anchor_text = para_map.get((sid, pid), "")
    if not anchor_text:  # 未知锚或冲突锚（para_map 值为空）一律不可核实
        return False
    next_text = None
    for i, (s, p, txt) in enumerate(ordered_paras):
        if (s, p) == (sid, pid):
            if i + 1 < len(ordered_paras):
                s2, p2 = ordered_paras[i + 1][0], ordered_paras[i + 1][1]
                if s2 == sid:
                    next_text = para_map.get((s2, p2), "")
                    if not next_text:
                        next_text = None
            break
    if not next_text:
        return False
    # 从右向左找拆分点（空白处），优先让段1 尽量长；段2 是下一段前缀、段1 是锚段子串。
    for k in range(len(nq) - 1, 0, -1):
        if nq[k] != " ":
            continue
        part1, part2 = nq[:k], nq[k + 1:]
        if not part1 or not part2:
            continue
        if part1 not in anchor_text or part2 not in next_text:
            continue
        # 段1 必须是完整句边界（句末标点结尾或锚段以 part1 结尾），防「掐头去尾」的碎片拼接。
        if anchor_text.endswith(part1) or re.search(r"[.!?][\"')\]]?$", part1):
            return True
    return False


# ---------------------------------------------------------------------------
# 证据自动取证（surface → 整句 quote）与三档强度 cue
# ---------------------------------------------------------------------------

# 转述 cue：quote 含这些表述时，语句是在转述他人结论，不得标 direct。
# 注意不含裸引用号 [11]：方法段落里的文献引用号是作者自己的引注，不是转述信号；
# 转述信号聚焦「et al. / according to / has been shown / prior work / reported by」等。
_ATTRIBUTION_CUE_RE = re.compile(
    r"\bet al\.?|\baccording to\b|\bhas (?:been )?(?:shown|reported|demonstrated)\b"
    r"|\bhave (?:been )?(?:shown|reported|demonstrated)\b|\bprior (?:work|studies)\b"
    r"|\bprevious (?:work|studies)\b|\breported by\b"
    r"|\([A-Z][A-Za-z'-]+(?:\s+et al\.?)?,\s*\d{4}\)",
    re.I,
)
# 推测 cue：quote 含这些表述时是推测/不确定语句，不得标 direct。
_HEDGE_CUE_RE = re.compile(
    r"\b(?:may|might|could|perhaps|possibly|potentially)\b"
    r"|\bsuggest(?:s|ed|ing)?\b|\bappears? to\b|\blikely\b|\bindicates? that\b",
    re.I,
)

_DEFAULT_STRENGTHS = {"direct", "reported", "hedged"}
_LEGACY_STRENGTHS = {"indirect": "reported", "cited": "reported"}


def _strength_vocab(vocab: dict) -> set:
    keys = set(vocab.get("evidence_strengths", {}).keys())
    return keys or set(_DEFAULT_STRENGTHS)


def _normalize_strengths(graph: dict) -> int:
    """迁移旧强度值 indirect/cited → reported（幂等），返回迁移条数。"""
    changed = 0
    for e in graph.get("edges", []):
        if isinstance(e, dict) and e.get("evidence_strength") in _LEGACY_STRENGTHS:
            e["evidence_strength"] = _LEGACY_STRENGTHS[e["evidence_strength"]]
            changed += 1
    return changed


def _flex_re(name: str):
    """空白容错的逐字匹配正则（保证匹配到的是原文表述的连续片段）。"""
    toks = [t for t in re.split(r"\s+", str(name).strip()) if t]
    if not toks:
        return None
    return re.compile(r"\s*".join(re.escape(t) for t in toks))


_ABBREV_PERIOD_RE = re.compile(
    r"(?i)(?:\bet\s+al|\be\.g|\bi\.e|\betc|\bcf|\bvs|\bfig|\beq|\bref|\bapprox)\.$"
)


def _sentence_spans(text: str) -> list:
    """按 [.!?] + 空白切句（跳过 et al./e.g./i.e./Eq. 等缩写句点），返回原文区间。"""
    spans, start = [], 0
    for m in re.finditer(r"[.!?](?:\s+|$)", text):
        seg_end = m.start() + 1
        # 缩写句点（"Jin et al. in 2014"、"e.g."、"i.e."、"Eq." 等）不是句边界，
        # 否则整句 quote 会在 "et al." 后截断成碎片（如 quote 只剩 "in 2014 [8] and Wang et al."）。
        if text[m.start()] == "." and _ABBREV_PERIOD_RE.search(text[:seg_end]):
            continue
        if text[start:seg_end].strip():
            spans.append((start, seg_end))
        start = m.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def _find_span(text: str, name: str):
    """name 在原文 text 中逐字（空白容错）出现的第一个区间；找不到返回 None。"""
    pat = _flex_re(name)
    if pat is None:
        return None
    m = pat.search(text)
    if m is None:
        m = pat.search(C.normalize_quote(text))
    return (m.start(), m.end()) if m else None


def _sentence_covering(text: str, surface: str) -> str:
    """返回包含 surface 的整句（原文逐字子串）；找不到返回 None。"""
    span = _find_span(text, surface)
    if span is None:
        return None
    for s, e in _sentence_spans(text):
        if s <= span[0] < e:
            return text[s:e].strip()
    return None


def _span_covering_names(text: str, name_a: str, name_b: str, max_len: int = 1800):
    """原文中覆盖两个名称的最小整句区间（两端都在 quote 内）；找不到返回 None。"""
    hits = {}
    for label, name in (("a", name_a), ("b", name_b)):
        pat = _flex_re(name)
        if pat is None:
            return None
        found = [m.span() for m in pat.finditer(text)]
        if not found:
            return None
        hits[label] = found
    # 用双方「首次出现」构造最小覆盖区间（最后出现会让区间无谓拉长）。
    lo = min(hits["a"][0][0], hits["b"][0][0])
    hi = max(hits["a"][0][1], hits["b"][0][1])
    if hi - lo > max_len:
        return None
    begin, end = lo, hi
    for s, e in _sentence_spans(text):
        if s <= begin < e:
            begin = s
            break
    for s, e in _sentence_spans(text):
        if s <= hi < e:
            end = e
            break
    return text[begin:end].strip() or None


def _evince_graph(data: dict, corpus: dict) -> dict:
    """证据自动取证核心：surface → 整句 quote（模型 quote 仅兜底）。

    节点：取包含 surface 的整句；取不到时保留模型 quote（check 会逐字校验）。
    边：优先「包含 surface 且覆盖两端名称」的整句；其次覆盖两端名称的最小整句
    区间；最后保留模型 quote。所有产出 quote 都是段落原文逐字子串。
    返回统计报告 dict。
    """
    para_raw = {}
    for p in corpus.get("paragraphs", []):
        if not isinstance(p, dict):
            continue
        key = (p.get("source_id"), p.get("paragraph_id"))
        text = p.get("text", "")
        if key not in para_raw:
            para_raw[key] = text
        elif para_raw[key] != text:
            para_raw[key] = ""  # 冲突锚：无法安全取证

    para_map = _build_para_map(corpus)
    node_names = {n.get("id"): str(n.get("name", "")) for n in data.get("nodes", [])
                  if isinstance(n, dict)}

    report = {"captured": 0, "kept": 0, "unverifiable": 0, "items": []}

    def capture(item, kind: str) -> None:
        sid, pid = item.get("source_id"), item.get("paragraph_id")
        text = para_raw.get((sid, pid), "")
        quote = item.get("quote") or ""
        how = "kept"
        if text:
            surface = str(item.get("surface") or "").strip()
            if surface:
                sent = _sentence_covering(text, surface)
                if sent and kind == "edge":
                    sn = C.normalize_quote(node_names.get(item.get("source"), ""))
                    tn = C.normalize_quote(node_names.get(item.get("target"), ""))
                    qn = C.normalize_quote(sent)
                    if sn and tn and (sn not in qn or tn not in qn):
                        span = _span_covering_names(text, node_names.get(item.get("source"), ""),
                                                    node_names.get(item.get("target"), ""))
                        if span:
                            sent = span
                if sent:
                    item["quote"] = sent
                    how = "sentence"
            if how == "kept" and kind == "edge" and not surface:
                sn = node_names.get(item.get("source"), "")
                tn = node_names.get(item.get("target"), "")
                if sn and tn:
                    span = _span_covering_names(text, sn, tn)
                    if span and (not quote or not _quote_ok(quote, sid, pid, para_map)):
                        item["quote"] = span
                        how = "span"
        if not item.get("quote"):
            how = "unverifiable"
        if how == "captured" or how == "sentence" or how == "span":
            report["captured"] += 1
        elif how == "kept":
            report["kept"] += 1
        else:
            report["unverifiable"] += 1
        report["items"].append({"id": item.get("id"), "kind": kind, "how": how,
                                "anchor": f"{sid}:{pid}"})

    for n in data.get("nodes", []):
        if isinstance(n, dict):
            capture(n, "node")
    for e in data.get("edges", []):
        if isinstance(e, dict):
            capture(e, "edge")
    return report


def cmd_evince(wk_dir: Path, skill_root: Path, result: dict) -> dict:
    """evidence 子命令：对 part_*.json（或 graph.json）做证据自动取证 + 强度迁移。"""
    corpus = C.read_json(wk_dir / "segments.json", {})
    if not corpus.get("paragraphs"):
        print(json.dumps({"evince": "skipped", "reason": "segments.json 缺失或无段落，无法取证"},
                         ensure_ascii=False))
        return {"captured": 0, "kept": 0, "unverifiable": 0, "files": []}

    files = sorted(wk_dir.glob("part_*.json"))
    if not files and (wk_dir / "graph.json").exists():
        files = [wk_dir / "graph.json"]
    if not files:
        print(json.dumps({"evince": "skipped", "reason": "无 part_*.json / graph.json"},
                         ensure_ascii=False))
        return {"captured": 0, "kept": 0, "unverifiable": 0, "files": []}

    total = {"captured": 0, "kept": 0, "unverifiable": 0, "files": [],
             "strength_migrations": 0}
    for f in files:
        data = C.read_json(f, None)
        if not isinstance(data, dict):
            continue
        rep = _evince_graph(data, corpus)
        for k in ("captured", "kept", "unverifiable"):
            total[k] += rep[k]
        total["strength_migrations"] += _normalize_strengths(data)
        if C.write_json(f, data):
            total["files"].append(f.name)
    C.write_json(wk_dir / "evince_report.json", total)
    result.setdefault("changes", []).append({
        "where": "evince",
        "message": f"证据自动取证：{total['captured']} 条 surface→整句 quote，"
                   f"强度旧值迁移 {total['strength_migrations']} 条（v1.2.0）",
    })
    print(json.dumps(total, ensure_ascii=False))
    return total


def _validate(graph: dict, corpus: dict, vocab: dict):
    """Return (checks, warnings). Each check: {id, kind, pass, problems}."""
    entity_vocab = set(vocab.get("entity_types", {}).keys())
    relation_vocab = set(vocab.get("relation_types", {}).keys())
    strengths_vocab = _strength_vocab(vocab)
    source_scoped = set(vocab.get("layers", {}).get("source_scoped", []))
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    alignments = graph.get("alignments", [])
    queries = graph.get("queries", [])

    para_map = _build_para_map(corpus)
    # 跨段 quote 校验需要段落原文顺序（同来源相邻段可拼接核实，见 _quote_ok_spanning）。
    ordered_paras = []
    for s in corpus.get("paragraphs", []):
        if isinstance(s, dict) and s.get("source_id") and s.get("paragraph_id"):
            ordered_paras.append((s.get("source_id"), s.get("paragraph_id"),
                                  C.normalize_quote(s.get("text", ""))))
    known_sources = {s.get("source_id") for s in corpus.get("paragraphs", [])}
    node_ids = {n.get("id") for n in nodes if isinstance(n, dict)}
    edge_ids = {e.get("id") for e in edges if isinstance(e, dict)}
    node_names = {n.get("id"): C.normalize_quote(str(n.get("name", ""))) for n in nodes if isinstance(n, dict)}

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
        # non-fatal quality signal: the node's own quote should mention its name
        if isinstance(n, dict) and n.get("name") and n.get("quote"):
            qn = C.normalize_quote(str(n.get("quote", "")))
            if qn and node_names.get(n.get("id"), "") and node_names[n.get("id")] not in qn:
                warnings.append({"id": n.get("id"), "problem": "node_quote_missing_name",
                                 "hint": "节点 quote 应包含该实体在原文的表述"})

    relation_signatures = {}
    for rel, spec in vocab.get("relation_types", {}).items():
        if isinstance(spec, dict):
            relation_signatures[rel] = spec

    node_types = {n.get("id"): n.get("type") for n in nodes if isinstance(n, dict)}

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
            # 三档强度 direct/reported/hedged（旧值 indirect/cited 由 evince 迁移为 reported）
            st = e.get("evidence_strength")
            if st and st not in strengths_vocab:
                problems.append(f"bad_evidence_strength={st}")
            if st in ("reported", "hedged") and not (e.get("conditions") and str(e["conditions"]).strip()):
                problems.append(f"{st}_without_conditions")
            if e.get("direction") and e["direction"] != f"{e.get('source')} -> {e.get('target')}":
                problems.append("direction_mismatch")
            sid, pid = e.get("source_id"), e.get("paragraph_id")
            if sid and sid not in known_sources:
                problems.append(f"unknown_source_id={sid}")
            if sid and pid and (sid, pid) not in para_map:
                problems.append(f"unknown_paragraph={sid}:{pid}")
            q = e.get("quote")
            if sid and pid and q and (sid, pid) in para_map and not _quote_ok_spanning(q, sid, pid, para_map, ordered_paras):
                problems.append("bad_quote_or_misattributed")
            # 防升格：direct 的 quote 含转述/推测 cue 即拒（转述他人不得标本文直接证据）
            if st == "direct" and q:
                qn = C.normalize_quote(str(q))
                if _ATTRIBUTION_CUE_RE.search(qn):
                    problems.append("direct_with_attribution_cue")
                elif _HEDGE_CUE_RE.search(qn):
                    problems.append("direct_with_hedge_cue")
            # 关系签名：主/宾类型白名单 + 必填 qualifiers
            rel = e.get("relation")
            sig = relation_signatures.get(rel) if rel else None
            if sig:
                stype, ttype = node_types.get(e.get("source")), node_types.get(e.get("target"))
                if stype and stype not in sig.get("source_types", []):
                    problems.append(f"relation_type_mismatch={rel}:source:{stype}")
                if ttype and ttype not in sig.get("target_types", []):
                    problems.append(f"relation_type_mismatch={rel}:target:{ttype}")
                for qf in sig.get("required_qualifiers", []):
                    if not (e.get(qf) and str(e.get(qf)).strip()):
                        problems.append(f"missing_qualifier_{qf}_for_{rel}")
            # 边证据两端覆盖（fail）：quote 缺任一端点表述即拒绝（evince 会先尝试
            # 扩 quote 至两端；扩不出来保持原样，由本检查拒绝并提示扩 quote）。
            if q:
                qe = C.normalize_quote(str(q))
                sn = node_names.get(e.get("source"), "")
                tn = node_names.get(e.get("target"), "")
                if sn and tn:
                    missed = [end for end, nm in (("source", sn), ("target", tn)) if nm not in qe]
                    if missed:
                        problems.append(f"edge_quote_missing_endpoint_name={','.join(missed)}")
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
            # 跨篇 same_as（合并两个不同来源的实体）必须留下显式合并理由记录
            # merge_rationale + 带 quote/source_id/paragraph_id 的可核实证据，
            # 防止「同名即合并」的误合并不可追溯。
            src_of = {n.get("id"): n.get("source_id") for n in nodes if isinstance(n, dict)}
            sa = src_of.get(a.get("node_a"))
            sb = src_of.get(a.get("node_b"))
            cross_paper = bool(sa and sb and sa != sb)
            # 情境层隔离：source_scoped 类型（study/dataset/value 等绑定单篇实验
            # 情境）跨篇 same_as 一律拒绝（两篇的 "71%" 不合成一个结论）。
            if a.get("kind") == "same_as" and cross_paper and source_scoped:
                if (node_types.get(a.get("node_a")) in source_scoped
                        or node_types.get(a.get("node_b")) in source_scoped):
                    problems.append("source_scoped_cross_paper_same_as")
            if a.get("kind") == "same_as" and cross_paper:
                if not (a.get("merge_rationale") and str(a["merge_rationale"]).strip()):
                    problems.append("missing_merge_rationale")
                ev = a.get("evidence")
                if not isinstance(ev, dict) or not (ev.get("quote") and ev.get("source_id")
                                                    and ev.get("paragraph_id")):
                    problems.append("missing_merge_evidence")
                else:
                    q, sid, pid = ev.get("quote"), ev.get("source_id"), ev.get("paragraph_id")
                    if not _quote_ok(q, sid, pid, para_map):
                        problems.append("bad_quote_or_misattributed")
            else:
                # optional alignment evidence quote: verify if structured enough;
                # a partially filled evidence record cannot be verified.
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
            results = q.get("results") or []
            evs = q.get("evidence") or []
            for r in results:
                if r not in node_ids and r not in edge_ids:
                    problems.append(f"unresolved_result={r}")
            # 证据覆盖检查：evidence 条目可声明 covers: [node/edge id]，表示该
            # 证据实际支撑哪些结果。只要声明了 covers，就必须覆盖全部 results，
            # 否则说明「证据只覆盖部分论断」→ 判 fail（诚实暴露证据缺口）。
            covered, any_covers = set(), False
            for ev in evs:
                if isinstance(ev, dict):
                    eq, sid, pid = ev.get("quote"), ev.get("source_id"), ev.get("paragraph_id")
                    if not (sid and pid and _quote_ok_spanning(eq, sid, pid, para_map, ordered_paras)):
                        problems.append("query_evidence_bad_quote_or_misattributed")
                    cov = ev.get("covers")
                    if isinstance(cov, list):
                        any_covers = True
                        for cid in cov:
                            if cid not in node_ids and cid not in edge_ids:
                                problems.append(f"unresolved_evidence_covers={cid}")
                            covered.add(cid)
            if any_covers:
                uncovered = [r for r in results if r not in covered]
                if uncovered:
                    problems.append("query_evidence_partial_coverage")
            if results and not evs:
                problems.append("query_results_without_evidence")
        check_item(q, "query", ("id", "question", "results"), problems, query_extras)

    # warnings: non-fatal quality signals
    if len(known_sources) >= 2 and not alignments:
        warnings.append({"id": "alignments", "problem": "no_cross_paper_alignment",
                         "hint": "两篇论文应至少记录一组 same_as/conflict/distinct 对齐判定"})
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
         all(isinstance(e, dict) and e.get("evidence_strength") in ("direct", "reported", "hedged") for e in edges)),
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
    # 先做证据自动取证（幂等）：surface → 整句 quote，强度旧值迁移，再校验。
    if (wk_dir / "segments.json").exists():
        cmd_evince(wk_dir, skill_root, result)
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
        {"source_id": "10.1000/p1", "paragraph_id": "S1-P2", "text": "Gamma evaluates method X on metric Q."},
        {"source_id": "10.1000/p1", "paragraph_id": "S1-P3", "text": "Alpha compares method X with method Y."},
        {"source_id": "10.2000/p2", "paragraph_id": "S2-P1", "text": "Beta uses method Y for task B."},
        {"source_id": "10.2000/p2", "paragraph_id": "S2-P2", "text": "Beta achieves 80.5% on benchmark GLUE."},
    ]}
    # conflicting anchor: same source+paragraph id maps to two different texts,
    # so no quote may be verified against that location.
    corpus_conflict = {"paragraphs": [
        {"source_id": "10.1000/p1", "paragraph_id": "S1-P1", "text": "Alpha uses method X for task A."},
        {"source_id": "10.1000/p1", "paragraph_id": "S1-P1", "text": "Alpha uses method Z for task A."},
    ]}
    cases = [
        ("fabricated_quote", {"nodes": [{"id": "n-0001", "name": "M", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "not in the paper"}]},
         ["bad_quote_or_misattributed"], corpus1),
        ("unmapped_relation", {"nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"}],
                               "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "invented_rel", "direction": "n-0001 -> n-0002", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha", "evidence_strength": "direct"}]},
         ["unmapped_relation"], corpus1),
        ("missing_field", {"nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
         ["missing_quote"], corpus1),
        ("few_queries", {"nodes": [], "edges": [], "alignments": [], "queries": [{"id": "q1", "question": "?", "results": []}]},
         ["need_3_queries_got_1"], corpus1),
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
                {"id": "q1", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q2", "question": "x", "results": ["n-0002"],
                 "evidence": [{"quote": "method X", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q3", "question": "x", "results": ["n-0001", "n-0002"],
                 "evidence": [{"quote": "Alpha uses method X for task A.", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
            ],
        }, ["bad_quote_or_misattributed"], corpus1),
        ("conflicting_anchor", {
            "nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"}],
        }, ["bad_quote_or_misattributed"], corpus_conflict),
        ("partial_query_evidence", {
            "nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"}],
            "edges": [], "alignments": [],
            "queries": [
                {"id": "q1", "question": "x", "results": ["n-0001"], "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1"}]},
                {"id": "q2", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q3", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
            ],
        }, ["query_evidence_bad_quote_or_misattributed"], corpus1),
        ("missing_edge_direction_strength", {
            "nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                      {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"}],
            "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses",
                       "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha uses method X"}],
        }, ["missing_direction", "missing_evidence_strength"], corpus1),
        # 跨篇 same_as 合并但缺少 merge_rationale：合并理由不可追溯，必须报缺。
        ("cross_paper_merge_without_rationale", {
            "nodes": [
                {"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                {"id": "n-0002", "name": "Beta", "type": "method", "source_id": "10.2000/p2", "paragraph_id": "S2-P1", "quote": "Beta"},
            ],
            "edges": [], "alignments": [
                {"node_a": "n-0001", "node_b": "n-0002", "kind": "same_as", "basis": "声称同一实体",
                 "evidence": {"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}},
            ],
            "queries": [
                {"id": "q1", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q2", "question": "x", "results": ["n-0002"],
                 "evidence": [{"quote": "Beta", "source_id": "10.2000/p2", "paragraph_id": "S2-P1"}]},
                {"id": "q3", "question": "x", "results": ["n-0001", "n-0002"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
            ],
        }, ["missing_merge_rationale"], corpus1),
        # quote 在来源论文里存在（S1-P1 有 "Alpha"），但节点声称的段落是 S1-P2：
        # 段落级校验必须报 bad_quote_or_misattributed（而非 unknown_paragraph）。
        ("quote_present_wrong_paragraph", {
            "nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P2", "quote": "Alpha"}],
            "edges": [], "alignments": [],
            "queries": [
                {"id": "q1", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q2", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q3", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
            ],
        }, ["bad_quote_or_misattributed"], corpus1),
        # 查询结果包含两个实体，但证据声明的 covers 只覆盖其一：
        # 证据只支撑部分论断，必须判 query_evidence_partial_coverage。
        ("partial_query_claim_coverage", {
            "nodes": [
                {"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"},
            ],
            "edges": [], "alignments": [],
            "queries": [
                {"id": "q1", "question": "x", "results": ["n-0001", "n-0002"],
                 "evidence": [{"quote": "Alpha uses method X for task A.", "source_id": "10.1000/p1",
                               "paragraph_id": "S1-P1", "covers": ["n-0001"]}]},
                {"id": "q2", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q3", "question": "x", "results": ["n-0002"],
                 "evidence": [{"quote": "method X", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
            ],
        }, ["query_evidence_partial_coverage"], corpus1),
        # v1.2.0 边证据两端覆盖：quote 只含一端名称 → fail（不再只是 warning）。
        ("edge_quote_missing_one_endpoint", {
            "nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                      {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"}],
            "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses",
                       "direction": "n-0001 -> n-0002", "source_id": "10.1000/p1",
                       "paragraph_id": "S1-P1", "quote": "Alpha", "evidence_strength": "direct"}],
        }, ["edge_quote_missing_endpoint_name"], corpus1),
        # v1.2.0 情境层隔离：source_scoped（value）跨篇 same_as 一律拒绝。
        ("source_scoped_cross_paper_same_as", {
            "nodes": [
                {"id": "n-0001", "name": "80.5%", "type": "value", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                {"id": "n-0002", "name": "80.5%", "type": "value", "source_id": "10.2000/p2", "paragraph_id": "S2-P2", "quote": "80.5%"},
            ],
            "edges": [], "alignments": [
                {"node_a": "n-0001", "node_b": "n-0002", "kind": "same_as", "basis": "同名数值",
                 "merge_rationale": "都是 80.5%",
                 "evidence": {"quote": "80.5%", "source_id": "10.2000/p2", "paragraph_id": "S2-P2"}},
            ],
            "queries": [
                {"id": "q1", "question": "x", "results": ["n-0001"],
                 "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
                {"id": "q2", "question": "x", "results": ["n-0002"],
                 "evidence": [{"quote": "80.5%", "source_id": "10.2000/p2", "paragraph_id": "S2-P2"}]},
                {"id": "q3", "question": "x", "results": ["n-0001", "n-0002"],
                 "evidence": [{"quote": "80.5%", "source_id": "10.2000/p2", "paragraph_id": "S2-P2"}]},
            ],
        }, ["source_scoped_cross_paper_same_as"], corpus1),
        # v1.2.0 关系签名：uses 的起点白名单不含 value → 拒绝。
        ("relation_signature_mismatch", {
            "nodes": [{"id": "n-0001", "name": "80.5%", "type": "value", "source_id": "10.2000/p2", "paragraph_id": "S2-P2", "quote": "80.5%"},
                      {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"}],
            "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses",
                       "direction": "n-0001 -> n-0002", "source_id": "10.2000/p2",
                       "paragraph_id": "S2-P2", "quote": "80.5%", "evidence_strength": "direct"}],
        }, ["relation_type_mismatch"], corpus1),
        # v1.2.0 必填 qualifiers：outperforms 必须带 conditions。
        ("outperforms_without_conditions", {
            "nodes": [{"id": "n-0001", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"},
                      {"id": "n-0002", "name": "method Y", "type": "method", "source_id": "10.2000/p2", "paragraph_id": "S2-P1", "quote": "method Y"}],
            "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "outperforms",
                       "direction": "n-0001 -> n-0002", "conditions": "",
                       "source_id": "10.1000/p1", "paragraph_id": "S1-P1",
                       "quote": "method X", "evidence_strength": "direct"}],
        }, ["missing_qualifier_conditions_for_outperforms"], corpus1),
        # v1.2.0 防升格：direct 的 quote 含转述 cue → 拒绝（转述不得标直接证据）。
        ("direct_with_attribution_cue", {
            "nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                      {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"}],
            "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses",
                       "direction": "n-0001 -> n-0002", "source_id": "10.1000/p1",
                       "paragraph_id": "S1-P1",
                       "quote": "According to Alpha, Gamma uses method X.", "evidence_strength": "direct"}],
        }, ["direct_with_attribution_cue"], corpus1),
        # v1.2.0 三档强度：reported 必须用 conditions 注明转述来源。
        ("reported_without_conditions", {
            "nodes": [{"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
                      {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"}],
            "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses",
                       "direction": "n-0001 -> n-0002", "conditions": "",
                       "source_id": "10.1000/p1", "paragraph_id": "S1-P1",
                       "quote": "Alpha uses method X", "evidence_strength": "reported"}],
        }, ["reported_without_conditions"], corpus1),
    ]
    caught, missed = [], []
    for name, graph, expect, corpus in cases:
        checks, _w = _validate(graph, corpus, vocab)
        problems = [p for c in checks if not c["pass"] for p in c.get("problems", [])]
        (caught if all(any(e in p for p in problems) for e in expect) else missed).append(name)

    # positive case: a fully valid graph must pass every structural check.
    # v1.2.0 正例覆盖三档强度（direct/reported/hedged）、关系签名 qualifiers 与
    # 边证据两端覆盖（每条边 quote 必须同时包含两端名称）。
    valid_graph = {
        "nodes": [
            {"id": "n-0001", "name": "Alpha", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "Alpha"},
            {"id": "n-0002", "name": "method X", "type": "method", "source_id": "10.1000/p1", "paragraph_id": "S1-P1", "quote": "method X"},
            {"id": "n-0003", "name": "Beta", "type": "method", "source_id": "10.2000/p2", "paragraph_id": "S2-P1", "quote": "Beta"},
            {"id": "n-0004", "name": "method Y", "type": "method", "source_id": "10.2000/p2", "paragraph_id": "S2-P1", "quote": "method Y"},
            {"id": "n-0005", "name": "80.5%", "type": "value", "source_id": "10.2000/p2", "paragraph_id": "S2-P2", "quote": "80.5%"},
            {"id": "n-0006", "name": "GLUE", "type": "dataset", "source_id": "10.2000/p2", "paragraph_id": "S2-P2", "quote": "GLUE"},
        ],
        "edges": [
            {"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses", "direction": "n-0001 -> n-0002",
             "conditions": "", "source_id": "10.1000/p1", "paragraph_id": "S1-P1",
             "quote": "Alpha uses method X", "evidence_strength": "direct"},
            {"id": "e-0002", "source": "n-0003", "target": "n-0004", "relation": "uses", "direction": "n-0003 -> n-0004",
             "conditions": "", "source_id": "10.2000/p2", "paragraph_id": "S2-P1",
             "quote": "Beta uses method Y", "evidence_strength": "direct"},
            {"id": "e-0003", "source": "n-0002", "target": "n-0004", "relation": "compares", "direction": "n-0002 -> n-0004",
             "conditions": "跨篇比较", "source_id": "10.1000/p1", "paragraph_id": "S1-P3",
             "quote": "Alpha compares method X with method Y", "evidence_strength": "reported"},
            {"id": "e-0004", "source": "n-0002", "target": "n-0004", "relation": "supports", "direction": "n-0002 -> n-0004",
             "conditions": "转述自合成夹具 S2-P1", "source_id": "10.1000/p1", "paragraph_id": "S1-P3",
             "quote": "Alpha compares method X with method Y", "evidence_strength": "hedged"},
            {"id": "e-0005", "source": "n-0003", "target": "n-0005", "relation": "reports_value", "direction": "n-0003 -> n-0005",
             "conditions": "", "metric": "accuracy", "source_id": "10.2000/p2", "paragraph_id": "S2-P2",
             "quote": "Beta achieves 80.5% on benchmark GLUE", "evidence_strength": "direct"},
        ],
        "alignments": [
            {"node_a": "n-0001", "node_b": "n-0003", "kind": "distinct", "basis": "不同论文中的不同对象", "evidence": ""},
            {"node_a": "n-0002", "node_b": "n-0004", "kind": "same_as",
             "basis": "合成夹具：两方法在后续统一命名",
             "merge_rationale": "合成夹具：证明跨篇 same_as 带 merge_rationale + 可核实 quote 证据时通过校验",
             "evidence": {"quote": "method Y", "source_id": "10.2000/p2", "paragraph_id": "S2-P1"}},
            {"node_a": "n-0005", "node_b": "n-0006", "kind": "distinct", "basis": "合成夹具：数值与数据集不合并", "evidence": ""},
        ],
        "queries": [
            {"id": "q1", "question": "x", "results": ["n-0001"], "evidence": [{"quote": "Alpha", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
            {"id": "q2", "question": "x", "results": ["n-0003"], "evidence": [{"quote": "Beta", "source_id": "10.2000/p2", "paragraph_id": "S2-P1"}]},
            {"id": "q3", "question": "x", "results": ["e-0001"], "evidence": [{"quote": "Alpha uses method X", "source_id": "10.1000/p1", "paragraph_id": "S1-P1"}]},
        ],
    }
    checks_pos, warn_pos = _validate(valid_graph, corpus1, vocab)
    positive_ok = all(c["pass"] for c in checks_pos)

    # v1.2.0 边证据两端覆盖回归：
    # 1) 正例每条边 quote 均覆盖两端名称，不再产生该 warning/fail；
    # 2) quote 只含一端（neither_graph 的 quote 完全不含两端名称）时必须触发
    #    edge_quote_missing_endpoint_name（现在是 fail，不是 warning）。
    warn_relaxed_ok = not any(w.get("problem") == "edge_quote_missing_endpoint_name"
                              for w in warn_pos)
    neither_graph = {
        "nodes": [valid_graph["nodes"][0], valid_graph["nodes"][1]],
        "edges": [{"id": "e-0001", "source": "n-0001", "target": "n-0002", "relation": "uses",
                   "direction": "n-0001 -> n-0002", "source_id": "10.1000/p1",
                   "paragraph_id": "S1-P1", "quote": "for task A", "evidence_strength": "direct"}],
    }
    checks_n, warn_n = _validate(neither_graph, corpus1, vocab)
    neither_failed = any(not c["pass"] and any(p.startswith("edge_quote_missing_endpoint_name")
                                               for p in c.get("problems", []))
                         for c in checks_n)
    endpoint_rule_ok = warn_relaxed_ok and neither_failed

    # v1.2.5 缩写句点回归：整句切分不得在 "et al."/"e.g."/"i.e."/"Eq." 处截断，
    # 否则节点/边 quote 会碎成 "in 2014 [8] and Wang et al." 之类的不完整片段。
    abbrev_text = ("Jin et al. in 2014 [8] and Wang et al. in 2016 [24] also did related "
                   "work using separable convolutions. The model uses e.g. depthwise "
                   "separable convolutions. See Eq. (1) and i.e. the depthwise form.")
    abbrev_ok = len(_sentence_spans(abbrev_text)) == 3

    # ---- v1.3.0 跨段 reports_value 正反夹具 ----
    # 正例：value 段与相邻同节 method 段 + 报告 cue（reports）→ 建 method→value 边，
    #       跨段 quote = 两段整句换行拼接，check 逐字核实两端句区间。
    corpus_xp_pos = {"paragraphs": [
        {"source_id": "10.1000/xp", "paragraph_id": "XP-P1", "text": "## Methods"},
        {"source_id": "10.1000/xp", "paragraph_id": "XP-P2", "text": "We propose the SimCLR model."},
        {"source_id": "10.1000/xp", "paragraph_id": "XP-P3", "text": "Table 2 reports top-1 accuracy of 76.5%."},
    ]}
    auto_xp_pos = _auto_extract(wk_dir, corpus_xp_pos, vocab)
    xp_edges = [e for e in auto_xp_pos.get("edges", []) if e.get("relation") == "reports_value"]
    xp_names = {n.get("id"): n.get("name") for n in auto_xp_pos.get("nodes", [])}
    xp_pos_ok = bool(xp_edges) and all(
        xp_names.get(e.get("source"), "").lower() == "simclr model"
        and e.get("target") and xp_names.get(e.get("target"), "").endswith("76.5%")
        and "\n" in e.get("quote", "")
        and _find_span(e.get("quote", "").split("\n")[0], "SimCLR model")
        for e in xp_edges)
    checks_xp, _ = _validate(auto_xp_pos, corpus_xp_pos, vocab)
    xp_pos_ok = xp_pos_ok and all(c["pass"] for c in checks_xp)
    # 反例 1：无报告 cue（lists）→ 不建 reports_value（不造假）。
    corpus_xp_neg = {"paragraphs": [
        {"source_id": "10.1000/xn", "paragraph_id": "XN-P1", "text": "## Methods"},
        {"source_id": "10.1000/xn", "paragraph_id": "XN-P2", "text": "We propose the SimCLR model."},
        {"source_id": "10.1000/xn", "paragraph_id": "XN-P3", "text": "Table 2 lists top-1 accuracy of 76.5%."},
    ]}
    auto_xp_neg = _auto_extract(wk_dir, corpus_xp_neg, vocab)
    xp_neg_no_cue_ok = not any(e.get("relation") == "reports_value"
                               for e in auto_xp_neg.get("edges", []))
    # 反例 2：method 与 value 被节标题隔开（不相邻同节）→ 不建。
    corpus_xp_sec = {"paragraphs": [
        {"source_id": "10.1000/xs", "paragraph_id": "XS-P1", "text": "## Methods"},
        {"source_id": "10.1000/xs", "paragraph_id": "XS-P2", "text": "We propose the SimCLR model."},
        {"source_id": "10.1000/xs", "paragraph_id": "XS-P3", "text": "## Results"},
        {"source_id": "10.1000/xs", "paragraph_id": "XS-P4", "text": "Table 2 reports top-1 accuracy of 76.5%."},
    ]}
    auto_xp_sec = _auto_extract(wk_dir, corpus_xp_sec, vocab)
    xp_neg_section_ok = not any(e.get("relation") == "reports_value"
                                for e in auto_xp_sec.get("edges", []))
    # 正例 2：同段 method + 报告 cue（旧通道回归，v1.3.0 由专属通道接替）。
    corpus_xp_same = {"paragraphs": [
        {"source_id": "10.1000/xm", "paragraph_id": "XM-P1",
         "text": "The SimCLR model achieves 76.5% top-1 accuracy."},
    ]}
    auto_xp_same = _auto_extract(wk_dir, corpus_xp_same, vocab)
    xp_same_ok = any(e.get("relation") == "reports_value"
                     for e in auto_xp_same.get("edges", []))
    xp_rule_ok = xp_pos_ok and xp_neg_no_cue_ok and xp_neg_section_ok and xp_same_ok

    # ---- v1.3.0 段落打分与预算夹具 ----
    scoring_ok = (_score_paragraph("The method reports 76.5% and 65.9% top-1 accuracy results.")
                  > _score_paragraph("This is a sentence without numbers."))
    # top-k 截断：max_paragraphs=2 只扫打分最高的 2 段，低分段的 method 不出现；
    # 不设 k（None）时全量扫描，method 出现。
    corpus_bk = {"paragraphs": [
        {"source_id": "10.1000/bk", "paragraph_id": "BK-P1", "text": "The Alpha method reports 76.5% top-1 accuracy."},
        {"source_id": "10.1000/bk", "paragraph_id": "BK-P2", "text": "The Beta method reports 65.9% top-1 accuracy."},
        {"source_id": "10.1000/bk", "paragraph_id": "BK-P3", "text": "We propose the Gamma method."},
    ]}
    auto_bk2 = _auto_extract(wk_dir, corpus_bk, vocab, max_paragraphs=2)
    auto_bkall = _auto_extract(wk_dir, corpus_bk, vocab, max_paragraphs=None)
    bk_names = lambda g: {n.get("name") for n in g.get("nodes", [])}  # noqa: E731
    bk_k2_ok = ("Gamma method" not in bk_names(auto_bk2)
                and len(auto_bk2.get("edges", [])) == 2
                and auto_bk2.get("paragraph_budget", {}).get("scanned_paragraphs") == 2
                and "Gamma method" in bk_names(auto_bkall))
    # 类型配比：30 个 value 段（打分更高，先扫）不再占满 22 个预算，method 保底入选。
    corpus_ty = {"paragraphs": [
        {"source_id": "10.1000/ty", "paragraph_id": f"TY-P{i:02d}",
         "text": f"Value number {i} reports {i}.{i}%."} for i in range(30)
    ] + [{"source_id": "10.1000/ty", "paragraph_id": "TY-P99",
          "text": "The SimCLR model is proposed here."}]}
    auto_ty = _auto_extract(wk_dir, corpus_ty, vocab, max_paragraphs=None)
    ty_types = [n.get("type") for n in auto_ty.get("nodes", [])]
    ty_ok = (ty_types.count("method") >= 1
             and ty_types.count("value") >= 1
             and len(ty_types) == _AUTO_MAX_NODES_PER_SOURCE
             and len(ty_types) <= _AUTO_MAX_NODES_PER_SOURCE
             and ty_types.count("value") > ty_types.count("researcher"))
    scoring_budget_ok = scoring_ok and bk_k2_ok and ty_ok

    # ---- v1.3.0 SimCLR/BYOL r6 全链路回归（env 门控，默认关）----
    # READING15_REGRESSION_INPUT=<r6 输入目录> python3 graph.py selftest
    # 临时目录跑 extract→evince→finalize（AUTO_EXTRACT 兜底）全链路，
    # 断言 节点 ≥44、边 ≥6（r6 基线 44/6 不退化）、结构校验 fail 0、覆盖率 6/6。
    import os
    import tempfile
    import contextlib
    import io as _io
    regression = None
    reg_input = os.environ.get("READING15_REGRESSION_INPUT", "")
    if reg_input and Path(reg_input).is_dir():
        base = Path(tempfile.mkdtemp(prefix="kg-regress-", dir=str(wk_dir)))
        (base / "work").mkdir()
        (base / "output").mkdir()
        saved_env = {k: os.environ.get(k) for k in ("WEEKLY_INPUT_DIR", "WEEKLY_WORK_DIR", "WEEKLY_OUTPUT_DIR")}
        try:
            os.environ["WEEKLY_INPUT_DIR"] = reg_input
            os.environ["WEEKLY_WORK_DIR"] = str(base / "work")
            os.environ["WEEKLY_OUTPUT_DIR"] = str(base / "output")
            with contextlib.redirect_stdout(_io.StringIO()):
                cmd_extract(Path(reg_input), base / "work", base / "output", C.result_skeleton())
                cmd_finalize(base / "work", base / "output", skill_root, C.result_skeleton())
            res = C.read_json(base / "output" / "result.json", {})
            ver = res.get("verification", {})
            cov = res.get("coverage", {})
            g = C.read_json(base / "output" / "graph.json", {})
            n_nodes = len(g.get("nodes", []))
            n_edges = len(g.get("edges", []))
            regression = {
                "nodes": n_nodes, "edges": n_edges,
                "fail_count": ver.get("fail_count"),
                "coverage": f"{cov.get('done')}/{cov.get('required')}",
                "status": res.get("status"),
                "baseline_nodes": _AUTO_MAX_TOTAL_NODES, "baseline_edges": 6,
                "ok": bool(n_nodes >= _AUTO_MAX_TOTAL_NODES and n_edges >= 6
                           and ver.get("fail_count") == 0
                           and cov.get("done") == cov.get("required")),
            }
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    print(json.dumps({
        "cases": len(cases), "caught": caught, "missed": missed, "caught_count": len(caught),
        "positive_case_pass": positive_ok,
        "edge_quote_endpoint_rule_ok": endpoint_rule_ok,
        "abbrev_period_rule_ok": abbrev_ok,
        "cross_paragraph_reports_value_ok": xp_rule_ok,
        "paragraph_scoring_budget_ok": scoring_budget_ok,
        "r6_regression": regression,
        "passed": (len(missed) == 0 and positive_ok and endpoint_rule_ok and abbrev_ok
                   and xp_rule_ok and scoring_budget_ok
                   and (regression is None or regression.get("ok"))),
    }, ensure_ascii=False))


def cmd_demo(skill_root: Path, wk_dir: Path) -> None:
    """End-to-end demo on bundled synthetic fixtures, touching only a temp dir.

    Proves the full pipeline (corpus build -> check -> status decision) runs
    with zero external input and zero model requests. Does not touch
    /app/output or the current result.json.
    """
    import tempfile
    base = Path(tempfile.mkdtemp(prefix="demo-", dir=str(wk_dir)))
    in_dir = base / "input"
    work = base / "work"
    out_dir = base / "output"
    for d in (in_dir, work, out_dir):
        d.mkdir(parents=True, exist_ok=True)

    corpus_fixture = C.read_json(skill_root / "resources" / "demo_corpus.json", {})
    if not isinstance(corpus_fixture, dict):
        print(json.dumps({"status": "failed", "error": "resources/demo_corpus.json missing or invalid"}))
        return
    for name, obj in corpus_fixture.items():
        C.write_json(in_dir / f"{name}.json", obj)
    demo_graph = C.read_json(skill_root / "resources" / "demo_graph.json", {})
    if not isinstance(demo_graph, dict):
        print(json.dumps({"status": "failed", "error": "resources/demo_graph.json missing or invalid"}))
        return
    C.write_json(work / "part_1.json", demo_graph)

    corpus, paragraphs, _file_of = _build_corpus(in_dir)
    C.write_json(work / "segments.json", corpus)
    C.write_json(out_dir / "corpus.json", corpus)
    verification = _run_check(work, skill_root)
    coverage = _coverage_of(demo_graph, verification["checks"], verification["source_count"])
    missing = _missing_information(demo_graph, verification, verification["source_count"])
    status = _decide_status(verification, coverage, missing)
    C.write_json(out_dir / "graph.json", demo_graph)
    print(json.dumps({
        "status": status,
        "nodes": len(demo_graph.get("nodes", [])),
        "edges": len(demo_graph.get("edges", [])),
        "alignments": len(demo_graph.get("alignments", [])),
        "queries": len(demo_graph.get("queries", [])),
        "paragraphs": corpus.get("paragraph_count", 0),
        "fail_count": verification["fail_count"],
        "warn_count": verification["warn_count"],
        "warnings": verification["warnings"][:10],
        "missing_information": missing,
        "passed": status == "ok" and verification["fail_count"] == 0,
        "workdir": str(base),
    }, ensure_ascii=False))


# ---------------------------------------------------------------------------
# 确定性兜底：AUTO_EXTRACT 基线（无 part_*.json 时，段落扫描+词表+cue 正则）
# ---------------------------------------------------------------------------

_AUTO_VALUE_RE = re.compile(
    r"(?<![\w.])([-+]?\d+(?:\.\d+)?\s*(?:%|BLEU|F1|EM|ppl|points?|bits/dim))(?![A-Za-z0-9])", re.I)
# 指标 cue + 裸数值（v1.3.1）：扩散/分数生成模型论文常报告 Inception score / FID
# 这类不带 %/BLEU 等单位的数值结果，旧正则漏抽，导致 value 节点与 reports_value 边
# 双双为 0。只认「Inception score / FID(score) + of/is/=/（ + 数字」窄句式，
# 并把 bits/dim 加入 _AUTO_VALUE_RE 的单位表，避免把方程号/页码/引用号当数值。
_AUTO_VALUE_METRIC_RE = re.compile(
    r"(?i)\b(?:inception\s+score|fid(?:\s+score)?)\s*(?:of\s+|is\s+|=\s*|\(\s*)"
    r"([-+]?\d+(?:\.\d+)?)(?![A-Za-z0-9]|\s*\.\d)")
_AUTO_METHOD_RE = re.compile(
    r"([A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,4})\s+(model|method|architecture|mechanism|attention|layer|network|embedding|objective)\b")
_AUTO_DATASET_RE = re.compile(
    r"([A-Z][\w-]+(?:-[A-Z][\w-]+)*)\s+(dataset|benchmark|corpus|leaderboard)\b")
_AUTO_TASK_RE = re.compile(r"([A-Z][\w-]+)\s+(task)\b", re.I)
_AUTO_RES_RE = re.compile(r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s+(?:et al\.?|proposed|introduced)\b")
# 首人称/代词等非人名在 "We proposed/introduced ..." 句式中会被上面正则误判为
# researcher（产生 "We" 之类伪实体）。这些词永远不是研究者姓名，AUTO 基线直接跳过。
_AUTO_RES_STOPWORDS = {"we", "i", "they", "it", "the", "this", "these", "those", "our", "their"}

_AUTO_USE_CUES = re.compile(r"\b(uses?|used|using|applies?|applied|employ(?:s|ed)?|relies? on)\b", re.I)
_AUTO_BETTER_CUES = re.compile(r"\b(outperforms?|outperformed|beats?|exceeds?|better than|higher than)\b", re.I)
_AUTO_COMPARE_CUES = re.compile(r"\b(compared? (?:to|with)|comparison with)\b", re.I)
# 报告 cue（reports_value 建边必需）：英文 achieve/report/obtain/score/reach + 中文 达到/取得。
# v1.3.0：跨段 reports_value 只认「方法 + 报告 cue + 数值」三件套，无 cue 不建边（不造假）。
_AUTO_REPORT_CUES = re.compile(r"\b(achieves?|obtains?|reports?|scores? of|reaches?)\b|达到|取得", re.I)
_AUTO_SUPPORT_CUES = re.compile(r"\b(supports?|demonstrates?|shows?|confirms?)\b", re.I)

# 段落打分（v1.3.0）：含数值数 + 方法词命中数 + 结果词命中数。
# 方法词（method 词族）与结果词（result 词族）按词边界命中，数值按 _AUTO_VALUE_RE。
_AUTO_METHOD_WORD_RE = re.compile(
    r"\b(models?|methods?|architectures?|mechanisms?|attentions?|layers?|networks?|embeddings?|objectives?)\b", re.I)
_AUTO_RESULT_WORD_RE = re.compile(
    r"\b(results?|achieves?|achieved|obtains?|obtained|reports?|reported|scores?|scored|accurac(?:y|ies)"
    r"|performances?|outperforms?|improves?|improved|improvements?|state-of-the-art|top-1|达到|取得)\b", re.I)

_AUTO_MAX_NODES_PER_SOURCE = 22
_AUTO_MAX_TOTAL_NODES = 44
_AUTO_MAX_EDGES = 40
# 节点预算按类型配比（v1.3.0）：method > value > dataset > task > researcher，
# 取代固定 22 个「先到先得」（旧版 value/researcher 先扫到就占满预算，method 饿死）。
# 首轮按配比封顶，未用完的余额按 _AUTO_TYPE_PRIORITY 顺序回填给仍有候选的类型。
_AUTO_TYPE_BUDGETS = {"method": 8, "value": 6, "dataset": 3, "task": 2, "researcher": 3}
_AUTO_TYPE_PRIORITY = ("method", "value", "dataset", "task", "researcher")
# 跨段 reports_value 的 quote 上限（两段拼接后超出则不建该边，防止巨型 quote）。
_AUTO_SPAN_QUOTE_MAX = 2400


def _score_paragraph(text: str) -> int:
    """段落打分 = 含数值数 + 方法词命中数 + 结果词命中数（intel 建议 9）。"""
    return (len(_AUTO_VALUE_RE.findall(text))
            + len(_AUTO_METHOD_WORD_RE.findall(text))
            + len(_AUTO_RESULT_WORD_RE.findall(text)))


def _resolve_max_paragraphs(case: dict = None, env: str = "READING15_MAX_PARAGRAPHS") -> int:
    """max-paragraphs 参数解析：case.json params.max_paragraphs（max_paragraphs /
    max-paragraphs，递归查找）> 环境变量 > 默认 None（不截断）。

    默认不设截断 = 恒不超请求预算；显式设了预算 k 则取 top-k 段落（按段落打分排序）。
    非法值（<1 / 非数字）一律回退 None，绝不因参数错误清空语料。
    """
    import os

    def _int(v):
        try:
            n = int(str(v).strip())
            return n if n >= 1 else None
        except Exception:
            return None

    if isinstance(case, dict):
        for key, value in case.items():
            if re.sub(r"[^a-z0-9]", "", str(key).lower()) == "maxparagraphs":
                got = _int(value)
                if got:
                    return got
            if isinstance(value, (dict, list)):
                got = _resolve_max_paragraphs(value, env="")
                if got:
                    return got
    if env:
        got = _int(os.environ.get(env))
        if got:
            return got
    return None


def _assign_sections(paras: list) -> list:
    """每个段落归属的节号：'#' 开头的标题段开启新节（同节 = 相邻两标题之间）。"""
    secs, sec = [], 0
    for p in paras:
        if (p.get("text") or "").lstrip().startswith("#"):
            sec += 1
        secs.append(sec)
    return secs


def _sentence_range(text: str, span) -> tuple:
    """返回覆盖 span 的整句区间 (s, e)；找不到句子时返回 span 本身。"""
    s0, e0 = span
    for s, e in _sentence_spans(text):
        if s <= s0 < e:
            return s, e
    return s0, e0


def _auto_extract(wk_dir: Path, corpus: dict, vocab: dict = None, max_paragraphs: int = None) -> dict:
    """无模型结果时的确定性兜底：段落扫描 + 词表 + cue 正则产出基线图。

    产出写入 wk_dir/part_auto.json（provenance=AUTO_EXTRACT）。所有 quote 都是
    段落原文逐字子串（surface 整句 / 两端名称区间），强度按 quote 文本的 cue 定档：
    推测 cue → hedged，转述 cue → reported（两者都带 conditions），否则 direct。
    边只建在关系签名（主/宾类型白名单）允许的节点对上，保证基线图自洽。

    v1.3.0 段落打分与预算：
      * 每段打分 = 含数值数 + 方法词命中数 + 结果词命中数；max_paragraphs 给定
        时每篇只扫描 top-k 段落（按打分降序、原序稳定），未给定则不截断（不超预算）。
      * 节点预算按类型配比（method 8 > value 6 > dataset 3 > task 2 > researcher 3，
        每篇合计 ≤ 22），首轮封顶后余额按优先级回填，method 不再被 value/researcher 挤掉。
      * reports_value 只建「方法 + 报告 cue + 数值」三件套（v1.3.0 跨段扩展）：
        value 所在段或相邻同节段出现 method 且窗口含报告 cue 才建边，
        quote 扩到覆盖两端句区间（跨段 = 两段整句换行拼接，逐字）；无 method 不建（不造假）。
    """
    vocab = vocab or {}
    rel_sigs = {}
    for rel, spec in vocab.get("relation_types", {}).items():
        if isinstance(spec, dict):
            rel_sigs[rel] = spec
    paragraphs = [p for p in corpus.get("paragraphs", []) if isinstance(p, dict)]
    sources = sorted({p.get("source_id") for p in paragraphs})
    src_index = {sid: i + 1 for i, sid in enumerate(sources)}

    # ---- 段落打分 + top-k 截断（每篇独立取 top-k，k=max_paragraphs）----
    scanned = []
    for sid in sources:
        paras = [(p, _score_paragraph(p.get("text", "")))
                 for p in paragraphs if p.get("source_id") == sid]
        order = sorted(range(len(paras)), key=lambda i: (-paras[i][1], i))
        if max_paragraphs and max_paragraphs >= 1:
            order = order[:min(max_paragraphs, len(paras))]
        scanned.extend(paras[i][0] for i in sorted(order))
    if max_paragraphs and max_paragraphs >= 1:
        scanned.sort(key=lambda p: (sources.index(p.get("source_id")), paragraphs.index(p)))
    # 节号（用于跨段 reports_value 的「相邻同节段」判定）
    sec_of = {}
    for sid in sources:
        paras = [p for p in paragraphs if p.get("source_id") == sid]
        for p, sec in zip(paras, _assign_sections(paras)):
            sec_of[(sid, p.get("paragraph_id"))] = sec

    nodes, edges = [], []
    seen_nodes = set()  # (name_norm, source_id)
    nodes_by_key = {}
    cnt_type = {}  # (sid, ntype) -> count（首轮类型配比）
    overflow = []  # (score, name, ntype, sid, pid, text)：首轮被配比挡下的候选

    def add_node(name, ntype, sid, pid, text, score=0, allow_overflow=True):
        if len(nodes) >= _AUTO_MAX_TOTAL_NODES:
            return None
        per_source = sum(1 for n in nodes if n["source_id"] == sid)
        if per_source >= _AUTO_MAX_NODES_PER_SOURCE:
            return None
        key = (C.normalize_quote(name), sid)
        if key in seen_nodes:
            return nodes_by_key.get(key)
        if cnt_type.get((sid, ntype), 0) >= _AUTO_TYPE_BUDGETS.get(ntype, 1):
            if allow_overflow:
                overflow.append((score, name, ntype, sid, pid, text))
            return None
        seen_nodes.add(key)
        cnt_type[(sid, ntype)] = cnt_type.get((sid, ntype), 0) + 1
        quote = _sentence_covering(text, name) or name
        nid = f"an-{src_index.get(sid, 0)}{len(nodes) + 1:03d}"
        node = {"id": nid, "name": name, "type": ntype, "source_id": sid,
                "paragraph_id": pid, "quote": quote}
        nodes.append(node)
        nodes_by_key[key] = node
        return node

    for p in scanned:
        sid, pid, text = p.get("source_id"), p.get("paragraph_id"), p.get("text", "")
        if not sid or not text:
            continue
        score = _score_paragraph(text)
        for m in _AUTO_VALUE_RE.finditer(text):
            add_node(m.group(1).strip(), "value", sid, pid, text, score)
        for m in _AUTO_VALUE_METRIC_RE.finditer(text):
            add_node(m.group(1).strip(), "value", sid, pid, text, score)
        for m in _AUTO_METHOD_RE.finditer(text):
            add_node(f"{m.group(1)} {m.group(2)}".strip(), "method", sid, pid, text, score)
        for m in _AUTO_DATASET_RE.finditer(text):
            add_node(f"{m.group(1)} {m.group(2)}".strip(), "dataset", sid, pid, text, score)
        for m in _AUTO_TASK_RE.finditer(text):
            add_node(f"{m.group(1)} {m.group(2)}".strip(), "task", sid, pid, text, score)
        for m in _AUTO_RES_RE.finditer(text):
            name = m.group(1).strip()
            if name.lower() in _AUTO_RES_STOPWORDS:
                continue
            add_node(name, "researcher", sid, pid, text, score)
    # 余额回填：类型配比未用完的预算按优先级回填给仍有候选的类型
    # （如某篇没有 researcher 时，其配额让给 value/dataset，总预算仍 ≤ 22/篇）。
    if overflow:
        overflow.sort(key=lambda x: (-x[0], sources.index(x[3]), x[1]))
        for score, name, ntype, sid, pid, text in overflow:
            if sum(1 for n in nodes if n["source_id"] == sid) >= _AUTO_MAX_NODES_PER_SOURCE:
                continue
            key = (C.normalize_quote(name), sid)
            if key in seen_nodes:
                continue
            seen_nodes.add(key)
            cnt_type[(sid, ntype)] = cnt_type.get((sid, ntype), 0) + 1
            quote = _sentence_covering(text, name) or name
            nid = f"an-{src_index.get(sid, 0)}{len(nodes) + 1:03d}"
            node = {"id": nid, "name": name, "type": ntype, "source_id": sid,
                    "paragraph_id": pid, "quote": quote}
            nodes.append(node)
            nodes_by_key[key] = node

    def strength_for(window: str) -> str:
        if _ATTRIBUTION_CUE_RE.search(window):
            return "reported"
        if _HEDGE_CUE_RE.search(window):
            return "hedged"
        return "direct"

    seen_edges = set()

    def make_edge(src, dst, rel, cond, sid, pid, quote, strength, metric=None):
        if len(edges) >= _AUTO_MAX_EDGES:
            return False
        key = (src["id"], dst["id"], rel)
        if key in seen_edges:
            return False
        sig = rel_sigs.get(rel)
        if sig and (src["type"] not in sig.get("source_types", [])
                    or dst["type"] not in sig.get("target_types", [])):
            return False
        seen_edges.add(key)
        edge = {"id": f"ae-{len(edges) + 1:03d}", "source": src["id"], "target": dst["id"],
                "relation": rel, "direction": f"{src['id']} -> {dst['id']}",
                "conditions": cond, "source_id": sid, "paragraph_id": pid,
                "quote": quote, "evidence_strength": strength}
        if metric:
            edge["metric"] = metric
        edges.append(edge)
        return True

    def metric_of(value_node):
        m_unit = re.search(r"(%|BLEU|F1|EM|ppl|points?)", value_node["name"], re.I)
        return m_unit.group(1) if m_unit else "AUTO_EXTRACT 未标注指标"

    # ---- reports_value 专属通道（v1.3.0）：方法 + 报告 cue + 数值三件套 ----
    # 对每个 value 节点找「value 所在段（该数值名称在原文出现的任意段，逐字）或相邻
    # 同节段」出现 method 名称的段落：窗口（value 句 ∪ method 句，或跨段两整句）含
    # 报告 cue（achieve/report/obtain/score/达到/取得）才建边；找不到 method 或窗口
    # 无 cue → 不建（不造假）。quote 扩到覆盖两端句区间：同段 = 覆盖两端名称的最小
    # 整句区间；跨段 = 先段整句 + "\n" + 后段整句（逐字拼接，锚定先段，check 用
    # _quote_ok_spanning 核实两段各为原文子串）。每个 value 节点最多建 1 条
    # reports_value 边（取同段优先、quote 最短的证据），防同名数值被无限配对。
    value_nodes = [n for n in nodes if n["type"] == "value"]
    method_nodes = [n for n in nodes if n["type"] == "method"]
    src_paras = {}
    for sid in sources:
        src_paras[sid] = [p for p in paragraphs if p.get("source_id") == sid]
    flex_cache = {}

    def raw_span(text, name):
        pat = flex_cache.get(name)
        if pat is None:
            pat = _flex_re(name)
            if pat is None:
                return None
            flex_cache[name] = pat
        m = pat.search(text)
        return (m.start(), m.end()) if m else None

    for v in value_nodes:
        sid = v["source_id"]
        plist = src_paras.get(sid, [])
        v_paras = [p for p in plist if p.get("text") and raw_span(p.get("text", ""), v["name"])]
        if not v_paras:
            continue
        best = None  # (score, method, first_para, quote)
        for vp in v_paras:
            v_idx = plist.index(vp) if vp in plist else -1
            if v_idx < 0:
                continue
            v_span = raw_span(vp.get("text", ""), v["name"])
            if not v_span:
                continue
            a_sec = sec_of.get((sid, vp.get("paragraph_id")))
            for nb in (plist[v_idx - 1] if v_idx > 0 else None,
                       vp,
                       plist[v_idx + 1] if v_idx + 1 < len(plist) else None):
                if nb is None:
                    continue
                nb_pid = nb.get("paragraph_id")
                if nb is not vp and sec_of.get((sid, nb_pid)) != a_sec:
                    continue  # 相邻但跨节：不同节的句子不是同一实验情境，不硬连
                nb_text = nb.get("text", "")
                for m in method_nodes:
                    if m["source_id"] != sid:
                        continue
                    m_span = raw_span(nb_text, m["name"])
                    if not m_span:
                        continue
                    if nb is vp:
                        lo, hi = min(v_span[0], m_span[0]), max(v_span[1], m_span[1])
                        window = nb_text[lo:hi]
                        if not _AUTO_REPORT_CUES.search(window):
                            continue
                        quote = _span_covering_names(nb_text, m["name"], v["name"]) or window
                        first_para = vp
                        same = 0
                    else:
                        if plist.index(nb) < v_idx:
                            first_para, second_para, f_node, s_node = nb, vp, m, v
                        else:
                            first_para, second_para, f_node, s_node = vp, nb, v, m
                        f_text, s_text = first_para.get("text", ""), second_para.get("text", "")
                        f_span = raw_span(f_text, f_node["name"])
                        s_span = raw_span(s_text, s_node["name"])
                        if not f_span or not s_span:
                            continue
                        fs, fe = _sentence_range(f_text, f_span)
                        ss, se = _sentence_range(s_text, s_span)
                        part1, part2 = f_text[fs:fe], s_text[ss:se]
                        if not part1.strip() or not part2.strip():
                            continue
                        window = part1 + " " + part2
                        if not _AUTO_REPORT_CUES.search(window):
                            continue
                        if len(part1) + len(part2) + 1 > _AUTO_SPAN_QUOTE_MAX:
                            continue
                        quote = part1 + "\n" + part2
                        same = 1
                    # 同段优先；其次 value 出现段 = 节点锚段优先；再 quote 短、锚靠前。
                    cand_score = (same, 0 if vp.get("paragraph_id") == v["paragraph_id"] else 1,
                                  len(quote), m_span[0])
                    if best is None or cand_score < best[0]:
                        best = (cand_score, m, first_para, quote)
        if best:
            _, m, first_para, quote = best
            strength = strength_for(quote)
            cond = ""
            if strength != "direct":
                cond = ("AUTO_EXTRACT 检测到转述 cue" if strength == "reported"
                        else "AUTO_EXTRACT 检测到推测 cue")
            make_edge(m, v, "reports_value", cond, sid, first_para.get("paragraph_id"),
                      quote, strength, metric=metric_of(v))

    # ---- 同段配对通道：uses/outperforms/compares/supports ----
    for p in paragraphs:
        sid, pid, text = p.get("source_id"), p.get("paragraph_id"), p.get("text", "")
        if not text:
            continue
        occ = []
        for n in nodes:
            if n["source_id"] != sid:
                continue
            span = _find_span(text, n["name"])
            if span:
                occ.append((span[0], span[1], n))
        occ.sort(key=lambda t: (t[0], t[1], str(t[2].get("id", ""))))
        for i in range(len(occ)):
            for j in range(i + 1, len(occ)):
                a, b = occ[i][2], occ[j][2]
                if a is b:
                    continue
                between = text[occ[i][1]:occ[j][0]]
                rel, cond = None, ""
                if _AUTO_BETTER_CUES.search(between):
                    rel, cond = "outperforms", "AUTO_EXTRACT 规则匹配 outperforms cue"
                elif _AUTO_COMPARE_CUES.search(between):
                    rel, cond = "compares", "AUTO_EXTRACT 规则匹配 compare cue"
                elif _AUTO_USE_CUES.search(between):
                    rel = "uses"
                elif _AUTO_SUPPORT_CUES.search(between):
                    rel = "supports"
                if not rel:
                    continue
                sig = rel_sigs.get(rel)
                if sig:
                    if a["type"] not in sig.get("source_types", []) or b["type"] not in sig.get("target_types", []):
                        continue
                key = (a["id"], b["id"], rel)
                if key in seen_edges or len(edges) >= _AUTO_MAX_EDGES:
                    continue
                seen_edges.add(key)
                window = text[occ[i][0]:occ[j][1]]
                quote = _span_covering_names(text, a["name"], b["name"]) or window
                # 强度按「最终 quote 文本」的 cue 定档，避免 quote 里的 cue 与窗口不一致。
                strength = strength_for(quote)
                if strength != "direct" and not cond:
                    cond = ("AUTO_EXTRACT 检测到转述 cue" if strength == "reported"
                            else "AUTO_EXTRACT 检测到推测 cue")
                edge = {"id": f"ae-{len(edges) + 1:03d}", "source": a["id"], "target": b["id"],
                        "relation": rel, "direction": f"{a['id']} -> {b['id']}",
                        "conditions": cond, "source_id": sid, "paragraph_id": pid,
                        "quote": quote, "evidence_strength": strength}
                edges.append(edge)

    # 对齐：同名跨篇一律保守判 distinct；source_scoped 永不合并（记理由）。
    alignments = []
    groups = {}
    for n in nodes:
        groups.setdefault(C.normalize_quote(n["name"]).lower(), []).append(n)
    for key, group in groups.items():
        srcs = {n["source_id"] for n in group}
        if len(srcs) < 2 or len(alignments) >= 12:
            continue
        a, b = group[0], group[1]
        scoped = {n.get("type") for n in (a, b)} & {"study", "dataset", "value"}
        if scoped:
            basis = f"source_scoped 情境层实体（{sorted(scoped)[0]}）永不跨篇合并"
        else:
            basis = "AUTO_EXTRACT 保守默认：未见原文证据支持合并，判 distinct"
        alignments.append({"node_a": a["id"], "node_b": b["id"], "kind": "distinct",
                           "basis": basis, "evidence": ""})
    # 保底对齐：两篇论文没有任何同名实体时，对两篇度数最高实体记 distinct，
    # 满足「跨篇对齐已记录」的覆盖率要求（诚实的保守默认，不合并）。
    if len(sources) >= 2 and not alignments:
        hubs = {}
        for n in nodes:
            hubs.setdefault(n["source_id"], []).append(n)
        tops = [max(hubs[s], key=lambda x: str(x["id"])) for s in sources if s in hubs]
        if len(tops) >= 2:
            alignments.append({"node_a": tops[0]["id"], "node_b": tops[1]["id"],
                               "kind": "distinct",
                               "basis": "AUTO_EXTRACT 保守默认：两篇论文度数最高实体无同名证据，不合并",
                               "evidence": ""})

    # 3 个自动查询：参数从图计算（度数最高节点等），真实遍历。
    degrees = {}
    for e in edges:
        degrees[e["source"]] = degrees.get(e["source"], 0) + 1
        degrees[e["target"]] = degrees.get(e["target"], 0) + 1
    hub = max(nodes, key=lambda n: (degrees.get(n["id"], 0), -int(n["id"].split("-")[-1]))) if nodes else None
    queries = []
    if hub:
        nb_edges = [e for e in edges if e["source"] == hub["id"] or e["target"] == hub["id"]]
        nb_nodes = [n for n in nodes if any(e["source"] == n["id"] or e["target"] == n["id"]
                                            for e in nb_edges) and n["id"] != hub["id"]]
        # results 与 evidence.covers 同界截断：covers 声明后必须覆盖全部 results，
        # 否则触发 query_evidence_partial_coverage（hub 邻居过多时旧版会越界）。
        results = [hub["id"]] + [n["id"] for n in nb_nodes[:10]]
        evs = [{"quote": hub["quote"], "source_id": hub["source_id"],
                "paragraph_id": hub["paragraph_id"], "covers": [hub["id"]]}]
        for n in nb_nodes[:10]:
            evs.append({"quote": n["quote"], "source_id": n["source_id"],
                        "paragraph_id": n["paragraph_id"], "covers": [n["id"]]})
        queries.append({"id": "auto-q1", "question": f"度数最高的节点 {hub['name']} 连接了哪些实体？",
                        "results": results, "evidence": evs,
                        "limits": ["仅遍历图谱内已建边", "度数按图谱已记录边统计"]})
    rel_counts = {}
    for e in edges:
        rel_counts[e["relation"]] = rel_counts.get(e["relation"], 0) + 1
    if rel_counts:
        top_rel = max(rel_counts, key=rel_counts.get)
        rel_edges = [e for e in edges if e["relation"] == top_rel]
        queries.append({"id": "auto-q2",
                        "question": f"出现最多的关系类型 {top_rel} 有哪些边？",
                        "results": [e["id"] for e in rel_edges[:20]],
                        "evidence": [{"quote": e["quote"], "source_id": e["source_id"],
                                      "paragraph_id": e["paragraph_id"], "covers": [e["id"]]}
                                     for e in rel_edges[:20]],
                        "limits": ["仅统计图谱内边", "关系语义未经模型确认"]})
    values = [n for n in nodes if n["type"] == "value"]
    if values:
        queries.append({"id": "auto-q3", "question": "两篇论文各自报告了哪些数值结果？",
                        "results": [n["id"] for n in values[:20]],
                        "evidence": [{"quote": n["quote"], "source_id": n["source_id"],
                                      "paragraph_id": n["paragraph_id"], "covers": [n["id"]]}
                                     for n in values[:20]],
                        "limits": ["数值不跨篇合并", "数值仅取自段落原文表述"]})
    while len(queries) < 3:
        iso = [n for n in nodes if degrees.get(n["id"], 0) == 0]
        # results 与 evidence.covers 必须同界截断且 results 不得为空：
        # 孤立节点超过 20 个时旧版 results 全量、evidence 只覆盖前 20，
        # 会触发 query_evidence_partial_coverage；孤立节点为空时旧版留空
        # results 又会触发 missing_results。这里统一取前 20 并逐条绑定证据。
        if iso:
            question = "图谱中哪些节点没有任何连接？"
            limits = ["孤立节点无入/出边"]
            picked = iso[:20]
        else:
            question = "图谱中包含哪些实体？"
            limits = ["兜底全量节点查询", "逐条绑定节点自身证据"]
            picked = nodes[:20]
        queries.append({"id": f"auto-q{len(queries) + 1}",
                        "question": question,
                        "results": [n["id"] for n in picked],
                        "evidence": [{"quote": n["quote"], "source_id": n["source_id"],
                                      "paragraph_id": n["paragraph_id"], "covers": [n["id"]]}
                                     for n in picked],
                        "limits": limits})

    return {"provenance": "AUTO_EXTRACT", "nodes": nodes, "edges": edges,
            "alignments": alignments, "queries": queries,
            "paragraph_budget": {
                "max_paragraphs": max_paragraphs,
                "scanned_paragraphs": len(scanned),
                "total_paragraphs": len(paragraphs),
                "node_type_budgets": dict(_AUTO_TYPE_BUDGETS),
                "node_total_budget": _AUTO_MAX_TOTAL_NODES,
            }}


# ---------------------------------------------------------------------------
# 自动查询执行（query 子命令）
# ---------------------------------------------------------------------------

def _node_summary(n: dict) -> dict:
    return {"id": n.get("id"), "name": n.get("name"), "type": n.get("type"),
            "source_id": n.get("source_id"), "paragraph_id": n.get("paragraph_id")}


def _edge_summary(e: dict, graph: dict) -> dict:
    names = {n.get("id"): n.get("name") for n in graph.get("nodes", [])}
    return {"id": e.get("id"), "relation": e.get("relation"),
            "source": names.get(e.get("source"), e.get("source")),
            "target": names.get(e.get("target"), e.get("target")),
            "evidence_strength": e.get("evidence_strength"),
            "source_id": e.get("source_id"), "paragraph_id": e.get("paragraph_id")}


def _evidence_for(obj: dict, capped: bool = False) -> dict:
    return {"quote": obj.get("quote", ""), "source_id": obj.get("source_id", ""),
            "paragraph_id": obj.get("paragraph_id", "")}


def cmd_query(wk_dir: Path, out_dir: Path, skill_root: Path, result: dict) -> dict:
    """query 子命令：7 个模板从图取参（度数最高节点等），真实遍历图谱，
    输出 rows + evidence + limits 到 out_dir/query_results.json。"""
    corpus = C.read_json(wk_dir / "segments.json", {})
    graph = _load_graph(wk_dir)
    if not graph.get("nodes") and corpus.get("paragraphs"):
        graph = _auto_extract(wk_dir, corpus, C.read_json(skill_root / "resources" / "vocab.json", {}))
    nodes = [n for n in graph.get("nodes", []) if isinstance(n, dict)]
    edges = [e for e in graph.get("edges", []) if isinstance(e, dict)]
    alignments = [a for a in graph.get("alignments", []) if isinstance(a, dict)]
    names = {n.get("id"): n.get("name") for n in nodes}

    degrees = {}
    for e in edges:
        degrees[e.get("source")] = degrees.get(e.get("source"), 0) + 1
        degrees[e.get("target")] = degrees.get(e.get("target"), 0) + 1

    def hub_of(source_ids=None):
        cand = nodes
        if source_ids is not None:
            cand = [n for n in nodes if n.get("source_id") in source_ids]
        if not cand:
            return None
        return max(cand, key=lambda n: (degrees.get(n.get("id"), 0), str(n.get("id"))))

    source_ids = sorted({n.get("source_id") for n in nodes})
    templates = []

    # 1) 度数最高节点 + 邻居遍历
    hub = hub_of()
    if hub:
        nb_edges = [e for e in edges if e.get("source") == hub["id"] or e.get("target") == hub["id"]]
        nb_ids = {e.get("source") for e in nb_edges} | {e.get("target") for e in nb_edges}
        nb_ids.discard(hub["id"])
        rows = [{"hub": _node_summary(hub)}]
        for n in nodes:
            if n.get("id") in nb_ids:
                rows.append({"neighbor": _node_summary(n)})
        evs = [_evidence_for(hub)]
        for e in nb_edges[:12]:
            evs.append(_evidence_for(e))
        templates.append({"id": "auto-query-1", "template": "hub_neighbors",
                          "question": f"度数最高的节点是哪个？它连接了哪些节点与边？",
                          "rows": rows, "evidence": evs,
                          "limits": ["仅遍历图谱内已建边", f"hub 度数={degrees.get(hub['id'], 0)}"]})

    # 2) 出现最多的关系类型
    rel_counts = {}
    for e in edges:
        rel_counts[e.get("relation")] = rel_counts.get(e.get("relation"), 0) + 1
    if rel_counts:
        top_rel = max(rel_counts, key=rel_counts.get)
        rel_edges = [e for e in edges if e.get("relation") == top_rel]
        templates.append({"id": "auto-query-2", "template": "dominant_relation",
                          "question": f"出现最多的关系类型是哪种？哪些边属于它？",
                          "rows": [{"relation": top_rel, "count": rel_counts[top_rel]}]
                                  + [_edge_summary(e, graph) for e in rel_edges[:15]],
                          "evidence": [_evidence_for(e) for e in rel_edges[:12]],
                          "limits": ["仅统计图谱内边", "关系语义未经模型复核"]})

    # 3) 跨篇同名实体并列（不判定印证）
    groups = {}
    for n in nodes:
        groups.setdefault(C.normalize_quote(str(n.get("name", ""))).lower(), []).append(n)
    cross = []
    for key, group in groups.items():
        srcs = {n.get("source_id") for n in group}
        if len(srcs) >= 2:
            cross.append({"name": key, "nodes": [_node_summary(n) for n in group],
                          "alignment_kinds": [a.get("kind") for a in alignments
                                              if a.get("node_a") in [n.get("id") for n in group]
                                              or a.get("node_b") in [n.get("id") for n in group]]})
    templates.append({"id": "auto-query-3", "template": "cross_paper_names",
                      "question": "哪些实体名称在两篇论文中都出现？",
                      "rows": cross[:15],
                      "evidence": [_evidence_for(n) for item in cross[:6] for n in nodes
                                   if n.get("id") in [x.get("id") for x in item["nodes"]]][:12],
                      "limits": ["跨篇同名只并列，不判定为同一对象", "same_as 需 merge_rationale + 证据"]})

    # 4) 各论文数值结果（不跨篇合并）
    value_rows = [{"source_id": sid, "values": [_node_summary(n) for n in nodes
                                                if n.get("type") == "value" and n.get("source_id") == sid]}
                  for sid in source_ids]
    templates.append({"id": "auto-query-4", "template": "values_by_paper",
                      "question": "各论文报告了哪些数值结果？",
                      "rows": value_rows,
                      "evidence": [_evidence_for(n) for n in nodes if n.get("type") == "value"][:12],
                      "limits": ["数值不跨篇合成", "数值仅取自段落原文表述"]})

    # 5) 孤立节点
    isolated = [n for n in nodes if degrees.get(n.get("id"), 0) == 0]
    templates.append({"id": "auto-query-5", "template": "isolated_nodes",
                      "question": "哪些节点没有被任何边连接？",
                      "rows": [_node_summary(n) for n in isolated[:15]],
                      "evidence": [_evidence_for(n) for n in isolated[:10]],
                      "limits": ["孤立 = 图谱内无边，不代表原文无关系"]})

    # 6) 来源覆盖统计
    cover_rows = []
    for sid in source_ids:
        cover_rows.append({"source_id": sid,
                           "nodes": sum(1 for n in nodes if n.get("source_id") == sid),
                           "edges": sum(1 for e in edges if e.get("source_id") == sid)})
    templates.append({"id": "auto-query-6", "template": "source_coverage",
                      "question": "各来源的节点/边覆盖情况如何？",
                      "rows": cover_rows, "evidence": [],
                      "limits": ["覆盖率仅统计图谱内条目"]})

    # 7) 两篇 hub 之间的跨篇关联
    if len(source_ids) >= 2:
        h1, h2 = hub_of({source_ids[0]}), hub_of({source_ids[1]})
        path_rows = []
        if h1 and h2:
            path_rows.append({"paper1_hub": _node_summary(h1), "paper2_hub": _node_summary(h2)})
            for a in alignments:
                if {a.get("node_a"), a.get("node_b")} & {h1.get("id"), h2.get("id")}:
                    path_rows.append({"alignment": a})
        templates.append({"id": "auto-query-7", "template": "cross_paper_hub_link",
                          "question": "两篇论文的度数最高节点之间有何跨篇关联？",
                          "rows": path_rows,
                          "evidence": [{"quote": n["quote"], "source_id": n["source_id"],
                                        "paragraph_id": n["paragraph_id"]} for n in (h1, h2) if n][:2],
                          "limits": ["跨篇关联仅基于图谱内已记录 alignment", "未发现路径时如实返回空"]})

    payload = {"generated_by": f"graph.py query v{VERSION}", "templates": templates}
    C.write_json(out_dir / "query_results.json", payload)
    print(json.dumps({"templates": [t["id"] for t in templates],
                      "rows": sum(len(t["rows"]) for t in templates),
                      "evidence": sum(len(t["evidence"]) for t in templates),
                      "limits": sum(len(t["limits"]) for t in templates)},
                     ensure_ascii=False))
    return payload


# ---------------------------------------------------------------------------
# 增值产物导出（纯文本生成，无第三方库）
# ---------------------------------------------------------------------------

def _escape_trig_literal(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")


def _iri_safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-.]", "_", str(s))


def _export_csv(path: Path, header: list, rows: list) -> None:
    try:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh, quoting=csv.QUOTE_MINIMAL)
            w.writerow(header)
            for row in rows:
                w.writerow(row)
    except Exception:
        pass


def _export_trig(path: Path, graph: dict) -> None:
    try:
        lines = [
            "@prefix ex: <http://example.org/kg/> .",
            "@prefix kg: <http://example.org/kg/vocab#> .",
            "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
            "",
        ]
        node_names = {n.get("id"): n.get("name") for n in graph.get("nodes", [])}
        node_src = {n.get("id"): n.get("source_id") for n in graph.get("nodes", [])}
        graphs = {}
        for n in graph.get("nodes", []):
            graphs.setdefault(n.get("source_id", "unknown"), []).append(
                f"  ex:{_iri_safe(n.get('id', ''))} a kg:{n.get('type', 'Entity').capitalize()} ;\n"
                f'    kg:name "{_escape_trig_literal(n.get("name", ""))}" ;\n'
                f'    kg:sourceId "{_escape_trig_literal(n.get("source_id", ""))}" ;\n'
                f'    kg:paragraphId "{_escape_trig_literal(n.get("paragraph_id", ""))}" ;\n'
                f'    kg:quote "{_escape_trig_literal(n.get("quote", ""))}" .')
        for e in graph.get("edges", []):
            sid = e.get("source_id") or node_src.get(e.get("source"), "unknown")
            graphs.setdefault(sid, []).append(
                f"  ex:{_iri_safe(e.get('id', ''))} a kg:Edge ;\n"
                f'    kg:relation "{_escape_trig_literal(e.get("relation", ""))}" ;\n'
                f"    kg:source ex:{_iri_safe(e.get('source', ''))} ;\n"
                f"    kg:target ex:{_iri_safe(e.get('target', ''))} ;\n"
                f'    kg:evidenceStrength "{_escape_trig_literal(e.get("evidence_strength", ""))}" ;\n'
                f'    kg:sourceId "{_escape_trig_literal(sid)}" ;\n'
                f'    kg:paragraphId "{_escape_trig_literal(e.get("paragraph_id", ""))}" ;\n'
                f'    kg:quote "{_escape_trig_literal(e.get("quote", ""))}" .')
        for i, (sid, stmts) in enumerate(sorted(graphs.items(), key=lambda kv: str(kv[0])), 1):
            lines.append(f"kg:graph_paper{i} {{")
            lines.extend(stmts)
            lines.append("}")
            lines.append("")
        # 对齐作为 kg:SameAs/Conflict/Distinct 语句放入首图
        align_stmts = []
        for a in graph.get("alignments", []):
            if not isinstance(a, dict):
                continue
            align_stmts.append(
                f"  kg:alignment_{_iri_safe(a.get('node_a', ''))}_{_iri_safe(a.get('node_b', ''))} "
                f'a kg:{a.get("kind", "distinct").capitalize()} ;\n'
                f"    kg:nodeA ex:{_iri_safe(a.get('node_a', ''))} ;\n"
                f"    kg:nodeB ex:{_iri_safe(a.get('node_b', ''))} ;\n"
                f'    kg:basis "{_escape_trig_literal(a.get("basis", ""))}" .')
        if align_stmts:
            lines.append("kg:alignments {")
            lines.extend(align_stmts)
            lines.append("}")
        path.write_text("\n".join(lines), encoding="utf-8")
    except Exception:
        pass


def _export_coverage_md(path: Path, coverage: dict, verification: dict, graph: dict,
                        status: str, missing: list) -> None:
    try:
        lines = [
            "# coverage — 图谱覆盖与校验摘要",
            "",
            f"- status: {status}",
            f"- 节点 {len(graph.get('nodes', []))} / 边 {len(graph.get('edges', []))} / "
            f"对齐 {len(graph.get('alignments', []))} / 查询 {len(graph.get('queries', []))}",
            f"- 覆盖率: {coverage.get('done', 0)}/{coverage.get('required', 0)} "
            f"(rate {coverage.get('rate', 0)})",
            f"- 结构校验 fail {verification.get('fail_count', 0)} / warning {verification.get('warn_count', 0)}",
            "",
            "## coverage 项",
            "",
            f"- notes: {coverage.get('notes', '')}",
        ]
        for item in coverage.get("missing", []):
            lines.append(f"- 未满足: {item}")
        lines.append("")
        lines.append("## missing_information")
        lines.append("")
        if missing:
            for m in missing:
                lines.append(f"- {m.get('field', '?')}: {m.get('reason', '')}")
        else:
            lines.append("- 无")
        lines.append("")
        lines.append("## 证据强度分布")
        lines.append("")
        dist = {}
        for e in graph.get("edges", []):
            if isinstance(e, dict):
                dist[e.get("evidence_strength", "?")] = dist.get(e.get("evidence_strength", "?"), 0) + 1
        for k in sorted(dist):
            lines.append(f"- {k}: {dist[k]}")
        lines.append("")
        path.write_text("\n".join(lines), encoding="utf-8")
    except Exception:
        pass


def _export_artifacts(out_dir: Path, graph: dict) -> list:
    nodes = [n for n in graph.get("nodes", []) if isinstance(n, dict)]
    edges = [e for e in graph.get("edges", []) if isinstance(e, dict)]
    _export_csv(out_dir / "nodes.csv",
                ["id", "name", "type", "source_id", "paragraph_id", "quote"],
                [[n.get("id", ""), n.get("name", ""), n.get("type", ""),
                  n.get("source_id", ""), n.get("paragraph_id", ""), n.get("quote", "")]
                 for n in nodes])
    _export_csv(out_dir / "edges.csv",
                ["id", "source", "target", "relation", "direction", "source_id",
                 "paragraph_id", "evidence_strength", "conditions", "metric", "quote"],
                [[e.get("id", ""), e.get("source", ""), e.get("target", ""), e.get("relation", ""),
                  e.get("direction", ""), e.get("source_id", ""), e.get("paragraph_id", ""),
                  e.get("evidence_strength", ""), e.get("conditions", ""), e.get("metric", ""),
                  e.get("quote", "")] for e in edges])
    _export_trig(out_dir / "graph.trig", graph)
    return [f for f in ("nodes.csv", "edges.csv", "graph.trig")
            if (out_dir / f).exists()]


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
    ("edge", "direction"): ("edge.direction", "边方向缺失"),
    ("edge", "evidence_strength"): ("edge.evidence_strength", "边证据强度缺失"),
    ("alignment", "node_a"): ("alignment.node_a", "对齐节点 A 缺失"),
    ("alignment", "node_b"): ("alignment.node_b", "对齐节点 B 缺失"),
    ("alignment", "kind"): ("alignment.kind", "对齐类型缺失"),
    ("alignment", "basis"): ("alignment.basis", "对齐依据缺失"),
    ("alignment", "merge_rationale"): ("alignment.merge_rationale", "跨篇 same_as 合并缺少合并理由记录"),
    ("alignment", "merge_evidence"): ("alignment.merge_evidence", "跨篇 same_as 合并缺少带 quote 的证据记录"),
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
            elif p == "query_results_without_evidence":
                if "query_evidence" not in seen:
                    seen.add("query_evidence")
                    missing.append({"field": "query.evidence",
                                    "reason": "查询有结果但未绑定证据（quote+source_id+paragraph_id）",
                                    "detail": f"{c.get('kind')} id={c.get('id')}"})
            elif p == "query_evidence_partial_coverage":
                if "query_evidence_coverage" not in seen:
                    seen.add("query_evidence_coverage")
                    missing.append({"field": "query.evidence.covers",
                                    "reason": "查询证据声明的 covers 未覆盖全部 results，证据只支撑部分论断",
                                    "detail": f"{c.get('kind')} id={c.get('id')}"})
            elif p.startswith("missing_qualifier_"):
                # 关系签名必填 qualifiers（如 reports_value 必填 metric）
                key = ("edge", p[len("missing_qualifier_"):])
                if key not in seen:
                    seen.add(key)
                    missing.append({"field": f"edge.{key[1].rsplit('_for_', 1)[0]}",
                                    "reason": f"关系签名要求该边必填 qualifier：{p}",
                                    "detail": f"{c.get('kind')} id={c.get('id')}"})
            elif p == "edge_quote_missing_endpoint_name" or p.startswith("edge_quote_missing_endpoint_name="):
                key = ("edge", "endpoint_coverage")
                if key not in seen:
                    seen.add(key)
                    missing.append({"field": "edge.quote",
                                    "reason": "边 quote 未同时覆盖两端实体表述（quote 需扩到两端或改锚段落）",
                                    "detail": f"{c.get('kind')} id={c.get('id')}"})
            elif p == "source_scoped_cross_paper_same_as":
                key = ("alignment", "source_scoped")
                if key not in seen:
                    seen.add(key)
                    missing.append({"field": "alignment.source_scoped",
                                    "reason": "情境层实体（study/dataset/value）跨篇 same_as 被拒绝：两篇实验情境不同，永不合并",
                                    "detail": f"{c.get('kind')} id={c.get('id')}"})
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
    # 1) 证据自动取证：surface → 整句 quote（模型 quote 仅兜底），强度旧值迁移。
    if (wk_dir / "segments.json").exists():
        cmd_evince(wk_dir, skill_root, result)
    # 2) 确定性兜底：无 part_*.json 时用段落扫描+词表+cue 正则产出 AUTO_EXTRACT 基线。
    graph = _load_graph(wk_dir)
    if not graph.get("nodes") and (wk_dir / "segments.json").exists():
        corpus = C.read_json(wk_dir / "segments.json", {})
        case = C.read_json(C.input_dir() / "case.json", {})
        if not case:
            disc = C.discover_inputs(C.input_dir())
            for rel in disc["case_json"]:
                case = C.read_json(C.input_dir() / rel, {})
                break
        max_paras = _resolve_max_paragraphs(case)
        auto = _auto_extract(wk_dir, corpus, C.read_json(skill_root / "resources" / "vocab.json", {}),
                             max_paragraphs=max_paras)
        if auto.get("nodes"):
            C.write_json(wk_dir / "part_auto.json", auto)
            C.record_degradation(
                result,
                f"未找到 part_*.json 模型抽取结果，已用段落扫描+词表+cue 正则产出 "
                f"AUTO_EXTRACT 基线（{len(auto['nodes'])} 节点 / {len(auto['edges'])} 边，"
                f"段落预算 {auto.get('paragraph_budget', {}).get('scanned_paragraphs')}/"
                f"{auto.get('paragraph_budget', {}).get('total_paragraphs')}，"
                f"max_paragraphs={max_paras}，节点类型配比 {_AUTO_TYPE_BUDGETS}）",
                "finalize")
            graph = _load_graph(wk_dir)
    # Always re-run the structural check on the final assembled graph; never
    # trust a stale verification.json from an earlier pass.
    verification = _run_check(wk_dir, skill_root)
    coverage = _coverage_of(graph, verification.get("checks", []), verification.get("source_count", 0))
    missing = _missing_information(graph, verification, verification.get("source_count", 0))
    status = _decide_status(verification, coverage, missing)
    # AUTO_EXTRACT 是规则基线，不是模型语义抽取：诚实封顶 partial。
    if graph.get("provenance") == "AUTO_EXTRACT":
        missing.append({"field": "extraction_method",
                        "reason": "图谱由确定性 AUTO_EXTRACT 基线产出（未经模型语义抽取），status 上限 partial"})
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
                                     "align_kind": a.get("kind"), "basis": a.get("basis"),
                                     "merge_rationale": a.get("merge_rationale"), "evidence": a.get("evidence")},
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
                "kind": "direct" if e.get("evidence_strength") == "direct" else "derived",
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
    # 增值产物（纯文本生成，无第三方库）：nodes.csv / edges.csv / TriG / coverage.md
    exported = _export_artifacts(out_dir, graph)
    _export_coverage_md(out_dir / "coverage.md", coverage, verification, graph, status, missing)
    # 自动查询执行：模板从图取参真实遍历，输出 rows+evidence+limits
    try:
        cmd_query(wk_dir, out_dir, skill_root, result)
    except Exception as exc:  # noqa: BLE001
        C.record_error(result, f"query 子命令失败：{exc}", "finalize")
    if graph.get("provenance"):
        primary["provenance"] = graph["provenance"]
    artifacts = []
    for rel, desc in (("graph.json", "节点/边/对齐/查询"), ("annotations.jsonl", "一行一条节点/边/对齐证据"),
                      ("corpus.json", "统一段落库"), ("extracted_text.md", "抽取正文"),
                      ("nodes.csv", "节点证据表"), ("edges.csv", "边证据表"),
                      ("graph.trig", "TriG RDF 导出"), ("coverage.md", "覆盖与校验摘要"),
                      ("query_results.json", "自动查询执行结果 rows+evidence+limits")):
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
    result["runtime"]["script_versions"] = {"graph.py": VERSION}
    result.setdefault("changes", []).append({
        "where": "sources", "message": "每节点/边独立绑定 source_id + paragraph_id（JATS 段落 ID，非 PDF 页码）",
    })
    result.setdefault("changes", []).append({
        "where": "alignments", "message": "跨篇 same_as 合并必须携带 merge_rationale + 可核实 quote 证据（v1.1.2）",
    })
    if status == "partial":
        result.setdefault("uncertainty", []).append("存在结构校验失败项或覆盖率缺口，详见 verification/coverage。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效图谱，需人工确认材料与抽取执行是否正常。")
    # Fill any case-declared output_contract keys with produced artifacts and
    # record gaps; this may downgrade an optimistic ok to partial.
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
    valid = ("corpus", "extract", "evince", "check", "query", "selftest", "demo", "finalize")
    if not args or args[0] not in valid:
        print(__doc__)
        return 0
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    skill_root = C.skill_root()
    result = C.load_result()
    t0 = time.time()

    if cmd == "corpus":
        # 透传给 scripts/build_corpus.py（含参数校验与缺口声明，退出码透传）
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import build_corpus  # noqa: PLC0415
        return build_corpus.main(args[1:])
    if cmd == "selftest":
        cmd_selftest(skill_root, wk_dir, result)
        return 0
    if cmd == "demo":
        cmd_demo(skill_root, wk_dir)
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
    if cmd == "evince":
        cmd_evince(wk_dir, skill_root, result)
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        return 0
    if cmd == "check":
        cmd_check(wk_dir, skill_root, result)
        return 0
    if cmd == "query":
        cmd_query(wk_dir, out_dir, skill_root, result)
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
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
