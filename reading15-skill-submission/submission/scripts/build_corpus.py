#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_corpus.py — 把用户自己的两份 PDF/TXT 变成本 Skill 消费的 JATS 段落语料。

生成文件（与平台 JATS 输入同构，段落文本逐字来自原文）：
  corpus-manifest.json    两篇论文元数据 + 各材料文件 sha256（真实哈希，可复核）
  primary-material.json   第一篇：source_id + 段落列表
  secondary-material.json 第二篇：source_id + 段落列表
  material.json           两篇正文段落汇总索引（每条带 source_id）
  case.json / task.md     默认案例契约（--no-case 可跳过）

诚实性保证：
  * PDF 用外部工具 pdftotext 抽取文本；找不到 pdftotext、抽取失败或
    抽出的正文 < min_text_chars 字符（常见原因：扫描件/图片 PDF 没有文本层）
    时，**不伪造段落**：写 <out>/corpus-gaps.md 声明缺口并退出码 1。
  * 段落文本只做空白/连字符归一（与 scripts/_common.py normalize_quote 同一规则），
    不改词；manifest 中的哈希是各文件落盘字节的真实 sha256，可事后复核。
  * TXT 输入直接读取（UTF-8，失败回退 latin-1），跳过 PDF 步骤。

用法示例：
  python3 scripts/build_corpus.py \
    --paper1 attention.pdf --doi1 10.48550/arXiv.1706.03762 --title1 "Attention Is All You Need" \
    --paper2 bert.pdf      --doi2 10.48550/arXiv.1810.04805 --title2 "BERT: Pre-training of ..." \
    --out ./input
  # 等价子命令入口（graph.py 透传）：
  python3 scripts/graph.py corpus --paper1 a.pdf --paper2 b.pdf --doi1 ... --doi2 ... --out ./input

退出码：0 = 成功；1 = 存在缺口（无文本层/工具缺失），未产出语料文件。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import unicodedata
from pathlib import Path

VERSION = "1.1.1"

MIN_TEXT_CHARS_DEFAULT = 200

_BAD_PDFTOOLS = ("pdftotext",)

_HEADER = "Provided proper attribution"


def normalize(text: str) -> str:
    """与 scripts/_common.py normalize_quote 一致的段落归一化（不改词）。"""
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("\u2018", "'").replace("\u2019", "'")
    t = t.replace("\u201c", '"').replace("\u201d", '"')
    t = t.replace("\u2013", "-").replace("\u2014", "-")
    t = re.sub(r"-\s+", "", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def split_paragraphs(raw: str, min_chars: int = 15, merge_short: int = 120,
                     max_len: int = 2500) -> list[str]:
    """空行切段 -> 归一 -> 合并过短块 -> 句边界拆分超长块。"""
    raw = raw.replace("\f", "\n")
    lines = [l for l in raw.splitlines() if not re.fullmatch(r"\s*\d{1,3}\s*", l)]
    blocks, cur = [], []
    for l in lines:
        if not l.strip():
            if cur:
                blocks.append(normalize(" ".join(cur)))
                cur = []
        else:
            cur.append(l.strip())
    if cur:
        blocks.append(normalize(" ".join(cur)))
    blocks = [b for b in blocks if len(b) >= min_chars]
    merged, pending = [], []
    for b in blocks:
        if len(b) < merge_short and not re.search(r"[.!?][\"')\]]?$", b):
            pending.append(b)
            continue
        if pending:
            merged.append(" ".join(pending + [b]))
            pending = []
        else:
            merged.append(b)
    if pending:
        merged.append(" ".join(pending))
    out = []
    for b in merged:
        while len(b) > max_len:
            cut = max(b.rfind(". ", 0, max_len), b.rfind("? ", 0, max_len),
                      b.rfind("! ", 0, max_len))
            if cut <= 0:
                cut = b.rfind(" ", 0, max_len)
            if cut <= 0:
                cut = max_len
            out.append(b[: cut + 1].strip())
            b = b[cut + 1:].strip()
        out.append(b)
    return [x for x in out if x]


def find_pdftotext() -> str | None:
    for base in ("/usr/bin", "/usr/local/bin", "/bin", "/opt/bin"):
        p = Path(base) / "pdftotext"
        if p.exists():
            return str(p)
    return shutil.which("pdftotext")


def extract_text(path: Path, work_text_cache: Path | None) -> tuple[str, str | None]:
    """Return (text, gap). gap 描述缺口；text 为空且 gap 非空 = 无法抽取。"""
    if path.suffix.lower() == ".pdf":
        tool = find_pdftotext()
        if not tool:
            return "", f"未找到 pdftotext（poppler-utils）。请安装后重试，或先用 pdftotext -raw 自行导出 TXT 再以 --paperN file.txt 传入。"
        import subprocess
        out_txt = work_text_cache
        try:
            proc = subprocess.run([tool, "-raw", str(path), str(out_txt)],
                                  capture_output=True, text=True, timeout=300)
        except FileNotFoundError:
            return "", f"pdftotext 无法执行：{tool}"
        except subprocess.TimeoutExpired:
            return "", "pdftotext 超时（300s）。"
        except Exception as exc:  # noqa: BLE001
            return "", f"pdftotext 失败：{type(exc).__name__}: {exc}"
        if proc.returncode != 0:
            return "", f"pdftotext 退出码 {proc.returncode}：{proc.stderr.strip()[:200]}"
        if not out_txt.exists():
            return "", "pdftotext 未产出文本文件。"
        try:
            return out_txt.read_text(encoding="utf-8", errors="replace"), None
        except Exception as exc:  # noqa: BLE001
            return "", f"读取 pdftotext 输出失败：{exc}"
    # TXT input
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return path.read_text(encoding=enc), None
        except Exception:
            continue
    return "", f"无法读取文本文件：{path}"


def build_paper(paras: list[str], prefix: str) -> list[dict]:
    return [{"paragraph_id": f"{prefix}-{i}", "text": t} for i, t in enumerate(paras, 1)]


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def dump(out_dir: Path, name: str, obj) -> str:
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    (out_dir / name).write_bytes(raw)
    return sha256_bytes(raw)


def _parse_opts(argv):
    def take(i):
        if i + 1 >= len(argv):
            raise SystemExit(f"缺少参数值：{argv[i]}")
        return argv[i + 1], i + 2

    opts = {"out": "corpus_input", "case_id": "reading15-self-built-corpus",
            "prefix1": "p1", "prefix2": "p2", "no_case": False,
            "min_chars": MIN_TEXT_CHARS_DEFAULT}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--no-case":
            opts["no_case"] = True
            i += 1
            continue
        if a.startswith("--") and "=" in a:
            key, val = a.split("=", 1)
            opts[key[2:]] = val
            i += 1
            continue
        if a in ("--paper1", "--paper2", "--doi1", "--doi2", "--title1", "--title2",
                 "--authors1", "--authors2", "--license1", "--license2",
                 "--prefix1", "--prefix2", "--out", "--case-id", "--min-chars"):
            val, i = take(i)
            opts[a[2:]] = val
            continue
        raise SystemExit(f"未知参数：{a}")
    return opts


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    opts = _parse_opts(args)
    if not opts.get("paper1") or not opts.get("paper2"):
        print(__doc__)
        return 1

    out_dir = Path(opts["out"])
    out_dir.mkdir(parents=True, exist_ok=True)
    gaps = []

    def paper_record(idx: str) -> dict:
        rec = {
            "doi": opts.get(f"doi{idx}") or "",
            "title": opts.get(f"title{idx}") or "",
            "authors": [a.strip() for a in (opts.get(f"authors{idx}") or "").split(",") if a.strip()],
            "license": opts.get(f"license{idx}") or "",
        }
        path = Path(opts[f"paper{idx}"])
        if not path.exists():
            gaps.append(f"{idx}: 文件不存在：{path}")
            return rec, None, None
        cache = out_dir / f"{path.stem}.pdftotext.txt" if path.suffix.lower() == ".pdf" else path
        text, gap = extract_text(path, cache)
        if gap:
            gaps.append(f"{idx}: {gap}")
            return rec, None, None
        clean = normalize(text)
        if len(clean) < int(opts.get("min_chars", MIN_TEXT_CHARS_DEFAULT)):
            gaps.append(f"{idx}: 正文文本仅 {len(clean)} 字符（< {opts.get('min_chars', MIN_TEXT_CHARS_DEFAULT)}），"
                        f"疑似无文本层（扫描件/图片 PDF）或空文件：{path}")
            return rec, None, None
        paras = split_paragraphs(clean)
        if not paras:
            gaps.append(f"{idx}: 未切出任何段落：{path}")
            return rec, None, None
        return rec, paras, path

    rec1, paras1, src1 = paper_record("1")
    rec2, paras2, src2 = paper_record("2")

    if gaps:
        (out_dir / "corpus-gaps.md").write_text(
            "# corpus-gaps — 语料构建缺口\n\n未产出 corpus 文件，原因如下（不伪造段落）：\n\n" +
            "\n".join(f"- {g}" for g in gaps) + "\n", encoding="utf-8")
        print(json.dumps({"status": "failed", "gaps": gaps,
                          "out": str(out_dir),
                          "hint": "无文本层的 PDF 请先 OCR/改用 TXT，或直接提供平台 JATS 材料"},
                         ensure_ascii=False, indent=2))
        return 1

    doi1, doi2 = rec1["doi"] or "paper-1", rec2["doi"] or "paper-2"
    p1 = build_paper(paras1, opts["prefix1"])
    p2 = build_paper(paras2, opts["prefix2"])

    primary = {"source_id": doi1, "title": rec1["title"], "paragraphs": p1}
    secondary = {"source_id": doi2, "title": rec2["title"], "paragraphs": p2}
    material = {"paragraphs": [
        {"source_id": doi1, "paragraph_id": x["paragraph_id"], "text": x["text"]} for x in p1
    ] + [
        {"source_id": doi2, "paragraph_id": x["paragraph_id"], "text": x["text"]} for x in p2
    ]}

    h1 = dump(out_dir, "primary-material.json", primary)
    h2 = dump(out_dir, "secondary-material.json", secondary)
    hm = dump(out_dir, "material.json", material)

    manifest = {
        "papers": [
            {**rec1, "sha256_primary_material": h1, "sha256_merged_index_entries": hm,
             "material_file": "primary-material.json", "paragraph_count": len(p1),
             "input_file": str(src1) if src1 else None},
            {**rec2, "sha256_secondary_material": h2, "sha256_merged_index_entries": hm,
             "material_file": "secondary-material.json", "paragraph_count": len(p2),
             "input_file": str(src2) if src2 else None},
        ]
    }
    dump(out_dir, "corpus-manifest.json", manifest)

    if not opts["no_case"]:
        case = {
            "case_id": opts.get("case_id", "reading15-self-built-corpus"),
            "task": "从两篇论文构建带证据的可查询知识图谱",
            "output_contract": {
                "properties": {"graph": {"type": "object"}, "knowledge_graph": {"type": "object"}},
                "required": ["graph", "knowledge_graph"],
            },
        }
        dump(out_dir, "case.json", case)
        (out_dir / "task.md").write_text(
            "阅读两篇论文并构建文献知识图谱：\n"
            f"1) 从 primary-material.json（{rec1['title'] or '第一篇'}, {doi1}）和 "
            f"secondary-material.json（{rec2['title'] or '第二篇'}, {doi2}）抽取实体/关系，"
            "节点与边均须以 source_id + paragraph_id + 原文逐字 quote 绑定证据。\n"
            "2) 记录跨篇对齐判定（same_as/conflict/distinct）；跨篇 same_as 合并必须带 "
            "merge_rationale + 可核实的 quote 证据。\n"
            "3) 至少 3 个可执行查询，结果与证据绑定。\n", encoding="utf-8")

    print(json.dumps({
        "status": "ok",
        "out": str(out_dir),
        "papers": [
            {"doi": doi1, "title": rec1["title"], "paragraphs": len(p1), "input_file": str(src1) if src1 else None,
             "sha256_primary_material": h1},
            {"doi": doi2, "title": rec2["title"], "paragraphs": len(p2), "input_file": str(src2) if src2 else None,
             "sha256_secondary_material": h2},
        ],
        "material_sha256": hm,
        "files": ["corpus-manifest.json", "material.json", "primary-material.json",
                  "secondary-material.json"] + (["case.json", "task.md"] if not opts["no_case"] else []),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
