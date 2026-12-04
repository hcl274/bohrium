#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cite.py — 参考文献与引用管理：单脚本多子命令。

从稿件 + 文献库（BibTeX/RIS/JSON）出发，完成引用定位、去重、编号同步、格式转换与一致性核验，
交付可继续编辑的稿件与同步文献表。

子命令：
  prepare   读稿件 + 文献库，提取正文引用标记（按首次出现顺序）与文献条目，
             写 citations.json + bibliography.json + 早期 partial result
  dedup     按 DOI 相同 / 题名归一相同（且作者或年份一致）确定性合并重复条目（作者+年份+题名前缀仅作候选，
             不自动合并），写 dedup.json + 合并后的 bibliography.json
  renumber  事务式按正文首次出现顺序重排编号：重编号前对稿件算 base_sha256，
             逐条 old→new 映射经预期文本核验后一次性应用（禁连续全局替换防碰撞），
             再核验改写结果；失败非零退出且不写主稿。每次运行生成 before/after 审计快照
             work/citation_audit.json（+ 历史 citation_audit.jsonl），写
             manuscript.json + bibliography.json + ledger.json
  place     论断级引用重定位（脚本级）：识别「段末整段引用」与「无引用论断句」，
             按确定性规则（同句优先 / 关键词最近邻 / 位置兜底）把 [N] 落到具体论断句，
             随后按首次出现重排编号保证一致性；写 manuscript.json + bibliography.json
             + citation_placement.json + ledger.json（重定位在 renumber 之后执行）
  check     校验：每个 [N] 有对应条目、编号连续、无未合并重复、DOI 格式、元数据缺失标
             unknown、著者—出版年引用与条目一致；存在 fail 时退出码 1（便于 Harness 探测）
  verify    来源核验（对得上）：论断支持五档 direct/partial/background/contradicts/unverified
             + evidence_depth（metadata/abstract/fulltext，离线仅前两者），按
             「主体—条件—方法—方向/数值—适用范围」拆句核对；存在 contradicts 或网络核验失败
             时退出码 1；unverified 进 pending_human 不退出非零。
             可选 CrossRef DOI 三态核验（WEEKLY_ALLOW_NETWORK=1 时启用，8 秒超时）：
             解析成功且题名一致=verified、解析成功但题名不符=mismatch、解析失败=uncertainty，
             保留原始 DOI 字符串并记录字段级修正；失败自动降级离线并如实记录。
  anchor    计划式编辑锚点（可选）：为每个引用生成 quote+offset 锚点（work/anchor_map.json），
             --reapply 时在新稿中按 quote 重定位锚点并报告漂移（drift）清单
  insert    计划式编辑插入（可选）：python3 cite.py insert <anchor_id> <number>
             在锚点定位处零宽插入 [N]，锚点无法定位则退出码 1 且不改稿
  selftest  负例：编号缺条目/编号断裂/重复条目/重排顺序/去重合并/已合并对不再列为候选/DOI 格式/论断级重定位/
             著者-出版年提取/脚注提取/区间压缩/嵌套字段 JSON 解析/事务式重编号与碰撞检测/非引用数字排除/
             五档论断支持/DOI 三态/锚点防漂移/缩写句点句切分（et al. 正反例）/
             placement 决策与位置分离
  finalize  无条件组装 manuscript.md + bibliography.csv + bibliography.bib + ledger.csv
             + dedup_report.md + citation_placement.json + result.json（含 output_contract 回填）

用法：python3 cite.py prepare|dedup|renumber|place|anchor|insert|check|verify|selftest|finalize
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import _common as C

_VERSION = "1.6.1"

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
            k = j + 1
            val = []
            if open_ch == "{":
                # braced value: ends at the matching '}' accounting for nesting.
                depth = 0
                while k < n:
                    ch = body[k]
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        if depth == 0:
                            break
                        depth -= 1
                    val.append(ch)
                    k += 1
            else:
                # quoted value: ends at the first '"' outside a {...} group.
                # (open_ch == close_ch == '"', so a shared depth counter would treat
                # the closing quote as another opener and swallow the rest of the
                # entry; brace_depth keeps quotes inside titles like {BERT} intact.)
                brace_depth = 0
                while k < n:
                    ch = body[k]
                    if ch == "{":
                        brace_depth += 1
                    elif ch == "}":
                        if brace_depth > 0:
                            brace_depth -= 1
                    elif ch == '"' and brace_depth == 0:
                        break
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


def _normalize_entry_doi(raw) -> tuple:
    """DOI 三态语义的入口（1.5.0）：保留原始 DOI 字符串并记录字段级修正。

    Returns (doi, doi_raw, corrections)。只做确定性归一（去掉 https://doi.org/ 前缀），
    绝不编造 DOI；修正动作逐字段记录以便审计。
    """
    doi_raw = str(raw or "").strip()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi_raw, flags=re.IGNORECASE)
    doi = re.sub(r"^doi:\s*", "", doi, flags=re.IGNORECASE)
    doi = doi.strip()
    corrections = []
    if doi != doi_raw:
        corrections.append({"field": "doi", "from": doi_raw, "to": doi,
                            "action": "normalize_prefix_strip"})
    return doi, doi_raw, corrections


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
        e["authors"] = f.get("author", f.get("authors", f.get("au", f.get("editor", ""))))
        e["year"] = f.get("year", f.get("py", f.get("da", "")))
        e["title"] = f.get("title", f.get("ti", ""))
        e["venue"] = f.get("journal", f.get("booktitle", f.get("jo", f.get("t2", ""))))
        doi, doi_raw, doi_corrections = _normalize_entry_doi(f.get("doi", f.get("do", "")))
        e["doi"] = doi
        e["doi_raw"] = doi_raw
        e["doi_field_corrections"] = doi_corrections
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


# ---------------------------------------------------------------------------
# 非引用数字排除（non_citation_offsets，1.5.0）
# ---------------------------------------------------------------------------
#
# 「[7]」未必是引用：方程号/图表号/节号同样使用方括号数字（如 "equation [7]"、
# "见图 3 [7]"、"Table 2 [5]"）。把这些标记当引用会污染重编号与 check（越界/幻影编号）。
# 规则：标记前 28 字符窗口以「eq/equation/fig/figure/table/sec/sect/section/
# chapter/algorithm/appendix/式/图/表/节/章/例/方程/公式」+ 可选编号结尾时判为非引用；
# 全部被排除的标记记录在 citations.json 的 non_citation_offsets（含原文位置），供人工复核。

_NON_CITATION_PRE_RE = re.compile(
    r"(?:(?:\b(?:eq|eqn|equation|fig|figs?|figure|figures?|table|tables?|tab|sec|"
    r"sect|section|sections?|chapter|algorithm|appendix)\b"
    r"|(?<![\u4e00-\u9fff])(?:式|图|表|节|章|例)|(?:方程|公式))"
    r"\s*\.?\s*\d*[，,;:：]?\s*)$",
    re.IGNORECASE,
)

_NON_CITATION_WINDOW = 28


def _is_non_citation_marker(text: str, pos: int) -> bool:
    """True when the [N] marker at pos is an equation/figure/table/section number,
    not a bibliography citation."""
    pre = (text or "")[max(0, pos - _NON_CITATION_WINDOW):pos]
    return bool(_NON_CITATION_PRE_RE.search(pre))


def extract_non_citation_markers(text: str) -> list:
    """Return [{marker, inner, pos}] for [N]-shaped markers that are NOT citations
    (equation/figure/table/section numbers)."""
    out = []
    for m in _NUM_CITE_RE.finditer(text or ""):
        if _is_non_citation_marker(text, m.start()):
            out.append({"marker": m.group(0), "inner": m.group(1), "pos": m.start()})
    return out


def extract_citations_ordered(text: str, skip_non_citations: bool = False) -> list:
    """Return list of {marker, numbers, pos, old_numbers} in order of first appearance.

    skip_non_citations=True 时排除方程号/图表号等非引用方括号数字（1.5.0）；
    被排除的标记另见 extract_non_citation_markers()。
    """
    out = []
    for m in _NUM_CITE_RE.finditer(text or ""):
        if skip_non_citations and _is_non_citation_marker(text, m.start()):
            continue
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
    citations = extract_citations_ordered(text, skip_non_citations=True) if text else []
    non_citations = extract_non_citation_markers(text) if text else []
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
        "non_citation_offsets": non_citations,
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
    """Return {'strong': [...], 'candidate': [...]} duplicate groups.

    1.5.5：题名归一相同不再是独立强判据。两条文献题名相同但作者归一不同且年份不同时，
    可能是恰好同名的不同文献（如随机搜索与模拟退火两篇同名论文），不自动合并，降级为候选
    待人工确认；只有题名归一相同且（作者归一相同或年份相同）才按题名强判据自动合并。
    """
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
    for doi, idxs in by_doi.items():
        idxs = sorted(set(idxs))
        if len(idxs) > 1 and tuple(idxs) not in seen:
            seen.add(tuple(idxs))
            strong_groups.append({"basis": "doi", "entry_indices": idxs,
                                  "keys": [entries[i].get("key") for i in idxs]})
    for title, idxs in by_title.items():
        idxs = sorted(set(idxs))
        if len(idxs) < 2 or tuple(idxs) in seen:
            continue
        compatible = True
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                ea, eb = entries[idxs[a]], entries[idxs[b]]
                same_authors = _norm_authors(ea.get("authors", "")) == _norm_authors(eb.get("authors", ""))
                same_year = bool(ea.get("year")) and bool(eb.get("year")) and ea.get("year") == eb.get("year")
                if not (same_authors or same_year):
                    compatible = False
                    break
            if not compatible:
                break
        if compatible:
            seen.add(tuple(idxs))
            strong_groups.append({"basis": "title_normalized", "entry_indices": idxs,
                                  "keys": [entries[i].get("key") for i in idxs]})
        else:
            # 同名不同文献：降级候选，不自动合并（1.5.5）。
            for a in range(len(idxs)):
                for b in range(a + 1, len(idxs)):
                    candidate_groups.append({"basis": "identical_title_conflict",
                                             "entry_indices": [idxs[a], idxs[b]],
                                             "keys": [entries[idxs[a]].get("key"), entries[idxs[b]].get("key")]})
    # candidate: authors + year + title prefix (same author, same year, similar title)
    # 1.4.3：强判据（DOI 相同 / 题名归一相同且作者或年份一致）已合并的条目对不再列为候选。
    strong_canon = list(range(len(entries)))
    for g in strong_groups:
        idxs = sorted(g["entry_indices"])
        keep = idxs[0]
        for idx in idxs:
            strong_canon[idx] = keep
    # 已被 DOI 强判据合并的同名冲突对不再重复列为候选。
    candidate_groups = [g for g in candidate_groups
                        if strong_canon[g["entry_indices"][0]] != strong_canon[g["entry_indices"][1]]]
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
    "title_normalized": "题名归一化后完全相同且作者或年份一致（identical normalized title with same authors or year）",
    "authors_year_title_prefix": "作者+年份+题名前缀相同（same author + year + title prefix）",
    "identical_title_conflict": "题名相同但作者与年份均不同（identical title but different authors and year）",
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
            f"{len(groups['candidate'])} 组候选重复未自动合并（作者+年份+题名前缀相同，或题名相同但作者与年份均不同），需人工确认是否同一文献。"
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


# ---------------------------------------------------------------------------
# 事务式编号更新（1.5.0）：base_sha256 + 预期文本核验 + 一次性应用 + before/after 审计
# ---------------------------------------------------------------------------
#
# 背景：连续全局替换（for old→new: text.replace("[old]","[new]")）会把上一轮替换
# 刚产生的新编号当作下一轮的替换对象，造成编号碰撞/错位（如 [5]→[1] 后又被 [1]→[3]
# 改写成 [3]）。1.5.0 起 renumber 改为事务式：
#   1. 对稿件算 base_sha256（before 快照锚点）；
#   2. 逐条 old→new 映射记录 (start, end, old_text, new_text)，应用前核验
#      text[start:end] == old_text（预期文本核验，防止错位）；
#   3. 检测编号碰撞：不同 canonical 条目的旧编号不得映射到同一新编号（合并组除外）；
#   4. 一次性（单遍）应用全部编辑（禁连续全局替换），应用后再核验每个新标记落在
#      预期偏移处；
#   5. 任一步失败：非零退出、不写主稿，citation_audit.json 记 aborted；
#   6. 成功：citation_audit.json 记 applied（before/after 标记快照 + 双哈希）。

def _sha256_hex(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _marker_snapshot(text: str) -> list:
    return [{"marker": m["marker"], "inner": m["inner"], "pos": m["pos"],
             "numbers": m["numbers"]}
            for m in extract_citations_ordered(text)]


def _detect_renumber_collisions(plan_edits: list, old_to_canonical: dict) -> list:
    """Detect old→new numbering collisions.

    Two old numbers may land on the same new number only when they are the same
    canonical entry (dedup merge); otherwise the mapping would silently corrupt
    numbering. Returns a list of human-readable problems (empty = ok).
    """
    problems = []
    new_to_olds = {}
    for e in plan_edits or []:
        for old, new in zip(e.get("old_numbers", []), e.get("new_numbers", [])):
            new_to_olds.setdefault(new, set()).add(old)
    for new, olds in sorted(new_to_olds.items()):
        if len(olds) < 2:
            continue
        canons = {old_to_canonical.get(o, o) for o in olds}
        if len(canons) > 1:
            problems.append(
                f"new_number {new} assigned to distinct canonical entries "
                f"(old numbers {sorted(olds)} map to canons {sorted(canons)})")
    return problems


def _apply_marker_edits_transactional(base_text: str, edits: list) -> tuple:
    """Apply citation-marker rewrites in one deterministic transactional pass.

    Guards:
      * every edit must match its expected old text at the recorded span;
      * edit spans must be disjoint;
      * edits are applied all-at-once (never sequential global replace);
      * after applying, each expected new marker must appear at its adjusted
        offset and the total marker count must be unchanged.
    Returns (ok, text, error); on failure the ORIGINAL text is returned untouched.
    """
    edits = list(edits or [])
    text = base_text or ""
    for e in edits:
        start, end = int(e["start"]), int(e["end"])
        if start < 0 or end > len(text) or start > end:
            return False, base_text, f"edit span out of range ({start}, {end})"
        if text[start:end] != e["old_text"]:
            found = text[start:end][:30]
            return False, base_text, (
                f"expected_text_mismatch at {start}: expected {e['old_text']!r}, "
                f"found {found!r}")
    ordered = sorted(edits, key=lambda e: e["start"])
    for a, b in zip(ordered, ordered[1:]):
        if b["start"] < a["end"]:
            return False, base_text, (
                f"overlapping edit spans at {a['start']} and {b['start']}")
    applied = text
    for e in reversed(ordered):
        applied = applied[:e["start"]] + e["new_text"] + applied[e["end"]:]
    delta = 0
    for e in ordered:
        start = e["start"] + delta
        if applied[start:start + len(e["new_text"])] != e["new_text"]:
            return False, base_text, f"post_apply_verification_failed at {start}"
        delta += len(e["new_text"]) - (e["end"] - e["start"])
    if len(_NUM_CITE_RE.findall(applied)) != len(_NUM_CITE_RE.findall(text)):
        return False, base_text, "marker_count_changed_during_apply"
    return True, applied, ""


def _write_renumber_audit(wk_dir: Path, status: str, base_text: str,
                          applied_text: str, edits: list, excluded: list,
                          extra: dict | None = None) -> dict:
    """Write the before/after audit snapshot (work/citation_audit.json + history)."""
    extra = extra or {}
    audit = {
        "command": "renumber",
        "version": _VERSION,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "status": status,
        "base_sha256": _sha256_hex(base_text),
        "after_sha256": _sha256_hex(applied_text) if status == "applied" else None,
        "collision_check": extra.get("collision_check", "ok"),
        "expected_text_check": "ok" if status == "applied" else {"error": extra.get("error", "")},
        "excluded_non_citations": excluded,
        "edits": edits,
        "before": {"marker_count": len(_NUM_CITE_RE.findall(base_text or "")),
                   "markers": _marker_snapshot(base_text or "")},
        "after": ({"marker_count": len(_NUM_CITE_RE.findall(applied_text or "")),
                   "markers": _marker_snapshot(applied_text or "")}
                  if status == "applied" else None),
    }
    C.write_json(wk_dir / "citation_audit.json", audit)
    try:
        with open(wk_dir / "citation_audit.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(audit, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return audit


def _renumber_routing(bib_data: dict, dedup_data: dict, entries: list) -> tuple:
    """Build old-number routing for renumber (1.5.1, extracted for testability).

    Returns (old_to_canonical, canon_to_merged, old_to_merged, already_final).

    * First pass (bibliography.json NOT yet renumbered/placed): the manuscript
      numbers refer to the ORIGINAL entry order (pre-dedup); route them through
      dedup.json's canonical_of so merged-away duplicates and the 1..N merge
      shift are handled (1.4.0 fix).
    * Later passes (bibliography.json carries "renumbered"/"placed"): the
      manuscript numbers refer to the CURRENT (final) list order; dedup.json's
      canonical_of is still the original index (and may be LONGER than the
      merged list), so re-routing through it maps numbers to the wrong entries
      (real regression: after insert of [29], renumber treated it as
      sohl2015deep instead of deng2009imagenet and silently swapped the list).
      Use identity mapping to current positions instead."""
    canonical_of = dedup_data.get("canonical_of", list(range(len(entries))))
    already_final = bool(bib_data.get("renumbered") or bib_data.get("placed"))
    if already_final:
        old_to_canonical = {old: old for old in range(1, len(entries) + 1)}
        canon_to_merged = dict(old_to_canonical)
        old_to_merged = dict(old_to_canonical)
        return old_to_canonical, canon_to_merged, old_to_merged, True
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
    return old_to_canonical, canon_to_merged, old_to_merged, False


def _first_seen_positions(text: str, old_to_canonical: dict, old_to_merged: dict,
                          n_entries: int) -> tuple:
    """First-appearance positions (1-based, merged list) derived from the CURRENT
    manuscript text (1.5.1).

    The manuscript text is the authoritative source of citation numbers; the
    citations.json snapshot goes stale after place/insert (its numbers still
    refer to the pre-renumber space), so renumber must not build first_seen
    from it — otherwise pos_to_new (stale space) and the edit plan (current
    space) disagree and numbering gets corrupted. Non-citation markers are
    skipped. Returns (first_seen, seen_positions)."""
    first_seen = []
    seen = set()
    for m in _NUM_CITE_RE.finditer(text or ""):
        if _is_non_citation_marker(text, m.start()):
            continue
        for old in _parse_marker_nums(m.group(1)):
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            if pos < 1 or pos > n_entries:
                continue
            if pos not in seen:
                seen.add(pos)
                first_seen.append(pos)
    return first_seen, seen


def cmd_renumber(wk_dir: Path, result: dict) -> dict:
    """事务式编号同步（1.5.0）：base_sha256 → 预期文本核验 → 碰撞检测 → 一次性应用
    → 应用后核验 → before/after 审计快照。失败非零退出且不写主稿。"""
    citations_data = C.read_json(wk_dir / "citations.json", {})
    citations = citations_data.get("citations", [])
    key_citations = citations_data.get("key_citations", [])
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    dedup_data = C.read_json(wk_dir / "dedup.json", {})
    canonical_of = dedup_data.get("canonical_of", list(range(len(entries))))
    original_keys = dedup_data.get("original_keys", [])
    manuscript_text = C.read_json(wk_dir / "manuscript.json", {}).get("text", "")
    base_source = "manuscript.json"
    if not manuscript_text:
        manuscript_text = (citations_data.get("manuscript") and
                           C.read_text(Path(citations_data["manuscript"]))) or ""
        base_source = "source_file"
    style = (C.read_json(wk_dir / "citations.json", {}).get("style")
             or C.read_json(wk_dir / "manuscript.json", {}).get("style")
             or "gb_t_7714")

    # old-number routing: first pass = original index; later passes = current list
    old_to_canonical, canon_to_merged, old_to_merged, already_final = \
        _renumber_routing(bib_data, dedup_data, entries)

    if key_citations and not citations:
        # --- author-key (LaTeX \cite{key}) path: reorder list, keep keys valid ---
        # 正文不做数值改写；审计快照记录 base_sha256 与顺序变化（无文本编辑）。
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
        _write_renumber_audit(wk_dir, "applied", manuscript_text, manuscript_text, [],
                              [], {"collision_check": "ok",
                                   "note": "author-key 路径不做正文数值改写，仅同步文末列表"})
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
        print(json.dumps({"ok": True, "key_citations": len(key_citations), "entries": len(ordered),
                          "missing_keys": sum(1 for m in marker_changes if m["action"] == "key_without_entry")},
                         ensure_ascii=False))
        return {"ok": True, "ledger": ledger, "entries": ordered, "canon_to_new": {}}

    # --- numeric [N] path: transactional rewrite ---
    # first_seen holds positions (1-based) in the MERGED entry list; old numbers are
    # routed through old_to_canonical -> canon_to_merged so dedup merges do not
    # desynchronise the numbering (pre-merge index != post-merge position).
    # 1.5.1：first_seen 一律从当前稿件正文（manuscript_text）的实际标记建立，不读
    # citations.json 旧快照（place/insert 后其编号空间已过期，会导致 pos_to_new
    # 与计划编辑的编号空间不一致、映射错位）。
    first_seen, seen = _first_seen_positions(
        manuscript_text, old_to_canonical, old_to_merged, len(entries))
    for pos in range(1, len(entries) + 1):
        if pos not in seen:
            first_seen.append(pos)
    pos_to_new = {pos: new for new, pos in enumerate(first_seen, start=1)}

    marker_changes = []
    plan_edits = []
    excluded = []
    for m in _NUM_CITE_RE.finditer(manuscript_text):
        if _is_non_citation_marker(manuscript_text, m.start()):
            # 方程号/图表号等非引用数字：不改写、不计数，审计中如实记录
            excluded.append({"marker": m.group(0), "pos": m.start(),
                             "reason": "non_citation_context (equation/figure/table/section reference)"})
            continue
        nums = _parse_marker_nums(m.group(1))
        new_nums = []
        seen_new = set()
        for old in nums:
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            if already_final and 1 <= old <= len(entries):
                old_key = entries[old - 1].get("key", f"idx{old}")
            else:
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
        plan_edits.append({"start": m.start(), "end": m.end(), "old_text": m.group(0),
                           "new_text": "[" + _fmt_numbers(new_nums) + "]",
                           "old_numbers": nums, "new_numbers": new_nums})

    base_sha = _sha256_hex(manuscript_text)
    collisions = _detect_renumber_collisions(plan_edits, old_to_canonical)
    ok, renumbered_text, error = _apply_marker_edits_transactional(manuscript_text, plan_edits)
    abort_reason = ""
    if collisions:
        ok = False
        abort_reason = "renumber_collision: " + "; ".join(collisions)
    elif error:
        abort_reason = error
    elif base_source == "manuscript.json":
        # 并发护栏：应用期间 work/manuscript.json 被外部改写则中止
        guard = C.read_json(wk_dir / "manuscript.json", {})
        if guard and guard.get("text") != manuscript_text:
            ok = False
            abort_reason = "manuscript.json changed during run (concurrent edit)"

    if not ok:
        # 事务中止：不写主稿（manuscript.json/bibliography.json/ledger.json 均不动）
        _write_renumber_audit(wk_dir, "aborted", manuscript_text, "", plan_edits, excluded,
                              {"error": abort_reason,
                               "collision_check": collisions or "ok"})
        C.record_error(result, f"renumber 事务式更新中止：{abort_reason}；主稿未写入", "renumber")
        result.setdefault("uncertainty", []).append(
            "编号同步事务中止，主稿保持原样，详见 work/citation_audit.json。")
        C.write_result(result)
        print(json.dumps({"ok": False, "error": abort_reason,
                          "edits_planned": len(plan_edits),
                          "base_sha256": base_sha[:16]}, ensure_ascii=False))
        return {"ok": False, "error": abort_reason, "ledger": [], "entries": entries,
                "canon_to_new": pos_to_new}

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
    _write_renumber_audit(wk_dir, "applied", manuscript_text, renumbered_text,
                          plan_edits, excluded, {"collision_check": "ok"})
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
    print(json.dumps({"ok": True, "cited": len(seen), "entries": len(ordered),
                      "markers_renumbered": len(marker_changes),
                      "reordered": len(entry_ledger),
                      "base_sha256": base_sha[:16],
                      "after_sha256": _sha256_hex(renumbered_text)[:16]},
                     ensure_ascii=False))
    return {"ok": True, "ledger": ledger, "entries": ordered, "canon_to_new": pos_to_new}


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


# 1.6.0：缩写句点表（大小写敏感）。SAFE 类（cf./e.g./i.e./vs./etc./Eq./Ref.）后随
# 大写词也常见（"e.g. AlexNet"、"vs. AlexNet"、"i.e. RGB"），恒不判句末；
# AMBI 类（et al./Fig./Sec./Sect./no.）后随大写才可能是真句末（"et al. We next..."），
# 后随 [/(/数字/小写词时是缩写句点，避免把 "Kolesnikov et al. [14]" 拆成裸尾引用。
_ABBREV_SAFE_DOTS = ("cf.", "e.g.", "i.e.", "vs.", "etc.", "Eq.", "Eqs.",
                     "Ref.", "Refs.")
_ABBREV_AMBI_DOTS = ("et al.", "Fig.", "Sec.", "Sect.", "no.", "No.", "Nos.")


def _abbrev_dot_kind(text: str, seg_start: int, dot_i: int, next_i: int, n: int):
    """Return 'safe'/'ambi' when the '.' at dot_i ends a known abbreviation token,
    else None. next_i 指向句点后的第一个非空白字符（可为 n 表示段落末尾）。"""
    tail = text[seg_start:dot_i + 1]
    for abbrev in _ABBREV_AMBI_DOTS:
        if tail.endswith(abbrev):
            return "ambi"
    for abbrev in _ABBREV_SAFE_DOTS:
        if tail.endswith(abbrev):
            return "safe"
    return None


def _is_abbrev_dot(text: str, seg_start: int, dot_i: int, next_i: int, n: int) -> bool:
    """True when the '.' at dot_i must NOT split: it is an abbreviation period.

    大小写敏感规则表 + 后随字符判据，避免误吞真句末：
    - SAFE 缩写（cf./e.g./i.e./vs./etc./Eq./Ref.）后随空白 + 词/数字/[/( → 不切；
    - AMBI 缩写（et al./Fig./Sec./Sect./no.）后随 [/(/数字/小写词 → 不切；
      后随大写词或段落末尾 → 是真句末，切分（"et al. We..."、"results in Fig."）。"""
    kind = _abbrev_dot_kind(text, seg_start, dot_i, next_i, n)
    if kind is None:
        return False
    if kind == "safe":
        return True
    if next_i >= n:
        return False  # 段末缩写句点按真句末处理，避免吞掉整段
    nxt = text[next_i]
    if nxt in "[(":
        return True
    if nxt.isdigit():
        return True
    return bool(nxt.islower())


def _split_paragraph_sentences(text: str, para_start: int) -> list:
    """Split one paragraph into sentence spans with absolute offsets.

    English sentences split after .!? followed by whitespace; CJK sentences split
    after 。！？ regardless of whitespace. A bare trailing "[1,2,3]" becomes its
    own sentence. Abbreviation periods ("et al.", "Fig.", "Eq.", "cf.", "e.g.",
    "i.e.", "vs.", "Sec.", "Sect.", "Ref.", "no." — case-sensitive, 1.6.0) are
    NOT sentence ends, so "Kolesnikov et al. [14]" stays one sentence.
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
                if ch == "." and _is_abbrev_dot(text, seg_start, i, j, n):
                    # 缩写句点不是句末：跳过空白继续扫描（1.6.0）
                    i = j
                    continue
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
    (new_text, new_entries, old_to_new, first_seen). Identity when already ordered.
    Non-citation bracketed numbers (equation/figure references) are excluded (1.5.0)."""
    markers = extract_citations_ordered(text, skip_non_citations=True)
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
        for pidx, para in enumerate(_split_paragraphs(text)):
            pstart, pend = para["start"], para["end"]
            markers = [m for m in _NUM_CITE_RE.finditer(text, pstart, pend)
                       if not _is_non_citation_marker(text, m.start())]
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
                        "paragraph": pidx,
                        "needs_review": True,
                    })
                continue
            if len(cites) == 1 and len(targets) > 1:
                needs_review.append({
                    "old_number": cites[0], "action": "kept_in_place",
                    "basis": "multi_claim_ambiguous",
                    "reason": f"单一引用 [{cites[0]}] 可能支撑 {len(targets)} 个论断句（多句一引），不硬搬",
                    "paragraph": pidx,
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
                        "paragraph": pidx,
                        "needs_review": True,
                    })
            for ti in range(len(targets)):
                if ti not in used_t:
                    needs_review.append({
                        "old_number": None, "action": "claim_left_uncited",
                        "basis": "no_citation_available",
                        "reason": "论断句缺少可用引用，保持未引用",
                        "sentence_quote": targets[ti]["text"][:160],
                        "paragraph": pidx,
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
    # 1.6.0：决策与位置分离——needs_review 决策按 (段落, old_number) 定位，只把
    # needs_review 标到触发该决策的那一处段末引用，不再按 old_number 传播到同一编号
    # 的全部 placement 记录（r4 遗留：1 条决策被传播成 7 处 placement 标记）。
    decisions_by_key = {
        (d.get("paragraph"), d.get("old_number")): d
        for d in needs_review
        if d.get("old_number") is not None and d.get("paragraph") is not None
    }
    new_to_old = {v: k for k, v in old_to_new.items()}
    for m in extract_citations_ordered(new_text, skip_non_citations=True):
        sent = _sentence_containing(new_text, m["pos"])
        quote = sent["text"][:240]
        pidx = new_text.count("\n", 0, m["pos"])
        for num in m["numbers"]:
            old = new_to_old.get(num, num)
            e = new_entries[num - 1] if 1 <= num <= len(new_entries) else {}
            rec = reloc_by_old.get(old)
            dec = decisions_by_key.get((pidx, old))
            if rec:
                action, basis, needs_r = "relocated", rec["basis"], bool(rec.get("needs_review"))
                reason = rec["reason"]
            elif dec is not None:
                action, basis = dec.get("action", "kept_in_place"), dec.get("basis", "")
                needs_r, reason = False, dec.get("reason", "")
                # 记录该编号在本段最后出现的位置：决策只在触发处标一次（位置分离）
                dec["_placed_at"] = max(dec.get("_placed_at", -1), m["pos"])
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
                "paragraph": pidx,
                "quote": quote, "needs_review": needs_r, "reason": reason,
            })
    # 决策与位置分离（1.6.0）：每个决策只把 needs_review 标到触发它的那一处
    # placement（该段该编号最后出现的标记）；其余同编号 placement 保持原位如实记录，
    # 不重复传播标记。summary 计数以决策列表为准（见 _placement_summary）。
    for key, dec in decisions_by_key.items():
        pos = dec.get("_placed_at")
        if pos is None:
            continue
        match = next((p for p in placements
                      if p.get("position") == pos
                      and p.get("old_number") == key[1]), None)
        if match is not None:
            match["needs_review"] = True
            for p in placements:
                if (p is not match and not p.get("needs_review")
                        and p.get("old_number") == key[1]
                        and p.get("paragraph") == key[0]
                        and p.get("action") != "relocated"):
                    p["reason"] = (p.get("reason", "")
                                   + "；同段同编号的 needs_review 决策已在其段末触发位置记录"
                                     "（决策与位置分离，1.6.0）")
    for d in needs_review:
        d.pop("_placed_at", None)
    return {"text": new_text, "entries": new_entries, "placements": placements,
            "relocations": relocations, "needs_review": needs_review,
            "old_to_new": old_to_new, "first_seen": first_seen}


def _placement_summary(placements: list, needs_review: list | None = None) -> dict:
    """needs_review 计数取决策列表长度（决策与位置分离，1.6.0），与 pending_human
    的决策数一致；未传决策列表时回退到按 placement 标记计数（向后兼容）。"""
    nr = len(needs_review) if needs_review is not None else sum(
        1 for p in placements if p.get("needs_review"))
    return {
        "total": len(placements),
        "relocated": sum(1 for p in placements if p.get("action") == "relocated"),
        "same_sentence": sum(1 for p in placements if p.get("action") == "same_sentence"),
        "kept_in_place": sum(1 for p in placements if p.get("action") == "kept_in_place"),
        "needs_review": nr,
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
            "summary": _placement_summary(placements, []),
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
        "summary": _placement_summary(res["placements"], res["needs_review"]),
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
# 计划式编辑（1.5.0）：anchor 定位防草稿漂移 + 新引用零宽插入
# ---------------------------------------------------------------------------
#
# 模型/外部工具改稿后，字符偏移全部失效（草稿漂移）。anchor 子命令为每个引用生成
# 「quote + 上下文」锚点（work/anchor_map.json）；--reapply 用 quote 在新稿中重定位
# 每个标记并报告无法定位的漂移锚点；insert 用锚点定位处做零宽插入（新引用 [N]），
# 锚点无法定位时退出码 1 且不改稿。插入/改稿后应重跑 renumber 恢复编号连续。

def _build_anchors(text: str) -> list:
    """Generate quote-based anchors for every numeric citation marker.

    The anchor quote is a distinctive context window around the marker (marker
    included) with the marker offset stored, so an edited draft can be re-located
    without relying on raw character offsets (防草稿漂移). quote_raw keeps the
    un-normalized window for exact raw-offset re-location; quote (normalized)
    is the fuzzy fallback."""
    anchors = []
    for i, m in enumerate(extract_citations_ordered(text, skip_non_citations=True)):
        win_start = max(0, m["pos"] - 70)
        win_end = min(len(text), m["pos"] + len(m["marker"]) + 50)
        window = text[win_start:win_end]
        sent = _sentence_containing(text, m["pos"])
        ins = _sentence_insert_pos(text, sent)
        anchors.append({
            "id": f"A{i:03d}",
            "kind": "numeric",
            "marker": m["marker"],
            "numbers": m["numbers"],
            "position": m["pos"],
            "sentence_start": sent["start"],
            "sentence_end": sent["end"],
            "quote": C.normalize_quote(window),
            "quote_raw": window,
            "marker_offset": m["pos"] - win_start,
            "insert_at": ins,
            "context": C.normalize_quote(
                text[max(0, m["pos"] - 24):m["pos"] + len(m["marker"]) + 24]),
        })
    return anchors


def _locate_anchor(text: str, anchor: dict) -> tuple:
    """Locate an anchor's marker in (possibly edited) text.

    Returns (position, located, reason). Drift-safe: first tries the raw window
    (exact raw offsets), then the normalized quote as a fuzzy fallback."""
    raw = anchor.get("quote_raw", "")
    if raw:
        pos = (text or "").find(raw)
        if pos != -1:
            marker_pos = pos + int(anchor.get("marker_offset", 0))
            if _NUM_CITE_RE.match(text or "", marker_pos):
                return marker_pos, True, "located"
    norm = C.normalize_quote(text or "")
    q = C.normalize_quote(anchor.get("quote", ""))
    if not q:
        return None, False, "empty anchor quote"
    pos = norm.find(q)
    if pos == -1:
        short = q[:80]
        pos = norm.find(short) if len(q) > 80 else -1
        if pos == -1:
            return None, False, "anchor quote not found (drafted away)"
        region = norm[pos:pos + 160]
        m = _NUM_CITE_RE.search(region)
        if not m:
            return None, False, "citation marker missing near anchor quote (drifted)"
        return pos + m.start(), True, "located(short_quote)"
    marker_pos = pos + int(anchor.get("marker_offset", 0))
    if marker_pos < len(norm) and _NUM_CITE_RE.match(norm, marker_pos):
        return marker_pos, True, "located(normalized)"
    m = _NUM_CITE_RE.search(norm, pos, pos + len(q))
    if not m:
        return None, False, "no citation marker near anchor quote (drifted)"
    return pos + m.start(), True, "located(normalized)"


def cmd_anchor(wk_dir: Path, result: dict, reapply: bool = False) -> dict:
    """Build anchor map (default) or --reapply: relocate anchors in current draft."""
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    text = manuscript.get("text", "")
    if not reapply:
        anchors = _build_anchors(text)
        payload = {"base_sha256": _sha256_hex(text), "anchors": anchors,
                   "note": "计划式编辑锚点：新引用零宽插入与重定位防漂移定位依据"}
        C.write_json(wk_dir / "anchor_map.json", payload)
        result.setdefault("coverage", {})["anchors"] = len(anchors)
        C.write_result(result)
        print(json.dumps({"ok": True, "anchors": len(anchors),
                          "base_sha256": payload["base_sha256"][:16]}, ensure_ascii=False))
        return {"ok": True, "anchors": len(anchors)}
    anchors = C.read_json(wk_dir / "anchor_map.json", {}).get("anchors", [])
    if not anchors:
        anchors = _build_anchors(text)
    located, drifted = [], []
    for a in anchors:
        pos, ok, reason = _locate_anchor(text, a)
        if ok:
            located.append({"id": a["id"], "position": pos, "reason": reason,
                            "anchor_position": a.get("position")})
        else:
            drifted.append({"id": a["id"], "marker": a.get("marker", ""),
                            "reason": reason, "anchor_position": a.get("position")})
    # refresh citations.json positions from the current draft
    cit = C.read_json(wk_dir / "citations.json", {})
    cit["citations"] = extract_citations_ordered(text, skip_non_citations=True)
    cit["non_citation_offsets"] = extract_non_citation_markers(text)
    C.write_json(wk_dir / "citations.json", cit)
    report = {"located": len(located), "drifted": drifted, "anchors": located}
    C.write_json(wk_dir / "anchor_report.json", report)
    if drifted:
        result.setdefault("pending_human", []).append(
            f"{len(drifted)} 个引用锚点未能在当前稿件中定位（anchor drift），"
            "对应引用位置需人工确认（详见 work/anchor_report.json）。")
    C.write_result(result)
    print(json.dumps({"ok": True, "located": len(located), "drifted": len(drifted)},
                     ensure_ascii=False))
    return {"ok": True, "report": report}


def cmd_insert(wk_dir: Path, result: dict, anchor_id=None, number=None) -> dict:
    """Zero-width insertion of a new citation [N] at an anchor position."""
    if not anchor_id or number is None:
        C.record_error(result, "insert 需要 <anchor_id> <number> 两个参数", "insert")
        C.write_result(result)
        print(json.dumps({"ok": False, "error": "usage: cite.py insert <anchor_id> <number>"},
                         ensure_ascii=False))
        return {"ok": False, "error": "missing arguments"}
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    text = manuscript.get("text", "")
    anchors = C.read_json(wk_dir / "anchor_map.json", {}).get("anchors", [])
    if not anchors:
        anchors = _build_anchors(text)
    anchor = next((a for a in anchors if a["id"] == anchor_id), None)
    if anchor is None:
        C.record_error(result, f"anchor {anchor_id} 不存在（先运行 cite.py anchor）", "insert")
        C.write_result(result)
        print(json.dumps({"ok": False, "error": f"anchor {anchor_id} not found"},
                         ensure_ascii=False))
        return {"ok": False, "error": f"anchor {anchor_id} not found"}
    pos, located, reason = _locate_anchor(text, anchor)
    if not located or reason != "located":
        # 防草稿漂移：只有原始文本精确定位（reason=located）才允许零宽插入；
        # 归一化近似定位不可靠（偏移可能错位），一律拒绝、不碰主稿
        C.record_error(result, f"anchor {anchor_id} 定位失败：{reason or 'unknown'}；不执行插入", "insert")
        C.write_result(result)
        print(json.dumps({"ok": False, "error": reason or "anchor drift", "anchor": anchor_id},
                         ensure_ascii=False))
        return {"ok": False, "error": reason or "anchor drift"}
    new_text = text[:pos] + f"[{number}]" + text[pos:]
    C.write_json(wk_dir / "manuscript.json", {
        "text": new_text, "source": manuscript.get("source", ""),
        "style": manuscript.get("style", "gb_t_7714")})
    ledger = C.read_json(wk_dir / "ledger.json", {})
    changes = list(ledger.get("changes", []))
    change = {"original_key": "", "old_number": "", "new_number": number,
              "action": "insert_citation",
              "note": f"计划式编辑：anchor {anchor_id} 处零宽插入 [{number}]（position {pos}）"}
    changes.append(change)
    C.write_json(wk_dir / "ledger.json", {"changes": changes,
                                          "order": ledger.get("order", [])})
    result.setdefault("changes", []).append(change)
    C.write_result(result)
    print(json.dumps({"ok": True, "anchor": anchor_id, "inserted": f"[{number}]",
                      "position": pos}, ensure_ascii=False))
    return {"ok": True, "position": pos, "anchor": anchor_id}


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
    """粗切句子：按段落调用缩写感知的 `_split_paragraph_sentences`（1.6.0），
    避免 "et al."/"Fig."/"i.e."/"e.g."/"vs." 等缩写句点被当句末拆出碎片。"""
    out = []
    for para in _split_paragraphs(text or ""):
        for s in _split_paragraph_sentences(para["text"], para["start"]):
            out.append(s["text"])
    return out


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
    citations = extract_citations_ordered(manuscript.get("text", ""), skip_non_citations=True) \
        if manuscript.get("text") else citations_data.get("citations", [])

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
    {"status": "verified|unresolved|error", "title": ..., "message": ...}."""
    import urllib.error
    import urllib.parse
    import urllib.request
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    req = urllib.request.Request(url, headers={
        "User-Agent": f"citation-management-skill/{_VERSION} (mailto:offline-first;no-spam)"})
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


def _classify_crossref_tristate(doi: str, crossref: dict, entry: dict) -> dict:
    """DOI 三态语义（1.5.0）：
      * 解析成功且题名一致                     → verified
      * 解析成功但与条目题名不符（相似度 <0.35）→ mismatch
      * 解析失败（404/网络错误等任何 failure） → uncertainty
    年份不符不作为 mismatch（跨版本出版年常见），如实记录 year_mismatch。"""
    r = crossref or {}
    if r.get("status") == "verified":
        rec = {"doi": doi, "status": "verified",
               "crossref_title": r.get("title", ""), "crossref_year": r.get("year", ""),
               "message": r.get("message", "CrossRef 命中")}
        if r.get("title"):
            sim = _title_similarity(entry.get("title", ""), r["title"])
            rec["title_similarity"] = round(sim, 3)
            if sim < 0.35:
                rec["status"] = "mismatch"
                rec["message"] = f"条目题名与 CrossRef 题名相似度 {sim:.2f}，疑似元数据错配"
            elif entry.get("year") and r.get("year") and entry.get("year") != r.get("year"):
                rec["year_mismatch"] = f"条目 {entry.get('year')} vs CrossRef {r.get('year')}"
        return rec
    # 解析失败（404 未解析 / HTTP 错误 / 网络异常）→ uncertainty，不编造结论
    return {"doi": doi, "status": "uncertainty",
            "crossref_title": r.get("title", ""), "crossref_year": r.get("year", ""),
            "message": r.get("message") or "CrossRef 解析失败"}


def _title_similarity(a: str, b: str) -> float:
    """Token-overlap similarity of two normalized titles, 0.0-1.0."""
    ta, tb = _content_tokens(a), _content_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))


# ---------------------------------------------------------------------------
# 论断支持五档判据（verify，1.5.0）：direct / partial / background / contradicts / unverified
# ---------------------------------------------------------------------------
#
# 1.5.0 起替换 1.4.x 的「内容词重叠二元判定」（重叠即 matched、零重叠即 mismatch）。
# 新判据按「主体—条件—方法—方向/数值—适用范围」拆句核对，输出五档支持结论 +
# evidence_depth（metadata/abstract/fulltext；离线只能使用前两者，fulltext 不承诺）：
#   1. direct        锚句与条目题名/摘要/关键词内容词强重叠（≥3），或 2 个重叠且
#                    方法词命中，或首字母缩写标识一致（GELU↔Gaussian Error Linear
#                    Units），或数值完全对齐
#   2. partial       锚句内容词重叠 1-2 个（弱信号），或作者姓氏+年份辅判据命中
#   3. background    锚句零重叠，但整段上下文内容词重叠 ≥2（引文支撑背景而非该句）
#   4. contradicts   否定词之后短窗口（≤24 字符，约 3 词）内出现条目题名/关键词
#                     内容词——论断方向与文献内容冲突（1.5.4 起方向化，防误判）
#                    与文献内容冲突，硬失败（claim_entry_mismatch=True）
#   5. unverified    无任何离线证据（无重叠、无作者年份、无上下文信号）→ 待人工复核，
#                    只进 pending_human，不判失败、不冒充已核验
#   条目仅有年份+出处等元数据（无题名/摘要/关键词）→ skipped 不判（同 1.4.x）。
# 词重叠带轻量前缀容错（questions≈question），并排除 task/model/language 等
# 通用词，避免「task」这类词制造假匹配/假冲突。

_GENERIC_TOKENS = {
    "task", "tasks", "model", "models", "method", "methods", "approach", "approaches",
    "language", "learning", "word", "words", "text", "data", "result", "results",
    "study", "studies", "paper", "system", "systems", "framework", "using", "use",
    "used", "based", "state", "new", "propose", "proposes", "proposed", "introduce",
    "introduces", "introduced", "present", "presents", "presented", "show", "shows",
    "shown", "report", "reports", "reported", "find", "finds", "found", "achieve",
    "achieves", "achieved", "improve", "improves", "improved", "improvement",
    "effective", "analysis", "neural", "network", "networks", "training", "train",
    "trained", "multi", "sentence", "sentences", "token", "tokens", "processing",
}

_FACET_METHOD_WORDS = {
    "pre", "train", "training", "pretrain", "pretraining", "fine", "tune", "tuning",
    "finetune", "finetuning", "mask", "masked", "bidirectional", "attention",
    "self", "embedding", "embeddings", "representation", "representations",
    "sequence", "learning", "model", "models", "architecture", "layer", "layers",
    "encoder", "decoder", "activation", "objective", "transfer", "vector", "vectors",
    "word", "deep", "recursive", "denoising", "autoencoder", "autoencoders",
    "compositionality", "unsupervised", "supervised", "multitask", "question",
    "questions", "answering", "answer", "comprehension", "classification",
    "recognition", "inference", "similarity", "benchmark", "benchmarks", "dataset",
    "datasets", "evaluation", "accuracy", "f1", "score", "glue", "squad", "swag",
    "multinli", "conll", "semeval", "cloze", "ner", "sentiment", "paraphrase",
    "paraphrasing", "understanding", "reasoning", "readability", "learning",
    "representation", "word", "models",
}

_FACET_DIRECTION_POS = {
    "improve", "improves", "improved", "improving", "improvement", "higher",
    "outperform", "outperforms", "outperformed", "superior", "gain", "gains",
    "gained", "better", "increase", "increases", "increased", "boost", "boosts",
    "boosted", "push", "pushes", "pushed", "pushing", "achieve", "achieves",
    "achieved", "new", "state", "art", "effective", "strong", "stronger", "robust",
}

_FACET_DIRECTION_NEG = {
    "limitation", "limitations", "ineffective", "sub", "optimal", "harmful", "worse",
    "fail", "fails", "failed", "failure", "unable", "degrade", "degrades",
    "degraded", "unstable",
}

_FACET_CONDITION_WORDS = {
    "benchmark", "benchmarks", "dataset", "datasets", "task", "tasks", "corpus",
    "test", "domain", "setting", "settings", "regime", "glue", "squad", "swag",
    "multinli", "conll", "semeval", "imagenet", "cbt", "wikitext", "sts", "ner",
    "qa", "pos", "paraphrase", "paraphrasing", "inference", "recognition",
    "classification", "comprehension", "similarity", "sentiment",
}

_FACET_SCOPE_MARKERS = {
    "such", "including", "include", "includes", "range", "wide", "eleven", "many",
    "various", "variety",
}

_FACET_METHOD_CJK = {
    "模型", "方法", "算法", "框架", "训练", "预训练", "微调", "表示", "注意力",
    "学习", "分类", "识别", "理解", "生成", "检索", "评估", "基准", "任务",
    "准确率", "精度", "召回", "编码器", "解码器", "网络", "目标", "损失", "优化",
}

_FACET_DIRECTION_CJK = {
    "提高", "提升", "改善", "降低", "优于", "显著", "大幅", "达到", "取得",
    "改进", "增强", "超越", "有效", "优异", "下降", "不足", "受限", "失败",
}

_FACET_CONDITION_CJK = {
    "数据集", "基准", "任务", "场景", "领域", "设置", "语料", "测试", "评测",
    "条件下", "设定",
}

_FACET_VALUE_RE = re.compile(r"\d+(?:\.\d+)?%?|\b\d{4}\b")

_FACET_SUBJECT_VERBS = {
    "is", "are", "was", "were", "has", "have", "had", "use", "uses", "used",
    "using", "adopt", "adopts", "adopted", "propose", "proposes", "proposed",
    "introduce", "introduces", "introduced", "present", "presents", "presented",
    "show", "shows", "shown", "demonstrate", "demonstrates", "demonstrated",
    "report", "reports", "reported", "obtain", "obtains", "obtained", "achieve",
    "achieves", "achieved", "improve", "improves", "improved", "improving",
    "design", "designed", "designs", "follow", "follows", "followed", "learn",
    "learns", "learned", "train", "trains", "trained", "apply", "applies",
    "applied", "evaluate", "evaluates", "evaluated", "compare", "compares",
    "compared", "reach", "reaches", "reached", "yield", "yields", "yielded",
    "find", "finds", "found", "observe", "observes", "observed", "indicate",
    "indicates", "indicated", "suggest", "suggests", "suggested", "conclude",
    "concludes", "concluded", "outperform", "outperforms", "outperformed",
    "reduce", "reduces", "reduced", "require", "requires", "required", "exhibit",
    "exhibits", "exhibited", "provide", "provides", "provided", "combine",
    "combines", "combined", "condition", "conditions", "conditioned",
}

_NEGATION_WORD_RE = re.compile(
    r"\b(?:not|no|without|never|cannot|can't|unable|fails?|failed|failure)\b",
    re.IGNORECASE,
)


def _prefix_token_overlap(a: set, b: set) -> tuple:
    """(exact_count, extra_count): light prefix matching counts questions≈question
    as an overlap (plural/light inflection tolerance), counting each a-token once."""
    a = set(a)
    b = set(b)
    exact = len(a & b)
    extra = 0
    for x in a - b:
        for y in b - a:
            if len(x) >= 4 and len(y) >= 4 and (x.startswith(y) or y.startswith(x)):
                extra += 1
                break
    return exact, extra


def _acronym_match(sentence: str, title: str) -> bool:
    """首字母缩写标识一致：论断句中的全大写/首字母缩写 token（如 GELU、ULMFiT）
    与条目题名词的首字母序列一致（GELU↔Gaussian Error Linear Units）。
    注意：只剔除停用词——通用词（language/model）在缩写里同样贡献首字母
    （ULMFiT = Universal Language Model Fine-Tuning）。"""
    words = [w for w in re.findall(r"[a-z0-9]+", C.normalize_quote(title or "").lower())
             if len(w) > 1 and w not in _STOP_TOKENS]
    if len(words) < 2:
        return False
    cands = set()
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9]{1,9}\b", sentence or ""):
        w = m.group(0)
        if sum(1 for ch in w if ch.isupper()) >= 2 and len(w) <= 8:
            cands.add(w.lower())
    for w in cands:
        for i in range(len(words)):
            for k in range(2, min(7, len(words) - i) + 1):
                initials = "".join(x[0] for x in words[i:i + k])
                if w == initials or (len(initials) >= 4
                                     and (w.startswith(initials) or initials.startswith(w))):
                    return True
    return False


def _negation_contradiction(sentence: str, meta_tokens: set) -> bool:
    """contradicts 信号：否定词**之后**出现条目题名/关键词内容词，且否定词与该
    内容词之间至多夹 1 个词（通常为 use/employ 等动词，如 "does not use X"、
    "without X"、"uses no X"）。

    1.5.4 修复了方向（内容词必须在否定词之后），但保留 ≤24 字符窗口仍把
    "there is no easy extractive summary"（no + 两个修饰词 + summary，语义上
    描述 XSum 的高抽象性、并非否定 summary）误判为 contradicts（BART 真实论文
    第七轮自测：1 处硬失败）。1.6.1 起把「字符窗口」改为「夹词数」：否定词与
    内容词之间至多 1 个词，两个以上夹词不再判 contradicts（降级为
    unverified/partial 等诚实档位，不冒充已核验）。"""
    norm = C.normalize_quote(sentence or "").lower()
    if not _NEGATION_WORD_RE.search(norm):
        return False
    for clause in re.split(r"[,;，；:：()（）]", norm):
        negs = list(_NEGATION_WORD_RE.finditer(clause))
        if not negs:
            continue
        toks = list(re.finditer(r"[a-z0-9]+", clause))
        for etok in sorted(meta_tokens):
            if len(etok) < 3:
                continue
            for mt in toks:
                if mt.group(0) != etok:
                    continue
                for ng in negs:
                    if mt.start() <= ng.end():
                        continue
                    between = 0
                    for t in toks:
                        if ng.end() <= t.start() and t.end() <= mt.start():
                            between += 1
                    if between <= 1:
                        return True
    return False


def _claim_facets(sentence: str) -> dict:
    """按「主体—条件—方法—方向/数值—适用范围」拆句（确定性词表 + 数值正则）。
    仅作核对依据记录，判定仍以内容词重叠/否定词/缩写等证据为准。"""
    norm = C.normalize_quote(sentence or "")
    toks = [t for t in re.findall(r"[a-z0-9]+", norm.lower())
            if len(t) > 1 and t not in _STOP_TOKENS]
    facets = {"subject": [], "condition": [], "method": [],
              "direction_value": [], "scope": []}
    cut = len(toks)
    for i, t in enumerate(toks):
        if t in _FACET_SUBJECT_VERBS:
            cut = i
            break
    facets["subject"] = toks[:cut][:12]
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9]{1,9}\b", sentence or ""):
        w = m.group(0).lower()
        if sum(1 for ch in w if ch.isupper()) >= 2 and w not in _STOP_TOKENS:
            facets["subject"].append(w)
    facets["subject"] = sorted(set(facets["subject"]))
    for t in toks:
        if t in _FACET_METHOD_WORDS:
            facets["method"].append(t)
        if t in _FACET_CONDITION_WORDS:
            facets["condition"].append(t)
        if t in _FACET_DIRECTION_POS or t in _FACET_DIRECTION_NEG:
            facets["direction_value"].append(t)
    for mv in _FACET_VALUE_RE.finditer(norm):
        facets["direction_value"].append(mv.group(0))
    for m in re.finditer(r"\b(?:such\s+as|including|include|for\s+example|e\.g\.)"
                         r"\s+([^,.;]{1,60})", norm, re.IGNORECASE):
        for t in re.findall(r"[a-z0-9]+", m.group(1).lower()):
            if len(t) > 1 and t not in _STOP_TOKENS:
                facets["scope"].append(t)
    for w in re.findall(r"[\u4e00-\u9fff]{2}", norm):
        if w in _FACET_METHOD_CJK:
            facets["method"].append(w)
        if w in _FACET_CONDITION_CJK:
            facets["condition"].append(w)
        if w in _FACET_DIRECTION_CJK:
            facets["direction_value"].append(w)
    return {k: sorted(set(v))[:14] for k, v in facets.items()}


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


def _support_rec(status: str, basis: str, depth: str, overlap: int,
                 needs_review: bool, note: str, facets: dict) -> dict:
    return {
        "support_status": status, "match_status": status, "basis": basis,
        "evidence_depth": depth, "overlap_tokens": overlap,
        "needs_review": needs_review, "note": note, "facets": facets,
    }


def _claim_entry_support(e: dict, sentence: str, context: str = "") -> dict:
    """论断支持五档判定（纯函数，verify 与 selftest 共用，1.5.0）。

    Returns {"support_status": "direct|partial|background|contradicts|unverified|skipped",
             "match_status": 同上, "basis": str, "evidence_depth": "metadata|abstract|none",
             "overlap_tokens": int, "needs_review": bool, "note": str, "facets": dict}."""
    sent_toks = _content_tokens(sentence)
    ctx_toks = _content_tokens(context)
    f = e.get("fields", {}) or {}
    meta_text = " ".join([e.get("title", ""),
                          f.get("keywords", "") or f.get("kw", "")])
    abs_text = ((e.get("abstract") or "").strip()
                or (f.get("abstract") or f.get("ab") or "").strip())
    meta_toks = _content_tokens(meta_text)
    abs_toks = _content_tokens(abs_text)
    all_toks = meta_toks | abs_toks
    cb_sent = {t for t in sent_toks if t not in _GENERIC_TOKENS}
    cb_meta = {t for t in meta_toks if t not in _GENERIC_TOKENS}
    cb_abs = {t for t in abs_toks if t not in _GENERIC_TOKENS}
    cb_all = cb_meta | cb_abs
    cb_ctx = {t for t in ctx_toks if t not in _GENERIC_TOKENS}
    facets = _claim_facets(sentence)
    method_sent = set(facets["method"])

    exact_all, extra_all = _prefix_token_overlap(cb_sent, cb_all)
    cb_overlap = exact_all + extra_all
    exact_abs, extra_abs = _prefix_token_overlap(cb_sent, cb_abs)
    depth = "abstract" if (exact_abs + extra_abs) > 0 else "metadata"

    # 1. 首字母缩写标识一致（GELU↔Gaussian Error Linear Units）→ direct
    if _acronym_match(sentence, e.get("title", "")):
        return _support_rec("direct", "acronym_match", "metadata", cb_overlap, False,
                            "论断句中的首字母缩写/全大写标识与条目题名词首字母序列一致"
                            "（如 GELU↔Gaussian Error Linear Units），标识级直接支撑", facets)
    # 2. 数值对齐：论断句数值与条目内容中的数值完全一致 → direct（数值很少巧合）
    norm_sent = C.normalize_quote(sentence or "").lower()
    vals = {v for v in _FACET_VALUE_RE.findall(norm_sent) if len(v) >= 3}
    if vals:
        entry_text = C.normalize_quote(
            f"{meta_text} {abs_text}").lower()
        if any(v in entry_text for v in vals):
            return _support_rec("direct", "value_aligned", depth, cb_overlap, False,
                                f"论断句数值（{sorted(vals)[:4]}）与条目内容中的数值一致，"
                                "数值级直接支撑", facets)
    # 3. 否定词与条目内容词同从句 → contradicts（硬失败，防「未用注意力却引注意力论文」）
    if _negation_contradiction(sentence, cb_meta):
        return _support_rec("contradicts", "contradiction_in_clause", depth, cb_overlap,
                            True, "论断句含否定词且与条目题名/关键词内容词同句同从句，"
                                  "论断方向疑似与文献内容冲突，需人工复核", facets)
    # 4. 内容词重叠分级
    if cb_overlap >= 3:
        return _support_rec("direct", "content_overlap", depth, cb_overlap, False,
                            f"锚句与条目内容词重叠 {cb_overlap} 个（≥3，强信号）", facets)
    if cb_overlap == 2:
        if method_sent & cb_all:
            return _support_rec("direct", "content_overlap", depth, cb_overlap, False,
                                f"锚句与条目内容词重叠 2 个且方法词命中（方法级支撑）", facets)
        return _support_rec("partial", "content_overlap_partial", depth, cb_overlap,
                            False, f"锚句与条目内容词重叠 2 个（弱信号，部分支撑）", facets)
    if cb_overlap == 1:
        return _support_rec("partial", "content_overlap_partial", depth, cb_overlap,
                            False, f"锚句与条目内容词重叠 1 个（弱信号，部分支撑）", facets)
    # 5. 作者姓氏+年份辅判据（弱信号，1.4.x 行为保留）
    hay = C.normalize_quote(f"{sentence} {context}").lower()
    surnames = _author_surnames(e.get("authors", ""))
    year = str(e.get("year") or "").strip()[:4]
    if surnames and year and year.isdigit() and year in hay:
        if any(_surname_in_text(s, hay) for s in surnames):
            return _support_rec("partial", "author_year", "metadata", 0, False,
                                "锚句零内容词重叠，但引用上下文出现作者姓氏与年份"
                                "（辅判据，弱信号，仍需人工抽查）", facets)
    # 6. 元数据-only 条目跳过不判（1.4.x 行为保留）
    if not _entry_has_content_fields(e):
        return _support_rec("skipped", "no_content_fields", "none", 0, False,
                            "条目仅有年份/出处等元数据（无题名/摘要/关键词），"
                            "离线无法判定，跳过且不判 mismatch", facets)
    # 7. 整段上下文重叠 → background（引文支撑背景而非该论断句）
    c_exact, c_extra = _prefix_token_overlap(cb_ctx, cb_all)
    if c_exact + c_extra >= 2:
        return _support_rec("background", "context_overlap", depth,
                            c_exact + c_extra, False,
                            f"锚句零重叠，但整段上下文与条目内容词重叠 "
                            f"{c_exact + c_extra} 个（背景支撑，弱信号）", facets)
    # 8. 无任何离线证据 → unverified（待人工复核，不判失败、不冒充已核验）
    return _support_rec("unverified", "no_evidence", "none", 0, True,
                        "锚句与条目题名/摘要/关键词无内容词重叠，上下文无作者姓氏+年份、"
                        "无背景词重叠，离线证据不足，需人工复核（不冒充已核验）", facets)


def cmd_verify(wk_dir: Path, result: dict) -> dict:
    """来源核验：论断支持五档（离线）+ 可选 CrossRef DOI 三态核验（显式开启）。"""
    import os
    citations_data = C.read_json(wk_dir / "citations.json", {})
    bib_data = C.read_json(wk_dir / "bibliography.json", {})
    entries = bib_data.get("entries", [])
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    text = manuscript.get("text", "")
    placement = C.read_json(wk_dir / "citation_placement.json", {})

    claims = []
    contradicts_count = 0
    unverified_count = 0
    skipped_count = 0
    support_counts = {"direct": 0, "partial": 0, "background": 0,
                      "contradicts": 0, "unverified": 0, "skipped": 0}
    for c in extract_citations_ordered(text, skip_non_citations=True):
        sent = _anchor_sentence(text, c["pos"])
        para = _anchor_paragraph(text, c["pos"])
        for num in c["numbers"]:
            if not (1 <= num <= len(entries)):
                continue
            e = entries[num - 1]
            m = _claim_entry_support(e, sent, para)
            st = m["support_status"]
            support_counts[st] = support_counts.get(st, 0) + 1
            if st == "contradicts":
                contradicts_count += 1
            elif st == "unverified":
                unverified_count += 1
            elif st == "skipped":
                skipped_count += 1
            claims.append({
                "marker": f"[{num}]", "ref_key": e.get("key", ""),
                "ref_title": e.get("title", ""),
                "sentence": sent[:240],
                "support_status": st, "match_status": st,
                "evidence_depth": m["evidence_depth"],
                "overlap_tokens": m["overlap_tokens"],
                "match_basis": m["basis"],
                "facets": m["facets"],
                "claim_entry_mismatch": st == "contradicts",
                "needs_review": m["needs_review"],
                "reason": m["note"],
            })

    # optional CrossRef DOI verification (off by default, honest degradation)
    # 1.5.0：三态语义 verified/mismatch/uncertainty + 原始 DOI 字符串 + 字段级修正
    doi_results = []
    network_fail_count = 0
    doi_tri = {"verified": 0, "mismatch": 0, "uncertainty": 0, "unchecked": 0, "skipped": 0}
    doi_field_corrections = []
    for i, e in enumerate(entries, start=1):
        doi = (e.get("doi") or "").strip()
        doi_raw = e.get("doi_raw") or doi
        corrections = list(e.get("doi_field_corrections") or [])
        for corr in corrections:
            doi_field_corrections.append({"number": i, "key": e.get("key", ""),
                                          **corr})
        if not doi:
            doi_tri["skipped"] += 1
            doi_results.append({"number": i, "key": e.get("key", ""), "doi": doi,
                                "doi_raw": doi_raw, "status": "skipped",
                                "message": "条目无 DOI", "field_corrections": corrections})
            continue
        if not _DOI_RE.match(doi):
            doi_tri["uncertainty"] += 1
            doi_results.append({"number": i, "key": e.get("key", ""), "doi": doi,
                                "doi_raw": doi_raw, "status": "uncertainty",
                                "message": "DOI 格式非法，无法解析（保留原始字符串，不编造）",
                                "field_corrections": corrections})
            continue
        if os.environ.get("WEEKLY_ALLOW_NETWORK") == "1":
            r = _crossref_check_doi(doi)
            if r["status"] == "error":
                network_fail_count += 1
            rec = _classify_crossref_tristate(doi, r, e)
            rec.update({"number": i, "key": e.get("key", ""),
                        "doi_raw": doi_raw, "field_corrections": corrections})
            doi_tri[rec["status"]] = doi_tri.get(rec["status"], 0) + 1
            doi_results.append(rec)
        else:
            doi_tri["unchecked"] += 1
            doi_results.append({"number": i, "key": e.get("key", ""), "doi": doi,
                                "doi_raw": doi_raw, "status": "unchecked",
                                "message": "离线模式未做 CrossRef 解析（三态核验仅在 "
                                           "WEEKLY_ALLOW_NETWORK=1 时执行）",
                                "field_corrections": corrections})
    if os.environ.get("WEEKLY_ALLOW_NETWORK") == "1" and entries:
        result.setdefault("runtime", {})["network"] = "crossref_attempted"
    else:
        result.setdefault("runtime", {})["network"] = "offline"

    payload = {"claims": claims, "doi_results": doi_results,
               "mismatch_count": contradicts_count, "contradicts_count": contradicts_count,
               "unverified_count": unverified_count, "skipped_count": skipped_count,
               "support_counts": support_counts,
               "doi_tri_state": doi_tri,
               "doi_field_corrections": doi_field_corrections,
               "network_fail_count": network_fail_count,
               "note": ("论断支持五档（direct/partial/background/contradicts/unverified）"
                        "+ evidence_depth（metadata/abstract/fulltext，离线仅前两者），"
                        "按「主体—条件—方法—方向/数值—适用范围」拆句核对；"
                        "contradicts 判 claim_entry_mismatch 并退出码 1，unverified 仅进 "
                        "pending_human。DOI 三态：解析成功且题名一致=verified、题名不符="
                        "mismatch、解析失败=uncertainty，保留原始 DOI 字符串并记录字段级修正"
                        "（WEEKLY_ALLOW_NETWORK=1 开启；未开启或失败时如实标注，不编造）。")}
    C.write_json(wk_dir / "verification_claim.json", payload)
    result["verification"] = dict(result.get("verification") or {})
    result["verification"]["claim_verification"] = {
        "checked": len(claims), "mismatch_count": contradicts_count,
        "unverified": unverified_count, "skipped": skipped_count,
        "support_counts": support_counts,
        "doi_checked": len([d for d in doi_results
                            if d.get("status") in ("verified", "mismatch", "uncertainty")]),
        "doi_mismatch": doi_tri["mismatch"], "doi_uncertainty": doi_tri["uncertainty"],
        "doi_unchecked": doi_tri["unchecked"],
        "network_fail": network_fail_count,
    }
    if contradicts_count:
        result.setdefault("pending_human", []).append(
            f"{contradicts_count} 处正文引用与所引条目论断方向冲突（contradicts，"
            "否定词与条目内容词同句同从句），需人工复核"
            "（详见 work/verification_claim.json）。")
        result.setdefault("uncertainty", []).append(
            "离线判据只能检出疑似冲突，不能证明冲突；逐句判定以人工复核为准。")
    if unverified_count:
        result.setdefault("pending_human", []).append(
            f"{unverified_count} 处引用离线证据不足（unverified：锚句与条目无内容词重叠、"
            "上下文无作者姓氏+年份与背景词重叠），需人工复核"
            "（详见 work/verification_claim.json）。")
    if skipped_count:
        result.setdefault("pending_human", []).append(
            f"{skipped_count} 处引用对应条目仅有年份/出处等元数据（无题名/摘要/关键词），"
            "离线无法判定匹配与否，已跳过不判。")
    if network_fail_count:
        result.setdefault("degradations", []).append(
            f"CrossRef 核验 {network_fail_count} 次网络失败，已降级为离线判据并如实记录。")
    C.write_result(result)
    print(json.dumps({"claims_checked": len(claims), "contradicts": contradicts_count,
                       "unverified": unverified_count, "skipped": skipped_count,
                       "support_counts": support_counts,
                       "doi_tri_state": doi_tri, "network_fail": network_fail_count},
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
    # 1.6.0：缩写感知句切分（大小写敏感规则表）。
    # 正例：et al./Fig./i.e./e.g./vs./Sect./no. 的缩写句点不是句末——
    # "Kolesnikov et al. [1]" 不拆成裸尾引用、括号内 "i.e. RGB"、"e.g. AlexNet"、
    # "vs. AlexNet"、"Sect. [3]"、"no. 5" 均保持整句；
    # 反例：真句末仍切分（"et al." 后随大写词 = 真句末）。
    abbr_text = ("We de-duplicate the datasets following Kolesnikov et al. [1]. "
                 "We illustrate this in Fig. [2] with 3 channels (i.e. RGB), "
                 "e.g. AlexNet, and a 510× reduction vs. AlexNet, as in Sect. [3], no. 5.")
    abbr_sents = _split_paragraph_sentences(abbr_text, 0)
    abbr_neg_sents = _split_paragraph_sentences(
        "The first model was proposed by Smith et al. We propose a second model. [1]", 0)
    abbr_split_ok = (
        len(abbr_sents) == 2
        and "Kolesnikov et al. [1]" in abbr_sents[0]["text"]
        and all(tok in abbr_sents[1]["text"]
                for tok in ("Fig. [2]", "i.e. RGB", "e.g. AlexNet",
                            "vs. AlexNet", "Sect. [3]", "no. 5"))
        and not any("Kolesnikov et al." == s["text"] for s in abbr_sents)
        and len(abbr_neg_sents) == 3
        and abbr_neg_sents[0]["text"].endswith("et al.")
    )
    cases.append(("sentence_split_abbreviation_dots", None, None, "sentence_split_abbreviation_dots"))
    (caught if abbr_split_ok else missed).append("sentence_split_abbreviation_dots")
    # 1.6.0：et al. 句点修复后 "…Kolesnikov et al. [1]." 不再是裸尾引用——
    # place 不重定位、不误标 needs_review（r4 遗留：15 处 placement 误标的根因）。
    et_al_place = place_manuscript(
        "We de-duplicate the datasets following Kolesnikov et al. [1].",
        place_entries, "numeric")
    et_al_ok = (
        len(et_al_place["relocations"]) == 0
        and len(et_al_place["needs_review"]) == 0
        and "Kolesnikov et al. [1]" in et_al_place["text"]
    )
    cases.append(("et_al_trailing_citation_kept_whole", None, None, "et_al_trailing_citation_kept_whole"))
    (caught if et_al_ok else missed).append("et_al_trailing_citation_kept_whole")
    # 1.6.0：决策与位置分离——单一 needs_review 决策只在触发它的段末位置标一处
    # placement，不再按 old_number 传播到同编号的全部位置（r4 遗留：1 条决策被
    # 传播成 7 处 placement 标记）；summary 计数与决策数一致。
    multi_occur = place_manuscript(
        "The model is discussed in [1] earlier. This is background context only. [1]",
        place_entries, "numeric")
    flagged = [p for p in multi_occur["placements"] if p.get("needs_review")]
    multi_occur_ok = (
        len(multi_occur["needs_review"]) == 1
        and multi_occur["needs_review"][0].get("basis") == "no_claim_target"
        and multi_occur["needs_review"][0].get("paragraph") == 0
        and len(flagged) == 1
        and flagged[0]["position"] == max(p["position"] for p in multi_occur["placements"])
        and _placement_summary(multi_occur["placements"],
                               multi_occur["needs_review"])["needs_review"] == 1
        and _placement_summary(multi_occur["placements"],
                               multi_occur["needs_review"])["needs_review"]
            == len(multi_occur["needs_review"])
    )
    cases.append(("placement_decision_position_separated", None, None,
                  "placement_decision_position_separated"))
    (caught if multi_occur_ok else missed).append("placement_decision_position_separated")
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
    # 论断支持五档（1.5.0）：作者姓氏+年份 → partial 辅判据；元数据-only 条目跳过；
    # 零证据 → unverified（待人工复核，不再判 mismatch 硬失败）
    ay_entry = entry("smith2020", "", "", "Smith, John and Doe, Jane", "2020")
    m_ay = _claim_entry_support(ay_entry, "results were reported by Smith (2020)", "")
    meta_only = entry("meta2021", "", "", "", "2021")
    meta_only["venue"] = "Some Journal"
    m_skip = _claim_entry_support(meta_only, "anything about a result", "")
    m_unv = _claim_entry_support(
        entry("gehring2017", "Convolutional sequence to sequence learning", "", "Gehring, J", "2017"),
        "At each step the model is auto-regressive",
        "The decoder produces output elements one at a time.")
    claim_match_ok = (
        m_ay["support_status"] == "partial" and m_ay["basis"] == "author_year"
        and not m_ay["needs_review"]
        and m_skip["support_status"] == "skipped" and m_skip["basis"] == "no_content_fields"
        and not m_skip["needs_review"]
        and m_unv["support_status"] == "unverified" and m_unv["needs_review"]
        and m_unv["evidence_depth"] == "none"
    )
    cases.append(("claim_entry_author_year_match", None, None, "claim_entry_author_year_match"))
    (caught if claim_match_ok else missed).append("claim_entry_author_year_match")
    # 事务式重编号（1.5.0）：预期文本核验 + 一次性应用 + 应用后核验 + 失败不改原文
    tx_base = "First claim [3]. Second claim [1]. Third claim [2]."
    tx_edits = []
    for m in _NUM_CITE_RE.finditer(tx_base):
        num = _parse_marker_nums(m.group(1))[0]
        tx_edits.append({"start": m.start(), "end": m.end(), "old_text": m.group(0),
                         "new_text": f"[{num - 1 if num > 1 else 3}]",
                         "old_numbers": [num], "new_numbers": [num - 1 if num > 1 else 3]})
    tx_ok, tx_text, tx_err = _apply_marker_edits_transactional(tx_base, tx_edits)
    bad_edits = [dict(tx_edits[0], old_text="[7]")]
    tx_bad_ok, tx_bad_text, tx_bad_err = _apply_marker_edits_transactional(tx_base, bad_edits)
    tx_ok_flag = (
        tx_ok and tx_err == "" and tx_text == "First claim [2]. Second claim [3]. Third claim [1]."
        and not tx_bad_ok and "expected_text_mismatch" in tx_bad_err
        and tx_bad_text == tx_base
        and _sha256_hex(tx_base) != _sha256_hex(tx_text)
    )
    cases.append(("renumber_transactional_apply_and_abort", None, None, "renumber_transactional_apply_and_abort"))
    (caught if tx_ok_flag else missed).append("renumber_transactional_apply_and_abort")
    # 编号碰撞检测（1.5.0）：不同 canonical 条目的旧编号映射到同一新编号 → 检出；
    # 同一 canonical（去重合并）→ 合法不报
    coll_edits = [
        {"old_numbers": [1], "new_numbers": [2]},
        {"old_numbers": [2], "new_numbers": [2]},
    ]
    coll_merged = [
        {"old_numbers": [1], "new_numbers": [3]},
        {"old_numbers": [2], "new_numbers": [3]},
    ]
    coll_ok = (
        len(_detect_renumber_collisions(coll_edits, {1: 1, 2: 2})) == 1
        and _detect_renumber_collisions(coll_merged, {1: 1, 2: 1}) == []
    )
    cases.append(("renumber_collision_detection", None, None, "renumber_collision_detection"))
    (caught if coll_ok else missed).append("renumber_collision_detection")
    # 已重排列表的再次 renumber 恒等路由（1.5.1 回归）：bibliography.json 已带
    # renumbered/placed 标志时，正文编号指当前文末列表位置，不得再用原始索引
    # canonical_of 路由（真实回归：insert [29] 后 renumber 把 deng2009imagenet
    # 当成 sohl2015deep，静默调换文末列表 28/29 位置且不改正文）。
    r_entries = [{"key": "x"}, {"key": "y"}]
    r_bib_final = {"entries": r_entries, "renumbered": True}
    r_dedup = {"canonical_of": [0, 0, 1], "original_keys": ["x", "x2", "y"]}
    r_final = _renumber_routing(r_bib_final, r_dedup, r_entries)
    r_first = _renumber_routing({"entries": r_entries}, r_dedup, r_entries)
    rout_ok = (
        r_final[3] is True
        and r_final[0] == {1: 1, 2: 2}
        and r_final[1] == {1: 1, 2: 2}
        and r_final[2] == {1: 1, 2: 2}
        and r_first[3] is False
        and r_first[2].get(2) == 1   # merged-away dup (original idx 2) -> merged position 1
        and r_first[2].get(3) == 2
    )
    cases.append(("renumber_final_order_identity_routing", None, None,
                  "renumber_final_order_identity_routing"))
    (caught if rout_ok else missed).append("renumber_final_order_identity_routing")
    # first_seen 必须来自当前稿件正文而非 citations.json 旧快照（1.5.1 回归）：
    # insert 后正文编号=最终列表位置，若读旧快照（原始编号空间）则 pos_to_new
    # 与计划编辑编号空间不一致（真实回归：Fig [1] 被改成 [3]、列表错位）。
    fs_text = "Claim [3]. Claim [1]. See Fig. [1] for details. Claim [2][1]."
    fs_first, fs_seen = _first_seen_positions(fs_text, {1: 1, 2: 2, 3: 3},
                                              {1: 1, 2: 2, 3: 3}, 3)
    fs_ok = (fs_first == [3, 1, 2] and fs_seen == {1, 2, 3})
    cases.append(("renumber_first_seen_from_current_text", None, None,
                  "renumber_first_seen_from_current_text"))
    (caught if fs_ok else missed).append("renumber_first_seen_from_current_text")
    # 非引用数字排除（1.5.0）：方程号 [7] / 节号 "Sect. [2]" 不当作引用；真实引用照常提取
    nc_text = "We follow equation [7] and also cite [1]. In Sect. [2]."
    nc_cites = extract_citations_ordered(nc_text, skip_non_citations=True)
    nc_skips = extract_non_citation_markers(nc_text)
    nc_ok = (
        [c["numbers"] for c in nc_cites] == [[1]]
        and [s["marker"] for s in nc_skips] == ["[7]", "[2]"]
        and not _is_non_citation_marker(nc_text, nc_cites[0]["pos"])
    )
    cases.append(("non_citation_equation_marker_skipped", None, None, "non_citation_equation_marker_skipped"))
    (caught if nc_ok else missed).append("non_citation_equation_marker_skipped")
    # 论断支持五档 + evidence_depth（1.5.0）
    five_direct = _claim_entry_support(
        entry("d1", "Improving accuracy of deep models", "", "A, B", "2019"),
        "The deep model improves accuracy to 92.1", "")
    five_partial = _claim_entry_support(
        entry("p1", "Improving accuracy of deep models", "", "A, B", "2019"),
        "The system reaches high accuracy", "")
    five_background = _claim_entry_support(
        entry("b1", "Attention is all you need", "", "V, S", "2017"),
        "BERT conditions on left and right context",
        "The model needs attention in all layers")
    five_contradicts = _claim_entry_support(
        entry("c1", "Attention is all you need", "", "V, S", "2017"),
        "Our model does not use attention", "")
    five_unverified = _claim_entry_support(
        entry("u1", "Attention is all you need", "", "V, S", "2017"),
        "We obtain 80.5 accuracy", "Nothing relevant here")
    five_acronym = _claim_entry_support(
        entry("g1", "Bridging nonlinearities and stochastic regularizers with "
                    "Gaussian error linear units", "", "H, G", "2016"),
        "We use a GELU activation function", "")
    five_depth = _claim_entry_support(
        {"key": "ab1", "title": "Sequence learning",
         "abstract": "This paper studies sequence learning with recall",
         "authors": "S, B", "year": "2014", "fields": {}},
        "Our sequence learning method improves recall", "")
    five_ok = (
        five_direct["support_status"] == "direct"
        and five_partial["support_status"] == "partial"
        and five_background["support_status"] == "background"
        and five_contradicts["support_status"] == "contradicts"
        and five_unverified["support_status"] == "unverified" and five_unverified["needs_review"]
        and five_acronym["support_status"] == "direct" and five_acronym["basis"] == "acronym_match"
        and five_depth["support_status"] == "direct"
        and five_depth["evidence_depth"] == "abstract"
        and all("facets" in r and "subject" in r["facets"] for r in
                (five_direct, five_partial, five_contradicts))
    )
    cases.append(("five_tier_support_status", None, None, "five_tier_support_status"))
    (caught if five_ok else missed).append("five_tier_support_status")
    # DOI 三态 + 原始字符串保留 + 字段级修正（1.5.0）
    doi_norm = _normalize_entry_doi("https://doi.org/10.1234/abc")
    doi_tri_ok = (
        doi_norm[0] == "10.1234/abc" and doi_norm[1] == "https://doi.org/10.1234/abc"
        and len(doi_norm[2]) == 1 and doi_norm[2][0]["field"] == "doi"
        and _classify_crossref_tristate("10.1/x",
                                        {"status": "verified", "title": "Different title entirely", "year": "2020"},
                                        {"title": "Original title", "year": "2020"})["status"] == "mismatch"
        and _classify_crossref_tristate("10.1/x", {"status": "unresolved", "title": "", "year": ""},
                                        {"title": "T", "year": "2020"})["status"] == "uncertainty"
        and _classify_crossref_tristate("10.1/x", {"status": "error", "title": "", "year": ""},
                                        {"title": "T", "year": "2020"})["status"] == "uncertainty"
        and _classify_crossref_tristate("10.1/x",
                                        {"status": "verified", "title": "Original title", "year": "2020"},
                                        {"title": "Original title", "year": "2020"})["status"] == "verified"
    )
    cases.append(("doi_tri_state_and_raw_preserved", None, None, "doi_tri_state_and_raw_preserved"))
    (caught if doi_tri_ok else missed).append("doi_tri_state_and_raw_preserved")
    # 计划式编辑锚点（1.5.0）：quote 定位防漂移 + 零宽插入
    anchor_text = "BERT improves accuracy substantially. [1]\nThe method also improves recall. [2]"
    anchors = _build_anchors(anchor_text)
    a0 = anchors[0]
    loc_pos, loc_ok, loc_reason = _locate_anchor(anchor_text, a0)
    d_pos, d_ok, d_reason = _locate_anchor(
        "A totally different paragraph with no anchor quotes. [1]", a0)
    inserted = (anchor_text[:loc_pos] + "[9]" + anchor_text[loc_pos:]) if loc_ok else ""
    anchor_ok = (
        len(anchors) == 2 and loc_ok and loc_reason == "located"
        and loc_pos == a0["position"] and not d_ok and d_pos is None
        and inserted and "[9]" in inserted and inserted.count("[") == anchor_text.count("[") + 1
    )
    cases.append(("anchor_build_locate_drift_insert", None, None, "anchor_build_locate_drift_insert"))
    (caught if anchor_ok else missed).append("anchor_build_locate_drift_insert")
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
    # 1.5.5：题名相同但作者与年份均不同的两篇文献不得按题名强判据合并，降级候选
    title_conflict_entries = [
        entry("bergstra2012random", "An optimization methodology for neural network weights and architectures",
              "", "Bergstra, J. and Bengio, Y.", "2012"),
        entry("ludermir2006simulated", "An optimization methodology for neural network weights and architectures",
              "", "Ludermir, T. B. and Yamazaki, A. and Zanchettin, C.", "2006"),
    ]
    tc_groups = _find_duplicates(title_conflict_entries)
    tc_ok = (
        len(tc_groups["strong"]) == 0
        and len(tc_groups["candidate"]) == 1
        and tc_groups["candidate"][0]["basis"] == "identical_title_conflict"
    )
    cases.append(("identical_title_different_paper_not_merged", None, None,
                  "identical_title_different_paper_not_merged"))
    (caught if tc_ok else missed).append("identical_title_different_paper_not_merged")
    # 1.6.1：否定词与内容词之间夹词数 >1 不判 contradicts（BART 真实论文第七轮
    # 自测发现："there is no easy extractive summary" 描述 XSum 高抽象性，不是否定
    # summary；而 "does not use attention" 仍判 contradicts）。
    neg_fp = _claim_entry_support(
        entry("xsum-neg", "Don't give me the details, just the summary! topic-aware "
                          "convolutional neural networks for extreme summarization",
              "", "N, C", "2018"),
        "Following [1], we remove the first sentence of the article prior to "
        "summarizing it, so there is no easy extractive summary of the document.", "")
    neg_real = _claim_entry_support(
        entry("attn-neg", "Attention is all you need", "", "V, S", "2017"),
        "Our model does not use attention", "")
    neg_ok = (neg_fp["support_status"] != "contradicts"
              and neg_real["support_status"] == "contradicts")
    cases.append(("negation_contradiction_intervening_words", None, None,
                  "negation_contradiction_intervening_words"))
    (caught if neg_ok else missed).append("negation_contradiction_intervening_words")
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
    for i, c in enumerate(extract_citations_ordered(manuscript_text, skip_non_citations=True),
                          start=1):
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
        "claim_entry_unverified": claim_verif.get("unverified_count", 0),
        "claim_entry_skipped": claim_verif.get("skipped_count", 0),
        "support_counts": claim_verif.get("support_counts", {}),
        "doi_tri_state": claim_verif.get("doi_tri_state", {}),
        "ledger_csv": str(C.output_dir() / "ledger.csv"),
    }
    computed = {
        "manuscript": str(C.output_dir() / "manuscript.md") if manuscript_text else None,
        "bibliography_count": len(entries),
        "citation_analysis": citation_analysis,
    }
    contract_missing = _backfill_output_contract(result, contract, computed)
    uncited_keys = verification.get("uncited_entry_keys", []) or []
    support_counts = claim_verif.get("support_counts", {}) or {}
    result["summary"] = (
        f"引用管理：{verification.get('entry_count', len(entries))} 条文献，"
        f"{verification.get('citation_count', 0)} 处引用，重复合并 {len(dedup)} 组，"
        f"未引用条目 {len(uncited_keys)} 条（保留并移至文末列表末尾，不计硬失败），"
        f"论断级重定位 {placement_summary.get('relocated', 0)} 处、"
        f"needs_review {placement_summary.get('needs_review', 0)} 处；"
        f"论断支持五档：direct {support_counts.get('direct', 0)}、"
        f"partial {support_counts.get('partial', 0)}、"
        f"background {support_counts.get('background', 0)}、"
        f"contradicts {support_counts.get('contradicts', 0)}、"
        f"unverified {support_counts.get('unverified', 0)}（unverified 待人工复核，"
        f"不判硬失败）；校验 fail {verification.get('fail_count', 0)}、"
        f"warn {verification.get('warn_count', 0)}。"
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
    result["runtime"]["script_versions"] = {"cite_py": _VERSION}
    result["runtime"]["elapsed_seconds"] = result.get("runtime", {}).get("elapsed_seconds", 0)
    C.write_result(result)
    print(json.dumps({"status": status, "entries": len(entries), "dedup": len(dedup),
                      "fail_count": verification.get("fail_count", 0)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("prepare", "dedup", "renumber", "place", "anchor", "insert",
                                    "check", "verify", "selftest", "finalize"):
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
        outcome = cmd_renumber(wk_dir, result)
        return 0 if outcome.get("ok") else 1
    if cmd == "place":
        cmd_place(wk_dir, result)
        return 0
    if cmd == "anchor":
        outcome = cmd_anchor(wk_dir, result,
                             reapply=(len(args) > 1 and args[1] == "--reapply"))
        return 0 if outcome.get("ok") else 1
    if cmd == "insert":
        anchor_id = args[1] if len(args) > 1 else None
        number = None
        if len(args) > 2:
            try:
                number = int(args[2])
            except ValueError:
                number = None
        outcome = cmd_insert(wk_dir, result, anchor_id, number)
        return 0 if outcome.get("ok") else 1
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
