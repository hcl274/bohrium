#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prepare.py — 解析文献并把正文切分为可翻译的段落单元 + 抽取术语候选。

读取 /input（case.json、task.md、PDF/TXT/DOCX/HTML 或 case.json 内嵌正文），产出：

  work/segments.json   有序翻译单元 {id, page, type, text}
  work/glossary.json   术语候选 {source, target, status=candidate, evidence}
  output/result.json   早期 partial 骨架（诚实落盘）

切分策略：按 PyMuPDF/pdfplumber/pdftotext 的"块"切段，先做双栏阅读顺序纠正，
再按语义分类（标题/段落/图注/公式/参考文献）。段号 S+页码+序号，与原文一一对应，
跨页跨栏的段落不合并、不丢块，下游翻译时按序号续译即可对齐。

术语候选只做"候选"，不锁定：锁定译名必须带原文逐字 quote（见 verify.py 的
"没有 quote 不锁定"规则）。agent 在候选上补 target 并把 status 置为 locked。
例外：case.json 自带术语表（glossary/术语表/terms）以 case_provided 最高优先级
直接锁定合并（quote 自动从原文语料逐字回填）。

同时产出：meta.src_lang/meta.direction（语言与翻译方向检测）、每段 protected
（URL/DOI/邮箱等必须逐字保留的保护令牌，供 agent 翻译时保持、verify.py 强制核验）、
每段 source_hash（NFKC 归一+去空白的 sha256 段级账本）、masked_text/mask_map
（⟪Pn⟫ 译前占位符遮蔽：数字/单位/公式编号/引用标记/作者-年引用/专名/URL/邮箱
先遮蔽再翻译，finalize 回填并核对数量守恒——源头防改数）。

用法：
  python3 prepare.py inventory    # 列出输入与可读状态
  python3 prepare.py prepare      # 解析 + 切段 + 术语候选
  python3 prepare.py run          # inventory + prepare + 写 partial result
  python3 prepare.py selftest     # 端到端正例 + 缺译/组间调换/遮蔽往返/占位符丢失/
                                  # 哈希错段/长度比语气/DOCX/空输入等负例回归
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import _common as C


# ---------------------------------------------------------------------------
# Optional third-party imports (guarded)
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


# ---------------------------------------------------------------------------
# Text extraction ladder
# ---------------------------------------------------------------------------

def page_count(pdf_path: Path) -> int:
    rc, out, _ = C.run_cmd(["pdfinfo", str(pdf_path)], timeout=60)
    if rc == 0:
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        if m:
            return int(m.group(1))
    return 0


def text_layer_present(pdf_path: Path, pages_to_probe: int = 3) -> bool:
    rc, out, _ = C.run_cmd(
        ["pdftotext", "-f", "1", "-l", str(pages_to_probe), str(pdf_path), "-"],
        timeout=120,
    )
    if rc != 0:
        return False
    return len(re.sub(r"\s+", "", out)) >= 40


def _blocks_from_fitz(pdf_path: Path, fitz) -> list:
    blocks = []
    try:
        doc = fitz.open(str(pdf_path))
        for pno, page in enumerate(doc, start=1):
            for bi, b in enumerate(page.get_text("blocks")):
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
        doc.close()
    except Exception:
        pass
    return blocks


def _blocks_from_pdfplumber(pdf_path: Path, plumber) -> list:
    blocks = []
    try:
        with plumber.open(str(pdf_path)) as pdf:
            for pno, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(use_text_flow=False, keep_blank_chars=False)
                lines = {}
                for w in words:
                    key = round(w.get("top", 0) / 6.0)
                    lines.setdefault(key, []).append(w)
                for li, (key, ws) in enumerate(sorted(lines.items())):
                    ws = sorted(ws, key=lambda w: w.get("x0", 0))
                    text = " ".join((w.get("text", "") or "") for w in ws)
                    if text.strip():
                        blocks.append({
                            "id": f"U{pno:04d}{li:03d}", "page": pno,
                            "x0": round(min((w.get("x0", 0) for w in ws)), 1),
                            "y0": round(min((w.get("top", 0) for w in ws)), 1),
                            "x1": round(max((w.get("x1", 0) for w in ws)), 1),
                            "y1": round(max((w.get("bottom", 0) for w in ws)), 1),
                            "text": text.strip(), "type": "text", "col": 0,
                        })
    except Exception:
        pass
    return blocks


def _detect_doc_gutter(word_lines: list, width: float) -> tuple | None:
    """文档级双栏沟槽 [g0, g1]（绝对 x 坐标），单栏/无法确定返回 None。

    双栏 PDF 里左右两栏行常落在同一 y 桶：把「同桶相邻词且水平间隙 ≥12pt」
    的间隙区间 [x1_left, x0_right] 收集起来，取相互重叠最多的簇，用中位数作
    沟槽带。仅当沟槽满足以下条件才采纳（排除右侧公式栏、页边水印等假沟槽）：
      * 位于版面中部带（相对文档宽度 0.30–0.70）；
      * 文档里既有成栏的左栏行（行尾词 x1 < g0）也有成栏的右栏行（行首词
        x0 ≥ g1），各占行数 ≥10%（LoRA 这类「正文+右侧公式」排版不满足）。
    """
    cands = []
    for items in word_lines:
        items = sorted(items, key=lambda it: it[0])
        for a, b in zip(items, items[1:]):
            g = b[0] - a[2]
            if g >= 12:
                cands.append((a[2], b[0]))
    if len(cands) < 10:
        return None
    best_n, best_s, best_e = 0, 0.0, 0.0
    for s, e in cands:
        n = sum(1 for s2, e2 in cands if s2 <= e and s <= e2)
        if n > best_n:
            best_n, best_s, best_e = n, s, e
    if best_n < 8:
        return None
    members = [(s2, e2) for s2, e2 in cands if s2 <= best_e and best_s <= e2]
    ss = sorted(s for s, _ in members)
    ee = sorted(e for _, e in members)
    g0, g1 = ss[len(ss) // 2], ee[len(ee) // 2]
    if g1 - g0 < 4 or width <= 0:
        return None
    if not (0.30 * width <= (g0 + g1) / 2 <= 0.70 * width):
        return None
    total = right_lines = left_lines = 0
    for items in word_lines:
        items = sorted(items, key=lambda it: it[0])
        if not items:
            continue
        total += 1
        if items[0][0] >= g1:
            right_lines += 1
        elif items[-1][2] < g0:
            left_lines += 1
    if total < 50 or right_lines < 0.10 * total or left_lines < 0.10 * total:
        return None
    return (g0, g1)


def _split_words_into_lines(items: list, gutter: tuple | None,
                            min_gap: float = 8.0,
                            col_edges: tuple | None = None) -> list:
    """Same-baseline words → 行（bbox 回退路径的防串栏合并）。

    同一 y 桶内的词按 x0 排序；水平间隙 < min_gap（8pt）恒合并。间隙 ≥8pt 且
    跨过双栏沟槽带时：
    1) 若左侧词恰好止于本页左栏边缘（±1.5pt）且右侧词恰好始于本页右栏边缘
       （±1.5pt），判定为栏间边界，拆行——两栏文字各压在各自栏边上相遇
       （"…can only be|the corpus…"）几乎必是混行；
    2) 否则与「当前行已合并词的间隙（左侧）」及「其后词的间隙（右侧）」
       比较：只有该间隙同时大于两侧最大间隙的 1.25 倍才拆行（缺某一侧只
       比较有值的一侧；两侧都没有则按 ≥20pt 判定）。
    通栏行（作者名单 3/15pt 交替、表格行）两侧都有与之相当的大间隙且
    其词通常不恰落在栏边（如 "Chang→Kenton" 右侧词偏 2pt），不拆；
    栏间边界的孤立大间隙（"Abstract There are two …"）两侧都是小间隙，拆分。
    """
    items = sorted(items, key=lambda w: w[0])
    if not items:
        return []
    left_edge = right_edge = None
    if col_edges is not None:
        left_edge, right_edge = col_edges
    gaps = [items[i + 1][0] - items[i][2] for i in range(len(items) - 1)]
    lines = []
    cur = [items[0]]
    cur_gaps = []
    for idx in range(len(items) - 1):
        it = items[idx + 1]
        a = cur[-1]
        gap = gaps[idx]
        split = False
        if gap >= min_gap and gutter is not None:
            g0, g1 = gutter
            overlap = min(it[0], g1) - max(a[2], g0)
            if overlap > 0:
                edge_hit = (left_edge is not None and right_edge is not None
                            and abs(a[2] - left_edge) <= 1.5
                            and abs(it[0] - right_edge) <= 1.5)
                if edge_hit:
                    split = True
                else:
                    left_gaps = list(cur_gaps)
                    right_gaps = [g for g in gaps[idx + 1:]]
                    sides = [g for g in (left_gaps, right_gaps) if g]
                    if sides:
                        split = all(gap > 1.25 * max(sg) for sg in sides)
                    else:
                        split = gap >= 20.0
        if split:
            lines.append(cur)
            cur = [it]
            cur_gaps = []
        else:
            cur.append(it)
            cur_gaps.append(gap)
    if cur:
        lines.append(cur)
    return lines


def _looks_like_heading_line(text: str) -> bool:
    """行文本是否像标题/章节头（用于单栏水印行的孤立性判定）。

    字母间隔标题（"A Bstract"）折叠后再匹配；短全大写行（"ABSTRACT"）也算。
    论文标题行（"Attention Is All You Need"）不匹配，保持普通正文行身份。
    v1.3.6：编号行改用收紧的 _is_heading_line 验收（表格行/下标行/脚注行不算）。
    """
    norm = C.collapse_letterspacing(text or "")
    if _WORD_HEADING_RE.match(norm) or _REF_HEADER_RE.match(norm):
        return True
    if len(norm) <= 40 and _is_heading_line(norm, text):
        return True
    compact = re.sub(r"\s+", "", norm)
    return bool(len(compact) <= 40 and compact.isalpha() and compact.isupper())


def _wm_line_isolated(lines: dict, keys: list, ki: int, page_w: float) -> bool:
    """单栏文档里「纯水印行」（整行都是页边水印词）是否孤立。

    孤立 = 前一行会 flush 段落（标题样/句尾标点/不存在）且后一行不会并入
    （不存在或 ≥80 字符，与 build_segments 的并段条件一致）。孤立水印行保留
    独立成段（与旧版段数一致，如 lora.pdf 首页的 "Oct"）；会并入相邻正文的
    水印行整体丢弃（如 attention.pdf 首页 "2023" 混进标题-作者段）。
    """
    prev_text = ""
    if ki > 0:
        prev_items = [it for it in lines.get(keys[ki - 1], [])
                      if not (it[2] <= 0.10 * page_w)]
        prev_text = " ".join(it[4] for it in prev_items).strip()
    next_text = ""
    if ki + 1 < len(keys):
        next_items = [it for it in lines.get(keys[ki + 1], [])
                      if not (it[2] <= 0.10 * page_w)]
        next_text = " ".join(it[4] for it in next_items).strip()
    prev_flushes = (not prev_text
                    or re.search(r"[.!?。！？]\s*$", prev_text)
                    or _looks_like_heading_line(prev_text))
    return prev_flushes and (not next_text or len(next_text) >= 80)


def _blocks_from_pdftotext_bbox(pdf_path: Path) -> list:
    blocks = []
    try:
        rc, out, _ = C.run_cmd(["pdftotext", "-bbox", str(pdf_path), "-"], timeout=300)
        if rc != 0:
            return blocks
        parts = re.split(r'<page width="([\d.]+)" height="([\d.]+)">', out)
        # parts[0] 是页前导；之后每 3 项为 (宽, 高, 页面内容)
        pages = []  # (pno, page_w, page_h, [(x0,y0,x1,y1,t), ...])
        for i in range(1, len(parts), 3):
            if i + 2 > len(parts):
                break
            pno = (i + 2) // 3
            w_s, h_s, chunk = parts[i], parts[i + 1], parts[i + 2]
            page_w = float(w_s) if w_s else 0.0
            page_h = float(h_s) if h_s else 0.0
            ws = []
            for m in re.finditer(
                r"<word xMin=\"([\d.]+)\" yMin=\"([\d.]+)\" xMax=\"([\d.]+)\" yMax=\"([\d.]+)\">([^<]*)</word>",
                chunk,
            ):
                ws.append((float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)), m.group(5)))
            pages.append((pno, page_w, page_h, ws))
        # 文档级沟槽检测（跨页统计更稳）：收集所有页的同桶词行
        all_lines = []
        for _, _, _, ws in pages:
            lines = {}
            for (x0, y0, x1, y1, t) in ws:
                lines.setdefault(round(y0 / 6.0), []).append((x0, y0, x1, y1, t))
            all_lines.extend(lines.values())
        doc_w = 0.0
        if all_lines:
            all_ws = [w for items in all_lines for w in items]
            doc_w = max(w[2] for w in all_ws) - min(w[0] for w in all_ws)
        gutter = _detect_doc_gutter(all_lines, doc_w)
        for pno, page_w, page_h, ws in pages:
            # 本页左右栏边缘坐标（众数）：左栏行尾 x1、右栏行首 x0（排除页边水印）。
            # 用于把「两栏词分别恰好压在各自栏边」的混行（"…can only be|the
            # corpus…"）拆开，而作者名单等通栏行（词不恰落在栏边）保持合并。
            col_edges = None
            if gutter is not None and page_w > 0:
                left_ends = [w[2] for w in ws if w[0] < 295.0 and w[2] < 295.0
                             and not (w[2] <= 0.10 * page_w)]
                right_starts = [w[0] for w in ws if w[0] > 300.0
                                and not (w[0] >= 0.90 * page_w)]
                if left_ends and right_starts:
                    from collections import Counter
                    left_edge = Counter(round(x * 2) / 2 for x in left_ends).most_common(1)[0][0]
                    right_edge = Counter(round(x * 2) / 2 for x in right_starts).most_common(1)[0][0]
                    col_edges = (left_edge, right_edge)
            lines = {}
            for (x0, y0, x1, y1, t) in ws:
                lines.setdefault(round(y0 / 6.0), []).append((x0, y0, x1, y1, t))
            keys = sorted(lines)
            bid = 0
            for ki, key in enumerate(keys):
                items = lines[key]
                # 页边水印词剔除（arXiv 竖排水印 "2023"/"24"/"[cs.CL]"/"arXiv:…"）：
                #  * 左侧水印（x1 ≤ 10% 页宽）：双栏文档自 v1.3.4 剔除；v1.3.5 起
                #    单栏文档同样剔除——attention.pdf 首页 "2023"/"[cs.CL]" 混进
                #    标题-作者段、打断作者提取；
                #  * 右侧对称水印（x0 ≥ 90% 页宽）：仍只在双栏文档剔除——单栏文档
                #    右侧常是浮动图/公式（LoRA 首页重参数化图），不得误删。
                #  剔除后整行变空的「纯水印行」：会并入相邻正文段的一律丢弃；
                #  孤立的（前后都不会并段）保留独立成段，保持与旧版一致的段数。
                if page_w > 0:
                    orig_text = " ".join(it[4] for it in items)
                    stripped = [it for it in items
                                if not (it[2] <= 0.10 * page_w
                                        or (gutter is not None and it[0] >= 0.90 * page_w))]
                    if stripped or gutter is not None:
                        items = stripped
                    elif not _wm_line_isolated(lines, keys, ki, page_w):
                        items = stripped  # 纯水印行且会并入相邻正文段 → 丢弃
                else:
                    orig_text = ""
                # y 桶内的词按沟槽再分行，避免左右两栏同行混排
                for sub in _split_words_into_lines(items, gutter, col_edges=col_edges):
                    text = " ".join(it[4] for it in sub)
                    if not text.strip():
                        continue
                    # 底部页眉页码（纯数字，位于页面底部 10% 内）不进正文
                    if page_h > 0 and re.fullmatch(r"\d+", text.strip()) \
                            and min(it[1] for it in sub) > 0.9 * page_h:
                        continue
                    b = {
                        "id": f"U{pno:04d}{bid:03d}", "page": pno,
                        "x0": min(it[0] for it in sub), "y0": min(it[1] for it in sub),
                        "x1": max(it[2] for it in sub), "y1": max(it[3] for it in sub),
                        "text": text.strip(), "type": "text", "col": 0,
                        "_two_col": gutter is not None,
                    }
                    # 单栏页剔除水印词后行文本可能缩短（如 lora 首页 "[cs.CL]
                    # expensive …" 82→74 字符）：若剔除前 ≥80 字符，保持旧版的
                    # 「长行不并入前段」行为，段号结构不变（lora 仍 1012 段）。
                    if gutter is None and orig_text and len(orig_text.strip()) >= 80:
                        b["_wm_was_long"] = True
                    blocks.append(b)
                    bid += 1
    except Exception:
        pass
    return blocks


def _blocks_from_pdftotext_layout(pdf_path: Path) -> list:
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


def extract_blocks(pdf_path: Path) -> list:
    fitz = _try_import_fitz()
    if fitz:
        blocks = _blocks_from_fitz(pdf_path, fitz)
        if blocks:
            return blocks
    plumber = _try_import_pdfplumber()
    if plumber:
        blocks = _blocks_from_pdfplumber(pdf_path, plumber)
        if blocks:
            return blocks
    blocks = _blocks_from_pdftotext_bbox(pdf_path)
    if blocks:
        return blocks
    return _blocks_from_pdftotext_layout(pdf_path)


# ---------------------------------------------------------------------------
# Column / reading order
# ---------------------------------------------------------------------------

def _detect_column_split(blocks: list, page: int) -> float | None:
    page_blocks = [b for b in blocks if b["page"] == page
                   and b["type"] in ("text", "heading", "formula")
                   and b["x1"] > b["x0"]]
    if len(page_blocks) < 6:
        return None
    xs = [b for b in page_blocks if b["x1"] > b["x0"]]
    if not xs:
        return None
    w_min = min(b["x0"] for b in xs)
    w_max = max(b["x1"] for b in xs)
    width = w_max - w_min
    if width < 380:
        return None
    narrow = [(b["x0"] + b["x1"]) / 2 for b in xs if (b["x1"] - b["x0"]) < 0.55 * width]
    if len(narrow) < 6:
        return None
    narrow.sort()
    best_gap, best_pos = 0.0, None
    for i in range(len(narrow) - 1):
        gap = narrow[i + 1] - narrow[i]
        if gap > best_gap:
            best_gap = gap
            best_pos = (narrow[i] + narrow[i + 1]) / 2
    if best_gap >= 24 and best_pos is not None:
        left = sum(1 for c in narrow if c < best_pos)
        right = len(narrow) - left
        if left >= 3 and right >= 3:
            return best_pos
    return None


def assign_columns(blocks: list) -> list:
    pages = sorted({b["page"] for b in blocks})
    ordered = []
    for page in pages:
        page_blocks = [b for b in blocks if b["page"] == page]
        split = _detect_column_split(page_blocks, page)
        xs = [b for b in page_blocks if b["x1"] > b["x0"]]
        width = (max(b["x1"] for b in xs) - min(b["x0"] for b in xs)) if xs else 0
        center = ((max(b["x1"] for b in xs) + min(b["x0"] for b in xs)) / 2) if xs else 0
        for b in page_blocks:
            span = b["x1"] - b["x0"]
            mid = (b["x0"] + b["x1"]) / 2
            # 居中元素（标题/作者/日期/摘要标题）横跨两栏中间，不是左栏或右栏内容：
            # 中点接近版面水平中心时按通栏处理（col 0），避免单栏论文被误分两栏。
            if width > 0 and abs(mid - center) < 0.15 * width and 0 < span < 0.6 * width:
                b["col"] = 0
            elif width > 0 and span > 0.55 * width:
                b["col"] = 0
            elif split is not None:
                c = (b["x0"] + b["x1"]) / 2
                b["col"] = 0 if c <= split else 1
            else:
                b["col"] = 0
        page_blocks.sort(key=lambda b: (b["col"], b["y0"], b["x0"]))
        ordered.extend(page_blocks)
    return ordered


# ---------------------------------------------------------------------------
# Semantic classification
# ---------------------------------------------------------------------------

# 单词型章节标题（不含编号行），供 _is_heading_line 组合与参考文献区边界判定复用
_WORD_HEADING_RE = re.compile(
    r"^(?:Abstract|Introduction|Background|Methods?|Materials?|Results?|"
    r"Discussion|Conclusion|Conclusions|References?|Acknowledgments?|"
    r"Appendix|Supplementary|Related Works?|"
    r"摘要|引言|方法|结果|讨论|结论|参考文献|致谢|附录)\s*$",
    re.IGNORECASE,
)
# 编号行（章节编号 + 至少一个非空白字符）：v1.3.6 起只作为「编号行模式」用于
# 检测（是否判 heading 由 _is_heading_line 收紧验收），不再直接决定 heading。
_NUM_LINE_RE = re.compile(r"^\d+(\.\d+)*[\.\)]?\s+\S")
# 编号行验收（v1.3.6 收紧）：require ≥2 content words or a Title-Case phrase，
# reject lines dominated by digits/tokens——
# 行内数学下标/表格行（"1 n"、"1 2"、"1024 128 …"）、脚注 URL 行（"1 http://…"）、
# 轴刻度/年份/引用行（"0.0 5.77 24.6"、"2014) methods…"、"2101.00121. arXiv:…"）
# 不再误判为标题。合法标题（"5 Training"、"3 BERT"、"3.2.1 Scaled Dot-Product
# Attention"、"4.2 SQuAD v1.1"、"5.1 B"）保持 heading。
_HEADING_FUNC_RE = re.compile(
    r"^(?:a|an|the|on|of|in|and|or|for|with|to|by|at|from|as|is|are|be|"
    r"via|per|vs|over|under)$",
    re.IGNORECASE,
)
_HEADING_TITLE_WORD_RE = re.compile(r"^[A-Z][A-Za-z0-9'’\-]*$")
_YEAR_TOKEN_RE = re.compile(r"^(?:19|20)\d{2}[a-z]?\.?$")
_URLISH_TOKEN_RE = re.compile(r"^(?:https?://|www\.)|arxiv[:.]|@", re.IGNORECASE)


def _numbered_heading_ok(text: str) -> bool:
    """编号行是否真是章节标题（v1.3.6 收紧的验收规则）。

    判定顺序：
      1) 编号后为已知章节词（Introduction/参考文献等）→ 是；
      2) 编号后为 Title-Case 短语（≥1 个 Title-Case 词，允许功能词/单字母/
         版本号/纯符号 token）→ 是；
      3) 编号后 ≥2 个内容词且小写非功能词 ≤1 个 → 是（"Scaling Up To
         GPT-3 175B"、"Applications of Attention in our Model"）。
    拒绝：编号整数部分为 0（"0.0 5.77…" 轴刻度）、编号是年份（2014) methods…）、
    编号后以数字/小写/符号开头（"1024 128…"、"1 n"、"60 × 10 4"）、含 URL/arXiv/
    邮箱 token（"1 http://…"、"2101.00121. arXiv:…"）、含纯年份 token、被数字/
    符号 token 主导、句散文行（≥2 个小写非功能词："4 We note that…"）。
    """
    t = (text or "").strip()
    m = re.match(r"^(\d+(?:\.\d+)*)[\.\)]?\s+(.+)$", t)
    if not m:
        return False
    num, rest = m.group(1), m.group(2).strip()
    ipart = num.split(".")[0]
    if ipart == "0" or re.fullmatch(r"(?:19|20)\d{2}", ipart):
        return False  # 0.x 轴刻度行 / 年份开头行
    if not re.match(r"^[A-Z\u4e00-\u9fff]", rest):
        return False  # 数字/小写/符号开头 → 表格行/脚注/下标行
    if _WORD_HEADING_RE.match(rest):
        return True  # "1 Introduction"
    # 纯中文短语（≥2 个汉字、无长 ASCII 词、无数字）：按标题接受（"3.1 模型架构"），
    # 避免中译英文档的编号小节被收紧规则误降级。
    cjk_chars = sum(1 for ch in rest if "\u4e00" <= ch <= "\u9fff")
    if cjk_chars >= 2 and not re.search(r"[A-Za-z]{2,}", rest) and not re.search(r"\d", rest):
        return True
    words = [w for w in rest.split() if w]
    if not words:
        return False
    # 脚注/链接/邮箱行与纯年份引用行
    if any(_URLISH_TOKEN_RE.search(w) for w in words):
        return False
    if any(_YEAR_TOKEN_RE.match(w) for w in words):
        return False
    # 单词且含数字（"2 ResNet-56" 图注/轴标签残片；"3 BERT" 等不含数字不受影响）
    if len(words) == 1 and re.search(r"\d", words[0]):
        return False
    title_words = 0
    lowercase_content = 0
    content_words = 0
    digitish_words = 0
    phrase_ok = True
    for w in words:
        letters = re.sub(r"[^A-Za-z]", "", w)
        has_cjk = bool(re.search(r"[\u4e00-\u9fff]", w))
        if _HEADING_FUNC_RE.match(w):
            content_words += 1
            continue
        if _HEADING_TITLE_WORD_RE.match(w) and len(letters) >= 2:
            title_words += 1
            content_words += 1
            continue
        if w.isupper() and len(letters) == 1 and "." in num:
            title_words += 1  # "5.1 B" 单字母小节名（多级编号才放行）
            content_words += 1
            continue
        if len(letters) <= 1 and not has_cjk and not re.search(r"[A-Za-z]{2,}", w):
            # 单字母 / 纯数字 / 纯符号 token → 中性（"7.2 … RANK r FOR LORA?" 的 r）
            if re.search(r"\d", w) or not has_cjk:
                digitish_words += 1
            continue
        if re.match(r"^[a-z]", w):
            if re.search(r"\d", w):
                continue  # "v1.1" 版本号 → 中性
            lowercase_content += 1
            phrase_ok = False
            continue
        phrase_ok = False
    if phrase_ok and title_words >= 1:
        return True
    if content_words >= 2 and lowercase_content <= 1 and digitish_words <= content_words:
        return True
    return False


def _is_heading_line(text: str, raw: str | None = None) -> bool:
    """行是否像章节标题（v1.3.6 收紧：编号行按 _numbered_heading_ok 验收）。

    单词型章节标题（Abstract/Introduction/参考文献…）行为与旧版一致；
    编号行不再"有编号即标题"，行内数学下标/表格行/脚注行不再误判。
    `text` 通常为 collapse_letterspacing 后的归一化文本；`raw` 为原文——
    字母间隔折叠可能把 "SQuAD v1.1" 黏成 "SQuADv1.1"（"D v" 被当字母间隔），
    此时再对原文做一次编号行验收，避免合法标题被折叠产物误伤。
    """
    t = (text or "").strip()
    if not t:
        return False
    if _WORD_HEADING_RE.match(t) or _REF_HEADER_RE.match(t):
        return True
    if _numbered_heading_ok(t):
        return True
    r = (raw or "").strip()
    if r and r != t:
        return _numbered_heading_ok(r)
    return False


_CAPTION_RE = re.compile(
    r"^(Fig(?:ure)?\.?\s*\d+|图\s*\d+|Table\s+\d+|表\s*\d+|Scheme\s+\d+|Algorithm\s+\d+)",
    re.IGNORECASE,
)
_REF_MARKER_RE = re.compile(r"^\[\d+\]|^\[\d+[-,]\d+\]")
# 参考文献区头（先经 collapse_letterspacing 归一化再匹配，"R EFERENCES" 等字母间隔排版可识别）
_REF_HEADER_RE = re.compile(r"^(References?|参考文献)\b", re.IGNORECASE)
# 文献条目特征（年份 / arXiv / 会议期刊 / 页码卷期等）：
# 参考文献区之外的正文行可能以 "[16]" 开头（引用标记恰好落在行首），
# 只有同时具备文献条目特征才判 ref，避免正文被误伤。
_REF_ENTRY_HINT_RE = re.compile(
    r"(?:19|20)\d{2}[a-z]?\b"
    r"|\b(?:arXiv|ICLR|NIPS|NeurIPS|ICML|ACL|EMNLP|CVPR|AAAI|IJCAI|"
    r"Proceedings?|Conference|Workshop|Symposium|Journal|Transactions?|"
    r"Press|Springer|ACM|IEEE|MIT\s*Press|University\s*Press|"
    r"pp?\.|vol(?:ume)?s?\.?|et\s+al\.?|\bEds?\.|\beditors?)\b",
    re.IGNORECASE,
)
# 无 [N] 编号的参考文献条目首行特征：作者名单开头（"Armen Aghajanyan, ..."、
# "Zeyuan Allen-Zhu and Yuanzhi Li. ..."）。
_REF_AUTHOR_START_RE = re.compile(
    r"^(?:[A-Z][a-z]+(?:[-'’][A-Z][a-z]+)*\s+(?:and\s+)?)+"
    r"[A-Z][a-z]+(?:[-'’][A-Z][a-z]+)*[,.]\s"
)
_FORMULA_HINT_RE = re.compile(r"[=<>≤≥±×÷∫∑∏√∞∂∇≈≠]|\\[a-zA-Z]+")
# 含数学符号的行仍可能是完整句散文（正文句）：
#  * 句尾标点后续大写词（". Due to …"、". Even with …"）＝继续成句；
#  * 常见散文功能词/动词（the/of/and/with/we/each…）。
# 命中任一即视为散文句 → 不按纯公式块分类，照常参与 S7/S8/S9 核验。
_FORMULA_PROSE_CONT_RE = re.compile(r"[.!?]\s+[A-Z]")
_FORMULA_PROSE_WORD_RE = re.compile(
    r"\b(?:the|of|and|or|this|that|these|those|with|for|each|their|our|its|"
    r"his|her|is|are|was|were|has|have|had|we|they|due|from|into|such|also|"
    r"using|used|use|during|instead)\b",
    re.IGNORECASE,
)


def _formula_prose(text: str) -> bool:
    """含数学符号的行是否是完整句散文（只判 prose，不判公式纯度）。"""
    if _FORMULA_PROSE_CONT_RE.search(text or ""):
        return True
    return bool(_FORMULA_PROSE_WORD_RE.search(text or ""))


def _has_letterspacing(text: str) -> bool:
    """文本里存在可折叠的字母间隔排版（collapse 前后不同）。"""
    return C.collapse_letterspacing(text or "") != (text or "")


def classify_blocks(blocks: list) -> list:
    in_refs = False
    n = len(blocks)
    i = 0
    while i < n:
        b = blocks[i]
        text = b["text"].strip()
        # 字母间隔排版（"R EFERENCES"、"A BSTR ACT" 等）先折叠再匹配，
        # 仅用于判定，不改写段落原文。
        norm = C.collapse_letterspacing(text)
        # 字母间隔标题可能被 bbox 拆成相邻两行（"R" + "EFERENCES"）：
        # 合并相邻同页短块再归一化，命中标题词时把两块合并为标题块。
        combo_text = None
        combo_norm = None
        if i + 1 < n and blocks[i + 1]["page"] == b["page"] and len(text) <= 16:
            nxt_text = blocks[i + 1]["text"].strip()
            if nxt_text:
                c = (text + " " + nxt_text).strip()
                cn = C.collapse_letterspacing(c)
                if (_WORD_HEADING_RE.match(cn) or _REF_HEADER_RE.match(cn)) \
                        and not (_is_heading_line(norm, text) or _REF_HEADER_RE.match(norm)):
                    combo_text, combo_norm = c, cn
        if combo_text is not None:
            b["text"] = combo_text
            b["type"] = "heading"
            blocks[i + 1]["text"] = ""  # 被并入标题块，避免残留为独立段
            if _REF_HEADER_RE.match(combo_norm):
                in_refs = True
            i += 2
            continue
        if _CAPTION_RE.match(norm):
            b["type"] = "caption"
        elif _NUM_LINE_RE.match(norm) and len(text) <= 80:
            # v1.3.6：编号行先按收紧规则验收——行内数学下标/表格行/脚注 URL 行
            # 不再判 heading，降级为独立正文段（不并入相邻段落，段号结构不变）；
            # 合法章节编号行（"5 Training"、"3.2.1 Scaled Dot-Product Attention"）
            # 仍判 heading。
            if _is_heading_line(norm, text):
                b["type"] = "heading"
                if _REF_HEADER_RE.match(norm):
                    in_refs = True
                elif _WORD_HEADING_RE.match(norm):
                    in_refs = False  # 其他章节标题（Appendix/致谢等）结束参考文献区
            else:
                b["type"] = "text"
                b["_standalone"] = True
        elif _is_heading_line(norm, text) and len(text) <= 80:
            b["type"] = "heading"
            # "References/参考文献" 通常先被上面的通用标题规则命中：
            # 命中时同样开启参考文献区，供后续行首 [N] 条目判定使用。
            if _REF_HEADER_RE.match(norm):
                in_refs = True
            elif _WORD_HEADING_RE.match(norm):
                in_refs = False  # 其他章节标题（Appendix/致谢等）结束参考文献区
        elif _REF_HEADER_RE.match(norm):
            b["type"] = "heading"
            in_refs = True
        elif in_refs and _has_letterspacing(text) and norm and len(norm) >= 4 and norm.isupper():
            # 参考文献区后的字母间隔全大写行 = 新章节标题（附录等），结束 ref 区，
            # 避免附录正文被 hint 规则误判为参考文献条目。
            in_refs = False
            b["type"] = "text"
        elif _REF_MARKER_RE.match(text):
            # 行首 "[N]" 片段：仅当处于参考文献区（References 标题之后）或
            # 同时具备文献条目特征（年份/venue/arXiv 等）才判 ref；
            # 正文被换行拆出的 "[16] …" 片段按正文处理。
            if in_refs or _REF_ENTRY_HINT_RE.search(text):
                b["type"] = "ref"
            else:
                b["type"] = "text"
        elif in_refs and (_REF_ENTRY_HINT_RE.search(text) or _REF_AUTHOR_START_RE.match(text)):
            # 参考文献区内不带 [N] 编号的条目（arXiv 样式：作者 + 年份/venue/URL）：
            # 首行按作者名单开头、后续行按文献条目特征判 ref，避免整区误归正文。
            b["type"] = "ref"
        elif text.count("=") >= 1 and len(text) < 160 and _FORMULA_HINT_RE.search(text):
            if _formula_prose(text):
                # 含数学符号的完整句散文（∑/∈/→ 混排句）：改判正文（参与 S7/S8/S9
                # 核验），但保持独立单元不并入相邻段落，段号结构与旧版一致。
                b["type"] = "text"
                b["_was_formula"] = True
            else:
                b["type"] = "formula"
        else:
            b["type"] = "text"
        i += 1
    return blocks


# ---------------------------------------------------------------------------
# Segmentation
# ---------------------------------------------------------------------------

def build_segments(blocks: list, x_guard: bool = False) -> list:
    """Turn ordered blocks into stable translation units S+page+seq.

    Consecutive short text fragments in the same column are merged so a
    paragraph split by a soft line break stays one unit; captions/formulas/
    headings/refs are kept as their own units so their numbers can be checked.

    x_guard=True（bbox 回退路径检测到双栏沟槽的文档）时，合并还要求 x 区间
    重叠（容差 6pt）：右栏短行被居中规则误判为 col 0 时不会并入左栏段落
    （"…representations of lobert and Weston, 2008)." 不再混行）。单栏文档
    （LoRA 等，无沟槽）不启用，保持与旧版一致的段结构；无坐标的 layout
    回退块（x0=x1=0）恒满足重叠条件，行为不变。
    """
    segments = []
    buf = None  # open paragraph {page, col, type, parts, x0, x1}

    def flush():
        nonlocal buf
        if buf is not None:
            text = " ".join(buf["parts"]).strip()
            if text:
                segments.append({"id": "", "page": buf["page"], "col": buf["col"],
                                 "type": buf["type"], "text": text})
            buf = None

    for b in blocks:
        t = b["type"]
        if t == "text":
            if b.get("_was_formula"):
                # 含数学符号的混排散文句（曾被公式规则命中，v1.3.5 改判正文）：
                # 保持独立单元、不并入相邻段落，段号结构与旧版一致（bert/lora
                # 段数不变），且类型为 text 后照常参与 S7/S8/S9 核验。
                flush()
                segments.append({"id": "", "page": b["page"], "col": b["col"],
                                 "type": "text", "text": b["text"].strip()})
                continue
            if b.get("_standalone"):
                # v1.3.6：编号行但非标题（行内数学下标/表格行/脚注行）降级为
                # 独立正文段——不并入相邻段落，段号结构与旧版一致（attention
                # 仍 458 段、bert 仍 642 段、lora 仍 1012 段）。
                flush()
                segments.append({"id": "", "page": b["page"], "col": b["col"],
                                 "type": "text", "text": b["text"].strip()})
                continue
            if _REF_MARKER_RE.match(b["text"].strip()):
                # 正文中以 "[N]" 开头的行（引用标记恰好落在行首）：保持独立段
                # 边界（前后都不合并），既避免与相邻行合并造成段号漂移，
                # 也与旧版把这类行当参考文献条目时的切分结构兼容。
                flush()
                segments.append({"id": "", "page": b["page"], "col": b["col"],
                                 "type": "text", "text": b["text"].strip()})
                continue
            if buf is not None and buf["page"] == b["page"] and buf["col"] == b["col"] \
                    and len(b["text"]) < 80 and not b.get("_wm_was_long") \
                    and not re.search(r"[.!?。！？]\s*$", buf["parts"][-1]) \
                    and (not x_guard or (b["x0"] <= buf["x1"] + 6 and b["x1"] >= buf["x0"] - 6)):
                buf["parts"].append(b["text"])
                buf["x0"] = min(buf["x0"], b["x0"])
                buf["x1"] = max(buf["x1"], b["x1"])
            else:
                flush()
                buf = {"page": b["page"], "col": b["col"], "type": "text",
                       "parts": [b["text"]], "x0": b["x0"], "x1": b["x1"]}
        else:
            flush()
            segments.append({"id": "", "page": b["page"], "col": b["col"],
                             "type": t, "text": b["text"].strip()})
    flush()

    # stable ids: S + 4-digit page + 3-digit sequence
    for i, s in enumerate(segments, start=1):
        s["id"] = f"S{s['page']:04d}-{i:03d}"
        s["src_chars"] = len(s["text"])
        s["protected"] = protect_tokens(s["text"])
    return segments


# ---------------------------------------------------------------------------
# Glossary candidates
# ---------------------------------------------------------------------------

_ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,7}\b")
_TITLE_PHRASE_RE = re.compile(r"\b(?:[A-Z][a-z]{2,}(?:-[A-Z][a-z]{2,})*[ \t]+){1,3}[A-Z][a-z]{2,}(?:-[A-Z][a-z]{2,})*\b")


def extract_glossary_candidates(segments: list, corpus: str, limit: int = 60) -> list:
    """Deterministic candidate extraction (never locks a translation).

    Candidates = acronyms + title-case phrases. Each candidate carries a
    verbatim quote from the corpus so downstream can enforce "no quote, no lock".
    """
    norm_corpus = C.normalize_quote(corpus)
    candidates = {}
    # acronyms first (cheap, high precision)
    for m in _ACRONYM_RE.finditer(corpus):
        term = m.group(0)
        if term in ("I", "A", "The", "An", "Fig", "Table", "URL", "DOI", "HTTP", "PDF"):
            continue
        candidates.setdefault(term, 0)
        candidates[term] += 1
    # title-case phrases
    for m in _TITLE_PHRASE_RE.finditer(corpus):
        term = m.group(0).strip()
        if 6 <= len(term) <= 60:
            candidates.setdefault(term, 0)
            candidates[term] += 1
    # sort by frequency then length (more specific first)
    ranked = sorted(candidates.items(), key=lambda kv: (-kv[1], -len(kv[0])))[:limit]
    out = []
    for term, freq in ranked:
        q = C.normalize_quote(term)
        quote = term if q in norm_corpus else ""
        out.append({
            "source": term, "target": "", "status": "candidate", "freq": freq,
            "evidence": {"quote": quote} if quote else {},
        })
    return out


# ---------------------------------------------------------------------------
# Language detection / protected tokens / case-provided glossary
# ---------------------------------------------------------------------------

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_URL_RE = re.compile(r"https?://[^\s\)\]\},;]+")
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\)\]\},;]+")
_EMAIL_RE = re.compile(
    r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b"
    r"|\{[^{}@\s][^{}@]*\}@[\w-]+\.[\w.-]{2,}\b"
)


def detect_language(text: str) -> str:
    """启发式源语言检测：CJK 占比 >= 0.35 视为中文，否则英文（仅用于方向标注）。"""
    cjk = len(_CJK_RE.findall(text or ""))
    latin = len(_LATIN_RE.findall(text or ""))
    if cjk + latin == 0:
        return "unknown"
    return "zh" if cjk / (cjk + latin) >= 0.35 else "en"


def protect_tokens(text: str) -> list:
    """URL/DOI/邮箱等必须逐字保留的保护令牌（agent 保持原样，verify 强制核验）。

    令牌尾部标点（句号/逗号/括号等）不属于 URL/DOI 本体，剥掉后再记录，
    避免译文把句尾标点换成中文标点时误报。
    """
    out = []
    for regex in (_URL_RE, _DOI_RE, _EMAIL_RE):
        for m in regex.finditer(text or ""):
            token = re.sub(r"[.,;:!?\"'（）)\]]+$", "", m.group(0))
            if token:
                out.append(token)
    return out


# ---------------------------------------------------------------------------
# 译前占位符遮蔽（v1.4.0）：数字/单位/公式编号/引用标记/作者-年引用/专名/URL/邮箱
# 先替换为 ⟪Pn⟫ 再翻译、finalize 从译文回填并核对数量守恒（源头防改数）。
# ---------------------------------------------------------------------------

_MASK_BRACKET_CITE_RE = re.compile(r"\[\s*\d[^\[\]]{0,40}\]")
_MASK_FORMULA_NUM_RE = re.compile(r"\(\s*\d+(?:\.\d+)?[a-z]?\s*\)")
# 作者-年括号引用：(Dai & Le, 2015)、(Brown et al., 2020)、(Thomee et al., 2016)
# 及多引用 (Dai & Le, 2015; Peters et al., 2018; …)：括号内以大写人名开头、
# 含 19xx/20xx 年份且带 et al./&/; 等文献引用信号；不匹配纯年份 "(1999)"、
# 不以大写字母开头的数学式 "(x + 1)"。
_MASK_PARCITE_RE = re.compile(
    r"\([A-Z][A-Za-z'’\-\.]+(?:(?:\s+(?:&|and)\s+[A-Z][A-Za-z'’\-\.]+)+"
    r"|\s+[A-Z][A-Za-z'’\-\.]+)*?(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}[a-z]?"
    r"(?:\s*;\s*[A-Z][A-Za-z'’\-\.]+(?:(?:\s+(?:&|and)\s+[A-Z][A-Za-z'’\-\.]+)+"
    r"|\s+[A-Z][A-Za-z'’\-\.]+)*?(?:\s+et\s+al\.)?,?\s*(?:19|20)\d{2}[a-z]?)*\s*\)"
)
# 数字本体（千分位/小数/科学计数）
_MASK_NUM_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:[eE][+-]?\d+)?"
                          r"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
# 数字后紧跟的量级词（400 million → 整体遮蔽，译文保留原文写法）
_MASK_SCALE_WORDS = {"million", "billion", "trillion", "thousand", "hundred",
                     "万", "亿", "兆", "千", "百", "十", "万级", "亿级"}
# 数字后紧跟的紧凑单位后缀（110M、175B、25 C、5 mM、12.4%、20 years→仅数字）
_MASK_UNIT_WORDS = {
    "%", "‰", "°C", "°F", "℃", "K", "B", "M", "G", "T",
    "mM", "mg", "kg", "µg", "μg", "µm", "μm", "nm", "mm", "cm", "km",
    "Hz", "kHz", "MHz", "GHz", "ms", "s", "min", "h", "dB", "pt", "px",
    "W", "V", "N", "C", "F", "L", "A", "x", "×",
}
# 专名 token：含数字的字母串（GPT-3、ResNet-50、YFCC100M、arXiv:2103.00020v1）、
# 驼峰/中位大写（ImageNet、YouTube、OpenAI、BoW、ConVIRT）、全大写缩写
# （OCR/NLP/CLIP/SOTA/CNN，≥2 字母）。首字母大写的普通词（From/Learning）
# 不命中；句首词豁免（除非含数字）。
_MASK_PROPER_TOKEN_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ0-9'’\-./:]*")
_MASK_NAME_ETAL_RE = re.compile(
    r"\b[A-Z][A-Za-z'’\-\.]+\s+(?:&\s+[A-Z][A-Za-z'’\-\.]+|[A-Z][A-Za-z'’\-\.]+)?\s*"
    r"et\s+al\."
)


def _mask_is_proper(token: str) -> bool:
    """token 是否像专名（模型名/缩写/驼峰名），只做机械形状判定。"""
    t = token.strip(".,;:()[]\"'“”„«»")
    if len(t) < 2:
        return False
    if re.search(r"\d", t) and re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", t):
        return True  # 含数字的字母串：GPT-3 / ResNet-50 / YFCC100M / arXiv:2103.00020v1
    if re.search(r"[a-zà-öø-ÿ][A-ZÀ-Ö]", t):
        return True  # 中位大写：ImageNet / YouTube / OpenAI / BoW / ConVIRT
    if t.isupper() and t.isalpha() and len(t) >= 2:
        return True  # 全大写缩写：OCR / NLP / CLIP / SOTA / CNN
    return False


def _mask_expand_number_token(text: str, s: int, e: int):
    """数字若与字母粘连（GPT-3/ResNet-50/arXiv:2103.00020v1/16x16），把整个
    字母数字 token 作为单个遮蔽区（返回新 (s,e)）；纯数字（前后是空白/标点）
    返回 None 不扩展。只扩展含至少一个字母的 token，避免把数字串误并。"""
    while s > 0 and text[s - 1] in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789./:-":
        s -= 1
    while e < len(text) and text[e] in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789./:-":
        e += 1
    if re.search(r"[A-Za-z]", text[s:e]):
        return s, e
    return None


def mask_text(text: str, seg_type: str = "text") -> tuple:
    """译前遮蔽：把易被模型改写的片段替换为 ⟪Pn⟫ 占位符。

    返回 (masked_text, mask_map)，mask_map = [{"placeholder","original","kind"}]。
    顺序（先者优先，重叠跳过）：URL/DOI/邮箱 → 作者-年括号引用 → 括号公式编号 →
    [N] 引用标记 → 数字(+量级词/单位后缀) → 专名（text/caption/heading）。
    formula/ref 段不做遮蔽（保留原文约定），返回原文本与空映射。
    """
    text = text or ""
    if seg_type in ("formula", "ref"):
        return text, []
    spans = []  # (start, end, kind, original)
    covered = set()

    def _try(pat, kind, text):
        for m in pat.finditer(text):
            s, e = m.span()
            if e <= s:
                continue
            if covered.intersection(range(s, e)):
                continue
            token = text[s:e]
            if kind == "protected":
                stripped = re.sub(r"[.,;:!?\"'（）)\]]+$", "", token)
                if not stripped:
                    continue
                e = s + len(stripped)  # 尾部标点不属于令牌本体：不入遮蔽区、保持原样
                token = stripped
            spans.append((s, e, kind, token))
            covered.update(range(s, e))

    _try(_URL_RE, "protected", text)
    _try(_DOI_RE, "protected", text)
    _try(_EMAIL_RE, "protected", text)
    _try(_MASK_PARCITE_RE, "cite", text)
    _try(_MASK_FORMULA_NUM_RE, "formula_num", text)
    _try(_MASK_BRACKET_CITE_RE, "cite", text)
    # 数字 + 可选量级词/单位后缀（含 400 million、25 C、110M、12.4%）。
    # 数字与字母粘连的 token（GPT-3/ResNet-50/16x16/arXiv:2103.00020v1）
    # 先整体扩展成一个遮蔽区，避免把 "GPT-3" 拆成 "GPT-⟪P⟫"。
    for m in _MASK_NUM_RE.finditer(text):
        s, e = m.span()
        if e <= s or covered.intersection(range(s, e)):
            continue
        ext_span = _mask_expand_number_token(text, s, e)
        if ext_span is not None:
            s, e = ext_span
            if covered.intersection(range(s, e)):
                continue
            spans.append((s, e, "number", text[s:e]))
            covered.update(range(s, e))
            continue
        tail = text[e:]
        ext = 0
        sm = re.match(r"\s+(million|billion|trillion|thousand|hundred)", tail, re.I)
        if sm and sm.group(1).lower() in _MASK_SCALE_WORDS:
            ext = sm.end()
        else:
            sm = re.match(r"\s*(万|亿|兆|千|百|十)(?![A-Za-z0-9])", tail)
            if sm:
                ext = sm.end()
        if not ext:
            sm = re.match(r"\s*([A-Za-zμ°%][A-Za-zμ°%./-]{0,3})(?![A-Za-z])", tail)
            if sm and sm.group(1) in _MASK_UNIT_WORDS:
                ext = sm.end()
        e2 = e + ext
        spans.append((s, e2, "number", text[s:e2]))
        covered.update(range(s, e2))
    # 专名：只遮蔽机械可判的形状（含数字字母串/驼峰中位大写/全大写缩写/名字+et al.）。
    # 句首词同样遮蔽——能匹配到这里的句首词（ImageNet/CLIP/GPT-3 等）几乎必是
    # 专名；普通句首词（We/Could/Learning）不满足形状规则，本来就不会命中。
    if seg_type in ("text", "caption", "heading"):
        for m in _MASK_NAME_ETAL_RE.finditer(text):
            s, e = m.span()
            if covered.intersection(range(s, e)):
                continue
            spans.append((s, e, "proper", text[s:e]))
            covered.update(range(s, e))
        for m in _MASK_PROPER_TOKEN_RE.finditer(text):
            s, e = m.span()
            if covered.intersection(range(s, e)):
                continue
            tok = m.group(0)
            stripped = tok.rstrip(".,;:!?")
            if not _mask_is_proper(stripped):
                continue
            e = s + len(stripped)  # 尾部句读不属于专名本体，留在占位符外保持原样
            spans.append((s, e, "proper", stripped))
            covered.update(range(s, e))

    spans.sort(key=lambda x: x[0])
    masked_parts, cursor, mapping = [], 0, []
    for i, (s, e, kind, original) in enumerate(spans, start=1):
        masked_parts.append(text[cursor:s])
        ph = f"⟪P{i}⟫"
        masked_parts.append(ph)
        mapping.append({"placeholder": ph, "original": original, "kind": kind})
        cursor = e
    masked_parts.append(text[cursor:])
    return "".join(masked_parts), mapping


# ---------------------------------------------------------------------------
# DOCX 材料支持（v1.4.0，仅标准库 zipfile + re）
# ---------------------------------------------------------------------------

def extract_docx_paragraphs(path: Path) -> list:
    """从 .docx 的 word/document.xml 提取段落文本（w:p 切段）。

    返回 [(style, text), …]；style 取 w:pPr/w:pStyle 的 w:val（无样式为空串）。
    支持纯文本段落：w:t 文本按顺序拼接，w:tab→制表符、w:br→换行，XML 实体
    反转义。已知限制：表格内文字、文本框、图片/公式对象、批注不提取；
    嵌套复杂布局（如文本框含多段）只保留 w:t 文本，结构信息丢弃。
    """
    import zipfile
    try:
        with zipfile.ZipFile(str(path)) as zf:
            names = set(zf.namelist())
            target = "word/document.xml"
            if target not in names:
                # 某些生成器用不同大小写/路径：只认标准位置，找不到即失败
                target = next((n for n in names
                               if n.lower().replace("\\", "/") == "word/document.xml"),
                              None)
                if not target:
                    return []
            xml = zf.read(target).decode("utf-8", "replace")
    except Exception:
        return []
    paras = re.findall(r"<w:p\b[^>]*>.*?</w:p>", xml, re.S)
    if not paras:
        paras = [xml]
    out = []
    for p in paras:
        m = re.search(r'<w:pStyle\b[^>]*w:val="([^"]+)"', p)
        style = m.group(1) if m else ""
        body = p
        runs = re.findall(r"<w:t\b[^>]*>(.*?)</w:t>", body, re.S)
        text = "".join(runs)
        text = re.sub(r"<w:tab\b[^>]*/>", "\t", text)
        text = re.sub(r"<w:br\b[^>]*/>", "\n", text)
        text = text.replace("&lt;", "<").replace("&gt;", ">").replace(
            "&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")
        out.append((style, text.strip()))
    return out


def _segments_from_docx(paras: list, src_path: Path) -> list:
    """DOCX 段落 → segments（每个 w:p 一段，样式 Heading*/Title 判 heading）。

    复用纯文本路径的语义分类链（标题/图注/公式/参考文献/正文），另以显式
    段落样式覆盖 heading 判定（Heading1-9、Title、标题 类样式名）。
    """
    segments = []
    in_refs = False
    for seq, (style, p) in enumerate(paras, start=1):
        if not p:
            continue
        seg_type = "text"
        norm = C.collapse_letterspacing(p)
        style_heading = bool(re.search(r"heading|title|标题", style, re.I))
        if _CAPTION_RE.match(norm):
            seg_type = "caption"
        elif style_heading or (_is_heading_line(norm, p) and len(p) <= 80):
            seg_type = "heading"
            if _REF_HEADER_RE.match(norm):
                in_refs = True
            elif _WORD_HEADING_RE.match(norm):
                in_refs = False
        elif _REF_HEADER_RE.match(norm):
            seg_type = "heading"
            in_refs = True
        elif in_refs and _has_letterspacing(p) and norm and len(norm) >= 4 and norm.isupper():
            in_refs = False
        elif _REF_MARKER_RE.match(p):
            seg_type = "ref" if (in_refs or _REF_ENTRY_HINT_RE.search(p)) else "text"
        elif in_refs and (_REF_ENTRY_HINT_RE.search(p) or _REF_AUTHOR_START_RE.match(p)):
            seg_type = "ref"
        elif p.count("=") >= 1 and len(p) < 160 and _FORMULA_HINT_RE.search(p) \
                and not _formula_prose(p):
            seg_type = "formula"
        segments.append({"id": f"S0001-{seq:03d}", "page": 1, "col": 0,
                         "type": seg_type, "text": p, "src_chars": len(p),
                         "protected": protect_tokens(p),
                         "_docx_style": style})
    return segments


def extract_case_glossary(case):
    """案例自带术语表（最高优先级）。递归查找 glossary/术语表/terms 键：
    列表条目取 source|src|term|en 与 target|tgt|translation|zh 字段；
    纯字符串映射 dict 取 key/value。全部标记 case_provided + locked。"""
    entries = []

    def _as_entry(src, tgt):
        if isinstance(src, str) and isinstance(tgt, str) and src.strip() and tgt.strip():
            entries.append({
                "source": src.strip(), "target": tgt.strip(),
                "status": "locked", "origin": "case_provided",
                "evidence": {"quote": "", "id": "", "page": None},
            })

    def visit(node):
        if isinstance(node, dict):
            for k in ("glossary", "术语表", "terms", "term_table", "glossary_entries"):
                v = node.get(k)
                if isinstance(v, dict):
                    inner = v.get("entries") or v.get("items")
                    if isinstance(inner, list):
                        v = inner
                    elif all(isinstance(x, str) for x in v.values()):
                        for key, val in v.items():
                            _as_entry(key, val)
                        v = []
                if isinstance(v, list):
                    for item in v:
                        if isinstance(item, dict):
                            src = item.get("source") or item.get("src") or item.get("term") or item.get("en")
                            tgt = item.get("target") or item.get("tgt") or item.get("translation") or item.get("zh")
                            _as_entry(src, tgt)
            for v in node.values():
                visit(v)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(case or {})
    dedup = {}
    for e in entries:
        dedup.setdefault(e["source"].lower(), e)
    return list(dedup.values())


# ---------------------------------------------------------------------------
# Plain-text dump (for quote verification)
# ---------------------------------------------------------------------------

def write_extracted_text(segments: list, out_path: Path) -> str:
    pages = sorted({s["page"] for s in segments})
    lines = []
    for page in pages:
        lines.append(f"\n\n===== PAGE {page} =====\n")
        for s in segments:
            if s["page"] == page:
                lines.append(f"[{s['id']}] {s['text']}")
    text = "\n".join(lines)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    except Exception:
        pass
    return text


# ---------------------------------------------------------------------------
# Input discovery (PDF or embedded text)
# ---------------------------------------------------------------------------

def find_material(in_dir: Path):
    """Return (kind, path, text). kind in pdf|docx|text|embedded|none."""
    disc = C.discover_inputs(in_dir)
    if disc["pdfs"]:
        return "pdf", in_dir / disc["pdfs"][0], ""
    # task.md / *.task.md 是任务说明，不是科研材料；纯文本/HTML/DOCX 材料发现必须跳过，
    # 否则同一目录下 task.md 会按字母序抢在真实材料（vit.md 等）前面被误当作正文。
    task_md_rel = set(disc.get("task_md", []))
    # look for plain-text / markdown / docx / html material
    for rel in disc["files"]:
        if rel in task_md_rel:
            continue
        p = in_dir / rel
        low = p.name.lower()
        if low.endswith(".docx"):
            # DOCX：prepare() 里用 zipfile 读 word/document.xml 按 w:p 切段
            return "docx", p, ""
        if low.endswith((".txt", ".md", ".markdown")):
            return "text", p, C.read_text(p)
        if low.endswith(".html") or low.endswith(".htm"):
            html = C.read_text(p)
            text = re.sub(r"<[^>]+>", " ", html)
            return "text", p, text
    # case.json embedded body
    for rel in disc["case_json"]:
        case = C.read_json(in_dir / rel, {})
        body = _find_embedded_text(case)
        if body:
            return "embedded", in_dir / rel, body
    return "none", None, ""


def _find_embedded_text(node, depth=0):
    if depth > 6:
        return ""
    if isinstance(node, str):
        # 只有像正文的长字符串才当作内嵌材料；短标识（如 case_id）不算。
        return node if len(node.strip()) > 80 else ""
    if isinstance(node, dict):
        for key in ("text", "body", "content", "fulltext", "full_text", "abstract"):
            v = node.get(key)
            if isinstance(v, str) and len(v) > 80:
                return v
        for v in node.values():
            r = _find_embedded_text(v, depth + 1)
            if r:
                return r
    elif isinstance(node, list):
        for item in node:
            r = _find_embedded_text(item, depth + 1)
            if r:
                return r
    return ""


def _segments_from_text(text: str, page: int = 1) -> list:
    """Fallback for TXT/DOCX/HTML/embedded body: split by blank lines.

    与 PDF 路径保持一致地做语义分类（标题/图注/公式/参考文献/正文），
    避免把图注、参考文献条目误当作普通正文翻译。
    """
    paras = re.split(r"\n\s*\n", text)
    segments = []
    in_refs = False
    seq = 0
    for p in paras:
        p = p.strip()
        if not p:
            continue
        seq += 1
        seg_type = "text"
        # 字母间隔排版先折叠再匹配（仅判定用，不改写原文）。
        norm = C.collapse_letterspacing(p)
        if _CAPTION_RE.match(norm):
            seg_type = "caption"
        elif _is_heading_line(norm, p) and len(p) <= 80:
            seg_type = "heading"
            if _REF_HEADER_RE.match(norm):
                in_refs = True
            elif _WORD_HEADING_RE.match(norm):
                in_refs = False  # 其他章节标题结束参考文献区
        elif _REF_HEADER_RE.match(norm):
            seg_type = "heading"
            in_refs = True
        elif in_refs and _has_letterspacing(p) and norm and len(norm) >= 4 and norm.isupper():
            # 参考文献区后的字母间隔全大写行 = 新章节标题（附录等），结束 ref 区
            in_refs = False
        elif _REF_MARKER_RE.match(p):
            # 与 PDF 路径一致：仅当处于参考文献区或同时具备文献条目特征
            # （年份/venue/arXiv 等）才判 ref；正文段首 "[16] …" 不误判。
            seg_type = "ref" if (in_refs or _REF_ENTRY_HINT_RE.search(p)) else "text"
        elif in_refs and (_REF_ENTRY_HINT_RE.search(p) or _REF_AUTHOR_START_RE.match(p)):
            # 参考文献区内不带 [N] 编号的条目：按作者名单开头/文献条目特征判 ref。
            seg_type = "ref"
        elif p.count("=") >= 1 and len(p) < 160 and _FORMULA_HINT_RE.search(p) \
                and not _formula_prose(p):
            seg_type = "formula"
        # 不截断段落：长段落按句子切分会导致段号与原文不对应，直接保留全文，
        # 由下游翻译/核验按真实段落处理（避免 2000 字截断造成漏译）。
        body = p
        segments.append({"id": f"S{page:04d}-{seq:03d}", "page": page, "col": 0,
                         "type": seg_type, "text": body, "src_chars": len(body),
                         "protected": protect_tokens(body)})
    return segments


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def prepare(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    started = time.time()
    kind, path, text = find_material(in_dir)
    meta = {"kind": kind, "file": str(path) if path else "", "pages": 0, "text_layer": None}
    segments = []
    if kind == "pdf":
        meta["pages"] = page_count(path)
        meta["text_layer"] = text_layer_present(path)
        blocks = extract_blocks(path)
        blocks = assign_columns(blocks)
        blocks = classify_blocks(blocks)
        # bbox 回退路径检测到双栏沟槽（_two_col）时启用段落合并的 x 重叠护栏，
        # 防止被居中规则误归 col 0 的右栏短行并入左栏段落；单栏文档不受影响。
        x_guard = any(b.get("_two_col") for b in blocks)
        segments = build_segments(blocks, x_guard=x_guard)
    elif kind == "docx":
        docx_paras = extract_docx_paragraphs(path)
        if docx_paras:
            segments = _segments_from_docx(docx_paras, path)
        else:
            C.record_degradation(
                result,
                "docx 解析失败：word/document.xml 缺失或无法读取（仅支持纯文本段落，"
                "表格/文本框/图片对象不提取）",
                "prepare.docx",
            )
        meta["text_layer"] = True
    elif kind in ("text", "embedded"):
        segments = _segments_from_text(text)
        meta["text_layer"] = True
    else:
        C.record_error(result, "no readable material found (no PDF/TXT/DOCX/HTML or embedded body)", "prepare.material")
        result["status"] = "failed"
        result["summary"] = "No readable input material discovered."
        C.write_result(result)
        return {"segments": [], "glossary": [], "meta": meta,
                "segment_count": 0, "glossary_candidate_count": 0}

    # v1.4.0：段级 source_hash 账本 + 译前占位符遮蔽。
    # 每个源段计算 sha256（NFKC 归一+去空白）；text/heading/caption 段产出
    # masked_text（⟪Pn⟫ 占位符遮蔽后的可翻译文本）与 mask_map（回填映射），
    # 原文 text 保持不变（译后核验基线不变）。formula/ref 段不遮蔽（保留原文）。
    masked_count = 0
    for s in segments:
        s["source_hash"] = C.compute_source_hash(s["text"])
        masked, mapping = mask_text(s["text"], s.get("type", "text"))
        s["masked_text"] = masked
        s["mask_map"] = mapping
        if mapping:
            masked_count += 1

    corpus = "\n".join(s["text"] for s in segments)
    lang = detect_language(corpus)
    meta["src_lang"] = lang
    meta["direction"] = "zh2en" if lang == "zh" else ("en2zh" if lang == "en" else "unknown")
    glossary = extract_glossary_candidates(segments, corpus)

    # 案例自带术语表：最高优先级直接锁定合并（quote 自动从原文逐字回填）。
    case = {}
    for rel in C.discover_inputs(in_dir).get("case_json", []):
        case = C.read_json(in_dir / rel, {})
        if case:
            break
    case_glossary = extract_case_glossary(case)
    norm_corpus = C.normalize_quote(corpus)
    for g in case_glossary:
        if not g["evidence"]["quote"]:
            q = C.normalize_quote(g["source"])
            if q and q in norm_corpus:
                g["evidence"]["quote"] = g["source"]
        if g["evidence"]["quote"]:
            for s in segments:
                if g["source"].lower() in s["text"].lower():
                    g["evidence"]["id"] = s["id"]
                    g["evidence"]["page"] = s["page"]
                    break
    if case_glossary:
        merged = {g["source"].lower(): g for g in case_glossary}
        for c in glossary:
            merged.setdefault(c["source"].lower(), c)
        glossary = list(merged.values())
        result.setdefault("changes", []).append({
            "step": "prepare", "at": C._now(),
            "summary": f"合并案例自带术语表 {len(case_glossary)} 条（origin=case_provided，最高优先级，status=locked）。",
        })

    prepared = {
        "meta": meta,
        "segments": segments,
        "glossary": glossary,
        "segment_count": len(segments),
        "glossary_candidate_count": len(glossary),
        "masked_segment_count": masked_count,
        "prepared_at": C._now(),
    }
    wk_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(wk_dir / "segments.json", {"meta": meta, "segments": segments})
    C.write_json(wk_dir / "glossary.json", {"glossary": glossary})
    write_extracted_text(segments, out_dir / "extracted_text.md")

    result.setdefault("sources", []).append({
        "id": f"S{len(result['sources']) + 1}",
        "file": meta["file"], "kind": meta["kind"], "pages": meta["pages"],
        "readable": bool(segments), "text_layer": meta["text_layer"],
    })
    result["runtime"]["elapsed_seconds"] = round(time.time() - started, 1)
    if not segments:
        C.record_error(result, "material discovered but no segments built", "prepare.segment")
    if kind == "pdf" and meta["text_layer"] is False:
        C.record_degradation(result, f"{Path(meta['file']).name} has no text layer; OCR required", "prepare")
    return prepared


def cmd_selftest() -> dict:
    """端到端回归：正例走完整流程；负例（缺必填译文 / 空输入）仍产出合法 result.json。

    负例 missing_translation 验证：必填字段（某段译文）缺失时 status 从 ok 降级为
    partial，且 missing_information 列出缺口。在系统临时目录内运行，不触碰
    /input、/app/work、/app/output。
    """
    import tempfile
    import os as _os

    base = Path(tempfile.mkdtemp(prefix="r03_selftest_"))
    env_backup = {k: _os.environ.get(k) for k in (C._ENV_INPUT, C._ENV_WORK, C._ENV_OUTPUT)}
    results = {}
    try:
        # --- 正例：3 段正文，走 prepare -> verify -> finalize ---
        in_dir = base / "in_pos"; wk = base / "work_pos"; out = base / "out_pos"
        in_dir.mkdir(parents=True)
        (in_dir / "case.json").write_text(
            json.dumps({"case_id": "selftest-pos", "output_contract": {"translation_path": "translation.md"}}),
            encoding="utf-8")
        (in_dir / "paper.txt").write_text(
            "1 Introduction\n\nReading order detection is important for NLP. "
            "The method achieves 0.97 accuracy in 3 datasets.\n\n"
            "Methods\n\nWe use 5 mM NaCl and measure at 25 C. See [12] and equation (3).\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir)
        _os.environ[C._ENV_WORK] = str(wk)
        _os.environ[C._ENV_OUTPUT] = str(out)
        main(["run"])
        # 写模拟译文，覆盖 verify 的机械检查路径（非正式案例结果）。
        seg = C.read_json(wk / "segments.json", {}).get("segments", [])
        tr = [{"id": s["id"], "zh": "译文：{}".format(s["text"]),
               "status": "done", "note": "", "basis": "自检直译，数字与引用标记保留"}
              for s in seg]
        C.write_json(wk / "translations.json", {"translations": tr})
        import verify as V
        V.main([])
        import finalize as F
        F.main([])
        pos = C.read_json(out / "result.json", {})
        results["positive"] = {
            "status": pos.get("status"),
            "fields": len([k for k in C._RESULT_FIELDS if k in pos]),
            "artifacts_exist": all((out / a["path"].split("/", 1)[-1]).exists() for a in pos.get("artifacts", [])),
        }

        # --- 负例：必填字段缺失（漏译最后一段）→ status 应降级为 partial ---
        in_dir1 = base / "in_miss"; wk1 = base / "work_miss"; out1 = base / "out_miss"
        in_dir1.mkdir(parents=True)
        (in_dir1 / "case.json").write_text(
            json.dumps({"case_id": "selftest-miss", "output_contract": {"translation_path": "translation.md"}}),
            encoding="utf-8")
        (in_dir1 / "paper.txt").write_text(
            "1 Introduction\n\nReading order detection is important for NLP. "
            "The method achieves 0.97 accuracy in 3 datasets.\n\n"
            "Methods\n\nWe use 5 mM NaCl and measure at 25 C. See [12] and equation (3).\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir1)
        _os.environ[C._ENV_WORK] = str(wk1)
        _os.environ[C._ENV_OUTPUT] = str(out1)
        main(["run"])
        seg1 = C.read_json(wk1 / "segments.json", {}).get("segments", [])
        tr1 = [{"id": s["id"], "zh": "译文：{}".format(s["text"]),
                "status": "done", "note": "", "basis": "自检直译，数字与引用标记保留"}
               for s in seg1[:-1]]  # 故意漏掉最后一段
        C.write_json(wk1 / "translations.json", {"translations": tr1})
        import verify as V2
        V2.main([])
        import finalize as F2
        F2.main([])
        miss = C.read_json(out1 / "result.json", {})
        miss_info = miss.get("missing_information", [])
        results["negative_missing_translation"] = {
            "status": miss.get("status"),
            "missing_information": len(miss_info),
            "missing_fields": [m.get("field") for m in miss_info
                               if m.get("severity") == "required"],
        }

        # --- 负例：组间数值调换（S4b）+ 否定极性丢失（S9）应被机械核验拦下 ---
        in_dir3 = base / "in_swap"; wk3 = base / "work_swap"; out3 = base / "out_swap"
        in_dir3.mkdir(parents=True)
        (in_dir3 / "case.json").write_text(
            json.dumps({"case_id": "selftest-swap", "output_contract": {"translation_path": "translation.md"}}),
            encoding="utf-8")
        (in_dir3 / "paper.txt").write_text(
            "1 Introduction\n\nGroup A achieves 12.4% accuracy while Group B achieves 8.1% accuracy.\n\n"
            "Methods\n\nWe did not observe a significant improvement. See https://example.org/paper for details.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir3)
        _os.environ[C._ENV_WORK] = str(wk3)
        _os.environ[C._ENV_OUTPUT] = str(out3)
        main(["run"])
        seg3 = C.read_json(wk3 / "segments.json", {}).get("segments", [])
        # 有缺陷的模拟译文：数值对调 + 否定丢失 + URL 丢失（均为人为缺陷，非正式案例结果）
        tr3 = []
        for s in seg3:
            if s["text"].startswith("Group A"):
                tr3.append({"id": s["id"],
                            "zh": "Group A achieves 8.1% accuracy while Group B achieves 12.4% accuracy.",
                            "status": "done", "note": "", "basis": "自检缺陷译文"})
            elif s["text"].startswith("We did not"):
                tr3.append({"id": s["id"], "zh": "We observed a significant improvement.",
                            "status": "done", "note": "", "basis": "自检缺陷译文"})
            else:
                tr3.append({"id": s["id"], "zh": "译文：{}".format(s["text"]),
                            "status": "done", "note": "", "basis": "自检直译"})
        C.write_json(wk3 / "translations.json", {"translations": tr3})
        import verify as V3
        V3.main([])
        ver3 = C.read_json(wk3 / "verification.json", {})
        swap_flags = [f for c in ver3.get("checks", []) for f in c.get("failures", [])
                      if f.startswith("number_label_swap")]
        url_flags = [f for c in ver3.get("checks", []) for f in c.get("failures", [])
                     if f.startswith("protected_token_missing")]
        neg_flags = [w for c in ver3.get("checks", []) for w in c.get("warnings", [])
                     if w == "negation_unverified"]
        results["negative_swap_negation"] = {
            "swap_flags": len(swap_flags),
            "protected_flags": len(url_flags),
            "negation_warnings": len(neg_flags),
        }

        # --- 负例：S4 整词数字匹配（水印 "2106" 不得掩盖 10,000→9,000 的改数） ---
        in_dir4 = base / "in_num"; wk4 = base / "work_num"; out4 = base / "out_num"
        in_dir4.mkdir(parents=True)
        (in_dir4 / "case.json").write_text(
            json.dumps({"case_id": "selftest-num", "output_contract": {"translation_path": "translation.md"}}),
            encoding="utf-8")
        (in_dir4 / "paper.txt").write_text(
            "1 Introduction\n\n"
            "Watermark arXiv 2106. The model has 10,000 parameters, 175B tokens, "
            "and achieves 28.5 accuracy.\n\n"
            "Methods\n\nSee https://example.org/2106 for the watermark.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir4)
        _os.environ[C._ENV_WORK] = str(wk4)
        _os.environ[C._ENV_OUTPUT] = str(out4)
        main(["run"])
        seg4 = C.read_json(wk4 / "segments.json", {}).get("segments", [])
        tr4 = []
        for s in seg4:
            if s["text"].startswith("Watermark"):
                # 有缺陷的模拟译文：10,000→9,000、175B→176B、28.5→28.4（人为缺陷，非正式案例结果）
                tr4.append({"id": s["id"],
                            "zh": "Watermark arXiv 2106. The model has 9,000 parameters, "
                                  "176B tokens, and achieves 28.4 accuracy.",
                            "status": "done", "note": "", "basis": "自检缺陷译文"})
            else:
                tr4.append({"id": s["id"], "zh": "译文：{}".format(s["text"]),
                            "status": "done", "note": "", "basis": "自检直译"})
        C.write_json(wk4 / "translations.json", {"translations": tr4})
        import verify as V4
        V4.main([])
        ver4 = C.read_json(wk4 / "verification.json", {})
        num_flags = [f for c in ver4.get("checks", []) for f in c.get("failures", [])
                     if f.startswith("numbers_missing")]
        # 正例对照：数字全部保留（含水印 2106）时 S4 不得误报
        tr4b = [{"id": s["id"], "zh": "译文：{}".format(s["text"]),
                 "status": "done", "note": "", "basis": "自检直译"}
                for s in seg4]
        C.write_json(wk4 / "translations.json", {"translations": tr4b})
        V4.main([])
        ver4b = C.read_json(wk4 / "verification.json", {})
        num_flags_b = [f for c in ver4b.get("checks", []) for f in c.get("failures", [])
                       if f.startswith("numbers_missing")]
        results["negative_number_watermark"] = {
            "missing_flags": num_flags,
            "positive_control_missing_flags": len(num_flags_b),
            "caught_10000_to_9000": bool(num_flags and "10,000" in num_flags[0]),
            "caught_175B_to_176B": bool(num_flags and any("175" in f for f in num_flags)),
            "caught_28_5_to_28_4": bool(num_flags and any("28.5" in f for f in num_flags)),
            "positive_control_clean": len(num_flags_b) == 0,
        }

        # --- 量级缩放收紧（v1.3.4）：单位后缀数字不得经 ×10^k 匹配裸数字 ---
        # 负例：110M→120M，译文含 "SQuAD 1.1" 的版本号 1.1，旧版 110×10^-2=1.1
        # 误判为「量级改写保留」而漏报；正例：5 mg↔0.005 g（S5b 单位等价）、
        # 175 billion↔1750 亿、110M↔0.11B（同类显式量级）不得误报。
        src_mag = ("The model has 110M parameters and we evaluate on SQuAD 1.1. "
                   "We dissolve 5 mg of salt. The corpus has 175 billion tokens.")
        zh_mag_bad = "The model has 120M parameters and we evaluate on SQuAD 1.1."
        chk_mag_bad = V4.check_segment(src_mag, zh_mag_bad, "text", has_basis=True)
        zh_mag_ok = ("该模型有 0.11B 参数并在 SQuAD 1.1 上评估。将 0.005 g 盐溶于水。"
                     "该语料库有 1750 亿词元。")
        chk_mag_ok = V4.check_segment(src_mag, zh_mag_ok, "text", has_basis=True)
        mag_flags = [f for f in chk_mag_bad["failures"] if f.startswith("numbers_missing")]
        results["negative_magnitude_escape"] = {
            "caught_110M_to_120M": bool(mag_flags and any("110" in f for f in mag_flags)),
            "legal_5mg_to_0005g": not any(f.startswith("numbers_missing")
                                          for f in chk_mag_ok["failures"]),
            "legal_175billion_to_1750yi": not any(f.startswith("numbers_missing")
                                                  for f in chk_mag_ok["failures"]),
            "legal_110M_to_011B": not any(f.startswith("numbers_missing")
                                          for f in chk_mag_ok["failures"]),
            "unit_equiv_warning_present": any(w.startswith("unit_converted_equivalent=5 mg")
                                              for w in chk_mag_ok["warnings"]),
        }

        # --- 同后缀量级缩放收紧（v1.3.5）：×10^k 只允许跨不同量级后缀
        # （36M↔0.036B，真实值不变）或量级词（175 billion↔1750 亿）；
        # 同后缀改数（36M→360M）与裸数字缩放（36→360）必须捕获。
        src_ss = "The model has 36M parameters and the corpus has 175 billion tokens."
        zh_ss_bad = "该模型有 360M 参数，语料库有 1750 亿词元。"
        chk_ss_bad = V4.check_segment(src_ss, zh_ss_bad, "text", has_basis=True)
        ss_flags = [f for f in chk_ss_bad["failures"] if f.startswith("numbers_missing")]
        zh_ss_ok = "该模型有 0.036B 参数，语料库有 1750 亿词元。"
        chk_ss_ok = V4.check_segment(src_ss, zh_ss_ok, "text", has_basis=True)
        chk_plain = V4.check_segment("The model has 36 layers.", "该模型有 360 层。",
                                     "text", has_basis=True)
        plain_flags = [f for f in chk_plain["failures"] if f.startswith("numbers_missing")]
        results["magnitude_same_suffix"] = {
            "caught_36M_to_360M": bool(ss_flags and any("36" in f for f in ss_flags)),
            "legal_36M_to_0036B": not any(f.startswith("numbers_missing")
                                          for f in chk_ss_ok["failures"]),
            "legal_175billion_to_1750yi": not any(f.startswith("numbers_missing")
                                                  for f in chk_ss_ok["failures"]),
            "caught_plain_36_to_360": bool(plain_flags),
        }

        # --- v1.3.6 回归：finalize 关键 token 校验与 verify 共用同一量级缩放等价
        # 逻辑（_common.missing_number_tokens）——合法改写 "4.5 million"→"450 万"
        # 必须 verify S4 通过、finalize 不得判缺失（evidence verified=True、无
        # required 缺口）；丢量级词的 "4.5 million"→"450" 必须捕获。 ---
        fm_src = "The dataset contains 4.5 million parallel sentence pairs."
        fm_zh_ok = "该数据集包含 450 万对平行句对。"
        fm_missing_ok = F._key_tokens_missing(fm_src, fm_zh_ok)
        fm_missing_bad = F._key_tokens_missing(fm_src, "该数据集包含 450 对平行句对。")
        shared_missing = C.missing_number_tokens(fm_src, fm_zh_ok)
        fm_chk = V4.check_segment(fm_src, fm_zh_ok, "text", has_basis=True)
        in_dir5 = base / "in_mag"; wk5 = base / "work_mag"; out5 = base / "out_mag"
        in_dir5.mkdir(parents=True)
        (in_dir5 / "case.json").write_text(
            json.dumps({"case_id": "selftest-mag", "output_contract": {"translation_path": "translation.md"}}),
            encoding="utf-8")
        (in_dir5 / "paper.txt").write_text(
            "1 Introduction\n\nThe dataset contains 4.5 million parallel sentence pairs.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir5)
        _os.environ[C._ENV_WORK] = str(wk5)
        _os.environ[C._ENV_OUTPUT] = str(out5)
        main(["run"])
        seg5 = C.read_json(wk5 / "segments.json", {}).get("segments", [])
        tr5 = []
        for s in seg5:
            if "4.5 million" in s["text"]:
                tr5.append({"id": s["id"], "zh": fm_zh_ok, "status": "done",
                            "note": "", "basis": "4.5 million = 450 万（量级词改写，数值守恒）"})
            else:
                tr5.append({"id": s["id"], "zh": "译文：{}".format(s["text"]),
                            "status": "done", "note": "", "basis": "自检直译"})
        C.write_json(wk5 / "translations.json", {"translations": tr5})
        V4.main([])
        F.main([])
        mag_res = C.read_json(out5 / "result.json", {})
        mag_ev_ok = all(e.get("verified") for e in mag_res.get("evidence", []))
        mag_gaps = [m for m in mag_res.get("missing_information", [])
                    if m.get("field") in ("evidence[].verified", "verification.fail_count")]
        results["finalize_magnitude_rewrite"] = {
            "legal_rewrite_key_tokens_missing": fm_missing_ok,
            "dropped_magnitude_flagged": "4.5" in fm_missing_bad,
            "shared_helper_missing": shared_missing,
            "verify_s4_pass": not any(f.startswith("numbers_missing")
                                      for f in fm_chk["failures"]),
            "evidence_verified_all": mag_ev_ok,
            "no_required_gap": len(mag_gaps) == 0,
            "status": mag_res.get("status"),
            "ok": (fm_missing_ok == [] and shared_missing == []
                   and "4.5" in fm_missing_bad and mag_ev_ok
                   and len(mag_gaps) == 0 and mag_res.get("status") == "ok"),
        }

        # --- 单元级：编号行标题验收收紧（v1.3.6）——行内数学下标/表格行/脚注
        # URL 行不再误判 heading；合法章节编号行保持 heading。 ---
        segs_hd = _segments_from_text(
            "1 n\n\n"
            "1024 128 128 4.66 26.0 168\n\n"
            "1 http://arxiv.org/abs/1706.03762\n\n"
            "2014) methods. Pre-trained word embeddings\n\n"
            "4 We note that in the literature the bidirectional Trans-\n\n"
            "5 Training\n\n"
            "3.2.1 Scaled Dot-Product Attention\n\n"
            "4.2 SQuAD v1.1\n\n"
            "3.2.3 Applications of Attention in our Model\n\n"
            "5.1 B\n\n"
            "3.1 模型架构\n")
        hd_types = [s["type"] for s in segs_hd]
        results["heading_noise_tightened"] = {
            "types": hd_types,
            "ok": hd_types == ["text", "text", "text", "text", "text",
                               "heading", "heading", "heading", "heading",
                               "heading", "heading"],
        }

        # --- 单元级：含数学符号（∑/∈/→）的完整句散文按正文分类（v1.3.5），
        # 只有无成句散文的纯公式块才是 formula（不跳过 S7/S8/S9 核验）。 ---
        segs_mix = _segments_from_text(
            "1 Introduction\n\n"
            "The sum ∑ i x i = y i maps each token x i ∈ R d to z i → Wx i .\n\n"
            "y = Wx → z (2)\n")
        mix_types = [s["type"] for s in segs_mix]
        results["formula_prose_classification"] = {
            "types": mix_types,
            "ok": mix_types == ["heading", "text", "formula"],
        }

        # --- 单元级：标题块混入页边水印残片（2023/[cs.CL]）时作者提取不受干扰；
        # 完全无法提取作者时必写诚实说明（v1.3.5，不再静默置空）。 ---
        segs_wm = [{"id": "S0001-001", "page": 1, "col": 0, "type": "text",
                    "text": ("Attention Is All You Need 2023 Ashish Vaswani ∗ Noam Shazeer ∗ "
                             "Niki Parmar ∗ Jakob Uszkoreit ∗ Google Brain Google Brain "
                             "avaswani@google.com noam@google.com [cs.CL] Illia Polosukhin ∗ "
                             "illia.polosukhin@gmail.com")}]
        wmeta = F._title_meta(segs_wm)
        results["title_watermark_authors"] = {
            "title": wmeta["title"],
            "authors": wmeta["authors"],
            "note": wmeta.get("note", ""),
            "title_ok": wmeta["title"] == "Attention Is All You Need",
            "authors_ok": ("Ashish Vaswani" in wmeta["authors"]
                           and "Noam Shazeer" in wmeta["authors"]
                           and "Illia Polosukhin" in wmeta["authors"]),
        }
        segs_noauth = [{"id": "S0001-001", "page": 1, "col": 0, "type": "text",
                        "text": "Some Paper Title Without Authors"}]
        nmeta = F._title_meta(segs_noauth)
        results["title_noauthors_note"] = {
            "authors_empty": nmeta["authors"] == "",
            "note_present": bool(nmeta.get("note")),
        }

        # --- 单元级：8 作者完整提取（attention 标题块布局，含中间名缩写与 Łukasz） ---
        segs_a8 = [{"id": "S0001-001", "page": 1, "col": 0, "type": "text",
                    "text": ("Attention Is All You Need Ashish Vaswani ∗ Noam Shazeer ∗ "
                             "Niki Parmar ∗ Jakob Uszkoreit ∗ Google Brain Google Brain "
                             "Google Research Google Research avaswani@google.com noam@google.com "
                             "nikip@google.com usz@google.com ∗ ∗ † ∗ Llion Jones Aidan N. Gomez "
                             "Łukasz Kaiser Google Research University of Toronto Google Brain "
                             "llion@google.com aidan@cs.toronto.edu lukaszkaiser@google.com "
                             "Illia Polosukhin ∗ ‡ illia.polosukhin@gmail.com")}]
        a8 = F._title_meta(segs_a8)
        a8_clusters = [c.strip() for c in a8["authors"].split(",") if c.strip()]
        results["title_eight_authors"] = {
            "authors": a8["authors"],
            "cluster_count": len(a8_clusters),
            "ok": len(a8_clusters) == 8 and "Ashish Vaswani" in a8_clusters
                  and "Aidan N. Gomez" in a8_clusters
                  and "Łukasz Kaiser" in a8_clusters
                  and "Illia Polosukhin" in a8_clusters,
        }

        # --- 单元级：v1.3.7 回归——attention.pdf v7 真实合并标题块
        # （标题 + arXiv:1706.03762v7 + [cs.CL] + 日期 + 粘连标记作者 + 机构/邮箱
        # 全部合并在一段）：title 必须取 "Attention Is All You Need"（arXiv 前缀等
        # 为可裁剪尾巴，不得拒收后回退到 "Conference on Neural …" 行），authors
        # 必须完整取出 8 位（标记与名字粘连 "Vaswani∗" 也能切簇）。 ---
        segs_arxiv = [{"id": "S0001-002", "page": 1, "col": 0, "type": "text",
                       "text": (
                           "Attention Is All You Need arXiv:1706.03762v7  [cs.CL]  2 Aug 2023 "
                           "Ashish Vaswani∗ Noam Shazeer∗ Niki Parmar∗\n"
                           "Google Research\nnikip@google.com Jakob Uszkoreit∗\n"
                           "Google Research\nusz@google.com Google Brain\n"
                           "avaswani@google.com Google Brain\nnoam@google.com Llion Jones∗\n"
                           "Google Research\nllion@google.com Aidan N. Gomez∗†\n"
                           "University of Toronto\naidan@cs.toronto.edu Łukasz Kaiser∗ Google Brain\n"
                           "lukaszkaiser@google.com Illia Polosukhin∗‡\n"
                           "illia.polosukhin@gmail.com")}]
        arxiv = F._title_meta(segs_arxiv)
        arxiv_clusters = [c.strip() for c in arxiv["authors"].split(",") if c.strip()]
        results["title_arxiv_merged_real"] = {
            "title": arxiv["title"],
            "authors": arxiv["authors"],
            "cluster_count": len(arxiv_clusters),
            "title_ok": arxiv["title"] == "Attention Is All You Need",
            "authors_ok": (len(arxiv_clusters) == 8
                           and "Ashish Vaswani" in arxiv_clusters
                           and "Aidan N. Gomez" in arxiv_clusters
                           and "Łukasz Kaiser" in arxiv_clusters
                           and "Illia Polosukhin" in arxiv_clusters
                           and "@" not in arxiv["authors"]),
        }

        # --- v1.3.7 回归：标题/作者提取失败或明显错误必须显式记 degradation +
        # note（result 级），不得静默无痕。全小写正文 → title 无标题样式词。 ---
        in_dir6 = base / "in_nodeg"; wk6 = base / "work_nodeg"; out6 = base / "out_nodeg"
        in_dir6.mkdir(parents=True)
        (in_dir6 / "case.json").write_text(
            json.dumps({"case_id": "selftest-nodeg"}), encoding="utf-8")
        (in_dir6 / "paper.txt").write_text(
            "just some lowercase body text without any title case words in it\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir6)
        _os.environ[C._ENV_WORK] = str(wk6)
        _os.environ[C._ENV_OUTPUT] = str(out6)
        main(["run"])
        F.main([])
        nodeg = C.read_json(out6 / "result.json", {})
        nodeg_doc = nodeg.get("primary_result", {}).get("document", {}) or {}
        nodeg_degs = [d for d in nodeg.get("degradations", [])
                      if d.get("where") == "finalize.title_meta"]
        results["title_degradation_on_failure"] = {
            "degradations": nodeg_degs,
            "notes": nodeg_doc.get("notes", ""),
            "authors": nodeg_doc.get("authors", ""),
            "ok": (bool(nodeg_degs)
                   and "标题" in (nodeg_doc.get("notes", "") or "")
                   and "作者" in (nodeg_doc.get("notes", "") or "")
                   and nodeg_doc.get("authors", "x") == ""),
        }

        # --- 单元级：字母间隔 References 标题开启参考文献区，区后条目判 ref ---
        segs_ref = _segments_from_text(
            "R EFERENCES\n\n[1] Armen Aghajanyan. Intrinsic Dimensionality. arXiv:2012.13255, 2020.\n\n"
            "A B S T R A C T\n\nSome body text.\n")
        ref_types = [s["type"] for s in segs_ref]
        results["references_letterspacing"] = {
            "types": ref_types,
            "ok": ref_types[:3] == ["heading", "ref", "heading"],
        }

        # --- 单元级：合并标题块（字母间隔标题 + 作者 + 邮箱）title 取标题部分 ---
        segs_t = [{"id": "S0001-001", "page": 1, "col": 0, "type": "text", "text":
                   "L O RA: L OW -R ANK A DAPTATION OF L ARGE L AN - GUAGE M ODELS "
                   "Edward Hu ∗ Yelong Shen ∗ Phillip Wallis {edwardhu, yeshe}@microsoft.com"}]
        tmeta = F._title_meta(segs_t)
        title_ok = tmeta["title"] == "LORA LOW-RANK ADAPTATION OF LARGE LAN-GUAGE MODELS"
        authors_ok = ("Edward Hu" in tmeta["authors"] and "@" not in tmeta["authors"]
                      and "{" not in tmeta["authors"])
        results["title_letterspacing"] = {
            "title": tmeta["title"],
            "authors": tmeta["authors"],
            "note": tmeta.get("note", ""),
            "title_ok": title_ok,
            "authors_ok": authors_ok,
        }

        # --- 负例：空输入（只有 case.json，无材料）仍产出 17 字段 result.json ---
        in_dir2 = base / "in_neg"; wk2 = base / "work_neg"; out2 = base / "out_neg"
        in_dir2.mkdir(parents=True)
        (in_dir2 / "case.json").write_text(json.dumps({"case_id": "selftest-neg"}), encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir2)
        _os.environ[C._ENV_WORK] = str(wk2)
        _os.environ[C._ENV_OUTPUT] = str(out2)
        main(["run"])
        F.main([])
        neg = C.read_json(out2 / "result.json", {})
        results["negative_empty_input"] = {
            "status": neg.get("status"),
            "fields": len([k for k in C._RESULT_FIELDS if k in neg]),
            "errors": len(neg.get("errors", [])),
            "title_degradation_recorded": any(
                d.get("where") == "finalize.title_meta" for d in neg.get("degradations", [])),
        }

        # --- v1.3.8 回归：纯文本材料发现跳过 task.md（任务说明不是科研材料） ---
        # 同一目录同时放 task.md 与 paper.txt 时，find_material 必须取 paper.txt
        # 而非按字母序抢先的 task.md（此前 ViT 全文测试曾把 task.md 当正文）。
        in_dir7 = base / "in_matpick"; wk7 = base / "work_matpick"; out7 = base / "out_matpick"
        in_dir7.mkdir(parents=True)
        (in_dir7 / "case.json").write_text(json.dumps({"case_id": "selftest-matpick"}), encoding="utf-8")
        (in_dir7 / "task.md").write_text("# Task\n\n这是一段任务说明，不是正文。\n", encoding="utf-8")
        (in_dir7 / "paper.txt").write_text(
            "Paper Title\n\nThis is the real material with 42 datasets.\n", encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir7)
        _os.environ[C._ENV_WORK] = str(wk7)
        _os.environ[C._ENV_OUTPUT] = str(out7)
        main(["run"])
        seg7 = C.read_json(wk7 / "segments.json", {})
        results["material_skips_task_md"] = {
            "file": seg7.get("meta", {}).get("file", ""),
            "ok": (seg7.get("meta", {}).get("file", "").endswith("paper.txt")
                   and any("real material" in s.get("text", "") for s in seg7.get("segments", []))),
        }

        # --- v1.3.8 回归：标题内嵌数字不得被误解析为作者簇 ---
        segs_vit = [{"id": "S0001-001", "page": 1, "col": 0, "type": "text",
                     "text": "An Image is Worth 16x16 Words: Transformers for Image Recognition at Scale"}]
        vit_meta = F._title_meta(segs_vit)
        results["title_embedded_number"] = {
            "title": vit_meta["title"],
            "authors": vit_meta["authors"],
            "ok": (vit_meta["authors"] == ""
                   and "@" not in vit_meta["authors"]
                   and "Scale" not in vit_meta["authors"]),
        }

        # --- v1.3.8 回归：S7 术语一致率不把「未译段」计为术语不一致 ---
        gloss_segs = [
            {"id": "S0001-001", "page": 1, "type": "text", "text": "Vision Transformer performs well."},
            {"id": "S0001-002", "page": 1, "type": "text", "text": "Vision Transformer needs data."},
        ]
        gloss = [{"source": "Vision Transformer", "target": "视觉Transformer",
                  "status": "locked", "evidence": {"quote": "Vision Transformer"}}]
        gloss_tid = {"S0001-001": {"id": "S0001-001", "zh": "视觉Transformer 表现良好。",
                                   "status": "done", "basis": "按术语表"}}
        gloss_r = V.check_glossary_consistency(gloss_segs, gloss_tid, gloss)
        results["glossary_skip_untranslated"] = {
            "ratio": gloss_r.get("ratio"),
            "src_hits": gloss_r.get("checked_terms", [{}])[0].get("src_hits"),
            "ok": (gloss_r.get("ratio") == 1.0
                   and gloss_r.get("checked_terms", [{}])[0].get("src_hits") == 1),
        }

        # --- v1.3.10 回归：S7 短缩写整词匹配（ODE 不命中 models/decoders 的内部子串） ---
        ode_segs = [
            {"id": "S0001-001", "page": 1, "type": "text",
             "text": "These models use an ODE solver for training."},
            {"id": "S0001-002", "page": 1, "type": "text",
             "text": "Recurrent decoders build complex transformations."},
        ]
        ode_gloss = [{"source": "ODE", "target": "常微分方程（ODE）", "status": "locked",
                      "evidence": {"quote": "ODE"}}]
        ode_tid = {
            "S0001-001": {"id": "S0001-001", "zh": "这些模型使用常微分方程（ODE）求解器进行训练。",
                          "status": "done", "basis": "按术语表"},
            "S0001-002": {"id": "S0001-002", "zh": "循环解码器构建复杂的变换。",
                          "status": "done", "basis": "按术语表"},
        }
        ode_r = V.check_glossary_consistency(ode_segs, ode_tid, ode_gloss)
        results["glossary_acronym_whole_word"] = {
            "ratio": ode_r.get("ratio"),
            "src_hits": ode_r.get("checked_terms", [{}])[0].get("src_hits"),
            "ok": (ode_r.get("ratio") == 1.0
                   and ode_r.get("checked_terms", [{}])[0].get("src_hits") == 1),
        }

        # --- v1.3.10 回归：花括号多用户邮箱令牌（{a,b,c}@domain）必须被保护/核验 ---
        braced_email = "{rtqichen, rubanova, jessebett, duvenaud}@cs.toronto.edu"
        email_prep = protect_tokens(braced_email)
        email_verify = V._protected_tokens(braced_email)
        results["email_braced_protected"] = {
            "prepare_tokens": email_prep,
            "verify_tokens": email_verify,
            "ok": (braced_email in email_prep and braced_email in email_verify),
        }

        # --- v1.3.11 回归：S6 引用/公式编号全角-半角括号等价（en2zh 常见
        # 「（2017）」「［16,17］」全角写法不得误报缺失）；finalize 的引用核验
        # 同步去空白/全角归一化（"[16, 17]" 与 "[16,17]"、"［16,17］" 等价）。 ---
        fw_ok_verify = V.check_segment("Li et al. (2017) see [16,17].",
                                       "Li et al.（2017）见［16,17］。",
                                       "text", has_basis=True)
        fw_bad_verify = V.check_segment("Li et al. (2017).", "Li et al. 2017。",
                                        "text", has_basis=True)
        fw_ok_finalize = F._key_tokens_missing("Li et al. (2017) see [16, 17].",
                                               "Li et al.（2017）见［16,17］。")
        fw_bad_finalize = F._key_tokens_missing("see [16,17].", "见。")
        fw_verify_ok = not any(f.startswith(("citations_missing", "formula_numbers_missing"))
                               for f in fw_ok_verify["failures"])
        fw_bad_caught = any(f.startswith("formula_numbers_missing")
                            for f in fw_bad_verify["failures"])
        results["citation_formula_fullwidth_marker"] = {
            "verify_fullwidth_pass": fw_verify_ok,
            "verify_dropped_caught": fw_bad_caught,
            "finalize_ws_fullwidth_ok": fw_ok_finalize == [],
            "finalize_dropped_caught": "[16,17]" in " ".join(fw_bad_finalize),
            "ok": (fw_verify_ok and fw_bad_caught and fw_ok_finalize == []),
        }

        # --- v1.3.9 回归：S4 数字按多重集守恒（重复数字丢失不得因 set 成员判断漏报） ---
        dup_missing = C.missing_number_tokens(
            "Peters et al., 2017 and McCann et al., 2017",
            "Peters 等, 2017 与 McCann 等")
        dup_kept = C.missing_number_tokens(
            "Peters et al., 2017 and McCann et al., 2017",
            "Peters 等, 2017 与 McCann 等, 2017")
        comma_kept = C.missing_number_tokens("10,000 parameters", "10000 parameters")
        results["numbers_multiset_duplicate"] = {
            "caught_duplicate_drop": dup_missing,
            "kept_when_both_present": dup_kept,
            "comma_10000_kept": comma_kept,
            "ok": (dup_missing == ["2017"] and dup_kept == [] and comma_kept == []),
        }

        # --- v1.3.9 回归：sentence-case 标题（仅首词大写）不被后文 Title-Case 机构行顶掉 ---
        elmo_segs = [
            {"id": "S0001-001", "page": 1, "col": 0, "type": "text",
             "text": "Deep contextualized word representations"},
            {"id": "S0001-002", "page": 1, "col": 0, "type": "text",
             "text": "Matthew E. Peters †, Mark Neumann †"},
            {"id": "S0001-007", "page": 1, "col": 0, "type": "text",
             "text": "Allen Institute for Artificial Intelligence"},
        ]
        elmo_meta = F._title_meta(elmo_segs)
        results["title_sentence_case"] = {
            "title": elmo_meta["title"],
            "ok": elmo_meta["title"] == "Deep contextualized word representations",
        }

        # --- v1.4.0：译前占位符遮蔽单元测试（数字/单位/引用/专名遮蔽 + 还原守恒） ---
        mask_src = ("We train GPT-3 (Brown et al., 2020) with 400 million image-text pairs. "
                    "ImageNet accuracy reaches 88.4% [12, 3-5]. The ResNet-50 model achieves "
                    "0.97 accuracy. See https://example.org/x and equation (3). "
                    "From Learning to ImageNet.")
        masked, mmap = mask_text(mask_src, "text")
        restored, missing, unknown = C.unmask_translation(masked, mmap)
        mask_originals = [m["original"] for m in mmap]
        mask_kinds = [m["kind"] for m in mmap]
        results["mask_unit_roundtrip"] = {
            "masked": masked,
            "restored_equal": restored == mask_src,
            "missing": missing,
            "unknown": unknown,
            "masks_400_million": any("400 million" in o for o in mask_originals),
            "masks_88_4pct": any("88.4%" in o for o in mask_originals),
            "masks_bracket_cite": any(o.startswith("[12") for o in mask_originals),
            "masks_formula_num": any(o == "(3)" for o in mask_originals),
            "masks_author_year": any("Brown et al., 2020" in o for o in mask_originals),
            "masks_url": any(o.startswith("https://") for o in mask_originals),
            "masks_proper_gpt3": any(o == "GPT-3" for o in mask_originals),
            "masks_proper_imagenet": any(o == "ImageNet" for o in mask_originals),
            "no_placeholder_leak": "⟪P" not in mask_src,
            "ok": (restored == mask_src and not missing and not unknown
                   and any("400 million" in o for o in mask_originals)
                   and any("88.4%" in o for o in mask_originals)
                   and any(o.startswith("[12") for o in mask_originals)
                   and any(o == "(3)" for o in mask_originals)
                   and any("Brown et al., 2020" in o for o in mask_originals)
                   and any(o.startswith("https://") for o in mask_originals)
                   and any(o == "GPT-3" for o in mask_originals)
                   and any(o == "ImageNet" for o in mask_originals)),
        }

        # --- v1.4.0：遮蔽路径全链路（prepare→translate(masked)→verify→finalize）---
        # 正例：译文 = 占位符全部原样保留 → 回填后与原文一致、status=ok；
        # 负例：吞掉一个占位符 → verify failure + finalize required 缺口 + partial。
        in_dir8 = base / "in_mask"; wk8 = base / "work_mask"; out8 = base / "out_mask"
        in_dir8.mkdir(parents=True)
        (in_dir8 / "case.json").write_text(
            json.dumps({"case_id": "selftest-mask", "output_contract": {"translation_path": "translation.md"}}),
            encoding="utf-8")
        (in_dir8 / "paper.txt").write_text(
            "1 Introduction\n\nThe model achieves 0.97 accuracy on ImageNet with 400 million pairs.\n\n"
            "Methods\n\nWe use 5 mM NaCl and see equation (3). See [12] and https://example.org/x.\n",
            encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir8)
        _os.environ[C._ENV_WORK] = str(wk8)
        _os.environ[C._ENV_OUTPUT] = str(out8)
        main(["run"])
        seg8 = C.read_json(wk8 / "segments.json", {}).get("segments", [])
        mask_tr = []
        mask_map_by_id = {}
        for s in seg8:
            if s["type"] in ("formula", "ref"):
                mask_tr.append({"id": s["id"], "zh": s["text"], "status": "done",
                                "note": "保留原文", "basis": "",
                                "source_hash": s["source_hash"]})
                continue
            zh_masked = s["masked_text"]
            mask_map_by_id[s["id"]] = s["mask_map"]
            mask_tr.append({"id": s["id"], "zh": zh_masked, "status": "done",
                            "note": "", "basis": "遮蔽路径：占位符原样保留",
                            "source_hash": s["source_hash"]})
        C.write_json(wk8 / "translations.json", {"translations": mask_tr})
        V.main([])
        ver8 = C.read_json(wk8 / "verification.json", {})
        F.main([])
        mask_res = C.read_json(out8 / "result.json", {})
        md8 = (out8 / "translation.md").read_text(encoding="utf-8")
        results["mask_pipeline_roundtrip"] = {
            "verify_fail": ver8.get("fail_count"),
            "status": mask_res.get("status"),
            "translation_md_restored_097": "0.97" in md8,
            "translation_md_no_placeholder": "⟪P" not in md8,
            "required_gaps": [m.get("field") for m in mask_res.get("missing_information", [])
                              if m.get("severity") == "required"],
            "ok": (ver8.get("fail_count") == 0 and mask_res.get("status") == "ok"
                   and "0.97" in md8 and "⟪P" not in md8),
        }
        # 负例：吞掉数字占位符（第一个含 "0.97" 的段）→ 硬失败
        bad_tr = []
        for s in seg8:
            entry = next(t for t in mask_tr if t["id"] == s["id"])
            if s.get("mask_map") and any(m["original"] == "0.97" for m in s["mask_map"]):
                zh = s["masked_text"]
                for m in s["mask_map"]:
                    if m["original"] == "0.97":
                        zh = zh.replace(m["placeholder"], "")
                        break
                entry = dict(entry, zh=zh)
            bad_tr.append(entry)
        C.write_json(wk8 / "translations.json", {"translations": bad_tr})
        V.main([])
        ver8b = C.read_json(wk8 / "verification.json", {})
        F.main([])
        mask_res_bad = C.read_json(out8 / "result.json", {})
        mask_bad_failures = [f for c in ver8b.get("checks", []) for f in c.get("failures", [])]
        mask_bad_gaps = [m for m in mask_res_bad.get("missing_information", [])
                         if m.get("severity") == "required"
                         and "masked_token" in m.get("field", "")]
        results["mask_pipeline_missing_placeholder"] = {
            "caught_masked_token_missing": any(f.startswith("masked_token_missing")
                                               for f in mask_bad_failures),
            "required_gap_recorded": len(mask_bad_gaps) > 0,
            "status_not_ok": mask_res_bad.get("status") != "ok",
            "ok": (any(f.startswith("masked_token_missing") for f in mask_bad_failures)
                   and len(mask_bad_gaps) > 0 and mask_res_bad.get("status") != "ok"),
        }

        # --- v1.4.0：段级 source_hash 账本（prepare 落指纹；篡改/错段 → failure+缺口）---
        hash_src = "This is the original segment with 42 datasets."
        h = C.compute_source_hash(hash_src)
        h_nfkc = C.compute_source_hash("This is the original segment with ４２ datasets.")
        # 用临时环境跑 verify/finalize 测 source_hash 与显式跳过行为
        in_dir9 = base / "in_hash"; wk9 = base / "work_hash"; out9 = base / "out_hash"
        in_dir9.mkdir(parents=True)
        (in_dir9 / "case.json").write_text(json.dumps({"case_id": "selftest-hash"}), encoding="utf-8")
        (in_dir9 / "paper.txt").write_text(
            "T\n\nThis is the original segment with 42 datasets.\n", encoding="utf-8")
        _os.environ[C._ENV_INPUT] = str(in_dir9)
        _os.environ[C._ENV_WORK] = str(wk9)
        _os.environ[C._ENV_OUTPUT] = str(out9)
        main(["run"])
        seg9 = C.read_json(wk9 / "segments.json", {}).get("segments", [])
        target9 = next(s for s in seg9 if "42 datasets" in s["text"])
        all9 = []
        for s in seg9:
            if s["id"] == target9["id"]:
                all9.append({"id": s["id"], "zh": "这是包含 42 个数据集的原始段落。",
                             "status": "done", "basis": "自检", "source_hash": "0" * 64})
            else:
                all9.append({"id": s["id"], "zh": s["text"], "status": "done",
                             "basis": "自检", "source_hash": s["source_hash"]})
        C.write_json(wk9 / "translations.json", {"translations": all9})
        V.main([])
        ver9 = C.read_json(wk9 / "verification.json", {})
        F.main([])
        hash_res = C.read_json(out9 / "result.json", {})
        hash_flags = [f for c in ver9.get("checks", []) for f in c.get("failures", [])
                      if f == "source_hash_mismatch"]
        hash_gaps = [m for m in hash_res.get("missing_information", [])
                     if m.get("severity") == "required" and "source_hash" in m.get("field", "")]
        # 显式跳过：不压 fail_count、finalize 仍记 required 缺口
        all9b = [{"id": s["id"], "zh": s["text"], "status": "done",
                  "basis": "自检", "source_hash": s["source_hash"]} for s in seg9]
        all9b = [t if t["id"] != target9["id"]
                 else {"id": target9["id"], "status": "skipped", "note": "超出翻译范围"}
                 for t in all9b]
        C.write_json(wk9 / "translations.json", {"translations": all9b})
        V.main([])
        ver9b = C.read_json(wk9 / "verification.json", {})
        F.main([])
        hash_res_b = C.read_json(out9 / "result.json", {})
        skip_fail = [c for c in ver9b.get("checks", []) if c["id"] == target9["id"]]
        results["source_hash_ledger"] = {
            "hash_stable_nfkc": h == h_nfkc,
            "hash_changes_on_edit": h != C.compute_source_hash("This is the original segment with 43 datasets."),
            "mismatch_failure": len(hash_flags) > 0,
            "finalize_required_gap": len(hash_gaps) > 0,
            "skip_not_failed": bool(skip_fail) and skip_fail[0].get("pass") is True,
            "skip_still_required_gap": any(
                m.get("severity") == "required" and "跳过" in m.get("reason", "")
                for m in hash_res_b.get("missing_information", [])),
            "skip_no_fail_count": ver9b.get("fail_count") == 0,
            "ok": (h == h_nfkc and len(hash_flags) > 0 and len(hash_gaps) > 0
                   and bool(skip_fail) and skip_fail[0].get("pass") is True
                   and ver9b.get("fail_count") == 0
                   and any(m.get("severity") == "required" and "跳过" in m.get("reason", "")
                           for m in hash_res_b.get("missing_information", []))),
        }

        # --- v1.4.0：长度比与 hedge/否定双语计数（方向感知阈值，只 warn 不误报）---
        v14 = __import__("verify")
        long_src_en = ("The proposed method demonstrates significant improvements across a wide range of "
                       "benchmark datasets and evaluation settings. Our approach leverages large-scale "
                       "pretraining to learn transferable representations. Extensive experiments confirm "
                       "consistent gains over strong baselines.")  # ~300 chars
        lr_low = v14.check_segment(long_src_en, "方法提升。", "text", has_basis=True)
        lr_high = v14.check_segment(long_src_en, "该" * 700, "text", has_basis=True)
        lr_ok = v14.check_segment(long_src_en, "所提方法在广泛基准数据集与评估设置上均取得了显著提升。"
                                              "我们的方法利用大规模预训练学习可迁移表示。大量实验证实了"
                                              "相较于强基线的一致增益。", "text", has_basis=True)
        zh_src_long = ("该方法在广泛的基准数据集上取得了显著的提升。我们的方法利用大规模预训练来学习可迁移的表示。"
                       "大量实验证实了该方法相较于强基线的一致增益。")
        lr_zh2en_ok = v14.check_segment(zh_src_long, "The method improves on many benchmarks and settings; "
                                                     "our approach learns transferable representations; experiments "
                                                     "confirm consistent gains.", "text", has_basis=True)
        lr_zh2en_high = v14.check_segment(zh_src_long, "The method is " * 120, "text", has_basis=True)
        hedge_src = ("The results may be influenced by many factors; the model might overfit and could "
                     "underperform; we would suggest caution; the effect is possibly large and likely "
                     "important; we would argue it is perhaps significant.")
        hedge_zh_flat = "结果受因素影响。模型表现一般。我们提醒注意。效应明显。"
        hg = v14.check_segment(hedge_src, hedge_zh_flat, "text", has_basis=True)
        neg_src = ("We did not observe any improvement; the model does not converge and cannot reach "
                   "the target; no baseline achieves this without extra data; none of the settings "
                   "is stable; we never see such failures.")
        neg_zh_flat = "我们观察到改进。模型收敛并达到目标。基线无需额外数据即可实现。设置稳定。"
        ng = v14.check_segment(neg_src, neg_zh_flat, "text", has_basis=True)
        results["length_hedge_checks"] = {
            "en2zh_low_warned": any(w.startswith("length_ratio_off") for w in lr_low["warnings"]),
            "en2zh_high_warned": any(w.startswith("length_ratio_off") for w in lr_high["warnings"]),
            "en2zh_normal_clean": not any(w.startswith("length_ratio_off") for w in lr_ok["warnings"]),
            "zh2en_normal_clean": not any(w.startswith("length_ratio_off") for w in lr_zh2en_ok["warnings"]),
            "zh2en_high_warned": any(w.startswith("length_ratio_off") for w in lr_zh2en_high["warnings"]),
            "hedge_shift_warned": any(w.startswith("hedge_shift") for w in hg["warnings"]),
            "negation_shift_warned": any(w.startswith("negation_shift") for w in ng["warnings"]),
            "ok": (any(w.startswith("length_ratio_off") for w in lr_low["warnings"])
                   and any(w.startswith("length_ratio_off") for w in lr_high["warnings"])
                   and not any(w.startswith("length_ratio_off") for w in lr_ok["warnings"])
                   and not any(w.startswith("length_ratio_off") for w in lr_zh2en_ok["warnings"])
                   and any(w.startswith("length_ratio_off") for w in lr_zh2en_high["warnings"])
                   and any(w.startswith("hedge_shift") for w in hg["warnings"])
                   and any(w.startswith("negation_shift") for w in ng["warnings"])),
        }

        # --- v1.4.0：DOCX 材料（zipfile 读 word/document.xml，w:p 切段 + 样式判 heading）---
        import zipfile as _zf
        in_dir10 = base / "in_docx"; wk10 = base / "work_docx"; out10 = base / "out_docx"
        in_dir10.mkdir(parents=True)
        (in_dir10 / "case.json").write_text(json.dumps({"case_id": "selftest-docx"}), encoding="utf-8")
        (in_dir10 / "task.md").write_text("# Task\n\n任务说明，不是材料。\n", encoding="utf-8")
        docx_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            '<w:r><w:t>1 Introduction</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>This method achieves </w:t></w:r>'
            '<w:r><w:t>0.97</w:t></w:r><w:r><w:t> accuracy on 3 datasets.</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            '<w:r><w:t>References</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>[1] Doe, J. Something. 2020.</w:t></w:r></w:p>'
            '</w:body></w:document>'
        )
        docx_path = in_dir10 / "paper.docx"
        with _zf.ZipFile(docx_path, "w", _zf.ZIP_DEFLATED) as zf:
            zf.writestr("word/document.xml", docx_xml)
        _os.environ[C._ENV_INPUT] = str(in_dir10)
        _os.environ[C._ENV_WORK] = str(wk10)
        _os.environ[C._ENV_OUTPUT] = str(out10)
        kind10, path10, _ = find_material(in_dir10)
        main(["run"])
        seg10 = C.read_json(wk10 / "segments.json", {})
        segs10 = seg10.get("segments", [])
        docx_types = [s["type"] for s in segs10]
        docx_texts = [s["text"] for s in segs10]
        results["docx_material"] = {
            "kind": kind10,
            "picked_docx": str(path10).endswith("paper.docx"),
            "types": docx_types,
            "text_joined_ok": any("0.97 accuracy on 3 datasets" in t for t in docx_texts),
            "masked_present": all(s.get("masked_text") and s.get("source_hash") for s in segs10),
            "ok": (kind10 == "docx" and str(path10).endswith("paper.docx")
                   and docx_types[:2] == ["heading", "text"]
                   and any("0.97 accuracy on 3 datasets" in t for t in docx_texts)
                   and any(t.startswith("[1] Doe") for t in docx_texts)
                   and all(s.get("masked_text") and s.get("source_hash") for s in segs10)),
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
    ap.add_argument("command", choices=["inventory", "prepare", "run", "selftest"])
    args = ap.parse_args(argv)

    if args.command == "selftest":
        cmd_selftest()
        return 0

    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    result = C.load_result()
    t0 = time.time()

    if args.command == "inventory":
        kind, path, _ = find_material(in_dir)
        print(json.dumps({"kind": kind, "file": str(path)}, ensure_ascii=False, indent=2))
        return 0

    result["status"] = "partial"
    result["summary"] = "Preparing material: discovering input and segmenting for translation."
    C.write_result(result)
    prepared = prepare(in_dir, wk_dir, out_dir, result)
    result["summary"] = (
        f"Prepared {prepared['segment_count']} segments, "
        f"{prepared['glossary_candidate_count']} glossary candidates from {prepared['meta']['kind']} material."
    )
    result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
    C.write_result(result)
    print(json.dumps({
        "status": result["status"], "segments": prepared["segment_count"],
        "glossary_candidates": prepared["glossary_candidate_count"],
        "kind": prepared["meta"]["kind"],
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "prepare.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
