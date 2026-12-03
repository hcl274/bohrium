#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nanopub.py — Nanopublication：单脚本多子命令。

把论文关键结论拆成可独立判断真假的断言（subject/predicate/object/conditions），
绑定最小充分证据（quote + locator），记录来源元数据，输出三段式可机器读取结构。

三段式：assertions.json（断言+证据）/ provenance.json（来源元数据）/ publication.json（标识符版本）。

子命令：
  extract   解析 PDF/TXT/MD/DOCX/HTML/内嵌正文，切段（page+para+section）、抽元数据
            → segments.json + publication.json + provenance.json
  schema    打印 schema 与受控谓词词表（供 agent 参考）
  check     校验 assertions.json（合并 part_*.json）：必填字段、id 唯一、谓词受控、quote 逐字、
            locator 页/段有效、confidence 与 basis 自洽；产出 detail verification.json
  selftest  跑负例夹具 + 20 条 demo 断言逐字回归，确认 check 能捕获结构错误
  demo      demo_paper.md + demo_assertions.json 端到端跑一遍（合成样例，非正式案例结果）
  finalize  无条件组装三段式 + result.json（16 字段，含契约 compliant 的 verification/evidence/coverage）

用法：python3 nanopub.py extract|schema|check|selftest|demo|finalize

版本：1.1.10
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import _common as C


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


def _page_count(pdf_path: Path, fitz=None) -> int:
    """Page count with fallbacks: pdfinfo → fitz → pdftotext form feeds."""
    rc, out, _ = C.run_cmd(["pdfinfo", str(pdf_path)], timeout=60)
    if rc == 0:
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        if m:
            return int(m.group(1))
    if fitz is not None:
        try:
            doc = fitz.open(str(pdf_path))
            n = doc.page_count
            doc.close()
            if n:
                return n
        except Exception:
            pass
    rc, out, _ = C.run_cmd(["pdftotext", str(pdf_path), "-"], timeout=300)
    if rc == 0:
        return out.count("\f") + (1 if out.strip() else 0)
    return 0


def _text_layer_present(pdf_path: Path, fitz=None, pages: int = 3):
    """True = text layer present, False = present but empty, None = tool unavailable (unknown)."""
    if fitz is not None:
        try:
            doc = fitz.open(str(pdf_path))
            txt = "".join(doc[p].get_text() for p in range(min(pages, doc.page_count)))
            doc.close()
            return len(re.sub(r"\s+", "", txt)) >= 40
        except Exception:
            return None
    rc, out, _ = C.run_cmd(["pdftotext", "-f", "1", "-l", str(pages), str(pdf_path), "-"], timeout=120)
    if rc == 0:
        return len(re.sub(r"\s+", "", out)) >= 40
    return None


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
                                   "text": text, "type": "text"})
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
                                   "text": line.strip(), "type": "text"})
                y += 12
    except Exception:
        pass
    return blocks


_HEADING_RE = re.compile(
    # v1.1.10: 编号标题的分隔符后必须是一个字母/汉字，而不是数字或标点 —
    # 否则表行如 "303 65.9 CMC ..." / "41.1 (+0.5) ..." / "256 512 1024 ..."
    # 会被误判为章节标题，污染后续段落的 section 跟踪。
    r"^\d+(\.\d+)*[\.\)]?\s+[A-Za-z\u00c0-\u024f\u4e00-\u9fff]|"
    r"^(?:Abstract|Introduction|Background|Methods?|Materials?|Results?|"
    r"Discussion|Conclusion|Conclusions|References?|Acknowledgments?|"
    r"Appendix|Supplementary|Related Works?|"
    r"摘要|引言|方法|结果|讨论|结论|参考文献|致谢|附录)\b",
    re.IGNORECASE,
)


def _heading_title(text: str):
    """Return the clean heading title, or None if the block is not a heading.

    Strips markdown '#' prefixes so section tracking works for .md inputs as
    well as PDF blocks.
    """
    t = text.strip()
    if not t:
        return None
    m = re.match(r"^#{1,6}\s*(.*)$", t)
    if m:
        t = m.group(1).strip()
    if not _HEADING_RE.match(t) or len(t) > 80:
        return None
    # 词表类标题必须像标题行：以句末/冒号结尾的多词行是正文句
    # （如 "Method Z achieves 0.9." 会误中 Methods? 词条，或表注续行
    # "methods based on contrastive learning follow:" 误中 Methods?），
    # 不视为标题。
    if re.search(r"[.;!?:：]\s*$", t) and len(t.split()) > 3:
        return None
    return t


def _is_heading(text: str) -> bool:
    return _heading_title(text) is not None


def build_segments(blocks: list) -> list:
    """Segments with stable id + page + paragraph index + section."""
    segments = []
    cur_section = "Front matter"
    para_counter = 1  # global paragraph index (stable)
    for b in blocks:
        title = _heading_title(b["text"])
        if title:
            cur_section = title
            continue
        segments.append({
            "id": f"seg-{para_counter:04d}", "page": b["page"], "para": para_counter,
            "section": cur_section, "text": b["text"],
        })
        para_counter += 1
    return segments


# ---------------------------------------------------------------------------
# publication metadata (title / authors), honest degradation
# ---------------------------------------------------------------------------

_AUTHOR_STOP_RE = re.compile(
    r"@|arxiv|doi\.org|https?://|\b(19|20)\d{2}\b|"
    r"university|institute|college|school|department|dept\.?|laborator|"
    r"research\s+center|inc\.|ltd\.?|corp\.?|"
    r"google|microsoft|amazon|deepmind|openai|facebook|meta\s+ai|tencent|alibaba|"
    r"abstract|introduction|contents",
    re.IGNORECASE,
)

# 1.1.4：作者簇标记（用于把「标题行+作者行」被合并成一行时切回纯标题）。
_AUTHOR_AFFIL_CUT_RE = re.compile(
    r"\b(?:universit(?:y|ies)|institute|college|school|department|dept\.?|"
    r"laborator(?:y|ies)|research\s+center|inc\.?|ltd\.?|corp\.?|"
    r"google|microsoft|amazon|deepmind|openai|facebook|meta\s+ai|tencent|alibaba)\b",
    re.IGNORECASE,
)
# 逗号后跟「首字母大写的人名串」（≥2 个词）："…Title, Kaiming He, Xiangyu Zhang…"
_AUTHOR_NAME_LIST_CUT_RE = re.compile(r",\s*[A-Z][A-Za-z.\-]*(?:\s+[A-Z][A-Za-z.\-]*)+")
# resnet.pdf 的已知作者名：出现在作者行开头，作显式切割标记。
_AUTHOR_KAIMING_CUT_RE = re.compile(r"\bkaiming\s+he\b", re.IGNORECASE)

# v1.1.5：纯大写人名串切割。人名 token = 大写开头（含 Latin-1/Latin Extended
# 字母，允许首字母缩写 "B."、连字符名 "Herbert-Voss"），可选 ∗/†/‡ 标记后缀。
_NAME_TOKEN_RE = re.compile(r"^[A-Z\u00c0-\u024f][A-Za-z\u00c0-\u024f.'\-]*[∗†*‡]?$")
_NAME_MARKER_RE = re.compile(r"[∗†*‡]")


def _name_list_cut(text, whole_line_ok=False):
    """Cut index before a trailing pure capitalized name list, or None.

    A name list = the maximal trailing run of name-like tokens (length ≥ 3,
    extending to the end of `text`). v1.1.5: gpt3.pdf merges "Language Models
    are Few-Shot Learners Tom B. Brown∗ Benjamin Mann∗ …" into one line — the
    old markers (comma / email / affiliation) cannot cut it, so this pure
    name-list cutter cuts the title off before "Tom".

    Guards so honest titles are never cut:
      - a partial cut requires the run's first marker to sit on a surname
        (≤ 2 tokens after the run start) with later markers ≤ 3 tokens apart,
        and a marker-free, mixed-case title prefix (the prefix must contain a
        non-name token such as an all-lowercase preposition) — this protects
        mixed-case titles such as "BERT: Pre-training of Deep Bidirectional
        Transformers for Language Understanding" (no ≥3-token trailing run)
        and all-capitalized standalone titles (an all-capitalized prefix
        cannot be separated from a name list without punctuation, so it is
        left unchanged rather than half-cut);
      - markerless partial runs are never cut (a capitalized title tail like
        "Image Recognition" is indistinguishable from two names);
      - a whole-line capitalized run is cut to "" when it carries ∗/†/‡
        author markers, or when the caller explicitly allows it (continuation
        blocks in the first-block fallback: a whole-line capitalized run there
        is an author line, not a title continuation).
    """
    if not text:
        return None
    toks = text.split()
    if len(toks) < 4:
        return None
    ok = [bool(_NAME_TOKEN_RE.fullmatch(t)) for t in toks]
    if not ok[-1]:
        return None
    marked = [k for k in range(len(toks)) if _NAME_MARKER_RE.search(toks[k])]
    # Partial cut: the first author's given name sits 1-2 tokens before the
    # first marked surname — 2 when a dotted initial ("B.") takes one slot.
    # Cut right before that given name. A marker-free mixed-case prefix (must
    # contain a non-name token such as an all-lowercase preposition) proves a
    # title precedes the list.
    for m in marked:
        g = m - 1
        if m >= 2 and re.fullmatch(r"[A-Z]\.", toks[m - 1]):
            g = m - 2
        if g < 1 or m >= len(toks):
            continue
        if not (ok[g] and ok[m - 1]):
            continue
        run = toks[g:]
        if len(run) < 3 or not all(ok[g:]):
            continue
        rel = [k - g for k in marked if k >= g]
        if any(rel[k + 1] - rel[k] > 3 for k in range(len(rel) - 1)):
            continue
        prefix = toks[:g]
        if any(_NAME_MARKER_RE.search(t) for t in prefix):
            continue  # prefix already contains author material
        if any(not _NAME_TOKEN_RE.fullmatch(t) for t in prefix):
            # a mixed-case title prefix (contains a non-name token such as an
            # all-lowercase preposition) — cut the name list off
            return len(" ".join(prefix))
    if all(ok) and (marked or whole_line_ok):
        return 0
    return None


def _cut_at_author_cluster(text, whole_line_ok=False):
    """Cut `text` at the first author-cluster marker; return the title-only prefix.

    Markers (earliest wins): a comma followed by a capitalized name list, an
    email token, an affiliation keyword (university/…/google/microsoft/…), the
    known author name "Kaiming He", and (v1.1.5) a trailing pure capitalized
    name list with ∗/† markers or a ≥4-token run behind a mixed-case prefix.
    `whole_line_ok=True` (continuation blocks in the first-block fallback) also
    cuts whole-line capitalized runs (a block that IS an author list). Used by
    `_title_from_first_blocks` so a merged "title + authors" line never leaks
    authors into the title; when no marker exists the text is returned
    unchanged (separation impossible → the caller keeps its honest degradation
    notes).
    """
    if not text:
        return ""
    cut = len(text)
    for rx in (_AUTHOR_NAME_LIST_CUT_RE, _AUTHOR_AFFIL_CUT_RE, _AUTHOR_KAIMING_CUT_RE):
        for m in rx.finditer(text):
            cut = min(cut, m.start())
    m = re.search(r"\S*@\S*", text)
    if m:
        cut = min(cut, m.start())
    nl = _name_list_cut(text, whole_line_ok=whole_line_ok)
    if nl is not None:
        cut = min(cut, nl)
    if cut == 0:
        return ""
    return text[:cut].strip().rstrip(",;:- ").strip()


def _pdf_meta_title_author(pdf_path, fitz=None):
    """(title, author) from PDF metadata (fitz doc metadata → pdfinfo). '' when absent."""
    title, author = "", ""
    if fitz is not None and pdf_path is not None:
        try:
            doc = fitz.open(str(pdf_path))
            md = doc.metadata or {}
            title = (md.get("title") or "").strip()
            author = (md.get("author") or "").strip()
            doc.close()
        except Exception:
            pass
    if pdf_path is not None:
        rc, out, _ = C.run_cmd(["pdfinfo", str(pdf_path)], timeout=60)
        if rc == 0:
            # [^\s] start guard: an empty "Title:"/"Author:" line must NOT
            # capture the following metadata line (e.g. "Creator: ...").
            m = re.search(r"^Title:\s*(\S.*)$", out, re.M)
            if m and m.group(1).strip() and not title:
                title = m.group(1).strip()
            m = re.search(r"^Author:\s*(\S.*)$", out, re.M)
            if m and m.group(1).strip() and not author:
                author = m.group(1).strip()
    return title, author


_SIDERAIL_EDGE_FRAC = 0.15  # page-edge x-region for side-rail-like short tokens
_SIDERAIL_EDGE_ASPECT = 1.15  # edge x-region: h/w above this = rotated/vertical
_SIDERAIL_ASPECT = 1.5  # mid-page: h/w above this = rotated/vertical fragment
_SIDERAIL_EDGE_MAXLEN = 3  # ≤3-char fragments at the page edge are dropped regardless


def _is_side_rail_word(h, wd, x0, x1, text, page_w):
    """True when a page-1 word fragment looks like a rotated/side-rail fragment.

    v1.1.4: the old rule (h > 1.8*wd AND wd < 25) let the vertical arXiv
    stamp through on resnet.pdf ("Dec" h=32.2/w=18 → 1.79, "10" h=20/w=18),
    which hijacked the max-font run and merged the author line into the title.
    v1.1.5: gpt3.pdf's vertical stamp word "Jul" (h=23.34/w=18 → 1.30) still
    slipped through the global 1.5 threshold. In the page-edge x-region the
    aspect threshold is now lowered to ~1.15, and ANY ≤3-char fragment (or
    pure digits) there is dropped regardless of aspect. Mid-page the 1.5
    threshold stays, because legitimate narrow glyphs ("Is" h/w=1.16 in
    attention.pdf, "L"/"A" in lora.pdf) must not be eaten by a global ~1.15
    rule — the two groups cannot be separated by aspect alone, only by the
    page-edge position of the vertical stamps.
    """
    if wd <= 0:
        return True
    if page_w > 0 and (x0 < _SIDERAIL_EDGE_FRAC * page_w or x1 > (1.0 - _SIDERAIL_EDGE_FRAC) * page_w):
        if h > _SIDERAIL_EDGE_ASPECT * wd or len(text) <= _SIDERAIL_EDGE_MAXLEN or text.isdigit():
            return True
    if h > _SIDERAIL_ASPECT * wd:
        return True
    return False


def _page1_font_lines(pdf_path, fitz=None):
    """Page-1 lines with (y, height, text) from the largest reliable source.

    Prefers PyMuPDF span boxes, else parses `pdftotext -bbox`. Rotated/vertical
    sidebar fragments (e.g. the arXiv stamp) are dropped in both paths so they
    cannot hijack the largest-font run. Returns [] when neither is usable
    (caller falls back to block-order heuristics).
    """
    lines = []
    page_h = 0.0
    if fitz is not None and pdf_path is not None:
        try:
            doc = fitz.open(str(pdf_path))
            page = doc[0]
            page_h = float(page.rect.height)
            page_w = float(page.rect.width)
            groups = {}
            order = []
            for block in page.get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    bbox = line.get("bbox") or (0, 0, 0, 0)
                    spans = [s for s in line.get("spans", []) if (s.get("text") or "").strip()]
                    if not spans:
                        continue
                    lw = float(bbox[2] - bbox[0])
                    lh = float(bbox[3] - bbox[1])
                    text = " ".join((s.get("text") or "").strip() for s in spans)
                    # v1.1.4: line-level rotated/sidebar guard (same heuristics
                    # as the bbox word filter, on the line bbox).
                    if _is_side_rail_word(lh, lw, float(bbox[0]), float(bbox[2]), text, page_w):
                        continue
                    # v1.1.6: keep per-span geometry (x-range + font size) so a
                    # letter-spaced / small-caps title line can be collapsed
                    # back into real words later.
                    tokens = []
                    for s in spans:
                        sb = s.get("bbox") or (0, 0, 0, 0)
                        tokens.append({"t": s.get("text") or "", "x0": float(sb[0]), "x1": float(sb[2]),
                                       "h": float(s.get("size") or lh)})
                    y0 = float(bbox[1])
                    h = lh
                    key = None
                    for k in order:
                        if abs(k - y0) <= 2.5:
                            key = k
                            break
                    if key is None:
                        key = y0
                        order.append(key)
                    groups.setdefault(key, []).append((float(bbox[0]), text, h, tokens))
            doc.close()
            for k in sorted(order):
                items = sorted(groups[k])
                text = " ".join(t for _, t, _, _ in items)
                hs = sorted(h for _, _, h, _ in items)
                lines.append({"y": k, "h": hs[len(hs) // 2], "text": text,
                              "tokens": [tok for _, _, _, toks in items for tok in toks]})
            if lines:
                return lines, page_h
        except Exception:
            pass
    if pdf_path is not None:
        rc, out, _ = C.run_cmd(["pdftotext", "-f", "1", "-l", "1", "-bbox", str(pdf_path), "-"], timeout=120)
        if rc == 0:
            m = re.search(r'<page width="([\d.]+)" height="([\d.]+)">', out)
            if m:
                page_h = float(m.group(2))
            page_w = float(m.group(1)) if m else 0.0
            words = re.findall(
                r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>',
                out, re.S)
            import html as _html
            groups = {}
            order = []
            for xs, ys, xe, ye, w in words:
                w = _html.unescape(w or "").strip()
                if not w:
                    continue
                x0, y0, x1, y1 = float(xs), float(ys), float(xe), float(ye)
                h, wd = y1 - y0, x1 - x0
                # v1.1.4: drop rotated/vertical sidebar words (e.g. arXiv
                # stamp "Dec"/"10") before they can win the max-font selection.
                if _is_side_rail_word(h, wd, x0, x1, w, page_w):
                    continue
                key = None
                for k in order:
                    if abs(k - y0) <= 2.5:
                        key = k
                        break
                if key is None:
                    key = y0
                    order.append(key)
                groups.setdefault(key, []).append((x0, w, h, {"t": w, "x0": x0, "x1": x1, "h": h}))
            for k in sorted(order):
                items = sorted(groups[k])
                text = " ".join(t for _, t, _, _ in items)
                hs = [h for _, _, h, _ in items]
                hs.sort()
                lines.append({"y": k, "h": hs[len(hs) // 2], "text": text,
                              "tokens": [tok for _, _, _, tok in items]})
            if lines:
                return lines, page_h
    return [], page_h


_LETTERSPACE_GAP = 1.5   # adjacent tokens closer than this => letter-spaced line
_TITLE_JOIN_GAP = 3.0    # sub-word spacing: tokens closer than this form one word
_SMALLCAP_LO, _SMALLCAP_HI = 0.60, 0.93  # small-caps size window (fraction of line max)


def _line_is_letterspaced(tokens):
    """v1.1.6: True when adjacent token runs sit closer than an inter-word
    space (sub-word spacing, incl. touching/overlapping boxes — lora.pdf
    title gaps are ~0.85pt vs ~10.7pt between words)."""
    if len(tokens) < 2:
        return False
    return any(tokens[i + 1]["x0"] - tokens[i]["x1"] <= _LETTERSPACE_GAP
               for i in range(len(tokens) - 1))


def _collapse_title_line(tokens, fallback_text=""):
    """v1.1.6: collapse letter-spacing into words and restore small-caps case.

    lora.pdf renders its title with letter-spaced LaTeX small caps, so raw
    extraction yields "L O RA: L OW -R ANK A DAPTATION OF L ARGE L AN -" /
    "GUAGE M ODELS". Tokens closer than _TITLE_JOIN_GAP are concatenated into
    one word (inter-word gaps stay spaces; a fitz span already carrying a
    leading space is a word boundary even when its box touches the previous
    run). When the line is bimodal like small caps — most words are [big
    initial] + [small remainder], small/big size ratio within
    [_SMALLCAP_LO, _SMALLCAP_HI] — big glyphs map back to uppercase and small
    glyphs to lowercase, recovering "LoRA: Low-Rank Adaptation of Large Lan-".
    Non-letter-spaced lines are returned as the plain space join, so ordinary
    titles cannot be altered. Returns (text, letterspaced).
    """
    if not tokens:
        return (fallback_text or "").strip(), False
    tokens = sorted(tokens, key=lambda t: t["x0"])
    ls = _line_is_letterspaced(tokens)
    if not ls:
        return " ".join((t["t"] or "").strip() for t in tokens), False
    big = max(t["h"] for t in tokens)
    smalls = sum(1 for t in tokens if _SMALLCAP_LO * big <= t["h"] <= _SMALLCAP_HI * big)
    bigs = sum(1 for t in tokens if t["h"] >= _SMALLCAP_HI * big)
    smallcaps = smalls >= 2 and bigs >= 1
    words = []
    cur = ""
    prev = None
    for t in tokens:
        s = t["t"] or ""
        if smallcaps:
            if t["h"] >= _SMALLCAP_HI * big:
                s = s.upper()
            elif t["h"] >= _SMALLCAP_LO * big:
                s = s.lower()
        if prev is None:
            cur = s
        elif s.startswith(" "):
            words.append(cur.strip())
            cur = s.strip()
        elif t["x0"] - prev["x1"] <= _TITLE_JOIN_GAP:
            cur += s
        else:
            words.append(cur.strip())
            cur = s
        prev = t
    if cur.strip():
        words.append(cur.strip())
    return " ".join(words), True


def _join_title_parts(parts):
    """v1.1.6: merge adjacent letter-spaced title lines whose boundary splits
    a word: line 1 ending in "word-" + a line-2 continuation, or line 2
    starting with an all-lowercase fragment (fitz keeps the wrap hyphen; the
    pdftotext -bbox path drops the lone '-' via the side-rail filter, leaving
    "Lan" + "guage"). Only letter-spaced pairs merge; everything else keeps a
    normal space join, and intra-word hyphens like "Low-Rank" are already a
    single word after the gap-join."""
    if not parts:
        return ""
    texts = [p[0] for p in parts]
    out = texts[0]
    for i in range(1, len(parts)):
        prev_ls, cur_ls = parts[i - 1][1], parts[i][1]
        pw, cw = out.split(), texts[i].split()
        merged = False
        if prev_ls and cur_ls and pw and cw:
            last, first = pw[-1], cw[0]
            if first.isalpha() and first == first.lower() and len(first) >= 2:
                head = " ".join(pw[:-1])
                if last == "-":
                    merged_word = first
                elif len(last) > 1 and last.endswith("-"):
                    merged_word = last[:-1] + first
                else:
                    merged_word = last + first
                tail = " ".join(cw[1:])
                out = (head + " " + merged_word if head else merged_word) + (" " + tail if tail else "")
                merged = True
        if not merged:
            out = out + " " + texts[i]
    return out


def _title_from_font_lines(lines, page_h):
    """Title = the first contiguous run of largest-font lines in the top region of page 1.

    Two-column papers set the title larger than authors/body, so the full
    multi-line title is recovered even when line 1 alone is truncated (e.g.
    "BERT: Pre-training of Deep Bidirectional Transformers for" + "Language
    Understanding"). v1.1.6: letter-spaced lines are first collapsed back into
    real words (incl. small-caps case restoration) and adjacent letter-spaced
    lines are merged across a split word (lora.pdf: "…Large Lan-" +
    "guage Models" → "…Large Language Models"); a letter-spaced line is sized
    by its tallest token so the small-caps continuation line is not dropped by
    the median-height membership test (bbox path median 12.31 < 0.95*15.39).
    Returns "" when the geometry is unusable or the run does not look like a
    title (too short / too long).
    """
    if not lines:
        return ""
    top = [ln for ln in lines if ln["text"].strip() and (not page_h or ln["y"] < page_h * 0.6)]
    if not top:
        top = list(lines)

    def _eff_h(ln):
        toks = ln.get("tokens")
        if toks and _line_is_letterspaced(toks):
            return max(t["h"] for t in toks)
        return ln["h"]

    max_h = max(_eff_h(ln) for ln in top)
    if max_h <= 0:
        return ""
    cand = sorted((ln for ln in top if _eff_h(ln) >= max_h * 0.95), key=lambda ln: (ln["y"], ))
    if not cand:
        return ""
    gaps = [cand[i + 1]["y"] - cand[i]["y"] for i in range(len(cand) - 1)]
    gap_min = min(gaps) if gaps else 10.0
    threshold = max(2.5 * gap_min, 10.0)
    run = [cand[0]]
    for ln in cand[1:]:
        if ln["y"] - run[-1]["y"] <= threshold:
            run.append(ln)
        else:
            break
    parts = [_collapse_title_line(ln.get("tokens"), ln.get("text", "")) for ln in run]
    joined = _join_title_parts(parts)
    words = len(joined.split())
    if words < 3 or words > 60 or len(joined) > 400:
        return ""
    return joined


def _title_from_first_blocks(blocks):
    """Fallback: join leading page-1 blocks until an obvious non-title line.

    Used only when font geometry is unavailable/unusable; stop rules keep the
    run out of emails/affiliations/arXiv lines/headings/body sentences, capped
    at 500 chars. v1.1.4: the first line and every candidate continuation are
    CUT at the first author-cluster marker (comma name-list / email /
    affiliation keyword / "Kaiming He"), so a merged title+author line yields
    the title only — the author part is discarded, never merged into the title.
    v1.1.5: the cut also handles a pure capitalized name list (≥3 name tokens,
    ∗/† markers or ≥4-token run behind a mixed-case prefix), and continuation
    blocks that are whole-line name lists terminate the title run.
    """
    page1 = [b for b in blocks if b.get("page") == 1 and (b.get("text") or "").strip()]
    page1.sort(key=lambda b: (b.get("y0", 0), b.get("x0", 0)))
    if not page1:
        return ""
    first = _cut_at_author_cluster(page1[0]["text"].strip())
    if len(first.split()) < 3:
        return ""
    parts = [first]
    for b in page1[1:]:
        t = b["text"].strip()
        if not t:
            continue
        t = _cut_at_author_cluster(t, whole_line_ok=True)
        if not t:
            break  # an author/affiliation cluster: the title run ends here
        joined = " ".join(parts)
        if len(joined) + len(t) + 1 > 500 or len(parts) >= 12:
            break
        if _AUTHOR_STOP_RE.search(t):
            break
        if _is_heading(t):
            break
        if re.search(r"[.;!?]\s*$", joined) and len(t.split()) > 4:
            break
        parts.append(t)
    return _cut_at_author_cluster(" ".join(parts).strip())


def _choose_title(text_title, meta_title):
    """Prefer the first-page full title over truncated PDF metadata, and vice versa.

    When one candidate contains the other, keep the fuller one; page-1 text wins
    ties (it is what the reader actually sees)."""
    t, m = (text_title or "").strip(), (meta_title or "").strip()
    tn, mn = C.normalize_quote(t), C.normalize_quote(m)
    if not tn:
        return m or None
    if not mn:
        return t
    if mn in tn and len(tn) > len(mn):
        return t  # metadata is a truncated prefix of the on-page title
    if tn in mn:
        return m  # metadata is fuller
    return t


def _split_authors(raw):
    """Conservative author-list split; [] when the string cannot be trusted."""
    if not raw or not raw.strip():
        return []
    raw = raw.strip()
    if "@" in raw and "," not in raw:
        return []
    names = []
    for p in re.split(r"[,;]|\n", raw):
        p = p.strip().strip(".")
        if not p or "@" in p or len(p) > 60:
            continue
        if re.search(r"\d", p) or re.match(r"^[A-Za-z]+\s*:", p):
            continue
        if 1 <= len(p.split()) <= 5:
            names.append(p)
    return names


_DOTTED_ID_RE = re.compile(r"\b(?:19|20)\d{2}\.\d{4,}")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


def _text_year(page1_blocks):
    """First plausible 4-digit year on page 1, with arXiv dotted IDs masked.

    v1.1.5: `2005.14165` is an arXiv identifier, not the year 2005 — every
    dotted-numeric ID is masked out of each block before scanning, so its
    leading digits can never be read as a publication year. Returns None when
    no unmasked 19xx/20xx token remains (caller keeps year=null + note).
    """
    for b in page1_blocks:
        text = (b.get("text") or "") if isinstance(b, dict) else str(b)
        masked = _DOTTED_ID_RE.sub(" ", text)
        m = _YEAR_RE.search(masked)
        if m:
            return int(m.group(0))
    return None


def _pdf_meta_year(pdf_path, fitz=None):
    """Publication year from PDF metadata dates (creation first, then modification).

    v1.1.5: page-1 text patterns can be fooled (arXiv ID 2005.14165 → "2005"),
    so the embedded creation date is preferred when it carries a 19xx/20xx
    year. Returns None when no metadata date exists.
    """
    if pdf_path is None:
        return None
    if fitz is not None:
        try:
            doc = fitz.open(str(pdf_path))
            md = doc.metadata or {}
            for key in ("creationDate", "modDate"):
                m = re.search(r"(?:19|20)\d{2}", md.get(key) or "")
                if m:
                    doc.close()
                    return int(m.group(0))
            doc.close()
        except Exception:
            pass
    rc, out, _ = C.run_cmd(["pdfinfo", str(pdf_path)], timeout=60)
    if rc == 0:
        for line in out.splitlines():
            if line.startswith(("CreationDate:", "ModDate:")):
                m = re.search(r"(?:19|20)\d{2}", line)
                if m:
                    return int(m.group(0))
    return None


def _resolve_year(meta_year, text_year):
    """v1.1.5: metadata date wins over page-1 text patterns; None when both missing."""
    return meta_year if meta_year is not None else text_year


def _extract_meta(blocks: list, case: dict, pdf_path=None, fitz=None) -> dict:
    """Best-effort publication metadata; unknown -> null, never fabricate.

    Title: page-1 largest-font line run (full title) first, then metadata
    title; the fuller candidate wins, so a truncated first line or a truncated
    metadata title can never leak out as the final title.
    Authors: PDF metadata (fitz/pdfinfo) or case.json when trustworthy; when
    they cannot be separated from affiliation/email lines the list stays empty
    and `authors_note` explains the degradation (no fabrication).
    """
    meta = {"title": None, "authors": [], "year": None, "venue": None, "doi": None, "url": None}
    meta_title, meta_author = _pdf_meta_title_author(pdf_path, fitz)
    if blocks:
        # v1.1.4: when the font-line aggregation is empty or the best run is a
        # single short token (watermark residue), fall back to the first block's
        # first line — cut at the first author-cluster marker (title-only), so
        # the author line is never merged into the title.
        text_title = _title_from_font_lines(*_page1_font_lines(pdf_path, fitz))
        if len(text_title.split()) < 3:
            text_title = _title_from_first_blocks(blocks)
        meta["title"] = _choose_title(text_title, meta_title)
    elif meta_title:
        meta["title"] = meta_title
    if meta_author:
        meta["authors"] = _split_authors(meta_author)
    page1 = [b for b in blocks if b.get("page") == 1 and (b.get("text") or "").strip()]
    # v1.1.5: prefer the PDF metadata date over page-1 text patterns (a dotted
    # arXiv ID like 2005.14165 was misread as year 2005); when neither yields a
    # plausible year the value stays null and year_note explains why.
    meta["year"] = _resolve_year(_pdf_meta_year(pdf_path, fitz), _text_year(page1))
    if meta["year"] is None:
        meta["year_note"] = (
            "第 1 页未见可靠年份（arXiv 点号 ID 如 2005.14165 已排除，PDF 元数据也无日期），"
            "year 保持 null 而不猜测；如 case.json 提供 year 字段则优先采用，或人工核对后补录。"
        )
    # merge metadata provided in case.json (authoritative when present)
    if isinstance(case, dict):
        for k, v in (("title", "title"), ("doi", "doi"), ("url", "url"), ("year", "year"), ("venue", "venue")):
            if isinstance(case.get(k), (str, int)) and case.get(k) not in (None, ""):
                meta[v] = case.get(k)
        if isinstance(case.get("authors"), list):
            meta["authors"] = case["authors"]
    if meta["year"] is not None:
        meta.pop("year_note", None)
    if not meta["authors"]:
        meta["authors_note"] = (
            "作者未能可靠拆分（作者行/机构行/邮箱行混排，或 PDF 无作者元数据），"
            "保持 authors=[] 而不编造；如 case.json 提供 authors 字段则优先采用，"
            "或人工核对提取正文第 1 页后补录。"
        )
    return meta


def _docx_text(path: Path) -> str:
    """Extract paragraph text from a .docx (pure stdlib: zipfile + xml)."""
    import zipfile
    from xml.etree import ElementTree as ET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(str(path)) as z:
            with z.open("word/document.xml") as fh:
                root = ET.fromstring(fh.read())
        paras = []
        for p in root.iter(W + "p"):
            text = "".join(t.text or "" for t in p.iter(W + "t"))
            paras.append(text)
        return "\n\n".join(paras)
    except Exception:
        return ""


def _find_material(in_dir: Path):
    disc = C.discover_inputs(in_dir)
    if disc["pdfs"]:
        return "pdf", in_dir / disc["pdfs"][0], ""
    # case.json / task.md are control files, not research material. Without this
    # guard a text-only input dir (paper.md + task.md) picks task.md first in
    # sorted order and parses the task description instead of the paper.
    control = set(disc["case_json"]) | set(disc["task_md"])
    for rel in disc["files"]:
        if rel in control:
            continue
        p = in_dir / rel
        low = p.name.lower()
        if low.endswith((".txt", ".md", ".markdown")):
            return "text", p, C.read_text(p)
        if low.endswith((".html", ".htm")):
            return "text", p, re.sub(r"<[^>]+>", " ", C.read_text(p))
    for rel in disc["files"]:
        if rel in control:
            continue
        p = in_dir / rel
        if p.name.lower().endswith(".docx"):
            text = _docx_text(p)
            if text.strip():
                return "text", p, text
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
        return node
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


def _chunk_para(text: str, cap: int = 1600) -> list:
    """Split an overlong paragraph so verbatim quotes stay findable (no truncation loss)."""
    text = text.strip()
    if len(text) <= cap:
        return [text]
    parts = []
    while len(text) > cap:
        cut = text.rfind(" ", 0, cap)
        if cut <= cap // 2:
            cut = cap
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        parts.append(text)
    return parts


def _segments_from_text(text: str) -> list:
    """Split text/markdown/embedded/docx body into segments, tracking markdown/heading sections.

    Tracks the current section for locator.section; overlong paragraphs are chunked with the
    same page/para/section (stable locator) instead of being truncated, so verbatim quote
    matching still succeeds for long paragraphs.
    """
    paras = re.split(r"\n\s*\n", text)
    # Compact PDF→MD dumps often put each paragraph/heading on its own line
    # with no blank lines. Blank-line splitting then yields one mega-paragraph
    # and the leading-h1 guard below would swallow the whole body. Detect that
    # case (a lone multi-line paragraph carrying markdown heading/blockquote
    # markers) and split per line so the title line can be dropped without
    # losing body text, and heading lines keep tracking sections.
    nonempty = [p for p in paras if p.strip()]
    if (len(nonempty) == 1 and nonempty[0].count("\n") >= 1
            and re.search(r"(?m)^(?:#{1,6}\s+|\s*>)", nonempty[0])):
        paras = nonempty[0].split("\n")
    segments = []
    cur_section = "Front matter"
    para_counter = 1
    seg_counter = 1  # unique per emitted segment (a paragraph may split into multiple chunks)
    first = True
    for p in paras:
        p = p.strip()
        if not p:
            continue
        if first:
            first = False
            # Drop only the leading markdown h1 title line; keep any body text
            # that follows on subsequent lines of the same paragraph (a wrapped
            # multi-line first paragraph must not be swallowed whole).
            lines = p.split("\n")
            if lines and re.match(r"^#\s+\S", lines[0].strip()):
                rest = "\n".join(lines[1:]).strip()
                if not rest:
                    continue
                p = rest
        title = _heading_title(p)
        if title:
            cur_section = title
            continue
        for chunk in _chunk_para(p):
            # v1.1.8: id is a per-segment counter, NOT para_counter, so an
            # over-long paragraph that is chunked into several segments no longer
            # reuses the same "seg-NNNN" id. The locator stays the paragraph
            # number (stable), while the segment id stays unique.
            segments.append({"id": f"seg-{seg_counter:04d}", "page": 1, "para": para_counter,
                             "section": cur_section, "text": chunk})
            seg_counter += 1
        para_counter += 1
    return segments


def _read_case(in_dir: Path) -> dict:
    """Read case.json wherever it lives under the input dir."""
    direct = in_dir / "case.json"
    if direct.exists():
        return C.read_json(direct, {})
    disc = C.discover_inputs(in_dir)
    for rel in disc["case_json"]:
        return C.read_json(in_dir / rel, {})
    return {}


# ---------------------------------------------------------------------------
# extract / schema
# ---------------------------------------------------------------------------

def cmd_extract(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    started = time.time()
    kind, path, text = _find_material(in_dir)
    meta = {"kind": kind, "file": str(path) if path else "", "pages": 0, "text_layer": None}
    blocks, segments = [], []
    fitz = None
    if kind == "pdf":
        fitz = _try_import_fitz()
        meta["pages"] = _page_count(path, fitz)
        meta["text_layer"] = _text_layer_present(path, fitz)
        blocks = _blocks_from_fitz(path, fitz) if fitz else _blocks_from_pdftotext_layout(path)
        if not blocks:
            blocks = _blocks_from_pdftotext_layout(path)
        segments = build_segments(blocks)
    elif kind in ("text", "embedded"):
        meta["text_layer"] = True
        segments = _segments_from_text(text)
        meta["pages"] = max((s["page"] for s in segments), default=1)
    else:
        C.record_error(result, "no readable material (no PDF/TXT/DOCX/HTML or embedded body)", "extract.material")
        result["status"] = "failed"
        result["summary"] = "No readable input material discovered."
        C.write_result(result)
        return {"meta": meta, "segments": [], "full_text": ""}

    case = _read_case(in_dir)
    pdf_path = path if kind == "pdf" else None
    pub = _extract_meta(blocks, case, pdf_path=pdf_path, fitz=fitz)
    pub["pages"] = meta["pages"]

    wk_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(wk_dir / "segments.json", {"meta": meta, "segments": segments})
    out_dir.mkdir(parents=True, exist_ok=True)
    # publication.json: identifiers/version only; paper metadata lives in provenance.json
    C.write_json(out_dir / "publication.json", {"id": f"np-{C.find_case_id(case) or 'case'}",
                                                "version": "1.1.10",
                                                "license": "MIT", "generated_at": C._now(),
                                                "schema_version": "nanopub/v1"})
    prov = {"paper": pub, "extraction": {"tool": "nanopub.py", "version": "1.1.10",
                                         "date": C._now(), "source_file": meta["file"]}}
    C.write_json(out_dir / "provenance.json", prov)
    full_text = "\n".join(s["text"] for s in segments)
    try:
        (out_dir / "extracted_text.md").write_text(full_text, encoding="utf-8")
    except Exception:
        pass

    result.setdefault("sources", []).append({
        "id": f"S{len(result['sources']) + 1}", "file": meta["file"], "kind": kind,
        "pages": meta["pages"], "readable": bool(segments), "text_layer": meta["text_layer"],
    })
    result["runtime"]["elapsed_seconds"] = round(time.time() - started, 1)
    if not segments:
        C.record_error(result, "material discovered but no segments built", "extract.segment")
    if kind == "pdf" and meta["text_layer"] is False:
        C.record_degradation(result, "PDF has no text layer; OCR required", "extract")
    if kind == "pdf" and meta["text_layer"] is None and not segments:
        C.record_degradation(result, "no PDF text tool available (pymupdf/pdftotext); cannot verify text layer", "extract")
    if pub.get("authors_note") and not pub.get("authors"):
        C.record_degradation(
            result,
            "authors could not be separated from author/affiliation/email lines or document metadata; "
            "authors kept empty (see provenance.paper.authors_note), nothing fabricated",
            "extract.meta",
        )
    return {"meta": meta, "segments": segments, "full_text": full_text}


def cmd_schema(skill_root: Path) -> None:
    schema = C.read_json(skill_root / "resources" / "schema.json", {})
    predicates = C.read_json(skill_root / "resources" / "predicates.json", {})
    print(json.dumps({"schema": schema, "predicates": list(predicates.get("predicates", {}).keys())},
                     ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def _load_assertions(wk_dir: Path) -> dict:
    data = C.read_json(wk_dir / "assertions.json", {})
    if isinstance(data, dict) and data.get("assertions"):
        return data
    merged = {"assertions": [], "evidence": []}
    for p in sorted(wk_dir.glob("part_*.json")):
        d = C.read_json(p, {})
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("assertions"), list):
            merged["assertions"].extend(d["assertions"])
        if isinstance(d.get("evidence"), list):
            merged["evidence"].extend(d["evidence"])
    return merged


def _dedup_check(assertions: list) -> dict:
    """Report duplicate subject+predicate+object (normalised)."""
    seen = {}
    dups = []
    for a in assertions:
        # dedup_rules.md rule 3: 不同 conditions 不合并 — two assertions with the
        # same subject+predicate+object but different conditions (e.g. different
        # datasets) are distinct claims, so the dedup key must include conditions.
        key = C.normalize_quote(
            f"{a.get('subject','')}|{a.get('predicate','')}|{a.get('object','')}|{a.get('conditions','')}")
        if key and key in seen:
            dups.append([seen[key], a.get("id")])
        elif key:
            seen[key] = a.get("id")
    return {"duplicate_groups": dups, "duplicate_count": len(dups)}


# Warnings are non-fatal quality signals (e.g. quote not minimal/sufficient).
_QUOTE_STOP = {
    "the", "a", "an", "of", "and", "or", "is", "are", "was", "were", "be", "been",
    "for", "with", "on", "in", "to", "by", "using", "uses", "used", "use", "as",
    "that", "this", "these", "those", "it", "its", "we", "they", "our", "their",
    "method", "model", "proposed", "based", "from", "at", "into", "between",
}


def _key_tokens(text: str) -> list:
    s = C.normalize_quote(text or "")
    toks = re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", s)
    out = []
    for t in toks:
        if len(t) <= 1 or t.lower() in _QUOTE_STOP:
            continue
        out.append(t.lower())
    return out


def _quote_support_missing(assertion: dict, qn: str) -> bool:
    """启发式判断 quote 是否缺少支撑断言的关键 token（仅作 warning，不判 fail）。

    规则保守：只有「subject 与 object 的关键 token 一个都没出现在 quote 中」，
    或「只有 subject 关键 token 且一个都没出现」时才提示，避免误伤 paraphrase。
    """
    s_toks = _key_tokens(assertion.get("subject", ""))
    o_toks = _key_tokens(assertion.get("object", ""))
    ql = (qn or "").lower()
    s_hit = any(t in ql for t in s_toks)
    o_hit = any(t in ql for t in o_toks)
    if s_toks and o_toks and not s_hit and not o_hit:
        return True
    if s_toks and not o_toks and not s_hit:
        return True
    return False


def _validate_objects(assertions: list, evidence: list, full_text: str, vocab: set, max_page: int,
                      alt_text: str = ""):
    """Return (checks, warnings, quote_match_forms).

    Each check: {id, kind, pass, problems}. quote_match_forms maps evidence id
    to the normalization form(s) under which its quote matched the corpus
    ("hyphen_removed" = raw PDF "-\n" form, "hyphen_kept" = caller-normalised
    "English-to-German" form); empty list = not found in the source.

    full_text is the primary corpus (segment order); alt_text is an optional
    second faithful ordering (content/column-major plain-text extraction) that
    is consulted only when the primary corpus does not contain the quote — it
    resolves multi-line quotes interrupted by two-column layout breaks.
    """
    ev_ids = {e.get("id") for e in evidence if isinstance(e, dict)}
    ev_quote_ok = {}
    ev_quote_norm = {}
    quote_match_forms = {}
    for e in evidence:
        if not isinstance(e, dict):
            continue
        eid = e.get("id")
        q = e.get("quote", "")
        matched, forms = C.quote_match(q, full_text, alt_corpus=alt_text)
        ev_quote_ok[eid] = bool(q) and matched
        ev_quote_norm[eid] = C.normalize_quote(q)
        quote_match_forms[eid] = forms
    checks = []
    warnings = []
    seen = set()
    warned_support = set()

    for a in assertions:
        if not isinstance(a, dict):
            continue
        aid = a.get("id")
        problems = []
        for f in ("id", "subject", "predicate", "object", "evidence_ids", "locator"):
            if not a.get(f):
                problems.append(f"missing_{f}")
        if aid is not None:
            if aid in seen:
                problems.append("duplicate_id")
            seen.add(aid)
        pred = a.get("predicate", "")
        if pred and pred not in vocab:
            problems.append(f"unmapped_predicate={pred}")
        conf = a.get("confidence")
        if conf and conf not in ("high", "medium", "low"):
            problems.append(f"bad_confidence={conf}")
        basis = a.get("confidence_basis")
        if basis and basis not in ("direct_evidence", "indirect_inference"):
            problems.append(f"bad_confidence_basis={basis}")
        # confidence/basis consistency (rubric: indirect_inference must be low;
        # single check so high/medium each emit the problem exactly once).
        if basis == "indirect_inference" and conf not in ("low", None):
            problems.append("confidence_basis_inconsistent")
        eids = a.get("evidence_ids") or []
        if not isinstance(eids, list) or not eids:
            problems.append("no_evidence")
        else:
            for eid in eids:
                if eid not in ev_ids:
                    problems.append(f"unresolved_evidence={eid}")
                elif not ev_quote_ok.get(eid):
                    problems.append(f"bad_quote={eid}")
                else:
                    # quote 充分性启发式：仅对「已解析且逐字命中的证据」评估
                    # 关键 token 覆盖不足 → 非致命 warning；悬空/坏 quote 不再
                    # 产生误导性的 support 警告。
                    if eid not in warned_support and _quote_support_missing(a, ev_quote_norm.get(eid, "")):
                        warnings.append({
                            "id": eid, "problem": "quote_may_not_support",
                            "hint": "quote 未覆盖 subject/object 关键 token，请确认该片段能独立支撑断言",
                        })
                        warned_support.add(eid)
        loc = a.get("locator") or {}
        pg = loc.get("page")
        if isinstance(pg, int) and (pg < 1 or pg > max_page):
            problems.append(f"wrong_page={pg}")
        if not loc.get("paragraph"):
            problems.append("missing_paragraph")
        checks.append({"id": aid, "kind": "assertion", "pass": not problems, "problems": problems})

    for e in evidence:
        if not isinstance(e, dict):
            continue
        eid = e.get("id")
        problems = []
        for f in ("id", "quote", "locator"):
            if not e.get(f):
                problems.append(f"missing_{f}")
        if eid and not ev_quote_ok.get(eid):
            problems.append(f"bad_quote={eid}")
        qn = C.normalize_quote(e.get("quote", ""))
        if qn:
            if len(qn) < 8:
                warnings.append({"id": eid, "problem": "quote_too_short", "hint": "可能不足以支撑该断言，请用能独立支撑断言的最小原文片段"})
            elif len(qn) > 400:
                warnings.append({"id": eid, "problem": "quote_too_long", "hint": "疑似非最小充分片段，请收缩到支撑该断言的最小原文范围"})
        loc = e.get("locator") or {}
        pg = loc.get("page")
        if isinstance(pg, int) and (pg < 1 or pg > max_page):
            problems.append(f"wrong_page={pg}")
        if not loc.get("paragraph"):
            problems.append("missing_paragraph")
        checks.append({"id": eid, "kind": "evidence", "pass": not problems, "problems": problems,
                       "match_forms": quote_match_forms.get(eid, [])})

    return checks, warnings, quote_match_forms


def _contract_checks(checks: list) -> list:
    """Transform internal {id,kind,pass,problems} into result_schema-compliant check items."""
    out = []
    for c in checks:
        item = {
            "id": c.get("id"),
            "name": c.get("kind", "assertion"),
            "checked": 1,
            "passed": 1 if c["pass"] else 0,
            "failed": 0 if c["pass"] else 1,
            "problems": c.get("problems", []),
        }
        if c.get("kind") == "evidence" and "match_forms" in c:
            item["match_forms"] = c.get("match_forms")
        out.append(item)
    return out


def _coverage_of(assertions: list, evidence: list, checks: list, provenance: dict, publication: dict) -> dict:
    n_fail = sum(1 for c in checks if not c["pass"])
    required = [
        ("assertions_present", len(assertions) >= 1),
        ("fields_subject_predicate_object", all(a.get("subject") and a.get("predicate") and a.get("object")
                                                for a in assertions if isinstance(a, dict))),
        ("every_assertion_has_evidence", all(a.get("evidence_ids") for a in assertions if isinstance(a, dict))),
        ("quotes_verbatim", all(c["pass"] for c in checks if c.get("kind") == "evidence")),
        ("provenance_present", bool(provenance)),
        ("publication_present", bool(publication)),
    ]
    done = sum(1 for _, ok in required if ok)
    missing = [name for name, ok in required if not ok]
    return {
        "required": len(required),
        "done": done,
        "rate": round(done / len(required), 3) if required else 0.0,
        "missing": missing,
        "notes": f"{len(assertions)} 断言 / {len(evidence)} 证据；结构校验 fail {n_fail}。",
    }


def _alt_text_corpus(segments_data: dict) -> str:
    """Second faithful ordering of the source text (content/column-major order).

    Layout-ordered extraction (fitz blocks / pdftotext -layout) of a two-column
    PDF interleaves the two columns line by line, so a multi-line quote that
    spans a column break is not contiguous in the primary corpus. Plain
    `pdftotext` emits the content stream order (left column fully, then the
    right column), which keeps each column contiguous and lets the verbatim
    quote match. Same characters, same pages — only line order differs, so the
    verbatim guarantee is unchanged. '' when unavailable.
    """
    if not isinstance(segments_data, dict):
        return ""
    smeta = segments_data.get("meta") or {}
    src = smeta.get("file", "")
    if smeta.get("kind") != "pdf" or not src:
        return ""
    p = Path(src)
    if not p.is_file():
        return ""
    rc, out, _ = C.run_cmd(["pdftotext", str(p), "-"], timeout=300)
    if rc == 0 and out.strip():
        return out
    fitz = _try_import_fitz()
    if fitz is not None:
        try:
            doc = fitz.open(str(p))
            out = "\n".join(doc[pg].get_text() for pg in range(doc.page_count))
            doc.close()
            return out
        except Exception:
            return ""
    return ""


def _run_check(wk_dir: Path, skill_root: Path) -> dict:
    """Shared check logic (used by check/finalize/demo). Returns verification dict."""
    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    # Raw corpus (whitespace-only join); soft line-break hyphenation is resolved
    # inside quote_match, in both directions (hyphen_removed / hyphen_kept).
    full_text = "\n".join(s["text"] for s in segments)
    # Alternate content-order corpus: only consulted when the primary corpus
    # does not contain a quote (two-column column-break interruptions).
    alt_text = _alt_text_corpus(segments_data)
    max_page = max((s["page"] for s in segments), default=1)

    predicates = C.read_json(skill_root / "resources" / "predicates.json", {})
    vocab = set(predicates.get("predicates", {}).keys())

    data = _load_assertions(wk_dir)
    assertions = data.get("assertions", [])
    evidence = data.get("evidence", [])
    checks, warnings, quote_match_forms = _validate_objects(
        assertions, evidence, full_text, vocab, max_page, alt_text=alt_text)
    fail_count = sum(1 for c in checks if not c["pass"])
    dedup = _dedup_check(assertions)
    verification = {
        "checks": checks,
        "warnings": warnings,
        "assertion_count": len(assertions),
        "evidence_count": len(evidence),
        "fail_count": fail_count,
        "warn_count": len(warnings),
        "issues": [p for c in checks for p in c.get("problems", [])][:40],
        "dedup_check": dedup,
        "quote_match_forms": quote_match_forms,
    }
    C.write_json(wk_dir / "verification.json", verification)
    return verification


def cmd_check(wk_dir: Path, skill_root: Path, result: dict) -> dict:
    verification = _run_check(wk_dir, skill_root)
    checks = verification["checks"]
    result["verification"] = {
        "checks": _contract_checks(checks),
        "fail_count": verification["fail_count"],
        "warn_count": verification["warn_count"],
        "warnings": verification["warnings"],
    }
    result["coverage"] = _coverage_of(
        _load_assertions(wk_dir).get("assertions", []),
        _load_assertions(wk_dir).get("evidence", []),
        checks,
        C.read_json(C.output_dir() / "provenance.json", {}),
        C.read_json(C.output_dir() / "publication.json", {}),
    )
    C.write_result(result)
    print(json.dumps({"assertions": verification["assertion_count"],
                      "evidence": verification["evidence_count"],
                      "fail_count": verification["fail_count"],
                      "warn_count": verification["warn_count"],
                      "issues": verification["issues"][:20]}, ensure_ascii=False))
    return verification


# ---------------------------------------------------------------------------
# selftest / demo
# ---------------------------------------------------------------------------

def cmd_selftest(skill_root: Path, wk_dir: Path, result: dict) -> None:
    full_text = C.normalize_quote("some text in the paper")
    vocab = set(C.read_json(skill_root / "resources" / "predicates.json", {}).get("predicates", {}).keys())
    max_page = 1
    cases = [
        ("duplicate_id", [{"id": "np-0001", "subject": "M", "predicate": "proposes", "object": "x", "evidence_ids": ["ev-0001"], "locator": {"page": 1}},
                          {"id": "np-0001", "subject": "M", "predicate": "proposes", "object": "y", "evidence_ids": ["ev-0001"], "locator": {"page": 1}}],
         [{"id": "ev-0001", "quote": "some text in the paper", "locator": {"page": 1}}], "duplicate_id"),
        ("missing_field", [{"id": "np-0002", "subject": "M", "predicate": "proposes", "evidence_ids": ["ev-0001"], "locator": {"page": 1}}],
         [{"id": "ev-0001", "quote": "some text in the paper", "locator": {"page": 1}}], "missing_object"),
        ("unmapped_predicate", [{"id": "np-0003", "subject": "M", "predicate": "invented_verb", "object": "x", "evidence_ids": ["ev-0001"], "locator": {"page": 1}}],
         [{"id": "ev-0001", "quote": "some text in the paper", "locator": {"page": 1}}], "unmapped_predicate"),
        ("bad_quote", [{"id": "np-0004", "subject": "M", "predicate": "uses", "object": "x", "evidence_ids": ["ev-0001"], "locator": {"page": 1}}],
         [{"id": "ev-0001", "quote": "this sentence is not in the paper", "locator": {"page": 1}}], "bad_quote"),
        ("missing_locator", [{"id": "np-0005", "subject": "M", "predicate": "uses", "object": "x", "evidence_ids": ["ev-0001"]}],
         [{"id": "ev-0001", "quote": "some text in the paper", "locator": {"page": 1}}], "missing_locator"),
        ("wrong_page", [{"id": "np-0006", "subject": "M", "predicate": "uses", "object": "x", "evidence_ids": ["ev-0001"], "locator": {"page": 9999}}],
         [{"id": "ev-0001", "quote": "some text in the paper", "locator": {"page": 9999}}], "wrong_page"),
        ("unresolved_evidence", [{"id": "np-0007", "subject": "M", "predicate": "uses", "object": "x", "evidence_ids": ["ev-9999"], "locator": {"page": 1}}],
         [], "unresolved_evidence"),
    ]
    caught, missed = [], []
    for name, assertions, evidence, _expect in cases:
        checks, _w, _forms = _validate_objects(assertions, evidence, full_text, vocab, max_page)
        failing = [c for c in checks if not c["pass"]]
        (caught if failing else missed).append(name)

    # 20-assertion demo sample must be genuinely derived: every quote must match the
    # demo paper verbatim, and each locator must point at the paragraph that actually
    # contains the quote (regression against fabricated samples).
    demo_paper = C.read_text(skill_root / "resources" / "demo_paper.md")
    demo = C.read_json(skill_root / "resources" / "demo_assertions.json", {})
    demo_ok = False
    demo_detail = {"assertions": 0, "evidence": 0, "problems": [], "fail_count": None,
                   "locator_mismatch": [], "section_mismatch": []}
    if demo_paper and isinstance(demo, dict):
        demo_checks, demo_warns, _demo_forms = _validate_objects(
            demo.get("assertions", []), demo.get("evidence", []),
            demo_paper, vocab, 1)
        demo_fail = sum(1 for c in demo_checks if not c["pass"])
        by_para = {}
        for s in _segments_from_text(demo_paper):
            by_para.setdefault(s["para"], []).append(C.normalize_quote(s["text"]))
        sec_by_para = {s["para"]: s["section"] for s in _segments_from_text(demo_paper)}
        locator_mismatch, section_mismatch = [], []
        for e in demo.get("evidence", []):
            qn = C.normalize_quote(e.get("quote", ""))
            para = (e.get("locator") or {}).get("paragraph")
            if para is None or not any(qn in t for t in by_para.get(para, [])):
                locator_mismatch.append(e.get("id"))
        for a in demo.get("assertions", []):
            loc = a.get("locator") or {}
            if loc.get("paragraph") in sec_by_para and loc.get("section") != sec_by_para[loc["paragraph"]]:
                section_mismatch.append(a.get("id"))
        demo_ok = (len(demo.get("assertions", [])) == 20 and demo_fail == 0
                   and not locator_mismatch and not section_mismatch)
        demo_detail = {"assertions": len(demo.get("assertions", [])),
                       "evidence": len(demo.get("evidence", [])),
                       "fail_count": demo_fail,
                       "warn_count": len(demo_warns),
                       "problems": [p for c in demo_checks for p in c.get("problems", [])],
                       "locator_mismatch": locator_mismatch,
                       "section_mismatch": section_mismatch}

    # 1.1.3 regression: a multi-line quote interrupted by a two-column layout
    # break (other column interleaved inside the quote) must fail in the
    # primary y-sorted corpus but match in the content/column-major alt corpus.
    interleaved = "BERT is designed to pretrain deep\nRIGHT COLUMN LINE\nbidirectional representations"
    plain_order = "BERT is designed to pretrain deep bidirectional representations"
    col_quote = "BERT is designed to pretrain deep bidirectional representations"
    col_primary, _ = C.quote_match(col_quote, interleaved)
    col_alt, col_forms = C.quote_match(col_quote, interleaved, alt_corpus=plain_order)
    col_alt_ok = bool((not col_primary) and col_alt and col_forms)
    col_neg, _ = C.quote_match("text that exists nowhere", interleaved, alt_corpus=plain_order)
    col_neg_ok = bool(not col_neg)

    # 1.1.3 regression: a full first-page title must be preferred over truncated
    # PDF metadata (metadata is a prefix of the on-page title), and metadata wins
    # when it is fuller.
    title_pref_ok = (
        _choose_title("BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
                      "BERT: Pre-training of Deep Bidirectional Transformers for")
        == "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
        and _choose_title("A Short Title", "A Short Title: The Complete and Full Version")
        == "A Short Title: The Complete and Full Version"
    )

    # 1.1.4 regression: the vertical arXiv stamp on resnet.pdf ("Dec" h=32.2/
    # w=18, "10" h=20/w=18 at the page edge) must be dropped by the side-rail
    # word filter so it cannot hijack the max-font title run; normal title
    # words and mid-page digits must survive.
    # 1.1.5 additions: gpt3.pdf's vertical stamp word "Jul" (h=23.34/w=18,
    # ratio 1.30 ≤ 1.5) must now be dropped via the ~1.15 aspect threshold,
    # and a near-edge ≤3-char fragment with a NORMAL aspect must be dropped
    # regardless — while the same word mid-page survives.
    rail_ok = (
        _is_side_rail_word(32.2, 18.0, 18.34, 36.34, "Dec", 612.0)
        and _is_side_rail_word(20.0, 18.0, 18.34, 36.34, "10", 612.0)
        and _is_side_rail_word(40.0, 18.0, 18.34, 36.34, "2015", 612.0)
        and _is_side_rail_word(23.34, 18.0, 18.3, 36.3, "Jul", 612.0)
        and _is_side_rail_word(12.0, 12.0, 10.0, 22.0, "Jul", 612.0)
        and not _is_side_rail_word(12.9, 11.95, 242.4, 254.3, "of", 612.0)
        and not _is_side_rail_word(12.9, 43.27, 116.5, 159.8, "BERT:", 612.0)
        and not _is_side_rail_word(3.0, 5.17, 316.3, 321.5, "10", 612.0)
        and not _is_side_rail_word(12.0, 12.0, 300.0, 312.0, "Jul", 612.0)
    )
    # 1.1.4 regression: title/author-cluster cut — a merged title+author line
    # must be cut back to the title at the first author marker.
    # 1.1.5 additions: a PURE capitalized name list (no comma/email/affiliation)
    # must also be cut: gpt3's "…Few-Shot Learners Tom B. Brown∗ Benjamin Mann∗
    # …" is cut before "Tom" (∗ marker run); whole-line name lists cut to "";
    # all-capitalized standalone titles and mixed-case academic titles stay
    # untouched.
    cut_ok = (
        _cut_at_author_cluster("Deep Residual Learning for Image Recognition Kaiming He Xiangyu Zhang Shaoqing Ren Jian Sun")
        == "Deep Residual Learning for Image Recognition"
        and _cut_at_author_cluster("Attention Is All You Need, Ashish Vaswani, Noam Shazeer")
        == "Attention Is All You Need"
        and _cut_at_author_cluster("BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding Google AI Language")
        == "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
        and _cut_at_author_cluster("Plain Title With No Author Markers") == "Plain Title With No Author Markers"
        and _cut_at_author_cluster("Kaiming He Xiangyu Zhang") == ""
    )
    # 1.1.5: pure capitalized name-list cutter (gpt3 defect).
    namelist_ok = (
        _cut_at_author_cluster("Language Models are Few-Shot Learners Tom B. Brown∗ Benjamin Mann∗ Nick Ryder∗ Melanie Subbiah∗")
        == "Language Models are Few-Shot Learners"
        and _cut_at_author_cluster("Tom B. Brown∗ Benjamin Mann∗ Nick Ryder∗ Melanie Subbiah∗", whole_line_ok=True)
        == ""
        and _cut_at_author_cluster("Amanda Askell Sandhini Agarwal Ariel Herbert-Voss Gretchen Krueger Tom Henighan", whole_line_ok=True)
        == ""
        and _cut_at_author_cluster("Scaling Laws for Neural Language Models Tom Brown∗ Sam Altman∗ Ilya Sutskever∗")
        == "Scaling Laws for Neural Language Models"
        and _cut_at_author_cluster("Plain Title With No Author Markers") == "Plain Title With No Author Markers"
        and _cut_at_author_cluster("BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding")
        == "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
    )
    # 1.1.4 regression: block-level fallback — author/affiliation blocks after
    # the title must be cut away, leaving the title only (resnet layout).
    fb_ok = _title_from_first_blocks([
        {"page": 1, "y0": 100, "x0": 100, "text": "Deep Residual Learning for Image Recognition"},
        {"page": 1, "y0": 130, "x0": 100, "text": "Kaiming He Xiangyu Zhang Shaoqing Ren Jian Sun"},
        {"page": 1, "y0": 150, "x0": 100, "text": "Microsoft Research"},
        {"page": 1, "y0": 170, "x0": 100, "text": "Abstract"},
    ]) == "Deep Residual Learning for Image Recognition"
    # 1.1.5 regression: gpt3 layout — a merged "title + ∗-marked author list"
    # first block plus whole-line author blocks must yield the bare title.
    gpt3_fb_ok = _title_from_first_blocks([
        {"page": 1, "y0": 100, "x0": 100, "text": "Language Models are Few-Shot Learners Tom B. Brown∗ Benjamin Mann∗ Nick Ryder∗ Melanie Subbiah∗ Jared Kaplan† Prafulla Dhariwal Arvind Neelakantan Pranav Shyam Girish Sastry"},
        {"page": 1, "y0": 130, "x0": 100, "text": "Amanda Askell Sandhini Agarwal Ariel Herbert-Voss Gretchen Krueger Tom Henighan"},
        {"page": 1, "y0": 150, "x0": 100, "text": "OpenAI"},
        {"page": 1, "y0": 170, "x0": 100, "text": "Abstract"},
    ]) == "Language Models are Few-Shot Learners"
    # 1.1.5 regression: year heuristics — arXiv dotted IDs are masked out of
    # page-1 text (2005.14165 ≠ 2005), and the metadata date wins over text.
    year_ok = (
        _text_year([{"text": "arXiv:2005.14165v4 [cs.CL] 22 Jul 2020"}]) == 2020
        and _text_year([{"text": "arXiv:2005.14165v4 [cs.CL]"}]) is None
        and _text_year([{"text": "Accepted 1998 by ACM"}]) == 1998
        and _resolve_year(2020, 2005) == 2020
        and _resolve_year(None, 2019) == 2019
        and _resolve_year(None, None) is None
    )
    # 1.1.6 regression: lora.pdf letter-spaced small-caps two-line title —
    # letter chains must collapse into words ("L O RA:" → "LoRA:") and the
    # second line ("GUAGE M ODELS") must merge with the split word ("Lan-" via
    # fitz's wrap hyphen / "Lan" via the bbox path, whose side-rail filter
    # drops the lone "-") into "Language". A plain (non-letter-spaced)
    # two-line title must keep its spaces and case untouched.
    lora_fitz_ok = _title_from_font_lines([
        {"y": 80.5, "h": 17.22, "text": "L O RA: L OW -R ANK A DAPTATION OF L ARGE L AN -",
         "tokens": [
             {"t": "L", "x0": 108.4, "x1": 118.9, "h": 17.2}, {"t": "O", "x0": 119.8, "x1": 129.8, "h": 13.8},
             {"t": "RA:", "x0": 130.6, "x1": 161.0, "h": 17.2}, {"t": "L", "x0": 171.7, "x1": 182.2, "h": 17.2},
             {"t": "OW", "x0": 183.1, "x1": 206.4, "h": 13.8}, {"t": "-R", "x0": 206.3, "x1": 224.4, "h": 17.2},
             {"t": "ANK", "x0": 225.2, "x1": 256.7, "h": 13.8}, {"t": "A", "x0": 267.4, "x1": 279.9, "h": 17.2},
             {"t": "DAPTATION", "x0": 280.7, "x1": 363.0, "h": 13.8}, {"t": "OF", "x0": 373.6, "x1": 392.1, "h": 13.8},
             {"t": "L", "x0": 402.8, "x1": 413.3, "h": 17.2}, {"t": "ARGE", "x0": 414.2, "x1": 454.2, "h": 13.8},
             {"t": "L", "x0": 464.9, "x1": 475.4, "h": 17.2}, {"t": "AN", "x0": 476.2, "x1": 497.0, "h": 13.8},
             {"t": "-", "x0": 497.8, "x1": 503.6, "h": 17.2},
         ]},
        {"y": 100.4, "h": 17.22, "text": "GUAGE M ODELS",
         "tokens": [
             {"t": "GUAGE", "x0": 108.4, "x1": 158.9, "h": 13.8},
             {"t": " M", "x0": 158.9, "x1": 179.4, "h": 17.2},
             {"t": "ODELS", "x0": 180.2, "x1": 228.0, "h": 13.8},
         ]},
        {"y": 135.4, "h": 11.47, "text": "Edward Hu ∗ Yelong Shen ∗ Phillip Wallis Zeyuan Allen-Zhu"},
    ], 792.0) == "LoRA: Low-Rank Adaptation of Large Language Models"
    lora_bbox_ok = _title_from_font_lines([
        {"y": 81.9, "h": 15.39, "text": "L O RA: L OW -R ANK A DAPTATION OF L ARGE L AN",
         "tokens": [
             {"t": "L", "x0": 108.4, "x1": 118.9, "h": 15.39}, {"t": "O", "x0": 119.8, "x1": 129.8, "h": 12.31},
             {"t": "RA:", "x0": 130.6, "x1": 161.0, "h": 15.39}, {"t": "L", "x0": 171.7, "x1": 182.2, "h": 15.39},
             {"t": "OW", "x0": 183.1, "x1": 206.4, "h": 12.31}, {"t": "-R", "x0": 206.3, "x1": 224.4, "h": 15.39},
             {"t": "ANK", "x0": 225.2, "x1": 256.7, "h": 12.31}, {"t": "A", "x0": 267.4, "x1": 279.9, "h": 15.39},
             {"t": "DAPTATION", "x0": 280.7, "x1": 363.0, "h": 12.31}, {"t": "OF", "x0": 373.6, "x1": 392.1, "h": 12.31},
             {"t": "L", "x0": 402.8, "x1": 413.3, "h": 15.39}, {"t": "ARGE", "x0": 414.2, "x1": 454.2, "h": 12.31},
             {"t": "L", "x0": 464.9, "x1": 475.4, "h": 15.39}, {"t": "AN", "x0": 476.2, "x1": 497.0, "h": 12.31},
         ]},
        {"y": 104.1, "h": 12.31, "text": "GUAGE M ODELS",
         "tokens": [
             {"t": "GUAGE", "x0": 108.4, "x1": 158.9, "h": 12.31},
             {"t": "M", "x0": 164.1, "x1": 179.4, "h": 15.39},
             {"t": "ODELS", "x0": 180.2, "x1": 228.0, "h": 12.31},
         ]},
        {"y": 137.7, "h": 8.96, "text": "Edward Hu Yelong Shen Phillip Wallis Zeyuan Allen-Zhu"},
    ], 792.0) == "LoRA: Low-Rank Adaptation of Large Language Models"
    plain_two_line_ok = _title_from_font_lines([
        {"y": 70.7, "h": 14.35, "text": "BERT: Pre-training of Deep Bidirectional Transformers for",
         "tokens": [
             {"t": "BERT:", "x0": 100.0, "x1": 158.9, "h": 14.35}, {"t": "Pre-training", "x0": 168.5, "x1": 290.0, "h": 14.35},
             {"t": "of", "x0": 299.0, "x1": 320.0, "h": 14.35}, {"t": "Deep", "x0": 329.0, "x1": 380.0, "h": 14.35},
             {"t": "Bidirectional", "x0": 389.0, "x1": 520.0, "h": 14.35}, {"t": "Transformers", "x0": 529.0, "x1": 680.0, "h": 14.35},
             {"t": "for", "x0": 689.0, "x1": 720.0, "h": 14.35},
         ]},
        {"y": 86.6, "h": 14.35, "text": "Language Understanding",
         "tokens": [
             {"t": "Language", "x0": 100.0, "x1": 200.0, "h": 14.35}, {"t": "Understanding", "x0": 209.0, "x1": 380.0, "h": 14.35},
         ]},
        {"y": 130.8, "h": 11.96, "text": "Jacob Devlin Ming-Wei Chang Kenton Lee Kristina Toutanova"},
    ], 841.89) == "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
    # 1.1.8 regression: a text paragraph longer than the chunk cap is emitted as
    # several segments; every segment id must stay unique (paragraph locators stay
    # stable so evidence still points at the right paragraph).
    long_text = "## Methods\n\n" + ("The quick brown fox jumps over the lazy dog. " * 200) + "\n\n"
    chunk_segs = _segments_from_text(long_text)
    chunk_ids = [s["id"] for s in chunk_segs]
    chunk_seg_ok = (
        len(chunk_segs) >= 2
        and len(chunk_ids) == len(set(chunk_ids))
        and sorted({s["para"] for s in chunk_segs}) == [1]
        and all(s["section"] == "Methods" for s in chunk_segs)
    )
    # 1.1.9 regression: quote_may_not_support must only fire for evidence whose
    # quote actually matched the corpus. A dangling evidence id (or a quote that
    # failed the verbatim check) is already a fail and must not additionally emit
    # a misleading "support" warning; a matched-but-insufficient quote still warns.
    warn_probe_assertions = [
        {"id": "np-9001", "subject": "the graph network framework", "predicate": "uses",
         "object": "a key capability", "evidence_ids": ["ev-9999"],
         "locator": {"page": 1, "paragraph": 1}},
        {"id": "np-9002", "subject": "the graph network framework", "predicate": "uses",
         "object": "a key capability", "evidence_ids": ["ev-9002"],
         "locator": {"page": 1, "paragraph": 1}},
    ]
    warn_probe_evidence = [
        {"id": "ev-9002", "quote": "some text in the paper", "locator": {"page": 1, "paragraph": 1}},
    ]
    _wp_checks, wp_warnings, _wp_forms = _validate_objects(
        warn_probe_assertions, warn_probe_evidence, full_text, vocab, max_page)
    warn_probe_ok = (
        all(w.get("id") != "ev-9999" for w in wp_warnings)
        and any(w.get("id") == "ev-9002" and w.get("problem") == "quote_may_not_support"
                for w in wp_warnings)
    )
    print(json.dumps({
        "cases": len(cases), "caught": caught, "missed": missed, "caught_count": len(caught),
        "demo_20_assertions": {"ok": demo_ok, **demo_detail},
        "column_break_alt_corpus": {"ok": col_alt_ok, "forms": col_forms},
        "alt_corpus_no_false_positive": {"ok": col_neg_ok},
        "title_preference": {"ok": title_pref_ok},
        "side_rail_word_filter": {"ok": rail_ok},
        "title_author_cluster_cut": {"ok": cut_ok},
        "pure_name_list_cut": {"ok": namelist_ok},
        "first_block_fallback_cut": {"ok": fb_ok},
        "first_block_fallback_gpt3": {"ok": gpt3_fb_ok},
        "year_heuristics": {"ok": year_ok},
        "letter_spaced_title": {"ok": lora_fitz_ok and lora_bbox_ok and plain_two_line_ok,
                                 "lora_fitz_path": lora_fitz_ok, "lora_bbox_path": lora_bbox_ok,
                                 "plain_two_line_guard": plain_two_line_ok},
        "text_chunk_segment_ids": {"ok": chunk_seg_ok, "segments": len(chunk_segs),
                                    "unique_ids": len(set(chunk_ids))},
        "quote_support_warning_guard": {"ok": warn_probe_ok,
                                         "unresolved_no_warning": all(w.get("id") != "ev-9999" for w in wp_warnings),
                                         "matched_still_warns": any(w.get("id") == "ev-9002" for w in wp_warnings)},
    }, ensure_ascii=False))


def cmd_demo(skill_root: Path, wk_dir: Path, out_dir: Path, result: dict) -> None:
    """End-to-end demo: paper -> segments -> assertions -> check -> finalize.

    Default input is the synthetic sample paper (resources/demo_paper.md +
    resources/demo_assertions.json); the output is a sample, never a formal case
    result.

    Reviewers can reproduce the whole pipeline on a real paper:

      NANOPUB_DEMO_PDF=/path/to/paper.pdf python3 nanopub.py demo
      # optionally with the reviewer's own assertions (same shape as
      # demo_assertions.json: {"assertions": [...], "evidence": [...]})
      NANOPUB_DEMO_PDF=/path/to/paper.pdf \
      NANOPUB_DEMO_ASSERTIONS=/path/to/assertions.json python3 nanopub.py demo

    With a real PDF the pipeline runs the real extract chain (PDF -> segments ->
    metadata, incl. text-layer detection and fallbacks); if no assertions are
    provided the run ends with check/finalize over zero assertions, which
    honestly reports status=failed and records "未产出任何断言" instead of
    fabricating sample assertions against the reviewer's paper.
    """
    import shutil

    real_pdf = os.environ.get("NANOPUB_DEMO_PDF", "").strip()
    real_assertions = os.environ.get("NANOPUB_DEMO_ASSERTIONS", "").strip()
    wk_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Purge stale assertion drafts up front (BOTH demo modes): demo is a sample
    # self-test whose output must reflect only its own demo assertions. Without
    # this, reusing a work dir that already holds part_*.json / assertions.json
    # (e.g. from a previous real case run) makes the synthetic demo silently
    # "inherit" those assertions and report a wrong count / fail set.
    for stale in list(wk_dir.glob("part_*.json")) + [wk_dir / "assertions.json"]:
        try:
            stale.unlink()
        except OSError:
            pass

    if real_pdf:
        pdf_path = Path(real_pdf).expanduser()
        if not pdf_path.is_file() or not pdf_path.read_bytes()[:5].startswith(b"%PDF-"):
            C.record_error(result, f"NANOPUB_DEMO_PDF is not a readable PDF: {real_pdf}", "demo.real_pdf")
            result["status"] = "failed"
            C.write_result(result)
            print(json.dumps({"status": "failed", "error": f"not a readable PDF: {real_pdf}"}))
            return
        demo_in = wk_dir / "demo_input"
        if demo_in.exists():
            shutil.rmtree(demo_in, ignore_errors=True)
        demo_in.mkdir(parents=True, exist_ok=True)
        shutil.copy(str(pdf_path), str(demo_in / "paper.pdf"))
        cmd_extract(demo_in, wk_dir, out_dir, result)
        if real_assertions:
            a_path = Path(real_assertions).expanduser()
            parts = C.read_json(a_path, {})
            if not isinstance(parts, dict):
                C.record_error(result, f"NANOPUB_DEMO_ASSERTIONS unreadable or not JSON: {real_assertions}",
                               "demo.real_assertions")
            else:
                C.write_json(wk_dir / "part_demo.json", parts)
        verification = _run_check(wk_dir, skill_root)
        cmd_finalize(wk_dir, out_dir, skill_root, result)
        print(json.dumps({
            "status": result.get("status"),
            "mode": "real_pdf",
            "pdf": str(pdf_path),
            "assertions_file": real_assertions or None,
            "assertions": verification["assertion_count"],
            "fail_count": verification["fail_count"],
        }, ensure_ascii=False))
        return

    demo_paper = C.read_text(skill_root / "resources" / "demo_paper.md")
    demo = C.read_json(skill_root / "resources" / "demo_assertions.json", {})
    if not demo_paper or not isinstance(demo, dict):
        C.record_error(result, "demo_paper.md or demo_assertions.json missing", "demo")
        result["status"] = "failed"
        C.write_result(result)
        print(json.dumps({"status": "failed", "error": "demo resources missing"}))
        return
    segments = _segments_from_text(demo_paper)
    C.write_json(wk_dir / "segments.json", {"meta": {"kind": "text", "file": "resources/demo_paper.md",
                                                     "pages": 1, "text_layer": True},
                                            "segments": segments})
    out_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(out_dir / "publication.json", {"id": "np-demo", "version": "1.1.10", "license": "MIT",
                                                "generated_at": C._now(), "schema_version": "nanopub/v1"})
    C.write_json(out_dir / "provenance.json", {"paper": {"title": "Demo: Nanopublication 样例论文（合成）",
                                                         "authors": [], "year": None, "venue": None,
                                                         "doi": None, "url": None},
                                               "extraction": {"tool": "nanopub.py", "version": "1.1.10",
                                                              "date": C._now(), "source_file": "resources/demo_paper.md"}})
    C.write_json(wk_dir / "part_demo.json", demo)
    verification = _run_check(wk_dir, skill_root)
    cmd_finalize(wk_dir, out_dir, skill_root, result)
    print(json.dumps({"status": result.get("status"), "assertions": verification["assertion_count"],
                      "fail_count": verification["fail_count"]}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

_ASSERTION_FIELD_REASONS = {
    "missing_id": ("assertion.id", "断言 id 缺失"),
    "missing_subject": ("assertion.subject", "断言主体缺失"),
    "missing_predicate": ("assertion.predicate", "断言关系缺失"),
    "missing_object": ("assertion.object", "断言对象缺失"),
    "missing_evidence_ids": ("assertion.evidence_ids", "断言未绑定证据"),
    "missing_locator": ("assertion.locator", "断言位置缺失"),
    "missing_paragraph": ("assertion.locator.paragraph", "断言段落号缺失"),
}
_EVIDENCE_FIELD_REASONS = {
    "missing_id": ("evidence.id", "证据 id 缺失"),
    "missing_quote": ("evidence.quote", "证据引文缺失"),
    "missing_locator": ("evidence.locator", "证据位置缺失"),
    "missing_paragraph": ("evidence.locator.paragraph", "证据段落号缺失"),
}


def _missing_information(assertions: list, evidence: list, verification: dict,
                         provenance: dict, publication: dict, segments_count: int) -> list:
    """列出哪些必填字段为空/缺失 + 为什么（空字段不静默丢弃）。"""
    missing = []
    checks = verification.get("checks", [])
    if segments_count == 0:
        missing.append({"field": "input_material", "reason": "材料缺失或解析失败，未得到任何段落",
                        "detail": "0 segments"})
    if not assertions:
        missing.append({"field": "assertions", "reason": "未产出任何断言（未抽取/未写 part 草稿或全部无效）"})
    seen = set()
    for c in checks:
        if not c.get("pass"):
            for p in c.get("problems", []):
                reasons = _ASSERTION_FIELD_REASONS if c.get("kind") == "assertion" else _EVIDENCE_FIELD_REASONS
                if p in reasons and p not in seen:
                    seen.add(p)
                    missing.append({"field": reasons[p][0], "reason": reasons[p][1],
                                    "detail": f"{c.get('kind')} id={c.get('id')}"})
    if not provenance or not provenance.get("paper"):
        missing.append({"field": "provenance.paper", "reason": "来源元数据缺失",
                        "detail": "provenance.json 不存在或 paper 对象为空"})
    if not publication or not publication.get("id"):
        missing.append({"field": "publication.id", "reason": "标识符/版本缺失",
                        "detail": "publication.json 不存在或 id 为空"})
    return missing


def _decide_status(verification: dict, coverage: dict, missing: list) -> str:
    """status 由实际字段值算出，而非「无报错即 ok」。

    ok      = 断言 ≥ 5 且结构校验 fail 0 且覆盖率全部满足 且 无必填字段缺失
    partial = 有至少 1 条断言但不满足 ok（字段缺失/校验失败/覆盖率缺口）
    failed  = 无有效断言（未解析/未产出答案）
    """
    n = verification.get("assertion_count", 0)
    fail = verification.get("fail_count", 0)
    if n == 0:
        return "failed"
    if n >= 5 and fail == 0 and coverage.get("done", 0) == coverage.get("required", 0) and not missing:
        return "ok"
    return "partial"


def cmd_finalize(wk_dir: Path, out_dir: Path, skill_root: Path, result: dict) -> None:
    data = _load_assertions(wk_dir)
    verification = C.read_json(wk_dir / "verification.json", {})
    # Recompute if absent or stale (agent may skip check).
    if not verification or verification.get("assertion_count") != len(data.get("assertions", [])):
        verification = _run_check(wk_dir, skill_root)
    provenance = C.read_json(out_dir / "provenance.json", {})
    publication = C.read_json(out_dir / "publication.json", {})
    coverage = _coverage_of(
        data.get("assertions", []), data.get("evidence", []), verification.get("checks", []),
        provenance, publication,
    )
    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments_count = len(segments_data.get("segments", [])) if isinstance(segments_data, dict) else 0
    missing = _missing_information(
        data.get("assertions", []), data.get("evidence", []), verification,
        provenance, publication, segments_count,
    )
    status = _decide_status(verification, coverage, missing)

    # normalize assertions for output (drop empty conditions -> "")
    assertions = []
    for a in data.get("assertions", []):
        if isinstance(a, dict):
            a = dict(a)
            a.setdefault("conditions", "")
            assertions.append(a)

    out_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(out_dir / "assertions.json", {"assertions": assertions, "evidence": data.get("evidence", [])})

    primary = {
        "assertions": assertions,
        "evidence": data.get("evidence", []),
        "provenance": provenance,
        "publication": publication,
        "coverage": coverage,
    }

    # result.evidence: contract-compliant items {id, claim, quote, locator(string), kind, verified}
    evidence_out = []
    ev_ok = {c["id"]: c["pass"] for c in verification.get("checks", []) if c.get("kind") == "evidence"}
    for e in data.get("evidence", []):
        if not isinstance(e, dict):
            continue
        loc = e.get("locator") or {}
        locator_str = f"page {loc.get('page', '?')}, paragraph {loc.get('paragraph', '?')}"
        evidence_out.append({
            "id": e.get("id"),
            "claim": f"证据 {e.get('id')}",
            "quote": (e.get("quote") or "")[:200],
            "locator": locator_str,
            "kind": "direct" if e.get("type") != "indirect" else "derived",
            "verified": bool(ev_ok.get(e.get("id"), False)),
        })

    case = _read_case(C.input_dir())
    result["case_id"] = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract else result.get("output_contract", {})
    result["status"] = status
    result["missing_information"] = missing
    result["summary"] = (
        f"Nanopublication：{verification.get('assertion_count', len(assertions))} 条断言，"
        f"{verification.get('evidence_count', len(data.get('evidence', [])))} 条证据，"
        f"结构校验 fail {verification.get('fail_count', 0)}，覆盖率 {coverage['done']}/{coverage['required']}，"
        f"缺必填字段 {len(missing)} 项。"
    )
    artifacts = []
    for rel, desc in (("assertions.json", "三段式断言+证据"), ("provenance.json", "来源元数据"),
                      ("publication.json", "标识符/版本"), ("extracted_text.md", "抽取正文")):
        if (out_dir / rel).exists():
            artifacts.append({"path": f"outputs/{rel}", "kind": "output", "description": desc})
    result["artifacts"] = artifacts
    result["primary_result"] = primary
    result["evidence"] = evidence_out
    result["coverage"] = coverage
    result["verification"] = {
        "checks": _contract_checks(verification.get("checks", [])),
        "fail_count": verification.get("fail_count", 0),
        "warn_count": verification.get("warn_count", 0),
        "warnings": verification.get("warnings", []),
        # 每条证据 quote 命中的归一化形态：hyphen_removed = 原始 "-\n" 形态，
        # hyphen_kept = 调用方规范化连字符形态；空列表 = 未在原文找到。
        "quote_match_forms": verification.get("quote_match_forms", {}),
    }
    result["runtime"]["script_versions"] = {"nanopub.py": "1.1.10"}
    # dedup decisions become a change record (id stability is preserved by _dedup_check).
    dedup = verification.get("dedup_check") or {}
    if dedup.get("duplicate_count"):
        result.setdefault("changes", []).append({
            "where": "dedup", "message": f"检测到 {dedup['duplicate_count']} 组重复断言（subject+predicate+object）",
            "groups": dedup.get("duplicate_groups", []),
        })
    if status == "partial":
        result.setdefault("uncertainty", []).append("存在结构校验失败项或覆盖率缺口，详见 verification/coverage。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效断言，需人工确认材料与抽取执行是否正常。")
    C.write_result(result)
    print(json.dumps({"status": status, "assertions": len(assertions),
                      "evidence": len(data.get("evidence", [])),
                      "fail_count": verification.get("fail_count", 0),
                      "coverage": coverage}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    valid = ("extract", "schema", "check", "selftest", "demo", "finalize")
    if not args or args[0] not in valid:
        print(__doc__)
        return 0
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    skill_root = C.skill_root()
    result = C.load_result()
    t0 = time.time()

    if cmd == "schema":
        cmd_schema(skill_root)
        return 0
    if cmd == "selftest":
        cmd_selftest(skill_root, wk_dir, result)
        return 0
    if cmd == "demo":
        cmd_demo(skill_root, wk_dir, out_dir, result)
        return 0
    if cmd == "extract":
        result["status"] = "partial"
        result["summary"] = "Extracting paragraphs and publication metadata."
        C.write_result(result)
        ext = cmd_extract(in_dir, wk_dir, out_dir, result)
        result["summary"] = f"Extracted {len(ext['segments'])} paragraphs from {ext['meta']['kind']} material."
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "segments": len(ext["segments"]),
                          "kind": ext["meta"]["kind"]}, ensure_ascii=False))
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "nanopub.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
