#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""intro.py — 引言与相关工作写作：单脚本多子命令。

基于给定素材写出可直接进论文的引言与相关工作（研究背景/相关工作/研究空白/贡献），
引用落在具体论断上，交付可复核的来源清单与论断—来源映射。

子命令：
  prep      读素材（论文/摘要/文献库 + case.json 任务规格），建立来源记录，写 sources.json/task_spec.json + 早期 partial result
  sources   由 sources.json 生成 sources_used.md（编号来源清单）
  check     机械校验：四段齐全且按序、每条引用可回来源、相关工作有分组比较、空白由引用推出、贡献有锚点、论断可映射
  selftest  用正/负例夹具真实走一遍 check，验证校验器本身可用（非内联重写）
  map       由 claim_map.json 生成 claim_source_map.md
  renumber  删除来源 N 后统一重编号：正文 [M]、claim_map、gap_response_map、comparison_matrix、
            sources.json（含 source_documents 键）与 verification.json 一并前移，每个移动的编号
            写入 change_log 一条记录
  tick      把已用模型请求数与耗时写回 result.json runtime（预算追踪，机械可复核）
  finalize  无条件组装 manuscript.md + sources_used.md + claim_source_map.md + change_log.md + result.json

用法：python3 intro.py prep|sources|check|selftest|map|renumber|tick|finalize
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

__version__ = "1.5.1"

import _common as C
from citation_style import resolve_author_year
from comparison_matrix import audit_gap_basis, audit_matrix

# ---------------------------------------------------------------------------
# 双语容差正则四组（原 BANNED_PHRASES 升级为四组带容差正则）：
#   空转（VAGUE，7 条）→ banned_phrase_in；空白夸大（GAP_OVERCLAIM，6 条，空白段
#   专用）→ gap_overclaims_literature；贡献夸大（CONTRIBUTION_OVERCLAIM，7 条，
#   贡献段 + 本文自称）→ contribution_overclaim_in；占位符（PLACEHOLDER）→
#   placeholder_in。全部忽略大小写，容忍常见修饰/连接词变体。
# ---------------------------------------------------------------------------

# 1) 空转铺垫（VAGUE）："in recent years"/"近年来…广泛关注" 等 7 条
_BANNED_VAGUE = [
    re.compile(r"近年来.{0,14}(?:受到|获得|赢得|引起|引发).{0,8}(?:广泛|高度|大量|越来越多的)?关注"),
    re.compile(r"随着(?:人工智能|深度学习|大模型|大规模语言模型|AI).{0,6}的?(?:发展|兴起|出现|进步|成熟)"),
    re.compile(r"众所周知"),
    re.compile(r"越来越多的(?:研究|工作|论文|方法|学者)"),
    re.compile(r"近年来.{0,14}(?:取得|获得|实现了?)(?:长足|飞速|迅速|巨大|显著)(?:进步|发展|成就|突破)"
               r"|近年来.{0,8}(?:长足|飞速|迅速)发展"),
    re.compile(r"(?:革命性|颠覆性|里程碑式|划时代)(?:的)?(?:突破|进展|成果|技术)?"),
    re.compile(r"\bin recent years\b.{0,80}(?:attract(?:ed|ing)?\s+(?:significant|widespread|considerable|growing|increasing)\s+attention"
               r"|has\s+become\s+(?:a\s+)?(?:hot|popular)\s+(?:topic|area))"
               r"|\b(?:with|due to)\s+the\s+(?:rapid\s+)?development\s+of\s+(?:deep learning|artificial intelligence|large language models|LLMs?)\b"
               r"|\bit is well[- ]known that\b", re.I),
]

# 2) 研究空白夸大（GAP_OVERCLAIM）："no study has"/"尚无研究"/"首次" 等 6 条
#    （空白段专用；被「所引/所审阅文献范围内」限定豁免）
_GAP_OVERCLAIM = [
    re.compile(r"尚无.{0,24}(?:研究|工作|文献|方法|报道)", re.I),
    re.compile(r"(?:从未|无人|没有任何(?:研究|工作)).{0,20}(?:研究|探索|解决|报道|尝试)", re.I),
    re.compile(r"(?:首次|率先|第一次|首度).{0,12}(?:提出|研究|探索|报道|证明|实现|解决)", re.I),
    re.compile(r"\bno\s+(?:prior|previous|existing|published)?\s*(?:study|studies|work|research)\b"
               r"(?:.{0,40}?\b(?:has|have)\b)?\s*(?:ever\s+)?"
               r"(?:addressed|studied|examined|explored|investigated|solved|reported)\b", re.I),
    re.compile(r"\b(?:this\s+is\s+)?the\s+first\s+(?:study|work|paper|method|approach)\s+(?:to|that|ever)\b"
               r"|\bto\s+the\s+best\s+of\s+our\s+knowledge.{0,30}\b(?:no|none)\b", re.I),
    re.compile(r"\blittle\s+(?:is\s+known|attention\s+has\s+been\s+paid|work\s+exists)\b"
               r"|\bno\s+(?:prior|previous|existing)\s+(?:work|study|studies)\s+(?:on|of|about)\b", re.I),
]

# 3) 贡献夸大（CONTRIBUTION_OVERCLAIM）："outperforms all"/"彻底解决" 等 7 条
#    （贡献段 + 全文「本文/we」自称句；不拦截有出处的"当时最佳"等相对表述）
_CONTRIB_OVERCLAIM = [
    re.compile(r"彻底(?:解决|克服|攻克|消除|根治)"),
    re.compile(r"完全(?:解决|消除|克服|取代|攻克)"),
    re.compile(r"(?:完美|无懈可击)(?:地)?(?:解决|实现|完成)"),
    re.compile(r"(?:远超|远远优于|彻底超越)(?:所有|一切|任何)?(?:现有|已有|此前)?"),
    re.compile(r"\b(?:outperforms|outperformed|surpasses|surpassed|beats|beat)\s+(?:all|every|any)\s+"
               r"(?:existing|prior|previous|known)?\s*(?:baselines?|methods?|systems?|approaches?)?\b", re.I),
    re.compile(r"\b(?:completely|fully|entirely|totally)\s+(?:solves|solved|solving|eliminates|resolves|overcomes|removes)\b", re.I),
    re.compile(r"\b(?:achieves|achieved|achieve|reaches|reach)\s+(?:perfect|near-perfect|100%)\s+(?:accuracy|performance|results?)\b", re.I),
]

# 4) 占位符（PLACEHOLDER）：TODO/TBD/FIXME/待补引/[?] 等未完成标记
_PLACEHOLDER = re.compile(
    r"\bTODO\b|\bTBD\b|\bFIXME\b|待补引|待补文献|此处补引|待补引用|\[待引[^\]]*\]|【待补[^】]*】|\[\?{1,3}\]", re.I,
)

_PRIOR_WORK_HINT = re.compile(
    r"(20\d\d|19\d\d|等人|et al\.|提出|表明|发现|实现|报告|采用|改进|达到|"
    r"propose|proposed|show|showed|report|reported|achieve|achieved|adopt|adopted|present|demonstrate)"
)

_AUTHOR_JUDGE_HINT = re.compile(
    r"【作者判断】|本文|我们|our |this paper|in this paper|"
    r"we propose|we present|we introduce|we develop|we design|we show|we demonstrate|"
    r"we report|we study|we address|we solve|we contribute|本文提出|本文认为",
    re.IGNORECASE,
)

# (组名, 匹配模式) —— 用于确认四段齐全与顺序；匹配位置必须按 背景<相关工作<空白<贡献 递增
_SECTION_MARKERS = [
    ("background", r"(研究背景|背景|引言|Introduction|Background)"),
    ("related_work", r"(相关工作|Related\s*Work)"),
    ("gap", r"(研究空白|研究缺口|空白|Research\s*Gap|Gap|未解决)"),
    ("contributions", r"(贡献|Contributions?|本文贡献|主要贡献)"),
]

_GROUPING_HINTS = re.compile(
    r"(相比之下|与之相比|不同于|相比之下|相比|对比|比较|另一方面|相反|然而|分组|"
    r"按\s*(问题|方法|数据|任务|设定|技术路线|评价)|问题设定|方法路线|数据与评价|评价方式|"
    r"标签依赖|场景假设|in\s*contrast|whereas|compared|unlike|dimension|categor)",
    re.IGNORECASE,
)

# 相关工作里出现 ≥2 个不同「路线/方法词」才认为真做了分组比较（避免只写一句「已有方法」也过）。
_ROUTE_WORDS = re.compile(
    r"(规则方法|统计方法|学习方法|深度学习|机器学习|符号方法|神经方法|"
    r"基于[^，。,\s]{0,10}的方法|方法|框架|模型|路线|技术|策略|范式|"
    r"approach|framework|model|method|strategy|technique)",
    re.IGNORECASE,
)

_ANCHOR_HINTS = re.compile(
    r"(图\s*\d+|表\s*\d+|第\s*[0-9一二三四五六七八九十]+\s*[章节]|§|Section\s*\d+|"
    r"Fig(?:ure)?\.?\s*\d+|Table\s*\d+|Eq(?:uation)?\.?\s*\d+|公式|实验|方法部分|结果|数据)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# 输入发现 / 来源解析（.json/.bib/.ris）
# ---------------------------------------------------------------------------

def _parse_bib_fields(rec: str) -> dict:
    """解析 BibTeX 字段，支持嵌套花括号与带引号/转义的字符串值。"""
    fld = {}
    for m in re.finditer(r"([A-Za-z][\w-]*)\s*=\s*(\{|\")", rec):
        key = m.group(1).lower()
        opench = m.group(2)
        i = m.end()
        val = []
        if opench == "{":
            depth = 1
            while i < len(rec) and depth > 0:
                ch = rec[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
                val.append(ch)
                i += 1
        else:
            while i < len(rec):
                ch = rec[i]
                if ch == "\\" and i + 1 < len(rec):
                    val.append(rec[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    break
                val.append(ch)
                i += 1
        fld[key] = "".join(val).strip()
    return fld


def _find_sources(in_dir: Path) -> list:
    """发现并解析来源素材，返回 [{key,title,authors,year,venue,doi,number}]。"""
    sources = []
    disc = C.discover_inputs(in_dir)
    for rel in disc["files"]:
        p = Path(rel)
        low = p.name.lower()
        if low.endswith((".bib", ".ris")):
            continue
        if low.endswith(".json") and "case" not in low:
            try:
                d = C.read_json(p)
                items = d if isinstance(d, list) else d.get("sources", d.get("references", d.get("papers", [])))
                if isinstance(items, list):
                    for it in items:
                        if isinstance(it, dict):
                            authors = it.get("authors") or it.get("author") or it.get("au") or ""
                            sources.append({
                                "key": str(it.get("id") or it.get("key") or it.get("citekey") or f"s{len(sources) + 1}"),
                                "title": str(it.get("title") or it.get("ti") or ""),
                                "authors": " and ".join(map(str, authors)) if isinstance(authors, list) else str(authors),
                                "year": str(it.get("year") or it.get("py") or ""),
                                "venue": str(it.get("venue") or it.get("journal") or it.get("jo") or ""),
                                "doi": str(it.get("doi") or it.get("do") or ""),
                                "metadata_file": Path(rel).relative_to(in_dir).as_posix(),
                                "text_file": str(it.get("text_file") or it.get("file") or ""),
                                "abstract": str(it.get("abstract") or ""),
                                "access": str(it.get("access") or ""),
                                "limitation": str(it.get("limitation") or ""),
                            })
            except Exception:
                continue
    for rel in disc["files"]:
        p = Path(rel)
        low = p.name.lower()
        if low.endswith(".bib"):
            try:
                for rec in re.split(r"(?=@\w+\s*\{)", C.read_text(p)):
                    m = re.match(r"@(\w+)\s*\{\s*([^,]+),", rec)
                    if not m:
                        continue
                    fld = _parse_bib_fields(rec)
                    sources.append({
                        "key": m.group(2).strip(),
                        "title": fld.get("title", ""),
                        "authors": fld.get("author", ""),
                        "year": fld.get("year", ""),
                        "venue": fld.get("journal", fld.get("booktitle", "")),
                        "doi": fld.get("doi", ""),
                        "metadata_file": Path(rel).relative_to(in_dir).as_posix(),
                        "abstract": fld.get("abstract", ""),
                    })
            except Exception:
                continue
        elif low.endswith(".ris"):
            try:
                cur = None
                for line in C.read_text(p).splitlines():
                    if line.startswith("TY  -"):
                        cur = {}
                    elif line.startswith("ER  -"):
                        if cur:
                            sources.append({
                                "key": cur.get("id", f"s{len(sources) + 1}"),
                                "title": cur.get("ti", ""),
                                "authors": cur.get("au", ""),
                                "year": cur.get("py", ""),
                                "venue": cur.get("jo", cur.get("t2", "")),
                                "doi": cur.get("do", ""),
                                "metadata_file": Path(rel).relative_to(in_dir).as_posix(),
                                "abstract": cur.get("ab", ""),
                            })
                        cur = None
                    elif cur is not None and "  - " in line:
                        tag, val = line.split("  - ", 1)
                        cur[tag.strip().lower()] = val.strip()
            except Exception:
                continue
    seen = set()
    uniq = []
    for s in sources:
        if s["key"] and s["key"] not in seen:
            seen.add(s["key"])
            uniq.append(s)
    for i, s in enumerate(uniq, start=1):
        s["number"] = i
    return uniq


def _find_task_spec(case: dict) -> dict:
    """从 case.json 递归提取任务规格（目标期刊/语言/引用格式/体裁/受众）。

    genre 与 audience 是两个独立字段：各自保存，绝不互相覆盖
    （此前合并为一个键会导致 audience 覆盖 genre）。
    """
    spec = {}
    if isinstance(case, dict):
        for key, value in case.items():
            k = str(key).lower()
            if k in ("target_journal", "journal", "venue", "targetjournal") and value:
                spec["target_journal"] = str(value)
            elif k in ("language", "lang") and value:
                spec["language"] = str(value)
            elif k in ("citation_format", "citation_style", "cite_format", "csl", "style") and value:
                spec["citation_format"] = str(value)
            elif k in ("genre", "体裁") and value:
                spec["genre"] = str(value)
            elif k in ("audience", "受众") and value:
                spec["audience"] = str(value)
        for value in case.values():
            sub = _find_task_spec(value)
            for k2, v2 in sub.items():
                spec.setdefault(k2, v2)
    elif isinstance(case, list):
        for item in case:
            sub = _find_task_spec(item)
            for k2, v2 in sub.items():
                spec.setdefault(k2, v2)
    return spec


# ---------------------------------------------------------------------------
# prep
# ---------------------------------------------------------------------------

def _requested_sections(case, task):
    """Use explicit section requests; keep the four-part default for full manuscripts."""
    names = {name for name, _ in _SECTION_MARKERS}
    aliases = {"introduction": "background", "research_background": "background",
               "research_gap": "gap", "contribution": "contributions",
               "研究背景": "background", "相关工作": "related_work",
               "研究空白": "gap", "贡献": "contributions"}
    declared = case.get("required_sections") if isinstance(case, dict) else None
    if not declared:
        match = re.search(r"(?im)^\s*(?:[-*]\s*)?(?:required sections|指定章节|必写章节)\s*[:：]\s*([^\n]+)", task)
        declared = re.split(r"[,，、;；/]", match[1]) if match else None
    if isinstance(declared, str):
        declared = re.split(r"[,，、;；/]", declared)
    if not isinstance(declared, list):
        contract = C.find_output_contract(case)
        if isinstance(contract, dict):
            properties = contract.get("properties", contract)
            fields = contract.get("required", list(properties)) if isinstance(properties, dict) else []
            declared = contract.get("fields", fields)
        else:
            declared = contract
        if not isinstance(declared, list) or any(field in declared for field in ("manuscript", "text", "manuscript_path")):
            return []
        declared = [item for item in declared if isinstance(item, str) and item in (names | aliases.keys())]
    normalized = [re.sub(r"[\s-]+", "_", str(item).strip().lower()) for item in declared]
    sections = [aliases.get(item, item) for item in normalized]
    return list(dict.fromkeys(sections)) if all(item in names for item in sections) else []


# ---------------------------------------------------------------------------
# 任务模式分流（v1.5 新增）：prep 解析 task.md（+ case.json），判
# full / related_work_only / rewrite / contribution_check 四种模式。
# 判定顺序：显式声明（case.json 的 task_mode/mode 或 task.md「任务模式：」行）
#   > 结构启发式（required_sections 只声明相关工作/贡献）
#   > 关键词（改写/仅相关工作/核对贡献）
#   > 默认 full。
# 信号冲突或歧义时保守退回 full（误判只多查，漏查才危险）。
# ---------------------------------------------------------------------------

_TASK_MODES = ("full", "related_work_only", "rewrite", "contribution_check")
_ALL_FOUR = ["background", "related_work", "gap", "contributions"]

_MODE_DECLARE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?(?:任务模式|task[\s_]*mode|mode|模式)\s*[:：]\s*([^\n]+)")
_REWRITE_KW = re.compile(
    r"(?:改写|重写|润色|重述|\brewrite\b|\brephrase\b|\brevise\b|\bpolish\b|\brefine\b)", re.I)
_RELATED_ONLY_KW = re.compile(
    r"(?:仅|只)(?:需|需要|要求|写|要).{0,6}相关工作|\brelated\s+work\s+only\b"
    r"|\bonly\b.{0,14}\brelated\s+work\b", re.I)
_CONTRIB_CHECK_KW = re.compile(
    r"(?:核对|核查|检查|审校|审计).{0,8}贡献|贡献.{0,4}(?:核对|核查|检查|审计)"
    r"|\b(?:verify|check|audit)\b.{0,14}\bcontributions?\b", re.I)


def _classify_task_mode(task: str, case: dict, declared_sections) -> str:
    """判任务模式；显式声明 > 结构 > 关键词 > full，冲突/歧义保守退回 full。"""
    task = task or ""
    explicit = ""
    if isinstance(case, dict):
        explicit = str(case.get("task_mode") or case.get("mode") or "").strip().lower()
    if not explicit:
        match = _MODE_DECLARE.search(task)
        if match:
            explicit = match.group(1).strip().lower()
    if explicit:
        norm = re.sub(r"[^a-z\u4e00-\u9fff]", "", explicit)
        mode = None
        if norm in ("full", "完整", "四段", "四段式", "全文"): mode = "full"
        elif norm in ("relatedworkonly", "仅相关工作", "只写相关工作", "仅相关"): mode = "related_work_only"
        elif norm in ("rewrite", "改写", "重写", "润色"): mode = "rewrite"
        elif norm in ("contributioncheck", "贡献核对", "核对贡献", "贡献检查", "贡献核查"): mode = "contribution_check"
        if mode:
            # 冲突保守：声明子集模式但 case 明示四段全要（顺序无关）→ full
            if (mode in ("related_work_only", "contribution_check")
                    and set(declared_sections or []) >= set(_ALL_FOUR)):
                return "full"
            return mode
        # 显式值不认识：不采用，落入关键词启发式（保守）
    if declared_sections == ["related_work"]:
        return "related_work_only"
    if declared_sections == ["contributions"]:
        return "contribution_check"
    matched = [name for name, pattern in (
        ("rewrite", _REWRITE_KW),
        ("related_work_only", _RELATED_ONLY_KW),
        ("contribution_check", _CONTRIB_CHECK_KW),
    ) if pattern.search(task)]
    if len(matched) == 1:
        return matched[0]
    return "full"  # 0 组或多组（歧义）都保守退回 full


def _read_corpus_files(in_dir: Path) -> dict:
    """Read text by relative path, preserving file and line boundaries."""
    parts = {}
    pdf_deadline = time.monotonic() + 90
    for rel in C.discover_inputs(in_dir)["files"]:
        p = Path(rel)
        low = p.name.lower()
        if low == "case.json" or low.startswith(("task.", "readme.")):
            continue
        if p.suffix.lower() in (".txt", ".md", ".markdown"):
            parts[Path(rel).relative_to(in_dir).as_posix()] = C.read_text(p)
        elif p.suffix.lower() == ".pdf":
            remaining = pdf_deadline - time.monotonic()
            if remaining <= 0:
                continue
            rc, extracted, _ = C.run_cmd(["pdftotext", "-layout", str(p), "-"], timeout=min(20, remaining))
            if rc == 0:
                parts[Path(rel).relative_to(in_dir).as_posix()] = extracted
        elif p.suffix.lower() in (".html", ".htm"):
            parts[Path(rel).relative_to(in_dir).as_posix()] = re.sub(r"<[^>]+>", " ", C.read_text(p))
    return {name: value for name, value in parts.items() if value.strip()}


def _source_documents(sources, files):
    """Bind documents by explicit input path or unique citation-key filename."""
    documents = {}
    for source in sources:
        relative = source.get("text_file")
        if relative:
            names = [Path(relative).as_posix()]
            if source.get("metadata_file"):
                names.append((Path(source["metadata_file"]).parent / relative).as_posix())
            candidates = [name for name in dict.fromkeys(names) if name in files]
        else:
            candidates = [name for name in files
                          if Path(name).stem.casefold() == source["key"].casefold()]
        entries = []
        if len(candidates) == 1:
            name = candidates[0]
            if Path(name).suffix.lower() == ".pdf":
                for page, text in enumerate(files[name].split("\f"), 1):
                    if text.strip():
                        entries.append({"file": name, "access": "pdf_text",
                                        "page": page, "text": text})
            else:
                entries.append({"file": name, "access": "text", "text": files[name]})
        if source.get("abstract"):
            entries.append({"file": source["metadata_file"], "access": "abstract",
                            "text": source["abstract"]})
        documents[str(source["number"])] = entries
    return documents


def _documents_for_sources(sources_data: dict) -> dict:
    """Per-source documents for verification; rebuild from material_files when
    sources.json predates source_documents (so quotes are still checked against
    the cited source's own file instead of silently skipping verification)."""
    documents = sources_data.get("source_documents")
    if isinstance(documents, dict) and documents:
        return documents
    sources = sources_data.get("sources", [])
    files = sources_data.get("material_files", {}) or {}
    return _source_documents(sources, files) if sources else {}


def _classify_source_access(source: dict, entries: list) -> str:
    """按可核验程度给来源分 access 级（full_text/relevant_excerpt/abstract_only/
    metadata_only/second_hand/unreadable）。

    优先采用元数据显式声明的 access；否则按实际可读材料推断：
    有可读正文但标注为「该文献自身全文不在输入中/并非来源论文自身文本」等
    二手摘录标记 → second_hand；无可读正文有摘要 → abstract_only；
    声明了 text_file 但读不到 → unreadable；什么都没有 → metadata_only。
    """
    explicit = str(source.get("access") or "").strip().lower()
    if explicit in _ACCESS_RANK:
        return explicit
    readable = [e for e in entries if e.get("access") in ("text", "pdf_text")]
    if readable:
        raw = " ".join(e.get("text", "") for e in readable)
        full = C.normalize_quote(raw)
        head = full[:900]
        if _SECOND_HAND_MARKER.search(head):
            return "second_hand"
        if _looks_full_text(raw):
            return "full_text"
        return "relevant_excerpt"
    if any(e.get("access") == "abstract" for e in entries):
        return "abstract_only"
    if str(source.get("text_file") or "").strip():
        return "unreadable"
    return "metadata_only"


def _quote_matches(quote: str, text: str) -> bool:
    """Normalized, hyphen-tolerant substring match for verbatim quotes.

    Beyond NFKC + whitespace collapse, hyphens are treated as optional on both
    sides, so "rule-based" matches "rule based" and "rulebased" (line-broken
    or style-variant hyphenation in the source file must not hide a real hit).
    """
    quote = C.normalize_quote(quote)
    text = C.normalize_quote(text)
    if not quote:
        return False
    if quote in text:
        return True
    return "-" in quote and quote.replace("-", "") in text.replace("-", "")


def _quote_locations(entries, quote):
    hits = []
    for doc in entries:
        text = doc["text"]
        if not _quote_matches(quote, text):
            continue
        hit = {"file": doc["file"], "access": doc["access"]}
        if "page" in doc:
            hit["page"] = doc["page"]
        if doc["access"] == "text":
            # Prefer an exact line; multi-line matches retain the file.
            for line, raw in enumerate(text.splitlines(), 1):
                if _quote_matches(quote, raw):
                    hit["line"] = line
                    break
        hits.append(hit)
    return hits


# 引句 token：允许内部撇号（doesn't/can't）与小数点（e.g./95.6），使否定缩略形式
# 保持为单个 token，避免 "doesn't" 被拆成 ["doesn","t"] 后丢失否定极性。
_QUOTE_TOKEN = re.compile(r"[A-Za-z0-9]+(?:[.'][A-Za-z0-9]+)*|[\u4e00-\u9fff]")
_NUMBER_TOKEN = re.compile(r"\d+(?:\.\d+)*")
# 正文引用标记 [N]/[N,M]/[N-M] 不是引句内容；进入 token 级模糊匹配前统一剔除，
# 避免窗口里出现 [48] 这类引用编号被误当「数字篡改」。
_CITE_MARK = re.compile(r"\[\d+(?:\s*[-–,]\s*\d+)*\]")
_NEG_TOKENS = {
    "not", "no", "never", "without", "cannot", "cant", "none", "nothing",
    "absent", "lack", "lacks", "lacking", "fail", "fails", "failed", "non",
    "can't", "don't", "doesn't", "didn't", "isn't", "aren't", "wasn't", "weren't",
    "hasn't", "haven't", "hadn't", "couldn't", "shouldn't", "wouldn't", "won't",
    "mustn't", "needn't", "shan't", "ain't",
    "不", "无", "非", "未", "没", "没有", "无法", "不能", "从未", "缺乏", "缺少", "并未",
}


def _quote_tokens(text: str) -> list:
    cleaned = _CITE_MARK.sub(" ", C.normalize_quote(text).lower())
    return _QUOTE_TOKEN.findall(cleaned)


def _number_tokens(text: str) -> tuple:
    cleaned = _CITE_MARK.sub(" ", C.normalize_quote(text))
    return tuple(sorted(set(_NUMBER_TOKEN.findall(cleaned))))


def _negation_polarity(text: str) -> str:
    tokens = set(_quote_tokens(text))
    return "negative" if (tokens & _NEG_TOKENS) else "positive"


def _quote_verify(entries, quote):
    """逐字核对优先；未逐字命中时做模糊匹配（token 相似度阈值 0.85/0.70）。

    模糊命中必须同时通过两关：引句里的每个数字 token 都出现在匹配源窗口
    （出现源窗口没有的数字 → 数值篡改）、否定极性一致（相反 → 极性翻转），
    否则拒绝（返回 rejection 原因）；0.85 以上为强模糊命中（match=fuzzy），
    0.70–0.85 为弱模糊命中（match=fuzzy_weak，只用于定位提示）。
    纯 CJK 短引句不模糊匹配。
    """
    exact = _quote_locations(entries, quote)
    if exact:
        return exact, None
    quote_text = C.normalize_quote(quote)
    q_tokens = _quote_tokens(quote_text)
    if len(q_tokens) < 4:
        return [], None
    if not any(1 for t in q_tokens if re.search(r"[A-Za-z0-9]", t)) and len(q_tokens) < 10:
        return [], None  # 纯 CJK 且过短：逐字未命中即视为未找到，避免字面巧合
    best_sim, best_doc, best_window = 0.0, None, ""
    for doc in entries:
        t_tokens = _quote_tokens(doc.get("text", ""))
        for start in range(max(1, len(t_tokens) - len(q_tokens) + 1)):
            window = t_tokens[start:start + len(q_tokens)]
            overlap = 0
            for token in set(q_tokens):
                overlap += min(window.count(token), q_tokens.count(token))
            sim = overlap / len(q_tokens)
            if sim > best_sim:
                best_sim, best_doc, best_window = sim, doc, " ".join(window)
    if best_sim < 0.70:
        return [], None
    # 数值篡改只拦「引句里出现了源窗口没有的数字」：诚实转述省略源句中的
    # 表号/图号或邻近指标数字（如 "Table 1"）不应被误判为数字篡改。
    quote_nums = _number_tokens(quote_text)
    if not set(quote_nums) <= set(_number_tokens(best_window)):
        return [], "number_mismatch"
    if _negation_polarity(quote_text) != _negation_polarity(best_window):
        return [], "polarity_flip"
    hit = {"file": best_doc["file"], "access": best_doc["access"],
           "match": "fuzzy" if best_sim >= 0.85 else "fuzzy_weak",
           "similarity": round(best_sim, 3)}
    if "page" in best_doc:
        hit["page"] = best_doc["page"]
    return [hit], None




def _starter_draft(sources, documents, language):
    """Build a clearly unfinished draft from actual source excerpts."""
    english = str(language or "").lower() in ("en", "english", "en-us", "en-gb")
    if english:
        labels = ("Background", "Related Work", "Research Gap", "Contributions")
        notes = (
            "Author review: connect the material to the research question and its setting.",
            "Working excerpts. Compare the studies under matched evaluation conditions.",
            "Pending: infer a bounded gap only after comparing the studies' documented limitations.",
            "Pending: connect each contribution to the target manuscript or an observed result.",
        )
    else:
        labels = ("研究背景", "相关工作", "研究空白", "贡献")
        notes = (
            "待补写：从材料定位本文的问题设定与研究背景。",
            "以下为可核对的材料摘录，待按同一条件分组比较。",
            "待确认：先对照文献的明确局限，再限定研究空白的适用范围。",
            "待确认：将每项贡献对应到本文方法、图表或实际结果。",
        )
    sections = [f"## {label}\n\n{note}" for label, note in zip(labels, notes)]
    excerpts = []
    for source in sources[:12]:
        number = source["number"]
        entries = documents.get(str(number), [])
        title = " ".join(source["title"].split()) or source["key"]
        if not entries:
            notice = "Source text unavailable." if english else "缺少可读原文。"
            excerpts.append(f"- {title} · {notice}")
            continue
        doc = next((entry for entry in entries if entry["access"] == "abstract"), entries[0])
        quote = " ".join(doc["text"].split())
        if len(quote) > 300:
            quote = quote[:300].rsplit(" ", 1)[0] or quote[:300]
        position = doc["file"]
        if "page" in doc:
            position += f" · p. {doc['page']}"
        excerpts.append(f"- {title} · {position}\n\n  > {quote}")
    if excerpts:
        sections[1] += "\n\n" + "\n\n".join(excerpts)
    return "\n\n".join(sections) + "\n"


def cmd_prep(in_dir: Path, wk_dir: Path, result: dict) -> list:
    sources = _find_sources(in_dir)
    wk_dir.mkdir(parents=True, exist_ok=True)
    material_files = _read_corpus_files(in_dir)
    corpus_text = "\n".join(material_files.values())
    brief = ["# 跨文献比较底稿", "", "| 文献编号 | 标题 | 比较维度 | 发现 | 评测范围 | 局限 |",
             "|---|---|---|---|---|---|"]
    for source in sources:
        title = " ".join(source["title"].split()).replace("|", "&#124;")
        brief.append(f"| {source['number']} | {title} | | | | |")
    (wk_dir / "comparison_brief.md").write_text("\n".join(brief) + "\n", encoding="utf-8")
    documents = _source_documents(sources, material_files)
    # access 分级：按可核验程度给每个来源标级（full_text/relevant_excerpt/
    # abstract_only/metadata_only/second_hand/unreadable），供 support 纪律与复核使用。
    for source in sources:
        source["access"] = _classify_source_access(source, documents.get(str(source["number"]), []))
    C.write_json(wk_dir / "sources.json", {"sources": sources, "count": len(sources),
                                           "corpus_text": corpus_text,
                                           "source_documents": documents,
                                           "material_files": material_files})

    disc = C.discover_inputs(in_dir)
    case = {}
    if disc["case_json"]:
        case = C.read_json(Path(disc["case_json"][0]), {}) or {}
    task_spec = _find_task_spec(case)
    task = C.read_text(Path(disc["task_md"][0])) if disc["task_md"] else ""
    if not task_spec.get("citation_format"):
        match = re.search(r"(?im)^\s*(?:[-*]\s*)?(?:citation (?:format|style)|引用格式|引文格式)\s*[:：]\s*([^\n]+)", task)
        if match:
            task_spec["citation_format"] = match[1].strip()
    task_spec["required_sections"] = _requested_sections(case, task)
    # 任务模式分流：full / related_work_only / rewrite / contribution_check
    # （显式声明 > 结构 > 关键词 > full；冲突/歧义保守退回 full），check 按模式
    # 启用对应检查子集；仅写进 task_spec/result，不改变既有字段结构。
    task_spec["task_mode"] = _classify_task_mode(task, case, task_spec["required_sections"])
    C.write_json(wk_dir / "task_spec.json", task_spec)
    # 任务规格的每个字段（含 genre/audience 两个独立字段）都写进 result 顶层，
    # 便于复核者直接核对体裁与受众是否按题面执行。
    for key in ("target_journal", "language", "citation_format", "genre", "audience", "task_mode"):
        if str(task_spec.get(key) or "").strip():
            result[key] = task_spec[key]
    starter_path = wk_dir / "starter_draft.md"
    early_path = C.output_dir() / "starter_draft.md"
    manuscript_path = wk_dir / "manuscript.json"
    if sources:
        starter = _starter_draft(sources, documents, task_spec.get("language"))
        starter_path.write_text(starter, encoding="utf-8")
        if not str(C.read_json(manuscript_path, {}).get("text") or "").strip():
            early_path.parent.mkdir(parents=True, exist_ok=True)
            early_path.write_text(starter, encoding="utf-8")
            result["artifacts"] = [{"path": str(early_path), "kind": "markdown"}]
            result["primary_result"] = {"manuscript_path": str(early_path), "partial_draft": True}
    else:
        starter_path.unlink(missing_ok=True)
        early_path.unlink(missing_ok=True)

    # 把来源逐条写进 result.sources（可逐条核对的引用清单），而不是只放一个计数。
    result["sources"] = [
        {
            "number": s["number"], "key": s["key"], "title": s["title"],
            "authors": s["authors"], "year": s["year"], "venue": s["venue"], "doi": s["doi"],
            "access": s.get("access", "metadata_only"),
        }
        for s in sources
    ]
    result["coverage"] = {"sources": len(sources), "task_spec": task_spec}
    if not sources:
        C.record_error(result, "no source materials found", "prep")
    return sources


# ---------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------

def cmd_sources(wk_dir: Path, out_dir: Path) -> str:
    sources = C.read_json(wk_dir / "sources.json", {}).get("sources", [])
    lines = ["# 使用来源清单", ""]
    for s in sources:
        meta = "; ".join(x for x in [s.get("authors"), s.get("year"), s.get("venue"), s.get("doi")] if x) or "unknown"
        access = s.get("access")
        access_tag = f" · access: {access}" if access else ""
        lines.append(f"- [{s['number']}] {s.get('title') or 'unknown'}. {meta}{access_tag}")
    out_dir.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines)
    try:
        (out_dir / "sources_used.md").write_text(text, encoding="utf-8")
    except Exception:
        pass
    return text


# ---------------------------------------------------------------------------
# 文本切分与引用提取
# ---------------------------------------------------------------------------

def _extract_citations(text: str) -> list:
    """提取正文 [N]、[3,5]、[3-5] 引用编号，去重排序。"""
    nums = []
    for m in re.finditer(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", text):
        for part in m.group(1).split(","):
            part = part.strip()
            if re.search(r"[-–]", part):
                a, b = re.split(r"[-–]", part)
                try:
                    nums.extend(range(int(a), int(b) + 1))
                except ValueError:
                    pass
            elif part.isdigit():
                nums.append(int(part))
    return sorted(set(nums))


def _shift_citation_token(token_text: str, drop: int) -> str:
    """Renumber one citation token ("2", "3,5", "2-4") after dropping source N.

    Numbers > drop shift down by 1; `drop` itself is removed; consecutive runs
    are re-compressed into ranges. Returns "" when nothing remains.
    """
    numbers = []
    for part in token_text.split(","):
        part = part.strip()
        if re.search(r"[-–]", part):
            a, b = re.split(r"[-–]", part)
            try:
                numbers.extend(range(int(a), int(b) + 1))
            except ValueError:
                pass
        elif part.isdigit():
            numbers.append(int(part))
    kept = sorted({n - 1 if n > drop else n for n in numbers if n != drop})
    if not kept:
        return ""
    parts, start, prev = [], kept[0], kept[0]
    for n in kept[1:]:
        if n == prev + 1:
            prev = n
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = n
    parts.append(str(start) if start == prev else f"{start}-{prev}")
    return ",".join(parts)


_CJK_RUN = re.compile(r"[\u4e00-\u9fff]{2,}")
_LATIN_TERM = re.compile(r"[A-Za-z][A-Za-z0-9-]{3,}")
_CJK_STOP = set("的了与和在被对对于及或等更也都其而且不之中为这那该并可但却还要能会从向把将上述这些那些以及因为所以如果虽然但是进行使用通过")


def _key_terms(fragment: str) -> set:
    """Meaningful content terms (CJK bigrams + long latin words) for bridging checks."""
    terms = set()
    for run in _CJK_RUN.findall(fragment):
        if len(run) <= 6 and not any(ch in _CJK_STOP for ch in run):
            terms.add(run)
        for i in range(len(run) - 1):
            bigram = run[i:i + 2]
            if not any(ch in _CJK_STOP for ch in bigram):
                terms.add(bigram)
    terms.update(m.casefold() for m in _LATIN_TERM.findall(fragment))
    return terms


def _bridge_warnings(spans: dict, canonical: list) -> list:
    """相邻段落之间须有共享关键词承接（题面"彼此承接"的机械信号）。

    只比较相邻两段中内容足够多的段落：取前段尾部与后段头部的关键词集合，
    无交集记 warning（不判 fail，避免短段误伤）。
    """
    warnings = []
    present = [name for name in canonical if name in spans]
    for left, right in zip(present, present[1:]):
        left_body = re.sub(r"^#{1,6}\s*[^\n]*", "", spans[left]).strip()
        right_body = re.sub(r"^#{1,6}\s*[^\n]*", "", spans[right]).strip()
        if len(left_body) < 40 or len(right_body) < 40:
            continue
        left_terms = _key_terms(left_body[-80:])
        right_terms = _key_terms(right_body[:80])
        if left_terms and right_terms and not (left_terms & right_terms):
            warnings.append(f"section_bridge_weak={left}->{right}")
    return warnings


def _split_statements(text: str) -> list:
    """按换行 + 句末标点切成论断级片段（用于逐条核对引用/空转）。

    中文句号后常无空格，因此句末标点后用 `\\s*` 而不是 `\\s+`；先按换行切，
    再按句末标点切，保证"张三 [1] 表明…。李四 [2]…"能拆成两条分别核对。
    """
    parts = []
    for chunk in re.split(r"\n+", text):
        boundary = r"(?<=[。！？!?])\s*|(?<!et al\.)(?<!pp\.)(?<=\.)\s+(?!\[\d|[(（]\d{4})"
        for sub in re.split(boundary, chunk, flags=re.I):
            s = sub.strip()
            if s:
                parts.append(s)
    return parts


def _section_positions(text: str) -> dict:
    """Find section boundaries from headings, never from a word in prose."""
    headings = list(re.finditer(r"(?m)^ {0,3}#{1,6}[ \t]+([^\n]+)", text))
    spans = {}
    for i, heading in enumerate(headings):
        label = heading.group(1).strip().strip("#").strip()
        for name, pattern in _SECTION_MARKERS:
            if name in spans or not re.fullmatch(r"(?:\d+(?:\.\d+)*[.、]?\s+)?" + pattern, label, re.I):
                continue
            level = len(heading.group(0).lstrip().split()[0])
            end = next((other.start() for other in headings[i + 1:]
                        if len(other.group(0).lstrip().split()[0]) <= level), len(text))
            spans[name] = text[heading.start():end]
            break
    return spans


def _claim_text(text):
    return C.normalize_quote(re.sub(r"\[\d+(?:\s*[-–,]\s*\d+)*\]", "", text)).strip(" .。!！?？")


_BOUNDED_GAP = re.compile(
    r"所引|所审阅|给定材料|这些(?:研究|工作|文献)|上述(?:研究|工作|文献)"
    r"|\b(?:among|in) the (?:reviewed|cited|supplied|provided)\b", re.I,
)

# ---------------------------------------------------------------------------
# 空白两票制 + 词面交集 + access 分级 + 贡献动词强度（v1.4 新增机械校验）
# ---------------------------------------------------------------------------

_GAP_LATIN_TERM = re.compile(r"[A-Za-z][A-Za-z0-9-]{2,}")

# 空白词面交集只算实词：英文停用词/功能词（the/and/of/for/was/not/…）不得计票，
# 否则「the/and」这类词面重叠会让推不出来的空白误过。
_GAP_LATIN_STOP = {
    "a", "an", "the", "and", "or", "but", "nor", "so", "yet", "for", "of", "in",
    "on", "at", "to", "from", "by", "with", "about", "into", "over", "after",
    "before", "under", "above", "below", "between", "through", "during", "without",
    "against", "among", "amongst", "within", "upon", "near", "off", "out", "up",
    "down", "as", "is", "are", "was", "were", "be", "been", "being", "have", "has",
    "had", "having", "do", "does", "did", "doing", "will", "would", "shall",
    "should", "may", "might", "must", "can", "could", "not", "no", "nor", "such",
    "that", "this", "these", "those", "there", "here", "what", "which", "who",
    "whom", "whose", "when", "where", "why", "how", "it", "its", "their", "our",
    "your", "his", "her", "them", "they", "we", "you", "i", "he", "she", "me",
    "us", "am", "if", "then", "else", "while", "although", "though", "because",
    "since", "until", "unless", "than", "rather", "more", "most", "less", "least",
    "very", "just", "only", "own", "same", "too", "also", "both", "each", "every",
    "all", "any", "few", "some", "several", "many", "much", "one", "two", "other",
    "another", "again", "further", "once", "non", "via", "per", "vs", "versus",
    "etc", "eg", "ie", "doesn", "don", "didn", "wasn", "weren", "isn", "aren",
    "couldn", "shouldn", "wouldn", "hasn", "haven", "hadn",
}

# access 分级（来源可核验程度，越低越弱）：metadata_only 及以下禁标 support=direct
_ACCESS_ORDER = ["unreadable", "second_hand", "metadata_only", "abstract_only",
                 "relevant_excerpt", "full_text"]
_ACCESS_RANK = {name: i for i, name in enumerate(_ACCESS_ORDER)}
_DIRECT_SUPPORT_MIN_RANK = _ACCESS_RANK["abstract_only"]

_SECOND_HAND_MARKER = re.compile(
    r"(自身全文不在输入中|自身原文不在输入中|该文献.{0,8}全文不在输入中|原文不在输入中"
    r"|并非来源论文自身文本|并非该文献自身文本"
    r"|full text.{0,40}not.{0,20}(?:available|provided|in the input)"
    r"|not the source (?:paper|document))", re.I,
)

# 全文信号：正文中出现参考文献/结论等章节标题（且正文足够长）才判 full_text，
# 避免把长摘录误升为全文。
_FULL_TEXT_HEADING = re.compile(
    r"(?im)^\s*(?:references|bibliography|conclusion|acknowledgments?)\s*$",
)


def _looks_full_text(text: str) -> bool:
    """Auto-grade readable text as full_text when it carries a full-paper section
    (References/Bibliography/Conclusion) with enough body, or is long enough to be
    a complete paper; otherwise the text is only a relevant excerpt."""
    if not text:
        return False
    if len(text) >= 2000 and _FULL_TEXT_HEADING.search(text):
        return True
    return len(text) >= 20000


def _gap_terms(fragment: str) -> set:
    """实词词面：CJK 二字词 + ≥3 字符拉丁词，剔除停用词/功能词（空白词面交集用）。"""
    fragment = re.sub(r"\[\d+(?:\s*[-–,]\s*\d+)*\]", "", fragment or "")
    terms = _key_terms(fragment)
    terms.update(m.casefold() for m in _GAP_LATIN_TERM.findall(fragment))
    return {t for t in terms if t not in _GAP_LATIN_STOP}


def _gap_limitation_texts(sources, matrix_rows, gap_links):
    """source_number -> 非空 limitation 文本列表。

    局限来源：comparison_matrix 行（limitation 字段）、gap_response_map 链接的
    supporting_limitations（{source_number, limitation}）、sources.json 的
    limitation 字段。两票制的每票都要求该来源有非空 limitation。
    """
    by_number = {}
    for row in (matrix_rows or []):
        if not isinstance(row, dict):
            continue
        n = row.get("source_number")
        text = str(row.get("limitation") or "").strip()
        if type(n) is int and text:
            by_number.setdefault(n, []).append(text)
    for link in (gap_links or []):
        if not isinstance(link, dict):
            continue
        for entry in link.get("supporting_limitations", []) or []:
            if not isinstance(entry, dict):
                continue
            n = entry.get("source_number")
            text = str(entry.get("limitation") or "").strip()
            if type(n) is int and text:
                by_number.setdefault(n, []).append(text)
    for s in sources:
        n = s.get("number")
        text = str(s.get("limitation") or "").strip()
        if type(n) is int and text:
            by_number.setdefault(n, []).append(text)
    return by_number


def _source_access(sources, number) -> str | None:
    for s in sources:
        if s.get("number") == number:
            access = str(s.get("access") or "").strip().lower()
            return access or None
    return None


# 贡献动词强度校准表（8 级，强度越高论断越大）：贡献句动词强度不得超过其论断
# 映射（claim 文本或原文引句）所支持的强度 ≥2 级，否则 contribution_verb_strength_mismatch。
_VERB_STRENGTH_CLASSES = [
    (re.compile(r"\b(?:describes?|mentions?|summarizes?|surveys?|reviews?)\b"
                r"|概述|描述|提及|总结", re.I), 1),
    (re.compile(r"\b(?:adopts?|extends?|follows?|employs?|builds?\s+on)\b"
                r"|沿用|采用|扩展", re.I), 2),
    (re.compile(r"\b(?:improves?|enhances?|boosts?|optimizes?|advances?|improved|enhanced)\b"
                r"|改进|提升|增强|优化", re.I), 3),
    (re.compile(r"\b(?:achieves?|obtains?|reaches?|attains?|reports?|achieved|reported)\b"
                r"|达到|取得|获得|实现|报告", re.I), 4),
    (re.compile(r"\b(?:proposes?|introduces?|presents?|designs?|develops?|devises?|proposed|introduced)\b"
                r"|提出|引入|设计|构建|开发", re.I), 5),
    (re.compile(r"\b(?:demonstrates?|shows?|proves?|verifies?|validates?|confirms?|shown|proved)\b"
                r"|证明|表明|论证|显示|验证", re.I), 6),
    (re.compile(r"\b(?:solves?|resolves?|eliminates?|overcomes?|closes?|solved|resolved)\b"
                r"|解决|消除|攻克|克服", re.I), 7),
    (re.compile(r"\b(?:first|novel|unprecedented|pioneering|pioneers?)\b"
                r"|\bfor the first time\b|首创|首次|开创|独创|原创", re.I), 8),
]


def _verb_strength(fragment: str) -> int:
    best = 0
    for pattern, rank in _VERB_STRENGTH_CLASSES:
        if pattern.search(fragment):
            best = max(best, rank)
    return best


# ---------------------------------------------------------------------------
# 空白五测链（v1.5 新增）：gap_response_map 链接对象可选五字段
#   derived_from → inference_scope → consequence → target_response → target_evidence
# （均为来源引用/文本锚点）。只对「出现了五字段中任一字段」的链接核验链条完整性：
#   起点（derived_from）/终点（target_evidence）缺失 → fail；中间环节断裂 → warn。
# 旧数据没有五字段时不强制、不报。
# ---------------------------------------------------------------------------

_GAP_CHAIN_FIELDS = ("derived_from", "inference_scope", "consequence",
                     "target_response", "target_evidence")


def _gap_chain_checks(gap_links) -> tuple:
    issues, warnings = [], []
    for i, link in enumerate(gap_links or [], start=1):
        if not isinstance(link, dict):
            continue
        present = {field for field in _GAP_CHAIN_FIELDS
                   if str(link.get(field) or "").strip()}
        if not present:
            continue  # 未启用五测链的旧链接：不强制、不报
        missing = [field for field in _GAP_CHAIN_FIELDS if field not in present]
        if "derived_from" in missing:
            issues.append(f"gap_chain_start_missing=link{i}.derived_from")
        if "target_evidence" in missing:
            issues.append(f"gap_chain_end_missing=link{i}.target_evidence")
        middle = [field for field in missing
                  if field not in ("derived_from", "target_evidence")]
        if middle:
            warnings.append(f"gap_chain_broken=link{i}:{','.join(middle)}")
    return issues, warnings


# ---------------------------------------------------------------------------
# check：全部机械校验集中于此，check 与 selftest 共用
# ---------------------------------------------------------------------------

def _run_checks(sources: list, manuscript: dict, claim_map: dict, corpus_text: str = "",
                source_documents=None, citation_format="", required_sections=None,
                matrix_rows=None, gap_links=None, task_mode="full") -> dict:
    text = manuscript.get("text", "")
    style = str(citation_format or "").lower()
    author_year = bool(re.search(r"author|apa|harvard|著者|年份|authoryear", style))
    numeric_refs = _extract_citations(text)

    def references(statement):
        numeric = set(_extract_citations(statement))
        if author_year:
            resolved, _, _ = resolve_author_year(statement, sources)
            return numeric | resolved
        return numeric

    def normalized_claim(statement):
        if author_year:
            _, _, statement = resolve_author_year(statement, sources)
        return _claim_text(statement)

    citations = sorted(references(text))
    n_sources = len(sources)
    spans = _section_positions(text)
    issues, warnings = [], []

    if author_year:
        if numeric_refs:
            issues.append("citation_format_mismatch=author_year_expected")
        _, unresolved, _ = resolve_author_year(text, sources)
        issues.extend(f"author_year_unresolved={label}" for label in sorted(unresolved))

    # 1) 四段齐全 + 按 背景<相关工作<空白<贡献 顺序承接。
    #    任务模式只放宽「缺段」要求（related_work_only 只要求相关工作段、
    #    contribution_check 只要求贡献段、rewrite 按任务声明的必写章节且
    #    无声明时保守退回四段）；凡稿件中实际出现的段落，该段内部检查
    #    （分组比较/空白两票制/贡献锚点/动词强度等）照常执行——
    #    模式误判不会掩盖已写段落的问题。
    mode = task_mode if task_mode in _TASK_MODES else "full"
    if mode == "related_work_only":
        targets = ["related_work"]
    elif mode == "contribution_check":
        targets = ["contributions"]
    else:  # full 与 rewrite（rewrite 无声明章节时保守退回四段）
        targets = required_sections or [name for name, _ in _SECTION_MARKERS]
    canonical = [name for name in targets if name in spans]
    for name in targets:
        if name not in spans:
            issues.append(f"missing_section={name}")
    present_order = [name for name in spans if name in targets]
    if present_order and present_order != canonical:
        issues.append(f"section_order_wrong={','.join(present_order)}")
    # 1b) 相邻段落共享关键词（"彼此承接"的机械信号；仅告警，不判 fail）
    warnings.extend(_bridge_warnings(spans, targets))

    # 2) 每条引用可回来源
    for c in citations:
        if c < 1 or c > n_sources:
            issues.append(f"citation_without_source={c}")

    # 3) 空转铺垫 / 无引用断言 / 夸大 / 占位符（双语容差正则四组）
    contrib_statements = set(_split_statements(spans["contributions"])) if "contributions" in spans else set()
    for st in _split_statements(text):
        if any(pattern.search(st) for pattern in _BANNED_VAGUE):
            issues.append(f"banned_phrase_in={st[:30]}")
        if _PLACEHOLDER.search(st):
            issues.append(f"placeholder_in={st[:40]}")
        if st in contrib_statements or _AUTHOR_JUDGE_HINT.search(st):
            if any(pattern.search(st) for pattern in _CONTRIB_OVERCLAIM):
                issues.append(f"contribution_overclaim_in={st[:40]}")
        if re.search(_PRIOR_WORK_HINT, st) and not references(st) and not _AUTHOR_JUDGE_HINT.search(st):
            if re.search(r"(20\d\d|19\d\d|达到|实现|表明|发现|achieve|report|propose|show)", st):
                issues.append(f"unsourced_claim_in={st[:40]}")

    # 4) 有两项以上有效来源时，检查相关工作是否按路线比较。
    if "related_work" in spans:
        rw = spans["related_work"]
        has_grouping = bool(_GROUPING_HINTS.search(rw))
        has_multi_route = len(set(_ROUTE_WORDS.findall(rw))) >= 2
        if not has_grouping or not has_multi_route:
            if sum(1 for n in references(rw) if 1 <= n <= n_sources) < 2:
                warnings.append("related_work_comparison_needs_multiple_sources")
            else:
                issues.append("related_work_no_grouping")

    # 5) 研究空白必须由已引文献推出（题面"说得实"）——两票制 + 词面交集：
    #    每个带引用的空白句须 ≥2 篇已引工作支撑，且每篇有非空 limitation
    #    （comparison_matrix 行 / gap_response_map.supporting_limitations /
    #    sources.json 的 limitation 字段）；空白措辞与支撑文献 limitation 的
    #    词面交集须 ≥2 个实词，否则判「推不出来」。
    if "gap" in spans:
        gap_cites = references(spans["gap"])
        if not gap_cites:
            issues.append("gap_without_citation")
        limitation_texts = _gap_limitation_texts(sources, matrix_rows, gap_links)
        for statement in _split_statements(spans["gap"]):
            if any(p.search(statement) for p in _GAP_OVERCLAIM) and not _BOUNDED_GAP.search(statement):
                issues.append(f"gap_overclaims_literature={statement[:80]}")
            st_cites = [n for n in sorted(references(statement)) if 1 <= n <= n_sources]
            if st_cites:
                votes = [n for n in st_cites if n in limitation_texts]
                if len(votes) < 2:
                    issues.append(f"gap_under_supported=[{len(votes)}/2] {statement[:60]}")
                else:
                    st_terms = _gap_terms(statement)
                    underived_votes = []
                    for n in votes:
                        shared_n = set()
                        for lim in limitation_texts[n]:
                            shared_n |= (st_terms & _gap_terms(lim))
                        if len(shared_n) < 2:
                            underived_votes.append(n)
                    if underived_votes:
                        issues.append(f"gap_not_derived={statement[:60]}")

    # 5b) 空白五测链完整性（可选）：链接带五字段任一 → 核验推导链条，
    #     起点/终点缺失 → fail，中间断裂 → warn；无五字段的旧链接不报。
    chain_issues, chain_warnings = _gap_chain_checks(gap_links)
    issues.extend(chain_issues)
    warnings.extend(chain_warnings)

    # 6) 贡献条目必须可对照正文锚点（题面"对得上"）
    if "contributions" in spans:
        items = [s for s in _split_statements(spans["contributions"]) if len(s) >= 8]
        unanchored = [s[:30] for s in items if not _ANCHOR_HINTS.search(s)]
        if items and len(unanchored) == len(items):
            issues.append(f"contributions_missing_anchor={unanchored[0]}")

    # 6b) 贡献动词强度与论断映射强度匹配（8 类校准表：proposes≠improves 等）。
    #     贡献句动词强度超过其映射论断（claim 文本/原文引句）支持的强度 ≥2 级
    #     → contribution_verb_strength_mismatch（防"证据只支持改进、贡献写成解决"）。
    if "contributions" in spans:
        claims = claim_map.get("claims", [])
        contribution_statements = [s for s in _split_statements(spans["contributions"]) if len(s) >= 8]
        for st in contribution_statements:
            strength = _verb_strength(st)
            if not strength:
                continue
            st_norm = normalized_claim(st)
            st_refs = references(st)
            supported = 0
            for cl in claims:
                nums = cl.get("source_numbers", [])
                if not (type(nums) is list and nums and set(nums) <= st_refs):
                    continue
                claim_text = normalized_claim(str(cl.get("claim") or ""))
                if not (claim_text and claim_text in st_norm):
                    continue
                supported = max(supported, _verb_strength(claim_text))
                quote = str(cl.get("quote") or "").strip()
                if quote:
                    supported = max(supported, _verb_strength(quote))
            if supported and strength - supported >= 2:
                issues.append(f"contribution_verb_strength_mismatch={st[:40]}")

    # 7) 论断—来源映射完整性
    claims = claim_map.get("claims", [])
    claimed_numbers = set()
    corpus_norm = C.normalize_quote(corpus_text)
    cited_statements = [(statement, references(statement))
                        for statement in _split_statements(text)]
    mapped_statements = set()
    evidence_checks = []
    grounded_occurrences = set()
    for i, cl in enumerate(claims, start=1):
        nums = cl.get("source_numbers", [])
        if not nums:
            issues.append(f"claim_{i}_no_source")
        valid = bool(nums) and all(type(n) is int and 1 <= n <= n_sources for n in nums)
        if not valid and nums:
            issues.append(f"claim_source_unmapped={i}")
        anchor = str(cl.get("anchor", "")).strip()
        if not anchor:
            issues.append(f"claim_{i}_no_anchor")
        claim = normalized_claim(str(cl.get("claim") or ""))
        linked = [j for j, (statement, refs) in enumerate(cited_statements)
                  if valid and claim and claim in normalized_claim(statement) and set(nums) <= refs]
        if not linked:
            issues.append(f"claim_{i}_not_linked_to_cited_statement")
        else:
            for j in linked:
                mapped_statements.update((j, n) for n in nums)
            claimed_numbers.update(nums)
        quote = C.normalize_quote(str(cl.get("quote") or ""))
        quote_status = "not_provided"
        locators = []
        if quote:
            if source_documents is None:
                quote_status = "corpus_unavailable" if not corpus_norm else (
                    "found_in_corpus" if quote in corpus_norm else "not_found")
            elif valid:
                # 引句必须逐字核对该引用来源自己的原文文件（text/pdf_text），
                # 摘要条目不算原文文件；文件缺失时如实标 source_not_provided，
                # 绝不冒充 found_in_cited_source。逐字未命中时走模糊匹配
                # （阈值 0.85/0.70），引句出现源窗口没有的数字 → number_mismatch、
                # 否定极性相反 → polarity_flip，二者直接拒绝（篡改拦截）。
                cited_file_entries = {
                    number: [entry for entry in source_documents.get(str(number), [])
                             if entry.get("access") in ("text", "pdf_text")]
                    for number in dict.fromkeys(nums)
                }
                tamper = []
                for number in dict.fromkeys(nums):
                    hits, rejection = _quote_verify(cited_file_entries.get(number, []), quote)
                    if rejection:
                        tamper.append(rejection)
                    locators.extend({"source_number": number, **hit} for hit in hits)
                if locators:
                    quote_status = "found_in_cited_source"
                elif tamper:
                    rejection = sorted(set(tamper))[0]
                    quote_status = f"rejected_{rejection}"
                    issues.append(f"claim_{i}_quote_{rejection}=[{','.join(map(str, nums))}]")
                elif any(cited_file_entries.values()):
                    other_hits = any(
                        _quote_locations(entries, quote)
                        for other, entries in source_documents.items()
                        if str(other) not in {str(n) for n in nums})
                    quote_status = ("wrong_source" if quote in corpus_norm or other_hits
                                    else "not_found")
                else:
                    quote_status = "source_not_provided"
                    warnings.append(
                        f"claim_{i}_quote_source_not_provided=[{','.join(map(str, nums))}]")
            if quote_status in ("not_found", "wrong_source"):
                issues.append(f"claim_{i}_quote_{quote_status}")
        # access 纪律：claim.support=direct 仅当全部被引来源 access ≥ abstract_only
        # （metadata_only/second_hand/unreadable 及未知等级不得标 direct）。
        support = str(cl.get("support") or "").strip().lower()
        if support == "direct" and valid:
            weak = []
            for n in sorted(set(nums)):
                access = _source_access(sources, n)
                if access is None or _ACCESS_RANK.get(access, -1) < _DIRECT_SUPPORT_MIN_RANK:
                    weak.append(n)
            if weak:
                issues.append(f"claim_{i}_direct_support_unavailable=[{','.join(map(str, weak))}]")
        if linked and anchor:
            grounded_occurrences.update((j, hit["source_number"]) for j in linked for hit in locators)
        evidence_checks.append({"citation_linked": bool(linked) and bool(anchor),
                                "quote_status": quote_status, "quote_locators": locators})
    if source_documents is not None and "gap" in spans:
        gap_statements = set(_split_statements(spans["gap"]))
        for j, (statement, refs) in enumerate(cited_statements):
            if statement in gap_statements:
                for n in sorted(refs):
                    if (j, n) not in grounded_occurrences:
                        message = f"gap_citation_missing_source_excerpt=[{n}] {statement[:80]}"
                        if source_documents.get(str(n)):
                            issues.append(message)
                        else:
                            warnings.append(message)
    for c in citations:
        if c not in claimed_numbers:
            issues.append(f"citation_without_claim={c}")
    for j, (statement, refs) in enumerate(cited_statements):
        for n in sorted(refs):
            if (j, n) not in mapped_statements:
                issues.append(f"citation_occurrence_without_claim=[{n}] {statement[:70]}")

    # 8) 未被引用的来源仅告警，不判失败
    cited = set(citations)
    for s in sources:
        if s["number"] not in cited:
            warnings.append(f"source_unused={s['number']}")

    verification = {
        "citation_count": len(citations), "source_count": n_sources,
        "claim_count": len(claims), "issues": issues[:40], "warnings": warnings[:20],
        "fail_count": len(issues), "warn_count": len(warnings),
        "sections_found": sorted(spans.keys()),
        "required_sections": targets,
        "task_mode": mode,
        "cited_source_numbers": citations,
        "evidence_checks": evidence_checks,
    }
    return verification


def _order_of(name: str) -> int:
    return [m[0] for m in _SECTION_MARKERS].index(name)


def _task_mode_for(task_spec: dict) -> str:
    """task_spec.task_mode（prep 写入）；旧 task_spec 没有时按输入 task.md/case.json
    现算一次（判定失败保守退回 full），保证 v1.5 的 check 对旧工作目录同样生效。"""
    mode = str(task_spec.get("task_mode") or "").strip()
    if mode in _TASK_MODES:
        return mode
    disc = C.discover_inputs(C.input_dir())
    case = {}
    if disc["case_json"]:
        case = C.read_json(Path(disc["case_json"][0]), {}) or {}
    task = C.read_text(Path(disc["task_md"][0])) if disc["task_md"] else ""
    return _classify_task_mode(task, case, task_spec.get("required_sections"))


def cmd_check(wk_dir: Path, result: dict) -> dict:
    sources_data = C.read_json(wk_dir / "sources.json", {})
    sources = sources_data.get("sources", [])
    corpus_text = sources_data.get("corpus_text", "")
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    claim_map = C.read_json(wk_dir / "claim_map.json", {})
    task_spec = C.read_json(wk_dir / "task_spec.json", {})
    matrix = C.read_json(wk_dir / "comparison_matrix.json", {})
    gap_map = C.read_json(wk_dir / "gap_response_map.json", {})
    matrix_rows = matrix.get("rows", []) if isinstance(matrix, dict) else None
    gap_links = gap_map.get("links", []) if isinstance(gap_map, dict) else None
    verification = _run_checks(sources, manuscript, claim_map, corpus_text,
                               _documents_for_sources(sources_data), task_spec.get("citation_format", ""),
                               task_spec.get("required_sections"),
                               matrix_rows=matrix_rows, gap_links=gap_links,
                               task_mode=_task_mode_for(task_spec))
    _add_alignment_check(verification, manuscript.get("text", ""), wk_dir, sources_data,
                         task_spec.get("citation_format", ""))
    C.write_json(wk_dir / "verification.json", verification)
    result["verification"] = {"checks": [], "fail_count": verification["fail_count"],
                              "warn_count": verification["warn_count"]}
    result["coverage"] = {"citations": verification["citation_count"],
                          "sources": verification["source_count"],
                          "claims": verification["claim_count"],
                          "fail_count": verification["fail_count"],
                          "sections": verification["sections_found"]}
    C.write_result(result)
    print(json.dumps(verification, ensure_ascii=False))
    return verification


# ---------------------------------------------------------------------------
# selftest：用正/负例夹具真实走 _run_checks（不是内联重写校验逻辑）
# ---------------------------------------------------------------------------

def cmd_selftest(wk_dir: Path, result: dict) -> None:
    srcs = [
        {"number": 1, "key": "a", "title": "A", "authors": "A", "year": "2020", "venue": "J", "doi": "",
         "access": "relevant_excerpt", "limitation": "规则方法依赖版面模板，未覆盖扫描件"},
        {"number": 2, "key": "b", "title": "B", "authors": "B", "year": "2021", "venue": "C", "doi": "",
         "access": "full_text", "limitation": "学习式方法假设有文字层，未覆盖扫描件"},
        {"number": 3, "key": "c", "title": "C", "authors": "C", "year": "2022", "venue": "C", "doi": "",
         "access": "second_hand"},
    ]
    # 负例：挂空引用 + 无引用断言 + 空转 + 缺段 + 空白无引用 + 贡献无锚点
    bad_text = (
        "## 研究背景\n近年来受到广泛关注，相关研究越来越多。\n"
        "## 相关工作\n张等人提出了一个方法，达到了 95% 的准确率。[9] 表明该方法有效。\n"
        "## 研究空白\n现有方法仍存在不足，本文提出改进。\n"
        "## 贡献\n本文工作意义重大。"
    )
    bad_claims = {"claims": [{"claim": "张等人提出方法", "source_numbers": [9], "anchor": ""}]}
    bad = _run_checks(srcs, {"text": bad_text}, bad_claims)

    # 缺段负例：少"贡献"段
    missing_sec_text = "## 研究背景\n本文研究文档解析。\n## 相关工作\n[1] 提出规则方法。\n## 研究空白\n[1] 未覆盖扫描件。"
    missing_sec = _run_checks(srcs, {"text": missing_sec_text}, {"claims": []})

    # 正例：四段齐全、引用可回、有分组/空白引用/贡献锚点、映射完整
    good_text = (
        "## 研究背景\n文档解析需处理多栏版式与复杂表格，现有工具在真实论文上仍有局限。\n"
        "## 相关工作\n与 [1] 的规则方法不同，[2] 采用学习式方法；按方法路线分组比较，二者在标签依赖上取舍不同。\n"
        "## 研究空白\n上述工作 [1,2] 均假设有文字层，未覆盖扫描件，这构成本文空白。\n"
        "## 贡献\n(1) 提出端到端解析器（见第 3 节方法）；(2) 在表 1 中报告扫描件准确率 95%。"
    )
    good_claims = {"claims": [
        {"claim": "规则方法", "source_numbers": [1], "anchor": "相关工作第1段"},
        {"claim": "学习式方法", "source_numbers": [2], "anchor": "相关工作第1段"},
        {"claim": "均假设有文字层，未覆盖扫描件", "source_numbers": [1, 2], "anchor": "研究空白第1段"},
    ]}
    good = _run_checks(srcs, {"text": good_text}, good_claims)

    # claim.quote 子串匹配：语料命中不告警；未命中记 warning（不误伤 paraphrase，仅提示）
    corpus = "The rule-based method achieves 95 percent accuracy."
    q_ok = _run_checks(srcs, {"text": good_text},
                       {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                    "quote": "rule-based method achieves 95 percent accuracy."}]},
                       corpus)
    q_bad = _run_checks(srcs, {"text": good_text},
                        {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                     "quote": "this sentence is not in the corpus"}]},
                        corpus)
    quote_ok = not any("quote_not_found" in w for w in q_ok["issues"])
    quote_bad = any("claim_1_quote_not_found" in w for w in q_bad["issues"])

    # claim.quote 必须核对被引来源自己的原文文件（text/pdf_text）：
    # 命中文件（含连字符容差）→ found_in_cited_source；未命中 → not_found；
    # 原文文件缺失（只有摘要/无条目）→ 如实标 source_not_provided，绝不冒充已核验。
    file_docs = {
        "1": [{"file": "evidence/a.txt", "access": "text",
               "text": "The rulebased method achieves 95 percent accuracy."}],
        "2": [{"file": "evidence/b.txt", "access": "text",
               "text": "A different study reports other results."}],
        "3": [{"file": "refs.json", "access": "abstract",
               "text": "The rulebased method achieves 95 percent accuracy."}],
    }
    q_file_ok = _run_checks(srcs, {"text": good_text},
                            {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                         "quote": "rule-based method achieves 95 percent accuracy"}]},
                            "", file_docs)
    file_hit_ok = (q_file_ok["evidence_checks"][0]["quote_status"] == "found_in_cited_source"
                   and bool(q_file_ok["evidence_checks"][0]["quote_locators"]))
    q_file_missing = _run_checks(srcs, {"text": good_text},
                                 {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                              "quote": "this sentence is not in the file"}]},
                                 "", file_docs)
    file_miss_ok = any("claim_1_quote_not_found" in x for x in q_file_missing["issues"])
    q_file_absent = _run_checks(srcs, {"text": good_text},
                                {"claims": [{"claim": "规则方法", "source_numbers": [3], "anchor": "a",
                                             "quote": "rule-based method achieves 95 percent accuracy"}]},
                                "", file_docs)
    file_absent_ok = (q_file_absent["evidence_checks"][0]["quote_status"] == "source_not_provided"
                      and not any("claim_1_quote_not_found" in x for x in q_file_absent["issues"])
                      and any("claim_1_quote_source_not_provided" in w for w in q_file_absent["warnings"]))

    # 空白两票制：单票（[1]）→ gap_under_supported；双票但词面无交集 → gap_not_derived。
    gap_vote_text = (
        "## 研究背景\n文档解析需处理多栏版式。\n"
        "## 相关工作\n与 [1] 的规则方法不同，[2] 采用学习式方法；按方法路线分组比较。\n"
        "## 研究空白\n规则方法 [1] 未覆盖扫描件，构成本文空白。\n"
        "## 贡献\n(1) 提出端到端解析器（见第 3 节方法）。"
    )
    gap_vote = _run_checks(srcs, {"text": gap_vote_text}, {"claims": []})
    gap_vote_ok = any("gap_under_supported" in x for x in gap_vote["issues"])
    gap_lex_text = gap_vote_text.replace(
        "## 研究空白\n规则方法 [1] 未覆盖扫描件，构成本文空白。",
        "## 研究空白\n上述工作 [1,2] 均依赖标注数据，本文改进标注流程。")
    gap_lex = _run_checks(srcs, {"text": gap_lex_text}, {"claims": []})
    gap_lex_ok = any("gap_not_derived" in x for x in gap_lex["issues"])
    # 两票制经 comparison_matrix 行取 limitation 也应通过（来源记录不带 limitation）
    srcs_plain = [{k: v for k, v in s.items() if k != "limitation"} for s in srcs]
    matrix_fixture_rows = [
        {"id": "m1", "source_number": 1, "dimension": "d", "finding": "f",
         "evaluation_scope": "e", "quote": "q",
         "limitation": "规则方法依赖版面模板，未覆盖扫描件"},
        {"id": "m2", "source_number": 2, "dimension": "d", "finding": "f",
         "evaluation_scope": "e", "quote": "q",
         "limitation": "学习式方法假设有文字层，未覆盖扫描件"},
    ]
    gap_matrix = _run_checks(srcs_plain, {"text": good_text}, good_claims,
                             matrix_rows=matrix_fixture_rows)
    gap_matrix_ok = not any("gap_under_supported" in x or "gap_not_derived" in x
                            for x in gap_matrix["issues"])

    # 四组容差正则：贡献夸大 / 占位符 / 英文空转
    overclaim_text = good_text.replace(
        "## 贡献\n(1) 提出端到端解析器（见第 3 节方法）；(2) 在表 1 中报告扫描件准确率 95%。",
        "## 贡献\n本文彻底解决了文档解析问题（见第 3 节）。")
    overclaim = _run_checks(srcs, {"text": overclaim_text}, good_claims)
    overclaim_ok = any("contribution_overclaim_in" in x for x in overclaim["issues"])
    placeholder_text = good_text.replace(
        "## 研究背景\n", "## 研究背景\n待补引 背景句待完善。\n", 1)
    placeholder = _run_checks(srcs, {"text": placeholder_text}, good_claims)
    placeholder_ok = any("placeholder_in" in x for x in placeholder["issues"])
    vague_en_text = ("## 研究背景\nIn recent years, NLP has attracted widespread attention. "
                     "Parsing scanned documents remains hard.\n")
    vague_en = _run_checks(srcs, {"text": vague_en_text}, {"claims": []})
    vague_en_ok = any("banned_phrase_in" in x for x in vague_en["issues"])

    # quote 数值篡改与否定极性拦截（模糊匹配阈值 0.85/0.70）
    tamper_docs = {
        "1": [{"file": "evidence/a.txt", "access": "text",
               "text": "The rule based method achieves 95 percent accuracy."}],
    }
    q_number = _run_checks(srcs, {"text": good_text},
                           {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                        "quote": "The rule-based method achieves 94 percent accuracy."}]},
                           "", tamper_docs)
    number_tamper_ok = any("claim_1_quote_number_mismatch" in x for x in q_number["issues"])
    polarity_docs = {
        "1": [{"file": "evidence/a.txt", "access": "text",
               "text": "The method does not require labels for training."}],
    }
    q_polarity = _run_checks(srcs, {"text": good_text},
                             {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                          "quote": "The method does require labels for training."}]},
                             "", polarity_docs)
    polarity_tamper_ok = any("claim_1_quote_polarity_flip" in x for x in q_polarity["issues"])
    # 否定缩略形式（doesn't）不得因分词丢失撇号而被误判极性翻转：诚实缩略转述须
    # found_in_cited_source；把 does not 写成 doesn't 仍为否定，不误拒。
    contract_docs = {
        "1": [{"file": "evidence/a.txt", "access": "text",
               "text": "The method does not require labels for training."}],
    }
    q_contract = _run_checks(srcs, {"text": good_text},
                             {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                          "quote": "The method doesn't require labels for training."}]},
                             "", contract_docs)
    contract_accept_ok = (q_contract["evidence_checks"][0]["quote_status"] == "found_in_cited_source"
                          and not any("polarity" in x for x in q_contract["issues"]))
    q_contract_flip = _run_checks(srcs, {"text": good_text},
                                  {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                               "quote": "The method doesn't require labels for training."}]},
                                  "", {"1": [{"file": "evidence/a.txt", "access": "text",
                                              "text": "The method does require labels for training."}]})
    contract_flip_ok = any("claim_1_quote_polarity_flip" in x for x in q_contract_flip["issues"])
    # 非逐字但数字一致、极性一致 → 模糊命中（≥0.85 强命中），不误报篡改
    fuzzy_docs = {
        "1": [{"file": "evidence/a.txt", "access": "text",
               "text": "The method achieves 95 percent accuracy on scanned documents."}],
    }
    q_fuzzy = _run_checks(srcs, {"text": good_text},
                          {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                       "quote": "The method achieves 95% accuracy on scanned documents."}]},
                          "", fuzzy_docs)
    fuzzy_accept_ok = (q_fuzzy["evidence_checks"][0]["quote_status"] == "found_in_cited_source"
                       and q_fuzzy["evidence_checks"][0]["quote_locators"][0].get("match") in ("fuzzy", "fuzzy_weak")
                       and not any("mismatch" in x for x in q_fuzzy["issues"]))

    # 数值拦截不误拒：诚实转述省略源句中的另一项指标数字（源窗口多一个数字），
    # 只要引句里的每个数字都在源窗口，就应判 found_in_cited_source，而非 number_mismatch。
    extra_num_docs = {
        "1": [{"file": "evidence/a.txt", "access": "text",
               "text": "The method achieves 95 percent accuracy and 42 errors on the test set."}],
    }
    q_extra_num = _run_checks(srcs, {"text": good_text},
                              {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                           "quote": "The method achieves 95 percent accuracy on the test set."}]},
                              "", extra_num_docs)
    extra_num_ok = (q_extra_num["evidence_checks"][0]["quote_status"] == "found_in_cited_source"
                    and not any("number_mismatch" in x for x in q_extra_num["issues"]))

    # access 纪律：metadata_only 及以下（second_hand）禁标 support=direct
    direct_bad = _run_checks(srcs, {"text": good_text},
                             {"claims": [{"claim": "规则方法", "source_numbers": [3], "anchor": "a",
                                          "support": "direct"}]}, "")
    direct_bad_ok = any("claim_1_direct_support_unavailable" in x for x in direct_bad["issues"])
    direct_ok = _run_checks(srcs, {"text": good_text},
                            {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                         "support": "direct"}]}, "")
    direct_ok_pass = not any("direct_support_unavailable" in x for x in direct_ok["issues"])

    # 贡献动词强度校准（8 类）：贡献说「解决」，论断/引句只支持「改进」→ 不匹配
    verb_text = good_text.replace(
        "## 贡献\n(1) 提出端到端解析器（见第 3 节方法）；(2) 在表 1 中报告扫描件准确率 95%。",
        "## 贡献\n(1) 提出端到端解析器（见第 3 节方法）；(2) 本文解决了文档解析问题 [1]（见第 3 节）。")
    verb_claims = {"claims": [
        {"claim": "文档解析问题", "source_numbers": [1], "anchor": "贡献第2条",
         "quote": "The rule-based method improves accuracy on scanned documents."},
    ]}
    verb_check = _run_checks(srcs, {"text": verb_text}, verb_claims, "", file_docs)
    verb_mismatch_ok = any("contribution_verb_strength_mismatch" in x for x in verb_check["issues"])

    # 段落承接：无共享关键词的相邻段应记 warning；有承接的正例不应记。
    bridge_text = (
        "## 研究背景\n真实论文中的多栏版式与复杂表格给解析工具带来困难，现有工作难以处理复杂版面与扫描文档。\n"
        "## 相关工作\n按方法路线分组：与 [1] 的规则方法不同，[2] 采用学习式方法，二者在标签依赖上取舍不同。\n"
        "## 研究空白\n上述依赖标签的方法 [1,2] 均假设有文字层，未覆盖扫描件，本文解析器填补这一空白。\n"
        "## 贡献\n(1) 提出端到端解析器填补上述空白（见第 3 节方法）；(2) 在表 1 中报告扫描件准确率 95%。"
    )
    bridge_spans = _section_positions(bridge_text)
    bridge_warns = _bridge_warnings(bridge_spans, [name for name, _ in _SECTION_MARKERS])
    bridge_flagged = any("background->related_work" in w for w in bridge_warns)
    bridge_kept = not any("related_work->gap" in w or "gap->contributions" in w for w in bridge_warns)

    # 空白词面交集只算实词：功能词（the/and/of/was/not）不得计票，否则推不出来的空白会误过。
    gap_stop_srcs = [
        {"number": 1, "key": "a", "title": "A", "authors": "A", "year": "2020", "venue": "J", "doi": "",
         "access": "full_text", "limitation": "the method was evaluated for speed but not for accuracy"},
        {"number": 2, "key": "b", "title": "B", "authors": "B", "year": "2021", "venue": "C", "doi": "",
         "access": "full_text", "limitation": "the model was tested on speed and reported no accuracy results"},
    ]
    gap_stop_text = (
        "## 研究背景\n文档解析需处理多栏版式。\n"
        "## 相关工作\n与 [1] 的规则方法不同，[2] 采用学习式方法；按方法路线分组比较。\n"
        "## 研究空白\nAmong the reviewed works [1,2], the authors said the system was not used in their study.\n"
        "## 贡献\n(1) 提出端到端解析器（见第 3 节方法）。"
    )
    gap_stop = _run_checks(gap_stop_srcs, {"text": gap_stop_text}, {"claims": []})
    gap_stop_neg_ok = any("gap_not_derived" in x for x in gap_stop["issues"])
    gap_stop_pos_text = gap_stop_text.replace(
        "the authors said the system was not used in their study.",
        "the method was evaluated only for speed and not for accuracy, which is the gap.")
    gap_stop_pos = _run_checks(gap_stop_srcs, {"text": gap_stop_pos_text}, {"claims": []})
    gap_stop_pos_ok = not any("gap_not_derived" in x for x in gap_stop_pos["issues"])

    # 空白夸大英文正则容错中间修饰语："No prior work in the field has addressed" 必须被捕获。
    gap_mod_text = (
        "## 研究背景\n文档解析需处理多栏版式。\n"
        "## 相关工作\n与 [1] 的规则方法不同，[2] 采用学习式方法；按方法路线分组比较。\n"
        "## 研究空白\nNo prior work in the field has addressed this problem, which motivates our approach.\n"
        "## 贡献\n(1) 提出端到端解析器（见第 3 节方法）。"
    )
    gap_mod = _run_checks(srcs, {"text": gap_mod_text}, {"claims": []})
    gap_mod_ok = any("gap_overclaims_literature" in x for x in gap_mod["issues"])
    gap_mod_bare_text = gap_mod_text.replace(
        "No prior work in the field has addressed this problem",
        "No prior work has addressed this problem")
    gap_mod_bare = _run_checks(srcs, {"text": gap_mod_bare_text}, {"claims": []})
    gap_mod_bare_ok = any("gap_overclaims_literature" in x for x in gap_mod_bare["issues"])

    # 空白逐票词面交集：一票共享 ≥2 实词、另一票无关 → gap_not_derived（逐票核验，
    # 不得把两票并集当交集放行）。
    gap_per_vote_srcs = [
        {"number": 1, "key": "a", "title": "A", "authors": "A", "year": "2020", "venue": "J", "doi": "",
         "access": "full_text", "limitation": "requires web-scale image-text pairs and high computational cost"},
        {"number": 2, "key": "b", "title": "B", "authors": "B", "year": "2021", "venue": "C", "doi": "",
         "access": "full_text", "limitation": "depends on hand-designed vision-specific image augmentations"},
    ]
    gap_per_vote_text = (
        "## 研究背景\n视觉表征学习需处理多栏版式。\n"
        "## 相关工作\n与 [1] 的规则方法不同，[2] 采用学习式方法；按方法路线分组比较。\n"
        "## 研究空白\nAmong the reviewed approaches [1,2], CLIP [1] requires web-scale image-text "
        "pairs and high computational cost, and BYOL [2] is evaluated on unrelated benchmarks.\n"
        "## 贡献\n(1) 提出端到端框架（见第 3 节方法）。"
    )
    gap_per_vote = _run_checks(gap_per_vote_srcs, {"text": gap_per_vote_text}, {"claims": []})
    gap_per_vote_ok = any("gap_not_derived" in x for x in gap_per_vote["issues"])

    # 任务模式分流（v1.5）：四种模式判定 + 冲突/歧义保守退回 full。
    mode_default = _classify_task_mode("写四段式引言与相关工作，覆盖研究空白与贡献。", {}, [])
    mode_explicit_rewrite = _classify_task_mode("任务模式：改写\n请改写这份引言草稿。", {}, [])
    mode_kw_related = _classify_task_mode("只需要写相关工作部分，比较 CLIP 与 BYOL 的设定。", {}, [])
    mode_struct_related = _classify_task_mode("请补全本稿相关工作。", {}, ["related_work"])
    mode_explicit_contrib = _classify_task_mode("任务模式：contribution_check\n请核对贡献与正文锚点。", {}, [])
    mode_conflict = _classify_task_mode("任务模式：related_work_only\n请改写引言。", {},
                                        ["background", "related_work", "gap", "contributions"])
    mode_ambiguous = _classify_task_mode("请改写引言并核对贡献是否夸大。", {}, [])
    mode_fixture_ok = (mode_default == "full" and mode_explicit_rewrite == "rewrite"
                       and mode_kw_related == "related_work_only"
                       and mode_struct_related == "related_work_only"
                       and mode_explicit_contrib == "contribution_check"
                       and mode_conflict == "full" and mode_ambiguous == "full")

    # 模式在 check 中的行为：related_work_only 不强制四段（无 missing_section），
    # 但稿件中实际出现的空白段仍照常执行两票制（保守：模式不掩盖已写段落的问题）。
    rw_only_text = (
        "## 相关工作\n与 [1] 的规则方法不同，[2] 采用学习式方法；"
        "按方法路线分组比较，二者在标签依赖上取舍不同。\n"
    )
    rw_only_claims = {"claims": [
        {"claim": "规则方法", "source_numbers": [1], "anchor": "相关工作第1段"},
        {"claim": "学习式方法", "source_numbers": [2], "anchor": "相关工作第1段"},
    ]}
    rw_mode = _run_checks(srcs, {"text": rw_only_text}, rw_only_claims,
                          task_mode="related_work_only")
    rw_mode_ok = (rw_mode["task_mode"] == "related_work_only"
                  and not any("missing_section" in x for x in rw_mode["issues"])
                  and rw_mode["fail_count"] == 0)
    rw_with_gap = _run_checks(srcs, {"text": rw_only_text +
                                     "## 研究空白\n现有方法仍存在不足，本文提出改进。\n"},
                              rw_only_claims, task_mode="related_work_only")
    rw_with_gap_ok = any("gap_without_citation" in x for x in rw_with_gap["issues"])
    rewrite_mode = _run_checks(srcs, {"text": good_text}, good_claims, task_mode="rewrite")
    rewrite_mode_ok = rewrite_mode["task_mode"] == "rewrite" and rewrite_mode["fail_count"] == 0

    # 空白五测链（v1.5）：链接带五字段任一 → 核验链条完整。
    # 完整链不报；中间断裂（缺 inference_scope/target_response）→ warn；
    # 起点/终点缺失 → fail；无五字段的旧链接 → 不报。
    chain_links = [
        {"gap": "g1", "scope": "s", "contribution": "c1", "target_file": "o.txt", "target_quote": "q",
         "derived_from": "[1,2] limitation 行 m1,m2", "inference_scope": "扫描件解析",
         "consequence": "未覆盖扫描件", "target_response": "贡献(1)", "target_evidence": "our-method.md 引句"},
        {"gap": "g2", "scope": "s", "contribution": "c2", "target_file": "o.txt", "target_quote": "q",
         "derived_from": "[1] limitation 行 m1", "consequence": "空白仍在",
         "target_evidence": "our-method.md 引句"},
        {"gap": "g3", "scope": "s", "contribution": "c3", "target_file": "o.txt", "target_quote": "q",
         "inference_scope": "x", "consequence": "y", "target_response": "z"},
        {"gap": "g4", "scope": "s", "contribution": "c4", "target_file": "o.txt", "target_quote": "q"},
    ]
    chain = _run_checks(srcs, {"text": good_text}, good_claims, gap_links=chain_links)
    chain_complete_ok = not any("link1" in x for x in chain["issues"] + chain["warnings"])
    chain_middle_warned = any("gap_chain_broken=link2" in w for w in chain["warnings"])
    chain_start_flagged = any("gap_chain_start_missing=link3" in x for x in chain["issues"])
    chain_end_flagged = any("gap_chain_end_missing=link3" in x for x in chain["issues"])
    chain_legacy = _run_checks(srcs, {"text": good_text}, good_claims,
                               gap_links=[{"gap": "g4", "scope": "s", "contribution": "c4",
                                           "target_file": "o.txt", "target_quote": "q"}])
    chain_legacy_ok = not any("gap_chain" in x for x in chain_legacy["issues"] + chain_legacy["warnings"])
    chain_fixture_ok = (chain_complete_ok and chain_middle_warned
                        and chain_start_flagged and chain_end_flagged and chain_legacy_ok)

    # quote 数字检查只对真实数字 token 生效：窗口里的 [48] 引用编号不得误拒无数字的诚实改写。
    cite_num_docs = {
        "1": [{"file": "evidence/a.txt", "access": "text",
               "text": "The method achieves strong performance across five public benchmarks [48]."}],
    }
    q_citenum = _run_checks(srcs, {"text": good_text},
                            {"claims": [{"claim": "规则方法", "source_numbers": [1], "anchor": "a",
                                         "quote": "Our method achieves strong performance across five public benchmarks."}]},
                            "", cite_num_docs)
    cite_num_ok = (q_citenum["evidence_checks"][0]["quote_status"] == "found_in_cited_source"
                   and not any("number_mismatch" in x for x in q_citenum["issues"]))

    # access：显式 access 覆盖保留；无显式时正文含 References 章节→full_text，否则 relevant_excerpt。
    tmp_access_dir = Path(tempfile.mkdtemp(prefix="intro_selftest_access_"))
    try:
        C.write_json(tmp_access_dir / "refs.json", {"sources": [
            {"key": "k1", "title": "T", "authors": "A", "year": "2020", "venue": "V", "doi": "",
             "text_file": "paper/x.txt", "access": "full_text"},
            {"key": "k2", "title": "T2", "authors": "A", "year": "2021", "venue": "V", "doi": "",
             "text_file": "evidence/y.txt"},
        ]})
        found_sources = _find_sources(tmp_access_dir)
        explicit_kept = bool(found_sources) and found_sources[0].get("access") == "full_text"
    finally:
        shutil.rmtree(tmp_access_dir, ignore_errors=True)
    full_doc = [{"file": "paper/x.txt", "access": "text",
                 "text": "Abstract. In this paper we propose a method.\n\n" + "Body text. " * 300 +
                         "\n\nReferences\n[1] A. Author."}]
    excerpt_doc = [{"file": "evidence/y.txt", "access": "text",
                    "text": "Abstract. In this paper we propose a method."}]
    auto_full = _classify_source_access({"key": "k", "text_file": "paper/x.txt"}, full_doc)
    auto_excerpt = _classify_source_access({"key": "k", "text_file": "evidence/y.txt"}, excerpt_doc)
    access_auto_ok = (explicit_kept and auto_full == "full_text" and auto_excerpt == "relevant_excerpt")

    # 英文作者声态（We propose/Our…）是作者自己的贡献陈述，不按无引用论断误报。
    author_voice_text = (
        "## 研究背景\n文档解析需处理多栏版式。\n"
        "## 相关工作\n与 [1] 的规则方法不同，[2] 采用学习式方法；按方法路线分组比较。\n"
        "## 研究空白\n上述工作 [1,2] 均假设有文字层，未覆盖扫描件。\n"
        "## 贡献\n(1) We propose a standalone ablation stage without citing the baselines (see Section 3)."
    )
    author_voice = _run_checks(srcs, {"text": author_voice_text}, {"claims": []})
    author_voice_ok = not any("unsourced_claim" in x for x in author_voice["issues"])
    third_person_text = author_voice_text.replace(
        "(1) We propose a standalone ablation stage",
        "(1) Zhang et al. propose a standalone ablation stage")
    third_person = _run_checks(srcs, {"text": third_person_text}, {"claims": []})
    third_person_ok = any("unsourced_claim" in x for x in third_person["issues"])

    # renumber：删除来源 2 后正文引用前移且无挂空。
    renumber_text = "[1,2] 提出规则方法；[2-3] 采用学习式方法；[3] 报告了准确率。"
    renumbered, _ = _renumber_text(renumber_text, 2)
    renumber_citations = _extract_citations(renumbered)
    renumber_ok = renumbered == "[1] 提出规则方法；[2] 采用学习式方法；[2] 报告了准确率。"

    # renumber 传播：正文/claim_map/gap_response_map/comparison_matrix/
    # sources.json(source_documents)/verification.json 全部自动重编号，
    # change_log 每个移动编号各留一条记录，被删矩阵行写入报告。
    tmp_dir = Path(tempfile.mkdtemp(prefix="intro_selftest_renumber_"))
    try:
        C.write_json(tmp_dir / "sources.json", {
            "sources": [
                {"number": 1, "key": "a", "title": "A", "authors": "A", "year": "2020", "venue": "J", "doi": ""},
                {"number": 2, "key": "b", "title": "B", "authors": "B", "year": "2021", "venue": "C", "doi": ""},
                {"number": 3, "key": "c", "title": "C", "authors": "C", "year": "2022", "venue": "C", "doi": ""},
                {"number": 4, "key": "d", "title": "D", "authors": "D", "year": "2023", "venue": "D", "doi": ""},
            ],
            "count": 4,
            "source_documents": {"1": [{"file": "e/a.txt", "access": "text", "text": "a"}],
                                 "2": [{"file": "e/b.txt", "access": "text", "text": "b"}],
                                 "3": [{"file": "e/c.txt", "access": "text", "text": "c"}],
                                 "4": [{"file": "e/d.txt", "access": "text", "text": "d"}]},
        })
        C.write_json(tmp_dir / "manuscript.json", {"text": "[1,2] 提出规则方法；[3-4] 采用学习式方法。"})
        C.write_json(tmp_dir / "claim_map.json", {"claims": [
            {"claim": "规则方法", "source_numbers": [2, 4], "anchor": "a"},
            {"claim": "学习式方法", "source_numbers": [3], "anchor": "b"},
        ]})
        C.write_json(tmp_dir / "gap_response_map.json", {"links": [
            {"gap": "g1", "scope": "s", "contribution": "c1", "target_file": "o.txt",
             "target_quote": "q", "source_numbers": [2, 4], "basis_ids": ["m2", "m4"]},
            {"gap": "g2", "scope": "s", "contribution": "c2", "target_file": "o.txt",
             "target_quote": "q", "source_number": 3, "basis_ids": ["m3"]},
        ]})
        C.write_json(tmp_dir / "comparison_matrix.json", {"rows": [
            {"id": "m1", "source_number": 1, "dimension": "d", "finding": "f",
             "evaluation_scope": "e", "quote": "q1"},
            {"id": "m2", "source_number": 2, "dimension": "d", "finding": "f",
             "evaluation_scope": "e", "quote": "q2"},
            {"id": "m3", "source_number": 3, "dimension": "d", "finding": "f",
             "evaluation_scope": "e", "quote": "q3"},
            {"id": "m4", "source_number": 4, "dimension": "d", "finding": "f",
             "evaluation_scope": "e", "quote": "q4"},
        ]})
        C.write_json(tmp_dir / "verification.json", {
            "cited_source_numbers": [1, 2, 4],
            "evidence": [{"id": "E1", "source_numbers": [2, 4],
                          "locator": {"source_number": 4, "anchor": "a"},
                          "quote_locators": [{"source_number": 4, "file": "e/d.txt",
                                              "access": "text"}]}],
            "comparison_matrix": {"rows": [{"id": "m3", "source_number": 3},
                                           {"id": "m4", "source_number": 4}]},
            "gap_response_alignment": [{"basis_locators": [{"source_number": 4,
                                                            "locators": []}]}],
        })
        C.write_json(tmp_dir / "change_log.json", {"changes": []})
        prop_report = _apply_renumber(tmp_dir, 2)
        prop_manuscript = C.read_json(tmp_dir / "manuscript.json", {})
        prop_claims = C.read_json(tmp_dir / "claim_map.json", {})
        prop_gap = C.read_json(tmp_dir / "gap_response_map.json", {})
        prop_matrix = C.read_json(tmp_dir / "comparison_matrix.json", {})
        prop_sources = C.read_json(tmp_dir / "sources.json", {})
        prop_verification = C.read_json(tmp_dir / "verification.json", {})
        prop_change_log = C.read_json(tmp_dir / "change_log.json", {})
        renumber_propagation = {
            "manuscript_ok": prop_manuscript.get("text") == "[1] 提出规则方法；[2-3] 采用学习式方法。",
            "claim_ok": [cl["source_numbers"] for cl in prop_claims["claims"]] == [[3], [2]],
            "gap_ok": (prop_gap["links"][0]["source_numbers"] == [3]
                       and prop_gap["links"][1]["source_number"] == 2
                       and prop_gap["links"][0]["basis_ids"] == ["m2", "m4"]),
            "matrix_ok": ([row["source_number"] for row in prop_matrix["rows"]] == [1, 2, 3]
                          and prop_report["dropped_matrix_rows"] == ["m2"]),
            "basis_affected_ok": prop_report["gap_response_links_with_dropped_basis"] == [1],
            "sources_ok": ([s["number"] for s in prop_sources["sources"]] == [1, 2, 3]
                           and prop_sources["count"] == 3
                           and sorted(prop_sources["source_documents"].keys()) == ["1", "2", "3"]),
            "verification_ok": (prop_verification["cited_source_numbers"] == [1, 3]
                                and prop_verification["evidence"][0]["source_numbers"] == [3]
                                and prop_verification["evidence"][0]["locator"]["source_number"] == 3
                                and prop_verification["evidence"][0]["quote_locators"][0]["source_number"] == 3
                                and [r["source_number"]
                                     for r in prop_verification["comparison_matrix"]["rows"]] == [2, 3]
                                and prop_verification["gap_response_alignment"][0]
                                    ["basis_locators"][0]["source_number"] == 3),
            "change_log_ok": (len(prop_change_log["changes"]) == 3
                              and [ch["position"] for ch in prop_change_log["changes"]]
                                  == ["sources[2]", "sources[3]", "sources[4]"]),
            "moved_ok": ([m["from"] for m in prop_report["moved_sources"]] == [3, 4]
                         and [m["to"] for m in prop_report["moved_sources"]] == [2, 3]),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    renumber_propagation_ok = all(renumber_propagation.values())

    # 任务规格拆分：genre 与 audience 必须各自保存，不得互相覆盖。
    case_spec = {"target_journal": "NeurIPS", "language": "zh", "citation_format": "numeric",
                 "genre": "research paper introduction and related work",
                 "audience": "peer reviewers",
                 "required_sections": ["研究背景", "相关工作", "研究空白", "贡献"],
                 "output_contract": {"fields": ["manuscript", "claim_source_map"],
                                     "required": ["manuscript"]}}
    split_spec = _find_task_spec(case_spec)
    spec_split_ok = (split_spec.get("genre") == "research paper introduction and related work"
                     and split_spec.get("audience") == "peer reviewers")

    # output_contract 回填：声明字段必须携带实际值，而非空模板/null。
    filled_contract = _fill_output_contract(
        {"fields": ["manuscript", "claim_source_map", "comparison_matrix"],
         "required": ["manuscript", "claim_source_map"]},
        {"manuscript": "正文文本", "claim_source_map": [{"claim": "x", "source_numbers": [1]}],
         "comparison_matrix": {"rows": [{"id": "m1"}]}})
    contract_fill_ok = (filled_contract.get("manuscript") == "正文文本"
                        and filled_contract.get("claim_source_map") == [{"claim": "x", "source_numbers": [1]}]
                        and filled_contract.get("comparison_matrix") == {"rows": [{"id": "m1"}]}
                        and filled_contract.get("fields") == ["manuscript", "claim_source_map", "comparison_matrix"])
    unfilled_contract = _fill_output_contract({"fields": ["manuscript", "claim_source_map"],
                                               "required": ["manuscript", "claim_source_map"]},
                                              {"manuscript": "正文文本"})
    contract_fill_ok = contract_fill_ok and unfilled_contract.get("claim_source_map") is None

    expect_bad = ["citation_without_source", "unsourced_claim", "banned_phrase",
                  "gap_without_citation", "contributions_missing_anchor"]
    single_source_advisory = "related_work_comparison_needs_multiple_sources" in bad["warnings"]
    caught = [e for e in expect_bad if any(e in x for x in bad["issues"])]
    missed = [e for e in expect_bad if e not in caught]
    missing_caught = any("missing_section" in x for x in missing_sec["issues"])

    # status 自洽：必填字段缺失必须把 ok 降为 partial，即使校验 fail=0。
    complete_missing = _build_missing_information(srcs, {"text": good_text}, good_claims)
    complete_status = _decide_status(good, complete_missing)
    srcs_bad_meta = [dict(s) for s in srcs]
    srcs_bad_meta[1]["year"] = ""  # 来源 2 缺年份 → 必填字段缺失
    meta_missing = _build_missing_information(srcs_bad_meta, {"text": good_text}, good_claims)
    meta_status = _decide_status(good, meta_missing)
    status_ok = complete_status == "ok" and not complete_missing
    status_downgrade = meta_status == "partial" and any(
        m["field"] == "source[2].year" for m in meta_missing)

    print(json.dumps({
        "bad_fixture": {"fail_count": bad["fail_count"], "caught": caught, "missed": missed},
        "missing_section_fixture": {"caught": missing_caught},
        "single_source_comparison_advisory": single_source_advisory,
        "good_fixture": {"fail_count": good["fail_count"], "warn_count": good["warn_count"]},
        "quote_match_fixture": {"found_ok": quote_ok, "missing_flagged": quote_bad},
        "quote_file_fixture": {"file_hit_ok": file_hit_ok, "file_missing_flagged": file_miss_ok,
                               "absent_source_honest": file_absent_ok},
        "gap_two_vote_fixture": {"single_vote_flagged": gap_vote_ok,
                                 "lexical_mismatch_flagged": gap_lex_ok,
                                 "matrix_limitation_pass": gap_matrix_ok},
        "regex_groups_fixture": {"contribution_overclaim_flagged": overclaim_ok,
                                 "placeholder_flagged": placeholder_ok,
                                 "english_vague_flagged": vague_en_ok},
        "quote_tamper_fixture": {"number_mismatch_flagged": number_tamper_ok,
                                 "polarity_flip_flagged": polarity_tamper_ok,
                                 "contraction_negation_accepted": contract_accept_ok,
                                 "contraction_negation_flip_flagged": contract_flip_ok,
                                 "fuzzy_consistent_accepted": fuzzy_accept_ok,
                                 "extra_number_in_source_accepted": extra_num_ok},
        "access_fixture": {"direct_on_second_hand_flagged": direct_bad_ok,
                           "direct_on_excerpt_allowed": direct_ok_pass},
        "verb_strength_fixture": {"mismatch_flagged": verb_mismatch_ok},
        "bridge_fixture": {"flagged": bridge_flagged, "kept": bridge_kept},
        "gap_stopword_fixture": {"function_words_not_counted": gap_stop_neg_ok,
                                 "content_words_counted": gap_stop_pos_ok},
        "gap_overclaim_modifier_fixture": {"in_the_field_flagged": gap_mod_ok,
                                           "bare_flagged": gap_mod_bare_ok},
        "gap_per_vote_fixture": {"mixed_vote_lexical_derivation_flagged": gap_per_vote_ok},
        "task_mode_fixture": {
            "default_full": mode_default == "full",
            "explicit_rewrite": mode_explicit_rewrite == "rewrite",
            "keyword_related_work_only": mode_kw_related == "related_work_only",
            "structural_related_work_only": mode_struct_related == "related_work_only",
            "explicit_contribution_check": mode_explicit_contrib == "contribution_check",
            "conflict_falls_back_to_full": mode_conflict == "full",
            "ambiguous_keywords_fall_back_to_full": mode_ambiguous == "full",
            "mode_fixture_pass": mode_fixture_ok,
        },
        "task_mode_check_fixture": {
            "related_work_only_skips_missing_section": rw_mode_ok,
            "present_gap_still_checked": rw_with_gap_ok,
            "rewrite_with_declared_sections_keeps_full_checks": rewrite_mode_ok,
        },
        "gap_chain_fixture": {
            "complete_chain_not_flagged": chain_complete_ok,
            "middle_broken_warned": chain_middle_warned,
            "start_missing_failed": chain_start_flagged,
            "end_missing_failed": chain_end_flagged,
            "legacy_link_without_fields_not_flagged": chain_legacy_ok,
            "pass": chain_fixture_ok,
        },
        "quote_citation_number_fixture": {"no_false_reject": cite_num_ok},
        "access_grading_fixture": {"explicit_kept": explicit_kept,
                                   "full_text_auto": auto_full == "full_text",
                                   "excerpt_auto": auto_excerpt == "relevant_excerpt",
                                   "pass": access_auto_ok},
        "author_voice_fixture": {"we_propose_not_flagged": author_voice_ok,
                                 "third_person_still_flagged": third_person_ok},
        "renumber_fixture": {
            "token_2": _shift_citation_token("2", 2) == "",
            "token_2_4": _shift_citation_token("2-4", 2) == "2-3",
            "token_1_2_4": _shift_citation_token("1, 2-4", 2) == "1-3",
            "text_ok": renumber_ok and "5" not in renumber_citations,
            "text_no_dangling": not any(int(c) > 2 for c in renumber_citations),
        },
        "renumber_propagation_fixture": {**renumber_propagation, "pass": renumber_propagation_ok},
        "status_fixture": {"complete_status": complete_status,
                           "missing_meta_status": meta_status,
                           "status_ok": status_ok, "status_downgrade": status_downgrade},
        "task_spec_fixture": {"genre": split_spec.get("genre"),
                              "audience": split_spec.get("audience"),
                              "split_ok": spec_split_ok},
        "output_contract_fixture": {"filled_ok": contract_fill_ok},
        "selftest_pass": bool(not missed and missing_caught and single_source_advisory and good["fail_count"] == 0
                              and quote_ok and quote_bad
                              and file_hit_ok and file_miss_ok and file_absent_ok
                              and gap_vote_ok and gap_lex_ok and gap_matrix_ok
                              and overclaim_ok and placeholder_ok and vague_en_ok
                              and number_tamper_ok and polarity_tamper_ok
                              and contract_accept_ok and contract_flip_ok
                              and fuzzy_accept_ok and extra_num_ok
                              and direct_bad_ok and direct_ok_pass and verb_mismatch_ok
                              and bridge_flagged and bridge_kept
                              and gap_stop_neg_ok and gap_stop_pos_ok
                              and gap_mod_ok and gap_mod_bare_ok and gap_per_vote_ok
                              and mode_fixture_ok and rw_mode_ok and rw_with_gap_ok and rewrite_mode_ok
                              and chain_fixture_ok
                              and cite_num_ok and access_auto_ok
                              and author_voice_ok and third_person_ok
                              and _shift_citation_token("2", 2) == ""
                              and _shift_citation_token("2-4", 2) == "2-3"
                              and _shift_citation_token("1, 2-4", 2) == "1-3"
                              and renumber_ok and not any(int(c) > 2 for c in renumber_citations)
                              and renumber_propagation_ok
                              and status_ok and status_downgrade
                              and spec_split_ok and contract_fill_ok),
    }, ensure_ascii=False))


# ---------------------------------------------------------------------------
# map
# ---------------------------------------------------------------------------

def cmd_map(wk_dir: Path, out_dir: Path) -> str:
    claim_map = C.read_json(wk_dir / "claim_map.json", {})
    claims = claim_map.get("claims", [])
    lines = ["# 论断—来源映射", ""]
    for i, cl in enumerate(claims, start=1):
        srcs = ", ".join(f"[{n}]" for n in cl.get("source_numbers", []))
        anchor = cl.get("anchor", "")
        quote = cl.get("quote", "")
        lines.append(f"- 论断 {i}：{cl.get('claim', '')} → {srcs}（锚点：{anchor or '无'}）")
        if quote:
            lines.append(f"    - 原文引文：{quote}")
    out_dir.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines)
    try:
        (out_dir / "claim_source_map.md").write_text(text, encoding="utf-8")
    except Exception:
        pass
    return text


# ---------------------------------------------------------------------------
# renumber：删除来源后统一重编号（正文 + claim_map + gap_response_map +
# comparison_matrix + sources.json + verification.json，change_log 逐号留痕）
# ---------------------------------------------------------------------------

def _renumber_text(text: str, drop: int) -> tuple:
    """Shift citations after dropping source N; report statements that lost a citation."""
    orphaned = []
    out_parts, last = [], 0
    for m in re.finditer(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", text):
        shifted = _shift_citation_token(m.group(1), drop)
        if shifted:
            out_parts.append(text[last:m.start()])
            out_parts.append(f"[{shifted}]")
        else:
            out_parts.append(text[last:m.start()])
            out_parts.append("")
            orphaned.append(text[max(0, m.start() - 40):m.end()])
        last = m.end()
    out_parts.append(text[last:])
    new_text = "".join(out_parts)
    new_text = re.sub(r"([\w\u4e00-\u9fff])\[", r"\1 [", new_text)
    new_text = re.sub(r"\[\s+", "[", new_text)
    new_text = re.sub(r"\s+\]", "]", new_text)
    new_text = re.sub(r"[ \t]{2,}", " ", new_text)
    return new_text, orphaned


def _shift_number(value, drop: int):
    """Renumber one source number after dropping `drop`; None when it is removed."""
    if type(value) is not int:
        return value
    if value == drop:
        return None
    return value - 1 if value > drop else value


def _shift_numbers(values, drop: int) -> list:
    """Renumber a list of source numbers after dropping `drop`."""
    return sorted({n - 1 if n > drop else n for n in values
                   if type(n) is int and n != drop})


def _renumber_source_refs(node, drop: int) -> None:
    """Recursively renumber source-number fields in a JSON object, in place.

    Keys named `source_number` (int) or `source_numbers` (list of ints) shift
    down; `basis_ids` are comparison-matrix row ids, not source numbers, and
    are deliberately left untouched.
    """
    if isinstance(node, dict):
        for key, value in list(node.items()):
            if key == "basis_ids":
                continue
            if key == "source_number" and type(value) is int:
                node[key] = _shift_number(value, drop)
            elif key == "source_numbers" and isinstance(value, list):
                node[key] = _shift_numbers(value, drop)
            else:
                _renumber_source_refs(value, drop)
    elif isinstance(node, list):
        for item in node:
            _renumber_source_refs(item, drop)


def _apply_renumber(wk_dir: Path, drop: int) -> dict:
    """Drop source N and propagate renumbering through every numbered artifact.

    Rewrites: manuscript.json citations, claim_map.json source_numbers,
    gap_response_map.json source-number fields (basis_ids preserved),
    comparison_matrix.json rows (rows bound to the dropped source removed),
    sources.json (sources + source_documents keys), verification.json
    (best-effort; check/finalize regenerate it). Appends one change_log.json
    entry per moved source number plus one for the removed source.
    """
    sources_data = C.read_json(wk_dir / "sources.json", {})
    sources = sources_data.get("sources", [])
    removed = dict(sources[drop - 1])
    kept = [dict(s) for i, s in enumerate(sources, start=1) if i != drop]
    moved = []
    for old_number, source in enumerate(sources, start=1):
        if old_number == drop:
            continue
        new_number = old_number - 1 if old_number > drop else old_number
        if new_number != old_number:
            moved.append({"from": old_number, "to": new_number,
                          "title": source.get("title"), "key": source.get("key")})
    for i, source in enumerate(kept, start=1):
        source["number"] = i

    rewritten = []

    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    text = str(manuscript.get("text") or "")
    new_text, orphaned = _renumber_text(text, drop)
    manuscript["text"] = new_text
    if C.write_json(wk_dir / "manuscript.json", manuscript):
        rewritten.append("manuscript.json")

    claim_map = C.read_json(wk_dir / "claim_map.json", {})
    dropped_claims = []
    for cl in claim_map.get("claims", []):
        if isinstance(cl, dict):
            nums = cl.get("source_numbers", [])
            kept_nums = _shift_numbers(nums, drop)
            cl["source_numbers"] = kept_nums
            if nums and not kept_nums:
                dropped_claims.append(str(cl.get("claim", ""))[:80])
    if C.write_json(wk_dir / "claim_map.json", claim_map):
        rewritten.append("claim_map.json")

    gap_map = C.read_json(wk_dir / "gap_response_map.json", {})
    if isinstance(gap_map, dict) and gap_map:
        _renumber_source_refs(gap_map, drop)
        # 逐字摘录的 gap/contribution 字段也可能内嵌 [N] 引用；正文重编号（含
        # [1,2] → [1-2] 压缩）后必须同步改写，否则 gap_response_alignment 的
        # located 核对会对不上被重编号的正文。
        for link in (gap_map.get("links") or []):
            if not isinstance(link, dict):
                continue
            for field in ("gap", "contribution"):
                value = link.get(field)
                if isinstance(value, str) and value:
                    link[field], _ = _renumber_text(value, drop)
        if C.write_json(wk_dir / "gap_response_map.json", gap_map):
            rewritten.append("gap_response_map.json")

    dropped_matrix_rows = []
    matrix = C.read_json(wk_dir / "comparison_matrix.json", {})
    rows = matrix.get("rows") if isinstance(matrix, dict) else None
    if isinstance(rows, list):
        kept_rows = []
        for row in rows:
            if not isinstance(row, dict):
                kept_rows.append(row)
                continue
            if row.get("source_number") == drop:
                dropped_matrix_rows.append(str(row.get("id") or ""))
                continue
            _renumber_source_refs(row, drop)
            kept_rows.append(row)
        matrix["rows"] = kept_rows
        if C.write_json(wk_dir / "comparison_matrix.json", matrix):
            rewritten.append("comparison_matrix.json")

    # sources.json：sources + count + source_documents 键一并重编号
    source_documents = sources_data.get("source_documents") or {}
    rekeyed = {}
    for old_key, entries in source_documents.items():
        try:
            old_number = int(old_key)
        except (TypeError, ValueError):
            rekeyed[old_key] = entries
            continue
        new_number = _shift_number(old_number, drop)
        if new_number is not None:
            rekeyed[str(new_number)] = entries
    sources_data["sources"] = kept
    sources_data["count"] = len(kept)
    sources_data["source_documents"] = rekeyed
    if C.write_json(wk_dir / "sources.json", sources_data):
        rewritten.append("sources.json")

    # verification.json：尽力同步（check/finalize 会重新生成）
    verification = C.read_json(wk_dir / "verification.json", {})
    if isinstance(verification, dict) and verification:
        if isinstance(verification.get("cited_source_numbers"), list):
            verification["cited_source_numbers"] = _shift_numbers(
                verification["cited_source_numbers"], drop)
        for evidence in verification.get("evidence", []):
            if not isinstance(evidence, dict):
                continue
            if isinstance(evidence.get("source_numbers"), list):
                evidence["source_numbers"] = _shift_numbers(evidence["source_numbers"], drop)
            locator = evidence.get("locator")
            if isinstance(locator, dict) and type(locator.get("source_number")) is int:
                locator["source_number"] = _shift_number(locator["source_number"], drop)
            if isinstance(evidence.get("quote_locators"), list):
                for loc in evidence["quote_locators"]:
                    if isinstance(loc, dict) and type(loc.get("source_number")) is int:
                        loc["source_number"] = _shift_number(loc["source_number"], drop)
        matrix_audit = verification.get("comparison_matrix")
        if isinstance(matrix_audit, dict) and isinstance(matrix_audit.get("rows"), list):
            kept_audit_rows = []
            for row in matrix_audit["rows"]:
                if not isinstance(row, dict):
                    kept_audit_rows.append(row)
                    continue
                if row.get("source_number") == drop:
                    continue
                row["source_number"] = _shift_number(row.get("source_number"), drop)
                kept_audit_rows.append(row)
            matrix_audit["rows"] = kept_audit_rows
        if isinstance(verification.get("gap_response_alignment"), list):
            for row in verification["gap_response_alignment"]:
                if isinstance(row, dict):
                    _renumber_source_refs(row, drop)
        if C.write_json(wk_dir / "verification.json", verification):
            rewritten.append("verification.json")

    # change_log.json：被删来源 1 条 + 每个移动编号各 1 条，逐号留痕
    change_log = C.read_json(wk_dir / "change_log.json", {})
    changes = change_log.get("changes") if isinstance(change_log, dict) else None
    if not isinstance(changes, list):
        change_log, changes = {"changes": []}, []
    changes.append({"position": f"sources[{drop}]",
                    "original": f"[{drop}] {removed.get('title') or removed.get('key')}",
                    "revised": "removed", "reason": f"renumber --drop {drop}"})
    for entry in moved:
        changes.append({"position": f"sources[{entry['from']}]",
                        "original": f"[{entry['from']}] {entry['title'] or entry['key']}",
                        "revised": f"[{entry['to']}] {entry['title'] or entry['key']}",
                        "reason": f"renumber --drop {drop} (moved)"})
    change_log["changes"] = changes
    if C.write_json(wk_dir / "change_log.json", change_log):
        rewritten.append("change_log.json")

    affected_basis = []
    if dropped_matrix_rows and isinstance(gap_map, dict):
        for i, link in enumerate(gap_map.get("links", []), 1):
            ids = link.get("basis_ids", []) if isinstance(link, dict) else []
            if any(row_id in dropped_matrix_rows for row_id in ids):
                affected_basis.append(i)

    return {
        "dropped": {"number": drop, "key": removed.get("key"), "title": removed.get("title")},
        "orphaned_statements": orphaned[:10],
        "dropped_claims": dropped_claims[:10],
        "dropped_matrix_rows": dropped_matrix_rows,
        "gap_response_links_with_dropped_basis": affected_basis,
        "moved_sources": [{"from": entry["from"], "to": entry["to"]} for entry in moved],
        "rewritten_files": rewritten,
        "source_count": len(kept),
        "note": "重编号已传播到正文/claim_map/gap_response_map/comparison_matrix/sources/verification；"
                "请重跑 check 复核，并按报告补写被删矩阵行引用的空白依据。",
    }


def _write_change_log_md(wk_dir: Path, out_dir: Path) -> None:
    """Render work/change_log.json to output/change_log.md (best-effort)."""
    try:
        change_log = C.read_json(wk_dir / "change_log.json", {})
        lines = ["# 修改记录", ""]
        for ch in change_log.get("changes", []):
            lines.append(f"- {ch.get('position', '')}：{ch.get('original', '')} → "
                         f"{ch.get('revised', '')}（{ch.get('reason', '')}）")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "change_log.md").write_text("\n".join(lines), encoding="utf-8")
    except Exception:
        pass


def cmd_renumber(wk_dir: Path, out_dir: Path, result: dict, drop: int | None) -> None:
    """Drop source N and renumber every artifact that referenced source numbers."""
    sources_data = C.read_json(wk_dir / "sources.json", {})
    sources = sources_data.get("sources", [])
    if drop is None or not (1 <= drop <= len(sources)):
        C.record_error(result, f"renumber: invalid drop={drop} (valid 1..{len(sources)})", "renumber")
        C.write_result(result)
        print(json.dumps({"status": "error", "drop": drop, "sources": len(sources)}, ensure_ascii=False))
        return
    report = _apply_renumber(wk_dir, drop)

    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    new_text = str(manuscript.get("text") or "")
    if new_text:
        (out_dir / "manuscript.md").write_text(new_text, encoding="utf-8")
    cmd_sources(wk_dir, out_dir)
    _write_change_log_md(wk_dir, out_dir)

    result.setdefault("changes", []).append(
        {"position": f"sources[{drop}]",
         "original": str(report["dropped"].get("title") or report["dropped"].get("key")),
         "revised": "removed", "reason": "renumber --drop"})
    for entry in report["moved_sources"]:
        result.setdefault("changes", []).append(
            {"position": f"sources[{entry['from']}]", "original": f"sources[{entry['from']}]",
             "revised": f"sources[{entry['to']}]", "reason": "renumber --drop (moved)"})
    if report["orphaned_statements"] or report["dropped_claims"] or report["dropped_matrix_rows"]:
        result.setdefault("uncertainty", []).append(
            "renumber 删除来源后，部分论断失去引用（orphaned_statements）、映射被清空（dropped_claims）"
            "或比较矩阵行被删除（dropped_matrix_rows）；引用被删行的 gap_response_map basis_ids 请补写，"
            "并复核这些句子的支撑。")
    result["coverage"] = {"sources": report["source_count"], "renumber": report}
    C.write_result(result)
    print(json.dumps(report, ensure_ascii=False))


# ---------------------------------------------------------------------------
# tick：把预算消耗写回 result.json（模型请求数 + 耗时），便于效率增益复核
# ---------------------------------------------------------------------------

def cmd_tick(result: dict, requests: int | None, elapsed: float | None) -> None:
    runtime = result.setdefault("runtime", {})
    if requests is not None and requests >= 0:
        runtime["requests"] = requests
    if elapsed is not None and elapsed >= 0:
        runtime["elapsed_seconds"] = round(float(elapsed), 1)
    runtime.setdefault("script_versions", {})
    C.write_result(result)
    print(json.dumps(runtime, ensure_ascii=False))


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

def _build_missing_information(sources: list, manuscript: dict, claim_map: dict,
                               required_sections=None, cited_numbers=None) -> list:
    """List required answer fields that are empty and why (never silently dropped).

    Required fields for this topic (task.md "完成标准" + "必要字段"): the four
    sections (background/related_work/gap/contributions) must all exist with
    real content; each source must carry authors/year/title; and at least one
    claim-source mapping must exist. status=ok requires this list to be empty.
    """
    text = manuscript.get("text", "")
    spans = _section_positions(text)
    missing = []
    if not sources:
        missing.append({
            "field": "sources", "required": True, "value": None,
            "reason": "材料缺失：未发现有效来源素材（无来源则无法写作）",
        })
    section_labels = {
        "background": "研究背景", "related_work": "相关工作",
        "gap": "研究空白", "contributions": "贡献",
    }
    for name in required_sections or ("background", "related_work", "gap", "contributions"):
        if name not in spans:
            missing.append({"field": f"section:{name}", "required": True, "value": None,
                            "reason": f"段落缺失：未找到「{section_labels[name]}」标题"})
            continue
        content = re.sub(r"^#{1,6}\s*[^\n]*", "", spans[name]).strip()
        if len(content) < 8:
            missing.append({"field": f"section:{name}", "required": True, "value": None,
                            "reason": f"「{section_labels[name]}」段落内容为空或过短"})
    for s in sources:
        num = s.get("number")
        if cited_numbers is not None and num not in cited_numbers:
            continue
        for key, label in (("title", "标题"), ("authors", "作者"), ("year", "年份")):
            if not str(s.get(key, "") or "").strip():
                missing.append({"field": f"source[{num}].{key}", "required": True, "value": None,
                                "reason": f"来源 [{num}] 缺少必要元数据字段 {label}"})
    if not claim_map.get("claims") and (cited_numbers is None or cited_numbers):
        missing.append({"field": "claims", "required": True, "value": None,
                        "reason": "无论断—来源映射（claim_map.claims 为空）"})
    return missing


def _decide_status(verification: dict, missing: list) -> str:
    fail = verification.get("fail_count", 0)
    has_text = bool(verification.get("source_count", 0))
    if has_text and fail == 0 and not missing:
        return "ok"
    if has_text:
        return "partial"
    return "failed"


def _audit_gap_responses(text, mapping, files, matrix, sources, citation_format):
    """Locate exact excerpts for both manuscript claims and the target evidence."""
    sections = _section_positions(text)
    rows = []
    for i, item in enumerate(mapping.get("links", []), 1):
        if not isinstance(item, dict):
            rows.append({"index": i, "located": False, "basis_issues": ["invalid_link"]})
            continue
        gap = C.normalize_quote(str(item.get("gap") or ""))
        response = C.normalize_quote(str(item.get("contribution") or ""))
        source = item.get("target_file") or ""
        quote = C.normalize_quote(str(item.get("target_quote") or ""))
        scope = str(item.get("scope") or "").strip()
        pages = files.get(source, "").split("\f") if Path(source).suffix.lower() == ".pdf" else [files.get(source, "")]
        page = next((p for p, value in enumerate(pages, 1)
                     if quote and quote in C.normalize_quote(value)), None)
        located = bool(gap and gap in C.normalize_quote(sections.get("gap", ""))
                       and response and response in C.normalize_quote(sections.get("contributions", ""))
                       and page and scope)
        statements = [line for line in _split_statements(sections.get("gap", ""))
                      if gap and gap in C.normalize_quote(line)]
        basis, basis_issues = [], []
        if "basis_ids" in item:
            if len(statements) != 1:
                basis_issues = ["gap_statement_not_unique"]
            else:
                statement = statements[0]
                refs = set(_extract_citations(statement))
                if re.search(r"author|apa|harvard|著者|年份", str(citation_format), re.I):
                    resolved, _, _ = resolve_author_year(statement, sources)
                    refs.update(resolved)
                basis, basis_issues = audit_gap_basis(item, matrix, refs)
        rows.append({"index": i, "gap": gap, "scope": scope, "contribution": response,
                     "basis_ids": item.get("basis_ids", []), "basis_issues": basis_issues,
                     "basis_locators": [{"source_number": row["source_number"],
                                         "locators": row["limitation_locators"]} for row in basis],
                     "target_file": source, "target_quote": quote, "located": located,
                     "target_page": page if Path(source).suffix.lower() == ".pdf" else None})
    return rows


def _add_alignment_check(verification, text, wk_dir, sources_data, citation_format):
    matrix = audit_matrix(C.read_json(wk_dir / "comparison_matrix.json", {}),
                          _documents_for_sources(sources_data), _quote_locations, C.normalize_quote)
    verification["comparison_matrix"] = matrix
    verification["issues"].extend(matrix["issues"])
    verification["fail_count"] += len(matrix["issues"])
    alignment = _audit_gap_responses(text, C.read_json(wk_dir / "gap_response_map.json", {}),
                                     sources_data.get("material_files", {}), matrix,
                                     sources_data.get("sources", []), citation_format)
    verification["gap_response_alignment"] = alignment
    if alignment:
        misses = [row for row in alignment if not row["located"]]
        verification["issues"].extend(f"gap_response_unlocated={row['index']}" for row in misses)
        verification["fail_count"] += len(misses)
        basis_failures = [f"gap_response_basis_invalid={row['index']}:{issue}"
                          for row in alignment for issue in row["basis_issues"]]
        verification["issues"].extend(basis_failures)
        verification["fail_count"] += len(basis_failures)


def _fill_output_contract(contract, values):
    """用实际产物值回填 output_contract 的声明字段（与 result 顶层同名字段一致）。

    case.json 的 output_contract 只是模板（fields/required 或 properties 清单），
    直接原样写回会让复核者看到占位/null 而非真实产物；这里把每个声明字段
    的实际值（manuscript / claim_source_map / comparison_matrix 等）填进去，
    并保留原始 fields/required 等元数据键。返回新 dict，不修改输入。
    """
    if isinstance(contract, list):
        contract = {"fields": [str(x) for x in contract if isinstance(x, str)]}
    if not isinstance(contract, dict):
        return contract
    filled = dict(contract)
    if isinstance(contract.get("fields"), list):
        names = [str(n) for n in contract["fields"]]
    else:
        specs = contract.get("properties", contract)
        names = [str(k) for k in specs
                 if isinstance(k, str) and k not in ("fields", "required", "type", "status")]
    for name in names:
        if name in values:
            filled[name] = values[name]
        else:
            filled.setdefault(name, None)
    return filled


def cmd_finalize(wk_dir: Path, out_dir: Path, result: dict) -> None:
    manuscript = C.read_json(wk_dir / "manuscript.json", {})
    text = manuscript.get("text", "")
    claim_map = C.read_json(wk_dir / "claim_map.json", {})
    change_log = C.read_json(wk_dir / "change_log.json", {})
    sources_data = C.read_json(wk_dir / "sources.json", {})
    sources = sources_data.get("sources", [])
    fallback = not text.strip() and bool(sources)
    if fallback:
        text = C.read_text(wk_dir / "starter_draft.md") or ""
        if not text.strip():
            text = _starter_draft(sources, sources_data.get("source_documents", {}), None)
        manuscript = {**manuscript, "text": text}
    task_spec = C.read_json(wk_dir / "task_spec.json", {})
    matrix = C.read_json(wk_dir / "comparison_matrix.json", {})
    gap_map = C.read_json(wk_dir / "gap_response_map.json", {})
    matrix_rows = matrix.get("rows", []) if isinstance(matrix, dict) else None
    gap_links = gap_map.get("links", []) if isinstance(gap_map, dict) else None
    verification = _run_checks(sources, manuscript, claim_map, sources_data.get("corpus_text", ""),
                               _documents_for_sources(sources_data), task_spec.get("citation_format", ""),
                               task_spec.get("required_sections"),
                               matrix_rows=matrix_rows, gap_links=gap_links,
                               task_mode=_task_mode_for(task_spec))
    _add_alignment_check(verification, text, wk_dir, sources_data, task_spec.get("citation_format", ""))
    alignment = verification["gap_response_alignment"]
    verification["partial_draft"] = fallback
    if fallback:
        verification["issues"].append("starter_draft_requires_review")
        verification["fail_count"] += 1
    C.write_json(wk_dir / "verification.json", verification)
    missing_information = _build_missing_information(
        sources, manuscript, claim_map, verification["required_sections"],
        verification["cited_source_numbers"],
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    manuscript_path = out_dir / "manuscript.md"
    if text:
        manuscript_path.write_text(text, encoding="utf-8")
    else:
        manuscript_path.unlink(missing_ok=True)
    (out_dir / "starter_draft.md").unlink(missing_ok=True)
    C.write_json(out_dir / "verification.json", verification)
    alignment_path = out_dir / "gap_response_alignment.json"
    if alignment:
        C.write_json(alignment_path, alignment)
    else:
        alignment_path.unlink(missing_ok=True)
    matrix = verification["comparison_matrix"]
    matrix_path = out_dir / "comparison_matrix.json"
    if matrix["rows"] or matrix["issues"]:
        C.write_json(matrix_path, matrix)
    else:
        matrix_path.unlink(missing_ok=True)
    cmd_sources(wk_dir, out_dir)
    cmd_map(wk_dir, out_dir)
    _write_change_log_md(wk_dir, out_dir)

    # Structural linkage and corpus matching are separate from semantic verification.
    evidence = []
    for i, cl in enumerate(claim_map.get("claims", []), start=1):
        nums = cl.get("source_numbers", [])
        check = verification["evidence_checks"][i - 1]
        verified = bool(check["citation_linked"]
                        and check["quote_status"] == "found_in_cited_source")
        evidence.append({
            "id": f"E{i}", "claim": cl.get("claim", ""),
            "quote": cl.get("quote", ""),
            "source_numbers": nums,
            "locator": {"source_number": nums[0] if nums else None, "anchor": cl.get("anchor", "")},
            "verified": verified,
            "citation_linked": check["citation_linked"],
            "quote_status": check["quote_status"],
            "quote_locators": check["quote_locators"],
        })
    result["evidence"] = evidence
    if any(row["quote_status"] in ("not_provided", "corpus_unavailable", "source_not_provided",
                                   "source_text_unavailable", "found_in_corpus") for row in evidence):
        note = "部分论断缺少可逐字核对的原文引句（原文文件未提供或未命中），转述一致仍需人工复核。"
        if note not in result.get("uncertainty", []):
            result.setdefault("uncertainty", []).append(note)

    # 来源逐条记录已在 prep 写入 result.sources，这里不再覆盖为计数。
    result["sources"] = [{k: v for k, v in item.items() if k != "abstract"} for item in sources]

    primary = {
        "manuscript_path": str(manuscript_path) if manuscript_path.is_file() else None,
        "sections": _section_positions(text),
        "claims": claim_map.get("claims", []),
        "task_spec": task_spec,
        "gap_response_alignment": alignment,
        "comparison_matrix": matrix,
    }
    # 引用格式是否驱动正文渲染：author-year/APA 类任务下仍用 [N] 数值引用 → 提示
    task_spec = primary["task_spec"] or {}
    # genre/audience 独立写入 result 顶层（prep 已写；finalize 兜底补齐，防止 prep 未执行）。
    for key in ("target_journal", "language", "citation_format", "genre", "audience", "task_mode"):
        if str(task_spec.get(key) or "").strip():
            result.setdefault(key, task_spec[key])
    cite_fmt = str(task_spec.get("citation_format", "") or "").lower()
    if cite_fmt and re.search(r"author|apa|harvard|著者|年份|authoryear", cite_fmt):
        if re.search(r"\[\d", text):
            result.setdefault("uncertainty", []).append(
                f"任务要求引用格式为 {task_spec.get('citation_format')}（author-year 类），"
                "但正文仍含数值引用 [N]；请按目标格式渲染后再交付。")
    disc = C.discover_inputs(C.input_dir())
    case = {}
    if disc["case_json"]:
        case = C.read_json(Path(disc["case_json"][0]), {}) or {}
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    values = {
        "manuscript": text, "text": text, "manuscript_path": primary["manuscript_path"],
        "claim_source_map": primary["claims"], "claim_map": primary["claims"],
        "change_log": change_log.get("changes", []), "changes": change_log.get("changes", []),
        "gap_response_alignment": alignment,
        "comparison_matrix": matrix,
    }
    # output_contract 的每个声明字段用实际产物值回填（与顶层同名字段一致），
    # 而不是保留 case.json 里的占位/null 模板。
    if contract is not None:
        result["output_contract"] = _fill_output_contract(contract, values)
    else:
        result["output_contract"] = result.get("output_contract", {})
    for name, section in primary["sections"].items():
        values[name] = section.partition("\n")[2].strip()
    if isinstance(contract, dict):
        specs = contract.get("properties", contract)
        fields = list(specs) if isinstance(specs, dict) else []
        required = contract.get("required", fields)
        if isinstance(contract.get("fields"), list):
            fields = required = contract["fields"]
    else:
        fields = required = contract if isinstance(contract, list) else []
    result["changes"] = values["changes"]
    result["primary_result"] = primary
    result["verification"] = verification
    for key in fields:
        if not isinstance(key, str) or key in ("status", "fields", "type", "required"):
            continue
        if key in values:
            result[key] = values[key]
        elif key not in result:
            result[key] = None
        if key in required and result[key] in (None, "", [], {}):
            missing_information.append({"field": key, "required": True, "value": None,
                                        "reason": "案例要求的字段尚未填入可用内容。"})
    if fallback:
        missing_information.append({"field": "final_manuscript", "required": True, "value": None,
                                    "reason": "已交付素材摘录稿，背景、比较、空白和贡献仍待形成正式论证。"})
    script_versions = {
        "intro": __version__,
        "_common": getattr(C, "__version__", "1.3"),
        "citation_style": getattr(sys.modules.get("citation_style"), "__version__", "1.0"),
        "comparison_matrix": getattr(sys.modules.get("comparison_matrix"), "__version__", "1.0"),
    }
    result.setdefault("runtime", {}).setdefault("script_versions", {}).update(script_versions)
    status = _decide_status(verification, missing_information)
    result["status"] = status
    result["missing_information"] = missing_information
    result["summary"] = (
        f"引言与相关工作：{verification.get('source_count', 0)} 来源，"
        f"{verification.get('citation_count', 0)} 处引用，{verification.get('claim_count', 0)} 条论断，"
        f"校验 fail {verification.get('fail_count', 0)}，必填字段缺失 {len(missing_information)}。"
    )
    artifacts = []
    for rel in ("manuscript.md", "sources_used.md", "claim_source_map.md", "change_log.md", "verification.json", "gap_response_alignment.json", "comparison_matrix.json"):
        p = out_dir / rel
        if p.exists():
            artifacts.append({"path": str(p), "kind": "markdown"})
    result["artifacts"] = artifacts
    result["coverage"] = result.get("coverage", {})

    if status == "partial":
        reasons = "; ".join(m.get("reason", "") for m in missing_information[:5]) or "校验 fail 项"
        result.setdefault("uncertainty", []).append(
            f"部分完成：{reasons}；详见 verification.json 与 missing_information。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效来源与成稿，需人工确认素材。")
    C.write_result(result)
    print(json.dumps({"status": status, "sources": verification.get("source_count", 0),
                      "citations": verification.get("citation_count", 0),
                      "fail_count": verification.get("fail_count", 0)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("prep", "sources", "check", "selftest", "map",
                                   "renumber", "tick", "finalize"):
        print(__doc__)
        return 2
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    result = C.load_result()
    t0 = time.time()

    if cmd == "selftest":
        cmd_selftest(wk_dir, result)
        return 0
    if cmd == "renumber":
        drop = None
        try:
            drop = int(args[1]) if len(args) > 1 else None
        except ValueError:
            drop = None
        cmd_renumber(wk_dir, out_dir, result, drop)
        return 0
    if cmd == "tick":
        requests = elapsed = None
        try:
            if len(args) > 1:
                requests = int(args[1])
            if len(args) > 2:
                elapsed = float(args[2])
        except ValueError:
            pass
        cmd_tick(result, requests, elapsed)
        return 0
    if cmd == "prep":
        result["status"] = "partial"
        result["summary"] = "Discovering source materials."
        C.write_result(result)
        sources = cmd_prep(in_dir, wk_dir, result)
        result["summary"] = f"Found {len(sources)} source records."
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "sources": len(sources)}, ensure_ascii=False))
        return 0
    if cmd == "sources":
        cmd_sources(wk_dir, out_dir)
        return 0
    if cmd == "check":
        cmd_check(wk_dir, result)
        return 0
    if cmd == "map":
        cmd_map(wk_dir, out_dir)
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "intro.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
