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

v1.4.0 新增门禁（均为 required，缺项 → status 不得判 ok）：
  * 占位符守恒：译文使用 ⟪Pn⟫ 时按 mask_map 回填；缺占位符（数字/引用等保护
    片段被吞）或出现未声明占位符 → 硬失败缺口；
  * 段级 source_hash：译文条目携带的 sha256 与源段指纹不一致 → 硬失败缺口；
  * 显式跳过（status=skipped）：豁免重译循环，仍如实计入覆盖率缺口。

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

_SCRIPT_VERSIONS = {
    "_common": "1.4.0",
    "prepare": "1.4.0",
    "verify": "1.4.0",
    "finalize": "1.4.0",
}


_SECTION_NUM_RE = re.compile(r"^\s*\d+(?:[.\-]\d+)*\.?\s*\S{0,40}$")
_SECTION_WORD_RE = re.compile(
    r"^\s*(abstract|introduction|methods?|results?|discussion|conclusions?|"
    r"references|acknowledg?e?ments?|摘要|引言|方法|结果|讨论|结论|参考文献|致谢)\s*$",
    re.IGNORECASE,
)
# 许可证/版权等样板行：不是论文标题，直接排除（arXiv v7 页首/页脚的 Google 许可声明等）。
_BOILERPLATE_RE = re.compile(
    r"^\s*(?:provided\s+proper\s+attribution|permission\s+is\s+granted|"
    r"google\s+hereby\s+grants|reproduce\s+the\s+tables|"
    r"copyright\s+|©\s|copyright\s*\(c\)|licensed\s+under|"
    r"all\s+rights\s+reserved|creative\s+commons|this\s+work\s+is\s+licensed|"
    r"use,\s+distribution\s+and\s+reproduction)",
    re.IGNORECASE,
)
# 标题样式词：首字母大写、其余小写（允许撇号/连字符），如 Attention Is All You Need。
_TITLE_WORD_RE = re.compile(r"^[A-Z][A-Za-z'’\-]*$")
# 标题内常见小写功能词（"A Survey on Graph Neural Networks" 的 on 等）。
_TITLE_FUNC_RE = re.compile(
    r"^(?:a|an|the|on|of|in|and|or|for|with|to|by|at|from|as|is|are|be|"
    r"via|per|vs|over|under)$",
    re.IGNORECASE,
)
# 人名形状（首字母大写 + 其余小写，允许连字符；含拉丁扩展字母如 Łukasz），
# 用于标题块中裁剪作者簇。
_NAME_WORD_RE = re.compile(
    r"^[A-Z\u00C0-\u017F][a-z\u00DF-\u024F]+(?:-[A-Z\u00C0-\u017F][a-z\u00DF-\u024F]+)*$"
)
# 名字中间的首字母缩写（"Aidan N. Gomez" 的 N.）。
_INITIAL_RE = re.compile(r"^[A-Z]\.$")
# 作者标记（上标符号）：∗†‡§ 分隔作者，其后跟机构/邮箱。
_AUTHOR_MARKER_RE = re.compile(r"[∗†‡§]")
# 机构/单位关键词：标题块与作者合并在一行时，作者人名簇后常紧跟机构词
# （如 "Jacob Devlin … Google AI Language"），据此定位作者簇的右边界。
_AFFIL_WORDS = {
    "google", "microsoft", "university", "universities", "college", "institute",
    "institutes", "laboratory", "laboratories", "labs", "inc", "ltd", "llc",
    "corp", "corporation", "school", "center", "centre", "department", "research",
    "deepmind", "openai", "meta", "facebook", "apple", "amazon", "ibm", "nvidia",
    "intel", "adobe", "salesforce", "tencent", "alibaba", "baidu", "bytedance",
    "huawei", "stanford", "berkeley", "oxford", "cambridge", "princeton",
    "harvard", "yale", "cornell", "eth", "epfl", "nus", "ntu", "tsinghua",
    "peking", "fudan", "zhejiang", "sjtu", "ustc", "hku", "cuhk", "cmu", "mit",
    "brain", "toronto",
}
# 页边竖排水印残片（arXiv 首页 "2023"/"[cs.CL]"/"arXiv:…"/月份/版本号数字）：
# 标题块合并行里出现这些 token 时跳过，不打断作者簇解析（防 extraction 被水印截断）。
_WATERMARK_TOKEN_RE = re.compile(
    r"^(?:19|20)\d{2}$|^\[\S{1,30}\]$|^arXiv:[\w.\-/]+$|^\d{1,2}$|"
    r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?$",
    re.IGNORECASE,
)


def _title_run_span(text: str):
    """Same token rules as before, plus span info.

    Returns (run_text, run_tokens, start_idx, end_idx): the first
    heading-sized Title-Case run of `text` and the token indexes it covers
    (end_idx = index of the first token after the run). 不再硬截断前 15 词：
    完整返回 run，由调用方（_title_meta 的验收/裁剪逻辑）决定取多长，
    避免 "BERT: Pre-training of …" 这类与作者合并的标题块被截断后拒收。
    """
    run = []
    uc_count = 0
    started = False
    start_idx = None
    toks = (text or "").split()
    end_idx = len(toks)
    for i, tok in enumerate(toks):
        tok = tok.strip(".,;:()[]\"'“”„«»")
        if not tok:
            continue
        if tok[0] in "∗*†‡@&©" or tok.startswith("http"):
            if started:
                end_idx = i
                break
            continue
        if _TITLE_WORD_RE.match(tok):
            if start_idx is None:
                start_idx = i
            run.append(tok)
            uc_count += 1
            started = True
        elif started and _TITLE_FUNC_RE.match(tok) and uc_count >= 1:
            run.append(tok)
        else:
            if started:
                end_idx = i
                break
    text_out = " ".join(run) if len(run) >= 2 and uc_count >= 2 else ""
    return text_out, run, (start_idx if start_idx is not None else 0), end_idx


def _title_run(text: str) -> str:
    """Extract the first heading-sized Title-Case run from a line.

    A run = 2+ consecutive tokens where each token either starts with an
    uppercase letter (rest lowercase; apostrophes/hyphens allowed) or is a
    lowercase function word between Title-Case words ("A Survey on Graph
    Neural Networks"). A token starting with a digit, a lowercase non-function
    word, or a symbol (∗/†/@ …) terminates the run; non-run tokens before the
    first word are skipped. This turns the bbox merged block
    "Attention Is All You Need 2023 Ashish Vaswani ∗ …" into the real title
    "Attention Is All You Need"（run 本身不再截断，验收由调用方完成）。
    """
    return _title_run_span(text)[0]


# 标题 run 之后与作者名粘连的上标标记（"Vaswani∗"、"Gomez∗†"、"Polosukhin∗‡"）：
# 视为标题块的可裁剪尾巴（作者部分），不因此拒收标题 run。
_MARKER_GLUED_TAIL_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ.'’\-]*[∗*†‡§]+$")


def _title_run_accepted(text: str, run: str, start_idx: int | None = None) -> bool:
    """Is a Title-Case run a plausible title for its line?

    Accept when the run covers the whole line, or when it is followed by a
    date/authors part (digit- or symbol-leading token, or an email/花括号
    机构邮箱块) of a merged title block and has >=3 words. v1.3.7 起，run 之后
    的 arXiv:1706.03762v7 / [cs.CL] / 日期（2 Aug 2023）等页首水印残片以及与
    名字粘连的作者标记（Vaswani∗）也视为可裁剪尾巴：title 取 run 本身、尾巴
    交给作者解析，而不是整行拒收后回退到错误行（attention.pdf v7 曾因此把
    title 取成 "Conference on Neural Information Processing Systems NIPS"）。
    A run followed by a lowercase word is body text (e.g. "The Transformer
    architecture is proposed here."), not a title.
    """
    tokens = (text or "").split()
    run_tokens = run.split()
    if start_idx is None:
        try:
            idx = tokens.index(run_tokens[0])
        except ValueError:
            return False
    else:
        idx = start_idx
    if idx + len(run_tokens) >= len(tokens):
        return True
    nxt_raw = tokens[idx + len(run_tokens)]
    nxt = nxt_raw.strip(".,;:()[]\"'“”„«»")
    if not nxt:
        return True
    if nxt[0].isdigit():
        return True
    if nxt[0] in "∗*†‡@&©" or "@" in nxt or nxt.startswith("{"):
        return len(run_tokens) >= 3
    # v1.3.7：水印/日期类尾巴与粘连标记尾巴 → 按标题块接受（可裁剪尾巴）。
    # 纯数字括号（"[12]" 引用）不视为标题尾巴，避免把带引用的正文误判成标题。
    wm_raw = _WATERMARK_TOKEN_RE.match(nxt_raw)
    wm = _WATERMARK_TOKEN_RE.match(nxt)
    if wm_raw or wm:
        cand = (wm_raw or wm).group(0)
        if not (cand.startswith("[") and not re.search(r"[A-Za-z]", cand)):
            return len(run_tokens) >= 3
    if _MARKER_GLUED_TAIL_RE.match(nxt):
        return len(run_tokens) >= 3
    return False


def _title_prefix_valid(run_tokens: list) -> bool:
    """裁剪后的标题前缀是否成立：≥4 词、不以功能词结尾、含非人名锚点词。

    锚点要求防止把「全是人名形状的长词串」误当成标题（宁可整 run 保留也不误裁）。
    """
    if len(run_tokens) < 4:
        return False
    if _TITLE_FUNC_RE.match(run_tokens[-1]):
        return False
    if not any(not _NAME_WORD_RE.match(t) for t in run_tokens):
        return False
    return True


def _cut_at_first_author_cluster(run_tokens: list, tail_text: str) -> int | None:
    """标题块行内作者簇的裁剪点（run 与作者/机构/邮箱合并在同一行时）。

    Returns the index of the first author token in `run_tokens`, or None.

    触发条件：run 之后的 tail 必须带作者标记/邮箱/花括号（合并行才有作者部分）。
    定位：run 内第一个机构关键词（Google/Microsoft/University…）之前的连续
    人名簇 = 作者名单（如 "… Language Understanding Jacob Devlin … Google AI
    Language" 中 Google 前面的 Jacob…Toutanova 簇）；裁剪点 = 簇起点。若簇起点
    之前的标题前缀以功能词结尾（标题在 "for" 处换行、行尾词不足），向后顺延
    2 个人名词再裁（"for Language Understanding" 这类 ≤2 词的标题尾）。
    无法定位或簇太短（<2 人名词）时返回 None，交给 _trim_trailing_authors
    的尾部裁剪兜底，宁可保留也不误裁。
    """
    if not (_AUTHOR_MARKER_RE.search(tail_text or "") or "@" in (tail_text or "")
            or "{" in (tail_text or "")):
        return None
    n = len(run_tokens)
    for i, tok in enumerate(run_tokens):
        if tok.lower() not in _AFFIL_WORDS:
            continue
        s = i - 1
        while s >= 0 and _NAME_WORD_RE.match(run_tokens[s]):
            s -= 1
        clen = i - 1 - s
        if clen < 2:
            continue
        cut = s + 1
        prefix = run_tokens[:cut]
        if prefix and _TITLE_FUNC_RE.match(prefix[-1]):
            cut = min(cut + 2, i)
        return cut
    return None


def _trim_trailing_authors(run: str, tail: str) -> str:
    """Trim the trailing personal-name cluster from a title run.

    当 run 之后跟着作者标记（∗†‡§）或邮箱（标题块与作者/机构合并在一行）时，
    把 run 尾部的人名簇（首字母大写词）裁掉：要求剩余部分仍有 ≥3 个词、
    不以功能词结尾、且含有非人名形状的锚点词（全大写词/功能词等），
    否则宁可保留原 run（宁缺毋滥，不误裁正常标题）。

    v1.3.5 兜底：run 全为人名形状（标题词也首字母大写，如水印被剔除后的
    "Attention Is All You Need Ashish Vaswani"）且 tail 以「作者标记 + 人名簇」
    开头时，按 tail 首个人名簇的大小裁剪尾部（剩余 ≥4 词且不以功能词结尾），
    否则保持原 run。
    """
    if not _AUTHOR_MARKER_RE.search(tail or "") and "@" not in (tail or ""):
        return run
    tokens = run.split()
    k = len(tokens)
    while k > 0 and _NAME_WORD_RE.match(tokens[k - 1]):
        k -= 1
    if k == len(tokens):
        return run
    if k < 3:
        m = re.match(
            r"^\s*[∗†‡§]\s+((?:[A-Z\u00C0-\u017F][a-z\u00DF-\u024F]+\s+){0,2}"
            r"[A-Z\u00C0-\u017F][a-z\u00DF-\u024F]+)",
            tail or "",
        )
        if not (len(tokens) >= 5 and m):
            return run
        clen = len(m.group(1).split())
        if len(tokens) - clen < 4:
            return run
        k = len(tokens) - clen
        rest = tokens[:k]
        if _TITLE_FUNC_RE.match(rest[-1]):
            return run
        return " ".join(rest)
    rest = tokens[:k]
    if _TITLE_FUNC_RE.match(rest[-1]):
        return run
    if not any(not _NAME_WORD_RE.match(t) for t in rest):
        return run
    return " ".join(rest)


def _extract_authors_from_tail(tail_tokens: list) -> str:
    """Marker-delimited personal-name clusters from a title-block tail.

    只取「由 ∗†‡§ 分隔、每个簇 ≤3 个人名形状词」的簇；遇到机构名/邮箱/花括号
    等无法区分的内容时进入机构模式（跳过后缀直到作者标记或新的人名行）；
    页边水印残片（2023/[cs.CL]/arXiv:…/月份/页码数字）直接跳过，不打断解析；
    提取不到的簇不猜测，诚实返回已确定部分。

    v1.3.5 增强：容忍中间名缩写（Aidan N. Gomez）、拉丁扩展字母（Łukasz Kaiser）；
    人名簇过长时按「下一词是缩写 + 簇内已有缩写」信号切分（attention.pdf 的
    第二作者行 Llion Jones | Aidan N. Gomez | Łukasz Kaiser），可完整取出 8 位作者。
    v1.3.7 增强：上标作者标记与名字粘连（attention.pdf v7 的 "Vaswani∗"、
    "Gomez∗†"、"Polosukhin∗‡"）——先剥尾随标记，剥出名字入簇后立即 flush
    （标记 = 该作者簇的结束），不再把 "Ashish" 单独当成作者。
    v1.3.8 修复：尾巴里没有任何作者信号（∗†‡§ / 邮箱 / 花括号机构块）时直接
    返回空——标题内嵌数字 "An Image is Worth 16x16 Words: Transformers…" 的
    尾巴 "16x16 Words: Transformers…" 曾被逐词当成人名簇，伪造出 authors=
    "Words Transformers, Image Recognition, Scale"。
    """
    tail_joined = " ".join(tail_tokens)
    if not (_AUTHOR_MARKER_RE.search(tail_joined) or "@" in tail_joined or "{" in tail_joined):
        return ""
    authors = []
    cur = []
    affil_mode = False
    n = len(tail_tokens)

    def _flush():
        nonlocal cur
        if 1 <= len(cur) <= 3:
            authors.append(" ".join(cur))
        cur = []

    for i, tok in enumerate(tail_tokens):
        raw = tok.strip(",;:()[]\"'")  # 保留尾随句点：中间名缩写 "N." 不丢点
        if not raw:
            continue
        # v1.3.7：剥掉与名字粘连的尾随作者标记（∗†‡§）；标记即作者簇结束信号。
        raw_stripped = raw.rstrip(" ∗*†‡§")
        trailing_marker = raw_stripped != raw
        raw = raw_stripped
        if not raw:  # 纯标记 token（如单独的 ∗）：与原来一样 flush + 退出机构模式
            _flush()
            affil_mode = False
            continue
        if _INITIAL_RE.match(raw):
            if not affil_mode:
                cur.append(raw)
            continue
        t2 = raw.strip(".")
        if not t2:
            continue
        if _WATERMARK_TOKEN_RE.match(t2):
            continue  # 水印残片：跳过，不 flush 当前簇、不进入机构模式
        if t2 in ("∗", "*", "†", "‡", "§"):
            _flush()
            affil_mode = False
            continue
        if "{" in tok or "@" in tok or tok.startswith("http") or tok.startswith("("):
            _flush()
            affil_mode = True  # 邮箱/花括号机构块之后是机构区，跳过直到标记或新人名行
            continue
        if t2.lower() in _AFFIL_WORDS:
            _flush()
            affil_mode = True
            continue
        prev_raw = tail_tokens[i - 1].strip(",;:()[]\"'") if i > 0 else ""
        if affil_mode:
            # 机构区后新起的人名行（邮箱/标记等非人名 token 之后）。
            # v1.3.7：前一个 token 是全小写字母词（"University of Toronto" 的
            # of）时保持机构模式，防止把机构名尾词（如未知大学的 "Amsterdam"）
            # 误当作者。带尾随标记的人名（"…gmail.com Vaswani∗"）立即成簇。
            if (_NAME_WORD_RE.match(t2) and not _NAME_WORD_RE.match(prev_raw)
                    and not (prev_raw.isalpha() and prev_raw.islower())):
                affil_mode = False
                cur = [t2]
                if trailing_marker:
                    _flush()
            continue
        if _NAME_WORD_RE.match(t2):
            nxt_raw = tail_tokens[i + 1].strip(",;:()[]\"'") if i + 1 < n else ""
            if trailing_marker:
                cur.append(t2)
                _flush()
            elif _INITIAL_RE.match(nxt_raw) and len(cur) >= 2:
                _flush()  # "… Jones | Aidan N. Gomez"：缩写前的名字开启新簇
                cur = [t2]
            elif len(cur) >= 3 and any(_INITIAL_RE.match(c) for c in cur):
                _flush()  # 簇已满 3 词且含缩写 → 后续名字开启新簇
                cur = [t2]
            else:
                cur.append(t2)
            continue
        _flush()
    _flush()
    return ", ".join(authors)


def _sentence_case_title_ok(text: str) -> bool:
    """句首大写（sentence case）标题的保守识别：首词大写、其余词全小写。

    ELMo 标题 "Deep contextualized word representations" 只有首词大写，不是
    Title-Case 词串，会被 `_title_run_span` 漏掉（run 只有 "Deep" 一个词），
    随后把 Title-Case 的机构行 "Allen Institute for Artificial Intelligence"
    误当标题。此函数只识别「首词大写 + 其余全是小写词（允许连字符/撇号，
    不含数字、大写字母、作者标记）」的候选行，作为 sentence-case 标题。
    """
    t = (text or "").strip()
    words = t.split()
    if len(words) < 4:
        return False
    if not re.match(r"^[A-Z][a-z]+$", words[0]):
        return False
    for w in words[1:]:
        if not re.match(r"^[a-z][a-z'’\-]*$", w):
            return False
    return True


def _title_meta(segments: list) -> dict:
    """Extract title/authors metadata from the leading segments.

    Returns {"title", "authors", "abstract", "note"}. 先对候选行做字母间隔
    归一化（"L O RA: L OW -R ANK ..." → "LORA: LOW-RANK ..."）再检测标题；
    标题块与作者/机构/邮箱合并在一行时，title 只取标题样式的开头部分，
    authors 诚实列出可确定的作者簇（分离失败时置空并在 note 说明），
    绝不把整条合并行当作 title。
    """
    candidates = [s for s in segments[:12]
                  if s.get("type") in ("heading", "text") and len(s["text"].strip()) > 8]

    def _looks_like_boilerplate_or_section(t: str) -> bool:
        return bool(_BOILERPLATE_RE.match(t) or _SECTION_NUM_RE.match(t) or _SECTION_WORD_RE.match(t))

    # v1.3.9：句首大写的 sentence-case 标题（ELMo）优先于后文 Title-Case 行
    # （机构名等）。先取首个非样板候选行，判定其是否为 sentence-case 标题；
    # 若是，且后续循环在某个后文候选上找到 Title-Case run，就改取首个候选。
    first_eligible = None
    for s in candidates:
        collapsed = C.collapse_letterspacing(s["text"].strip())
        if _looks_like_boilerplate_or_section(collapsed):
            continue
        first_eligible = collapsed
        break
    first_sentence_case = bool(first_eligible and _sentence_case_title_ok(first_eligible))

    for s in candidates:
        t = s["text"].strip()
        collapsed = C.collapse_letterspacing(t)
        if _looks_like_boilerplate_or_section(collapsed):
            continue
        if first_sentence_case and collapsed != first_eligible:
            return {"title": first_eligible, "authors": "", "abstract": "",
                    "note": ("标题为句首大写（sentence case），非 Title-Case 词串；"
                             "已优先取首个候选行作为标题，作者名单未能可靠提取（置空，请人工核对）。")}
        run, rtoks, start, end = _title_run_span(collapsed)
        if run and 4 <= len(rtoks) <= 120:
            # v1.3.7：run 内混入月份/日期类水印残片（标题行与 arXiv 行合并、
            # "Aug" 被读进 run，如 "…Is All You Need Aug 2023 …"）时，从第一个
            # 此类 token 处截断 run（可裁剪尾巴），而不是整行拒收。
            wm_cut = next((j for j, rt in enumerate(rtoks)
                           if _WATERMARK_TOKEN_RE.match(rt)), None)
            if (wm_cut is not None and wm_cut >= 4
                    and not _TITLE_FUNC_RE.match(rtoks[wm_cut - 1])):
                rtoks = rtoks[:wm_cut]
                run = " ".join(rtoks)
                end = start + wm_cut
            tail_toks = collapsed.split()[end:]
            tail_text = " ".join(tail_toks)
            # 行内作者簇裁剪（BERT 类标题块：标题+作者+机构+邮箱全在合并行）：
            # run 不再硬截断，先尝试在机构词前的作者簇处裁出标题前缀，
            # 用原始 token（保留 "BERT:" 的冒号等原文标点）重建 title。
            raw_toks = collapsed.split()[start:end]
            cut = (_cut_at_first_author_cluster(rtoks, tail_text)
                   if len(raw_toks) == len(rtoks) else None)
            if cut is not None and 1 <= cut <= len(rtoks):
                prefix_rtoks = rtoks[:cut]
                if _title_prefix_valid(prefix_rtoks):
                    title = " ".join(raw_toks[:cut]).strip()
                    authors = ""
                    note = ("标题块与作者/机构/邮箱合并在一行：title 取作者簇之前的"
                            "标题样式开头部分；作者名单无标记分隔，无法可靠切分，"
                            "authors 置空，完整名单请人工核对。")
                    return {"title": title, "authors": authors,
                            "abstract": "", "note": note}
            if _title_run_accepted(collapsed, run, start):
                trimmed = _trim_trailing_authors(run, tail_text)
                if trimmed != run:
                    dropped = rtoks[len(trimmed.split()):]
                    head_authors = " ".join(dropped)
                    tail_authors = _extract_authors_from_tail(tail_toks)
                    authors = ", ".join(x for x in (head_authors, tail_authors) if x)
                    note = ("标题块与作者/机构/邮箱合并在一行：title 取标题样式的开头部分；"
                            "authors 仅列出可确定的作者簇（完整名单请人工核对）。")
                    return {"title": trimmed, "authors": authors,
                            "abstract": "", "note": note}
                tail_authors = _extract_authors_from_tail(tail_toks)
                if tail_authors:
                    return {"title": run, "authors": tail_authors,
                            "abstract": "",
                            "note": "标题块与作者合并在一行：authors 为标记分隔的可确定作者簇，完整名单请人工核对。"}
                return {"title": run, "authors": "", "abstract": "",
                        "note": "标题块内未能可靠提取作者名单（authors 置空，完整名单请人工核对）。"}
    for s in candidates:
        t = s["text"].strip()
        collapsed = C.collapse_letterspacing(t)
        if not _looks_like_boilerplate_or_section(collapsed):
            return {"title": collapsed[:200], "authors": "", "abstract": "",
                    "note": "标题块未识别出标题样式词串：title 取行首 200 字符（可能含作者/机构，请人工核对）。"}
    return {"title": segments[0]["text"][:200] if segments else "",
            "authors": "", "abstract": "",
            "note": "未找到可识别的标题块：authors 置空，标题与作者请人工核对。"}


def _title_from(segments: list) -> str:
    """First plausible title from the leading segments (letter-spacing aware)."""
    return _title_meta(segments)["title"]


def build_translation_md(segments: list, tid_map: dict, direction: str = "en2zh") -> str:
    en = direction == "zh2en"
    title = "# Bilingual Translation (paragraph-level)" if en else "# 双语对照译文（段落级）"
    src_label, tgt_label = ("**Source**", "**Translation**") if en else ("**原文**", "**译文**")
    note_label = "**Note**" if en else "**说明**"
    basis_label = "**Basis**" if en else "**译法依据**"
    page_prefix = "## Page" if en else "## 第"
    page_suffix = "" if en else " 页"
    lines = [title, ""]
    pages = sorted({s["page"] for s in segments})
    for page in pages:
        lines.append(f"{page_prefix} {page}{page_suffix}")
        lines.append("")
        for s in segments:
            if s["page"] != page:
                continue
            t = tid_map.get(s["id"], {})
            zh = C.translation_text(t) or "〔待补:未译〕"
            # v1.4.0：译文使用 ⟪Pn⟫ 占位符时按 mask_map 回填原文片段再落盘；
            # 缺失的占位符保持原样（另在 missing_information 记 required 缺口）。
            if s.get("mask_map") and C.PH_RE.search(zh):
                zh, _missing, _unknown = C.unmask_translation(zh, s.get("mask_map"))
            note = (t.get("note") or "").strip()
            basis = (t.get("basis") or "").strip()
            lines.append(f"### {s['id']}（{s['type']}）")
            lines.append(f"{src_label}: {s['text']}")
            lines.append(f"{tgt_label}: {zh}")
            if note:
                lines.append(f"{note_label}: {note}")
            if basis:
                lines.append(f"{basis_label}: {basis}")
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


_CITE_RE = re.compile(r"[\[［]\d+(?:\s*[-–,]\s*\d+)*[\]］]")


def _norm_marker_text(text: str) -> str:
    """归一化引用标记：去空白 + 全角括号/方括号 → 半角（与 verify.py S6 同口径）。

    v1.3.11：此前 finalize 的引用核验用裸子串 `t not in zh`，既不去空白也不
    归一化全角/半角——"[16, 17]" 与 "[16,17]"、"［16,17］" 等价写法被误判缺失，
    导致 evidence.verified 被错误置否。现在与 verify 同口径归一化。
    """
    t = re.sub(r"\s+", "", text or "")
    return t.replace("［", "[").replace("］", "]").replace("（", "(").replace("）", ")")


def _key_tokens_missing(src: str, zh: str) -> list:
    """原文段中应被译文保留的关键标记（数字/引用/单位），在译文中缺失者。

    避免 evidence.verified 变成「自指恒真」：这里做的是原文→译文的交叉校验，
    而不是把原文自身 join 成 corpus 后自匹配。

    v1.3.6：数字与单位判定复用 verify 的共享实现（_common.missing_number_tokens /
    _common.compute_unit_equivalence），与 verify S4/S5b 同一口径——合法量级
    改写（4.5 million→450 万、175 billion→1750 亿）与合法单位换算
    （5 mg→0.005 g）不再被裸子串匹配误判缺失；引用标记仍按整 token 比对。
    """
    unit_equiv_values, _unit_notes = C.compute_unit_equivalence(src or "", zh or "")
    missing = C.missing_number_tokens(src or "", zh or "",
                                      unit_equiv_values=unit_equiv_values)
    zh_norm = _norm_marker_text(zh)
    missing += [t for t in _CITE_RE.findall(src or "") if _norm_marker_text(t) not in zh_norm]
    missing += C.missing_unit_suffixes(src or "", zh or "")
    return missing


def build_evidence(segments: list, tid_map: dict, glossary: list, max_evidence: int = 120) -> list:
    """每条证据：claim + 逐字 quote + locator + kind + verified（可复核契约）。

    verified 同时要求：
      1) 证据 quote 能在原文 corpus 中逐字检索命中（防拼接/改写）；
      2) 原文同段的数字/引用标记/单位关键 token 在译文中保留（防翻译漏改）。
    """
    evidence = []
    corpus = C.normalize_quote("\n".join(s["text"] for s in segments))
    for s in segments:
        t = tid_map.get(s["id"], {})
        zh = C.translation_text(t)
        if not zh or zh.startswith("〔待补") or zh.startswith("〔未译"):
            continue
        # v1.4.0：占位符路径先回填再核验（缺占位符时回填可得的部分，缺项另行记缺口）。
        if s.get("mask_map") and C.PH_RE.search(zh):
            zh, _missing, _unknown = C.unmask_translation(zh, s.get("mask_map"))
        quote = s["text"][:200]
        qm = C.quote_match(quote, corpus)
        quote_found = qm["matched"]
        missing = _key_tokens_missing(s["text"], zh)
        token_ok = not missing
        claim = f"段落 {s['id']} 的译文已产出，且原文同段数字/引用/单位关键标记在译文中保留"
        if missing:
            claim += f"（缺失 {missing[:4]}）"
        entry = {
            "id": f"E{len(evidence) + 1}",
            "claim": claim,
            "quote": quote,
            "locator": f"segment {s['id']}, page {s['page']}",
            "kind": "direct",
            "verified": bool(quote_found and token_ok),
        }
        if qm["mode"] == "hyphen_join":
            # 诚实标注：quote 保留原始行尾连字符，另记录原文在该处存在换行断词。
            entry["quote_break"] = "hyphen"
            entry["quote_break_note"] = qm["detail"]
            entry["claim"] += f"（quote 跨越原文软换行连字符：{qm['detail']}）"
        evidence.append(entry)
        if len(evidence) >= max_evidence:
            break
    for g in glossary:
        if g.get("status") == "locked" and g.get("target"):
            ev = g.get("evidence", {}) or {}
            quote = ev.get("quote", "") or ""
            qm = C.quote_match(quote, corpus)
            entry = {
                "id": f"E{len(evidence) + 1}",
                "claim": f"术语 {g['source']} → {g['target']}（锁定译名）",
                "quote": quote[:200],
                "locator": f"segment {ev.get('id', '')}, page {ev.get('page', '')}",
                "kind": "direct",
                "verified": qm["matched"],
            }
            if qm["mode"] == "hyphen_join":
                entry["quote_break"] = "hyphen"
                entry["quote_break_note"] = qm["detail"]
                entry["claim"] += f"（quote 跨越原文软换行连字符：{qm['detail']}）"
            evidence.append(entry)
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
    title_meta = _title_meta(segments)
    document = {
        "title": title_meta.get("title", ""),
        "authors": title_meta.get("authors", ""),
        "abstract": title_meta.get("abstract", ""),
        "pages": meta.get("pages", 0) or len({s["page"] for s in segments}),
        "src_lang": meta.get("src_lang", "unknown"),
        "direction": meta.get("direction", "unknown"),
    }
    if title_meta.get("note"):
        document["notes"] = title_meta["note"]
    return {
        "document": document,
        "unit_index": unit_index,
        "glossary": glossary_out,
        "coverage": coverage,
        "placeholder_semantics": {
            "not_done": "〔待补:…〕 未做",
            "script_placeholder": "〔未译:…〕 脚本占位",
            "unsure": "〔存疑:…〕 已译但不确信",
        },
    }


def _has_title_like_word(title: str) -> bool:
    """title 是否含有标题样式词（首字母大写/全大写词）或 CJK 词。

    用于「title 明显错误」的判定：像 "…is important for nlp." 这类全小写
    残句不含任何标题样式词，属于提取失败；"LORA LOW-RANK …" 的全大写词
    与 "Attention Is All You Need" 的 Title-Case 词都算有效标题词。
    """
    if re.search(r"[\u4e00-\u9fff]", title or ""):
        return True
    return any(_TITLE_WORD_RE.match(w.strip(".,;:()[]\"'“”„«»"))
               for w in (title or "").split())


def _record_title_meta_health(result: dict, primary: dict) -> None:
    """标题/作者提取失败或明显错误时，在 result 级记录 degradation + note。

    v1.3.7：此前 title/authors 提取失败时结果静默无痕（attention.pdf v7 曾把
    title 取成 "Conference on Neural Information Processing Systems NIPS"、
    authors 取成 "Long Beach" 却不留任何说明，status 照常判 ok）。现在：
    title 为空、不含任何标题样式词，或 authors 为空时，记 degradation 并在
    document.notes 追加说明，绝不静默。
    """
    doc = primary.get("document") or {}
    title = (doc.get("title") or "").strip()
    authors = (doc.get("authors") or "").strip()
    problems = []
    if not title:
        problems.append("标题提取失败：document.title 为空，未识别出标题样式词串，请人工核对补齐。")
    elif not _has_title_like_word(title):
        problems.append(f"标题疑似错误：document.title={title[:100]!r} 不含标题样式词，请人工核对。")
    if not authors:
        problems.append("作者提取失败：document.authors 为空，未能可靠提取作者名单，请人工核对补充。")
    for p in problems:
        C.record_degradation(result, p, "finalize.title_meta")
    if problems:
        note = (doc.get("notes") or "").strip()
        doc["notes"] = (note + " " + " ".join(problems)).strip()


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


def check_contract_gate(result: dict, contract: dict, artifacts: list) -> list:
    """轻量 output_contract 门禁：required 顶层字段/产物文件名是否齐备。

    result.json 自身 17 个顶层字段由骨架保证；这里只把「契约点名要求、但结果
    确实缺失」的项列为缺口：(field, severity)。产物文件名只匹配翻译类产物名，
    避免把契约里的无关字符串误判为缺口。
    """
    issues = []
    if not isinstance(contract, dict):
        return issues
    artifact_names = {Path(a.get("path", "")).name for a in artifacts}
    req = contract.get("required")
    if isinstance(req, list):
        for f in req:
            if not isinstance(f, str) or not f:
                continue
            if f in artifact_names or f == "result.json":
                continue
            if f in result and result.get(f):
                continue
            issues.append((f, "required"))
    names = set()
    _fname_re = re.compile(r"^[\w.\-]*(?:translation|glossary|bilingual|extracted)[\w.\-]*\.(?:md|csv|json|txt)$")

    def collect(node):
        if isinstance(node, str) and _fname_re.match(node):
            names.add(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                collect(k)
                collect(v)
        elif isinstance(node, list):
            for i in node:
                collect(i)

    collect(contract)
    for n in sorted(names):
        if n not in artifact_names:
            issues.append((f"file:{n}", "warning"))
    return issues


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
    verification = C.read_json(wk_dir / "verification.json", {})
    coverage = verification.get("coverage", {})
    fail_count = verification.get("fail_count", 0)
    warn_count = verification.get("warn_count", 0)
    basis_missing = verification.get("basis_missing", [])
    verify_missing = not verification

    tid_map = {t.get("id"): t for t in translations if isinstance(t, dict)}
    case = _read_case(C.input_dir())
    contract = C.find_output_contract(case)
    if contract:
        result["output_contract"] = contract

    # finalize 不依赖 verify：verification.json 缺失时从 translations 直接算基础覆盖率。
    if not coverage or not coverage.get("units_total"):
        units_total = len(segments)
        done = 0
        for s in segments:
            zh = C.translation_text(tid_map.get(s["id"]))
            if zh and not re.search(r"〔待补:|〔未译:", zh):
                done += 1
        rate = round(done / units_total, 3) if units_total else None
        coverage = {
            "units_total": units_total, "units_translated": done,
            "units_not_done": units_total - done, "coverage_rate": rate,
            "required": units_total, "done": done, "rate": rate,
            "missing": [], "notes": "verification.json 缺失，finalize 由 translations.json 计算基础覆盖率；建议先跑 verify.py。",
        }

    # unconditional outputs
    translation_md = build_translation_md(segments, tid_map, meta.get("direction", "en2zh"))
    md_path = out_dir / "translation.md"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        md_path.write_text(translation_md, encoding="utf-8")
    except Exception:
        pass
    csv_path = build_glossary_csv(glossary, out_dir / "glossary.csv")

    # artifacts list（在 output_contract 门禁之前算好）
    artifacts = []
    for rel in ("translation.md", "glossary.csv", "extracted_text.md"):
        p = out_dir / rel
        if p.exists():
            artifacts.append({"path": f"outputs/{rel}", "kind": "output"})

    evidence = build_evidence(segments, tid_map, glossary)
    primary = build_primary_result(segments, tid_map, glossary, meta, coverage)
    _record_title_meta_health(result, primary)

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
        t = tid_map.get(s["id"])
        zh = C.translation_text(t)
        entry_status = (t.get("status") or "").strip() if isinstance(t, dict) else ""
        if not zh or re.search(r"〔待补:|〔未译:", zh):
            if entry_status == "skipped":
                missing_info.append({
                    "field": f"translations.{s['id']}",
                    "reason": "该段显式跳过（status=skipped）：豁免硬失败/重译循环，仍如实计入覆盖率缺口",
                    "severity": "required",
                })
            else:
                missing_info.append({
                    "field": f"translations.{s['id']}",
                    "reason": "该段无有效译文（未译/占位未完成）",
                    "severity": "required",
                })
            continue
        # v1.4.0：占位符数量守恒（缺占位符 = 硬失败 → required 缺口，status 不得判 ok）
        if s.get("mask_map") and C.PH_RE.search(zh):
            _, missing_ph, unknown_ph = C.unmask_translation(zh, s.get("mask_map"))
            if missing_ph:
                missing_info.append({
                    "field": f"translations.{s['id']}.masked_token",
                    "reason": f"译文丢失占位符 {missing_ph[:5]}（对应原文片段 {[m.get('original', '') for m in s.get('mask_map', []) if m.get('placeholder') in missing_ph][:5]}），数字/引用等保护片段不得在翻译中被吞掉",
                    "severity": "required",
                })
            if unknown_ph:
                missing_info.append({
                    "field": f"translations.{s['id']}.masked_token",
                    "reason": f"译文出现 mask_map 未声明的占位符 {unknown_ph[:5]}（疑似幻觉占位符）",
                    "severity": "required",
                })
        # v1.4.0：段级 source_hash 账本（翻译对象与源段指纹不一致 → required 缺口）
        seg_hash = s.get("source_hash") or ""
        entry_hash = (t.get("source_hash") or "").strip() if isinstance(t, dict) else ""
        if seg_hash and entry_hash and entry_hash != seg_hash:
            missing_info.append({
                "field": f"translations.{s['id']}.source_hash",
                "reason": "译文条目携带的 source_hash 与当前源段指纹不一致（可能译了别的段/旧版本源文），请以当前源段重译",
                "severity": "required",
            })
    if fail_count:
        missing_info.append({
            "field": "verification.fail_count",
            "reason": f"{fail_count} 段机械核验失败（数字/引用/保护令牌/组间调换/公式编号缺失或占位未完成）",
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
    no_quote = [g.get("source", "?") for g in glossary
                if g.get("status") == "locked" and not (g.get("evidence") or {}).get("quote")]
    if no_quote:
        missing_info.append({
            "field": "glossary[].evidence.quote",
            "reason": f"锁定术语缺少原文逐字 quote：{no_quote[:10]}（没有 quote 不得锁定）",
            "severity": "required",
        })
    if verify_missing and units_translated > 0:
        missing_info.append({
            "field": "verification.checks",
            "reason": "未找到 verification.json，机械核验未执行；status 不能判 ok",
            "severity": "required",
        })
    if basis_missing:
        missing_info.append({
            "field": "translations[].basis",
            "reason": f"{len(basis_missing)} 段已译但未写译法依据：{basis_missing[:10]}",
            "severity": "warning",
        })

    # output_contract 门禁：契约点名要求但结果缺失的字段/产物文件 → 缺口
    # BUGFIX(reading03 test): gate 必须在 primary_result/evidence 组装之后检查，
    # 否则契约里点名由 finalize 自身产出的字段（如 primary_result/evidence）会被误判缺失。
    gate_view = dict(result)
    gate_view["primary_result"] = primary
    gate_view["evidence"] = evidence
    gate_issues = check_contract_gate(gate_view, gate_view.get("output_contract", {}) or {}, artifacts)
    for field, sev in gate_issues:
        missing_info.append({
            "field": field,
            "reason": "output_contract 点名要求但结果中缺失（字段或产物文件），补齐后才能判 ok",
            "severity": sev,
        })

    required_gaps = [g for g in missing_info if g.get("severity") == "required"]
    if units_total and units_translated == units_total and not required_gaps:
        status = "ok"
    elif units_translated > 0:
        status = "partial"
    else:
        status = "failed"

    locked_count = sum(1 for g in glossary if g.get("status") == "locked")
    glossary_ratio = verification.get("glossary_consistency", {}).get("ratio")
    direction = meta.get("direction", "unknown")
    summary = (
        f"双语对照翻译（{direction}）：{units_translated}/{units_total} 段完成，"
        f"术语表 {len(glossary)} 条（锁定 {locked_count} 条，一致率 {glossary_ratio}），"
        f"机械核验 fail {fail_count}、warn {warn_count}、缺译法依据 {len(basis_missing)} 段。"
        f"覆盖率 {coverage_rate}。"
    )

    # case_id + output_contract passthrough（contract 已提前回填，供门禁使用）
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    if not contract:
        result["output_contract"] = result.get("output_contract", {})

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
        "skipped_segments": verification.get("skipped_segments", []),
        "source_hash_missing": verification.get("source_hash_missing", []),
        "glossary_consistency": verification.get("glossary_consistency", {}),
    }
    result["missing_information"] = missing_info
    result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
    result["runtime"]["script_versions"] = _SCRIPT_VERSIONS
    result.setdefault("changes", []).append({
        "step": "finalize", "at": C._now(),
        "summary": "组装 translation.md / glossary.csv / result.json 并做状态判定。",
    })
    if verify_missing:
        result.setdefault("uncertainty", []).append(
            "未找到 verification.json，机械核验未执行；status 因此不判 ok（见 missing_information），正式交付前请运行 verify.py。")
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
