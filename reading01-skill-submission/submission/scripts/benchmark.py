#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Quantitative baseline-vs-skill benchmark on a labeled two-column sample.

Builds a synthetic two-column PDF (pdflatex) whose body lines carry explicit
ground-truth labels (SINGLEn / LEFTn / RIGHTn), then compares two reading
orders on the *same extracted blocks*:

  * baseline: plain top-to-bottom y-order (column-unaware extractor behaviour);
  * skill:    the column-major reading order produced by parse_pdf.

Metrics per page: inversion count against the ground-truth label order (all
SINGLE first, then LEFT-n ascending, then RIGHT-n ascending), exact-order
match, character retention vs the raw pdftotext output, 2-column detection,
numeric table grid reconstruction and numbered formula detection.

Outputs (with --write) under the skill root:
  benchmarks/benchmark_results.json   machine-readable metrics
  benchmarks/benchmark_report.md      human-readable report

The sample and metrics are a self-contained reproducibility harness, not the
official fixed cases: no platform case, answer or score is embedded.

Usage:
  python3 benchmark.py            # print summary, do not write files
  python3 benchmark.py --write    # also write the two report files
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

import _common as C
import parse_pdf as P

_LABEL_RE = re.compile(r"\b(SINGLE|LEFT|RIGHT)(\d+)\b")
_KIND_RANK = {"SINGLE": 0, "LEFT": 1, "RIGHT": 2}

_SAMPLE_TEX = r"""\documentclass{article}
\usepackage{amsmath}
\usepackage[margin=0.9in]{geometry}
\title{SINGLE0: Two-Column Reading Order Benchmark}
\author{Benchmark Generator}
\date{2026}
\begin{document}
\maketitle
\begin{abstract}
SINGLE1: This synthetic paper benchmarks the reading order recovery of two-column
scientific documents, where a column-unaware extractor interleaves the left and
right columns into unreadable text. Ground truth labels mark every body line.
\end{abstract}

\noindent\begin{minipage}[t]{0.48\textwidth}
\section*{Introduction}
LEFT1: Reading order recovery is important for systems that ingest multi-column
papers, because existing tools often merge the left and right columns into one
sentence and produce unreadable output for downstream tasks.

LEFT2: The problem is especially severe for scientific articles where figures
and tables interrupt the text flow and where footnotes carry additional context.
A robust parser must reconstruct the reading order from the geometric layout.

LEFT3: Many previous approaches rely on heuristics such as font size and
horizontal gaps, but these heuristics fail on dense layouts with mixed column
widths and full-width tables. We instead project vertical coverage.
\end{minipage}\hfill
\begin{minipage}[t]{0.48\textwidth}
RIGHT1: We evaluate the recovered order against a manually annotated ground
truth, counting every inversion of the expected line sequence.

RIGHT2: In addition we record whether table and figure regions are preserved
with their captions, because downstream reuse depends on structure.

RIGHT3: Experiments show that column-aware ordering eliminates nearly all
inversions while keeping every character of the original text.
\end{minipage}

\clearpage

\noindent\begin{minipage}[t]{0.48\textwidth}
\section*{Methods}
LEFT4: We first group word bounding boxes into lines and then cluster the lines
into columns, estimating the page gutter from the dominant vertical white band
across both halves of the page.

LEFT5: Full-width title and metadata lines are kept above the column body, and
a narrow block that straddles the gutter is kept in the top flow rather than
being assigned to one column.
\end{minipage}\hfill
\begin{minipage}[t]{0.48\textwidth}
RIGHT4: For tables we reconstruct row and column grids from word coordinates,
clustering horizontal gaps into cells and vertical runs into rows.

RIGHT5: Display formulas keep their equation number and every detached
fragment, so symbols are not silently rewritten.
\end{minipage}

\begin{equation}
E = m c^2
\end{equation}

\section*{Results}
LEFT6: Table 1 reports the comparison between our method and two baselines on
the labeled benchmark, and Table 2 lists secondary metrics.

\begin{center}
\begin{tabular}{|l|c|}
\hline
Method & Accuracy \\
\hline
Baseline & 0.80 \\
\hline
Ours & 0.97 \\
\hline
\end{tabular}
\end{center}
\noindent Table 1: Accuracy comparison on the test set.

\begin{center}
\begin{tabular}{|c|c|}
\hline
Metric & Value \\
\hline
F1 & 0.95 \\
\hline
Recall & 0.93 \\
\hline
\end{tabular}
\end{center}
\noindent Table 2: Secondary metrics.
\end{document}
"""


def _make_sample_pdf(base: Path):
    tex = base / "benchmark.tex"
    tex.write_text(_SAMPLE_TEX, encoding="utf-8")
    rc, _out, err = C.run_cmd(
        ["pdflatex", "-interaction=nonstopmode", "-halt-on-error",
         "-output-directory", str(base), str(tex)], timeout=180)
    pdf = base / "benchmark.pdf"
    if rc != 0 or not pdf.exists() or pdf.stat().st_size <= 0:
        return None, f"pdflatex failed: {err[:200]}"
    return pdf, ""


def _labels_in_order(blocks: list, page: int) -> list:
    """Ground-truth labels in the order they appear in a block sequence."""
    found = []
    for b in blocks:
        if b.get("page") != page:
            continue
        for kind, num in _LABEL_RE.findall(b.get("text", "") or ""):
            found.append((kind, int(num)))
    return found


def _inversions(observed: list, expected: list) -> int:
    rank = {item: i for i, item in enumerate(expected)}
    inv = 0
    for a in range(len(observed)):
        for b in range(a + 1, len(observed)):
            if rank[observed[b]] < rank[observed[a]]:
                inv += 1
    return inv


def _bench_one(parsed: dict, raw_chars: int, parse_seconds: float) -> dict:
    blocks = parsed.get("blocks", [])
    pages = sorted({b.get("page") for b in blocks})
    page_rows = []
    for page in pages:
        labels = _labels_in_order(blocks, page)
        expected = sorted(labels, key=lambda item: (_KIND_RANK[item[0]], item[1]))
        skill_ordered = _labels_in_order(
            [b for b in blocks if b.get("page") == page], page)
        baseline_ordered = _labels_in_order(
            sorted(blocks, key=lambda b: (b.get("page"), b.get("y0"), b.get("x0"))),
            page)
        # skill blocks arrive in column-major reading order already; keep the
        # same list but record inversions against the expected sequence.
        page_rows.append({
            "page": page,
            "labels": len(labels),
            "baseline_inversions": _inversions(baseline_ordered, expected),
            "skill_inversions": _inversions(skill_ordered, expected),
            "skill_exact_order": skill_ordered == expected,
            "columns_detected": 2 if any(
                b.get("page") == page and b.get("col") == 1 for b in blocks) else 1,
        })
    skill_chars = sum(len("".join((b.get("text", "") or "").split()))
                      for b in blocks)
    tables = parsed.get("tables", [])
    grid_tables = [t for t in tables
                   if isinstance(t.get("rows"), list) and len(t.get("rows", [])) >= 3
                   and t.get("ncols") == 2]
    formulas = parsed.get("formulas", [])
    numbered = [f for f in formulas if f.get("number")]
    return {
        "environment": {
            "text_backend": parsed.get("source", {}).get("text_backend", "unknown"),
            "py_versions": {"python": sys.version.split()[0]},
            "page_count": parsed.get("source", {}).get("pages", 0),
        },
        "pages": page_rows,
        "reading_order": {
            "total_inversions_baseline": sum(r["baseline_inversions"] for r in page_rows),
            "total_inversions_skill": sum(r["skill_inversions"] for r in page_rows),
            "pages_exact_order": sum(1 for r in page_rows if r["skill_exact_order"]),
            "pages_total": len(page_rows),
            "note": "Baseline = column-unaware top-to-bottom y-order on the same blocks; "
                    "skill = column-major reading order from parse_pdf.",
        },
        "character_retention": {
            "raw_chars": raw_chars,
            "skill_chars": skill_chars,
            "ratio": round(skill_chars / raw_chars, 4) if raw_chars else 0.0,
        },
        "structure": {
            "tables_detected": len(tables),
            "two_col_grids": len(grid_tables),
            "formulas_detected": len(formulas),
            "formulas_numbered": len(numbered),
        },
        "timing": {"parse_seconds": round(parse_seconds, 2)},
    }


def _raw_pdftotext_chars(pdf_path: Path) -> int:
    rc, out, _ = C.run_cmd(["pdftotext", str(pdf_path), "-"], timeout=300)
    return len("".join(out.split())) if rc == 0 else 0


def run_benchmark() -> dict:
    with tempfile.TemporaryDirectory(prefix="r01_bench_") as td:
        base = Path(td)
        pdf, err = _make_sample_pdf(base)
        if pdf is None:
            return {"status": "skipped", "reason": err,
                    "note": "benchmark needs pdflatex to build the labeled sample"}
        raw_chars = _raw_pdftotext_chars(pdf)
        result = C.result_skeleton()
        started = time.time()
        parsed = P.parse(pdf, base, base / "work", result)
        parse_seconds = time.time() - started
        return _bench_one(parsed, raw_chars, parse_seconds)


def _report_md(results: dict) -> str:
    lines = [
        "# 阅读顺序基准：基线 vs Skill（合成双栏样张，非正式案例）\n",
        "同一样张、同一组提取块上的两种排序：",
        "- **baseline**：仅按 y 坐标自上而下（无栏感知抽取器的行为）；",
        "- **skill**：`parse_pdf.py` 的栏优先阅读顺序。",
        "",
        "## 结果\n",
    ]
    if results.get("status") == "skipped":
        lines.append(f"- 跳过：{results.get('reason')}")
        return "\n".join(lines)
    env = results["environment"]
    lines.append(f"- 提取后端：{env['text_backend']}；页数：{env['page_count']}；"
                 f"Python {env['py_versions']['python']}")
    ro = results["reading_order"]
    lines.append(f"- 阅读顺序倒置数：baseline **{ro['total_inversions_baseline']}**，"
                 f"skill **{ro['total_inversions_skill']}**；"
                 f"精确顺序页 {ro['pages_exact_order']}/{ro['pages_total']}")
    cr = results["character_retention"]
    lines.append(f"- 字符保留率：{cr['skill_chars']}/{cr['raw_chars']} = {cr['ratio']}")
    st = results["structure"]
    lines.append(f"- 结构：检测表格 {st['tables_detected']}（其中 2 列网格 {st['two_col_grids']}），"
                 f"公式 {st['formulas_detected']}（带编号 {st['formulas_numbered']}）")
    lines.append(f"- 解析耗时：{results['timing']['parse_seconds']} s（样张）\n")
    lines.append("| 页 | 标签行 | baseline 倒置 | skill 倒置 | 顺序精确 | 栏检测 |")
    lines.append("|---|---|---|---|---|---|")
    for r in results["pages"]:
        lines.append(f"| {r['page']} | {r['labels']} | {r['baseline_inversions']} | "
                     f"{r['skill_inversions']} | {'是' if r['skill_exact_order'] else '否'} | "
                     f"{r['columns_detected']} |")
    lines.append("\n说明：样张由 `scripts/benchmark.py` 现场生成（LEFT-n/RIGHT-n/SINGLE-n "
                 "真值标签），可随时复跑；数字不是平台正式案例成绩。")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true",
                    help="write benchmarks/benchmark_results.json + benchmark_report.md")
    args = ap.parse_args(argv)

    results = run_benchmark()
    if args.write and results.get("status") != "skipped":
        root = C.skill_root()
        bench_dir = root / "benchmarks"
        try:
            bench_dir.mkdir(parents=True, exist_ok=True)
            (bench_dir / "benchmark_results.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            (bench_dir / "benchmark_report.md").write_text(
                _report_md(results), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"status": "write_failed", "error": str(exc)}, ensure_ascii=False))
            return 1
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
