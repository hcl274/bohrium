#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inventory and parse an academic PDF into page-level structured blocks.

Output (work/parsed.json): source metadata, per-page blocks with bounding
boxes and a corrected multi-column reading order, detected sections, tables,
figures, formulas and references. Also writes a page-marked plain-text dump
(output/extracted_text.md) that downstream evidence quotes are matched
against.

Extraction ladder (each step falls back to the next):
  1. PyMuPDF (fitz)  -- blocks + spans + native table finder + images
  2. pdfplumber     -- words/lines + extract_tables
  3. pdftotext -bbox (XML)  -- word-level coordinates + bbox table grid
  4. pdftotext -layout      -- plain text, no coordinates (last resort)

Tables are reconstructed from pdftotext -bbox word coordinates (row detection
by y-clustering + column clustering over consecutive table-like rows) whenever
neither PyMuPDF nor pdfplumber is importable, so 2-column numeric tables still
produce real row/column grids in a bare pdftotext/pdftoppm sandbox.

Usage:
  python3 parse_pdf.py inventory      # list inputs + read/parse status
  python3 parse_pdf.py parse          # full parse -> work/parsed.json
  python3 parse_pdf.py run            # inventory + parse + write partial result
  python3 parse_pdf.py run --pages 1-8      # parse only physical pages 1-8
  python3 parse_pdf.py run --pages 2,5-9    # parse only the listed pages
  python3 parse_pdf.py run --max-pages 6    # parse at most the first 6 pages

--pages/--max-pages implement the parsing budget: only the pages the task asks
about are parsed, so the Agent spends its requests answering instead of reading
irrelevant pages.  Physical page numbers (pdfinfo order), 1-based; both
arguments may be combined (their intersection is parsed).  Evidence page bounds
still refer to the full document, whose page count stays in source.pages.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import _common as C


# ---------------------------------------------------------------------------
# Optional third-party imports (guarded, import-time safe)
# ---------------------------------------------------------------------------

def _try_import_fitz():
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            import pymupdf  # PyMuPDF (new name)
            return pymupdf
        except Exception:
            pass
        try:
            import fitz  # PyMuPDF (legacy name)
            return fitz
        except Exception:
            return None


def _try_import_pdfplumber():
    try:
        import pdfplumber
        return pdfplumber
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

def page_count(pdf_path: Path) -> int:
    rc, out, _ = C.run_cmd(["pdfinfo", str(pdf_path)], timeout=60)
    if rc == 0:
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        if m:
            return int(m.group(1))
    return 0


def text_layer_present(pdf_path: Path, pages_to_probe: int = 3) -> bool:
    """Heuristic: run pdftotext on the first few pages and check non-whitespace."""
    rc, out, _ = C.run_cmd(
        ["pdftotext", "-f", "1", "-l", str(pages_to_probe), str(pdf_path), "-"],
        timeout=120,
    )
    if rc != 0:
        return False
    return len(re.sub(r"\s+", "", out)) >= 40


def inventory(input_root: Path) -> dict:
    disc = C.discover_inputs(input_root)
    inv = {"input_dir": str(input_root), "pdfs": [], "case_json": disc["case_json"],
           "task_md": disc["task_md"]}
    for rel in disc["pdfs"]:
        p = input_root / rel
        inv["pdfs"].append({
            "file": rel,
            "abs": str(p),
            "pages": page_count(p),
            "text_layer": text_layer_present(p),
        })
    return inv


# ---------------------------------------------------------------------------
# Low-level extraction: return per-page list of blocks
# ---------------------------------------------------------------------------
# Block shape:
#   {"id", "page", "x0", "y0", "x1", "y1", "text", "type", "col"}
# type is one of text | heading | table | figure | formula | caption | ref

_DUP_IMG_SKIPPED = 0


def _make_blocks_from_fitz(pdf_path: Path, fitz) -> list:
    blocks = []
    global _DUP_IMG_SKIPPED
    try:
        doc = fitz.open(str(pdf_path))
        for pno, page in enumerate(doc, start=1):
            # get_text("blocks") preserves inter-word spacing (the "dict" path
            # returns word-sized spans whose concatenation drops the spaces).
            for bi, b in enumerate(page.get_text("blocks")):
                # b = (x0, y0, x1, y1, text, block_no, block_type)
                if len(b) < 7 or b[6] != 0:
                    continue
                x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], b[4]
                text = (text or "").strip()
                if text:
                    blocks.append({
                        "id": f"U{pno:04d}{bi:03d}", "page": pno,
                        "x0": round(float(x0), 1), "y0": round(float(y0), 1),
                        "x1": round(float(x1), 1), "y1": round(float(y1), 1),
                        "text": text, "type": "text", "col": 0,
                    })
            # images -> figure blocks.  A repeated image placement (the same
            # xref placed at the same rect, e.g. duplicated page content) is
            # recognised only once, so it cannot inflate the figure inventory.
            seen_placements = set()
            try:
                for img in page.get_images(full=True):
                    try:
                        rects = page.get_image_rects(img[0])
                        for r in rects:
                            placement = (round(r.x0, 1), round(r.y0, 1),
                                         round(r.x1, 1), round(r.y1, 1))
                            if placement in seen_placements:
                                _DUP_IMG_SKIPPED += 1
                                continue
                            seen_placements.add(placement)
                            blocks.append({
                                "id": f"IMG{pno:04d}{len(blocks):03d}", "page": pno,
                                "x0": placement[0], "y0": placement[1],
                                "x1": placement[2], "y1": placement[3],
                                "text": "", "type": "figure", "col": 0,
                            })
                    except Exception:
                        pass
            except Exception:
                pass
        doc.close()
    except Exception:
        pass
    return blocks


def _make_blocks_from_pdfplumber(pdf_path: Path, plumber) -> list:
    blocks = []
    try:
        with plumber.open(str(pdf_path)) as pdf:
            for pno, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(use_text_flow=False, keep_blank_chars=False)
                # group words into lines by y
                lines = {}
                for w in words:
                    key = round(w.get("top", 0) / 6.0)
                    lines.setdefault(key, []).append(w)
                for li, (key, ws) in enumerate(sorted(lines.items())):
                    ws = sorted(ws, key=lambda w: w.get("x0", 0))
                    text = " ".join((w.get("text", "") or "") for w in ws)
                    x0 = min((w.get("x0", 0) for w in ws))
                    y0 = min((w.get("top", 0) for w in ws))
                    x1 = max((w.get("x1", 0) for w in ws))
                    y1 = max((w.get("bottom", 0) for w in ws))
                    if text.strip():
                        blocks.append({
                            "id": f"U{pno:04d}{li:03d}", "page": pno,
                            "x0": round(x0, 1), "y0": round(y0, 1),
                            "x1": round(x1, 1), "y1": round(y1, 1),
                            "text": text.strip(), "type": "text", "col": 0,
                        })
    except Exception:
        pass
    return blocks


def _contiguous_range(page_set) -> tuple | None:
    """Return (first, last) when the set is a single contiguous range, else None."""
    if not page_set:
        return None
    pages = sorted(page_set)
    if pages[-1] - pages[0] + 1 == len(pages):
        return pages[0], pages[-1]
    return None


def _parse_page_spec(spec: str) -> set:
    """Parse "1-8", "2,5-9", "3" into a set of 1-based physical page numbers.

    Never raises: malformed tokens are ignored; an empty result means "all
    pages" is communicated by the caller as None.
    """
    out = set()
    for token in re.split(r"[,\s;]+", (spec or "").strip()):
        if not token:
            continue
        m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", token)
        if not m:
            continue
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else start
        if start < 1 or end < start:
            continue
        for page in range(start, min(end, 100000) + 1):
            out.add(page)
    return out


_OVERLAP_REMOVED = 0


def _dedup_overlap_words(words: list) -> list:
    """Drop duplicate words: same text at (nearly) the same page position.

    Duplicated content streams / transparent text overlays emit the same word
    twice at one position.  Only exact-text, high-IoU duplicates are dropped;
    different words (scripts, stacked glyphs) are never touched.  Removed count
    is accumulated in the module-level _OVERLAP_REMOVED for the parse report.
    """
    global _OVERLAP_REMOVED
    if not words:
        return words
    seen = {}
    kept = []
    for w in sorted(words, key=lambda w: (w[1], w[0])):
        key = (int(round(w[0])), int(round(w[1])), str(w[4]).strip())
        duplicate = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                other = seen.get((key[0] + dx, key[1] + dy, key[2]))
                if other is None:
                    continue
                ix = min(w[2], other[2]) - max(w[0], other[0])
                iy = min(w[3], other[3]) - max(w[1], other[1])
                if ix <= 0 or iy <= 0:
                    continue
                area = max(1.0, (w[2] - w[0]) * (w[3] - w[1]))
                oarea = max(1.0, (other[2] - other[0]) * (other[3] - other[1]))
                if (ix * iy) / min(area, oarea) >= 0.8:
                    duplicate = True
                    break
            if duplicate:
                break
        if duplicate:
            _OVERLAP_REMOVED += 1
            continue
        seen[key] = w
        kept.append(w)
    return kept


def _html_unescape(text: str) -> str:
    """Decode XML/HTML entities that pdftotext -bbox escapes in word text."""
    if not text:
        return ""
    try:
        import html
        return html.unescape(text)
    except Exception:  # noqa: BLE001
        return (text.replace("&lt;", "<").replace("&gt;", ">")
                .replace("&amp;", "&").replace("&quot;", '"').replace("&apos;", "'"))


def _parse_bbox_words(pdf_path: Path, page_set=None):
    """Return {page_number: [(x0, y0, x1, y1, text), ...]} from pdftotext -bbox.

    Returns ({pages: {...}}, dims) where dims is {page: (w, h)}.  When page_set
    is given, only those pages are extracted (and only they appear in dims); a
    contiguous range is passed to pdftotext as -f/-l so Poppler skips the rest.
    Duplicate overlapping words (duplicated content streams) are removed once.
    Never raises.
    """
    pages, dims = {}, {}
    try:
        argv = ["pdftotext", "-bbox"]
        prange = _contiguous_range(page_set)
        if prange:
            argv += ["-f", str(prange[0]), "-l", str(prange[1])]
        argv += [str(pdf_path), "-"]
        rc, out, _ = C.run_cmd(argv, timeout=300)
        if rc != 0:
            return pages, dims
        # Each <page> element carries its own width/height; split on it so page
        # boundaries are never guessed from word coordinates.  With -f the
        # first emitted <page> element is physical page `first`, so start the
        # counter there instead of at 1.
        page_chunks = re.split(r"<page width=\"([\d.]+)\" height=\"([\d.]+)\">", out)
        # page_chunks = [preamble, w1, h1, words1, w2, h2, words2, ...]
        pno = 0 if prange is None else prange[0] - 1
        for i in range(1, len(page_chunks), 3):
            pno += 1
            if i + 2 >= len(page_chunks):
                break
            if page_set is not None and pno not in page_set:
                continue
            w, h = float(page_chunks[i]), float(page_chunks[i + 1])
            dims[pno] = (round(w, 1), round(h, 1))
            chunk = page_chunks[i + 2]
            ws = []
            for m in re.finditer(r"<word xMin=\"([\d.]+)\" yMin=\"([\d.]+)\" xMax=\"([\d.]+)\" yMax=\"([\d.]+)\">([^<]*)</word>", chunk):
                # pdftotext XML-escapes & < > inside words; restore the real
                # characters so "<0.5MB" and "& UC Berkeley" stay verbatim.
                ws.append((float(m.group(1)), float(m.group(2)), float(m.group(3)),
                           float(m.group(4)), _html_unescape(m.group(5))))
            if ws:
                pages[pno] = _dedup_overlap_words(ws)
    except Exception:
        pass
    return pages, dims


def _split_line_at_gaps(items: list, gap_pt: float = 18.0, gutter: float | None = None,
                        gutter_gap: float | None = None) -> list:
    """Split a left-to-right sorted line into column segments.

    A segment break happens at a wide horizontal gap (>= gap_pt) or when two
    consecutive words sit on opposite sides of the detected column gutter with
    a gap of at least `gutter_gap`. Requiring that minimum gap keeps a full-width
    title/author line (whose evenly spaced words merely straddle the gutter)
    from being split in half, while still separating the left and right columns
    of a body line even when the gutter is narrower than gap_pt.
    """
    if not items:
        return []
    segments = []
    cur = [items[0]]
    prev = items[0]
    for it in items[1:]:
        gap = it[0] - prev[2]
        split_here = gap >= gap_pt
        if gutter is not None:
            c_prev = (prev[0] + prev[2]) / 2.0
            c_it = (it[0] + it[2]) / 2.0
            cross = (c_prev < gutter) != (c_it < gutter)
            if cross and gap >= (gutter_gap if gutter_gap is not None else 0.0):
                split_here = True
        if split_here:
            segments.append(cur)
            cur = [it]
        else:
            cur.append(it)
        prev = it
    segments.append(cur)
    return segments


def _word_gutter(words: list) -> float | None:
    """Return the two-column gutter x-center for a page's bbox words, or None.

    Same top/bottom projection as _detect_column_split but at the word level, so
    line splitting can use the real gutter before blocks are assembled.

    Full-width rows (title/abstract lines, full-width table rows, and fused
    left+right lines) cross the gutter by construction and only hide it, so
    they are excluded from the projection: only column-width rows vote.
    """
    if len(words) < 40:
        return None
    w_min = min(w[0] for w in words)
    w_max = max(w[2] for w in words)
    width = w_max - w_min
    if width < 380:
        return None
    # Group words into visual rows (same tolerance as _words_to_blocks) so a
    # full-width line can be recognised and dropped before it pollutes the
    # gutter bins of one page half.
    heights = sorted((w[3] - w[1]) for w in words if w[3] > w[1])
    med_h = heights[len(heights) // 2] if heights else 10.0
    tol = max(med_h * 0.6, 3.0)
    rows = {}
    for w in sorted(words, key=lambda w: (w[1], w[0])):
        placed = False
        for key in rows:
            if abs(key - (w[1] + w[3]) / 2) <= tol:
                rows[key].append(w)
                placed = True
                break
        if not placed:
            rows[(w[1] + w[3]) / 2] = [w]
    row_words = []
    for key in sorted(rows):
        ws = sorted(rows[key], key=lambda w: w[0])
        span = max(w[2] for w in ws) - min(w[0] for w in ws)
        if span > 0.62 * width:
            continue  # full-width line: cannot indicate the gutter
        row_words.extend(ws)
    if len(row_words) < 20:
        return None
    y_min = min(w[1] for w in words)
    y_max = max(w[3] for w in words)
    y_mid = (y_min + y_max) / 2.0
    top_h = max(1.0, y_mid - y_min)
    bot_h = max(1.0, y_max - y_mid)
    n = int(width) + 1
    top = [0.0] * n
    bot = [0.0] * n
    for w in row_words:
        x0, y0, x1, y1 = w[0], w[1], w[2], w[3]
        lo = int(x0 - w_min)
        hi = int(math.ceil(x1 - w_min))
        if hi <= lo:
            continue
        dy_top = max(0.0, min(y1, y_mid) - max(y0, y_min))
        dy_bot = max(0.0, min(y1, y_max) - max(y0, y_mid))
        for i in range(max(0, lo), min(n, hi)):
            top[i] += dy_top
            bot[i] += dy_bot
    worst = [0.0] * n
    for i in range(n):
        worst[i] = max(min(1.0, top[i] / top_h), min(1.0, bot[i] / bot_h))
    lo_band = int(n * 0.15)
    hi_band = int(n * 0.85)
    candidates = []
    i = lo_band
    while i < hi_band:
        if worst[i] < 0.28:
            j = i
            while j + 1 < hi_band and worst[j + 1] < 0.28:
                j += 1
            if j - i + 1 >= 8:
                candidates.append((sum(worst[i: j + 1]) / (j - i + 1), i, j))
            i = j + 1
        else:
            i += 1
    if not candidates:
        return None
    # A sparse column (a right column holding only a handful of lines, e.g. a
    # short Results column or the last reference entries) is white in the
    # opposite half, so its interior merges with the true gutter band into one
    # wide white band whose *centre* falls inside the sparse column (synthetic
    # selftest page 1, faster-rcnn reference page 14).  Instead of trusting the
    # band centre, scan every split position inside every band and keep the one
    # that best balances the word mass: the true gutter leaves a populated
    # column on each side, while a split inside one column leaves only a small
    # residue on its sparse side.  The surrounding window's whiteness is the
    # tie-breaker.
    #
    # Both sides must also carry real column lines: at least two rows of >= 4
    # words each spanning >= 60pt vertically.  A row sitting entirely on one
    # side votes for that side; a fused left+right row votes for both when the
    # split falls in its wide (>= 8pt) internal gap.  Continuous full-width
    # lines (single-column body text, gpt3 page 1) and centred metadata pairs
    # vote for nothing, so a metadata grid cannot fake a two-column page while
    # a genuinely sparse column still qualifies.
    from bisect import bisect_left, bisect_right
    starts = sorted(w[0] for w in words)
    ends = sorted(w[2] for w in words)
    best = None  # (balance, -window_avg, split)
    for _avg, gi, gj in candidates:
        for i in range(gi, gj + 1):
            split = w_min + i + 0.5
            left = bisect_right(ends, split)
            right = len(starts) - bisect_left(starts, split)
            if left < 10 or right < 10:
                continue
            l_ys, r_ys = [], []
            for key, ws in rows.items():
                left_w = [w for w in ws if w[2] <= split]
                right_w = [w for w in ws if w[0] >= split]
                if left_w and right_w:
                    # Fused left+right row: vote only when the split falls in
                    # the gap between its *consecutive* last-left and
                    # first-right words — a continuous full-width line leaves
                    # no such gap and votes for nothing.
                    a = max(left_w, key=lambda w: w[2])
                    c = min(right_w, key=lambda w: w[0])
                    if a[2] <= split <= c[0] and c[0] - a[2] >= 8.0:
                        if len(left_w) >= 4:
                            l_ys.append(key)
                        if len(right_w) >= 4:
                            r_ys.append(key)
                elif left_w and len(left_w) >= 4:
                    l_ys.append(key)
                elif right_w and len(right_w) >= 4:
                    r_ys.append(key)
            if len(l_ys) < 2 or len(r_ys) < 2:
                continue
            if (max(l_ys) - min(l_ys)) < 60.0 or (max(r_ys) - min(r_ys)) < 60.0:
                continue
            balance = min(left, right)
            w0 = max(gi, i - 4)
            w1 = min(gj, i + 4)
            window_avg = sum(worst[w0:w1 + 1]) / (w1 - w0 + 1)
            key = (balance, -window_avg)
            if best is None or key > best[0]:
                best = (key, split)
    if best:
        return best[1]
    return None


def _split_caption_segments(items: list) -> list:
    """Split a fused line at a mid-line caption start or a hyphenated splice.

    On a mixed-layout first page the column gutter can be narrower than the
    ordinary gap threshold, so the right column's caption fuses with the left
    column's body ("...only need Figure 1: Our reparametriza-").  A caption
    start sits at a clearly wide gap (>= 8pt) while a body cross-reference
    ("...as shown in Figure 3.") keeps ordinary word spacing (~3pt), so the
    gap is the discriminator.  The run after the break must read like a real
    caption: label word + number + at least one following word.  A wide-gap
    splice whose left word ends in a hyphen and whose right word starts
    lowercase ("...in ad- tion. We only train ...") is the same column
    fusion on a wrapped caption line and splits the same way.
    """
    out = []
    start = 0
    for i in range(1, len(items) - 2):
        prev, cur = items[i - 1], items[i]
        gap = cur[0] - prev[2]
        if gap < 8.0:
            continue
        split_here = False
        label = cur[4].strip().rstrip(".:,;")
        num = items[i + 1][4].strip()
        if (re.match(r"^(?:Fig(?:ure)?|Table)$", label, re.I)
                and re.match(r"^\d", num)
                and any(w[4].strip() for w in items[i + 2:])):
            split_here = True
        elif prev[4].rstrip().endswith("-") and cur[4][:1].islower():
            split_here = True
        if split_here:
            out.append(items[start:i])
            start = i
    out.append(items[start:])
    return out


def _words_to_blocks(page: int, words: list, gutter: float | None = None) -> list:
    """Group bbox words into line blocks, splitting two-column lines at gutters."""
    # Group by y-center; use a tolerance derived from the median word height.
    heights = sorted((w[3] - w[1]) for w in words if w[3] > w[1])
    med_h = heights[len(heights) // 2] if heights else 10.0
    tol = med_h * 0.6
    tol = max(tol, 3.0)
    # Rotated margin rails (arXiv's vertical side rail) are very tall, narrow
    # words whose y-centre still lands inside a body line's tolerance band, so
    # they fuse into the line ("Dec of networks ...").  Split such words off
    # into their own blocks first; _mark_side_rails can then classify them.
    page_x0 = min((w[0] for w in words), default=0.0)
    page_x1 = max((w[2] for w in words), default=0.0)
    body, rail = [], []
    for w in words:
        h = w[3] - w[1]
        narrow = (w[2] - w[0]) <= 40
        # Real vertical side-rail words are rotated glyphs: at least 12pt tall
        # (normally 20-60pt).  The bare 2x-median test misfires on pages whose
        # median height is dragged down by tiny figure labels (faster-rcnn
        # p12/13: median ~2.1pt), where ordinary 10pt caption/body words at the
        # page edge then split off as "rails" and shred full-width caption
        # lines into fragments.
        tall = h >= med_h * 2.0 and h >= 12.0
        left_edge = w[0] <= page_x0 + 6 and w[0] < 45
        right_edge = w[2] >= page_x1 - 5 and w[2] > 500
        if tall and narrow and (left_edge or right_edge):
            rail.append(w)
        else:
            body.append(w)
    rows = {}
    for w in sorted(body, key=lambda w: (w[1], w[0])):
        placed = False
        for key in rows:
            if abs(key - (w[1] + w[3]) / 2) <= tol:
                rows[key].append(w)
                placed = True
                break
        if not placed:
            rows[(w[1] + w[3]) / 2] = [w]
    # Median inter-word gap of the page; the gutter break must be clearly wider
    # than ordinary spacing so full-width title/author lines are not bisected.
    gaps = []
    for key in rows:
        ws = sorted(rows[key], key=lambda w: w[0])
        for i in range(len(ws) - 1):
            g = ws[i + 1][0] - ws[i][2]
            if 0 < g < 15:
                gaps.append(g)
    med_gap = sorted(gaps)[len(gaps) // 2] if gaps else 5.0
    gutter_gap = max(7.0, med_gap * 1.6)

    blocks = []
    for key in sorted(rows):
        items = sorted(rows[key], key=lambda w: (w[0], w[1]))
        for seg in _split_line_at_gaps(items, gap_pt=15.0, gutter=gutter,
                                       gutter_gap=gutter_gap):
            for sub in _split_caption_segments(seg):
                if not sub:
                    continue
                text = " ".join(s[4] for s in sub)
                if not text.strip():
                    continue
                blocks.append({
                    "id": "", "page": page,
                    "x0": round(min(s[0] for s in sub), 1), "y0": round(min(s[1] for s in sub), 1),
                    "x1": round(max(s[2] for s in sub), 1), "y1": round(max(s[3] for s in sub), 1),
                    "text": text.strip(), "type": "text", "col": 0,
                })
    for w in rail:
        blocks.append({
            "id": "", "page": page,
            "x0": round(w[0], 1), "y0": round(w[1], 1),
            "x1": round(w[2], 1), "y1": round(w[3], 1),
            "text": str(w[4]).strip(), "type": "text", "col": 0,
        })
    blocks.sort(key=lambda b: (b["y0"], b["x0"]))
    for i, b in enumerate(blocks):
        b["id"] = f"U{page:04d}{i:03d}"
    return blocks


def _make_blocks_from_pdftotext_bbox(pdf_path: Path, page_set=None) -> list:
    pages, _ = _parse_bbox_words(pdf_path, page_set)
    blocks = []
    for page in sorted(pages):
        blocks.extend(_words_to_blocks(page, pages[page], _word_gutter(pages[page])))
    return blocks


def _make_blocks_from_pdftotext_layout(pdf_path: Path) -> list:
    blocks = []
    try:
        rc, out, _ = C.run_cmd(["pdftotext", "-layout", str(pdf_path), "-"], timeout=300)
        if rc != 0:
            return blocks
        pages = out.split("\f")
        for pno, page in enumerate(pages, start=1):
            y = 0
            for line in page.splitlines():
                if line.strip():
                    blocks.append({
                        "id": f"U{pno:04d}{y:03d}", "page": pno,
                        "x0": 0, "y0": y, "x1": 0, "y1": y + 12,
                        "text": line.strip(), "type": "text", "col": 0,
                    })
                y += 12
    except Exception:
        pass
    return blocks


_LAST_TEXT_BACKEND = "unavailable"


def extract_blocks(pdf_path: Path, page_set=None) -> list:
    """Prefer word-coordinate blocks; native libraries are a fallback only.

    Native page dictionaries can merge columns, table cells and footnotes into
    large lines.  The Poppler bbox path preserves word geometry and has passed
    the column/table/formula regressions, so installing an optional library must
    never silently lower extraction quality.  page_set (1-based physical pages)
    restricts extraction to the parsing budget; None parses every page.
    """
    global _LAST_TEXT_BACKEND
    blocks = _make_blocks_from_pdftotext_bbox(pdf_path, page_set)
    if blocks:
        _LAST_TEXT_BACKEND = "pdftotext-bbox"
        return blocks
    blocks = _make_blocks_from_pdftotext_layout(pdf_path)
    if blocks:
        _LAST_TEXT_BACKEND = "pdftotext-layout"
        return blocks
    if not _fallback_only():
        fitz = _try_import_fitz()
        if fitz:
            blocks = _make_blocks_from_fitz(pdf_path, fitz)
            if page_set is not None:
                blocks = [b for b in blocks if b["page"] in page_set]
            if any(str(b.get("text", "")).strip() for b in blocks):
                _LAST_TEXT_BACKEND = "pymupdf-fallback"
                return blocks
        plumber = _try_import_pdfplumber()
        if plumber:
            blocks = _make_blocks_from_pdfplumber(pdf_path, plumber)
            if page_set is not None:
                blocks = [b for b in blocks if b["page"] in page_set]
            if any(str(b.get("text", "")).strip() for b in blocks):
                _LAST_TEXT_BACKEND = "pdfplumber-fallback"
                return blocks
    _LAST_TEXT_BACKEND = "unavailable"
    return []


def get_page_dims(pdf_path: Path, page_set=None) -> dict:
    """Return {page_number: (width_pt, height_pt)} for every (in-scope) page.

    Prefers PyMuPDF; falls back to the per-page <page width height> attributes
    emitted by `pdftotext -bbox`, and finally to `pdfinfo`'s single Page size
    applied to every page. Chrome/column detection depends on these numbers, so
    the fallback must work without PyMuPDF.  page_set restricts the returned
    pages to the parsing budget (dims are still keyed by physical page number).
    """
    dims = {}
    fitz = _try_import_fitz()
    if fitz:
        try:
            doc = fitz.open(str(pdf_path))
            for pno, page in enumerate(doc, start=1):
                if page_set is not None and pno not in page_set:
                    continue
                r = page.rect
                dims[pno] = (round(r.width, 1), round(r.height, 1))
            doc.close()
            if dims:
                return dims
        except Exception:
            pass

    # bbox fallback: per-page dimensions are authoritative (reuses the cached
    # extraction shape and the page-scope -f/-l shortcut).
    bbox_pages, bbox_dims = _parse_bbox_words(pdf_path, page_set)
    if bbox_dims:
        return bbox_dims
    if bbox_pages:
        # Even without <page> elements, word bboxes bound each parsed page.
        for page in sorted(bbox_pages):
            ws = bbox_pages[page]
            dims[page] = (round(max(w[2] for w in ws), 1), round(max(w[3] for w in ws), 1))

    # pdfinfo fallback: one size for the whole document.
    rc, out, _ = C.run_cmd(["pdfinfo", str(pdf_path)], timeout=60)
    if rc == 0:
        m = re.search(r"^Page size:\s+([\d.]+)\s*x\s*([\d.]+)", out, re.M)
        if m:
            w, h = round(float(m.group(1)), 1), round(float(m.group(2)), 1)
            pages = page_count(pdf_path)
            scope = page_set if page_set is not None else range(1, pages + 1)
            for pno in scope:
                dims[pno] = (w, h)
    return dims


# ---------------------------------------------------------------------------
# Page chrome detection: headers / footers / page numbers / footnotes
# ---------------------------------------------------------------------------

def _norm_chrome(s: str) -> str:
    return C.normalize_quote(s).strip()


def _mark_side_rails(blocks: list, page_dims: dict) -> int:
    """Mark a narrow vertical margin strip (e.g. arXiv's rotated side rail) as
    chrome so it cannot masquerade as a second column on an otherwise
    single-column first page.

    The rail is a set of narrow blocks (span <= 40pt) sitting flush against the
    left or right paper edge, spanning a substantial vertical extent, with a
    clear horizontal gap (>= 30pt) to the main text.  Only such a strip is
    marked; ordinary narrow blocks (headings, equation numbers) never qualify
    because they neither hug the paper edge nor form a tall vertical stack.
    """
    marks = 0
    for page in sorted({b["page"] for b in blocks}):
        w, _h = page_dims.get(page, (0, 0))
        if w <= 0:
            continue
        page_blocks = [b for b in blocks if b["page"] == page]
        for side in ("left", "right"):
            if side == "left":
                strip = [b for b in page_blocks
                         if b.get("type") == "text" and not b.get("chrome")
                         and b["x1"] <= w * 0.08 and (b["x1"] - b["x0"]) <= 40]
            else:
                strip = [b for b in page_blocks
                         if b.get("type") == "text" and not b.get("chrome")
                         and b["x0"] >= w * 0.92 and (b["x1"] - b["x0"]) <= 40]
            if len(strip) < 2:
                continue
            y0 = min(b["y0"] for b in strip)
            y1 = max(b["y1"] for b in strip)
            if y1 - y0 < 60:  # must be a tall strip, not a single stray label
                continue
            others = [b for b in page_blocks if b not in strip
                      and b.get("type") in ("text", "figure") and b["x1"] > b["x0"]]
            if len(others) < 3:
                continue
            if side == "left":
                gap = min(b["x0"] for b in others) - max(b["x1"] for b in strip)
                flush = all(b["x0"] <= w * 0.035 for b in strip)
            else:
                gap = min(b["x0"] for b in strip) - max(b["x1"] for b in others)
                flush = all(b["x1"] >= w * 0.965 for b in strip)
            # A strip that is flush against the paper edge is allowed a smaller
            # gap to the text column (arXiv rails can sit ~14pt from the text).
            # When the text column genuinely starts flush at the same x as the
            # rail ends (arXiv v3/NIPS-style pages put body text at x≈36 while
            # the rotated rail ends at x≈36.3), the rail may even abut it; that
            # is only accepted when the strip is dominated by tall, narrow
            # vertical-text runs (>= 30pt tall at <= 40pt wide), which ordinary
            # horizontal text lines never are.
            tall_narrow = sum(1 for b in strip if (b["y1"] - b["y0"]) >= 30.0)
            ok_gap = gap >= 30 or (flush and (gap >= 10
                                              or (gap >= -6 and tall_narrow >= 2)))
            if not ok_gap:
                continue
            for b in strip:
                b["chrome"] = "side_rail"
                marks += 1
    return marks


def mark_chrome(blocks: list, page_dims: dict, margin_ratio: float = 0.08,
                repeat_min: int = 2) -> dict:
    """Mark recurring top/bottom matter as header/footer/page_number/footnote.

    Returns counts; mutates each block by adding a "chrome" field.  The
    header/footer rule is parameterised: only text whose block sits inside the
    outer `margin_ratio` band of the page height (default 8%: top y1 <= 0.08*h,
    bottom y0 >= 0.92*h) AND whose normalised text repeats on at least
    `repeat_min` distinct pages (default 2) is marked header/footer.  A lone
    short digit/roman numeral in the bottom band is a page number; short blocks
    in the lower band that start with a footnote marker are footnotes.

    Marking is non-destructive: blocks keep their page, text and coordinates;
    they are only excluded from the body-text dump and listed in
    extracted_chrome.md, so nothing is silently deleted.

    Runs after semantic classification, so section headings (type heading) and
    reference entries (type ref) are structurally excluded from the footnote
    test — a numbered heading at the bottom of a page is a heading, never a
    footnote.
    """
    margin_ratio = max(0.0, min(float(margin_ratio), 0.49))
    repeat_min = max(1, int(repeat_min))
    pages = sorted({b["page"] for b in blocks})
    top, bottom = {}, {}
    for idx, b in enumerate(blocks):
        w, h = page_dims.get(b["page"], (0, 0))
        if h <= 0 or b.get("chrome"):
            continue
        t = _norm_chrome(b["text"])
        if not t or b["type"] not in ("text", "heading", "caption", "formula", "ref"):
            continue
        if b["y1"] <= h * margin_ratio:
            top.setdefault(t, []).append(idx)
        elif b["y0"] >= h * (1.0 - margin_ratio):
            bottom.setdefault(t, []).append(idx)

    kinds = {}
    for zone, kind in ((top, "header"), (bottom, "footer")):
        for txt, idxs in zone.items():
            if len({blocks[i]["page"] for i in idxs}) >= repeat_min:
                for i in idxs:
                    kinds[i] = kind

    # standalone page numbers in the bottom band
    for idx, b in enumerate(blocks):
        if idx in kinds:
            continue
        _, h = page_dims.get(b["page"], (0, 0))
        # Judge the block centre, not its top edge: a bottom page number can sit
        # a few points above the 8% band boundary (this paper: y0=724.4 vs
        # 0.92*792=728.6) and would otherwise leak into the body-text dump.
        cy = (b["y0"] + b["y1"]) / 2.0
        if h <= 0 or cy < h * (1.0 - margin_ratio):
            continue
        if re.fullmatch(r"[0-9]{1,4}|[ivxlcdmIVXLCDM]{1,6}", b["text"].strip()):
            kinds[idx] = "page_number"

    # standalone page numbers in the top band: a lone short digit that equals
    # the physical page number (arXiv v3/NIPS papers put "1", "2", ... in the
    # top corner; different digits per page defeat the header-repeat rule).
    for idx, b in enumerate(blocks):
        if idx in kinds:
            continue
        _, h = page_dims.get(b["page"], (0, 0))
        if h <= 0 or b["y1"] > h * margin_ratio:
            continue
        t = b["text"].strip()
        if re.fullmatch(r"[0-9]{1,4}", t) and t == str(b["page"]):
            kinds[idx] = "page_number"

    # A centred bottom page number can sit well above the 8% band when the PDF
    # has an unusually tall bottom margin (WGAN: y0=689 of a 792pt page, ~12.5%
    # from the bottom).  Requiring the text to equal the physical page number
    # and the block to be horizontally centred keeps this from eating centred
    # equation numbers or numeric list fragments.
    for idx, b in enumerate(blocks):
        if idx in kinds:
            continue
        w, h = page_dims.get(b["page"], (0, 0))
        if h <= 0 or w <= 0:
            continue
        cy = (b["y0"] + b["y1"]) / 2.0
        if cy < h * 0.80:
            continue
        t = b["text"].strip()
        if not re.fullmatch(r"[0-9]{1,4}", t) or t != str(b["page"]):
            continue
        cx = (b["x0"] + b["x1"]) / 2.0
        if abs(cx - w / 2.0) > 0.15 * w:
            continue
        kinds[idx] = "page_number"

    # footnotes: lower band, short, footnote marker.  Blocks already classified
    # as headings/references/captions/formulas cannot be footnotes.
    for idx, b in enumerate(blocks):
        if idx in kinds:
            continue
        w, h = page_dims.get(b["page"], (0, 0))
        if h <= 0 or b["type"] != "text" or b.get("chrome"):
            continue
        t = b["text"].strip()
        if b["y0"] >= h * 0.80 and len(t) < 400 and _is_footnote_marker_start(t):
            kinds[idx] = "footnote"

    # A wrapped footnote continuation normally has no second marker.  Attach
    # immediately following, vertically contiguous lines in the same column;
    # otherwise the first line is removed while the rest leaks into the body.
    for idx in sorted([i for i, k in kinds.items() if k == "footnote"],
                      key=lambda i: (blocks[i]["page"], blocks[i]["y0"])):
        current = blocks[idx]
        for j, candidate in enumerate(blocks):
            if j in kinds or candidate["page"] != current["page"] or candidate["type"] != "text":
                continue
            if candidate.get("chrome"):
                continue
            _, h = page_dims.get(candidate["page"], (0, 0))
            if h <= 0 or candidate["y0"] < h * 0.80 or candidate["y0"] >= h * 0.98:
                continue
            vertical_gap = candidate["y0"] - current["y1"]
            same_column = (abs(candidate["x0"] - current["x0"]) <= 24
                           or (candidate["x0"] >= current["x0"] - 4
                               and candidate["x1"] <= current["x1"] + 30))
            if -2 <= vertical_gap <= 8 and same_column:
                kinds[j] = "footnote"
                current = candidate

    counts = {"header": 0, "footer": 0, "page_number": 0, "footnote": 0}
    for idx, kind in kinds.items():
        blocks[idx]["chrome"] = kind
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _is_footnote_marker_start(text: str) -> bool:
    """True when a block starts like a footnote, not like body text.

    ``[n]`` markers followed directly by a comma/period/semicolon are citation
    continuations of a body sentence ("[10], consuming ..." / "[37]. We used
    ..."), not footnote markers.
    """
    t = text.strip()
    if re.match(r"^(\*{1,3}|∗|†|‡|¶|§)\s", t):
        return True
    if re.match(r"^[0-9]{1,2}[\)\.\s]", t):
        return True
    m = re.match(r"^\[[0-9]+\]", t)
    if m:
        rest = t[m.end():]
        if rest[:1] in (",", ".", ";", ")"):
            return False
        return True
    return False


def _mark_figure_labels(blocks: list) -> int:
    """Mark short axis-tick/legend fragments right above a Figure caption as
    chrome so they stop interleaving into the body reading order.

    On a page whose figure sits beside the text column (arXiv v1 first page),
    the graphic's labels ("20", "(%)", "training", "iter. (1e4)", ...) are
    ordinary short blocks that y-sorting splices into the prose.  A fragment
    qualifies when it is short, lacks sentence punctuation, starts with a
    lowercase letter/digit/symbol (body prose lines start with capitals and
    run much longer), overlaps the caption horizontally and sits within 120pt
    above it.  The verbatim text is preserved in extracted_chrome.md.
    """
    marks = 0
    fig_captions = [b for b in blocks
                    if b.get("type") == "caption" and not b.get("chrome")
                    and re.match(r"^(?:Fig(?:ure)?\.?\s*[1-9]\d*|图\s*[1-9]\d*)",
                                 b.get("text", "").strip(), re.I)]
    for cap in fig_captions:
        for b in blocks:
            if b is cap or b["page"] != cap["page"] or b.get("chrome") or b["type"] != "text":
                continue
            text = b["text"].strip()
            if not text or len(text) > 30 or len(text.split()) > 8:
                continue
            if re.search(r"[.!?。！？]$", text):
                continue
            if text[0].isupper():
                continue
            # Above the caption, close to it, horizontally overlapping.
            if not (b["y1"] <= cap["y0"] + 4 and 0 < cap["y0"] - b["y0"] <= 120):
                continue
            if min(b["x1"], cap["x1"]) - max(b["x0"], cap["x0"]) <= 0:
                continue
            b["chrome"] = "figure_label"
            marks += 1
    return marks


# ---------------------------------------------------------------------------
# Column detection and reading-order correction
# ---------------------------------------------------------------------------

def _detect_column_split(blocks: list, page: int) -> float | None:
    """Return the gutter x-center for a two-column page, or None if single-column.

    Projection method on top/bottom halves: project each narrow body block's
    [x0,x1] interval onto the x-axis and accumulate its vertical extent in the
    top and bottom half of the page separately. The column gutter is a narrow
    horizontal band that is white in *both* halves — full-width title/metadata
    lines cross it for only one line each, while a sparsely filled right column
    is white only in the bottom half. This fixes the old centre-gap heuristic,
    which centred author/date metadata could misplace and thus interleave the
    two columns.
    """
    page_blocks = [b for b in blocks if b["page"] == page
                   and b["type"] in ("text", "heading", "formula")
                   and b["x1"] > b["x0"] and not b.get("chrome")]
    if len(page_blocks) < 6:
        return None
    w_min = min(b["x0"] for b in page_blocks)
    w_max = max(b["x1"] for b in page_blocks)
    width = w_max - w_min
    if width < 380:  # page too narrow for two meaningful columns (pt)
        return None
    # Full-width lines (title/authors/abstract, wide table rows, fused
    # left+right blocks) cross the gutter by construction: they can only hide
    # it, so they do not vote in the projection.
    narrow = [b for b in page_blocks if (b["x1"] - b["x0"]) <= 0.62 * width]
    if len(narrow) < 6:
        return None
    page_blocks = narrow
    y_min = min(b["y0"] for b in page_blocks)
    y_max = max(b["y1"] for b in page_blocks)
    y_mid = (y_min + y_max) / 2.0
    top_h = max(1.0, y_mid - y_min)
    bot_h = max(1.0, y_max - y_mid)

    # 1pt bins over the text width; track vertical extent in each half.
    n = int(width) + 1
    top = [0.0] * n
    bot = [0.0] * n
    for b in page_blocks:
        lo = int(b["x0"] - w_min)
        hi = int(math.ceil(b["x1"] - w_min))
        if hi <= lo or lo >= n or hi <= 0:
            continue
        dy_top = max(0.0, min(b["y1"], y_mid) - max(b["y0"], y_min))
        dy_bot = max(0.0, min(b["y1"], y_max) - max(b["y0"], y_mid))
        for i in range(max(0, lo), min(n, hi)):
            top[i] += dy_top
            bot[i] += dy_bot
    # "worst" = the larger of the two halves' coverage fractions. A bin counts
    # as gutter only if it is white in both halves.
    worst = [0.0] * n
    for i in range(n):
        worst[i] = max(min(1.0, top[i] / top_h), min(1.0, bot[i] / bot_h))

    lo_band = int(n * 0.15)
    hi_band = int(n * 0.85)
    candidates = []
    i = lo_band
    while i < hi_band:
        if worst[i] < 0.28:
            j = i
            while j + 1 < hi_band and worst[j + 1] < 0.28:
                j += 1
            if j - i + 1 >= 8:
                avg = sum(worst[i: j + 1]) / (j - i + 1)
                candidates.append((avg, i, j))
            i = j + 1
        else:
            i += 1
    if not candidates:
        return None
    # Same in-band balance scan as _word_gutter: a sparse right column is white
    # in the bottom half and merges with the true gutter band, whose centre
    # would fall inside the sparse column.  The split that leaves the most
    # blocks on its weaker side wins; the true gutter splits the page into two
    # populated columns.
    starts = sorted(b["x0"] for b in page_blocks)
    ends = sorted(b["x1"] for b in page_blocks)
    from bisect import bisect_left, bisect_right
    # A split is only a column gutter when BOTH sides carry real column lines:
    # at least two substantial (>= 4 words) blocks each spanning >= 60pt of
    # vertical extent.  This keeps centred author/affiliation metadata (gpt3
    # page 1) and table cell grids (gpt3 appendix pages, whose cells are short
    # fragments inside a full-width table) from faking a two-column layout,
    # while a genuinely sparse body column (the synthetic fixture's right
    # column, faster-rcnn's last reference entries) still qualifies.
    best = None  # (balance, -window_avg, split)
    for _avg, gi, gj in candidates:
        for i in range(gi, gj + 1):
            split = w_min + i + 0.5
            left = bisect_right(ends, split)
            right = len(starts) - bisect_left(starts, split)
            if left < 3 or right < 3:
                continue
            l_ys, r_ys = [], []
            for b in page_blocks:
                if len(b["text"].split()) < 4:
                    continue
                if b["x1"] <= split:
                    l_ys.append(b["y0"])
                elif b["x0"] >= split:
                    r_ys.append(b["y0"])
            if len(l_ys) < 2 or len(r_ys) < 2:
                continue
            if (max(l_ys) - min(l_ys)) < 60.0 or (max(r_ys) - min(r_ys)) < 60.0:
                continue
            balance = min(left, right)
            w0 = max(gi, i - 4)
            w1 = min(gj, i + 4)
            window_avg = sum(worst[w0:w1 + 1]) / (w1 - w0 + 1)
            key = (balance, -window_avg)
            if best is None or key > best[0]:
                best = (key, split)
    if best:
        return best[1]
    return None


def assign_columns(blocks: list) -> list:
    """Assign col index and sort in reading order (column-major)."""
    pages = sorted({b["page"] for b in blocks})
    ordered = []
    for page in pages:
        page_blocks = [b for b in blocks if b["page"] == page]
        split = _detect_column_split(page_blocks, page)
        xs = [b for b in page_blocks if b["x1"] > b["x0"]]
        width = (max(b["x1"] for b in xs) - min(b["x0"] for b in xs)) if xs else 0
        # Centered labels such as "Abstract" do not physically straddle the
        # gutter, but belong to the full-width front-matter band above both
        # columns.  Infer that band from substantial narrow left/right lines.
        body_start = None
        if split is not None:
            body_lines = []
            for b in page_blocks:
                # Short lines matter here: a section heading near the top of
                # the right column ("2 Methods") must be able to advance
                # body_start so it is NOT pushed into the top flow above the
                # left column's body.  Only keep the tiny fragments (lone
                # equation numbers like "(1)") out.
                if b.get("chrome") or b["x1"] <= b["x0"] or len(b.get("text", "")) < 5:
                    continue
                if width and (b["x1"] - b["x0"]) > 0.55 * width:
                    continue
                if b["x0"] < split < b["x1"]:
                    continue
                body_lines.append(b["y0"])
            if body_lines:
                body_start = min(body_lines)
        # Front-matter band: everything above the Abstract heading (title,
        # author names, affiliation, e-mail) belongs to the top flow even when
        # part of it sits to the right of the gutter (arXiv v1 stacks
        # "Shaoqing Ren / Jian Sun" in the top-right corner).  Without this,
        # those author names drop into the right column and interleave into
        # the body after the whole left column is dumped.
        abstract_top = None
        for b in page_blocks:
            if not b.get("chrome") and re.match(
                    r"^Abstract(?:\s*$|\s*[:.\u2014\u2013\-])", b.get("text", "").strip(), re.IGNORECASE):
                abstract_top = b["y0"]
                break
        for b in page_blocks:
            span = b["x1"] - b["x0"]
            if abstract_top is not None and b["y1"] <= abstract_top + 2:
                b["col"] = 0
            elif body_start is not None and b["y1"] <= body_start + 2:
                b["col"] = 0
            elif width > 0 and span > 0.55 * width:
                # Full-width block (title/authors/wide table): sort with the
                # left column by its y position, not pushed to the right column.
                b["col"] = 0
            elif split is not None and b["x0"] < split < b["x1"]:
                # Narrow block that still straddles the gutter (centred title
                # metadata such as authors/date): keep it in the top flow.
                b["col"] = 0
            elif split is not None:
                c = (b["x0"] + b["x1"]) / 2
                b["col"] = 0 if c <= split else 1
            else:
                b["col"] = 0
        # Reading order: column-major, then top-to-bottom; figures/captions
        # interleave by their top position within the same column.
        page_blocks.sort(key=lambda b: (b["col"], b["y0"], b["x0"]))
        ordered.extend(page_blocks)
    return ordered


# ---------------------------------------------------------------------------
# Semantic classification
# ---------------------------------------------------------------------------

_HEADING_RE = re.compile(
    # Numbered section headings ("1 Introduction", "2.3 Methods"), but NOT a
    # decimal value that merely starts a wrapped prose line ("0.97 accuracy").
    r"^(?!0\.\d)\d+(\.\d+)*[\.\)]?\s+\S|"
    r"^(?:Abstract|Introduction|Background|Methods?|Materials?|Results?|"
    r"Discussion|Conclusion|Conclusions|References?|Acknowledgments?|"
    r"Appendix|Supplementary|Related Works?|"
    r"摘要|引言|方法|结果|讨论|结论|参考文献|致谢|附录)\s*$",
    re.IGNORECASE,
)

# Lettered appendix headings ("A Details of Common Crawl Filtering",
# "F Additional Samples from GPT-3").  The first title word is capitalised
# and 1..11 further words (lowercase function words and digits/hyphens are
# fine) follow; the classifier additionally requires two-plus capitalised
# title words and a larger-than-body font, so TOC listings and sentences
# like "A New York Times article" never qualify.
_APPENDIX_HEADING_RE = re.compile(
    r"^[A-H]\s+[A-Z][A-Za-z]*(?:[-'’][A-Za-z]+)*(?:\s+[A-Za-z0-9][A-Za-z0-9'’\-]*){0,11}$"
)

# Caption numbers may be dotted ("Table 6.2") or appendix-lettered
# ("Table C.1", "Figure G.20").
_CAP_NUM_RE = r"(?:[A-Z]\.)?\d+"

_CAPTION_RE = re.compile(
    r"^(Fig(?:ure)?\.?\s*(?:[A-Z]\.)?[1-9]\d*|图\s*[1-9]\d*|"
    r"Table\s+(?:[A-Z]\.)?[1-9]\d*|表\s*[1-9]\d*|"
    r"Scheme\s+[1-9]\d*|Algorithm\s+[1-9]\d*|Equation\s*[1-9]\d*)",
    re.IGNORECASE,
)

_REF_MARKER_RE = re.compile(
    r"^\[\d+(?:\s*[-,]\s*\d+)*\]|^\[[A-Z][A-Za-z0-9+.\- ]{0,40}\]"
    r"|^\d{1,3}\.\s"
)


def _collapse_letterspacing(text: str) -> str:
    """Join isolated single-letter chains produced by letterspaced display type.

    arXiv display type set with wide letter spacing extracts as "L O RA:",
    "A BSTRACT", "L AN -".  Join each isolated capital letter to the word it
    introduces (L O RA: -> LORA:, L OW -> LOW, -R ANK -> -RANK, A B -> AB),
    repeatedly until stable.  This is applied ONLY to display-type candidates
    (title lines, appendix/reference headings, the Abstract heading), never to
    body prose, so ordinary word pairs such as "A Large" are unaffected.
    """
    prev = None
    while prev != text:
        prev = text
        # Three-part chain: "L O RA:" -> "LORA:" (isolated letters + word).
        text = re.sub(r"(?<![A-Za-z])([A-Z]) ([A-Z]) ([A-Z][A-Za-z0-9]*)", r"\1\2\3", text)
        # Isolated letter + word: "L OW", "A DAPTATION", "-R ANK" -> joined.
        text = re.sub(r"(?<![A-Za-z])([A-Z]) ([A-Z][A-Za-z0-9]*)", r"\1\2", text)
        # Trailing pair of isolated letters: "A B" at a line end -> "AB".
        text = re.sub(r"(?<![A-Za-z])([A-Z]) ([A-Z])(?![A-Za-z])", r"\1\2", text)
        # Space before a hyphen belongs to the previous word: "LOW -RANK",
        # "LAN -" -> "LOW-RANK", "LAN-".
        text = re.sub(r"(?<=[A-Za-z])\s+-(?=[A-Za-z])", "-", text)
        text = re.sub(r"(?<=[A-Za-z])\s+-$", "-", text)
    return text


def _collapse_appendix(text: str) -> str:
    """Collapse letter-spacing but keep a leading appendix letter separate.

    "A L ARGE L ANGUAGE ..." -> "A LARGE LANGUAGE ..." (the "A" is the
    appendix number, not the first letter of a spaced-out word), while a
    title line "L O RA:" still collapses fully via _collapse_letterspacing.
    """
    first, sep, rest = text.partition(" ")
    if not sep:
        return _collapse_letterspacing(text)
    return first + sep + _collapse_letterspacing(rest)


_CLAUSE_HINT_RE = re.compile(
    # Finite verbs / clause openers that mark a "N. " line as a wrapped
    # footnote or list sentence rather than a section title.  Gerunds are
    # deliberately absent so a real noun-phrase title is never rejected.
    r"\b(?:is|are|was|were|be|been|being|am|has|have|had|do|does|did|"
    r"can|could|shall|should|will|would|may|might|must|"
    r"Since|Considering|Given|Although|Though|Despite|Whereas|Unless|Until|"
    r"Because|While|When|Whenever|If|After|Before|As)\b|"
    r"\b(?:show|shows|showed|shown|report|reports|reported|note|notes|noted|"
    r"use|uses|used|propose|proposes|proposed|describe|describes|described|"
    r"require|requires|required|learn|learns|learned|train|trains|trained|"
    r"test|tests|tested|perform|performs|performed|include|includes|included|"
    r"contain|contains|contained|follow|follows|followed|discuss|discusses|discussed|"
    r"argue|argues|argued|present|presents|presented|find|finds|found|"
    r"achieve|achieves|achieved|obtain|obtains|obtained|lead|leads|led|"
    r"make|makes|made|say|says|said|call|calls|called|refer|refers|referred|"
    r"define|defines|defined|consider|considers|considered|implement|implements|implemented|"
    r"provide|provides|provided|improve|improves|improved|reduce|reduces|reduced|"
    r"increase|increases|increased|apply|applies|applied|build|builds|built|"
    r"compute|computes|computed|measure|measures|measured|compare|compares|compared|"
    r"observe|observes|observed|demonstrate|demonstrates|demonstrated|"
    r"indicate|indicates|indicated|suggest|suggests|suggested|assume|assumes|assumed)\b",
    re.IGNORECASE,
)


def _is_heading_text(text: str) -> bool:
    if not _HEADING_RE.match(text):
        return False
    # A wrapped prose line that opens with the tail of a value ("... → 0.
    # Finally, we conclude") is never a section heading; section 0 does not
    # exist.  "0.97 accuracy" is already excluded by _HEADING_RE.
    if re.match(r"^0[\.\)]\s", text):
        return False
    # Display-equation fragments that happen to start with a number
    # ("1 X −k log p(w |w , ..., w )") are not section headings: a math call,
    # sub/superscript-like tokens or an ellipsis never appear in a real title.
    if re.search(r"(?:\b(?:log|ln|exp|sin|cos|tan|sqrt|max|min|sum|prod)\s*\("
                 r"|\.\.\.|[\u2212\u00b1\u2211\u222b]|\b[wWpP]\s*\(\s*[a-z])",
                 text):
        return False
    # Numeric table rows such as "1.5 0.70" are not section headings.  A real
    # numbered heading needs a Unicode letter after its numeric prefix.
    remainder = re.sub(r"^\d+(?:\.\d+)*[\.\)]?\s+", "", text, count=1)
    if not any(char.isalpha() for char in remainder):
        return False
    # A one-or-two-character remainder after the number is a table data cell
    # ("1.7 M", "3.2 GB"), never a section title.  Real numbered headings
    # carry a multi-character word ("4.1 Low-Rank Parametrized ...").
    if len(remainder.strip()) <= 2:
        return False
    # "2015 classification competition..." and "10 ing residual functions..."
    # are wrapped body lines, not headings.  A real numbered heading starts
    # with a capitalised word (or a Chinese title) after its number.
    first = re.search(r"[^\W\d_]", remainder, re.UNICODE)
    if not first:
        return False
    if first.group(0).isascii():
        if not first.group(0).isupper():
            return False
    elif not re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", first.group(0)):
        # Non-ASCII, non-CJK letters (Greek "α", Cyrillic, math symbols) mark a
        # formula fragment such as "1 + α X", never a section heading.
        return False
    # Four-digit years are dates/reference lines, not section numbers.
    if re.match(r"^(?:19|20)\d{2}\.", text):
        return False
    # Sample/article numbers outside 19xx/20xx ("1633. He learned their
    # language and culture, writing extensively about ...") are prose, not
    # sections.  Real section numbers never have three-plus digits; reject
    # when the continuation flows as a normal sentence (lowercase run or
    # sentence-final punctuation) — same style as the year-start guard.
    m_big = re.match(r"^\d{3,}[\.\)]?\s+(.+)$", text)
    if m_big:
        rest = m_big.group(1)
        if re.search(r"[a-z]", rest) or re.search(r"[.!?。！？]$", rest):
            return False
    # A digit+space marker followed by sentence flow is wrapped footnote text
    # ("2 This hypothesis, however, is still an open question. See [28].",
    # "4 We note that in the literature the bidirectional Trans-", "14 Note
    # that we only report single-task fine-tuning results", the letterspaced
    # "3 A REN ' T E XISTING S OLUTIONS G OOD E NOUGH ?"), never a section
    # title.  Real numbered headings keep a short title ("1 Introduction"),
    # and long real headings are Title-Case phrases with few lowercase words
    # ("4 Measuring and Preventing Memorization Of Benchmarks"); multi-level
    # numbers ("2.1 ...") do not match this pattern at all.
    m_foot_space = re.match(r"^(\d{1,2})\s+(\S.*)$", text)
    m_foot_dot = re.match(r"^(\d{1,2})\.\s+(\S.*)$", text)
    if m_foot_space or m_foot_dot:
        rest = (m_foot_space or m_foot_dot).group(2)
        words = rest.split()
        sentence_flow = bool(words and
                             sum(1 for w in words if w[:1].islower()) / len(words) > 0.5)
        if m_foot_space:
            if len(text) > 40 and (sentence_flow or re.search(r"[.!?。！？]$", rest)):
                return False
        else:
            # "N. " is also the standard numbered-section form.  A title-case
            # noun phrase ("3. Visualization, ablation, and modes of error")
            # stays a heading; a sentence-like remainder — clause opener/finite
            # verb, a URL, or trailing sentence punctuation — is a wrapped
            # footnote/list line ("1. Since the publication of ...",
            # "3. "Region" is a generic term ...", "2. http://...").
            if len(text) > 40 and (bool(_CLAUSE_HINT_RE.search(rest))
                                   or re.search(r"(?:\b(?:https?|ftp)://|\bwww\.|\bhttp\b)", rest, re.I)
                                   or re.search(r"[.!?。！？]$", rest)):
                return False
    # A bare "N." followed by prose is a list number or a wrapped caption line
    # ("10. The responses are ...", "34. Right: ..."), not a section heading.
    # Real numbered sections use either a short title-like remainder or a
    # multi-level number ("4.2."), which this pattern does not match.
    m_list = re.match(r"^(\d{1,2})\.\s+(.+)$", text)
    if m_list:
        rest = m_list.group(2)
        words = rest.split()
        first_word = re.sub(r"[^\w']", "", words[0]) if words else ""
        if len(words) >= 6 and re.match(
                r"^(?:The|This|These|Those|That|A|An|In|On|We|Our|For|It|They|As|And|"
                r"But|When|While|After|Before|Then|Next|Also|First|Second|Third|Finally|"
                r"Moreover|Furthermore|However|Therefore|Hence|Thus|Meanwhile|No|Not|"
                r"Each|Every|Some|Many|All|Both)\b",
                first_word or "", re.I):
            return False
        if re.match(r"^(?:Left|Right|Top|Bottom|Middle|Center)\s*[:,.]", rest):
            return False
        # FAQ items inside an appendix ("1. Question: Does BERT really need
        # such ...", "2. Answer: ...") open list entries, not sections, and a
        # short "N." item that ends in sentence punctuation is prose too.
        if re.match(r"^(?:Question|Answer|FAQ)\b", rest, re.I):
            return False
        if re.search(r"[.!?。！？]$", rest):
            return False
    return True


def _is_reference_heading(text: str) -> bool:
    """Match 'References', 'R EFERENCES' and numbered variants.

    Small-caps headings extracted by Poppler often arrive with spaces between
    letters ("R EFERENCES"); normalise before comparing.
    """
    value = re.sub(r"^\d+(?:\.\d+)*[\.\)]?\s*", "", text.strip())
    value = re.sub(r"\s+", "", value).strip(" .:：").lower()
    if value in {"reference", "references", "bibliography", "参考文献"}:
        return True
    # Science/arXiv single-column papers print "References and Notes" (or the
    # reversed form); accept the space-stripped variants explicitly so the
    # reference section still opens instead of leaking entries into the body.
    return value in {"referencesandnotes", "notesandreferences"}


def _is_caption_text(text: str) -> bool:
    """Reject cross-reference sentences such as 'Figure 1 is ...'.

    Also rejects a body line that merely *closes* a cross-reference
    ("Fig. 3). When the dimensions increase ..."), a panel-qualified
    cross-reference ("Fig. 6 (middle) shows ..."), a sentence that starts
    after a citation ("Fig. 4. First, the situation is reversed ...") and a
    sub-numbered cross-reference ("Table 2.1 shows ...").  Lettered captions
    ("Figure G.20: ...", "Table C.1: ...") are captions, and a colon right
    after the number keeps a verb-opening caption ("Table 6.2: Shows the
    ten most favored words ...") while the bare cross-reference "Table 6.2
    shows ..." stays rejected.
    """
    if not _CAPTION_RE.match(text.strip()):
        return False
    match = re.match(
        r"^(?:Fig(?:ure)?\.?|图|Table|表|Scheme|Algorithm|Equation)\s*"
        r"(?:[A-Z]\.)?\d+(?:\.\d+)*[a-z]?\b(.*)$",
        text.strip(), re.I)
    if not match:
        return bool(_CAPTION_RE.match(text.strip()))
    rest = match.group(1).lstrip()
    # A colon immediately after the number is the caption delimiter.
    if rest.startswith(":"):
        return True
    # "Fig. 3)." closes a parenthetical cross-reference, not a caption.
    if rest.startswith(")"):
        return False
    # Strip a sentence-final period after the figure number ("Fig. 4. First,
    # the situation ...") and an optional panel qualifier ("(middle)") before
    # the cross-reference verb check.
    rest_norm = re.sub(r"^[.,;:)\s]+", "", rest)
    rest_norm = re.sub(r"^\((?:middle|left|right|top|bottom|centre|center)\)\s*",
                       "", rest_norm, flags=re.I)
    return not re.match(r"(?:is|are|was|were|and|shows?|plots?|reports?|introduces?|"
                        r"summarizes?|remains?|contains?|lists?|presents?|"
                        r"describes?|compares?|illustrates?|"
                        r"First|Second|Third|Finally|Moreover|Furthermore|However|"
                        r"Therefore|Nevertheless|Then|Next|Also|Meanwhile)\b",
                        rest_norm, re.I)


_FORMULA_HINT_RE = re.compile(r"[=<>≤≥±×÷∫∑∏√∞∂∇≈≠]|\\[a-zA-Z]+")

_MATH_CALL_RE = re.compile(
    r"(?:\b(?:sin|cos|tan|log|ln|exp|sqrt|max|min|softmax|concat|argmax|argmin|"
    r"sigmoid|sum|prod|det|floor|ceil)\s*\(|"
    r"[A-Za-z][A-Za-z0-9]{2,}\()",
    re.IGNORECASE,
)

_RARE_MATH_CHARS = set("√∑∏∫∂∇≈≠≤≥∞∈±")

_PROSE_OPENERS_RE = re.compile(r"^(?:Where|We|Due|In|This|These|The|For|Since|To|It|They|As|A)\b")


def _looks_like_formula(text: str, centered: bool | None = None) -> bool:
    """Heuristic: a display equation, not a sentence that merely mentions one.

    A numbered equation is accepted on the strength of its number.  Otherwise
    the line must be short, centred with visible margins on both sides, contain
    an assignment/relation symbol and a math call (sin(, max(, ...) or a rare
    math glyph — the signals that separate "PE(pos,2i) = sin(...)" from
    "We used ... β1 = 0.9, β2 = 0.98 ..." and "d_k = d_v = d_model/h = 64. Due
    to ..." (full-width prose lines).

    Unlabeled display math (objective functions, softmax expressions and other
    centred relation lines with no equation number) is accepted on the weaker
    signal of a centred line containing "=", a brace or a sum/integral/root
    operator with visible margins on both sides; the margin requirement keeps
    inline assignments inside full-width prose lines out.
    """
    t = (text or "").strip()
    if not t or len(t) > 160:
        return False
    strong = re.findall(r"[=<>≤≥±×÷∫∑∏√∞∂∇≈≠∈∀∃⊥⊢→⇒]|\\[a-zA-Z]+", t)
    if not strong:
        return False
    # An equation number at the end is the strongest signal of a display formula.
    if re.search(r"[\(\[]\d+[a-z]?[\)\]]\s*$", t):
        return True
    # Sentence-ending punctuation or a prose opener rules it out.
    if re.search(r"[.。;]\s*$", t):
        return False
    if _PROSE_OPENERS_RE.match(t):
        return False
    # Display equations are short; ordinary sentences run longer than this.
    if len(t.split()) > 18:
        return False
    has_call = bool(_MATH_CALL_RE.search(t))
    has_rare = any(s in _RARE_MATH_CHARS for s in strong)
    if not (has_call or has_rare):
        # Unlabeled display math: independent centred line with a relation
        # sign, a brace, or a sum/integral/root operator.  Both side margins
        # must be visible; a full-width prose line is never centred.
        if centered is not True:
            return False
        if not (re.search(r"[=]", t) or re.search(r"[{}⟨⟩]", t)
                or any(s in "∫∑∏√" for s in strong)):
            return False
        # Precision guards: a centred prose/sample line must not masquerade as
        # an equation.  A line that merely ENDS in "=" ("asinoc =", "=====",
        # quoted sample tails) is a prompt/artifact, not a completed relation;
        # and a line whose alphabetic words read like an English sentence
        # ("that is, N = m g (...), where m is mass ...") is prose.  Real
        # unlabeled equations carry digits, capitals or math glyphs, and their
        # short identifiers stay one or two characters (p, w, t, x).
        if re.search(r"[=]\s*$", t):
            return False
        prose_words = [w for w in re.findall(r"[A-Za-z]+", t)
                       if len(w) >= 3 and w.islower()]
        if len(prose_words) >= 2:
            return False
        if not (re.search(r"\d|[A-Z]", t)
                or re.search(r"[+\u2212*/<>()\[\]{},|_^~≤≥×÷±≈≠·]", t)
                or re.search(r"\\[a-zA-Z]+", t)):
            return False
    # Geometry: a display equation is centred with visible margins on both
    # sides; a full-width sentence touches the column edges (margins ~ 0).
    if centered is not None and not centered:
        return False
    return True


_REF_END_APPENDIX_RE = re.compile(r"^[A-H]\s+[A-Z][a-zA-Z]*(?:\s+[A-Z][a-zA-Z]*){0,8}$")


def _ends_refs_heading(text: str, x0: float | None, base_x0: float | None) -> bool:
    """A heading inside the reference section that is not itself a reference
    ends the section ("Attention Visualizations", "Appendix for ...").
    Reference entries start with a marker or with an author list; continuation
    lines start deeper or with a venue word ("In:", "Proceedings", ...).

    Reference entries frequently open with an author list — several Title-Case
    names joined by commas ("Rami Al-Rfou, Dokook Choe, Noah Constant,
    Mandy") — so those never qualify, and a plain (non-lettered) candidate
    must be a single Title-Case phrase of at most eight words.  Lettered
    appendix titles are matched separately by _REF_END_APPENDIX_RE.  An
    explicit "Appendix ..." header may sit centred/indented (bert p12) and
    still ends the section without needing the flush-left x0 condition.
    """
    if not text or not text[0].isupper():
        return False
    if len(text) > 50:
        return False
    if re.search(r"[.!?。！？]$", text):
        return False
    if _REF_MARKER_RE.match(text):
        return False
    if _REF_START_SKIP_RE.match(text):
        return False
    if re.search(r"\d", text):
        return False
    if text.count(",") >= 2:
        return False  # comma-joined author list of a reference entry
    # A lone caption keyword ("Figure"/"Table") inside the reference section is
    # a caption remnant whose numbering was dropped by the extractor, never a
    # section heading that closes the references.
    if text.lower().strip(".:") in ("figure", "fig", "table", "figures", "tables"):
        return False
    if re.match(r"^Appendix\b", text, re.I):
        return True
    words = text.split()
    if not words or len(words) > 8:
        return False  # stronger evidence needed: a short Title-Case phrase
    if len(words) < 2:
        # A single word ("Each", "Figure", ...) is a caption/body fragment,
        # not evidence that the reference section ended.
        return False
    if not all(w[:1].isupper() for w in words if w[:1].isalpha()):
        return False
    if x0 is not None and base_x0 is not None and x0 > base_x0 + 6:
        return False
    return True


def _is_figure_label_line(text: str) -> bool:
    """Short digit/hyphen-bearing token line inside an appendix figure, e.g.
    "Input-Input Layer5".  Not a reference entry, not a heading."""
    if not text or len(text) > 30:
        return False
    if re.search(r"[.!?。！？]$", text):
        return False
    if _REF_MARKER_RE.match(text):
        return False
    return bool(re.search(r"\d|[-\u2013\u2014]", text))


def _merge_formula_fragments(blocks: list) -> None:
    """Join same-baseline narrow fragments of a display equation.

    Poppler emits an equation whose words sit on slightly different baselines
    (script sizes) as several narrow blocks ("P E", "(pos,2i)", "= sin(...)").
    Each math-hinting narrow block absorbs horizontally adjacent narrow blocks
    on the same visual line into ``formula_group``/``group_text`` so the whole
    line can be classified as one formula.  Members keep type text and are
    skipped by later classification; the parent carries the merged text.
    """
    pages = sorted({b["page"] for b in blocks})
    for page in pages:
        page_blocks = [b for b in blocks if b["page"] == page and not b.get("chrome")]
        text_blocks = [b for b in page_blocks if b["type"] == "text"
                       and b["x1"] > b["x0"]]
        if len(text_blocks) < 2:
            continue
        text_width = max(b["x1"] for b in text_blocks) - min(b["x0"] for b in text_blocks)
        if text_width <= 0:
            continue
        # Grow from every narrow math-hinting block; members must stay narrow
        # (a full-width body line is never a fragment) and the whole group must
        # remain well below the page text width (never bridges two columns).
        for hint in text_blocks:
            if hint.get("formula_group_parent"):
                continue
            if not _FORMULA_HINT_RE.search(hint["text"]):
                continue
            if (hint["x1"] - hint["x0"]) > 0.7 * text_width:
                continue
            group = [hint]
            while True:
                gx0 = min(b["x0"] for b in group) - 30.0
                gx1 = max(b["x1"] for b in group) + 30.0
                gy0 = min(b["y0"] for b in group)
                gy1 = max(b["y1"] for b in group)
                total_len = sum(len(b["text"]) for b in group)
                added = False
                for cand in text_blocks:
                    if cand in group or cand.get("formula_group_parent"):
                        continue
                    if (cand["x1"] - cand["x0"]) > 0.45 * text_width:
                        continue
                    overlap_x = min(gx1, cand["x1"]) - max(gx0, cand["x0"])
                    if overlap_x <= 0:
                        continue
                    min_h = min(cand["y1"] - cand["y0"], gy1 - gy0)
                    overlap_y = min(gy1, cand["y1"]) - max(gy0, cand["y0"])
                    if min_h <= 0 or overlap_y < 0.35 * min_h:
                        continue
                    if total_len + len(cand["text"]) > 160:
                        continue
                    if (max(gx1, cand["x1"]) - min(gx0, cand["x0"])) > 0.75 * text_width:
                        continue
                    group.append(cand)
                    added = True
                if not added:
                    break
            if len(group) < 2:
                continue
            merged = " ".join(b["text"] for b in sorted(group, key=lambda b: (b["x0"], b["y0"])))
            hint["formula_group"] = [b["id"] for b in group]
            hint["group_text"] = merged
            for b in group:
                if b is not hint:
                    b["formula_group_parent"] = hint["id"]


def _lettered_appendix_heading(b: dict, blocks: list, toc_numbers: dict,
                               page_med_h: dict) -> bool:
    """A letter+title line is an appendix section heading when it stands on the
    real page (not a TOC listing) and is set larger than the body font.

    TOC listings repeat the same title with a right-aligned page number on the
    same visual line ("A Details of Common Crawl Filtering ..... 43"); the real
    heading has no companion and a taller bbox.  Two-plus capitalised title
    words after the letter keep body sentences out ("A recent study ..." has
    only one), and the font/companion guards handle the rest of the prose.
    """
    text = b["text"].strip()
    norm = _collapse_appendix(text)
    if (not (_APPENDIX_HEADING_RE.match(text) or _APPENDIX_HEADING_RE.match(norm))
            or len(text) > 80 or re.search(r"[.!?。！？]", text)):
        return False
    words = norm.split()[1:]
    cap_words = [w for w in words if w[:1].isupper() and w[:1].isalpha()]
    # A single-title appendix ("E ImageNet") has only one capitalised word.
    # Accept it when the word itself is a camel-case or all-caps token, while
    # still rejecting prose like "A recent study" (no capitalised word).
    single_word_title = (len(words) == 1 and bool(words)
                         and (re.search(r"[a-z][A-Z]", words[0])
                              or (words[0].isupper() and len(words[0]) >= 2)))
    # A single capitalised first title word ("Assumption definitions",
    # "Proofs of things") is enough when the font is clearly display-size; the
    # font/TOC guards below keep ordinary prose ("A recent study") out.
    if not cap_words and not single_word_title:
        return False
    for other in toc_numbers.get(b["page"], []):
        if (abs((other["y0"] + other["y1"]) - (b["y0"] + b["y1"])) <= 8
                and other["x0"] >= b["x1"] + 40 and other["x0"] >= 460):
            return False  # TOC entry with its page number
    med = page_med_h.get(b["page"])
    if med is not None and (b["y1"] - b["y0"]) < med * 1.08:
        # Practically body-size text: TOC listing or prose, not a heading.
        # bert's A/B/C appendix titles sit at ~1.11x, so the threshold must
        # stay below that; the two-capitalised-words rule and the TOC
        # companion check carry the rest of the discrimination.
        return False
    return True


def _tight_caption_continuation(last: dict, b: dict) -> bool:
    """True when b continues the caption line classified immediately above it.

    Used inside the reference-section zone, where the ordinary caption join
    runs only after this classification loop and could no longer claim the
    lines (they were typed ref).  Geometry must be tight: vertical gap -2..8,
    left edge within 4pt or centres within 35pt, and the line must not open a
    reference entry of its own.  Captions can span several sentences, so when
    the previous caption line already ends with sentence punctuation only a
    flush-left, tightly stacked next line (<= 4pt gap) continues it — a
    reference continuation line is indented and fails the flush test.
    """
    text = b.get("text", "").strip()
    if not text or b.get("chrome"):
        return False
    if _REF_MARKER_RE.match(text):
        return False
    gap = b["y0"] - last["y1"]
    if gap < -2 or gap > 8:
        return False
    flush = abs(b["x0"] - last["x0"]) <= 4
    center_delta = abs((b["x0"] + b["x1"]) - (last["x0"] + last["x1"])) / 2
    if not flush and center_delta > 35:
        return False
    if re.search(r"[.!。！？]$", last.get("text", "").strip()):
        if not (flush and gap <= 4):
            return False
    return True


def classify_blocks(blocks: list) -> list:
    _merge_formula_fragments(blocks)
    # Stitch a lone caption keyword ("Figure"/"Table") back to its number when
    # a wide layout gap split them into two blocks on the same visual line
    # (arXiv/NIPS captions extract as "Figure" + "6: Selected examples ...").
    # Without this the pair is never recognised as a caption and can leak into
    # the reference section as stray fragments.
    dropped_ids = set()
    for b in blocks:
        t = b["text"].strip()
        if (b.get("chrome") or not t
                or not re.match(r"^(?:Fig(?:ure)?s?|Table|图|表)\.?$", t, re.I)):
            continue
        for other in blocks:
            if other is b or other["page"] != b["page"] or other.get("chrome"):
                continue
            ot = other["text"].strip()
            if not re.match(r"^(?:[A-Z]\.)?\d+(?:[\.:]|\s)", ot):
                continue
            dy = abs((other["y0"] + other["y1"]) - (b["y0"] + b["y1"])) / 2.0
            gap = other["x0"] - b["x1"]
            if dy <= 4 and -3 <= gap <= 60:
                b["text"] = (t.rstrip(".") + " " + ot).strip()
                b["x0"] = min(b["x0"], other["x0"])
                b["y0"] = min(b["y0"], other["y0"])
                b["x1"] = max(b["x1"], other["x1"])
                b["y1"] = max(b["y1"], other["y1"])
                dropped_ids.add(other["id"])
                break
    if dropped_ids:
        blocks = [b for b in blocks if b["id"] not in dropped_ids]
    # Stitch a lone section-number/appendix-letter prefix back to its title when
    # pdftotext split "2 Different Distances" / "A Why Wasserstein ..." across a
    # display-type gap on the same visual baseline.  Without this the pair never
    # reads as a numbered/lettered heading, so numbered sections go missing and a
    # lettered appendix heading cannot close the reference section (WGAN: 98 refs
    # with the whole appendix swallowed; sections 2/3/4 absent).
    dropped_prefix_ids = set()
    for b in blocks:
        if b["id"] in dropped_prefix_ids or b.get("chrome"):
            continue
        t = b["text"].strip()
        if not re.fullmatch(r"\d{1,2}\.?|[A-H]", t):
            continue
        for other in blocks:
            if (other is b or other["id"] in dropped_prefix_ids
                    or other["page"] != b["page"] or other.get("chrome")):
                continue
            ot = other["text"].strip()
            if not ot or not ot[0].isupper():
                continue
            dy = abs((other["y0"] + other["y1"]) - (b["y0"] + b["y1"])) / 2.0
            gap = other["x0"] - b["x1"]
            if dy > 4 or gap < -3 or gap > 60:
                continue
            combined = (t + " " + ot).strip()
            if not (_is_heading_text(combined) or _APPENDIX_HEADING_RE.match(combined)):
                continue
            b["text"] = combined
            b["x0"] = min(b["x0"], other["x0"])
            b["y0"] = min(b["y0"], other["y0"])
            b["x1"] = max(b["x1"], other["x1"])
            b["y1"] = max(b["y1"], other["y1"])
            dropped_prefix_ids.add(other["id"])
            break
    if dropped_prefix_ids:
        blocks = [b for b in blocks if b["id"] not in dropped_prefix_ids]
    # Right-aligned bare numbers that sit on the same visual line as a
    # letter+title line mark a TOC listing (see _lettered_appendix_heading).
    toc_numbers = {}
    page_med_h = {}
    for b in blocks:
        if not b.get("chrome") and re.fullmatch(r"\d{1,3}", b["text"].strip()):
            toc_numbers.setdefault(b["page"], []).append(b)
        if not b.get("chrome"):
            h = b["y1"] - b["y0"]
            if 3 < h < 40:
                page_med_h.setdefault(b["page"], []).append(h)
    page_med_h = {page: sorted(hs)[len(hs) // 2] for page, hs in page_med_h.items() if hs}
    # Pair standalone equation numbers with a mathematical block on the same
    # visual baseline before ordinary sentence classification.  A single '=' is
    # sufficient here because the independent equation number is strong proof.
    for number_block in blocks:
        if number_block.get("chrome") or not re.fullmatch(r"[\(\[]\d+[a-z]?[\)\]]", number_block["text"].strip()):
            continue
        candidates = []
        for b in blocks:
            if b is number_block or b.get("chrome") or b["page"] != number_block["page"]:
                continue
            # A maximisation with no '=' ("max Ex~Pr[...] − Ez~p(z)[...]",
            # WGAN eq. 3) still has minus/tilde glyphs; the equation number is
            # the strong proof, geometry keeps out full-width prose lines.
            mathy = (_FORMULA_HINT_RE.search(b["text"])
                     or re.search(r"[−∼~×÷≤≥]", b["text"]))
            if b.get("formula_group_parent") or not mathy or b["x1"] > number_block["x0"]:
                continue
            dy = abs((b["y0"] + b["y1"]) - (number_block["y0"] + number_block["y1"])) / 2
            if dy <= 10:
                candidates.append((dy, -b["x1"], b))
        if candidates:
            formula = sorted(candidates, key=lambda item: (item[0], item[1]))[0][2]
            formula["type"] = "formula"
            formula["equation_number"] = re.search(r"\d+[a-z]?", number_block["text"]).group(0)
            formula["number_block"] = number_block["id"]
            number_block["type"] = "formula_number"
            number_block["formula_block"] = formula["id"]

    # Column extents per page for the centred-equation geometry check.
    text_extent = {}
    for b in blocks:
        if b.get("type") == "text" and not b.get("chrome") and b["x1"] > b["x0"]:
            left, right = text_extent.get(b["page"], (None, None))
            text_extent[b["page"]] = (
                b["x0"] if left is None else min(left, b["x0"]),
                b["x1"] if right is None else max(right, b["x1"]))

    in_refs = False
    refs_base_x0 = None
    last_caption = None  # most recent caption/caption-continuation on this page
    for b in blocks:
        text = b["text"].strip()
        chrome = b.get("chrome")
        t = b.get("type") if b.get("type") in ("formula", "formula_number") else "text"
        if chrome:
            b["type"] = "text" if chrome != "figure" else "figure"
            continue
        if _is_reference_heading(text):
            t = "heading"
            in_refs = True
        elif b.get("type") == "figure":
            t = "figure"
        elif _is_caption_text(text):
            t = "caption"
        elif in_refs and (last_caption is not None and b["page"] == last_caption["page"]
                          and _tight_caption_continuation(last_caption, b)):
            # A caption whose continuation lines fall inside the reference
            # zone (its figure sits right above the references): the ordinary
            # join runs only after this loop, so claim the lines now — they
            # can neither open a reference entry nor close the refs section.
            t = "caption_continuation"
            b["caption_block"] = last_caption["id"]
            last_caption = b
        elif in_refs:
            # A later heading (Appendix, Acknowledgment, "A Attention
            # Visualizations") ends the reference section.  Do not treat a
            # numbered sentence inside a reference ("23. Data can be found at
            # ...") as a heading; short figure-label tokens inside an appendix
            # figure are text, not reference entries.  Letter-spacing is
            # collapsed first so "A L ARGE L ANGUAGE M ODELS ..." reads as the
            # lettered appendix heading it is.
            norm = _collapse_appendix(text)
            ends_refs = (not b.get("table_run") and (
                (_is_heading_text(text) and len(text) <= 80
                 and len(text.split()) <= 12
                 and not re.search(r"[.!?。！？]$", text)
                 and not _REF_MARKER_RE.match(text))
                or bool(_REF_END_APPENDIX_RE.match(norm))
                or _lettered_appendix_heading(b, blocks, toc_numbers, page_med_h)
                or _ends_refs_heading(norm, b.get("x0"), refs_base_x0)))
            if ends_refs:
                # An explicit "Appendix for ..." section header ends the
                # reference section but is not a numbered/lettered section
                # heading of its own (bert p12); keep it as text.  Lettered
                # appendix titles stay real headings.
                if re.match(r"^Appendix\b", norm, re.I) and not _REF_END_APPENDIX_RE.match(norm):
                    in_refs = False
                    t = "text"
                else:
                    t = "heading"
                    in_refs = False
            elif _is_figure_label_line(text):
                t = "text"
            else:
                t = "ref"
                if _REF_MARKER_RE.match(text) or (text and text[0].isupper()
                                                  and not _REF_START_SKIP_RE.match(text)):
                    refs_base_x0 = b["x0"] if refs_base_x0 is None else min(refs_base_x0, b["x0"])
        elif (not b.get("table_run") and _is_heading_text(text) and len(text) <= 80
              and not _AFFIL_KEYWORDS.search(text)
              and not (";" in text and len(text.split()) > 8)):
            t = "heading"
        elif (not b.get("table_run")
              and _lettered_appendix_heading(b, blocks, toc_numbers, page_med_h)):
            # Lettered appendix sections ("A Details of Common Crawl
            # Filtering" ... "H Results on All Tasks for All Model Sizes").
            t = "heading"
        if t == "text" and b.get("formula_group_parent"):
            t = "text"  # fragment of a merged formula: classified with its parent
        elif t == "text" and not b.get("formula_group"):
            left, right = text_extent.get(b["page"], (None, None))
            if left is not None and right is not None and right > left:
                centered = (b["x0"] - left >= 10.0) and (right - b["x1"] >= 10.0)
            else:
                centered = None
            if _looks_like_formula(text, centered):
                t = "formula"
        elif t == "text" and b.get("formula_group"):
            merged = b.get("group_text", text)
            left, right = text_extent.get(b["page"], (None, None))
            if left is not None and right is not None and right > left:
                gx0 = min((other["x0"] for other in blocks if other.get("id") in b["formula_group"] or other is b), default=b["x0"])
                gx1 = max((other["x1"] for other in blocks if other.get("id") in b["formula_group"] or other is b), default=b["x1"])
                centered = (gx0 - left >= 10.0) and (right - gx1 >= 10.0)
            else:
                centered = None
            # A numbered equation whose number is embedded in the main line
            # ("... k ŵ k 2 . (5)") still looks like a formula on its own even
            # though the merged script fragments appended behind the number
            # defeat the trailing-number and token-count heuristics.
            if _looks_like_formula(merged, centered) or _looks_like_formula(text, centered):
                t = "formula"
        # Track the caption chain so the reference-zone continuation check
        # above can follow multi-line, multi-sentence captions.
        if t == "caption":
            last_caption = b
        elif t != "caption_continuation":
            last_caption = None
        b["type"] = t

    # Join only obviously unfinished caption lines.  Completed captions ending
    # in sentence punctuation never absorb the following body paragraph.
    for i, b in enumerate(blocks):
        if b.get("type") != "caption" or re.search(r"[.!。！？]$", b["text"].strip()):
            b["caption_full"] = b.get("text", "") if b.get("type") == "caption" else None
            if b.get("type") == "caption":
                b["caption_blocks"] = [b["id"]]
            continue
        parts = [b["text"].strip()]
        caption_blocks = [b["id"]]
        current = b
        for other in blocks[i + 1:]:
            if other["page"] != b["page"]:
                continue
            # A wrapped caption line can still read like a heading: "ResNet-"
            # + "34. Right: ..." or "CIFAR-" + "10. The responses are ...".
            # Absorb those heading-classified fragments into the caption.
            absorb_heading = False
            if other.get("type") == "heading":
                other_text = other.get("text", "").strip()
                prev_end = current.get("text", "").strip()
                if (re.match(r"^\d{1,2}\.\s+(?:Left|Right|Top|Bottom|Middle|Center)\s*[:,.]", other_text)
                        or (prev_end.endswith("-")
                            and re.match(r"^\d{1,2}\.\s+\S", other_text)
                            and len(other_text.split()) >= 6)):
                    absorb_heading = True
            # Inside the reference section the caption continuation lines were
            # classified as refs before the join runs; absorb them as long as
            # they do not open a reference entry of their own ("[37] ...").
            absorb_ref = (other.get("type") == "ref"
                          and not _REF_MARKER_RE.match(other.get("text", "").strip()))
            # Lines already claimed by this caption in the reference-zone
            # continuation check of the type loop are always its continuation.
            absorb_cont = (other.get("type") == "caption_continuation"
                           and other.get("caption_block") == b["id"])
            if (other.get("type") != "text" and not absorb_heading
                    and not absorb_ref and not absorb_cont):
                continue
            gap = other["y0"] - current["y1"]
            center_delta = abs((other["x0"] + other["x1"]) - (b["x0"] + b["x1"])) / 2
            if gap < -2 or gap > 8 or (abs(other["x0"] - b["x0"]) > 35 and center_delta > 35):
                continue
            parts.append(other["text"].strip())
            caption_blocks.append(other["id"])
            other["type"] = "caption_continuation"
            other["caption_block"] = b["id"]
            current = other
            if re.search(r"[.!。！？]$", other["text"].strip()):
                break
        # Multi-sentence captions whose reference-zone lines were pre-marked in
        # the type loop: a sentence-final break above must not leave those
        # lines out of caption_full (they keep their verbatim text either way).
        for other in blocks[i + 1:]:
            if (other.get("type") == "caption_continuation"
                    and other.get("caption_block") == b["id"]
                    and other["id"] not in caption_blocks):
                parts.append(other["text"].strip())
                caption_blocks.append(other["id"])
        joined = " ".join(parts)
        # A caption split mid-word ("reparametriza-" + "tion. ...") reads
        # better dehyphenated; quotes stay verbatim in caption_blocks.
        joined = re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "", joined)
        b["caption_full"] = joined
        b["caption_blocks"] = caption_blocks
    return blocks


# ---------------------------------------------------------------------------
# Sections / tables / figures / formulas / references aggregation
# ---------------------------------------------------------------------------

def _heading_continuation(blocks: list, heading: dict) -> str:
    """Return a short wrapped second line of a section heading, or ''.

    Only an immediately adjacent, same-column, short line without sentence
    punctuation qualifies.  Long first-paragraph lines and reference entries
    are rejected, so ordinary sections keep their one-line heading intact.
    """
    for c in blocks:
        if c is heading or c.get("chrome"):
            continue
        if c.get("page") != heading.get("page") or c.get("col") != heading.get("col"):
            continue
        if c["y0"] < heading["y1"] - 2 or c["y0"] > heading["y1"] + 14:
            continue
        if c["x0"] < heading["x0"] - 4 or c["x0"] > heading["x0"] + 60:
            continue
        t = c["text"].strip()
        if not t or len(t.split()) > 6:
            continue
        if re.search(r"[.!?。！？]\s*$", t):
            continue
        # A run-in subheading followed by body text ("Supervised pre-training.
        # We discriminatively pre-trained ...") is not a wrapped title line;
        # a real title continuation has no sentence break inside it.
        if re.search(r"[.!?。！？]\s+\S", t):
            continue
        if not (t[0].isupper() or t[0].isdigit()):
            continue
        # A following section/subsection heading ("2.1 Model Compression") is
        # not a wrapped second line of this heading; only plain prose fragments
        # ("Distributed bag of words") qualify as a continuation.
        if _is_heading_text(t):
            return ""
        return t
    return ""


def _build_sections(blocks: list) -> list:
    # The Abstract heading ("A BSTRUCT"/"A BSTRACT" when letterspaced) is
    # metadata, and any large-font title lines above it on page 1 are part of
    # the title — never numbered sections.
    abstract_y0 = None
    for b in blocks:
        if b.get("page") == 1 and re.fullmatch(
                r"Abstract|摘要", _collapse_letterspacing(b["text"].strip()), re.IGNORECASE):
            abstract_y0 = b.get("y0")
            break
    body_corpus = " \n ".join(b.get("text", "") for b in blocks if not b.get("chrome"))
    sections = []
    for b in blocks:
        if b["type"] == "heading" and not b.get("chrome"):
            # Abstract is metadata, not a sibling section containing the right
            # column.  Do not invent a "Full text" heading on a failed/empty PDF.
            if re.fullmatch(r"Abstract|摘要", _collapse_letterspacing(b["text"].strip()),
                            re.IGNORECASE):
                continue
            if b["page"] == 1 and abstract_y0 is not None and b["y0"] < abstract_y0:
                continue  # title line above the Abstract heading
            level = 1
            if re.match(r"^\d+\.\d+", b["text"]):
                level = 2
            # Letterspaced display type extracts as "1 I NTRODUCTION"; collapse
            # it for the heading label (the underlying block keeps the raw text
            # so evidence quotes still match the dump).
            raw = b["text"].strip()
            # Lettered appendix headings keep their leading letter separated
            # ("A Experiments on MNIST"); _collapse_letterspacing would glue
            # the letter to the title ("AExperiments on MNIST").
            if (_APPENDIX_HEADING_RE.match(raw)
                    or _APPENDIX_HEADING_RE.match(_collapse_appendix(raw))):
                label = _collapse_appendix(raw)
            else:
                label = _collapse_letterspacing(raw)
            # Two-column papers often wrap a heading onto a short, indented
            # second line ("2.3. Paragraph Vector without word ordering:" +
            # "Distributed bag of words").  Absorb only an immediately adjacent,
            # short, non-sentence continuation in the same column so the first
            # body paragraph is never mistaken for part of the heading.
            cont = _heading_continuation(blocks, b)
            if cont and not _is_reference_heading(raw):
                label = (label + " " + cont).strip()
            # "3 SQUEEZE NET : ..." -> "3 SQUEEZENET : ..." only when the body
            # contains the joined camelCase word ("SqueezeNet").
            label = _rejoin_split_camelcase(label, body_corpus)
            sections.append({"heading": label,
                             "page": b["page"], "level": level,
                             "block": b["id"]})
    if not sections and blocks:
        sections.append({"heading": "Full text", "page": min(b["page"] for b in blocks),
                         "level": 1, "block": "", "synthetic": True})
    return sections


def _fallback_only() -> bool:
    """True when the caller wants to exercise the pure-pdftotext path.

    selftest sets this to prove the no-PyMuPDF/no-pdfplumber path even on a
    developer machine that happens to have those libraries importable.
    """
    return os.environ.get("R01_FORCE_PDFTOTEXT", "") in ("1", "true", "yes")


def _median(values: list) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    if n % 2:
        return float(s[n // 2])
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def _mode(values: list):
    counts = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    if not counts:
        return None
    return max(counts, key=lambda k: (counts[k], -k))


def _bbox_rows(words: list) -> list:
    """Group bbox words into physical lines keyed by y-centre, top-to-bottom."""
    heights = sorted((w[3] - w[1]) for w in words if w[3] > w[1])
    line_h = heights[len(heights) // 2] if heights else 10.0
    tol = max(line_h * 0.6, 2.0)
    rows = {}
    for w in sorted(words, key=lambda w: (w[1], w[0])):
        c = (w[1] + w[3]) / 2.0
        placed = False
        for key in rows:
            if abs(key - c) <= tol:
                rows[key].append(w)
                placed = True
                break
        if not placed:
            rows[c] = [w]
    return [(key, sorted(rows[key], key=lambda w: (w[0], w[1]))) for key in sorted(rows)]


def _split_cells(ws: list, gap: float = 8.0) -> list:
    """Split a left-to-right word line into cells at horizontal gaps >= gap."""
    if not ws:
        return []
    ws = sorted(ws, key=lambda w: w[0])
    cells = []
    cur = [ws[0]]
    prev_x1 = ws[0][2]
    for w in ws[1:]:
        if w[0] - prev_x1 >= gap:
            cells.append(cur)
            cur = [w]
        else:
            cur.append(w)
        prev_x1 = w[2]
    cells.append(cur)
    out = []
    for grp in cells:
        text = " ".join(w[4] for w in grp).strip()
        out.append((min(w[0] for w in grp), max(w[2] for w in grp),
                    min(w[1] for w in grp), max(w[3] for w in grp), text))
    return out


def _cells_short(cells: list) -> bool:
    """True when cells look like table cells, not wrapped prose sentences.

    A two-column page also splits into two wide-gap segments per line (left and
    right column), so this prose check is what keeps body text from being
    reported as a two-column table.
    """
    words_per = [len(c[4].split()) for c in cells if c[4]]
    chars_per = [len(c[4]) for c in cells if c[4]]
    return bool(words_per) and _median(words_per) <= 4 and _median(chars_per) <= 40


def _cluster_1d_into(xs: list, n: int) -> list:
    """Greedy 1-D clustering of sorted x values into n columns at largest gaps."""
    xs = sorted(xs)
    if n <= 1 or not xs:
        return [xs] if xs else []
    if len(xs) <= n:
        return [[x] for x in xs]
    gaps = [(xs[i + 1] - xs[i], i) for i in range(len(xs) - 1)]
    gaps.sort(reverse=True)
    cuts = sorted(i for _, i in gaps[: n - 1])
    clusters = []
    start = 0
    for i in cuts:
        clusters.append(xs[start: i + 1])
        start = i + 1
    clusters.append(xs[start:])
    return clusters


def _nearest_col(cx: float, bounds: list) -> int:
    best, best_d = 0, None
    for i, (lo, hi) in enumerate(bounds):
        if lo - 1.0 <= cx <= hi + 1.0:
            return i
        d = min(abs(cx - lo), abs(cx - hi))
        if best_d is None or d < best_d:
            best_d = d
            best = i
    return best


def _valid_grid(grid: list, ncols: int) -> bool:
    if ncols < 2 or len(grid) < 2:
        return False
    nonempty = [c for row in grid for c in row if c and c.strip()]
    if not nonempty:
        return False
    if _median([len(c.split()) for c in nonempty]) > 4:
        return False
    if _median([len(c) for c in nonempty]) > 40:
        return False
    full_rows = sum(1 for row in grid if sum(1 for c in row if c and c.strip()) >= 2)
    return full_rows >= 2


def _grid_from_run(run: list, split_gap: float):
    """Reconstruct an equal-length row/column grid from a vertical run of rows.

    `run` is a list of (y_centre, words, cells) triples. The most complete
    physical row (max cell count, capped at 24) defines the column template:
    its cell x-centres become the column centres and every other row's cells
    are assigned to the nearest template column.  Rows with missing cells still
    land in the right column, and headers split over two physical lines align
    under the same template.  A wide label cell that overhangs several template
    columns is kept whole in the nearest column and recorded as a span instead
    of being scattered.  When the template row itself reads like prose, fall
    back to word-centre clustering.
    """
    counts = [len(cells) for (_, _, cells) in run]
    ncols = max(counts) if counts else 0
    if not ncols or ncols < 2 or ncols > 24:
        return None
    template_idx = max(range(len(run)), key=lambda i: len(run[i][2]))
    template_cells = sorted(run[template_idx][2], key=lambda c: c[0])
    if any(len(c[4]) > 60 for c in template_cells):
        return _grid_from_run_clustered(run, split_gap)
    centers = [(c[0] + c[1]) / 2.0 for c in template_cells]
    # Column x-bands derived from the template cells: used to distinguish a
    # bordered-but-empty cell (text "") from an absent cell (null) per row.
    col_bounds = []
    for j, c in enumerate(centers):
        lo = template_cells[0][0] if j == 0 else (centers[j - 1] + c) / 2.0
        hi = template_cells[-1][1] if j == len(centers) - 1 else (c + centers[j + 1]) / 2.0
        col_bounds.append((lo, hi))
    grid = []
    cell_grid = []
    bbox = None
    spans = []
    for row_idx, (_, ws, cells) in enumerate(run):
        buckets = {i: [] for i in range(ncols)}
        for cell in sorted(cells, key=lambda c: c[0]):
            cx0, cx1, cy0, cy1, ctext = cell
            if not ctext.strip():
                continue
            cc = (cx0 + cx1) / 2.0
            col = _nearest_col(cc, [(c, c) for c in centers])
            covered = [j for j, c in enumerate(centers) if cx0 - 6.0 <= c <= cx1 + 6.0]
            if len(ctext) > 15 and len(covered) >= 2:
                # Long label overhanging several columns ("positional embedding
                # instead of sinusoids"): keep whole, mark the span honestly.
                spans.append({"column": col, "start_row": row_idx, "end_row": row_idx,
                              "start_column": covered[0], "end_column": covered[-1],
                              "text": ctext, "method": "wide-cell-kept-whole"})
            buckets[col].append(ctext)
        row = [""] * ncols
        for i in range(ncols):
            if buckets[i]:
                row[i] = " ".join(buckets[i]).strip()
        grid.append(row)
        row_x0 = min(w[0] for w in ws)
        row_x1 = max(w[2] for w in ws)
        # Empty-cell semantics: a column whose band the row physically spans
        # but has no text is a bordered empty cell -> ""; a column the row
        # never reaches is an absent cell -> null.  Bands are a geometric
        # inference from the column template, not drawn-border evidence.
        cell_grid.append([
            row[j] if row[j].strip() else
            ("" if (row_x0 - 2.0 <= col_bounds[j][0] and col_bounds[j][1] <= row_x1 + 2.0)
                  or (col_bounds[j][0] <= (row_x0 + row_x1) / 2.0 <= col_bounds[j][1])
             else None)
            for j in range(ncols)
        ])
        x0, y0 = min(w[0] for w in ws), min(w[1] for w in ws)
        x1, y1 = max(w[2] for w in ws), max(w[3] for w in ws)
        if bbox is None:
            bbox = [x0, y0, x1, y1]
        else:
            bbox[0] = min(bbox[0], x0)
            bbox[1] = min(bbox[1], y0)
            bbox[2] = max(bbox[2], x1)
            bbox[3] = max(bbox[3], y1)
    if not _valid_grid(grid, ncols):
        return None

    # A vertically centred multirow label is emitted by pdftotext as a separate
    # one-cell physical line between two data rows.  Preserve the evidence and
    # infer a two-row span only for this unambiguous first-column pattern.
    remove = set()
    for i in range(1, len(grid) - 1):
        filled = [j for j, value in enumerate(grid[i]) if value.strip()]
        if filled != [0] or i - 1 in remove or i + 1 in remove:
            continue
        before = sum(bool(v.strip()) for v in grid[i - 1])
        after = sum(bool(v.strip()) for v in grid[i + 1])
        if before >= 2 and after >= 2 and not grid[i - 1][0].strip():
            value = grid[i][0].strip()
            grid[i - 1][0] = value
            cell_grid[i - 1][0] = value
            spans.append({"column": 0, "start_row": i - 1, "end_row": i + 1,
                          "text": value, "method": "centered-single-cell-inferred"})
            remove.add(i)
    if remove:
        grid = [row for i, row in enumerate(grid) if i not in remove]
        cell_grid = [row for i, row in enumerate(cell_grid) if i not in remove]
        for span in spans:
            shift = sum(1 for i in remove if i < span["start_row"])
            span["start_row"] -= shift
            span["end_row"] -= sum(1 for i in remove if i <= span["end_row"])
    return {"rows": grid, "cells": cell_grid, "ncols": ncols, "spans": spans,
            "bbox": [round(v, 1) for v in bbox],
            "cell_semantics": "text=单元格内容; \"\"=有框无文本; null=该行不存在此单元格"}


def _grid_from_run_clustered(run: list, split_gap: float):
    """Word-centre clustering fallback when the template row reads like prose."""
    counts = [len(cells) for (_, _, cells) in run]
    ncols = max(counts) if counts else 0
    if not ncols or ncols < 2 or ncols > 24:
        return None
    centers = []
    for (_, ws, _) in run:
        for w in ws:
            centers.append((w[0] + w[2]) / 2.0)
    clusters = _cluster_1d_into(centers, ncols)
    if len(clusters) < ncols:
        return None
    bounds = [(min(c), max(c)) for c in clusters]
    grid = []
    cell_grid = []
    bbox = None
    for (_, ws, _) in run:
        buckets = {i: [] for i in range(ncols)}
        for w in sorted(ws, key=lambda w: w[0]):
            buckets[_nearest_col((w[0] + w[2]) / 2.0, bounds)].append(w)
        row = [""] * ncols
        for i in range(ncols):
            if buckets[i]:
                row[i] = " ".join(w[4] for w in sorted(buckets[i], key=lambda w: w[0])).strip()
        grid.append(row)
        row_x0 = min(w[0] for w in ws)
        row_x1 = max(w[2] for w in ws)
        # Same empty-cell semantics as _grid_from_run: "" = bordered empty,
        # null = the row has no such cell.
        cell_grid.append([
            row[j] if row[j].strip() else
            ("" if (row_x0 - 2.0 <= bounds[j][0] and bounds[j][1] <= row_x1 + 2.0)
                  or (bounds[j][0] <= (row_x0 + row_x1) / 2.0 <= bounds[j][1])
             else None)
            for j in range(ncols)
        ])
        x0, y0 = min(w[0] for w in ws), min(w[1] for w in ws)
        x1, y1 = max(w[2] for w in ws), max(w[3] for w in ws)
        if bbox is None:
            bbox = [x0, y0, x1, y1]
        else:
            bbox[0] = min(bbox[0], x0)
            bbox[1] = min(bbox[1], y0)
            bbox[2] = max(bbox[2], x1)
            bbox[3] = max(bbox[3], y1)
    if not _valid_grid(grid, ncols):
        return None
    spans = []
    remove = set()
    for i in range(1, len(grid) - 1):
        filled = [j for j, value in enumerate(grid[i]) if value.strip()]
        if filled != [0] or i - 1 in remove or i + 1 in remove:
            continue
        before = sum(bool(v.strip()) for v in grid[i - 1])
        after = sum(bool(v.strip()) for v in grid[i + 1])
        if before >= 2 and after >= 2 and not grid[i - 1][0].strip():
            value = grid[i][0].strip()
            grid[i - 1][0] = value
            cell_grid[i - 1][0] = value
            spans.append({"column": 0, "start_row": i - 1, "end_row": i + 1,
                          "text": value, "method": "centered-single-cell-inferred"})
            remove.add(i)
    if remove:
        grid = [row for i, row in enumerate(grid) if i not in remove]
        cell_grid = [row for i, row in enumerate(cell_grid) if i not in remove]
        for span in spans:
            shift = sum(1 for i in remove if i < span["start_row"])
            span["start_row"] -= shift
            span["end_row"] -= sum(1 for i in remove if i <= span["end_row"])
    return {"rows": grid, "cells": cell_grid, "ncols": ncols, "spans": spans,
            "bbox": [round(v, 1) for v in bbox],
            "cell_semantics": "text=单元格内容; \"\"=有框无文本; null=该行不存在此单元格"}


def _caption_blocks(blocks: list) -> dict:
    caps = {}
    for b in blocks:
        if b.get("type") == "caption" and b.get("text", "").strip():
            caps.setdefault(b["page"], []).append(b)
    return caps


def _attach_caption(page: int, bbox: list, caption_blocks: dict):
    """Attach the nearest Table/Figure caption above or below the table region.

    When the nearest caption is a Table caption *above* the bbox and another
    Table caption sits *below* at a comparable distance (<= 1.5x), the one
    below wins: two stacked tables whose captions sit under them (benchmark
    sample) must not have the upper caption attached to the lower grid.
    """
    best, best_dist, best_pos, best_table = None, None, None, False
    below_table = []
    tx0, ty0, tx1, ty1 = bbox
    for b in caption_blocks.get(page, []):
        cx0, cy0, cx1, cy1 = b["x0"], b["y0"], b["x1"], b["y1"]
        text = b["text"].strip()
        is_table_caption = bool(re.match(r"^(Table\s*(?:[A-Z]\.)?[1-9]\d*|表\s*[1-9]\d*)", text, re.IGNORECASE))
        overlap_x = min(tx1, cx1) - max(tx0, cx0)
        if overlap_x <= 0:
            # A caption centred on the page (not on the tabular) is still the
            # caption of the table directly above/below it; be lenient for
            # unambiguous "Table N" captions.
            if not is_table_caption and min(abs(tx0 - cx0), abs(tx1 - cx1)) > 60:
                continue
        if cy1 <= ty0:
            dist = ty0 - cy1
            pos = "above"
        elif ty1 <= cy0:
            dist = cy0 - ty1
            pos = "below"
        else:
            dist = 0.0
            pos = "overlap"
        if dist > 80:
            continue
        if is_table_caption and pos == "below":
            below_table.append((dist, b))
        if best_dist is None or dist < best_dist:
            best_dist, best, best_pos, best_table = dist, b, pos, is_table_caption
    if best_table and best_pos == "above" and below_table:
        nearest_below = min(below_table, key=lambda item: item[0])
        if nearest_below[0] <= best_dist * 1.5:
            best = nearest_below[1]
    if best is None:
        return "", "", []
    return (best.get("caption_full", best["text"]).strip(), best["id"],
            best.get("caption_blocks", [best["id"]]))


_TABLE_CAPTION_RE = re.compile(r"^(?:Table|TABLE|表)\s*(?:[A-Z]\.)?[1-9]\d*", re.IGNORECASE)


def _is_table_caption(text: str) -> bool:
    return bool(_TABLE_CAPTION_RE.match((text or "").strip()))


def _caption_line_start(ws: list, split_gap: float) -> bool:
    """True when a word row is (the start of) a Table/Figure caption line.

    Caption lines read like short-cell table rows ("Table | 7. | Object | ...")
    and would otherwise be absorbed into a neighbouring grid run, bridging two
    vertically separated tables or polluting a grid with caption words.
    """
    cells = _split_cells(ws, split_gap)
    if not cells:
        return False
    first = (cells[0][4] or "").strip()
    joined = " ".join((c[4] or "") for c in cells).strip()
    cap_re = r"^(?:Table|表)\s*(?:[A-Z]\.)?[1-9]\d*"
    fig_re = r"^(?:Fig(?:ure)?\.?|图)\s*(?:[A-Z]\.)?[1-9]\d*"
    return bool(re.match(cap_re, joined, re.I) or re.match(fig_re, joined, re.I)
                or re.match(cap_re, first, re.I) or re.match(fig_re, first, re.I))


def _caption_word_boxes(blocks: list) -> dict:
    """Per-page bboxes of caption and caption-continuation blocks.

    Table-detection runs are built from raw bbox words, so caption words would
    otherwise join the run; e.g. a wrapped caption continuation ("2007/2012
    test sets ... See also Ta-") bridges the vertical gap between two stacked
    tables and fuses them into one run.  Words inside these boxes are stripped
    before run detection.
    """
    boxes = {}
    for b in blocks:
        if b.get("type") not in ("caption", "caption_continuation") or b.get("chrome"):
            continue
        if b["x1"] <= b["x0"]:
            continue
        boxes.setdefault(b["page"], []).append((b["x0"], b["y0"], b["x1"], b["y1"]))
    return boxes


def _strip_caption_words(ws: list, boxes: list) -> list:
    """Remove words whose centre lies inside any caption block bbox."""
    if not boxes:
        return ws
    kept = []
    for w in ws:
        wx, wy = (w[0] + w[2]) / 2.0, (w[1] + w[3]) / 2.0
        if any(cx0 - 2 <= wx <= cx1 + 2 and cy0 - 2 <= wy <= cy1 + 2
               for (cx0, cy0, cx1, cy1) in boxes):
            continue
        kept.append(w)
    return kept


def _table_grid_has_data(rows: list) -> bool:
    """Reject prose/figure/author blocks masquerading as uncaptioned tables.

    A real numeric table without a nearby caption still has at least three
    rows, several numeric cells and relatively short cells.  Author lists,
    two-column prose, figure diagrams and wrapped reference entries (whose
    "cells" are full sentences split at a prose gap) fail at least one of
    these conditions.  Captioned tables bypass this check because the caption
    is the primary signal.
    """
    cells = [str(cell).strip() for row in rows for cell in row if str(cell).strip()]
    if len(cells) < 4:
        return False
    filled_rows = sum(1 for row in rows if any(str(c).strip() for c in row))
    if filled_rows < 3:
        return False
    # A real grid is dense: figure-diagram fragments (BERT Figure 3 token
    # rows) reconstruct as sparse "tables" with most cells empty (T15-2 has a
    # 0.60 fill ratio), while genuine captionless grids (ResNet's output-map
    # table, GPT-3's TOC block) are full.  Require >= 75% non-empty cells.
    if not rows or len(rows[0]) <= 0:
        return False
    if len(cells) / (len(rows) * len(rows[0])) < 0.75:
        return False
    numeric = sum(1 for cell in cells if re.search(r"\d", cell))
    if numeric < 3 or numeric / len(cells) < 0.30:
        return False
    lengths = sorted(len(cell) for cell in cells)
    median_len = lengths[len(lengths) // 2]
    if median_len > 40:
        return False
    # Sentence punctuation marks prose cells (wrapped reference lines), not
    # table cells; a real grid is overwhelmingly free of full stops.
    punct = sum(1 for cell in cells if re.search(r"[.!?。！？]", cell))
    if punct / len(cells) > 0.20:
        return False
    formula_like = sum(1 for cell in cells
                       if ("=" in cell
                           or re.search(r"\b(?:sin|cos|tan|log|lim|sum|exp|ln)\b", cell, re.I)
                           or re.search(r"[\u0391-\u03c9\u2200-\u22ff]", cell)))
    return formula_like / len(cells) <= 0.20


def _rescue_run(cap: dict, rows: list, cap_boxes: list, split_gap: float,
                max_gap: float):
    """Short-first-cell row run nearest an unclaimed Table caption.

    Tables whose label column is short but whose value column is a long quoted
    list (Table 6.2 religion word lists) fail the normal _cells_short filter.
    When a recognised Table caption has no grid yet, pull the nearest
    contiguous group of rows that split into >=2 cells with a short first cell
    (prose two-column lines have a long left cell and never qualify), keeping
    interior one-cell wrapped label lines.
    """
    cap_cy = (cap["y0"] + cap["y1"]) / 2.0
    cand = []
    for key, ws in rows:
        if _caption_line_start(ws, split_gap):
            continue
        ws2 = _strip_caption_words(ws, cap_boxes)
        if not ws2:
            continue
        cells = _split_cells(ws2, split_gap)
        if len(cells) >= 2 and _cells_short(cells[:1]):
            cand.append((key, ws2, cells))
    if len(cand) < 3:
        return None
    groups, cur = [], []
    for key, ws2, cells in cand:
        if cur and key - cur[-1][0] > max_gap:
            groups.append(cur)
            cur = []
        cur.append((key, ws2, cells))
    if cur:
        groups.append(cur)
    groups = [g for g in groups if len(g) >= 3]
    if not groups:
        return None
    group = min(groups, key=lambda g: abs((g[0][0] + g[-1][0]) / 2.0 - cap_cy))
    first_key, last_key = group[0][0], group[-1][0]
    if last_key > cap_cy + 230 or first_key < cap_cy - 230:
        return None
    expanded = []
    for key, ws in rows:
        if key < first_key or key > last_key:
            continue
        if _caption_line_start(ws, split_gap):
            continue
        ws2 = _strip_caption_words(ws, cap_boxes)
        if not ws2:
            continue
        cells = _split_cells(ws2, split_gap)
        if (len(cells) >= 2 and _cells_short(cells[:1])) or (
                len(cells) == 1 and len(cells[0][4]) <= 60):
            expanded.append((key, ws2, cells))
    return expanded if len(expanded) >= 3 else None


def _sided_cells_short(cells: list) -> bool:
    """Side-restricted table-row test used by the sided rescue.

    Looser than _cells_short: the label cell of a methods table can run to
    eight words ("WRRBM + BoW (bnc) (Dahl et al., 2012)") while every cell
    stays under 40 chars and at least one cell is a short value (<= 3 words).
    Prose lines in the caption's own column never qualify (their cells run
    much longer).
    """
    texts = [str(c[4] or "").strip() for c in cells if str(c[4] or "").strip()]
    if len(texts) < 2:
        return False
    if any(len(t.split()) > 8 for t in texts):
        return False
    if any(len(t) > 40 for t in texts):
        return False
    return any(len(t.split()) <= 3 for t in texts)


def _rescue_run_sided(cap: dict, rows: list, cap_boxes: list, split_gap: float,
                      max_gap: float, gutter: float):
    """Recover a table whose rows share baselines with the other column's prose.

    Normal run detection demands that *every* cell of a physical line be short;
    a table in one column beside running prose in the other never qualifies
    (GloVe Table 2: left column paragraphs and right column table rows sit on
    the same baselines).  The caption fixes the column side and the run is
    rebuilt from the words on that side only: consecutive rows whose side words
    split into >=2 short cells (or one short cell, kept as an interior header
    or label) form the run, and the column x alignment of those cells becomes
    the table grid.
    """
    cap_cy = (cap["y0"] + cap["y1"]) / 2.0
    side = "right" if cap["x0"] >= gutter else "left"
    cand = []
    for key, ws in rows:
        if _caption_line_start(ws, split_gap):
            continue
        ws2 = _strip_caption_words(ws, cap_boxes)
        if not ws2:
            continue
        side_ws = [w for w in ws2 if (w[0] >= gutter if side == "right"
                                      else w[2] <= gutter)]
        if not side_ws:
            continue
        cells = _split_cells(side_ws, split_gap)
        if (len(cells) >= 2 and _sided_cells_short(cells)) or (
                len(cells) == 1 and len(cells[0][4]) <= 60):
            cand.append((key, side_ws, cells))
    if len(cand) < 3:
        return None
    groups, cur = [], []
    for key, sw, cells in cand:
        if cur and key - cur[-1][0] > max_gap:
            groups.append(cur)
            cur = []
        cur.append((key, sw, cells))
    if cur:
        groups.append(cur)
    # Only runs with real multi-cell rows are grids; a run of lone single-cell
    # lines (a title stack in the caption's column, e.g. the page header) is
    # never a table, however close to the caption it sits.
    groups = [g for g in groups if len(g) >= 3
              and sum(1 for _, _, cells in g if len(cells) >= 2) >= 2]
    if not groups:
        return None
    # Prefer the nearest qualifying run BELOW the caption (tables under their
    # captions); an above-caption run is only used when nothing below exists.
    below = [g for g in groups if g[0][0] >= cap_cy - 10]
    group = min(below or groups,
                key=lambda g: abs((g[0][0] + g[-1][0]) / 2.0 - cap_cy))
    first_key, last_key = group[0][0], group[-1][0]
    if last_key > cap_cy + 230 or first_key < cap_cy - 230:
        return None
    expanded = []
    for key, ws in rows:
        if key < first_key or key > last_key:
            continue
        if _caption_line_start(ws, split_gap):
            continue
        ws2 = _strip_caption_words(ws, cap_boxes)
        if not ws2:
            continue
        side_ws = [w for w in ws2 if (w[0] >= gutter if side == "right"
                                      else w[2] <= gutter)]
        if not side_ws:
            continue
        cells = _split_cells(side_ws, split_gap)
        if (len(cells) >= 2 and _sided_cells_short(cells)) or (
                len(cells) == 1 and len(cells[0][4]) <= 60):
            expanded.append((key, side_ws, cells))
    return expanded if len(expanded) >= 3 else None


def _table_run_regions(pdf_path: Path, page_set=None) -> list:
    """Rectangles of short-cell vertical runs, detected from bbox words.

    Mirrors the run-detection step of `_detect_tables_bbox` (rows of >=2 short
    cells within a tight vertical band) so that classification can refuse
    heading status to table cells ("Method" header cells, "1.7 M" data cells)
    *before* the semantic pass runs.  Returns [(page, x0, y0, x1, y1), ...].
    """
    regions = []
    try:
        pages, _ = _parse_bbox_words(pdf_path, page_set)
    except Exception:
        return regions
    split_gap = 8.0
    for page in sorted(pages):
        words = pages[page]
        if len(words) < 4:
            continue
        rows = _bbox_rows(words)
        heights = [w[3] - w[1] for w in words if w[3] > w[1]]
        line_h = _median(heights) or 8.0
        cand = []
        for key, ws in rows:
            if _caption_line_start(ws, split_gap):
                continue
            cells = _split_cells(ws, split_gap)
            if len(cells) >= 2 and _cells_short(cells):
                cand.append((key, ws, cells))
        runs = []
        cur = []
        prev_key = None
        max_gap = max(line_h * 3.2, 12.0)
        for key, ws, cells in cand:
            if cur and prev_key is not None and (key - prev_key) > max_gap:
                runs.append(cur)
                cur = []
            cur.append((key, ws, cells))
            prev_key = key
        if cur:
            runs.append(cur)
        for run in runs:
            if len(run) < 2:
                continue
            regions.append((page,
                            min(w[0] for _, ws, _ in run for w in ws),
                            min(w[1] for _, ws, _ in run for w in ws),
                            max(w[2] for _, ws, _ in run for w in ws),
                            max(w[3] for _, ws, _ in run for w in ws)))
    return regions


def _mark_table_run_blocks(pdf_path: Path, blocks: list, page_set=None) -> int:
    """Flag blocks that sit inside a detected table-cell run (`table_run`).

    Only short, cell-like blocks fully contained in a run rectangle are
    flagged: a full-width body line or a heading that merely passes through
    the run's y-range is left alone.  Blocks that read like real headings
    (lettered appendix titles, numbered headings with a real title word,
    multi-word capitalized lines) are never flagged, even inside a run, so a
    section title is never demoted by an adjacent table — only bare cell
    words such as "Method" or data cells such as "1.7 M" are.
    """
    regions = _table_run_regions(pdf_path, page_set)
    if not regions:
        return 0
    by_page = {}
    for page, x0, y0, x1, y1 in regions:
        by_page.setdefault(page, []).append((x0, y0, x1, y1))
    marks = 0
    for b in blocks:
        text = b.get("text", "").strip()
        if not text or len(text) > 40 or b.get("type") not in (None, "text"):
            continue
        norm = _collapse_appendix(text)
        if _APPENDIX_HEADING_RE.match(norm) or _REF_END_APPENDIX_RE.match(norm):
            continue  # lettered appendix heading
        numbered = re.match(r"^\d+(?:\.\d+)*[\.\)]?\s+(.+)$", norm)
        if numbered and len(numbered.group(1).strip()) > 2:
            continue  # numbered heading with a real title word
        tokens = [w for w in norm.split() if any(c.isalpha() for c in w)]
        if (len(tokens) >= 3
                and sum(1 for w in tokens if w[:1].isupper()) >= 2):
            continue  # multi-word capitalized title line
        for rx0, ry0, rx1, ry1 in by_page.get(b["page"], []):
            if not (rx0 - 4 <= b["x0"] and b["x1"] <= rx1 + 4):
                continue
            cy = (b["y0"] + b["y1"]) / 2.0
            if not (ry0 - 2 <= cy <= ry1 + 2):
                continue
            if not re.search(r"[A-Za-z\u4e00-\u9fff]", text) and not re.search(r"\d", text):
                continue
            b["table_run"] = True
            marks += 1
            break
    return marks


def _detect_tables_bbox(pdf_path: Path, blocks: list, page_set=None) -> list:
    """Reconstruct table grids from pdftotext -bbox word coordinates.

    The evaluation sandbox has neither PyMuPDF nor pdfplumber, so a 2-column
    numeric table must be rebuilt from word geometry alone. Steps per page:
      1. group words into physical lines by y-centre;
      2. split each line into cells at >=8pt horizontal gaps;
      3. keep "table-like" rows (>=2 cells, short cell text — this rejects the
         two-column body, whose left/right segments are long sentences);
      4. collect vertical runs of such rows and cluster word x-centres into the
         modal number of columns, assigning every word back to its column.
    Returns one dict per table with page, bbox, equal-length `rows` and `cells`
    (text / "" bordered-empty / null absent), `ncols`, method/confidence and an
    associated caption when one is nearby.  page_set restricts to the budget.
    """
    tables = []
    try:
        pages, _ = _parse_bbox_words(pdf_path, page_set)
    except Exception:
        return tables
    caption_blocks = _caption_blocks(blocks)
    claimed = set()  # caption blocks already attached to an emitted table
    split_gap = 8.0
    for page in sorted(pages):
        words = pages[page]
        if len(words) < 4:
            continue
        page_gutter = _word_gutter(words)
        caption_by_id = {cap["id"]: cap for values in caption_blocks.values() for cap in values}
        cap_boxes = _caption_word_boxes(blocks).get(page, [])
        rows = _bbox_rows(words)
        heights = [w[3] - w[1] for w in words if w[3] > w[1]]
        line_h = _median(heights) or 8.0
        cand = []
        for key, ws in rows:
            if _caption_line_start(ws, split_gap):
                continue
            ws2 = _strip_caption_words(ws, cap_boxes)
            if not ws2:
                continue
            cells = _split_cells(ws2, split_gap)
            if len(cells) >= 2 and _cells_short(cells):
                cand.append((key, ws2, cells))
        runs = []
        cur = []
        prev_key = None
        max_gap = max(line_h * 3.2, 12.0)
        for key, ws, cells in cand:
            if cur and prev_key is not None and (key - prev_key) > max_gap:
                runs.append(cur)
                cur = []
            cur.append((key, ws, cells))
            prev_key = key
        if cur:
            runs.append(cur)
        ti = 0
        for run in runs:
            if len(run) < 2:
                continue
            # Keep an interior one-cell line: it can be a vertically centred
            # multirow label (Control/Ours in the reproduced case).
            first_key, last_key = run[0][0], run[-1][0]
            expanded = []
            for key, ws in rows:
                if first_key <= key <= last_key:
                    if _caption_line_start(ws, split_gap):
                        continue
                    ws2 = _strip_caption_words(ws, cap_boxes)
                    if not ws2:
                        continue
                    cells = _split_cells(ws2, split_gap)
                    if (len(cells) >= 2 and _cells_short(cells)) or (
                            len(cells) == 1 and len(cells[0][4]) <= 40):
                        expanded.append((key, ws2, cells))
            if not expanded:
                continue
            # A physical row can contain unrelated prose in the left column and
            # a real table in the right.  If its nearby caption belongs wholly
            # to one side of the detected gutter, restrict the run to that side.
            # Full-width captions leave the run untouched (e.g. table*).
            # A left-aligned caption under a full-width centred table must NOT
            # trigger the restriction: check the caption's opposite side — if
            # its cells read like prose (several words per cell), they are the
            # stray column; if they are short (numbers/headers), the table
            # legitimately spans the gutter and the whole run is kept.
            rough_bbox = [min(w[0] for _, ws, _ in expanded for w in ws),
                          min(w[1] for _, ws, _ in expanded for w in ws),
                          max(w[2] for _, ws, _ in expanded for w in ws),
                          max(w[3] for _, ws, _ in expanded for w in ws)]
            rough_caption, rough_caption_id, _rough_caption_blocks = _attach_caption(page, rough_bbox, caption_blocks)
            cap = caption_by_id.get(rough_caption_id)
            if cap and page_gutter is not None:
                side = None
                if cap["x0"] >= page_gutter:
                    side = "right"
                elif cap["x1"] <= page_gutter:
                    side = "left"
                if side:
                    opposite = "left" if side == "right" else "right"
                    opp_cells = []
                    for key, ws, _ in expanded:
                        opp_ws = [w for w in ws if (w[2] <= page_gutter if opposite == "left"
                                                    else w[0] >= page_gutter)]
                        for grp in _split_cells(opp_ws, split_gap):
                            t = str(grp[4] or "").strip()
                            if t:
                                opp_cells.append(t)
                    opp_median_words = _median([len(c.split()) for c in opp_cells]) if opp_cells else 0.0
                    if opp_median_words > 4:
                        localized = []
                        for key, ws, _ in expanded:
                            local_ws = [w for w in ws if (w[0] >= page_gutter if side == "right"
                                                         else w[2] <= page_gutter)]
                            if not local_ws:
                                continue
                            cells = _split_cells(local_ws, split_gap)
                            if cells:
                                localized.append((key, local_ws, cells))
                        expanded = localized
            grid = _grid_from_run(expanded, split_gap)
            if not grid:
                continue
            ti += 1
            caption, caption_block, caption_block_ids = _attach_caption(page, grid["bbox"], caption_blocks)
            # A run can reach across the gutter by merging a real table with
            # figure fragments from the neighbouring column (Table 3 beside
            # Figure 5; Tables 7/8 beside Figure 6/7 tick labels); the nearest
            # caption is then a *Figure* caption.  Strip the figure caption's
            # side (its labels) and rebuild the other side as its own grid(s),
            # re-split by vertical gap so two vertically separated tables stay
            # two tables.  A genuine full-width table never triggers this: its
            # caption is a Table caption, and a full-width Table caption that
            # spans the gutter has no side at all.
            if (page_gutter is not None and caption and not _is_table_caption(caption)
                    and caption_block):
                cap_obj = caption_by_id.get(caption_block)
                cap_side = None
                if cap_obj is not None:
                    if cap_obj["x0"] >= page_gutter:
                        cap_side = "right"
                    elif cap_obj["x1"] <= page_gutter:
                        cap_side = "left"
                if cap_side is not None:
                    any_left = any_right = False
                    for _key, _ws, cells in expanded:
                        for c in cells:
                            if (c[0] + c[1]) / 2 < page_gutter:
                                any_left = True
                            else:
                                any_right = True
                    if any_left and any_right:
                        emitted = 0
                        opposite = "left" if cap_side == "right" else "right"
                        side_rows = []
                        for key, ws, _cells in expanded:
                            local_ws = [w for w in ws if (w[0] >= page_gutter if opposite == "right"
                                                          else w[2] <= page_gutter)]
                            if not local_ws:
                                continue
                            local_cells = _split_cells(local_ws, split_gap)
                            if local_cells:
                                side_rows.append((key, local_ws, local_cells))
                        # Re-split the side-restricted rows by vertical gap.
                        sub_runs = []
                        cur2, prev_key2 = [], None
                        for key, ws2, cells2 in side_rows:
                            if cur2 and prev_key2 is not None and (key - prev_key2) > max_gap:
                                sub_runs.append(cur2)
                                cur2 = []
                            cur2.append((key, ws2, cells2))
                            prev_key2 = key
                        if cur2:
                            sub_runs.append(cur2)
                        for sub in sub_runs:
                            if len(sub) < 2:
                                continue
                            grid2 = _grid_from_run(sub, split_gap)
                            if not grid2:
                                continue
                            cap2, capb2, capbs2 = _attach_caption(page, grid2["bbox"], caption_blocks)
                            if cap2 and not _is_table_caption(cap2):
                                continue
                            if not cap2 and not _table_grid_has_data(grid2["rows"]):
                                continue
                            tables.append({
                                "id": f"T{page:02d}-{ti}",
                                "page": page,
                                "bbox": grid2["bbox"],
                                "rows": grid2["rows"],
                                "cells": grid2.get("cells"),
                                "cell_semantics": grid2.get("cell_semantics", ""),
                                "ncols": grid2["ncols"],
                                "spans": grid2.get("spans", []),
                                "method": "bbox-grid",
                                "confidence": "medium" if not grid2.get("spans") else "low",
                                "caption": cap2,
                                "caption_block": capb2,
                                "caption_blocks": capbs2,
                                "note": ("Cell/row spans inferred from geometry; inspect source."
                                         if grid2.get("spans") else ""),
                                "text": "\n".join(" | ".join(r) for r in grid2["rows"]),
                            })
                            ti += 1
                            emitted += 1
                            claimed.add(capb2)
                            claimed.update(capbs2)
                        if emitted:
                            continue
            # Two real tables side by side, each with its own Table caption
            # (bert p7: Table 2 left, Table 4 right): the merged cross-gutter
            # run must be split by the gutter and each side emitted with its
            # own caption, restricted to that side.  A genuine full-width
            # table never triggers this (its caption has no side), and a run
            # whose other side is prose has no second Table caption nearby.
            if (page_gutter is not None and caption and _is_table_caption(caption)
                    and caption_block):
                cap_obj = caption_by_id.get(caption_block)
                cap_side = None
                if cap_obj is not None:
                    if cap_obj["x0"] >= page_gutter:
                        cap_side = "right"
                    elif cap_obj["x1"] <= page_gutter:
                        cap_side = "left"
                any_left = any_right = False
                for _key, _ws, cells in expanded:
                    for c in cells:
                        if (c[0] + c[1]) / 2 < page_gutter:
                            any_left = True
                        else:
                            any_right = True
                other_cap = None
                # The split applies to vertically misaligned tables: one
                # caption intrudes into the merged run's y-span (bert p7 —
                # Table 2 is taller than Table 4, so Table 4's caption sits
                # beside Table 2's lower rows).  Two same-height tables with
                # both captions below (resnet p12, Tables 13/14) keep the
                # pre-existing single-grid behaviour.
                if (cap_side and any_left and any_right and cap_obj is not None
                        and cap_obj["y0"] <= grid["bbox"][3] + 2
                        and cap_obj["y1"] >= grid["bbox"][1] - 2):
                    run_y0, run_y1 = grid["bbox"][1], grid["bbox"][3]
                    for oc in caption_blocks.get(page, []):
                        if oc["id"] in claimed or oc["id"] == cap_obj["id"]:
                            continue
                        otext = (oc.get("caption_full") or oc.get("text", "")).strip()
                        if not _is_table_caption(otext):
                            continue
                        oside = ("right" if oc["x0"] >= page_gutter
                                 else "left" if oc["x1"] <= page_gutter else None)
                        if oside is None or oside == cap_side:
                            continue
                        if not (run_y0 - 80 <= oc["y0"] <= run_y1 + 80):
                            continue
                        other_cap = oc
                        break
                if other_cap is not None:
                    emitted = 0
                    for side in ("left", "right"):
                        side_rows = []
                        for key, ws, _cells in expanded:
                            local_ws = [w for w in ws if (w[0] >= page_gutter if side == "right"
                                                          else w[2] <= page_gutter)]
                            if not local_ws:
                                continue
                            local_cells = _split_cells(local_ws, split_gap)
                            if local_cells:
                                side_rows.append((key, local_ws, local_cells))
                        # Re-split the side-restricted rows by vertical gap so
                        # two vertically separated tables stay two tables.
                        sub_runs = []
                        cur2, prev_key2 = [], None
                        for key, ws2, cells2 in side_rows:
                            if cur2 and prev_key2 is not None and (key - prev_key2) > max_gap:
                                sub_runs.append(cur2)
                                cur2 = []
                            cur2.append((key, ws2, cells2))
                            prev_key2 = key
                        if cur2:
                            sub_runs.append(cur2)
                        side_caps = {page: [c for c in caption_blocks.get(page, [])
                                            if (c["x0"] >= page_gutter if side == "right"
                                                else c["x1"] <= page_gutter)]}
                        for sub in sub_runs:
                            if len(sub) < 2:
                                continue
                            grid2 = _grid_from_run(sub, split_gap)
                            if not grid2:
                                continue
                            cap2, capb2, capbs2 = _attach_caption(page, grid2["bbox"], side_caps)
                            if not cap2 or not _is_table_caption(cap2):
                                continue
                            tables.append({
                                "id": f"T{page:02d}-{ti}",
                                "page": page,
                                "bbox": grid2["bbox"],
                                "rows": grid2["rows"],
                                "cells": grid2.get("cells"),
                                "cell_semantics": grid2.get("cell_semantics", ""),
                                "ncols": grid2["ncols"],
                                "spans": grid2.get("spans", []),
                                "method": "bbox-grid",
                                "confidence": "medium" if not grid2.get("spans") else "low",
                                "caption": cap2,
                                "caption_block": capb2,
                                "caption_blocks": capbs2,
                                "note": ("Cell/row spans inferred from geometry; inspect source."
                                         if grid2.get("spans") else ""),
                                "text": "\n".join(" | ".join(r) for r in grid2["rows"]),
                            })
                            ti += 1
                            emitted += 1
                            claimed.add(capb2)
                            claimed.update(capbs2)
                    if emitted:
                        continue
            if caption and not _is_table_caption(caption):
                # A nearby Figure caption is not a table caption.  The bbox
                # run was prose/formula/figure fragments, not a table.
                continue
            if not caption and not _table_grid_has_data(grid["rows"]):
                continue
            tables.append({
                "id": f"T{page:02d}-{ti}",
                "page": page,
                "bbox": grid["bbox"],
                "rows": grid["rows"],
                "cells": grid.get("cells"),
                "cell_semantics": grid.get("cell_semantics", ""),
                "ncols": grid["ncols"],
                "spans": grid.get("spans", []),
                "method": "bbox-grid",
                "confidence": "medium" if not grid.get("spans") else "low",
                "caption": caption,
                "caption_block": caption_block,
                "caption_blocks": caption_block_ids,
                "note": ("Cell/row spans inferred from geometry; inspect source."
                         if grid.get("spans") else ""),
                "text": "\n".join(" | ".join(r) for r in grid["rows"]),
            })
            claimed.add(caption_block)
            claimed.update(caption_block_ids)
        # Rescue: a recognised Table caption in the body text that no grid
        # claimed yet ("Table 6.2: Shows the ten most favored words ...")
        # pulls the nearest short-first-cell run above/below it and attaches
        # to that grid.  Body prose never qualifies (long left cell).
        for cap in caption_blocks.get(page, []):
            cap_text = (cap.get("caption_full") or cap.get("text", "")).strip()
            if not _is_table_caption(cap_text) or cap["id"] in claimed:
                continue
            run = _rescue_run(cap, rows, cap_boxes, split_gap, max_gap)
            if not run and page_gutter is not None:
                # A caption that sits wholly on one side of the gutter can
                # belong to a table whose rows share baselines with prose in
                # the opposite column: rebuild the run from the caption's side
                # only (column x alignment of the side words).
                if cap["x0"] >= page_gutter or cap["x1"] <= page_gutter:
                    run = _rescue_run_sided(cap, rows, cap_boxes, split_gap,
                                            max_gap, page_gutter)
            if not run:
                continue
            grid = _grid_from_run(run, split_gap)
            if not grid or not grid.get("bbox"):
                continue
            caption2, caption_block2, caption_block_ids2 = _attach_caption(
                page, grid["bbox"], caption_blocks)
            if not caption2 or not _is_table_caption(caption2):
                continue
            if caption_block2 in claimed:
                continue
            ti += 1
            tables.append({
                "id": f"T{page:02d}-{ti}",
                "page": page,
                "bbox": grid["bbox"],
                "rows": grid["rows"],
                "cells": grid.get("cells"),
                "cell_semantics": grid.get("cell_semantics", ""),
                "ncols": grid["ncols"],
                "spans": grid.get("spans", []),
                "method": "bbox-grid",
                "confidence": "low",
                "caption": caption2,
                "caption_block": caption_block2,
                "caption_blocks": caption_block_ids2,
                "note": ("Caption-driven rescue: long label cells kept whole; "
                         "inspect source."),
                "text": "\n".join(" | ".join(r) for r in grid["rows"]),
            })
            claimed.add(caption_block2)
            claimed.update(caption_block_ids2)
    # One caption must not be claimed by several grid runs: a stray short-cell
    # run (e.g. Figure 4 axis labels between the plot and the Table 1 caption)
    # can attach the same caption as the real table.  Keep the most
    # substantial grid (most rows) and drop the duplicates.
    by_caption = {}
    for table in tables:
        cb = table.get("caption_block")
        if cb:
            by_caption.setdefault(cb, []).append(table)
    drop_ids = set()
    for members in by_caption.values():
        if len(members) <= 1:
            continue
        members.sort(key=lambda t: (len(t.get("rows", [])), t.get("page")))
        for t in members[:-1]:
            drop_ids.add(t["id"])
    if drop_ids:
        tables = [t for t in tables if t["id"] not in drop_ids]
    # Explicitly numbered 2a/2b (or similar) continuations retain separate
    # tables/pages and receive a non-destructive grouping key.
    groups = {}
    for table in tables:
        match = re.search(r"\bTable\s+(\d+)([a-z])\b", table.get("caption", ""), re.I)
        if match:
            groups.setdefault(match.group(1), []).append((match.group(2).lower(), table))
    for number, members in groups.items():
        for part, table in sorted(members, key=lambda item: item[1]["page"]):
            table["continuation_group"] = f"Table-{number}"
            table["continuation_part"] = part
            table["continuation_pages"] = sorted({t["page"] for _, t in members})
    # Captions like "Table 2 (Continued)" / "表 2（续）" also mark a cross-page
    # continuation even without a letter suffix.  Rows are never merged; the
    # grouping key and part marker only link the parts for the reader.
    for table in tables:
        caption = table.get("caption", "") or ""
        match = re.search(r"\b(?:Table|表)\s*(\d+)\b", caption, re.I)
        if match and re.search(r"continued|cont\.?\b|续", caption, re.I):
            table["continuation_group"] = f"Table-{match.group(1)}"
            table.setdefault("continuation_part", "continued")
            note = "Explicit continuation caption; grouped by base table number (rows kept separate)."
            table["note"] = (table.get("note") + " " if table.get("note") else "") + note
    group_pages = {}
    for table in tables:
        group = table.get("continuation_group")
        if group:
            group_pages.setdefault(group, set()).add(table["page"])
    for table in tables:
        group = table.get("continuation_group")
        if group:
            table["continuation_pages"] = sorted(group_pages[group])
    return tables


def _extract_tables(pdf_path: Path, blocks: list, page_set=None) -> list:
    """Use the validated bbox grid first; native finders are fallback only.

    This keeps table provenance aligned with the same word-coordinate blocks
    used for captions and reading order.  Native extraction is attempted only
    when no bbox grid could be reconstructed.  page_set restricts detection to
    the parsing budget.
    """
    tables = _detect_tables_bbox(pdf_path, blocks, page_set)
    if tables:
        return tables
    if not _fallback_only():
        fitz = _try_import_fitz()
        if fitz:
            tables = _tables_from_fitz(pdf_path, fitz, page_set)
            if tables:
                return _complete_native_tables(tables, blocks)
        plumber = _try_import_pdfplumber()
        if plumber:
            tables = _tables_from_pdfplumber(pdf_path, plumber, page_set)
            if tables:
                return _complete_native_tables(tables, blocks)
    return []


def _complete_native_tables(tables: list, blocks: list) -> list:
    """Add common evidence fields and captions to native table-finder output.

    Native finders report an empty *bordered* cell as None/""; a column the row
    does not reach at all is absent.  cells therefore maps bordered-empty to ""
    and pads missing columns with null, matching the bbox-grid semantics.
    """
    captions = _caption_blocks(blocks)
    for table in tables:
        rows = table.get("rows") or []
        raw_cells = table.get("cells") or table.get("rows") or []
        ncols = max((len(row) for row in rows), default=0)
        table["rows"] = [list(row) + [""] * (ncols - len(row)) for row in rows]
        table["cells"] = [list(row) + [None] * (ncols - len(row)) for row in raw_cells]
        table["cell_semantics"] = table.get(
            "cell_semantics",
            "text=单元格内容; \"\"=有框无文本; null=该行不存在此单元格")
        table["ncols"] = ncols
        table["text"] = "\n".join(" | ".join(str(cell) for cell in row) for row in rows)
        table.setdefault("spans", [])
        table.setdefault("note", "")
        if table.get("bbox") and not table.get("caption"):
            caption, caption_block, caption_block_ids = _attach_caption(table["page"], table["bbox"], captions)
            table["caption"] = caption
            table["caption_block"] = caption_block
            table["caption_blocks"] = caption_block_ids
        else:
            table.setdefault("caption", "")
            table.setdefault("caption_block", "")
            table.setdefault("caption_blocks", [])
    return tables


def _tables_from_fitz(pdf_path: Path, fitz, page_set=None) -> list:
    tables = []
    try:
        doc = fitz.open(str(pdf_path))
        for pno, page in enumerate(doc, start=1):
            if page_set is not None and pno not in page_set:
                continue
            try:
                found = page.find_tables()
                for ti, tab in enumerate(found.tables, start=1):
                    rows = tab.extract() or []
                    if rows:
                        tables.append({
                            "id": f"T{pno:02d}-{ti}", "page": pno,
                            "bbox": [round(v, 1) for v in tab.bbox],
                            # None = bordered empty cell inside the detected grid.
                            "rows": [[c if c is not None else "" for c in r] for r in rows],
                            "cells": [[c if c is not None else "" for c in r] for r in rows],
                            "ncols": max((len(r) for r in rows), default=0),
                            "method": "fitz.find_tables",
                            "confidence": "high",
                        })
            except Exception:
                pass
        doc.close()
    except Exception:
        pass
    return tables


def _tables_from_pdfplumber(pdf_path: Path, plumber, page_set=None) -> list:
    tables = []
    try:
        with plumber.open(str(pdf_path)) as pdf:
            for pno, page in enumerate(pdf.pages, start=1):
                if page_set is not None and pno not in page_set:
                    continue
                for ti, tab in enumerate(page.extract_tables(), start=1):
                    if tab:
                        tables.append({
                            "id": f"T{pno:02d}-{ti}", "page": pno,
                            "bbox": None,
                            # None = bordered empty cell inside the detected grid.
                            "rows": [[c if c is not None else "" for c in r] for r in tab],
                            "cells": [[c if c is not None else "" for c in r] for r in tab],
                            "ncols": max((len(r) for r in tab), default=0),
                            "method": "pdfplumber.extract_tables",
                            "confidence": "medium",
                        })
    except Exception:
        pass
    return tables


def _detect_figures_render(pdf_path: Path, blocks: list, page_set=None) -> list:
    """Fallback figure-region detection with pdftoppm + PIL.

    Renders each (in-scope) page to a low-resolution grayscale image, masks out
    regions already covered by extracted text words, and reports the remaining
    large connected components as figure/graphic regions. This covers
    vector/raster figures when PyMuPDF is unavailable, at the cost of a
    per-page render.  Marked method="render-ink" and confidence="low".
    """
    figures = []
    if not blocks:
        # On a scanned page there is no text mask, so the whole page would be
        # reported as one figure. Only run this heuristic when a text layer exists.
        return figures
    try:
        from PIL import Image
    except Exception:
        return figures
    pdftoppm = C.find_tool("pdftoppm")
    if not pdftoppm:
        return figures
    import tempfile
    try:
        with tempfile.TemporaryDirectory(prefix="figdetect") as td:
            td = Path(td)
            argv = [pdftoppm, "-png", "-gray", "-r", "72"]
            prange = _contiguous_range(page_set)
            if prange:
                argv += ["-f", str(prange[0]), "-l", str(prange[1])]
            argv += [str(pdf_path), str(td / "pg")]
            rc, _, _ = C.run_cmd(argv, timeout=600)
            if rc != 0:
                return figures
            for png in sorted(td.glob("pg-*.png")):
                page = int(re.sub(r"\D", "", png.stem.split("-")[-1]) or 0)
                if page <= 0 or (page_set is not None and page not in page_set):
                    continue
                try:
                    img = Image.open(png).convert("L")
                    w, h = img.size
                    pix = img.load()
                    # mask text-covered bands (word bboxes scaled 72dpi -> 1px/pt)
                    text_px = []
                    for b in blocks:
                        if b["page"] == page and b["type"] != "figure":
                            text_px.append((b["x0"], b["y0"], b["x1"], b["y1"]))
                    mask = [[False] * w for _ in range(h)]
                    for (x0, y0, x1, y1) in text_px:
                        X0, Y0 = max(0, int(x0)), max(0, int(y0))
                        X1, Y1 = min(w, int(x1) + 1), min(h, int(y1) + 1)
                        for yy in range(Y0, Y1):
                            row = mask[yy]
                            for xx in range(X0, X1):
                                row[xx] = True
                    # connected components of dark pixels not covered by text
                    seen = set()
                    for y in range(0, h, 2):
                        for x in range(0, w, 2):
                            if mask[y][x] or (x, y) in seen:
                                continue
                            try:
                                if pix[x, y] >= 200:
                                    continue
                            except Exception:
                                continue
                            stack = [(x, y)]
                            comp = []
                            while stack:
                                cx, cy = stack.pop()
                                if (cx, cy) in seen:
                                    continue
                                seen.add((cx, cy))
                                try:
                                    if pix[cx, cy] >= 200 or mask[cy][cx]:
                                        continue
                                except Exception:
                                    continue
                                comp.append((cx, cy))
                                for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2)):
                                    nx, ny = cx + dx, cy + dy
                                    if 0 <= nx < w and 0 <= ny < h:
                                        stack.append((nx, ny))
                            if len(comp) >= 150:
                                x0 = min(c[0] for c in comp); x1 = max(c[0] for c in comp)
                                y0 = min(c[1] for c in comp); y1 = max(c[1] for c in comp)
                                bw, bh = x1 - x0, y1 - y0
                                if bw > 8 and bh > 8 and (bw > 60 or bh > 60):
                                    figures.append({
                                        "id": f"F{page:02d}-{len(figures)+1}", "page": page,
                                        "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                                        "block": f"IMG{page:04d}R", "method": "render-ink",
                                        "confidence": "low",
                                    })
                except Exception:
                    continue
    except Exception:
        pass

    # Merge overlapping/nested components (e.g. a figure border and the line art
    # inside it are separate connected components but one figure).
    merged = []
    for f in sorted(figures, key=lambda f: (f["page"], f["bbox"][0], f["bbox"][1])):
        placed = False
        for m in merged:
            if m["page"] != f["page"]:
                continue
            ax0, ay0, ax1, ay1 = m["bbox"]
            bx0, by0, bx1, by1 = f["bbox"]
            inter_x = max(0, min(ax1, bx1) - max(ax0, bx0))
            inter_y = max(0, min(ay1, by1) - max(ay0, by0))
            area_b = max(1, (bx1 - bx0) * (by1 - by0))
            if inter_x * inter_y / area_b >= 0.35:
                m["bbox"] = [min(ax0, bx0), min(ay0, by0), max(ax1, bx1), max(ay1, by1)]
                placed = True
                break
        if not placed:
            merged.append(f)
    return merged


def _extract_figures(pdf_path: Path, blocks: list, tables: list | None = None,
                     page_set=None) -> list:
    figures = []
    for b in blocks:
        if b["type"] == "figure":
            figures.append({"id": f"F{b['page']:02d}-{len(figures)+1}", "page": b["page"],
                            "bbox": [b["x0"], b["y0"], b["x1"], b["y1"]], "block": b["id"],
                            "method": "fitz-images"})
    if not figures:
        figures = _detect_figures_render(pdf_path, blocks, page_set)
    # A repeated image placement is recognised only once: two figure records
    # with the same page and (nearly) the same bbox are one figure.
    seen_boxes = set()
    dedup = []
    for f in figures:
        if not f.get("bbox"):
            dedup.append(f)
            continue
        key = (f["page"], tuple(round(v, 1) for v in f["bbox"]))
        if key in seen_boxes:
            continue
        seen_boxes.add(key)
        dedup.append(f)
    figures = dedup
    # Ruled table borders survive the text mask as ink components and would
    # otherwise be reported as captionless figures.  Drop any ink component
    # that sits (almost) entirely inside a reconstructed table's bbox.
    if tables:
        kept = []
        for f in figures:
            inside = False
            fx0, fy0, fx1, fy1 = f["bbox"] or [0, 0, 0, 0]
            f_area = max(1.0, (fx1 - fx0) * (fy1 - fy0))
            for t in tables:
                if t.get("page") != f["page"] or not t.get("bbox"):
                    continue
                tx0, ty0, tx1, ty1 = t["bbox"]
                inter_x = max(0.0, min(fx1, tx1) - max(fx0, tx0))
                inter_y = max(0.0, min(fy1, ty1) - max(fy0, ty0))
                if inter_x * inter_y >= 0.7 * f_area:
                    inside = True
                    break
            if not inside:
                kept.append(f)
        figures = kept
    # One figure per "Figure N:" caption.  Every ink fragment sitting just
    # above the caption (within 150pt, horizontally overlapping) is a panel of
    # that figure — a diagram whose encoder/decoder panels were extracted as
    # separate components, or the panels of a multi-panel figure — and they
    # merge into ONE entry whose bbox is their union.  Captionless ink
    # fragments are panel remnants/table rules, not figures, and are not
    # emitted.  Lettered appendix captions ("Figure G.20: ...") count as
    # figures even though their text-box artwork has no raster strokes.
    captions = [b for b in blocks if b["type"] == "caption"
                and re.match(r"^(?:Fig(?:ure)?\.?\s*(?:[A-Z]\.)?[1-9]\d*|图\s*[1-9]\d*)",
                             b["text"], re.I)]
    panels = {cap["id"]: [] for cap in captions}
    for f in figures:
        if not f.get("bbox"):
            continue
        for cap in captions:
            if f["page"] != cap["page"]:
                continue
            if not (f["bbox"][3] <= cap["y0"] and cap["y0"] - f["bbox"][3] <= 150):
                continue
            if min(f["bbox"][2], cap["x1"]) - max(f["bbox"][0], cap["x0"]) <= 0:
                continue
            panels[cap["id"]].append(f)
            break
    out = []
    for cap in captions:
        parts = sorted(panels[cap["id"]], key=lambda f: (f["bbox"][1], f["bbox"][0]))
        caption = cap.get("caption_full", cap["text"])
        if parts:
            x0 = min(f["bbox"][0] for f in parts)
            y0 = min(f["bbox"][1] for f in parts)
            x1 = max(f["bbox"][2] for f in parts)
            y1 = max(f["bbox"][3] for f in parts)
            out.append({
                "id": f"F{cap['page']:02d}-{len(out)+1}", "page": cap["page"],
                "bbox": [round(v, 1) for v in (x0, y0, x1, y1)],
                "block": cap["id"],
                "method": parts[0].get("method", "render-ink"),
                "caption": caption, "caption_block": cap["id"],
                "caption_blocks": cap.get("caption_blocks", [cap["id"]]),
                "panel_blocks": [f.get("block") for f in parts],
                "panel_count": len(parts),
            })
        else:
            # A caption is real extracted evidence even when the vector/raster
            # region was not detected (appendix text-box figures have no ink at
            # 72 dpi).  Emit a page-level caption-only record with a null bbox
            # — never invent an image region the render did not find.
            out.append({"id": f"FC{cap['page']:02d}-{len(out)+1}",
                        "page": cap["page"], "bbox": None,
                        "block": cap["id"], "caption": caption,
                        "caption_block": cap["id"], "caption_blocks": cap.get("caption_blocks", [cap["id"]]),
                        "method": "caption-only", "kind": "caption-only",
                        "confidence": "low"})
    return out


def _extract_formulas(blocks: list) -> list:
    formulas = [b for b in blocks if b["type"] == "formula" and not b.get("chrome")]
    out = []
    for i, b in enumerate(formulas, start=1):
        num = b.get("equation_number")
        # A trailing "(N)" is an equation number only when it stands alone;
        # "log(3)" at the end of a broken math fragment is a function call and
        # must not become equation number 3 (WGAN appendix).
        m = re.search(r"(?<![A-Za-z0-9])[\(\[](\d+[a-z]?)[\)\]]\s*$", b["text"])
        if m:
            num = m.group(1)
        raw_blocks = [b]
        # Same-baseline fragments merged during classification belong to the
        # same display equation; keep every original fragment verbatim.
        for group_id in b.get("formula_group", []):
            for other in blocks:
                if other.get("id") == group_id and other is not b:
                    raw_blocks.append(other)
                    break
        if num:
            # Sum/integral limits and detached scripts are separate PDF lines.
            # Group only short centered fragments near the numbered equation;
            # retain every original fragment rather than pretending the PDF had
            # a clean LaTeX string.
            cx = (b["x0"] + b["x1"]) / 2
            cy = (b["y0"] + b["y1"]) / 2
            for other in blocks:
                if other is b or other.get("chrome") or other["page"] != b["page"]:
                    continue
                if other["type"] not in ("text", "formula", "formula_number") or len(other["text"].strip()) > 30:
                    continue
                ocx = (other["x0"] + other["x1"]) / 2
                ocy = (other["y0"] + other["y1"]) / 2
                if abs(ocy - cy) <= 24 and abs(ocx - cx) <= 65:
                    raw_blocks.append(other)
        number_block_id = b.get("number_block")
        if number_block_id:
            for other in blocks:
                if other.get("id") == number_block_id:
                    raw_blocks.append(other)
                    break
        # Stable de-duplication and visual top-to-bottom order.
        raw_blocks = list({item["id"]: item for item in raw_blocks}.values())
        raw_blocks.sort(key=lambda item: (item["y0"], item["x0"]))
        raw_text = "\n".join(item["text"] for item in raw_blocks)
        # Keep the numbered main expression as the primary `text`; a merged
        # fragment group uses its merged line so "(pos,2i)" is not lost.
        # Detached limits/fractions remain in raw_text and components, but do
        # not erase the usable formula line merely because their exact order is
        # uncertain.
        # A numbered equation keeps the clean main line as its primary text
        # (the equation number is carried in `number`); a merged fragment
        # group is only used when there is no number, so "(pos,2i)"-style
        # unnumbered math is not lost.
        normalized = (b["text"] if num else (b.get("group_text") or b["text"])).strip()
        text = normalized
        repairs = []
        if len(raw_blocks) > 1:
            reason = ("all fragments retained in raw_text/components; normalized_text covers the numbered main expression only"
                      if num else "same-baseline fragments merged for classification; raw_text/components keep every original fragment")
            repairs.append({"from": "multi-block formula", "to": "main expression retained",
                            "reason": reason})
        if num and re.search(r"\bi\s*=\s*1\b", raw_text) and re.search(r"(^|\n)n(\n|$)", raw_text):
            if re.match(r"^X\s", normalized):
                normalized = re.sub(r"^X\s", "∑ ", normalized)
                text = normalized
                repairs.append({"from": "X", "to": "∑",
                                "reason": "large operator with geometrically attached upper/lower limits; heuristic"})
        out.append({"id": f"E{b['page']:02d}-{i}", "page": b["page"],
                    "text": text, "normalized_text": normalized,
                    "raw_text": raw_text, "number": num, "unlabeled": num is None,
                    "block": b["id"],
                    "number_block": b.get("number_block", ""),
                    "blocks": [item["id"] for item in raw_blocks],
                    "components": [{"block": item.get("id", ""),
                                    "type": item.get("type", ""),
                                    "text": item.get("text", ""),
                                    "bbox": [item.get("x0"), item.get("y0"),
                                             item.get("x1"), item.get("y1")]}
                                   for item in raw_blocks],
                    "bbox": [min(item["x0"] for item in raw_blocks),
                             min(item["y0"] for item in raw_blocks),
                             max(item["x1"] for item in raw_blocks),
                             max(item["y1"] for item in raw_blocks)],
                    "symbol_repairs": repairs,
                    "caveat": "normalized_text is the numbered main expression; raw_text/components preserve every attached fragment for visual verification."})
    return out


def _extract_footnotes(blocks: list) -> list:
    notes = []
    for b in (item for item in blocks if item.get("chrome") == "footnote"):
        if notes and notes[-1]["page"] == b["page"] and 0 <= b["y0"] - notes[-1]["y1"] <= 10:
            notes[-1]["text"] += " " + b["text"].strip()
            notes[-1]["blocks"].append(b["id"])
            notes[-1]["y1"] = b["y1"]
        else:
            notes.append({"id": f"N{b['page']:02d}-{len(notes)+1}", "page": b["page"],
                          "text": b["text"].strip(), "quote": b["text"].strip(),
                          "block": b["id"], "blocks": [b["id"]], "y1": b["y1"]})
    for note in notes:
        note.pop("y1", None)
    return notes


_REF_START_SKIP_RE = re.compile(
    r"^(?:\d{4}\b|\(\d{4}\)|In\b|Proceedings\b|Journal\b|Conference\b|"
    r"Advances\b|Technical\b|arXiv\b|CoRR\b|Retrieved\b|Available\b|"
    r"URL\b|https?://|doi\b|The\b|This\b|These\b|We\b|Our\b|"
    r"and\b|of\b|for\b|with\b|on\b)",
    re.IGNORECASE,
)


def _starts_reference_entry(text: str, x0: float | None, base_x0: float | None) -> bool:
    """Return True for a new author-year reference entry.

    Numbered references use their explicit marker.  Author-year references are
    detected by the hanging indent: first lines share the section's smallest
    x0, while continuation lines start at the larger indent.  The skip list
    prevents a title/venue continuation from becoming a false entry when a
    publisher does not use a hanging indent.
    """
    value = text.strip()
    if _REF_MARKER_RE.match(value):
        # Bracketed markers ("[1]", "[Bengio et al., 2006]") open an entry at
        # any indent.  A bare "N." marker opens only at the entry's flush-left
        # base; an indented page-number continuation ("167. ACM, 2008.") is
        # not the start of reference number 167.
        if value.startswith("["):
            return True
        if x0 is None or base_x0 is None or x0 <= base_x0 + 6:
            return True
        return False
    if x0 is None or base_x0 is None or x0 > base_x0 + 6:
        return False
    if not value or not value[0].isupper():
        return False
    if _REF_START_SKIP_RE.match(value):
        return False
    return True


def _extract_references(blocks: list, tables: list | None = None) -> list:
    # Blocks inside an emitted table's bbox are cells, not reference text:
    # on a page after the References heading a table grid would otherwise seed
    # the reference-entry base clustering with its recurring cell x positions
    # and open fake entries ("Method Accuracy" in the selftest fixture).  Only
    # full containment counts, so a ref line merely crossing the bbox is kept.
    table_boxes = [(t["page"], tuple(t["bbox"])) for t in (tables or [])
                   if t.get("page") is not None and isinstance(t.get("bbox"), list)
                   and len(t.get("bbox")) == 4]
    ref_blocks = []
    for b in blocks:
        if b["type"] != "ref" or b.get("chrome"):
            continue
        inside = any(
            b["page"] == pg
            and bx0 - 2 <= b["x0"] and b["x1"] <= bx1 + 2
            and by0 - 2 <= b["y0"] and b["y1"] <= by1 + 2
            for pg, (bx0, by0, bx1, by1) in table_boxes)
        if inside:
            continue
        ref_blocks.append(b)
    if not ref_blocks:
        return []
    # Two-column reference sections (bert) run entries in both columns: entry
    # first lines share the smallest x0 *of their own column* while
    # continuation lines sit deeper.  Cluster the recurring x0 positions into
    # column bases (>60pt apart) and judge each line against the nearest base.
    # A lone off-margin line (a centred continuation in lora) never opens a
    # new column of its own.
    from collections import Counter
    x0_counts = Counter(round(b.get("x0", 0.0) * 2) / 2 for b in ref_blocks)
    recurring = sorted(x for x, n in x0_counts.items() if n >= 3)
    bases = []
    for x in recurring:
        if not bases or x - bases[-1] > 60:
            bases.append(x)
    if not bases:
        bases = [min((b.get("x0", 0.0) for b in ref_blocks), default=0.0)]

    def _base_for(x0: float | None) -> float:
        if x0 is None or len(bases) == 1:
            return bases[0]
        return min(bases, key=lambda b: abs(b - x0))

    refs = []
    for b in ref_blocks:
        value = b["text"].strip()
        # Caption remnants and image labels inside a figure whose caption the
        # backend dropped ("Figure", "person : 0.941") are not reference text;
        # they can neither open an entry (no marker) nor continue one.
        opens = _starts_reference_entry(value, b.get("x0"), _base_for(b.get("x0")))
        if not opens and (value.lower().strip(".:") in ("figure", "fig", "table",
                                                        "figures", "tables")
                          or re.match(r"^[A-Za-z' ]+ : 0?\.\d", value)):
            continue
        if opens:
            refs.append({"id": f"R{b['page']:02d}-{len(refs)+1}", "page": b["page"],
                         "text": value, "raw_text": value,
                         "normalization": "", "block": b["id"], "blocks": [b["id"]]})
        elif refs:
            # Continuation of the current entry.  A block that neither opens
            # an entry nor follows one (stray fragment before the first entry)
            # is skipped rather than forced into a fake first reference.
            combined = refs[-1]["text"] + " " + value
            normalized = re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", combined)
            if normalized != combined:
                refs[-1]["normalization"] = "line-break-dehyphenation; raw_text retained"
            refs[-1]["text"] = normalized
            refs[-1]["raw_text"] += "\n" + value
            refs[-1]["blocks"].append(b["id"])
    return refs


_AFFIL_KEYWORDS = re.compile(
    r"(University|Universidad|Institute|College|School|Laboratory|Laboratories|Lab\b|Department|Dept\.?|"
    r"Center|Centre|Academy|\bCorp\.?\b|\bInc\.?\b|\bLtd\.?\b|Hospital|"
    r"Google|DeepMind|OpenAI|Microsoft|Amazon|IBM|Apple\b|Facebook|Meta\b|Tencent|Baidu|Alibaba|Huawei|"
    r"医院|大学|学院|研究所|研究院|实验室|研究中心|学院|系|"
    r"@[a-z0-9.\-]+\.[a-z]{2,}|Beijing|Shanghai|Guangzhou|Shenzhen|Hangzhou|Nanjing|Wuhan|Berkeley|"
    r"\bChina\b|\bUSA\b|United States|\bUK\b|Germany|France|Japan|Korea)",
    re.IGNORECASE,
)


_TITLE_STOPWORDS = {
    "of", "and", "or", "the", "a", "an", "in", "on", "for", "with", "to",
    "by", "at", "from", "is", "are", "as", "vs", "via", "into", "than",
}


def _rejoin_split_camelcase(text: str, corpus: str) -> str:
    """Rejoin a camelCase word that letterspacing split into two words.

    "Squeeze Net" -> "SqueezeNet" only when the body contains the joined form
    as a whole word; genuine two-word phrases ("Related Work", "The Fire
    Module") never appear joined in the body and stay split.
    """
    changed = True
    while changed:
        changed = False
        for m in re.finditer(
                r"\b([A-Za-z][A-Za-z0-9'\-]{2,})\s+([A-Za-z][A-Za-z0-9'\-]{1,4})\b",
                text):
            candidate = m.group(1) + m.group(2)
            if re.search(rf"\b{re.escape(candidate)}\b", corpus, re.IGNORECASE):
                text = text[:m.start()] + candidate + text[m.end():]
                changed = True
                break
    return text


def _title_case_from_body(title: str, blocks: list, exclude_ids=None) -> str:
    """Recover display-type casing from the paper's own body text.

    Letterspaced small-caps titles extract all-caps ("LORA: LOW-RANK ...").
    For every all-caps title token the page-1 body is searched for the same
    word (case-insensitive): a dominant mixed-case variant (LoRA, Low-Rank) is
    adopted verbatim; otherwise the token is title-cased (large -> Large) or
    lower-cased for stopwords (OF -> of).  No external knowledge is used and
    ordinary titles without letterspacing are returned unchanged.

    The title's own blocks are excluded from the corpus so a self-match on the
    all-caps display line ("MODEL SIZE") can never outvote the body's lowercase
    form ("model size").
    """
    exclude = set(exclude_ids or [])
    corpus = " \n ".join(b.get("text", "") for b in blocks
                         if b.get("page") == 1 and b.get("id") not in exclude)

    def title_part(word: str) -> str:
        return "-".join(p[:1].upper() + p[1:] for p in word.split("-") if p)

    for token in sorted(set(re.findall(r"[A-Za-z][A-Za-z'\-]*", title)),
                        key=len, reverse=True):
        if not token.isupper() or len(token) <= 1:
            continue
        core = token.lower()
        if core in _TITLE_STOPWORDS:
            title = re.sub(rf"\b{re.escape(token)}\b", core, title)
            continue
        counts = {}
        for m in re.finditer(rf"\b{re.escape(token)}\b", corpus, re.IGNORECASE):
            variant = m.group(0)
            counts[variant] = counts.get(variant, 0) + 1
        if counts:
            best = max(counts, key=counts.get)
            mixed = any(c.islower() for c in best) and any(c.isupper() for c in best)
            rep = best if mixed else title_part(best)
        else:
            rep = title_part(core)
        title = re.sub(rf"\b{re.escape(token)}\b", rep, title)
    title = _rejoin_split_camelcase(title, corpus)
    return title


def _extract_title_meta(blocks: list, page_dims: dict | None = None) -> dict:
    """Extract title/authors/affiliations/abstract from page 1.

    The title is the topmost of the largest-font text lines above the Abstract
    heading (font-size proxy); its continuation lines — same large font, same
    left edge, directly below — are merged with hyphen-aware joining, after
    letter-spacing chains are collapsed ("L O RA:" -> "LORA:", "LAN -" +
    "GUAGE ..." -> "LANGUAGE ...").  Casing is then restored from the body
    text.  Margin chrome (e.g. arXiv's rotated side rail) is excluded, so the
    rail can never be picked as title/authors/abstract.
    """
    page1 = [b for b in blocks if b["page"] == 1 and not b.get("chrome")]
    page1 = sorted(page1, key=lambda b: (b["y0"], b["x0"]))
    page_h = page_dims.get(1, (0, 0))[1] if page_dims else 0.0
    if page_h <= 0 and page1:
        page_h = max(b["y1"] for b in page1) * 1.05

    title = ""
    authors = ""
    affiliations = ""
    abstract = ""
    title_y0 = None
    title_y1 = None
    title_blocks = []
    author_blocks, affil_blocks, abstract_blocks = [], [], []

    def _abstract_match(text: str) -> bool:
        return bool(re.match(r"^Abstract(?:\s*$|\s*[:.\u2014\u2013\-]\s*)",
                             _collapse_letterspacing(text), re.IGNORECASE))

    # Title: topmost large-font line(s) above the Abstract heading.  Pure
    # numbers, e-mail lines, captions and version stamps are never titles.
    cut = None
    for b in page1:
        if _abstract_match(b["text"].strip()):
            cut = b["y0"]
            break
    cand = page1 if cut is None else [b for b in page1 if b["y0"] < cut]
    top = [b for b in cand if b["type"] in ("text", "heading")
           and not _CAPTION_RE.match(b["text"].strip()) and len(b["text"].strip()) > 3
           and not b["text"].strip().isdigit() and "@" not in b["text"]
           and not re.match(r"^\(Version\s|^\(v\d", b["text"].strip(), re.I)]
    if top:
        max_h = max(b["y1"] - b["y0"] for b in top)
        title_cands = sorted(
            [b for b in top if (b["y1"] - b["y0"]) >= max_h - 1.0],
            key=lambda b: (b["y0"], b["x0"]))
        tb = title_cands[0]  # topmost large line, not the float-noise "tallest"
        raw_lines = [tb["text"].strip()]
        title_blocks = [tb.get("id", "")]
        prev = tb
        for b2 in title_cands[1:]:
            # A wide layout gap can split one display line into two blocks on
            # the same baseline ("S QUEEZE N ET :" | "A LEX N ET - ...");
            # extend the current line instead of starting a new one.
            same_baseline = abs((b2["y0"] + b2["y1"]) - (prev["y0"] + prev["y1"])) <= (
                (prev["y1"] - prev["y0"]) * 0.5 + 3.0)
            if same_baseline and b2["x0"] >= prev["x1"] - 4:
                raw_lines[-1] = raw_lines[-1].rstrip() + " " + b2["text"].strip()
                title_blocks.append(b2.get("id", ""))
                prev = b2
                continue
            if b2["y0"] <= prev["y0"]:
                continue
            if b2["y0"] - prev["y1"] > (prev["y1"] - prev["y0"]) + 6:
                continue  # not a directly adjacent continuation line
            # Continuation lines of the same display type share either a left
            # edge (LoRA's flush-left title) or a page centre (BERT's centred
            # "…for" + "Language Understanding" lines); require one of the two.
            center_delta = abs((b2["x0"] + b2["x1"]) - (tb["x0"] + tb["x1"])) / 2.0
            if abs(b2["x0"] - tb["x0"]) > 60 and center_delta > max(
                    60.0, (tb["x1"] - tb["x0"]) / 4.0):
                continue
            raw_lines.append(b2["text"].strip())
            title_blocks.append(b2.get("id", ""))
            prev = b2
        # Collapse letter-spacing only on lines that are actually set that way.
        # A plain small-caps continuation such as "50 X FEWER PARAMETERS" has a
        # standalone multiplier "X"; collapsing it would glue "X" + "FEWER".
        lines = [(_collapse_letterspacing(ln) if not ln[:1].isdigit() else ln)
                 for ln in raw_lines]
        title = ""
        for ln in lines:
            if not title:
                title = ln
            else:
                trimmed = title.rstrip()
                if trimmed.endswith("-"):
                    title = trimmed[:-1] + ln  # "Lan-" + "guage ..." -> "Language ..."
                else:
                    title = trimmed + " " + ln
        title = re.sub(r"(?<=[A-Za-z])\s+-\s*(?=[A-Za-z])", "-", title)
        title = re.sub(r"\s+-\s*$", "-", title)
        # Normalise title punctuation spacing and the "50 X" times multiplier
        # that Poppler separates from its number.
        title = re.sub(r"\s+([:;])", r"\1", title)
        title = re.sub(r"(?<=\d)\s+[Xx]\s+(?=[A-Za-z])", "x ", title)
        if (tb["y1"] - tb["y0"]) >= 6:
            title_y0, title_y1 = tb["y0"], prev["y1"]
        title = _title_case_from_body(title, blocks, exclude_ids=title_blocks)

    # Authors/affiliations: between the title and the Abstract heading.
    # Lone footnote markers (∗ † ‡) between the names are layout noise, not
    # authors; email lines and affiliations go to the affiliation list.
    author_lines, affil_lines = [], []
    past_title = title_y0 is None
    for b in page1:
        t = b["text"].strip()
        if not t:
            continue
        if _abstract_match(t):
            break  # the Abstract heading bounds the metadata region
        if title_y0 is not None and b["y0"] <= title_y1 and not past_title:
            continue  # still inside the title block(s)
        if title_y0 is not None and b["y0"] > title_y1:
            past_title = True
        if not past_title:
            continue
        if b["type"] == "heading" or _CAPTION_RE.match(t) or len(t) <= 1:
            continue
        if not re.search(r"[A-Za-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", t):
            continue  # numeric tick labels / footnote markers are not authors
        if re.match(r"^\(Version\s|^\(v\d|^arXiv:|^(?:Tech|Technical)\s+[Rr]eport", t, re.I):
            continue  # version stamp / tech-report banner is not an author or an affiliation
        if (len(t.split()) <= 6 and "," not in t
                and re.search(r"@\s*[A-Za-z0-9.\-]+\s*\.\s*[A-Za-z]{2,}", t, re.I)):
            continue  # standalone contact e-mail line: not an author, not an affiliation
        # Brace-wrapped contact lines list several addresses separated by
        # commas ("{a, b, c}@x.edu"); they are e-mail, not affiliations.
        if (t.startswith("{")
                and re.search(r"@\s*[A-Za-z0-9.\-]+\s*\.\s*[A-Za-z]{2,}", t, re.I)):
            continue
        if _AFFIL_KEYWORDS.search(t) or t.startswith("{"):
            affil_lines.append(t)
            affil_blocks.append(b.get("id", ""))
            continue
        if len(t.split()) > 40 or re.search(r"[.!?。！？]\s*$", t):
            continue
        # Authors precede the affiliation band; once the band has started,
        # only a clearly name-like line (two or more initials, e.g.
        # "G. E. Hinton") counts as a further author.  This keeps the
        # abstract/body prose of papers without an "Abstract" heading out of
        # the author list.  When the metadata band is bounded by an Abstract
        # heading, "name / e-mail" rows interleave on the page, so every
        # remaining non-affiliation line is a further author (the band cannot
        # reach body prose).
        if (cut is not None or not affil_lines
                or len(re.findall(r"\b[A-Z]\.", t)) >= 2):
            author_lines.append(t)
            author_blocks.append(b.get("id", ""))
        # Long sentence-like lines are abstract/body text, never authors.
    # Keep every author line (papers with 30+ authors such as GPT-3 have one
    # block per name); a generous character bound guards against pathological
    # pages without dropping real names.  No fabrication: the text comes from
    # the page-1 blocks verbatim.
    def _split_glued_names(line: str) -> list:
        """Separate comma-free glued name pairs on a page-1 author block.

        Poppler merges names whose gaps fall under the line-split threshold
        ("Jacob Devlin Ming-Wei Chang" is Jacob Devlin + Ming-Wei Chang; the
        same happens for "Kenton Lee Kristina Toutanova").  Four-plus even
        Title-Case tokens with no comma and no sentence punctuation are
        unambiguous first-name/surname pairs; comma-joined author lists
        (GPT-3, LoRA, ResNet, Attention) are returned untouched.
        """
        words = line.split()
        if len(words) < 4 or len(words) % 2 or "," in line:
            return [line]
        if not all(re.fullmatch(r"[A-Z][A-Za-z.\-]*", w) for w in words):
            return [line]
        return [" ".join(words[i:i + 2]) for i in range(0, len(words), 2)]

    author_lines_flat = []
    for ln in author_lines:
        author_lines_flat.extend(_split_glued_names(ln))
    authors = "; ".join(author_lines_flat)[:1200]
    affiliations = "; ".join(affil_lines[:14])[:400]
    if not affiliations:
        # Some layouts (arXiv v3 / NIPS style) print the author credits as a
        # bulleted list at the bottom of page 1, *below* the Abstract heading,
        # so the title->abstract band stays empty.  Fall back to scanning the
        # rest of page 1 for bullet/affiliation-keyword lines; stop once a run
        # of non-matching body lines follows the credits.
        page_w = page_dims.get(1, (0, 0))[0] if page_dims else 0.0
        used_ids = set(title_blocks) | set(author_blocks) | set(affil_blocks)
        misses = 0
        for b in page1:
            if b.get("id") in used_ids:
                continue
            t = b["text"].strip()
            if not t:
                continue
            if page_w > 0 and (b["x1"] - b["x0"]) > 0.75 * page_w:
                continue  # full-width title/abstract lines are not credits
            # Brace-wrapped contact lines ("{a, b}@x.edu") are e-mail, not
            # affiliations; the fallback must not turn them into affiliations.
            if t.startswith("{") and "@" in t:
                continue
            if not (_AFFIL_KEYWORDS.search(t) or t.startswith("{")
                    or t.startswith("\u2022")):
                misses += 1
                if affil_lines and misses >= 2:
                    break
                continue
            misses = 0
            affil_lines.append(t)
            affil_blocks.append(b.get("id", ""))
            if len(affil_lines) >= 14:
                break
        affiliations = "; ".join(affil_lines[:14])[:400]

    # Abstract: same column as the "Abstract" heading, until the next heading
    # or an author-credit/venue footnote line ("∗ Equal contribution...").
    # IEEE-style pages fuse the heading with the first sentence on one line
    # ("Abstract—State-of-the-art ..."): the remainder of that block belongs
    # to the abstract.  "Index Terms—" ends the abstract band.
    abstract_col = None
    for b in page1:
        t = b["text"].strip()
        if _abstract_match(t):
            abstract_col = b.get("col", 0)
            m = re.match(r"^Abstract\s*[:.\u2014\u2013\-]\s*(.+)$", t, re.IGNORECASE)
            if m and m.group(1):
                abstract += m.group(1) + " "
                abstract_blocks.append(b.get("id", ""))
            continue
        if abstract_col is not None and b.get("col", 0) == abstract_col:
            if b["type"] == "heading":
                break
            if re.match(r"^Index\s+Terms\b", t, re.IGNORECASE):
                break
            if (_is_footnote_marker_start(t) and page_h > 0 and b["y0"] >= page_h * 0.55):
                break
            if b["type"] == "text":
                abstract += t + " "
                abstract_blocks.append(b.get("id", ""))
                if len(abstract) > 1800:
                    break
    if cut is None and not abstract:
        # Science/arXiv-v1 single-column papers often omit the "Abstract"
        # heading.  The abstract is then the first indented paragraph below the
        # title/author/affiliation band; it ends where the left edge shifts to
        # the body margin (or at the first heading).  Only text blocks sharing
        # the first paragraph's left edge are taken, so the main body is not
        # absorbed by accident.
        meta_ids = set(title_blocks) | set(author_blocks) | set(affil_blocks)
        meta_bottom = max((b["y1"] for b in page1 if b.get("id") in meta_ids),
                          default=(title_y1 or 0.0))
        start = None
        for b in page1:
            if (b.get("type") == "text" and b["y0"] >= meta_bottom - 2
                    and (b["x1"] - b["x0"]) > 0):
                start = b
                break
        # A paper whose body opens with a numbered section right after the title
        # band ("1 Introduction", WGAN) has no abstract in this PDF variant.  The
        # section number is a bare "1" text block here, and the title block is a
        # heading; neither may be treated as the abstract's first paragraph.
        if start is not None and re.fullmatch(r"\d{1,2}\.?|[A-H]", start["text"].strip()):
            start = None
        if start is not None:
            for b in page1:
                if (b.get("type") == "heading"
                        and meta_bottom - 2 <= b["y0"] < start["y0"]):
                    start = None
                    break
        if start is not None:
            edge = start["x0"]
            for b in page1:
                if b["y0"] < start["y0"]:
                    continue
                if b.get("type") == "heading":
                    break
                if b.get("type") != "text":
                    continue
                if abs(b["x0"] - edge) > 6.0:
                    break
                abstract += b["text"].strip() + " "
                abstract_blocks.append(b.get("id", ""))
                if len(abstract) > 1800:
                    break
            abstract = abstract.strip()
    locators = {
        "title": {"page": 1 if title else None, "blocks": [b for b in title_blocks if b]},
        "authors": {"page": 1 if authors else None, "blocks": [b for b in author_blocks if b]},
        "affiliations": {"page": 1 if affiliations else None, "blocks": [b for b in affil_blocks if b]},
        "abstract": {"page": 1 if abstract else None, "blocks": [b for b in abstract_blocks if b]},
    }
    return {"title": title[:300], "authors": authors, "affiliations": affiliations,
            "abstract": abstract.strip()[:2000], "locators": locators}


# ---------------------------------------------------------------------------
# Text dump (page-marked, for quote verification)
# ---------------------------------------------------------------------------

def write_extracted_text(blocks: list, out_path: Path, tables: list | None = None) -> str:
    pages = sorted({b["page"] for b in blocks})
    lines = []
    tables = tables or []
    for page in pages:
        lines.append(f"\n\n===== PAGE {page} =====\n")
        page_blocks = [b for b in blocks if b["page"] == page and not b.get("chrome")
                       and not b.get("formula_group_parent")
                       and b["type"] in ("text", "heading", "caption", "caption_continuation",
                                         "formula", "formula_number", "ref")]
        # OCR text is stored under the same page marker but explicitly flagged,
        # so native-layer and OCR text can never be mistaken for each other.
        if any(b.get("ocr") for b in page_blocks):
            lines.append("[OCR 页面：无原生文字层，文本来自 300 dpi 识别]")
        replacements = {}
        skipped = set()
        for table in tables:
            if table.get("page") != page or not table.get("bbox") or not table.get("text"):
                continue
            x0, y0, x1, y1 = table["bbox"]
            members = []
            for b in page_blocks:
                cx = (b["x0"] + b["x1"]) / 2
                cy = (b["y0"] + b["y1"]) / 2
                if x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2:
                    members.append(b)
            if not members:
                continue
            # Replace the raw vertical fragments once, at their first position,
            # with the structured row-major grid.  This prevents a centered
            # multirow label from appearing between the two rows it spans.
            replacements[members[0]["id"]] = table
            skipped.update(b["id"] for b in members)
        for b in page_blocks:
            if b["id"] in replacements:
                table = replacements[b["id"]]
                lines.append(f"[Structured table {table['id']}; row-major grid]")
                lines.append(table["text"])
            if b["id"] not in skipped:
                lines.append(b["text"])
    text = "\n".join(lines)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    except Exception:
        pass
    return text


def write_extracted_chrome(blocks: list, out_path: Path) -> str:
    """Dump detected page chrome (header/footer/page number/footnote) separately.

    Keeping chrome out of the body text is required for "提得全"; keeping it in a
    sidecar (rather than discarding) lets footnote/header quotes be verified and
    proves the material was not silently dropped.
    """
    pages = sorted({b["page"] for b in blocks})
    lines = ["# Page chrome (headers / footers / page numbers / footnotes)\n"]
    for page in pages:
        chrome = [b for b in blocks if b["page"] == page and b.get("chrome")]
        if not chrome:
            continue
        lines.append(f"\n===== PAGE {page} =====\n")
        for b in chrome:
            lines.append(f"[{b.get('chrome')}] {b['text']}")
    text = "\n".join(lines)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    except Exception:
        pass
    return text


def _ocr_pdf(pdf_path: Path, out_dir: Path, result: dict, page_set=None) -> list:
    """OCR a scanned (no-text-layer) PDF with pdftoppm + tesseract.

    Returns blocks in the same shape as the extraction ladder, each tagged
    ``ocr: true`` so native-text and OCR text can never be confused.  When
    page_set is given, only those pages are rendered and recognised (a
    contiguous range uses pdftoppm -f/-l).  If tesseract or the language packs
    are missing, records an honest degradation and returns [].
    """
    blocks = []
    pdftoppm = C.find_tool("pdftoppm")
    tess = C.find_tool("tesseract")
    if not pdftoppm or not tess:
        C.record_degradation(
            result,
            f"scanned PDF detected but OCR unavailable (pdftoppm={'ok' if pdftoppm else 'missing'}, "
            f"tesseract={'ok' if tess else 'missing'}); no OCR text produced",
            "parse.ocr",
        )
        return blocks
    import tempfile
    try:
        with tempfile.TemporaryDirectory(prefix="ocr") as td:
            td = Path(td)
            argv = [pdftoppm, "-png", "-r", "300"]
            prange = _contiguous_range(page_set)
            if prange:
                argv += ["-f", str(prange[0]), "-l", str(prange[1])]
            argv += [str(pdf_path), str(td / "page")]
            rc, _, err = C.run_cmd(argv, timeout=900)
            if rc != 0:
                C.record_degradation(result, f"pdftoppm render failed for OCR: {err[:120]}", "parse.ocr")
                return blocks
            langs = []
            for cand in ("eng+chi_sim", "eng", "chi_sim"):
                rc2, out2, _ = C.run_cmd([tess, "--list-langs"], timeout=60)
                if rc2 == 0 and all(l in out2 for l in cand.split("+")):
                    langs = cand.split("+")
                    break
            if not langs:
                langs = ["eng"]
            for png in sorted(td.glob("page-*.png")):
                page = int(re.sub(r"\D", "", png.stem.split("-")[-1]) or 0)
                if page <= 0 or (page_set is not None and page not in page_set):
                    continue
                rc3, out3, err3 = C.run_cmd(
                    [tess, str(png), "-", "-l", "+".join(langs), "--psm", "1"], timeout=300)
                if rc3 != 0 or not out3.strip():
                    C.record_error(result, f"OCR failed or returned no text on physical page {page}: "
                                           f"rc={rc3}; {err3.strip()[:200]}", "parse.ocr")
                if rc3 == 0 and out3.strip():
                    for li, line in enumerate(out3.splitlines()):
                        if line.strip():
                            blocks.append({
                                "id": f"U{page:04d}{li:03d}", "page": page,
                                "x0": 0, "y0": li * 12, "x1": 0, "y1": li * 12 + 12,
                                "text": line.strip(), "type": "text", "col": 0, "ocr": True,
                            })
            if blocks:
                C.record_degradation(result, "scanned PDF processed via OCR; confidence is lower than a native text layer", "parse.ocr")
    except Exception as exc:
        C.record_degradation(result, f"OCR failed: {type(exc).__name__}: {exc}", "parse.ocr")
    return blocks


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def _garbled_ratio(blocks: list) -> tuple:
    """Return (ratio, affected_pages) of replacement/control characters.

    Broken or missing ToUnicode CMaps surface as U+FFFD-style replacement
    characters or stray control bytes.  The text is preserved verbatim (never
    "repaired" into plausible content), but the pages are flagged for visual
    re-check instead of silently trusting the extraction.
    """
    total, bad = 0, 0
    pages = {}
    for b in blocks:
        text = b.get("text", "") or ""
        page = b.get("page")
        n_bad = sum(1 for ch in text
                    if ch in "\ufffd\ufffe\uffff"
                    or (ord(ch) < 32 and ch not in "\t\n\r"))
        if n_bad:
            pages[page] = pages.get(page, 0) + n_bad
        total += len(text)
        bad += n_bad
    if not total:
        return 0.0, []
    return bad / total, sorted(pages)


def _probe_encrypted(pdf_path: Path) -> bool:
    """Heuristic: does pdftotext report encryption/password protection?"""
    rc, _out, err = C.run_cmd(
        ["pdftotext", "-f", "1", "-l", "1", str(pdf_path), "-"], timeout=60)
    return rc != 0 and bool(re.search(r"encrypt|password", (err or ""), re.I))


def _record_parse_change(result: dict, what: str, detail: str, where: str) -> None:
    """Append a parse anomaly to the review change_log.

    Parse-time anomalies are listed with status pending_review; the Agent is
    expected to review each entry and set status to confirmed / corrected (with
    an optional correction note) / dismissed before finalize, which reports the
    review state as check C8.  Re-running parse regenerates the parse-source
    entries (idempotent); entries the Agent added or reviewed keep their source.
    """
    changes = [c for c in result.get("changes", []) if isinstance(c, dict)]
    changes.append({
        "id": f"CHG{len(changes) + 1:03d}",
        "source": "parse.anomaly",
        "what": what,
        "detail": detail,
        "where": where,
        "status": "pending_review",
        "decided_by": None,
        "reviewed_at": None,
        "at": C._now(),
    })
    result["changes"] = changes


def parse(pdf_path: Path, out_dir: Path, work_dir: Path, result: dict,
          page_set=None) -> dict:
    global _OVERLAP_REMOVED, _DUP_IMG_SKIPPED
    _OVERLAP_REMOVED = 0
    _DUP_IMG_SKIPPED = 0
    # A re-run regenerates all parse-source change entries (idempotent); entries
    # the Agent added or reviewed keep their (non-parse) source and are preserved.
    result["changes"] = [c for c in result.get("changes", [])
                         if isinstance(c, dict) and c.get("source") != "parse.anomaly"]
    started = time.time()
    total_pages = page_count(pdf_path)
    scope = None
    if page_set:
        scope = sorted(p for p in page_set if 1 <= p <= (total_pages or p))
    meta = {
        "file": str(pdf_path),
        "pages": total_pages,
        "page_scope": scope,
        "text_layer": text_layer_present(pdf_path),
        "ocr": False,
    }
    try:
        meta["bytes"] = pdf_path.stat().st_size
    except OSError:
        meta["bytes"] = 0
    meta["sha256"] = C.sha256_file(pdf_path)
    blocks = extract_blocks(pdf_path, scope)
    meta["text_backend"] = _LAST_TEXT_BACKEND
    if not blocks:
        # Scanned or image-only PDF: run OCR automatically rather than leaving
        # the agent to hand-roll it (which the base agent can also do).  OCR
        # only ever runs where the native layer produced nothing, so native
        # text and OCR text are kept apart by construction and every OCR block
        # carries ocr=true.
        blocks = _ocr_pdf(pdf_path, out_dir, result, scope)
        if blocks:
            meta["ocr"] = True
            _record_parse_change(
                result, "OCR 兜底",
                "原生文字层缺失，文本来自 300 dpi OCR（block.ocr=true 与原生物理块分离存储）",
                "parse.ocr")
    meta["ocr_pages"] = sorted({b["page"] for b in blocks if b.get("ocr")})
    meta["native_text_pages"] = sorted({b["page"] for b in blocks if not b.get("ocr")})
    if blocks:
        garbled, garbled_pages = _garbled_ratio(blocks)
        meta["garbled_ratio"] = round(garbled, 4)
        if garbled >= 0.03:
            C.record_degradation(
                result,
                f"possible garbled text on {len(garbled_pages)} page(s) "
                f"({garbled:.1%} replacement/control chars, pages {garbled_pages[:8]}); "
                "characters preserved as-is, affected pages need visual re-check",
                "parse.garbled",
            )
            _record_parse_change(
                result, "乱码页复核",
                f"{len(garbled_pages)} 页存在 ≥3% 替换/控制字符，字符原样保留，"
                f"受影响页需渲染目视复核（pages {garbled_pages[:8]}）",
                "parse.garbled")
    elif _probe_encrypted(pdf_path):
        C.record_error(
            result,
            f"{pdf_path.name} appears to be encrypted or password-protected; "
            "no text was extracted and no password is available",
            "parse.encrypted",
        )
    page_dims = get_page_dims(pdf_path, scope)
    # 1) margin side rails (rotated arXiv metadata) must never fake a second
    #    column on an otherwise single-column first page;
    # 2) classify before chrome-marking so headings/references are
    #    structurally excluded from the footnote heuristic.
    rail_marks = _mark_side_rails(blocks, page_dims)
    blocks = assign_columns(blocks)
    _mark_table_run_blocks(pdf_path, blocks, scope)
    blocks = classify_blocks(blocks)
    figure_label_marks = _mark_figure_labels(blocks)
    chrome_counts = mark_chrome(blocks, page_dims)
    chrome_counts.setdefault("side_rail", 0)
    chrome_counts["side_rail"] += rail_marks
    chrome_counts.setdefault("figure_label", 0)
    chrome_counts["figure_label"] += figure_label_marks
    tables = _extract_tables(pdf_path, blocks, scope)
    if blocks and meta["text_backend"].endswith("-fallback"):
        C.record_degradation(
            result,
            "Poppler block extraction unavailable; native PDF library fallback may merge "
            "columns/table cells and requires visual review",
            "parse.native_fallback",
        )
        _record_parse_change(
            result, "原生 PDF 库后备",
            "Poppler 不可用，改由原生 PDF 库提取，栏/单元格可能被合并，需目视复核",
            "parse.native_fallback")
    if tables and any(t.get("method") == "bbox-grid" for t in tables):
        C.record_degradation(
            result,
            "tables reconstructed from pdftotext -bbox coordinates "
            "(heuristic grid, medium confidence)",
            "parse.tables",
        )
        _record_parse_change(
            result, "表格几何重建",
            f"{len(tables)} 张表由 pdftotext -bbox 词坐标重建（列心分配、"
            "空单元格语义为几何推断），关键数字请对照原页渲染复核",
            "parse.tables")
    for table in tables:
        if table.get("spans"):
            _record_parse_change(
                result, "表格跨行/跨列推断",
                f"{table['id']} (p.{table['page']}) 含几何推断的单元格 span，"
                "引用时按 cells 网格与原页复核",
                "parse.tables")
    for formula in _extract_formulas(blocks):
        if formula.get("symbol_repairs"):
            _record_parse_change(
                result, "公式符号启发式修复",
                f"{formula['id']} (p.{formula['page']}) 的 normalized_text 含启发式符号修复，"
                "raw_text/components 保留全部原片段",
                "parse.formula")
    if _OVERLAP_REMOVED:
        _record_parse_change(
            result, "重叠文本去重",
            f"{_OVERLAP_REMOVED} 个同位置同文本的重复词已去重（重复内容流/透明文本叠加），"
            "去重只作用于逐字相同的重叠词",
            "parse.dedup")
    meta["overlap_duplicates_removed"] = _OVERLAP_REMOVED
    if _DUP_IMG_SKIPPED:
        meta["duplicate_images_skipped"] = _DUP_IMG_SKIPPED
    parsed = {
        "source": meta,
        "title_meta": _extract_title_meta(blocks, page_dims),
        "pages": sorted({b["page"] for b in blocks}),
        "page_dims": page_dims,
        "chrome_counts": chrome_counts,
        "chrome_config": {"margin_ratio": 0.08, "repeat_min": 2},
        "blocks": blocks,
        "sections": _build_sections(blocks),
        "tables": tables,
        "figures": _extract_figures(pdf_path, blocks, tables, scope),
        "formulas": _extract_formulas(blocks),
        "footnotes": _extract_footnotes(blocks),
        "references": _extract_references(blocks, tables),
        "parsed_at": C._now(),
    }
    work_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(work_dir / "parsed.json", parsed)
    write_extracted_text(blocks, out_dir / "extracted_text.md", tables)
    write_extracted_chrome(blocks, out_dir / "extracted_chrome.md")
    result.setdefault("sources", []).append({
        "id": f"S{len(result['sources'])+1}",
        "file": str(pdf_path), "kind": "pdf", "pages": meta["pages"],
        "readable": bool(blocks), "text_layer": meta["text_layer"],
        "ocr": meta["ocr"], "sha256": meta.get("sha256", ""),
        "bytes": meta.get("bytes", 0),
    })
    result["runtime"]["elapsed_seconds"] = round(time.time() - started, 1)
    if not blocks:
        already = any(str(e.get("where", "")) == "parse.encrypted" for e in result.get("errors", []))
        if not already:
            C.record_error(result, f"no text extracted from {pdf_path.name} (may be encrypted, scanned or OCR-unavailable)", "parse")
    if not meta["text_layer"] and not meta["ocr"]:
        C.record_degradation(result, f"{pdf_path.name} has no usable text layer and OCR was unavailable", "parse")
    parse_status = ("failed" if not blocks else
                    "partial" if result.get("errors") or result.get("degradations") else "ok")
    pages_parsed = len({b["page"] for b in blocks})
    result["parse"] = {"status": parse_status, "pages": meta["pages"],
                       "pages_parsed": pages_parsed,
                       "page_scope": meta["page_scope"],
                       "blocks": len(blocks)}
    result["case_status"] = "failed" if parse_status == "failed" else "incomplete"
    return parsed


def _make_sample_pdf(base: Path):
    """生成一个含双栏正文 + 全宽/栏内 2 列表格的合成 PDF（供 selftest 使用）。

    双栏正文用于验证「栏切分 + 阅读顺序」，两张 2 列表格（全宽 table* 与栏内
    table）用于验证无 PyMuPDF 时 bbox 表格行列重建；此外还包括：
      * 无编号展示公式（display math 无编号也要提取，unlabeled 标志）；
      * 右栏内联表与左栏散文同基线（同基线混合行的列 x 分布拆分/救援）；
      * 双栏参考文献（每个 [n] 标记必须有独立条目）。"""
    tex = base / "sample.tex"
    tex.write_text(r"""\documentclass[twocolumn]{article}
\usepackage{amsmath}
\usepackage[margin=1in]{geometry}
\begin{document}
\title{Reading Order Detection for Two-Column Scientific Documents}
\author{Jane Doe}
\date{2026}
\maketitle
\begin{abstract}
This paper studies reading order detection for two-column documents. The proposed method achieves 0.97 accuracy on three datasets, outperforming previous systems that rely on hard-coded column boundaries.
\end{abstract}
\section{Introduction}
Reading order detection is important for natural language processing systems that ingest multi-column PDF papers. Existing tools often merge the left and right columns into one sentence and produce unreadable output, which breaks downstream tasks such as citation extraction and summarization. The problem is especially severe for scientific articles where figures and tables interrupt the text flow and where footnotes carry additional context. A robust parser must therefore reconstruct the original reading order from the geometric layout of the page rather than from the order in which words are stored in the file. Many previous approaches rely on heuristics such as font size and horizontal gaps, but these heuristics fail on dense layouts with mixed column widths and full-width tables.
\section{Methods}
We propose a projection-profile method that first groups word bounding boxes into lines and then clusters the lines into columns. The method estimates the page gutter by looking for the dominant vertical gap among the word positions, and it assigns each line to the left or right column before reconstructing the reading order. We evaluate on three datasets with learning rate 0.001 and a batch size of 32, using a fixed random seed for reproducibility. For each document we measure the accuracy of the recovered reading order against a manually annotated ground truth, and we also record whether table and figure regions are preserved with their captions.
\begin{equation}
E = m c^2
\end{equation}
\[
L = - \log p(w | c)
\]
\section{Results}
Table~\ref{tab:acc} reports the comparison between our method and two baselines.
\begin{table*}[t]
\centering
\begin{tabular}{|l|c|}
\hline
Method & Accuracy \\
\hline
Baseline & 0.80 \\
Ours & 0.97 \\
\hline
\end{tabular}
\caption{Accuracy comparison on the test set.}
\label{tab:acc}
\end{table*}
\begin{table}[h]
\centering
\begin{tabular}{|c|c|}
\hline
Metric & Value \\
\hline
F1 & 0.95 \\
Recall & 0.93 \\
\hline
\end{tabular}
\caption{Secondary metrics.}
\label{tab:metrics}
\end{table}
\section{Conclusion}
The proposed method improves accuracy by 17 percent compared with the strongest baseline, while keeping the two-column reading order intact and preserving the geometric layout of tables and figures.
\begin{center}
Table 3: Inline metrics.
\end{center}
\begin{center}
\begin{tabular}{|l|c|}
\hline
System & Gain \\
\hline
Ours & 0.17 \\
Baseline & 0.10 \\
\hline
\end{tabular}
\end{center}
\begin{thebibliography}{9}
\bibitem{one} A. Author, ``Reading order,'' in Some Conference, 2020.
\bibitem{two} B. Author, ``Tables and figures,'' Journal of Examples, 2021.
\bibitem{three} C. Author, ``Display equations,'' arXiv preprint, 2022.
\bibitem{four} D. Author, ``Column layouts,'' in Another Conference, 2023.
\end{thebibliography}
\end{document}
""", encoding="utf-8")
    rc, _out, _err = C.run_cmd(["pdflatex", "-interaction=nonstopmode", "-halt-on-error",
                                "-output-directory", str(base), str(tex)], timeout=180)
    pdf = base / "sample.pdf"
    if pdf.exists() and pdf.stat().st_size > 0:
        return pdf
    return None


def cmd_selftest() -> dict:
    """端到端回归：合成 PDF 正例（parse→finalize）+ 空输入负例，均产出 17 必填字段的 result.json。"""
    import os as _os
    import shutil
    import tempfile

    base = Path(tempfile.mkdtemp(prefix="r01_selftest_"))
    env_backup = {k: _os.environ.get(k) for k in (C._ENV_INPUT, C._ENV_WORK, C._ENV_OUTPUT)}
    results = {}
    try:
        pdf = _make_sample_pdf(base)
        if pdf is None:
            results["skipped"] = "pdflatex unavailable; selftest needs it to build a synthetic PDF"
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return results

        # 正例：真实解析合成 PDF 并 finalize
        in_dir = base / "in_pos"; wk = base / "work_pos"; out = base / "out_pos"
        in_dir.mkdir(parents=True)
        (in_dir / "case.json").write_text(
            json.dumps({"case_id": "selftest-pos", "output_contract": {"document": {}}}), encoding="utf-8")
        (in_dir / "task.md").write_text("# 任务\n\n解析论文 PDF。\n", encoding="utf-8")
        shutil.copy(pdf, in_dir / "paper.pdf")
        _os.environ[C._ENV_INPUT] = str(in_dir)
        _os.environ[C._ENV_WORK] = str(wk)
        _os.environ[C._ENV_OUTPUT] = str(out)
        res = C.load_result()
        parsed = parse(in_dir / "paper.pdf", out, wk, res)
        # Persist the parse-time result.json (sources/degradations/errors) so the
        # finalize step below exercises the same reload path as `parse_pdf.py run`.
        C.write_result(res)
        import finalize as F
        F.main()
        pos = C.read_json(out / "result.json", {})

        tables = parsed.get("tables", [])
        table_summary = [{
            "id": t.get("id"), "page": t.get("page"), "ncols": t.get("ncols"),
            "rows": t.get("rows"), "caption": (t.get("caption") or "")[:60],
        } for t in tables]
        grids_ok = bool(tables) and all(
            isinstance(t.get("rows"), list) and len(t.get("rows", [])) >= 2
            and isinstance(t.get("page"), int) and t.get("page", 0) >= 1
            and isinstance(t.get("bbox"), list) and len(t.get("bbox", [])) == 4
            and all(isinstance(r, list) and len(r) == len(t["rows"][0]) for r in t["rows"])
            and len(t["rows"][0]) >= 2
            for t in tables
        )
        two_col_numeric = any(
            t.get("ncols") == 2 and any("Accuracy" in (c or "") for row in t.get("rows", []) for c in row)
            for t in tables
        )
        two_col_blocks = len([b for b in parsed.get("blocks", []) if b.get("col") == 1])
        # Fix 1 regression: the sparse right column must not lure the gutter
        # into its interior.  With the fixture's fixed margins the two columns
        # run 72-301pt and 311-540pt, so the true gutter is ~306pt; a value
        # inside the right column (> 320) reproduces the 1.10.7 bug.
        gutter_words, _g_dims = _parse_bbox_words(pdf, {1})
        gutter_word = _word_gutter(gutter_words.get(1, [])) or 0.0
        formulas = parsed.get("formulas", [])
        refs = parsed.get("references", [])
        ref_markers = sorted(int(m.group(1)) for r in refs
                             for m in [re.match(r"^\[(\d+)\]", (r.get("text") or "").strip())] if m)
        checks = {
            "tables_detected": len(tables) >= 1,
            "table_grids_valid": grids_ok,
            "two_column_numeric_table": two_col_numeric,
            "two_column_reading_order": two_col_blocks > 0,
            # Fix 1: the gutter split lies between the two columns, so the
            # sparse right column did not absorb it (was false since 1.10.7).
            "sparse_column_gutter_ok": (
                two_col_blocks > 0 and 295.0 < gutter_word < 320.0),
            # Fix 2: the unnumbered display equation (L = -log p(w|c)) is
            # extracted as a formula flagged unlabeled, number-less.
            "unlabeled_formula_detected": any(
                e.get("unlabeled") and e.get("number") is None
                and re.search(r"=\s*\u2212?\s*log", (e.get("text") or ""), re.I)
                for e in formulas),
            # Fix 3: the inline table beside same-baseline prose in the other
            # column is recovered via the sided column-x rescue.
            "mixed_baseline_table_rescued": any(
                t.get("ncols", 0) >= 2
                and re.match(r"^Table\s*3\b", t.get("caption", ""), re.I)
                for t in tables),
            # Fix 4: every [n] bibliography marker has its own reference entry.
            "references_complete": len(refs) == 4 and ref_markers == [1, 2, 3, 4],
            "result_fields_ok": len([k for k in C._RESULT_FIELDS if k in pos]) == len(C._RESULT_FIELDS),
            "source_sha256_ok": bool(parsed.get("source", {}).get("sha256"))
            and bool(pos.get("sources", [{}])[0].get("sha256")),
        }
        results["positive"] = {
            "status": pos.get("status"),
            "fields": len([k for k in C._RESULT_FIELDS if k in pos]),
            "blocks": len(parsed.get("blocks", [])),
            "two_col_blocks": two_col_blocks,
            "sections": len(parsed.get("sections", [])),
            "tables": len(tables),
            "formulas": len(parsed.get("formulas", [])),
            "table_summary": table_summary,
            "checks": checks,
            "pass": bool(checks) and all(checks.values()),
        }

        # 解析预算：--pages 只解析指定物理页，其余页不产出 block。
        wk3 = base / "work_scope"; out3 = base / "out_scope"
        _os.environ[C._ENV_WORK] = str(wk3)
        _os.environ[C._ENV_OUTPUT] = str(out3)
        res3 = C.load_result()
        parsed3 = parse(in_dir / "paper.pdf", out3, wk3, res3, page_set={2})
        scope_blocks = parsed3.get("blocks", [])
        results["page_scope"] = {
            "requested": [2],
            "page_scope_recorded": parsed3.get("source", {}).get("page_scope"),
            "blocks_pages": sorted({b["page"] for b in scope_blocks}),
            "total_pages_kept": parsed3.get("source", {}).get("pages"),
            "pass": (parsed3.get("source", {}).get("page_scope") == [2]
                     and sorted({b["page"] for b in scope_blocks}) == [2]
                     and parsed3.get("source", {}).get("pages") == 2
                     and bool(scope_blocks)),
        }

        # 负例：空输入（无 PDF）仍产出 17 必填字段的 result.json
        in2 = base / "in_neg"; wk2 = base / "work_neg"; out2 = base / "out_neg"
        in2.mkdir(parents=True)
        (in2 / "case.json").write_text(json.dumps({"case_id": "selftest-neg"}), encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in2)
        _os.environ[C._ENV_WORK] = str(wk2)
        _os.environ[C._ENV_OUTPUT] = str(out2)
        import finalize as F2
        F2.main()
        neg = C.read_json(out2 / "result.json", {})
        results["negative_empty_input"] = {
            "status": neg.get("status"),
            "fields": len([k for k in C._RESULT_FIELDS if k in neg]),
        }
    finally:
        for k, v in env_backup.items():
            if v is None:
                _os.environ.pop(k, None)
            else:
                _os.environ[k] = v
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["inventory", "parse", "run", "selftest"])
    ap.add_argument("--pdf", help="explicit PDF path (otherwise auto-discover)")
    ap.add_argument("--pages", metavar="SPEC",
                    help="1-based physical pages to parse (e.g. 1-8 or 2,5-9); "
                         "only these pages are extracted")
    ap.add_argument("--max-pages", metavar="N", type=int,
                    help="parse at most the first N physical pages "
                         "(combined with --pages via intersection)")
    args = ap.parse_args(argv)

    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    result = C.load_result()
    t0 = time.time()

    if args.command == "selftest":
        cmd_selftest()
        return 0

    if args.command == "inventory":
        inv = inventory(in_dir)
        print(json.dumps(inv, ensure_ascii=False, indent=2))
        return 0

    # discover pdf
    pdf_path = None
    if args.pdf and Path(args.pdf).exists():
        pdf_path = Path(args.pdf)
    else:
        disc = C.discover_inputs(in_dir)
        if disc["pdfs"]:
            pdf_path = in_dir / disc["pdfs"][0]
    if pdf_path is None:
        C.record_error(result, "no PDF found in input directory", "parse.discover")
        result["status"] = "failed"
        result["parse"] = {"status": "failed", "pages": 0, "blocks": 0}
        result["case_status"] = "failed"
        result["summary"] = "No PDF input discovered."
        C.write_result(result)
        print(json.dumps({"status": "failed", "reason": "no pdf"}, ensure_ascii=False))
        return 0

    if args.command in ("parse", "run"):
        # Parsing budget: restrict to the pages the task asks about so the
        # request budget is spent answering instead of reading every page.
        page_set = None
        if args.pages is not None or args.max_pages is not None:
            total = page_count(pdf_path)
            page_set = _parse_page_spec(args.pages) if args.pages is not None else None
            if args.max_pages is not None and args.max_pages >= 1:
                cap = set(range(1, args.max_pages + 1))
                page_set = cap if page_set is None else (page_set & cap)
            if total > 0:
                page_set = {p for p in (page_set or set()) if 1 <= p <= total}
            if not page_set:
                C.record_error(result, "page budget resolved to an empty page set; "
                                       "parsing the whole document instead", "parse.budget")
                page_set = None
        # Write an honest partial result.json *before* parsing so a kill/timeout
        # still leaves a well-formed artifact for the harness to inspect.
        result["status"] = "partial"
        result["parse"] = {"status": "partial", "pages": 0, "blocks": 0}
        result["case_status"] = "incomplete"
        result["summary"] = f"Parsing started for {pdf_path.name}."
        C.write_result(result)
        parsed = parse(pdf_path, out_dir, wk_dir, result, page_set)
        scope_note = (f", scope={parsed['source'].get('page_scope')}"
                      if parsed["source"].get("page_scope") else "")
        result["summary"] = (
            f"Parsed {parsed['source']['file']} ({parsed['source']['pages']} pages{scope_note}, "
            f"{len(parsed['blocks'])} blocks, {len(parsed['sections'])} sections, "
            f"{len(parsed['tables'])} tables, {len(parsed['figures'])} figures, "
            f"{len(parsed['formulas'])} formulas, {len(parsed['references'])} references)."
        )
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "blocks": len(parsed["blocks"]),
                          "pages": parsed["source"]["pages"],
                          "page_scope": parsed["source"].get("page_scope"),
                          "sections": len(parsed["sections"]), "tables": len(parsed["tables"]),
                          "figures": len(parsed["figures"]), "formulas": len(parsed["formulas"]),
                          "references": len(parsed["references"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        # Guarantee a result.json exists even on catastrophic failure.
        try:
            C.ensure_dirs()
            r = C.load_result()
            C.record_error(r, f"{type(exc).__name__}: {exc}", "parse.crash")
            r["status"] = "failed" if r.get("status") in (None, "partial") else r["status"]
            r["parse"] = {"status": "failed", "pages": 0, "blocks": 0}
            r["case_status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
