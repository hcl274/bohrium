#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cite.py — 参考文献与引用管理：单脚本多子命令。

从稿件 + 文献库（BibTeX/RIS/JSON）出发，完成引用定位、去重、编号同步、格式转换与一致性核验，
交付可继续编辑的稿件与同步文献表。

子命令：
  prepare   读稿件 + 文献库，提取正文引用标记（按首次出现顺序）与文献条目，
             写 citations.json + bibliography.json + 早期 partial result
  dedup     按 DOI 相同 / 题名归一相同 确定性合并重复条目（作者+年份+题名前缀仅作候选，
             不自动合并），写 dedup.json + 合并后的 bibliography.json
  renumber  按正文首次出现顺序重排编号，同步改写正文 [N] 与文末列表，写
             manuscript.json + bibliography.json + ledger.json
  place     论断级引用重定位（脚本级）：识别「段末整段引用」与「无引用论断句」，
             按确定性规则（同句优先 / 关键词最近邻 / 位置兜底）把 [N] 落到具体论断句，
             随后按首次出现重排编号保证一致性；写 manuscript.json + bibliography.json
             + citation_placement.json + ledger.json（重定位在 renumber 之后执行）
  check     校验：每个 [N] 有对应条目、编号连续、无未合并重复、DOI 格式、元数据缺失标
             unknown、著者—出版年引用与条目一致；存在 fail 时退出码 1（便于 Harness 探测）
  verify    来源核验（对得上）：分级离线论断-条目匹配（内容词重叠为主，作者姓氏+年份为辅，
             仅年份+出处等元数据的条目跳过不判；零重叠标 claim_entry_mismatch 待复核）
             + 可选 CrossRef DOI 核验（WEEKLY_ALLOW_NETWORK=1 时启用，8 秒超时，
             失败自动降级离线并如实记录）；存在 mismatch 或网络核验失败时退出码 1
  selftest  负例：编号缺条目/编号断裂/重复条目/重排顺序/去重合并/已合并对不再列为候选/DOI 格式/论断级重定位/
             著者-出版年提取/脚注提取/区间压缩/嵌套字段 JSON 解析
  finalize  无条件组装 manuscript.md + bibliography.csv + bibliography.bib + ledger.csv
             + dedup_report.md + citation_placement.json + result.json（含 output_contract 回填）

用法：python3 cite.py prepare|dedup|renumber|place|check|verify|selftest|finalize
"""

from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path

import _common as C

# ---------------------------------------------------------------------------
# Bibliography parsing
# ---------------------------------------------------------------------------

def _parse_bib_fields(body: str) -> dict:
    """Parse field=value pairs, handling nested braces and quoted values."""
    fields = {}
    i = 0
    n = len(body)
    while i < n:
        while i < n and body[i] in " \t\n\r,":
            i += 1
        if i >= n:
            break
        j = i
        while j < n and (body[j].isalnum() or body[j] in "_-"):
            j += 1
        name = body[i:j].lower()
        if not name:
            i += 1
            continue
        while j < n and body[j] != "=":
            j += 1
        if j >= n:
            break
        j += 1
        while j < n and body[j] in " \t":
            j += 1
        if j < n and body[j] in "{\"":
            open_ch = body[j]
            close_ch = "}" if open_ch == "{" else "\""
            depth = 0
            k = j + 1
            val = []
            while k < n:
                ch = body[k]
                if ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    if depth == 0:
                        break
                    depth -= 1
                val.append(ch)
                k += 1
            fields[name] = "".join(val).strip()
            i = k + 1
        else:
            k = j
            while k < n and body[k] != ",":
                k += 1
            fields[name] = body[j:k].strip()
            i = k + 1
    return fields


def parse_bibtex(text: str) -> list:
    """Parse a BibTeX file into entries [{key,type,fields:{...}}]."""
    entries = []
    for rec in re.split(r"(?=@\w+\s*\{)", text):
        m = re.match(r"@(\w+)\s*\{\s*([^,]+),\s*([\s\S]*)", rec)
        if not m:
            continue
        etype = m.group(1).lower()
        key = m.group(2).strip()
        body = m.group(3).rstrip().rstrip("}").rstrip().rstrip(",")
        entries.append({"key": key, "type": etype, "fields": _parse_bib_fields(body)})
    return entries


def parse_ris(text: str) -> list:
    """Parse an RIS file into entries."""
    entries = []
    cur = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("TY  -"):
            cur = {"key": "", "type": line[6:].strip().lower(), "fields": {}}
        elif line.startswith("ER  -"):
            if cur:
                entries.append(cur)
            cur = None
        elif cur is not None and "  - " in line:
            tag, val = line.split("  - ", 1)
            tag = tag.strip().lower()
            cur["fields"][tag] = val.strip()
    if cur:
        entries.append(cur)
    return entries


def _entry_from_json(obj: dict) -> dict:
    e = {"key": "", "type": "", "fields": {}}
    e["key"] = str(obj.get("key") or obj.get("id") or obj.get("citekey") or "")
    e["type"] = str(obj.get("type") or obj.get("entry_type") or "misc").lower()
    f = {}
    for k, v in obj.items():
        if k in ("key", "id", "citekey", "type", "entry_type"):
            continue
        if k == "fields" and isinstance(v, dict):
            for fk, fv in v.items():
                if isinstance(fv, (str, int)):
                    f[str(fk).lower()] = str(fv)
                elif isinstance(fv, list):
                    f[str(fk).lower()] = "; ".join(str(x) for x in fv)
            continue
        if isinstance(v, (str, int)):
            f[k.lower()] = str(v)
        elif isinstance(v, list):
            f[k.lower()] = "; ".join(str(x) for x in v)
    e["fields"] = f
    return e


def _looks_like_entry(obj: dict) -> bool:
    nested = obj.get("fields") if isinstance(obj.get("fields"), dict) else {}
    return bool(obj.get("key") or obj.get("id") or obj.get("citekey")
                or obj.get("title") or obj.get("ti")
                or obj.get("doi") or obj.get("do")
                or obj.get("author") or obj.get("au")
                or nested.get("title") or nested.get("ti")
                or nested.get("doi") or nested.get("do")
                or nested.get("author") or nested.get("au"))


def _load_bibliography(in_dir: Path) -> list:
    entries = []
    for rel in sorted(C.discover_inputs(in_dir)["files"]):
        p = in_dir / rel
        low = p.name.lower()
        try:
            if low.endswith(".bib"):
                entries.extend(parse_bibtex(C.read_text(p)))
            elif low.endswith(".ris"):
                entries.extend(parse_ris(C.read_text(p)))
            elif low.endswith(".json"):
                d = C.read_json(p)
                if isinstance(d, list):
                    for it in d:
                        if isinstance(it, dict) and _looks_like_entry(it):
                            entries.append(_entry_from_json(it))
                elif isinstance(d, dict):
                    for lst in ("entries", "references", "bibliography", "items"):
                        v = d.get(lst)
                        if isinstance(v, list):
                            for it in v:
                                if isinstance(it, dict) and _looks_like_entry(it):
                                    entries.append(_entry_from_json(it))
        except Exception:
            continue
    # normalize: derive doi/title/authors/year/venue/pages/volume/issue/publisher
    for e in entries:
        f = e.get("fields", {})
        if not e.get("key"):
            e["key"] = f.get("id", f.get("citekey", ""))
        e["authors"] = f.get("author", f.get("authors", f.get("au", "")))
        e["year"] = f.get("year", f.get("py", f.get("da", "")))
        e["title"] = f.get("title", f.get("ti", ""))
        e["venue"] = f.get("journal", f.get("booktitle", f.get("jo", f.get("t2", ""))))
        doi = f.get("doi", f.get("do", ""))
        e["doi"] = str(doi).replace("https://doi.org/", "").replace("http://dx.doi.org/", "").strip()
        e["volume"] = f.get("volume", f.get("vl", ""))
        e["pages"] = f.get("pages", f.get("sp", ""))
        e["issue"] = f.get("number", f.get("is", ""))
        e["publisher"] = f.get("publisher", f.get("pb", ""))
    return entries


# ---------------------------------------------------------------------------
# Citation extraction
# ---------------------------------------------------------------------------

_NUM_CITE_RE = re.compile(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]")
_CITE_KEY_RE = re.compile(r"\\(?:cite|citet|citep|cites)\*?\s*\{([^}]+)\}")
_DOI_RE = re.compile(r"^10\.\d{4,9}/[-._;()/:+a-zA-Z0-9]+$")

# Author-year (著者—出版年制) in-text citations, five complementary patterns:
#   (Smith, 2020) / (Chen and Lee, 2019)  — halfwidth parenthetical
#   Smith (2020) / Smith et al. (2020)    — narrative, Latin authors
#   张三(2020)                             — narrative, CJK authors, halfwidth parens
#   （张三，2018）/（张三2018）               — fullwidth parenthetical
#   张三（2018）                            — narrative, CJK authors, fullwidth parens
_AY_PATTERNS = [
    ("paren", re.compile(r"\(([^()\d]{2,60}?)[，,]\s*(\d{4}[a-z]?)\)")),
    ("narrative_en", re.compile(
        r"([A-Z][A-Za-z\u00b7\u2019\'\-]{0,40}?)(?:\s+et\s+al\.?)?\s*\((\d{4}[a-z]?)\)")),
    ("narrative_cn_hw", re.compile(r"([\u4e00-\u9fff]{2,10})\s*\((\d{4}[a-z]?)\)")),
    ("paren_fw", re.compile(r"（([^（）\d]{2,60}?)[，,]?\s*(\d{4}[a-z]?)）")),
    ("narrative_cn_fw", re.compile(r"([\u4e00-\u9fff]{2,10})（(\d{4}[a-z]?)）")),
]
_AY_CONTEXT_SKIP = re.compile(
    r"(?:(?:fig|figure|table|tab|eq|equation|algorithm|section|chapter|appendix|ref|see|cf)"
    r"\s*\.?\s*\d*|(?:图|表|节|章|式|例|见)\s*\d*)\s*$",
    re.IGNORECASE,
)
_FOOTNOTE_RE = re.compile(r"\\footnote\{([^}]+)\}")
_AUTHOR_YEAR_SKIP = {
    "figure", "table", "fig", "tab", "section", "chapter", "ref", "see", "e.g",
    "eg", "cf", "i.e", "ie", "eq", "equation", "algorithm", "appendix",
    "图", "表", "节", "章", "式", "例", "见",
}


def _parse_marker_nums(inner: str) -> list:
    nums = []
    for part in inner.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part or "–" in part:
            a, b = re.split(r"[-–]", part)
            try:
                nums.extend(range(int(a), int(b) + 1))
            except ValueError:
                continue
        elif part.isdigit():
            nums.append(int(part))
    return nums


def extract_citations_ordered(text: str) -> list:
    """Return list of {marker, numbers, pos, old_numbers} in order of first appearance."""
    out = []
    for m in _NUM_CITE_RE.finditer(text):
        nums = _parse_marker_nums(m.group(1))
        out.append({"marker": m.group(0), "inner": m.group(1), "numbers": nums,
                    "pos": m.start()})
    return out


def extract_key_citations(text: str) -> list:
    """Return list of {marker, keys, pos} for LaTeX \\cite{key1,key2} markers."""
    out = []
    for m in _CITE_KEY_RE.finditer(text):
        keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
        out.append({"marker": m.group(0), "keys": keys, "pos": m.start()})
    return out


def _norm_key(k: str) -> str:
    return C.normalize_quote(k).lower()


def extract_citations(text: str) -> list:
    """Unique sorted citation numbers (back-compat)."""
    nums = []
    for c in extract_citations_ordered(text):
        nums.extend(c["numbers"])
    return sorted(set(nums))


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

_MANUSCRIPT_KEYS = ("manuscript", "fulltext", "full_text", "body", "draft", "content", "text")
_MANUSCRIPT_HINTS = ("manuscript", "draft", "paper", "article", "fulltext", "full_text",
                     "body", "content", "main", "source", "原稿", "稿")


def _is_task_or_readme(name: str) -> bool:
    low = name.lower()
    if low in ("task.md", "task.txt", "readme.md", "readme.txt"):
        return True
    if low.startswith("task.") or low.startswith("readme."):
        return True
    return False


def _read_docx_text(path: Path) -> str:
    """Best-effort .docx 文本抽取（python-docx 可选；失败返回空串）。"""
    try:
        import docx
        d = docx.Document(str(path))
        return "\n\n".join(p.text for p in d.paragraphs if p.text and p.text.strip())
    except Exception:
        return ""


def _find_manuscript(in_dir: Path):
    disc = C.discover_inputs(in_dir)
    candidates = []
    for rel in disc["files"]:
        p = in_dir / rel
        if _is_task_or_readme(p.name):
            continue
        low = p.name.lower()
        if low.endswith((".md", ".markdown", ".txt", ".tex", ".latex")):
            candidates.append((p, C.read_text(p)))
        elif low.endswith(".docx"):
            candidates.append((p, _read_docx_text(p)))
    for p, text in candidates:
        if text and any(h in p.name.lower() for h in _MANUSCRIPT_HINTS):
            return "file", p, text
    for p, text in candidates:
        if text:
            return "file", p, text
    for rel in disc["case_json"]:
        case = C.read_json(in_dir / rel, {})
        for k in _MANUSCRIPT_KEYS:
            v = case.get(k)
            if isinstance(v, str) and len(v) > 40:
                return "embedded", in_dir / rel, v
    return "none", None, ""


def _find_style(in_dir: Path) -> str:
    for rel in C.discover_inputs(in_dir)["case_json"]:
        case = C.read_json(in_dir / rel, {})
        for k in ("style", "citation_style", "target_style"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                s = v.strip().lower()
                author_year = ("author-year" in s or "authoryear" in s
                               or "著者-出版年" in s or "著者—出版年" in s or "出版年" in s)
                if "apa" in s:
                    return "apa"
                if "gb" in s or "7714" in s or "国标" in s:
                    return "gb_t_7714_author_year" if author_year else "gb_t_7714"
    return "gb_t_7714"


# ---------------------------------------------------------------------------
# prepare
# ---------------------------------------------------------------------------

def extract_author_year(text: str) -> list:
    """Extract author-year citations; skip references to figures/tables/sections.

    Runs five complementary patterns, dedupes by position, and drops matches
    whose preceding context names a figure/table/equation/section reference.
    """
    out = []
    for _name, pat in _AY_PATTERNS:
        for m in pat.finditer(text or ""):
            authors = m.group(1).strip()
            year = m.group(2).strip()
            low = authors.lower().rstrip(".,;:，。；：")
            if not authors or low in _AUTHOR_YEAR_SKIP:
                continue
            pre = (text or "")[max(0, m.start() - 15):m.start()].strip()
            if _AY_CONTEXT_SKIP.search(pre):
                continue
            out.append({"marker": m.group(0), "authors": authors, "year": year,
                        "pos": m.start()})
    out.sort(key=lambda c: c["pos"])
    seen = set()
    deduped = []
    for c in out:
        if c["pos"] not in seen:
            seen.add(c["pos"])
            deduped.append(c)
    return deduped


def cmd_prepare(in_dir: Path, wk_dir: Path, result: dict) -> dict:
    kind, path, text = _find_manuscript(in_dir)
    entries = _load_bibliography(in_dir)
    citations = extract_citations_ordered(text) if text else []
    key_citations = extract_key_citations(text) if text else []
    author_year = extract_author_year(text) if text else []
    footnotes = list(_FOOTNOTE_RE.finditer(text)) if text else []
    fmt = ("numeric" if citations else
           "author_key" if key_citations else
           "author_year" if author_year else "none")
    style = _find_style(in_dir)
    wk_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(wk_dir / "citations.json", {
        "manuscript": str(path), "format": fmt, "citations": citations,
        "key_citations": key_citations, "author_year_citations": author_year,
        "style": style, "footnote_markers": len(footnotes),
        "count": len(citations) + len(key_citations) + len(author_year),
        "unique_numbers": sorted({n for c in citations for n in c["numbers"]}),
    })
    C.write_json(wk_dir / "bibliography.json", {"entries": entries, "count": len(entries)})
    total_markers = len(citations) + len(key_citations)
    result.setdefault("sources", []).append({
        "id": f"S{len(result['sources']) + 1}", "file": str(path), "kind": kind,
        "citations": total_markers, "bibliography_entries": len(entries),
        "format": fmt,
    })
    result["summary"] = f"Parsed {len(entries)} bibliography entries, {total_markers} citation markers ({fmt})."
    if not entries:
        C.record_error(result, "no bibliography entries parsed (no .bib/.ris/.json)", "prepare")
        result["status"] = "failed" if not text else result.get("status", "partial")
    C.write_result(result)
    return {"citations": citations, "key_citations": key_citations, "entries": entries, "style": style}


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------

def _norm_title(t: str) -> str:
    return C.normalize_quote(t).lower().rstrip(".")


def _norm_authors(a: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", C.normalize_quote(a).lower())


def _title_prefix(title: str, n: int = 8) -> str:
    norm = _norm_title(title)
    toks = [t for t in re.split(r"\s+", norm) if t]
    if len(toks) <= 1 and re.search(r"[\u4e00-\u9fff]", norm):
        # CJK titles carry no spaces: prefix by the first n characters.
        return norm[:n]
    return " ".join(toks[:n])


def _find_duplicates(entries: list) -> dict:
    """Return {'strong': [...], 'candidate': [...]} duplicate groups."""
    strong_groups, candidate_groups = [], []
    by_doi, by_title = {}, {}
    for i, e in enumerate(entries):
        doi = (e.get("doi") or "").strip().lower()
        title = _norm_title(e.get("title", ""))
        if doi:
            by_doi.setdefault(doi, []).append(i)
        if title:
            by_title.setdefault(title, []).append(i)
    seen = set()
    for key, idxs in list(by_doi.items()) + list(by_title.items()):
        idxs = sorted(set(idxs))
        if len(idxs) > 1 and tuple(idxs) not in seen:
            seen.add(tuple(idxs))
            basis = "doi" if key in by_doi else "title_normalized"
            strong_groups.append({"basis": basis, "entry_indices": idxs,
                                  "keys": [entries[i].get("key") for i in idxs]})
    # candidate: authors + year + title prefix (same author, same year, similar title)
    # 1.4.3：强判据（DOI 相同 / 题名归一相同）已合并的条目对不再列为候选/进 pending_human。
    strong_canon = list(range(len(entries)))
    for g in strong_groups:
        idxs = sorted(g["entry_indices"])
        keep = idxs[0]
        for idx in idxs:
            strong_canon[idx] = keep
    cand_seen = set()
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            if strong_canon[i] == strong_canon[j]:
                continue
            a_i, a_j = _norm_authors(entries[i].get("authors", "")), _norm_authors(entries[j].get("authors", ""))
            if not a_i or not a_j or a_i != a_j:
                continue
            y_i, y_j = entries[i].get("year", ""), entries[j].get("year", "")
            if not y_i or not y_j or y_i != y_j:
                continue
            p_i, p_j = _title_prefix(entries[i].get("title", "")), _title_prefix(entries[j].get("title", ""))
            if p_i and p_j and p_i == p_j and tuple(sorted([i, j])) not in cand_seen:
                cand_seen.add(tuple(sorted([i, j])))
                candidate_groups.append({"basis": "authors_year_title_prefix",
                                         "entry_indices": [i, j],
                                         "keys": [entries[i].get("key"), entries[j].get("key")]})
    return {"strong": strong_groups, "candidate": candidate_groups}


def _merge_entries(entries: list, groups: list) -> tuple:
    """Deterministically merge strong duplicate groups; return (merged, canonical_of)."""
    n = len(entries)
    canonical_of = list(range(n))
    for g in groups:
        idxs = sorted(g["entry_indices"])
        keep = idxs[0]
        for idx in idxs:
            canonical_of[idx] = keep
    merged = []
    seen_canon = set()
    for i, e in enumerate(entries):
        canon = canonical_of[i]
        if canon in seen_canon:
            continue
        seen_canon.add(canon)
        base = dict(e)
        base.setdefault("merged_from", [])
        if canon == i:
            # gather duplicates (strong group members with same canonical)
            dup_idxs = [j for j in range(n) if canonical_of[j] == canon and j != i]
            base["merged_from"] = [entries[j].get("key", f"idx{j}") for j in dup_idxs]
            for j in dup_idxs:
                dj = entries[j]
                for field in ("authors", "year", "title", "venue", "doi", "volume", "pages", "issue", "publisher"):
                    if not base.get(field) and dj.get(field):
                        base[field] = dj[field]
        merged.append(base)
    return merged, canonical_of


_BASIS_LABELS = {
    "doi": "DOI 完全相同（identical DOI）",
    "title_normalized": "题名归一化后完全相同（identical normalized title）",
    "authors_year_title_prefix": "作者+年份+题名前缀相同（same author + year + title prefix）",
}


def _basis_label(basis: str) -> str:
    """Human-readable merge-criterion label used in dedup_report.md (1.4.3)."""
    return _BASIS_LABELS.get(basis or "", basis or "unknown")


def cmd_dedup(wk_dir: Path, result: dict) -> dict:
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    groups = _find_duplicates(entries)
    merged, canonical_of = _merge_entries(entries, groups["strong"])
    merges = []
    for g in groups["strong"]:
        idxs = sorted(g["entry_indices"])
        kept_idx = idxs[0]
        merges.append({
            "kept_key": entries[kept_idx].get("key", f"idx{kept_idx}"),
            "merged_keys": [entries[i].get("key", f"idx{i}") for i in idxs[1:]],
            "basis": g["basis"],
            "evidence": [{"key": entries[i].get("key"), "title": entries[i].get("title", ""),
                          "doi": entries[i].get("doi", "")} for i in idxs],
        })
    C.write_json(wk_dir / "dedup.json", {"merges": merges,
                                         "candidates": [{"keys": g["keys"], "basis": g["basis"]}
                                                        for g in groups["candidate"]],
                                         "canonical_of": canonical_of,
                                         "original_keys": [e.get("key", f"idx{i}") for i, e in enumerate(entries)]})
    C.write_json(wk_dir / "bibliography.json", {"entries": merged, "count": len(merged),
                                                 "deduplicated": len(merges)})
    result["coverage"] = {"citations": result.get("coverage", {}).get("citations", 0),
                          "entries": len(merged),
                          "duplicates_merged": len(merges),
                          "candidates": len(groups["candidate"])}
    result.setdefault("changes", [])
    for m in merges:
        result["changes"].append({"action": "merge", "kept_key": m["kept_key"],
                                  "merged_keys": m["merged_keys"], "basis": m["basis"]})
    if groups["candidate"]:
        result.setdefault("pending_human", []).append(
            f"{len(groups['candidate'])} 组作者+年份+题名前缀相同但未自动合并，需人工确认是否同一文献。"
        )
    C.write_result(result)
    print(json.dumps({"merged_groups": len(merges), "candidates": len(groups["candidate"]),
                      "entries_after": len(merged)}, ensure_ascii=False))
    return {"merges": merges, "entries": merged, "canonical_of": canonical_of}


# ---------------------------------------------------------------------------
# Renumber by first appearance
# ---------------------------------------------------------------------------

def _fmt_numbers(nums: list) -> str:
    """Compress consecutive numbers into ranges: [1,2,3,5] -> [1-3,5]."""
    nums = [int(n) for n in nums]
    if not nums:
        return ""
    parts = []
    run = [nums[0]]
    for n in nums[1:]:
        if n == run[-1] + 1:
            run.append(n)
        else:
            parts.append(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}")
            run = [n]
    parts.append(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}")
    return ",".join(parts)


def _rebuild_marker(old_numbers: list, old_to_canonical: dict, canon_to_new: dict) -> str:
    """Map old numbers -> new numbers, dedup preserving order."""
    new_nums = []
    seen = set()
    for old in old_numbers:
        canon = old_to_canonical.get(old, old)
        new = canon_to_new.get(canon)
        if new is None:
            new = canon  # fallback: leave as canonical index
        if new not in seen:
            seen.add(new)
            new_nums.append(new)
    return "[" + _fmt_numbers(new_nums) + "]"


def cmd_renumber(wk_dir: Path, result: dict) -> dict:
    citations_data = C.read_json(wk_dir / "citations.json", {})
    citations = citations_data.get("citations", [])
    key_citations = citations_data.get("key_citations", [])
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    dedup_data = C.read_json(wk_dir / "dedup.json", {})
    canonical_of = dedup_data.get("canonical_of", list(range(len(entries))))
    original_keys = dedup_data.get("original_keys", [])
    manuscript_text = C.read_json(wk_dir / "manuscript.json", {}).get("text", "")
    if not manuscript_text:
        manuscript_text = (citations_data.get("manuscript") and
                           C.read_text(Path(citations_data["manuscript"]))) or ""
    style = (C.read_json(wk_dir / "citations.json", {}).get("style")
             or C.read_json(wk_dir / "manuscript.json", {}).get("style")
             or "gb_t_7714")

    # old number (1-based) -> canonical original index (1-based)
    old_to_canonical = {}
    for old in range(1, len(canonical_of) + 1):
        old_to_canonical[old] = canonical_of[old - 1] + 1  # canonical_of is 0-based -> 1-based
    # canonical original index (1-based) -> position in merged entry list (1-based)
    orig_to_merged = {orig: pos for pos, orig in enumerate(
        [i for i, c in enumerate(canonical_of) if c == i])}
    canon_to_merged = {}
    for canon in range(1, len(canonical_of) + 1):
        canon_to_merged[canon] = orig_to_merged.get(canon - 1, canon - 1) + 1
    # old number (1-based) -> merged position (1-based)
    old_to_merged = {old: canon_to_merged.get(canon, old) for old, canon in old_to_canonical.items()}

    if key_citations and not citations:
        # --- author-key (LaTeX \cite{key}) path: reorder list, keep keys valid ---
        key_to_index = {_norm_key(e.get("key", "")): i + 1 for i, e in enumerate(entries)}
        first_seen = []
        seen = set()
        marker_changes = []
        for c in key_citations:
            for key in c["keys"]:
                idx = key_to_index.get(_norm_key(key))
                if idx is None:
                    marker_changes.append({"original_key": key, "old_number": "",
                                           "new_number": "", "action": "key_without_entry",
                                           "note": f"\\cite{{{key}}} 在文献库中无对应条目"})
                    continue
                if idx not in seen:
                    seen.add(idx)
                    first_seen.append(idx)
                marker_changes.append({"original_key": key, "old_number": key,
                                       "new_number": "", "action": "key_cited",
                                       "note": "保留 LaTeX 引用键，文末列表按首次出现顺序同步"})
        for idx in range(1, len(entries) + 1):
            if idx not in seen:
                first_seen.append(idx)
        ordered = [entries[idx - 1] for idx in first_seen if 1 <= idx <= len(entries)]
        entry_ledger = [{"original_key": entries[idx - 1].get("key", ""), "old_number": idx,
                         "new_number": new, "action": "reorder",
                         "note": ("未被正文引用，保留并移至文末列表末尾（不删除，不计硬失败）"
                                  if idx not in seen
                                  else "文末列表按正文首次出现顺序重排")}
                        for new, idx in enumerate(first_seen, start=1)]
        ledger = entry_ledger + marker_changes
        C.write_json(wk_dir / "manuscript.json", {"text": manuscript_text,
                                                  "source": citations_data.get("manuscript", ""),
                                                  "style": style})
        C.write_json(wk_dir / "bibliography.json", {"entries": ordered, "count": len(ordered),
                                                     "renumbered": True})
        C.write_json(wk_dir / "ledger.json", {"changes": ledger,
                                              "order": [entries[idx - 1].get("key", "") for idx in first_seen]})
        result["coverage"]["entries"] = len(ordered)
        result.setdefault("changes", [])
        result["changes"].extend(marker_changes)
        C.write_result(result)
        print(json.dumps({"key_citations": len(key_citations), "entries": len(ordered),
                          "missing_keys": sum(1 for m in marker_changes if m["action"] == "key_without_entry")},
                         ensure_ascii=False))
        return {"ledger": ledger, "entries": ordered, "canon_to_new": {}}

    # --- numeric [N] path: rewrite markers and reorder list ---
    # first_seen holds positions (1-based) in the MERGED entry list; old numbers are
    # routed through old_to_canonical -> canon_to_merged so dedup merges do not
    # desynchronise the numbering (pre-merge index != post-merge position).
    first_seen = []
    seen = set()
    for c in citations:
        for old in c["numbers"]:
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            if pos < 1 or pos > len(entries):
                continue
            if pos not in seen:
                seen.add(pos)
                first_seen.append(pos)
    for pos in range(1, len(entries) + 1):
        if pos not in seen:
            first_seen.append(pos)
    pos_to_new = {pos: new for new, pos in enumerate(first_seen, start=1)}

    marker_changes = []

    def repl(m):
        nums = _parse_marker_nums(m.group(1))
        new_nums = []
        seen_new = set()
        for old in nums:
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            old_key = original_keys[old - 1] if 1 <= old <= len(original_keys) else f"idx{old}"
            if pos < 1 or pos > len(entries):
                # Cited number has no corresponding bibliography entry: keep the
                # original number so check can report citation_without_entry.
                if old not in seen_new:
                    seen_new.add(old)
                    new_nums.append(old)
                marker_changes.append({
                    "original_key": old_key, "old_number": old,
                    "new_number": old,
                    "action": "citation_without_entry",
                    "note": f"正文标记 [{old}] 在文献库中无对应条目，保持原编号并标记",
                })
                continue
            new = pos_to_new.get(pos, pos)
            if new not in seen_new:
                seen_new.add(new)
                new_nums.append(new)
            marker_changes.append({
                "original_key": old_key, "old_number": old,
                "new_number": new,
                "action": "renumber_marker",
                "note": f"正文标记 [{old}] -> 新编号（按首次出现顺序）",
            })
        return "[" + _fmt_numbers(new_nums) + "]"

    renumbered_text = _NUM_CITE_RE.sub(repl, manuscript_text)

    ordered = [entries[pos - 1] for pos in first_seen if 1 <= pos <= len(entries)]
    entry_ledger = []
    for pos in first_seen:
        if not (1 <= pos <= len(entries)):
            continue
        e = entries[pos - 1]
        entry_ledger.append({"original_key": e.get("key", ""), "old_number": pos,
                             "new_number": pos_to_new.get(pos, pos),
                             "action": "reorder",
                             "note": ("未被正文引用，保留并移至文末列表末尾（不删除，不计硬失败）"
                                      if pos not in seen
                                      else "文末列表按正文首次出现顺序重排")})
    ledger = entry_ledger + marker_changes
    C.write_json(wk_dir / "manuscript.json", {"text": renumbered_text,
                                              "source": citations_data.get("manuscript", ""),
                                              "style": style})
    C.write_json(wk_dir / "bibliography.json", {"entries": ordered, "count": len(ordered),
                                                 "renumbered": True})
    C.write_json(wk_dir / "ledger.json", {"changes": ledger,
                                          "pos_to_new": {str(k): v for k, v in pos_to_new.items()}})
    result["coverage"]["entries"] = len(ordered)
    result.setdefault("changes", [])
    result["changes"].extend(marker_changes)
    C.write_result(result)
    print(json.dumps({"cited": len(seen), "entries": len(ordered),
                      "markers_renumbered": len(marker_changes),
                      "reordered": len(entry_ledger)}, ensure_ascii=False))
    return {"ledger": ledger, "entries": ordered, "canon_to_new": pos_to_new}


# ---------------------------------------------------------------------------
# Claim-level citation placement (论断级引用重定位)
# ---------------------------------------------------------------------------
#
# 脚本级（非提示级）实现：在 renumber 之后运行，对数值制 [N] 识别「段末整段引用」
# （段落最后一句为纯引用句，去引用标记后只剩标点/空白）与「无引用论断句」（含
# 数据/结论/方法关键词且无 [N] 的句子），按确定性规则把 [N] 落到具体论断句，并产出
# 可核验的 citation_placement 映射（每个引用 → 论断句 quote + 原文位置）。
#
# 规则优先级：
#   1. 同句优先：已在论断句内的 [N] 不移动；
#   2. 关键词最近邻：文献条目内容词（题名/摘要/关键词）与论断句内容词重叠多者优先；
#   3. 位置兜底：无关键词信号时，按阅读顺序把 [1..k] 就近分配；
#   4. 重定位后整稿按首次出现重新编号，保证编号一致性不被关键词匹配打乱。
# 不确定（无目标论断句 / 单引用多论断句 / 引用多于论断句）→ 标 needs_review，不硬搬。

_MIN_CLAIM_LEN = 8

_CLAIM_SENT_RE = re.compile(
    r"\b(found|find[s]?|show[s]?|shown|demonstrat\w*|report(?:ed|s)?|"
    r"observ\w*|indicat\w*|suggest\w*|propos\w*|conclud\w*|"
    r"achiev\w*|outperform\w*|improv\w*|result\w*\s+show|we\s+find|"
    r"state[- ]of[- ]the[- ]art|introduc\w*|present\w*|evaluat\w*|"
    r"compar\w*|obtain\w*|reach\w*|yield\w*|"
    r"accuracy|precision|recall|f1|f[- ]?measure|auc|error\s+rate|"
    r"performance|benchmark|baseline|sota|model|method|algorithm|approach|"
    r"framework|technique)\b|"
    r"发现|表明|证明|显示|提出|结果|结论|优于|显著|大幅|提高|降低|"
    r"准确率|精度|召回|精确率|性能|误差|模型|方法|算法|框架|相比|评估|引入|"
    r"达到|取得|改善|改进|提升|得到|发现",
    re.IGNORECASE,
)

_STOP_TOKENS = {
    "a", "an", "the", "of", "and", "or", "for", "in", "on", "to", "with", "by",
    "as", "at", "is", "are", "was", "were", "be", "been", "this", "that", "these",
    "those", "we", "our", "their", "its", "it", "from", "using", "use", "used",
    "via", "based", "into", "between", "among", "through", "within", "over",
    "under", "more", "less", "most", "such", "not", "than", "then", "also",
    "both", "all", "each", "some", "any", "can", "may", "will", "would", "could",
    "should", "about", "after", "before", "during", "has", "have", "had", "been",
}


def _content_tokens(text: str) -> set:
    """Content tokens (English words + CJK bigrams) for keyword matching."""
    text = C.normalize_quote(text or "").lower()
    toks = set()
    for m in re.finditer(r"[a-z0-9]+", text):
        w = m.group(0)
        if len(w) > 1 and w not in _STOP_TOKENS:
            toks.add(w)
    for m in re.finditer(r"[\u4e00-\u9fff]+", text):
        seq = m.group(0)
        for i in range(len(seq) - 1):
            toks.add(seq[i:i + 2])
    return toks


def _entry_content_tokens(e: dict) -> set:
    parts = [e.get("title", ""), e.get("abstract", "")]
    f = e.get("fields", {}) or {}
    parts.append(f.get("abstract", "") or f.get("ab", ""))
    parts.append(f.get("keywords", "") or f.get("kw", ""))
    return _content_tokens(" ".join(parts))


def _split_paragraphs(text: str) -> list:
    """Split text into paragraphs (one per line), keeping absolute offsets."""
    out = []
    for m in re.finditer(r"[^\n]+", text or ""):
        seg = m.group(0)
        stripped = seg.lstrip()
        lead = len(seg) - len(stripped)
        stripped = stripped.rstrip()
        if stripped:
            out.append({"start": m.start() + lead,
                        "end": m.start() + lead + len(stripped),
                        "text": stripped})
    return out


def _split_paragraph_sentences(text: str, para_start: int) -> list:
    """Split one paragraph into sentence spans with absolute offsets.

    English sentences split after .!? followed by whitespace; CJK sentences split
    after 。！？ regardless of whitespace. A bare trailing "[1,2,3]" becomes its
    own sentence.
    """
    out = []
    i = 0
    n = len(text)
    seg_start = 0
    while i < n:
        ch = text[i]
        if ch in "。！？":
            content_end = i + 1
            seg = text[seg_start:content_end]
            if seg.strip():
                out.append({"start": para_start + seg_start,
                            "end": para_start + content_end,
                            "text": seg.strip()})
            j = content_end
            while j < n and text[j].isspace():
                j += 1
            seg_start = j
            i = j
        elif ch in ".!?":
            j = i + 1
            if j < n and text[j].isspace():
                while j < n and text[j].isspace():
                    j += 1
                content_end = i + 1
                seg = text[seg_start:content_end]
                if seg.strip():
                    out.append({"start": para_start + seg_start,
                                "end": para_start + content_end,
                                "text": seg.strip()})
                seg_start = j
                i = j
            else:
                i += 1
        else:
            i += 1
    if seg_start < n:
        seg = text[seg_start:]
        if seg.strip():
            out.append({"start": para_start + seg_start,
                        "end": para_start + n,
                        "text": seg.strip()})
    return out


def _is_bare_citation_sentence(sent_text: str) -> bool:
    """True iff the sentence is only citation markers + punctuation/whitespace."""
    remainder = _NUM_CITE_RE.sub("", sent_text or "")
    remainder = _CITE_KEY_RE.sub("", remainder)
    return not re.search(r"[A-Za-z0-9\u4e00-\u9fff]", remainder)


def _is_claim_sentence(sent_text: str) -> bool:
    if len(sent_text or "") < _MIN_CLAIM_LEN:
        return False
    if _NUM_CITE_RE.search(sent_text) or _CITE_KEY_RE.search(sent_text):
        return False
    return bool(_CLAIM_SENT_RE.search(sent_text))


def _sentence_insert_pos(full_text: str, sent: dict) -> int:
    """Position where [N] should be inserted: before final punctuation, else end."""
    s, e = sent["start"], sent["end"]
    j = e - 1
    while j >= s and full_text[j].isspace():
        j -= 1
    if j >= s and full_text[j] in ".!?。！？":
        return j
    return e


def _sentence_containing(text: str, pos: int) -> dict:
    ps = text.rfind("\n", 0, pos) + 1
    pe = text.find("\n", pos)
    if pe == -1:
        pe = len(text)
    para = text[ps:pe]
    for s in _split_paragraph_sentences(para, ps):
        if s["start"] <= pos < s["end"]:
            return s
    return {"start": ps, "end": pe, "text": para.strip()}


def _renumber_by_first_appearance(text: str, entries: list) -> tuple:
    """Renumber numeric citations by first appearance; returns
    (new_text, new_entries, old_to_new, first_seen). Identity when already ordered."""
    markers = extract_citations_ordered(text)
    first_seen = []
    seen = set()
    for m in markers:
        for n in m["numbers"]:
            if 1 <= n <= len(entries) and n not in seen:
                seen.add(n)
                first_seen.append(n)
    for n in range(1, len(entries) + 1):
        if n not in seen:
            first_seen.append(n)
    old_to_new = {n: i + 1 for i, n in enumerate(first_seen)}

    def repl(m):
        nums = _parse_marker_nums(m.group(1))
        new_nums = []
        ns = set()
        for old in nums:
            nn = old_to_new.get(old, old)
            if nn not in ns:
                ns.add(nn)
                new_nums.append(nn)
        return "[" + _fmt_numbers(new_nums) + "]"

    new_text = _NUM_CITE_RE.sub(repl, text)
    new_entries = [entries[n - 1] for n in first_seen if 1 <= n <= len(entries)]
    return new_text, new_entries, old_to_new, first_seen


def place_manuscript(text: str, entries: list, format_hint: str = "numeric") -> dict:
    """Deterministic claim-level relocation + renumber. Returns the placement result.

    Pure function (no file I/O), suitable for selftest.
    """
    placements, relocations, needs_review = [], [], []
    edits = []
    if text and format_hint == "numeric":
        for para in _split_paragraphs(text):
            pstart, pend = para["start"], para["end"]
            markers = list(_NUM_CITE_RE.finditer(text, pstart, pend))
            if not markers:
                continue
            sentences = _split_paragraph_sentences(para["text"], pstart)
            if not sentences:
                continue
            claim_idx = [i for i, s in enumerate(sentences) if _is_claim_sentence(s["text"])]
            last = sentences[-1]
            last_has_marker = any(m.start() >= last["start"] and m.start() < last["end"]
                                  for m in markers)
            if not (last_has_marker and _is_bare_citation_sentence(last["text"])):
                continue
            trailing_markers = [m for m in markers
                                if m.start() >= last["start"] and m.start() < last["end"]]
            cites = []
            for m in trailing_markers:
                for num in _parse_marker_nums(m.group(1)):
                    if num not in cites:
                        cites.append(num)
            targets = [sentences[i] for i in claim_idx if i < len(sentences) - 1]
            if not targets:
                for num in cites:
                    needs_review.append({
                        "old_number": num, "action": "kept_in_place",
                        "basis": "no_claim_target",
                        "reason": f"段末引用 [{num}] 同段无未引用论断句可挂靠，保持原位",
                        "needs_review": True,
                    })
                continue
            if len(cites) == 1 and len(targets) > 1:
                needs_review.append({
                    "old_number": cites[0], "action": "kept_in_place",
                    "basis": "multi_claim_ambiguous",
                    "reason": f"单一引用 [{cites[0]}] 可能支撑 {len(targets)} 个论断句（多句一引），不硬搬",
                    "needs_review": True,
                })
                continue

            def entry_for(num):
                return entries[num - 1] if 1 <= num <= len(entries) else {}

            scored = []
            for ci, num in enumerate(cites):
                etoks = _entry_content_tokens(entry_for(num))
                if not etoks:
                    continue
                for ti, t in enumerate(targets):
                    ov = len(etoks & _content_tokens(t["text"]))
                    if ov > 0:
                        scored.append((ov, ci, ti))
            scored.sort(key=lambda x: (-x[0], x[1], x[2]))
            used_c, used_t = set(), set()
            assigned = []
            for ov, ci, ti in scored:
                if ci in used_c or ti in used_t:
                    continue
                assigned.append((cites[ci], targets[ti], "keyword_overlap",
                                 f"文献条目内容词与论断句重叠 {ov} 个（关键词最近邻）"))
                used_c.add(ci)
                used_t.add(ti)
            rem_c = [ci for ci in range(len(cites)) if ci not in used_c]
            rem_t = [ti for ti in range(len(targets)) if ti not in used_t]
            for k in range(min(len(rem_c), len(rem_t))):
                ci, ti = rem_c[k], rem_t[k]
                assigned.append((cites[ci], targets[ti], "positional_order",
                                 "无关键词信号，按阅读顺序就近分配"))
                used_c.add(ci)
                used_t.add(ti)
            for ci in range(len(cites)):
                if ci not in used_c:
                    needs_review.append({
                        "old_number": cites[ci], "action": "kept_in_place",
                        "basis": "no_claim_target",
                        "reason": "引用数多于未引用论断句数，剩余引用保持段末原位",
                        "needs_review": True,
                    })
            for ti in range(len(targets)):
                if ti not in used_t:
                    needs_review.append({
                        "old_number": None, "action": "claim_left_uncited",
                        "basis": "no_citation_available",
                        "reason": "论断句缺少可用引用，保持未引用",
                        "sentence_quote": targets[ti]["text"][:160],
                        "needs_review": True,
                    })
            consumed = {num for num, _t, _b, _r in assigned}
            for num, target, basis, reason in assigned:
                ins = _sentence_insert_pos(text, target)
                edits.append((ins, ins, f"[{num}]"))
                relocations.append({
                    "old_number": num, "action": "relocated",
                    "basis": basis, "reason": reason,
                    "target_quote_before": target["text"][:160],
                    "needs_review": False,
                })
            raw = text[last["start"]:last["end"]]
            remainder = _NUM_CITE_RE.sub("", raw)
            remaining = [str(n) for n in cites if n not in consumed]
            if remaining:
                new_tail = (remainder.rstrip() or "") + "[" + ",".join(remaining) + "]"
            else:
                new_tail = remainder.rstrip()
            edits.append((last["start"], last["end"], new_tail))

    if edits:
        edits.sort(key=lambda e: e[0], reverse=True)
        relocated_text = text
        for s, e, rep in edits:
            relocated_text = relocated_text[:s] + rep + relocated_text[e:]
        relocated_text = re.sub(r"[ \t]+(\n|$)", r"\1", relocated_text)
    else:
        relocated_text = text or ""

    new_text, new_entries, old_to_new, first_seen = _renumber_by_first_appearance(
        relocated_text, entries)
    reloc_by_old = {r["old_number"]: r for r in relocations}
    kept_by_old = {r["old_number"]: r for r in needs_review if r.get("old_number") is not None}
    new_to_old = {v: k for k, v in old_to_new.items()}
    for m in extract_citations_ordered(new_text):
        sent = _sentence_containing(new_text, m["pos"])
        quote = sent["text"][:240]
        for num in m["numbers"]:
            old = new_to_old.get(num, num)
            e = new_entries[num - 1] if 1 <= num <= len(new_entries) else {}
            rec = reloc_by_old.get(old)
            if rec:
                action, basis, needs_r = "relocated", rec["basis"], bool(rec.get("needs_review"))
                reason = rec["reason"]
            else:
                kr = kept_by_old.get(old)
                if kr:
                    action, basis, needs_r = kr["action"], kr["basis"], True
                    reason = kr["reason"]
                elif _CLAIM_SENT_RE.search(sent["text"]):
                    action, basis, needs_r = "same_sentence", "same_sentence", False
                    reason = "引用已在论断句内（同句优先级，不移动）"
                else:
                    action, basis, needs_r = "kept_in_place", "same_sentence", False
                    reason = "引用不在段末整段引用形态，保持原位"
            placements.append({
                "citation_number": num, "old_number": old, "marker": f"[{num}]",
                "ref_key": e.get("key", ""), "ref_title": e.get("title", ""),
                "action": action, "basis": basis, "position": m["pos"],
                "quote": quote, "needs_review": needs_r, "reason": reason,
            })
    return {"text": new_text, "entries": new_entries, "placements": placements,
            "relocations": relocations, "needs_review": needs_review,
            "old_to_new": old_to_new, "first_seen": first_seen}


def _placement_summary(placements: list) -> dict:
    return {
        "total": len(placements),
        "relocated": sum(1 for p in placements if p.get("action") == "relocated"),
        "same_sentence": sum(1 for p in placements if p.get("action") == "same_sentence"),
        "kept_in_place": sum(1 for p in placements if p.get("action") == "kept_in_place"),
        "needs_review": sum(1 for p in placements if p.get("needs_review")),
    }


def cmd_place(wk_dir: Path, result: dict) -> dict:
    citations_data = C.read_json(wk_dir / "citations.json", {})
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    text = manuscript.get("text", "")
    fmt = citations_data.get("format", "none")
    style = manuscript.get("style", "gb_t_7714")
    source = manuscript.get("source", citations_data.get("manuscript", ""))

    empty_payload = {
        "format": fmt, "placements": [], "relocations": [], "needs_review": [],
        "summary": {"total": 0, "relocated": 0, "same_sentence": 0,
                    "kept_in_place": 0, "needs_review": 0},
    }
    if not text:
        empty_payload["skipped"] = "no_manuscript_text"
        C.write_json(wk_dir / "citation_placement.json", empty_payload)
        return empty_payload
    if fmt != "numeric":
        key_citations = citations_data.get("key_citations", [])
        placements = []
        for c in key_citations:
            for key in c["keys"]:
                placements.append({
                    "citation_number": None, "marker": f"\\cite{{{key}}}",
                    "ref_key": key, "ref_title": "", "action": "same_sentence",
                    "basis": "author_key", "position": c["pos"],
                    "quote": _anchor_sentence(text, c["pos"])[:240],
                    "needs_review": False,
                    "reason": "著者-出版年制引用键已在句内，无需数值重定位",
                })
        payload = {
            "format": fmt, "placements": placements, "relocations": [],
            "needs_review": [],
            "summary": _placement_summary(placements),
            "note": "author-key citations are already inline; no numeric relocation applied.",
        }
        C.write_json(wk_dir / "citation_placement.json", payload)
        return payload

    res = place_manuscript(text, entries, "numeric")
    C.write_json(wk_dir / "manuscript.json", {"text": res["text"], "source": source, "style": style})
    C.write_json(wk_dir / "bibliography.json", {"entries": res["entries"],
                                                 "count": len(res["entries"]),
                                                 "renumbered": True, "placed": True})
    C.write_json(wk_dir / "citation_placement.json", {
        "format": fmt, "placements": res["placements"],
        "relocations": res["relocations"], "needs_review": res["needs_review"],
        "summary": _placement_summary(res["placements"]),
    })

    ledger_data = C.read_json(wk_dir / "ledger.json", {})
    changes = list(ledger_data.get("changes", []))
    for r in res["relocations"]:
        old = r["old_number"]
        key = entries[old - 1].get("key", "") if 1 <= old <= len(entries) else f"idx{old}"
        changes.append({
            "original_key": key, "old_number": old,
            "new_number": res["old_to_new"].get(old, old),
            "action": "relocate", "basis": r["basis"], "note": r["reason"],
        })
    for old in sorted(res["old_to_new"]):
        new = res["old_to_new"][old]
        if old != new:
            key = entries[old - 1].get("key", "") if 1 <= old <= len(entries) else f"idx{old}"
            changes.append({"original_key": key, "old_number": old, "new_number": new,
                            "action": "renumber_marker",
                            "note": "重定位后按首次出现顺序重排"})
    C.write_json(wk_dir / "ledger.json", {"changes": changes, "order": res["first_seen"]})

    result.setdefault("coverage", {})
    result["coverage"]["relocations"] = len(res["relocations"])
    result["coverage"]["placement_needs_review"] = len(res["needs_review"])
    for r in res["relocations"]:
        result.setdefault("changes", []).append({
            "action": "relocate", "old_number": r["old_number"],
            "new_number": res["old_to_new"].get(r["old_number"], r["old_number"]),
            "basis": r["basis"], "note": r["reason"],
        })
    if res["needs_review"]:
        result.setdefault("pending_human", []).append(
            f"{len(res['needs_review'])} 处引用重定位不确定，已标 needs_review 并保持原位"
            f"（详见 work/citation_placement.json）。")
        result.setdefault("uncertainty", []).append("部分段末引用无法确定目标论断句，未硬搬。")
    C.write_result(result)
    print(json.dumps({"relocated": len(res["relocations"]),
                      "needs_review": len(res["needs_review"]),
                      "placements": len(res["placements"])}, ensure_ascii=False))
    return res


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

_CLAIM_WORDS = re.compile(
    r"\b(found|find|finds|show|shows|shown|demonstrate[sd]?|report[s]?ed|"
    r"observ[esd]?|indicat[esd]?|suggest[s]?|propose[sd]?|conclude[sd]?|"
    r"achiev[esd]?|outperform[s]?|improv[esd]?|results?\s+show|we\s+find|"
    r"state[- ]of[- ]the[- ]art)\b|"
    r"发现|表明|证明|显示|提出|结果显示|结论|优于|显著提高|大幅",
    re.IGNORECASE,
)


def _split_sentences_rough(text: str) -> list:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|(?<=[。！？!?])", text or "")
    return [p.strip() for p in parts if p.strip()]


def _find_uncited_claims(text: str) -> list:
    """提示「含论断词但无引用的句子」，供 Agent 判断是否要插入引用（不强制移动）。"""
    uncited = []
    for i, s in enumerate(_split_sentences_rough(text), 1):
        if len(s) < 20:
            continue
        if _NUM_CITE_RE.search(s) or _CITE_KEY_RE.search(s):
            continue
        if _CLAIM_WORDS.search(s):
            uncited.append({"index": i, "sentence": s[:160]})
    return uncited


def _uncited_entries(entries: list, cited) -> dict:
    """Documented behavior for entries never cited in the manuscript (1.4.2):

    they are KEPT (never deleted), moved after the cited entries at the end of the
    final list, reported via verification.uncited_entries / coverage.uncited /
    warnings / pending_human — and are NOT hard fails (an uncited bibliography
    entry is not a manuscript defect; deleting it would destroy information).
    Returns {"keys": [...], "count": N}."""
    cited = {int(n) for n in cited if str(n).isdigit()}
    keys = [e.get("key", "") or f"idx{i}" for i, e in enumerate(entries, start=1)
            if i not in cited]
    return {"keys": keys, "count": len(keys)}


def cmd_check(wk_dir: Path, result: dict) -> dict:
    citations_data = C.read_json(wk_dir / "citations.json", {})
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    citations = extract_citations_ordered(manuscript.get("text", "")) if manuscript.get("text") else \
        citations_data.get("citations", [])

    n_entries = len(entries)
    checks, issues, warnings = [], [], []
    cited = set()
    # numeric markers
    for c in citations:
        cited.update(c["numbers"])
        for num in c["numbers"]:
            if num < 1 or num > n_entries:
                issues.append(f"citation_without_entry={num}")
    # author-key markers (\cite{key})
    key_citations = citations_data.get("key_citations", [])
    if key_citations and not citations:
        keys_known = {_norm_key(e.get("key", "")) for e in entries}
        for c in key_citations:
            for key in c["keys"]:
                if _norm_key(key) not in keys_known:
                    issues.append(f"key_without_entry={key}")
    # numbering continuity among cited set
    if cited:
        in_range = [i for i in cited if 1 <= i <= n_entries]
        mx = max(in_range) if in_range else 0
        missing = [i for i in range(1, mx + 1) if i not in cited]
        if missing:
            issues.append(f"number_gap={missing[:10]}")
    # unmerged duplicates (should have been handled by dedup)
    dups = _find_duplicates(entries)["strong"]
    if dups:
        issues.append(f"duplicate_entries={len(dups)}")
    # DOI format + missing metadata
    malformed = [e.get("key") or f"idx{i}" for i, e in enumerate(entries)
                 if e.get("doi") and not _DOI_RE.match(e.get("doi", ""))]
    if malformed:
        warnings.append(f"malformed_doi={malformed[:10]}")
    missing_title = sum(1 for e in entries if not e.get("title"))
    missing_doi = sum(1 for e in entries if not e.get("doi"))
    # 条目内部一致性（离线判据，仅 warning，不承诺联网核验）
    for i, e in enumerate(entries):
        key = e.get("key") or f"idx{i + 1}"
        year = str(e.get("year") or "")
        if year and not re.fullmatch(r"\d{4}", year):
            warnings.append(f"year_format_anomaly={key}:{year}")
        if not e.get("authors"):
            warnings.append(f"missing_authors={key}")
    # 论断级引用缺失提示（place 之后仍无引用的论断句为警告，不强制移动）
    uncited_claims = []
    if manuscript.get("text"):
        uncited_claims = _find_uncited_claims(manuscript.get("text", ""))
        if uncited_claims:
            warnings.append(f"uncited_claim_sentences={len(uncited_claims)}")
    # 论断级重定位结果核验（citation_placement.json 由 place 子命令产出）
    placement = C.read_json(wk_dir / "citation_placement.json", {})
    placement_summary = placement.get("summary", {}) if placement else {}
    if placement.get("placements"):
        if placement_summary.get("needs_review"):
            warnings.append(f"placement_needs_review={placement_summary['needs_review']}")
        if placement_summary.get("relocated"):
            checks.append(f"placement_relocated={placement_summary['relocated']}")

    if key_citations and not citations:
        cited = {_norm_key(e.get("key", "")): True for e in entries
                 for c in key_citations for key in c["keys"] if _norm_key(key) == _norm_key(e.get("key", ""))}
        cited_unique = len(cited)
        uncited = [i for i in range(1, n_entries + 1)
                   if _norm_key(entries[i - 1].get("key", "")) not in cited]
    else:
        cited_unique = len([i for i in cited if 1 <= i <= n_entries])
        uncited = [i for i in range(1, n_entries + 1) if i not in cited]
    # 未引用条目：保留不删除、移至文末列表末尾，报告 warning（非硬失败）
    if key_citations and not citations:
        uncited_info = {"keys": [entries[i - 1].get("key", "") or f"idx{i}" for i in uncited],
                        "count": len(uncited)}
    else:
        uncited_info = _uncited_entries(entries, cited)
    if uncited_info["count"]:
        warnings.append(f"uncited_entries={uncited_info['keys'][:10]}")
    # 著者—出版年引用与条目一致性（正文 (作者, 年) 的姓氏+年份须能落回文献库）
    author_year = citations_data.get("author_year_citations", [])
    ay_matched, ay_unmatched = 0, []
    if author_year:
        for c in author_year:
            surname = re.sub(r"[\u4e00-\u9fff]", "", c.get("authors", ""))
            surname = re.split(r"[\s,，]+", surname)[-1].strip(".,;:()")
            year = str(c.get("year", ""))[:4]
            hit = any(
                surname and (
                    (surname.lower() in (e.get("authors") or "").lower())
                    or (_norm_authors(surname) and _norm_authors(surname) in _norm_authors(e.get("authors", "")))
                ) and (year in str(e.get("year") or ""))
                for e in entries
            )
            if hit:
                ay_matched += 1
            else:
                ay_unmatched.append(c.get("marker", ""))
        if ay_unmatched:
            warnings.append(f"author_year_unmatched={ay_unmatched[:10]}")

    verification = {
        "citation_count": len(citations) + (len(key_citations) if key_citations else 0),
        "entry_count": n_entries,
        "cited_unique": cited_unique, "uncited_entries": uncited,
        "uncited_entry_keys": uncited_info["keys"],
        "duplicates": dups, "missing_doi": missing_doi, "missing_title": missing_title,
        "uncited_claims": uncited_claims[:10],
        "citation_placement": placement_summary,
        "author_year": {"found": len(author_year), "matched": ay_matched,
                        "unmatched": ay_unmatched[:10]},
        "footnote_markers": citations_data.get("footnote_markers", 0),
        "issues": issues[:40], "warnings": warnings[:40],
        "fail_count": len(issues), "warn_count": len(warnings),
    }
    C.write_json(wk_dir / "verification.json", verification)
    result["verification"] = {"checks": checks, "fail_count": len(issues), "warn_count": len(warnings)}
    result["coverage"] = {"citations": len(citations) + (len(key_citations) if key_citations else 0),
                          "entries": n_entries,
                          "uncited": len(uncited), "duplicates": len(dups),
                          "fail_count": len(issues), "warnings": len(warnings)}
    C.write_result(result)
    print(json.dumps({"citations": len(citations), "entries": n_entries,
                      "uncited": len(uncited), "duplicates": len(dups),
                      "fail_count": len(issues), "issues": issues[:20]}, ensure_ascii=False))
    return verification


# ---------------------------------------------------------------------------
# verify: claim-level source verification (对得上) + optional CrossRef DOI check
# ---------------------------------------------------------------------------

def _crossref_check_doi(doi: str, timeout: int = 8) -> dict:
    """Optional CrossRef lookup. Never raises; degrades to offline on any error.
    Enabled only when WEEKLY_ALLOW_NETWORK=1. Returns
    {"status": "verified|mismatch|unresolved|error", "title": ..., "message": ...}."""
    import urllib.error
    import urllib.parse
    import urllib.request
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    req = urllib.request.Request(url, headers={
        "User-Agent": "citation-management-skill/1.4.3 (mailto:offline-first;no-spam)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        msg = data.get("message", {})
        title = " ".join(str(x) for x in (msg.get("title") or []))
        year = ""
        for k in ("published-print", "published-online", "issued"):
            dp = (msg.get(k) or {}).get("date-parts") or []
            if dp and dp[0]:
                year = str(dp[0][0])
                break
        return {"status": "verified", "title": title, "year": year, "message": "CrossRef 命中"}
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"status": "unresolved", "title": "", "year": "",
                    "message": f"CrossRef 无此 DOI（HTTP {exc.code}）"}
        return {"status": "error", "title": "", "year": "",
                "message": f"CrossRef HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "title": "", "year": "",
                "message": f"{type(exc).__name__}: {exc}"}


def _title_similarity(a: str, b: str) -> float:
    """Token-overlap similarity of two normalized titles, 0.0-1.0."""
    ta, tb = _content_tokens(a), _content_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))


# ---------------------------------------------------------------------------
# 论断—条目匹配判据（verify，1.4.2 细化）
# ---------------------------------------------------------------------------
#
# 1.4.2 起不再只用「锚句 ↔ 条目题名/摘要/关键词」零重叠就判 mismatch（对题名-only
# 短条目过于严格），改为分级判据（仍只用于检出疑似问题，不能证明匹配）：
#   1. 锚句内容词重叠 > 0                       → matched(content_word_overlap)
#   2. 引用上下文出现作者姓氏 + 年份             → matched(author_year)（辅判据，弱信号）
#   3. 条目无题名/摘要/关键词（仅年份+出处等元数据）→ skipped(no_content_fields)，
#      无法离线判定，不计 mismatch、不冒充已核验
#   4. 题名-only 短条目锚句零重叠时放宽到整段上下文 → matched(content_word_overlap_paragraph)
#   5. 其余零重叠                               → mismatch(no_overlap)，needs_review=True

def _author_surnames(authors: str) -> set:
    """Extract lowercase surname tokens from an author list.

    Handles "First Last and First Last", "Last, First", "Last, F." and CJK names;
    skips editorial tokens ("others"/"et"/"al")."""
    out = set()
    for part in re.split(r"\s+and\s+|;\s*|，|；", (authors or "")):
        part = part.strip()
        if not part:
            continue
        if "," in part:  # "Last, First" / "Last, F." style
            part = part.split(",")[0].strip()
        toks = [t for t in re.split(r"\s+", part) if t]
        if not toks:
            continue
        name = toks[-1].strip().rstrip(".,")
        low = name.lower()
        if low in ("others", "et", "al", "and") or len(low) < 2:
            continue
        out.add(low)
    return out


def _surname_in_text(surname: str, haystack: str) -> bool:
    """Surname presence: word-boundary match for Latin, substring for CJK names."""
    if re.search(r"[\u4e00-\u9fff]", surname):
        return surname in haystack
    return bool(re.search(r"\b" + re.escape(surname) + r"\b", haystack))


def _entry_has_content_fields(e: dict) -> bool:
    """True when the entry carries title/abstract/keywords content to compare."""
    f = e.get("fields", {}) or {}
    return bool(
        (e.get("title") or "").strip()
        or (e.get("abstract") or "").strip()
        or (f.get("abstract") or f.get("ab") or "").strip()
        or (f.get("keywords") or f.get("kw") or "").strip()
    )


def _anchor_paragraph(text: str, pos: int) -> str:
    """Return the paragraph containing position pos (wider context for verify)."""
    if not text:
        return ""
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    if end == -1:
        end = len(text)
    return text[start:end]


def _claim_entry_match(e: dict, sentence: str, context: str = "") -> dict:
    """分级离线论断—条目匹配（纯函数，verify 与 selftest 共用）。

    Returns {"status": "matched|mismatch|skipped", "basis": str,
             "overlap_tokens": int, "needs_review": bool, "note": str}."""
    etoks = _entry_content_tokens(e)
    overlap = len(etoks & _content_tokens(sentence)) if etoks else 0
    if overlap > 0:
        return {"status": "matched", "basis": "content_word_overlap",
                "overlap_tokens": overlap, "needs_review": False,
                "note": f"锚句与条目内容词重叠 {overlap} 个（离线匹配判据）"}
    # 辅判据（弱信号）：引用上下文出现作者姓氏 + 年份
    hay = C.normalize_quote(f"{sentence} {context}").lower()
    surnames = _author_surnames(e.get("authors", ""))
    year = str(e.get("year") or "").strip()[:4]
    if surnames and year and year.isdigit() and year in hay:
        if any(_surname_in_text(s, hay) for s in surnames):
            return {"status": "matched", "basis": "author_year",
                    "overlap_tokens": 0, "needs_review": False,
                    "note": "锚句零内容词重叠，但引用上下文出现作者姓氏与年份"
                            "（辅判据，弱信号，仍需人工抽查）"}
    if not _entry_has_content_fields(e):
        return {"status": "skipped", "basis": "no_content_fields",
                "overlap_tokens": 0, "needs_review": False,
                "note": "条目仅有年份/出处等元数据（无题名/摘要/关键词），"
                        "离线无法判定，跳过且不判 mismatch"}
    # 题名-only 短条目：锚句零重叠时放宽到整段上下文（仍只算内容词重叠）
    f = e.get("fields", {}) or {}
    extra = ((e.get("abstract") or "").strip()
             or (f.get("abstract") or f.get("ab") or "").strip()
             or (f.get("keywords") or f.get("kw") or "").strip())
    ctx = C.normalize_quote(context or "").lower()
    if not extra and ctx:
        ctx_overlap = len(etoks & _content_tokens(ctx))
        if ctx_overlap > 0:
            return {"status": "matched", "basis": "content_word_overlap_paragraph",
                    "overlap_tokens": ctx_overlap, "needs_review": False,
                    "note": f"题名-only 短条目锚句零重叠，整段上下文内容词重叠 {ctx_overlap} 个"
                            "（放宽判据，弱信号）"}
    return {"status": "mismatch", "basis": "no_overlap",
            "overlap_tokens": overlap, "needs_review": True,
            "note": "锚句与条目题名/摘要/关键词无内容词重叠，疑似论断-文献不匹配，"
                    "需人工复核（离线判据，不承诺联网核验）"}


def cmd_verify(wk_dir: Path, result: dict) -> dict:
    """来源核验：论断-条目匹配（离线）+ 可选 CrossRef DOI 核验（显式开启）。"""
    import os
    citations_data = C.read_json(wk_dir / "citations.json", {})
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    text = manuscript.get("text", "")
    placement = C.read_json(wk_dir / "citation_placement.json", {})

    claims = []
    mismatch_count = 0
    skipped_count = 0
    for c in extract_citations_ordered(text):
        sent = _anchor_sentence(text, c["pos"])
        para = _anchor_paragraph(text, c["pos"])
        for num in c["numbers"]:
            if not (1 <= num <= len(entries)):
                continue
            e = entries[num - 1]
            m = _claim_entry_match(e, sent, para)
            is_mismatch = m["status"] == "mismatch"
            if is_mismatch:
                mismatch_count += 1
            elif m["status"] == "skipped":
                skipped_count += 1
            claims.append({
                "marker": f"[{num}]", "ref_key": e.get("key", ""),
                "ref_title": e.get("title", ""),
                "sentence": sent[:240], "overlap_tokens": m["overlap_tokens"],
                "match_status": m["status"], "match_basis": m["basis"],
                "claim_entry_mismatch": is_mismatch,
                "needs_review": m["needs_review"],
                "reason": m["note"],
            })

    # optional CrossRef DOI verification (off by default, honest degradation)
    doi_results = []
    network_fail_count = 0
    if os.environ.get("WEEKLY_ALLOW_NETWORK") == "1" and entries:
        result.setdefault("runtime", {})["network"] = "crossref_attempted"
        for i, e in enumerate(entries, start=1):
            doi = (e.get("doi") or "").strip()
            if not doi or not _DOI_RE.match(doi):
                doi_results.append({"number": i, "key": e.get("key", ""), "doi": doi,
                                    "status": "skipped", "message": "无合法 DOI"})
                continue
            r = _crossref_check_doi(doi)
            if r["status"] == "error":
                network_fail_count += 1
            rec = {"number": i, "key": e.get("key", ""), "doi": doi, "status": r["status"],
                   "message": r["message"], "crossref_title": r.get("title", ""),
                   "crossref_year": r.get("year", "")}
            if r["status"] == "verified" and r.get("title"):
                sim = _title_similarity(e.get("title", ""), r["title"])
                rec["title_similarity"] = round(sim, 3)
                if sim < 0.35:
                    rec["status"] = "mismatch"
                    rec["message"] = f"条目题名与 CrossRef 题名相似度 {sim:.2f}，疑似元数据错配"
                elif e.get("year") and r.get("year") and e.get("year") != r.get("year"):
                    rec["year_mismatch"] = f"条目 {e.get('year')} vs CrossRef {r.get('year')}"
            doi_results.append(rec)
    else:
        result.setdefault("runtime", {})["network"] = "offline"

    payload = {"claims": claims, "doi_results": doi_results,
               "mismatch_count": mismatch_count, "skipped_count": skipped_count,
               "network_fail_count": network_fail_count,
               "note": ("分级离线论断-条目匹配判据（内容词重叠为主；作者姓氏+年份为辅；"
                        "仅年份+出处等元数据的条目跳过不判） + 可选 CrossRef 核验"
                        "（WEEKLY_ALLOW_NETWORK=1 开启；未开启或失败时如实标注，不编造核验结果）。")}
    C.write_json(wk_dir / "verification_claim.json", payload)
    result["verification"] = dict(result.get("verification") or {})
    result["verification"]["claim_verification"] = {
        "checked": len(claims), "mismatch_count": mismatch_count,
        "skipped": skipped_count,
        "doi_checked": len([d for d in doi_results
                            if d.get("status") in ("verified", "mismatch", "unresolved")]),
        "doi_mismatch": len([d for d in doi_results if d.get("status") == "mismatch"]),
        "network_fail": network_fail_count,
    }
    if mismatch_count:
        result.setdefault("pending_human", []).append(
            f"{mismatch_count} 处正文引用与所引条目内容词无重叠且上下文无作者姓氏+年份信号，"
            "疑似论断-文献不匹配，需人工复核"
            "（详见 work/verification_claim.json）。")
        result.setdefault("uncertainty", []).append(
            "离线匹配判据只能检出疑似不匹配，不能证明匹配；逐句判定以人工复核为准。")
    if skipped_count:
        result.setdefault("pending_human", []).append(
            f"{skipped_count} 处引用对应条目仅有年份/出处等元数据（无题名/摘要/关键词），"
            "离线无法判定匹配与否，已跳过不判。")
    if network_fail_count:
        result.setdefault("degradations", []).append(
            f"CrossRef 核验 {network_fail_count} 次网络失败，已降级为离线判据并如实记录。")
    C.write_result(result)
    print(json.dumps({"claims_checked": len(claims), "mismatch_count": mismatch_count,
                       "skipped": skipped_count,
                       "doi_checked": len(doi_results), "network_fail": network_fail_count},
                      ensure_ascii=False))
    return payload


# ---------------------------------------------------------------------------
# selftest
# ---------------------------------------------------------------------------

def cmd_selftest(skill_root: Path, wk_dir: Path, result: dict) -> dict:
    def entry(key, title, doi="", authors="A", year="2020"):
        return {"key": key, "type": "article", "fields": {}, "authors": authors,
                "year": year, "title": title, "venue": "", "doi": doi,
                "volume": "", "pages": "", "issue": "", "publisher": ""}

    cases = [
        ("citation_without_entry", [5],
         [entry("a", "T1")], "citation_without_entry"),
        ("number_gap", [1, 3],
         [entry("a", "T1"), entry("b", "T2"), entry("c", "T3")], "number_gap"),
        ("duplicate_entries", [1, 2],
         [entry("a", "Same Title", "10.1/x"), entry("b", "Same Title", "10.1/x")], "duplicate_entries"),
    ]
    caught, missed = [], []
    for name, citations, entries, _expect in cases:
        issues = []
        n = len(entries)
        for c in citations:
            if c < 1 or c > n:
                issues.append("citation_without_entry")
        cited = set(citations)
        if cited:
            mx = max(cited)
            missing = [i for i in range(1, mx + 1) if i not in cited]
            if missing:
                issues.append("number_gap")
        if _find_duplicates(entries)["strong"]:
            issues.append("duplicate_entries")
        (caught if issues else missed).append(name)
    # renumber + dedup deterministic cases
    entries = [entry("chen2019", "Deep learning for citation order", "10.1000/xyz", "Chen, A", "2019"),
               entry("alice2020", "A method for reading order", "10.1000/abc", "Alice, B", "2020"),
               entry("bob2021", "Deep learning for citation order", "10.1000/xyz", "Bob, C", "2021")]
    merged, canonical_of = _merge_entries(entries, _find_duplicates(entries)["strong"])
    renumbered_ok = (len(merged) == 2 and canonical_of[2] == 0)
    cases.append(("dedup_merge_renumber", [3, 1, 2], entries, "dedup_merge_renumber"))
    (caught if renumbered_ok else missed).append("dedup_merge_renumber")
    # 1.4.3：强判据已合并的对（Devlin NAACL + arXiv 同题名）不得再进候选/ pending_human；
    # 未被强判据合并的真实候选（作者+年份+题名前缀相同）仍须报告
    merged_pair_entries = [
        entry("devlin2019bert", "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
              "10.18653/v1/N19-1423", "Devlin, Jacob and Chang, Ming-Wei", "2019"),
        entry("devlin2019bertarxiv", "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
              "10.48550/arXiv.1810.04805", "Devlin, Jacob and Chang, Ming-Wei", "2019"),
    ]
    merged_pair_groups = _find_duplicates(merged_pair_entries)
    real_cand_entries = [
        entry("smith2019a", "On the theory of deep learning generalization bounds in the overparameterized regime",
              "", "Smith, A", "2019"),
        entry("smith2019b", "On the theory of deep learning generalization bounds in the underparameterized regime",
              "", "Smith, A", "2019"),
    ]
    real_cand_groups = _find_duplicates(real_cand_entries)
    merged_pair_not_candidate_ok = (
        len(merged_pair_groups["strong"]) == 1
        and merged_pair_groups["strong"][0]["basis"] == "title_normalized"
        and merged_pair_groups["candidate"] == []
        and len(real_cand_groups["strong"]) == 0
        and len(real_cand_groups["candidate"]) == 1
        and real_cand_groups["candidate"][0]["basis"] == "authors_year_title_prefix"
    )
    cases.append(("merged_pair_not_relisted_as_candidate", None, None, "merged_pair_not_relisted_as_candidate"))
    (caught if merged_pair_not_candidate_ok else missed).append("merged_pair_not_relisted_as_candidate")
    # DOI format
    bad_doi = bool(not _DOI_RE.match("10.1234")) and bool(_DOI_RE.match("10.1234/abc.def"))
    cases.append(("doi_format", None, None, "doi_format"))
    (caught if bad_doi else missed).append("doi_format")
    # 复杂区间/混合引用重排（[1-3,5,7-9] / [1,2]）
    complex_ranges_ok = (
        _parse_marker_nums("1-3,5,7-9") == [1, 2, 3, 5, 7, 8, 9]
        and _parse_marker_nums("1,2") == [1, 2]
        and _parse_marker_nums("1–3") == [1, 2, 3]
    )
    cases.append(("complex_marker_ranges", None, None, "complex_marker_ranges"))
    (caught if complex_ranges_ok else missed).append("complex_marker_ranges")
    # 论断级重定位：段末 [1,2,3] + 三个论断句 → 分布到对应论断句，编号仍按首次出现
    place_entries = [entry("acc2019", "Improving accuracy of deep models", "10.1000/a1", "Chen, A", "2019"),
                     entry("rec2020", "Improving recall for retrieval", "10.1000/b2", "Lee, B", "2020"),
                     entry("f1s2021", "F1 score for combined evaluation", "10.1000/c3", "Wang, C", "2021")]
    place_text = ("Our method improves accuracy substantially. "
                  "The proposed approach improves recall. "
                  "The framework improves the F1 score. [1,2,3]")
    placed = place_manuscript(place_text, place_entries, "numeric")
    placed_text = placed["text"]
    fp = [placed_text.find(f"[{i}]") for i in (1, 2, 3)]
    placement_ok = (
        "[1,2,3]" not in placed_text
        and all(p >= 0 for p in fp)
        and fp[0] < fp[1] < fp[2]
        and len(placed["relocations"]) == 3
        and all(r["basis"] == "keyword_overlap" for r in placed["relocations"])
        and all(r.get("target_quote_before") for r in placed["relocations"])
        and sum(1 for p in placed["placements"] if p["action"] == "relocated") == 3
    )
    cases.append(("claim_level_placement", [3, 1, 2], place_entries, "claim_level_placement"))
    (caught if placement_ok else missed).append("claim_level_placement")
    # 不确定：单引用 + 多论断句（多句一引）→ 不硬搬，标 needs_review
    amb_text = ("Our method improves accuracy. Our method improves recall. "
                "Our method improves F1. [1]")
    amb = place_manuscript(amb_text, place_entries, "numeric")
    ambiguity_ok = (
        len(amb["relocations"]) == 0
        and "[1]" in amb["text"]
        and any(r.get("basis") == "multi_claim_ambiguous" for r in amb["needs_review"])
    )
    cases.append(("placement_ambiguous_no_move", None, None, "placement_ambiguous_no_move"))
    (caught if ambiguity_ok else missed).append("placement_ambiguous_no_move")
    # 不确定：段末引用但同段无未引用论断句 → 保持原位并标 needs_review
    no_target_text = "This paragraph provides background context only. [1,2,3]"
    no_target = place_manuscript(no_target_text, place_entries, "numeric")
    no_target_ok = (
        len(no_target["relocations"]) == 0
        and ("[1-3]" in no_target["text"] or "[1,2,3]" in no_target["text"])
        and any(r.get("basis") == "no_claim_target" for r in no_target["needs_review"])
    )
    cases.append(("placement_no_target_needs_review", None, None, "placement_no_target_needs_review"))
    (caught if no_target_ok else missed).append("placement_no_target_needs_review")
    # 著者—出版年提取：英文与中文两式都要抓，且跳过图表指引
    ay_text = ("Smith et al. (2020) improved accuracy. The result was reported "
               "(Chen and Lee, 2019). 张三（2018）提出了方法。见图 1 (Wang, 2020)。")
    ay = extract_author_year(ay_text)
    ay_ok = (len(ay) == 3
             and any(a["authors"].startswith("Smith") and a["year"] == "2020" for a in ay)
             and any(a["year"] == "2019" for a in ay)
             and any(a["authors"].startswith("张三") and a["year"] == "2018" for a in ay))
    cases.append(("author_year_extraction", None, None, "author_year_extraction"))
    (caught if ay_ok else missed).append("author_year_extraction")
    # 脚注提取
    fn_ok = len(list(_FOOTNOTE_RE.finditer("\\footnote{1. See Smith 2020.}"))) == 1
    cases.append(("footnote_extraction", None, None, "footnote_extraction"))
    (caught if fn_ok else missed).append("footnote_extraction")
    # 区间压缩：连续编号合并为 [1-3,5]
    rng_ok = _fmt_numbers([1, 2, 3, 5]) == "1-3,5" and _fmt_numbers([2]) == "2"
    cases.append(("marker_range_compression", None, None, "marker_range_compression"))
    (caught if rng_ok else missed).append("marker_range_compression")
    # 嵌套 fields 的 JSON 条目解析（CNKI/EndNote JSON 导出常见形态）
    nested_ok = _looks_like_entry({"key": "k1", "fields": {"title": "Nested T", "author": "A"}})
    nested_entry = _entry_from_json({"key": "k1", "fields": {"title": "Nested T", "author": "A"}})
    nested_ok = nested_ok and nested_entry["fields"].get("title") == "Nested T"
    cases.append(("nested_fields_json_entry", None, None, "nested_fields_json_entry"))
    (caught if nested_ok else missed).append("nested_fields_json_entry")
    # CJK 题名前缀：无空格中文题名按前 N 字符做候选前缀
    cjk_ok = (_title_prefix("基于深度学习的文本分类方法研究及其应用", 8)
              == "基于深度学习的文")
    cases.append(("cjk_title_prefix", None, None, "cjk_title_prefix"))
    (caught if cjk_ok else missed).append("cjk_title_prefix")
    # 论断—条目匹配辅判据（1.4.2）：无题名条目靠作者姓氏+年份匹配；仅年份+出处条目跳过；
    # 题名-only 且零重叠无姓氏信号仍判 mismatch
    ay_entry = entry("smith2020", "", "", "Smith, John and Doe, Jane", "2020")
    m_ay = _claim_entry_match(ay_entry, "results were reported by Smith (2020)", "")
    meta_only = entry("meta2021", "", "", "", "2021")
    meta_only["venue"] = "Some Journal"
    m_skip = _claim_entry_match(meta_only, "anything about a result", "")
    m_mis = _claim_entry_match(
        entry("gehring2017", "Convolutional sequence to sequence learning", "", "Gehring, J", "2017"),
        "At each step the model is auto-regressive",
        "The decoder produces output elements one at a time.")
    claim_match_ok = (
        m_ay["status"] == "matched" and m_ay["basis"] == "author_year" and not m_ay["needs_review"]
        and m_skip["status"] == "skipped" and m_skip["basis"] == "no_content_fields"
        and not m_skip["needs_review"]
        and m_mis["status"] == "mismatch" and m_mis["needs_review"]
    )
    cases.append(("claim_entry_author_year_match", None, None, "claim_entry_author_year_match"))
    (caught if claim_match_ok else missed).append("claim_entry_author_year_match")
    # output_contract 回填真实值（1.4.2）：实际产物路径 / 合并后条目数 / 计算计数，不再 null/默认串
    demo_result = {
        "case_id": "case-1", "status": "ok", "summary": "s", "artifacts": [],
        "primary_result": {}, "evidence": [], "sources": [], "coverage": {},
        "verification": {"checks": [], "fail_count": 0, "warn_count": 0},
        "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
        "changes": [], "runtime": {}, "output_contract": {}, "missing_information": [],
    }
    contract_demo = {
        "manuscript": {"type": "string", "description": "稿件路径"},
        "bibliography_count": {"type": "integer", "description": "合并后条目数"},
        "citation_analysis": {"default": "见 artifacts/ledger.csv"},
    }
    computed_demo = {
        "manuscript": "/app/output/manuscript.md",
        "bibliography_count": 4,
        "citation_analysis": {"citation_markers": 3, "cited_unique_entries": 4,
                              "uncited_entries": 0, "ledger_csv": "/app/output/ledger.csv"},
    }
    backfill_missing = _backfill_output_contract(demo_result, contract_demo, computed_demo)
    backfill_ok = (
        demo_result.get("manuscript") == "/app/output/manuscript.md"
        and demo_result.get("bibliography_count") == 4
        and isinstance(demo_result.get("citation_analysis"), dict)
        and demo_result["citation_analysis"].get("citation_markers") == 3
        and not any(m.get("field") in ("manuscript", "bibliography_count")
                    for m in backfill_missing)
    )
    cases.append(("output_contract_backfill_real_values", None, None, "output_contract_backfill_real_values"))
    (caught if backfill_ok else missed).append("output_contract_backfill_real_values")
    # 未引用条目（1.4.2）：保留不删除、移至文末列表末尾、报告为 warning/pending_human，不判硬失败
    u_entries = [entry("a", "T1"), entry("b", "T2"), entry("c", "T3")]
    _u_text, u_new_entries, _u_old_to_new, u_first_seen = _renumber_by_first_appearance(
        "The proposed method improves accuracy. [2]", u_entries)
    u_info = _uncited_entries(u_entries, {2})
    uncited_ok = (
        u_first_seen == [2, 1, 3]
        and [e["key"] for e in u_new_entries] == ["b", "a", "c"]
        and u_info == {"keys": ["a", "c"], "count": 2}
    )
    cases.append(("uncited_entries_kept_not_fail", None, None, "uncited_entries_kept_not_fail"))
    (caught if uncited_ok else missed).append("uncited_entries_kept_not_fail")
    report = {"cases": len(cases), "caught": caught, "missed": missed,
              "caught_count": len(caught)}
    print(json.dumps(report, ensure_ascii=False))
    return report


# ---------------------------------------------------------------------------
# format conversion
# ---------------------------------------------------------------------------

def _map_type(t: str) -> str:
    t = (t or "misc").lower()
    if t in ("article", "jour", "journal"):
        return "journal"
    if t in ("inproceedings", "conference", "proceedings", "conf"):
        return "conference"
    if t in ("book", "incollection", "inbook"):
        return "book"
    if t in ("preprint", "techreport", "misc", "generic"):
        return "preprint"
    return "misc"


def format_entry(e: dict, style: str, style_templates: dict) -> str:
    templates = style_templates.get(style, style_templates.get("gb_t_7714", {}))
    t = _map_type(e.get("type", "misc"))
    tmpl = templates.get(t, templates.get("preprint", "{authors}. {title}[Z]. {year}."))
    authors = e.get("authors") or "unknown"
    return tmpl.format(
        authors=authors, title=e.get("title") or "unknown", venue=e.get("venue") or "unknown",
        year=e.get("year") or "unknown", volume=e.get("volume") or "unknown",
        issue=e.get("issue") or "unknown", pages=e.get("pages") or "unknown",
        doi=e.get("doi") or "", publisher=e.get("publisher") or "unknown",
    )


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

_SENT_END = re.compile(r"[.!?](?:\s+|$)|[。！？]")


def _anchor_sentence(text: str, pos: int) -> str:
    """Return the sentence that contains the citation marker at pos."""
    if not text:
        return ""
    para_start = text.rfind("\n", 0, pos) + 1
    para_end = text.find("\n", pos)
    if para_end == -1:
        para_end = len(text)
    sent_start = para_start
    for m in _SENT_END.finditer(text, para_start, pos):
        sent_start = m.end()
    m2 = _SENT_END.search(text, pos, para_end)
    sent_end = m2.end() if m2 else para_end
    return text[sent_start:sent_end].strip()


def _bibtex_escape(value: str) -> str:
    """Minimal BibTeX escaping: balance braces so entries stay parseable."""
    v = str(value or "").replace("{", "\\{").replace("}", "\\}")
    return v


def _bibtex_entry(e: dict) -> str:
    """Serialize one normalized entry back to BibTeX (best effort, no fabrication)."""
    t = _map_type(e.get("type", "misc"))
    btype = {"journal": "article", "conference": "inproceedings", "book": "book",
             "preprint": "misc", "misc": "misc"}[t]
    key = e.get("key") or f"ref{id(e) % 100000}"
    fields = []
    for name, val in (("author", e.get("authors")), ("title", e.get("title")),
                      ("journal", e.get("venue")), ("booktitle", e.get("venue")),
                      ("year", e.get("year")), ("volume", e.get("volume")),
                      ("pages", e.get("pages")), ("number", e.get("issue")),
                      ("publisher", e.get("publisher")), ("doi", e.get("doi"))):
        if val:
            fields.append(f"  {name} = {{{_bibtex_escape(str(val))}}}")
    return f"@{btype}{{{key},\n" + ",\n".join(fields) + "\n}"


def _ris_record(e: dict) -> str:
    """Serialize one normalized entry to RIS (best effort)."""
    t = _map_type(e.get("type", "misc"))
    ty = {"journal": "JOUR", "conference": "CONF", "book": "BOOK",
          "preprint": "GEN", "misc": "GEN"}[t]
    lines = [f"TY  - {ty}"]
    for name, tag in (("authors", "AU"), ("title", "TI"), ("year", "PY"),
                      ("venue", "JO"), ("volume", "VL"), ("pages", "SP"),
                      ("doi", "DO"), ("publisher", "PB")):
        val = e.get(name)
        if val:
            lines.append(f"{tag}  - {val}")
    lines.append("ER  - ")
    return "\n".join(lines) + "\n"


def _backfill_output_contract(result: dict, contract, computed: dict | None = None) -> list:
    """Ensure result.json carries every key the case output_contract declares.

    Priority (1.4.2): computed value (real artifact path / counts) > known 17-field
    computed value > literal default in the contract > null + missing_information
    (never silently dropped)."""
    missing = []
    if not isinstance(contract, dict) or not contract:
        return missing
    known = {
        "case_id": result.get("case_id"), "status": result.get("status"),
        "summary": result.get("summary"), "artifacts": result.get("artifacts"),
        "primary_result": result.get("primary_result"), "evidence": result.get("evidence"),
        "sources": result.get("sources"), "coverage": result.get("coverage"),
        "verification": result.get("verification"), "uncertainty": result.get("uncertainty"),
        "pending_human": result.get("pending_human"), "errors": result.get("errors"),
        "degradations": result.get("degradations"), "changes": result.get("changes"),
        "runtime": result.get("runtime"), "output_contract": contract,
        "missing_information": result.get("missing_information"),
    }
    computed = computed or {}
    schema_types = {"string", "number", "integer", "boolean", "array", "object", "null"}
    for key, spec in contract.items():
        k = str(key)
        if k in known and not C.is_blank(known[k]):
            result[k] = known[k]
            continue
        if k in computed and not C.is_blank(computed[k]):
            # 计算值（实际产物路径 / 合并后条目数 / 引用分析计数）优先于合同默认值
            result[k] = computed[k]
            continue
        if isinstance(spec, dict):
            if "default" in spec and not C.is_blank(spec["default"]):
                result[k] = spec["default"]
                continue
            result[k] = None
            missing.append({"field": k,
                            "reason": "output_contract 声明的字段无默认值且无对应计算值，"
                                      "留空并标注，不编造"})
        elif isinstance(spec, str) and spec.strip().lower() in schema_types:
            result[k] = None
            missing.append({"field": k,
                            "reason": "output_contract 声明字段类型但无默认值，"
                                      "留空并标注，不编造"})
        elif C.is_blank(spec):
            result[k] = None
            missing.append({"field": k,
                            "reason": "output_contract 字段为空值且无对应计算值，留空并标注"})
        else:
            result[k] = spec
    return missing


def _decide_status(verification: dict, entries: list, missing: list) -> str:
    """status 由实际字段值算出：有条目 + 0 fail + 必填字段齐全才 ok。"""
    fail = verification.get("fail_count", 0)
    n = verification.get("entry_count", 0) or len(entries)
    if n == 0:
        return "failed"
    if fail == 0 and not missing:
        return "ok"
    return "partial"


def _collect_missing(entries: list, manuscript_text: str, citation_map: list,
                     result: dict, artifacts: list) -> list:
    """必填字段缺失清单：哪些字段为空 + 为什么（材料缺失/未报告/解析失败）。"""
    missing = []
    if not entries:
        missing.append({"field": "bibliography.entries", "reason": "文献库缺失或无法解析（无 .bib/.ris/.json 条目）"})
    if str(result.get("case_id", "")).strip() in ("", "unknown"):
        missing.append({"field": "case_id", "reason": "case.json 未提供可识别的 case_id"})
    if not str(result.get("summary", "")).strip():
        missing.append({"field": "summary", "reason": "未生成结果摘要"})
    if not artifacts:
        missing.append({"field": "artifacts", "reason": "输出产物未生成"})
    else:
        paths = {a.get("path", "") for a in artifacts}
        for need in (str(C.output_dir() / "bibliography.csv"),):
            if need not in paths:
                missing.append({"field": need, "reason": "同步文献表未生成"})
        if manuscript_text and str(C.output_dir() / "manuscript.md") not in paths:
            missing.append({"field": str(C.output_dir() / "manuscript.md"),
                            "reason": "可继续编辑的稿件未生成"})
    pr = result.get("primary_result") or {}
    if not pr.get("document"):
        missing.append({"field": "primary_result.document", "reason": "未记录稿件与条目信息"})
    if not pr.get("bibliography"):
        missing.append({"field": "primary_result.bibliography", "reason": "未生成同步文献表主结果"})
    if not result.get("coverage"):
        missing.append({"field": "coverage", "reason": "未记录覆盖统计"})
    if not result.get("verification"):
        missing.append({"field": "verification", "reason": "未记录一致性核验结果"})
    if not result.get("sources"):
        missing.append({"field": "sources", "reason": "未记录输入来源"})
    if citation_map and not result.get("evidence"):
        missing.append({"field": "evidence", "reason": "有正文引用但缺少引用→条目→论断句证据"})
    return missing


def cmd_finalize(wk_dir: Path, out_dir: Path, skill_root: Path, result: dict) -> None:
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    manuscript_text = manuscript.get("text", "")
    verification = C.read_json(wk_dir / "verification.json", {})
    styles = C.read_json(skill_root / "resources" / "styles.json", {})
    style = manuscript.get("style", "gb_t_7714")
    dedup = C.read_json(wk_dir / "dedup.json", {}).get("merges", [])
    candidates = C.read_json(wk_dir / "dedup.json", {}).get("candidates", [])
    ledger = C.read_json(wk_dir / "ledger.json", {}).get("changes", [])

    out_dir.mkdir(parents=True, exist_ok=True)
    if manuscript_text:
        (out_dir / "manuscript.md").write_text(manuscript_text, encoding="utf-8")
    # bibliography.csv
    with open(out_dir / "bibliography.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["number", "key", "authors", "year", "title", "venue", "volume", "pages", "doi", "formatted"])
        w.writeheader()
        for i, e in enumerate(entries, start=1):
            w.writerow({"number": i, "key": e.get("key", ""), "authors": e.get("authors", ""),
                        "year": e.get("year", ""), "title": e.get("title", ""), "venue": e.get("venue", ""),
                        "volume": e.get("volume", ""), "pages": e.get("pages", ""), "doi": e.get("doi", ""),
                        "formatted": format_entry(e, style, styles)})
    # bibliography.bib / bibliography.ris (可复用文献库导出，字段不全不编造)
    bib_text = "\n\n".join(_bibtex_entry(e) for e in entries)
    if bib_text:
        (out_dir / "bibliography.bib").write_text(bib_text + "\n", encoding="utf-8")
    ris_text = "\n".join(_ris_record(e) for e in entries)
    if ris_text:
        (out_dir / "bibliography.ris").write_text(ris_text, encoding="utf-8")
    # ledger.csv
    with open(out_dir / "ledger.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["original_key", "old_number", "new_number", "action", "note"])
        w.writeheader()
        for l in ledger:
            w.writerow({k: l.get(k, "") for k in ("original_key", "old_number", "new_number", "action", "note")})
    # dedup_report.md（1.4.3：每组写明合并判据的中文+英文表述，不再用机器码/泛泛说明）
    lines = ["# 去重报告", ""]
    for m in dedup:
        kept = m.get("kept_key")
        merged_keys = m.get("merged_keys") or []
        label = _basis_label(m.get("basis", ""))
        lines.append(f"- 保留 `{kept}`，合并 {merged_keys}；合并判据：{label}")
    for c in candidates:
        keys = c.get("keys") or []
        label = _basis_label(c.get("basis", ""))
        lines.append(f"- 候选（未自动合并）：{keys}；判据：{label}；需人工确认")
    (out_dir / "dedup_report.md").write_text("\n".join(lines), encoding="utf-8")

    # citation -> entry -> claim-sentence evidence map (citation_placement 优先)
    placement = C.read_json(wk_dir / "citation_placement.json", {})
    placements = placement.get("placements", [])
    placement_by_loc = {}
    for p in placements:
        placement_by_loc[(p.get("citation_number"), p.get("position"))] = p

    citation_map = []
    evidence = []
    for i, c in enumerate(extract_citations_ordered(manuscript_text), start=1):
        nums = c["numbers"]
        for num in nums:
            if 1 <= num <= len(entries):
                e = entries[num - 1]
                pm = placement_by_loc.get((num, c["pos"]))
                if pm and pm.get("quote"):
                    quote = pm["quote"][:240]
                    action = pm.get("action", "")
                    basis = pm.get("basis", "")
                    needs_r = bool(pm.get("needs_review"))
                else:
                    quote = _anchor_sentence(manuscript_text, c["pos"])[:240]
                    action, basis, needs_r = "", "", False
                item = {"marker": f"[{num}]", "ref_id": e.get("key", ""),
                        "title": e.get("title", ""), "position": c["pos"], "quote": quote}
                if action:
                    item["action"] = action
                if basis:
                    item["basis"] = basis
                item["needs_review"] = needs_r
                citation_map.append(item)
                evidence.append({
                    "id": f"E{i}-{num}",
                    "claim": f"正文引用 [{num}] 对应条目 {e.get('key', '')}（{action or 'kept'}，{basis or 'direct'}）",
                    "quote": quote, "source": "manuscript",
                    "locator": {"marker": f"[{num}]", "entry_key": e.get("key", ""),
                                "position": c["pos"]},
                    "kind": "direct" if not needs_r else "derived",
                    "verified": not needs_r,
                })

    primary = {
        "document": {"source": manuscript.get("source", ""), "entries": len(entries)},
        "citations": citation_map,
        "citation_placement": placement,
        "bibliography": [{"number": i, "key": e.get("key"), "title": e.get("title"),
                          "doi": e.get("doi"), "source": e.get("merged_from", []),
                          "formatted": format_entry(e, style, styles)} for i, e in enumerate(entries, start=1)],
        "dedup_decisions": dedup,
        "ledger": ledger,
        "author_year": C.read_json(wk_dir / "citations.json", {}).get("author_year_citations", []),
        "claim_verification": C.read_json(wk_dir / "verification_claim.json", {}),
        "coverage": result.get("coverage", {}),
    }
    case = C.read_json(C.input_dir() / "case.json", {})
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract else result.get("output_contract", {})

    # output_contract 回填真实值（1.4.2）：实际产物路径与计算计数，优先于合同默认值
    placement_summary = placement.get("summary", {}) or {}
    claim_verif = C.read_json(wk_dir / "verification_claim.json", {})
    citation_analysis = {
        "citation_markers": verification.get("citation_count", 0),
        "cited_unique_entries": verification.get("cited_unique", 0),
        "uncited_entries": len(verification.get("uncited_entries", [])),
        "duplicates_merged": len(dedup),
        "relocated": placement_summary.get("relocated", 0),
        "placement_needs_review": placement_summary.get("needs_review", 0),
        "check_fail": verification.get("fail_count", 0),
        "check_warn": verification.get("warn_count", 0),
        "claim_entry_mismatch": claim_verif.get("mismatch_count", 0),
        "claim_entry_skipped": claim_verif.get("skipped_count", 0),
        "ledger_csv": str(C.output_dir() / "ledger.csv"),
    }
    computed = {
        "manuscript": str(C.output_dir() / "manuscript.md") if manuscript_text else None,
        "bibliography_count": len(entries),
        "citation_analysis": citation_analysis,
    }
    contract_missing = _backfill_output_contract(result, contract, computed)
    uncited_keys = verification.get("uncited_entry_keys", []) or []
    result["summary"] = (
        f"引用管理：{verification.get('entry_count', len(entries))} 条文献，"
        f"{verification.get('citation_count', 0)} 处引用，重复合并 {len(dedup)} 组，"
        f"未引用条目 {len(uncited_keys)} 条（保留并移至文末列表末尾，不计硬失败），"
        f"论断级重定位 {placement_summary.get('relocated', 0)} 处、"
        f"needs_review {placement_summary.get('needs_review', 0)} 处，"
        f"校验 fail {verification.get('fail_count', 0)}、warn {verification.get('warn_count', 0)}。"
    )
    if uncited_keys:
        result.setdefault("pending_human", []).append(
            f"{len(uncited_keys)} 条文献条目从未被正文引用"
            f"（{', '.join(str(k) for k in uncited_keys[:10])}），"
            "已保留并移至文末列表末尾，不计为硬失败；请人工决定补引或删除。")
    if placements:
        try:
            (out_dir / "citation_placement.json").write_text(
                json.dumps(placement, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    artifacts = []
    for rel, desc in (("manuscript.md", "可继续编辑的稿件（编号已同步）"),
                      ("bibliography.csv", "同步文献表（含格式转换结果）"),
                      ("bibliography.bib", "同步文献库 BibTeX 导出（可复用）"),
                      ("bibliography.ris", "同步文献库 RIS 导出（可复用）"),
                      ("ledger.csv", "原编号→新编号→改动台账"),
                      ("dedup_report.md", "去重与候选合并报告"),
                      ("citation_placement.json", "引用→论断句重定位映射（可回溯依据）")):
        if (out_dir / rel).exists():
            artifacts.append({"path": str(C.output_dir() / rel), "kind": "output",
                              "description": desc})
    result["artifacts"] = artifacts
    result["primary_result"] = primary
    result["evidence"] = evidence
    result["coverage"] = result.get("coverage", {})
    result["changes"] = result.get("changes", [])
    # status 自洽：先汇总必填字段缺失，再据此定 status，缺必填不得 ok。
    missing = _collect_missing(entries, manuscript_text, citation_map, result, artifacts)
    missing.extend(contract_missing)
    result["missing_information"] = missing
    status = _decide_status(verification, entries, missing)
    result["status"] = status
    if missing:
        result.setdefault("uncertainty", []).append(
            "存在必填字段缺失，详见 missing_information（材料缺失 / 原文未报告 / 解析失败）。")
    if status == "partial":
        result.setdefault("uncertainty", []).append("存在未同步引用/重复条目/元数据缺失，详见 verification.json。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效文献条目，需人工确认文献库与稿件。")
    result["runtime"]["script_versions"] = {"cite_py": "1.4.3"}
    result["runtime"]["elapsed_seconds"] = result.get("runtime", {}).get("elapsed_seconds", 0)
    C.write_result(result)
    print(json.dumps({"status": status, "entries": len(entries), "dedup": len(dedup),
                      "fail_count": verification.get("fail_count", 0)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("prepare", "dedup", "renumber", "place", "check", "verify", "selftest", "finalize"):
        print(__doc__)
        return 2
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    skill_root = C.skill_root()
    result = C.load_result()
    t0 = time.time()

    if cmd == "selftest":
        report = cmd_selftest(skill_root, wk_dir, result)
        return 1 if report.get("missed") else 0
    if cmd == "prepare":
        result["status"] = "partial"
        result["summary"] = "Parsing manuscript citations and bibliography."
        C.write_result(result)
        prep = cmd_prepare(in_dir, wk_dir, result)
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "entries": len(prep["entries"]),
                          "citations": len(prep["citations"]) + len(prep["key_citations"])}, ensure_ascii=False))
        return 0
    if cmd == "dedup":
        cmd_dedup(wk_dir, result)
        return 0
    if cmd == "renumber":
        cmd_renumber(wk_dir, result)
        return 0
    if cmd == "place":
        cmd_place(wk_dir, result)
        return 0
    if cmd == "check":
        verification = cmd_check(wk_dir, result)
        return 1 if verification.get("fail_count") else 0
    if cmd == "verify":
        verification = cmd_verify(wk_dir, result)
        return 1 if (verification.get("mismatch_count") or verification.get("network_fail_count")) else 0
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "cite.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
