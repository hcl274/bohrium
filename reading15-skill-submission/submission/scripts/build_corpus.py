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

段落切分（split_paragraphs，在原始文本上按行结构进行）：
  * 空行/换页切段；孤立页码行与坐标轴刻度数字行丢弃。
  * 表格行（数值单元格密集）合并为独立段落，paragraph.kind="table"，
    行间不混入正文；正文段落 kind="prose"。
  * 段落起始的页码/章节号伪影（如 "2 During ..."）在后接正常句子时剥除；
    全大写小标题独立成段，不并入下文。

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

VERSION = "1.2.6"

MIN_TEXT_CHARS_DEFAULT = 200

_BAD_PDFTOOLS = ("pdftotext",)

_HEADER = "Provided proper attribution"

# 行级噪声（pdftotext -raw 的页脚页码与坐标轴刻度）：
# 独立页码行 "2"、整数序列行 "6 7 8 9 10 11"、纯数字行 "0.55"。
_PAGE_NUM_LINE_RE = re.compile(r"\s*\d{1,3}\s*")
_NUM_SEQ_LINE_RE = re.compile(r"\s*\d{1,3}(?:\s+\d{1,3})+\s*")
_PURE_NUM_LINE_RE = re.compile(r"\s*[-+]?\d+(?:\.\d+)?\s*")
# 表格单元格 token：数值 / 带单位 / 带 ± 误差 / 百分比 / 科学计数法（5.00E-06）/
# 带括号 / 行尾逗号分隔 / "7x7"。
_CELL_RE = re.compile(r"^\(?[-+±]?[\d.,]*\d+(?:[x×]\d+)?(?:\.\d+)?(?:±[.\d]+)?(?:[eE][-+]?\d+)?%?[,)]?[A-Za-z]*$")
# 编号小标题行（"1. Introduction"、"3.1. Residual Learning"）。
_NUM_HEADING_RE = re.compile(r"\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z0-9&'\-\. ]*$")
# Markdown 标题标记（"# " / "## " / "### " 等）：预抽取 TXT 常带 Markdown 标题，
# 标题识别前先剥掉，避免 "## 6 Conclusion" 与下文正文合并成一段（否则会被误
# 当成正文并派生 "Conclusion We" 之类伪实体）。
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s*(.*)$")
# 段落起始的页码/章节号伪影："2 During ..." -> "During ..."（仅当后接正常句子）。
_LEAD_NUM_RE = re.compile(r"^\d{1,3}\s+(?=[A-Z][a-z])")


def normalize(text: str) -> str:
    """与 scripts/_common.py normalize_quote 一致的段落归一化（不改词）。"""
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("\u2018", "'").replace("\u2019", "'")
    t = t.replace("\u201c", '"').replace("\u201d", '"')
    t = t.replace("\u2013", "-").replace("\u2014", "-")
    t = re.sub(r"-\s+", "", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _is_table_line(line: str) -> bool:
    """表格行：至少 2 个单元格 token，且单元格占该行 token 的至少一半。

    -raw 抽取的表格列分隔是普通空格，因此不按多空格判断，而按
    「数值单元格密集 + 文字 token 少」判断；正文行（如 "rate of 0.1, ..."）
    因文字 token 占比过高不会被误判为表格行。
    """
    toks = line.split()
    if len(toks) < 3:
        return False
    cells = sum(1 for t in toks if _CELL_RE.fullmatch(t))
    return cells >= 2 and cells * 2 >= len(toks)


def _looks_heading(text: str) -> bool:
    """全大写或编号小标题（如 "5 EMPIRICAL EXPERIMENTS" / "1. Introduction"）。

    标题行独立成段，不并入下文正文，避免 "5 EMPIRICAL EXPERIMENTS We evaluate ..."
    这类章节号混入段落开头。
    """
    m = _MD_HEADING_RE.match(text)
    if m:
        text = m.group(1).strip()
    if not (1 <= len(text) <= 90):
        return False
    words = text.split()
    if not (1 <= len(words) <= 12):
        return False
    if _NUM_HEADING_RE.fullmatch(text):
        return True
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    caps = sum(1 for c in letters if c.isupper())
    return caps / len(letters) >= 0.6 and not text.endswith((".", "!", "?"))


def _is_heading_line(line: str) -> bool:
    return _looks_heading(line)


def split_paragraphs(raw: str, min_chars: int = 15, merge_short: int = 120,
                     max_len: int = 2500) -> list[tuple[str, str]]:
    """按空行/换页切段 -> 归一 -> 表格行独立成段 -> 合并过短块 -> 句边界拆超长块。

    返回 (kind, text) 列表，kind ∈ {"prose", "table"}：
      * prose：正文段落；起始的页码/章节号伪影（如 "2 During ..."）在
        后接正常句子时剥除；全大写小标题不并入下一段。
      * table：连续表格行合并为独立段落（行间不插入正文），紧邻的短表头
        行（如 "# layers # params"）与夹在行间的短标签（如 "AdapterL"）并入；
        表格段不受 min_chars 过滤。
    """
    raw = raw.replace("\f", "\n")
    lines = []
    for l in raw.splitlines():
        s = l.strip()
        if not s:
            lines.append("")
            continue
        if (_PAGE_NUM_LINE_RE.fullmatch(s) or _NUM_SEQ_LINE_RE.fullmatch(s)
                or _PURE_NUM_LINE_RE.fullmatch(s)):
            continue  # 页码/坐标轴刻度等孤立数字行
        lines.append(s)

    blocks = []  # [(kind, text)]
    cur = []
    last_was_blank = False

    def flush():
        nonlocal cur
        if cur:
            blocks.append(("prose", normalize(" ".join(cur))))
            cur = []

    i, n = 0, len(lines)
    while i < n:
        s = lines[i]
        if not s:
            flush()
            last_was_blank = True
            i += 1
            continue
        if _is_table_line(s):
            # 表格判定先于标题判定：全大写表格行（如 "GPT-2 M (FT)* 354.92M …"）
            # 不得被误判为标题。
            flush()
            rows = [s]
            i += 1
            while i < n and lines[i]:
                nxt = lines[i]
                if _is_table_line(nxt):
                    rows.append(nxt)
                    i += 1
                    continue
                if (len(nxt) < min_chars and " " not in nxt and i + 1 < n
                        and lines[i + 1] and _is_table_line(lines[i + 1])):
                    rows.append(nxt)  # -raw 把下标等短标签拆到独立行的行片段
                    i += 1
                    continue
                break
            if (not last_was_blank and blocks and blocks[-1][0] == "prose"
                    and len(blocks[-1][1]) < 40
                    and not _looks_heading(blocks[-1][1])
                    and not re.search(r"[.!?][\"')\]]?$", blocks[-1][1])):
                blocks[-1] = ("table", normalize(blocks[-1][1] + " " + " ".join(rows)))
            else:
                blocks.append(("table", normalize(" ".join(rows))))
            cur = []
            last_was_blank = False
            continue
        if _is_heading_line(s):
            # 标题行独立成段（不并入上文或下文），后续正文从新段开始；
            # 连续标题行（如跨行论文标题）合并为同一标题段。
            flush()
            if not last_was_blank and blocks and blocks[-1][0] == "heading":
                blocks[-1] = ("heading", normalize(blocks[-1][1] + " " + s))
            else:
                blocks.append(("heading", normalize(s)))
            cur = []
            last_was_blank = False
            i += 1
            continue
        cur.append(s)
        last_was_blank = False
        i += 1
    flush()

    # 跨页断词：块尾 "lan-" + 下一块首词小写（如 "guage"）→ 重新合词。
    rejoined = []
    for kind, text in blocks:
        if (rejoined and kind == "prose" and rejoined[-1][0] == "prose"
                and rejoined[-1][1].endswith("-")):
            first = text.split(" ", 1)[0].rstrip(".,;:!?")
            if first and first.isalpha() and first.islower():
                rejoined[-1] = ("prose", normalize(rejoined[-1][1] + " " + text))
                continue
        rejoined.append((kind, text))
    blocks = rejoined

    merged = []
    pending = []
    for kind, text in blocks:
        if kind == "table":
            if pending:  # 短正文块不跨入表格段，先落盘
                merged.append(("prose", normalize(" ".join(pending))))
                pending = []
            merged.append((kind, text))
            continue
        if kind == "heading":
            merged.append((kind, text))  # 标题独立成段，不受 min_chars 过滤
            continue
        if len(text) < min_chars:
            continue
        if (len(text) < merge_short and _looks_heading(text)):
            merged.append(("heading", text))  # 全大写小标题独立成段
            continue
        if len(text) < merge_short and not re.search(r"[.!?][\"')\]]?$", text):
            pending.append(text)
            continue
        if pending:
            merged.append(("prose", normalize(" ".join(pending + [text]))))
            pending = []
        else:
            merged.append((kind, text))
    if pending:
        merged.append(("prose", normalize(" ".join(pending))))

    out = []
    for kind, text in merged:
        if kind == "prose":
            text = _LEAD_NUM_RE.sub("", text, count=1)
        elif kind == "heading":
            kind = "prose"  # 对外只有 prose/table 两种段落
        while len(text) > max_len:
            cut = max(text.rfind(". ", 0, max_len), text.rfind("? ", 0, max_len),
                      text.rfind("! ", 0, max_len))
            if cut <= 0:
                cut = text.rfind(" ", 0, max_len)
            if cut <= 0:
                cut = max_len
            out.append((kind, text[: cut + 1].strip()))
            text = text[cut + 1:].strip()
        if text:
            out.append((kind, text))
    return out


def find_pdftotext() -> str | None:
    for base in ("/usr/bin", "/usr/local/bin", "/bin", "/opt/bin"):
        p = Path(base) / "pdftotext"
        if p.exists():
            return str(p)
    return shutil.which("pdftotext")


def extract_text(path: Path, work_text_cache: Path | None) -> tuple[str, str | None, str | None]:
    """Return (text, gap, warn).

    gap 描述阻断性缺口（text 为空且 gap 非空 = 无法抽取）；
    warn 描述非阻断提示（如 pdftotext 退出码非 0 但已抽出足量文本，仍按可用文本继续，
    并写 corpus-gaps.md 声明，便于人工复核文本完整性）。
    """
    if path.suffix.lower() == ".pdf":
        tool = find_pdftotext()
        if not tool:
            return "", f"未找到 pdftotext（poppler-utils）。请安装后重试，或先用 pdftotext -raw 自行导出 TXT 再以 --paperN file.txt 传入。", None
        import subprocess
        out_txt = work_text_cache
        # 先 -raw（保留段落行结构），失败/无产出时回退普通模式（部分结构损坏的
        # PDF 在普通模式仍能抽出完整文本层）。
        attempts = [([tool, "-raw", str(path), str(out_txt)], "raw"),
                    ([tool, str(path), str(out_txt)], "plain")]
        last_rc, last_err = 1, ""
        for argv_, mode in attempts:
            try:
                proc = subprocess.run(argv_, capture_output=True, text=True, timeout=300)
            except FileNotFoundError:
                return "", f"pdftotext 无法执行：{tool}", None
            except subprocess.TimeoutExpired:
                return "", "pdftotext 超时（300s）。", None
            except Exception as exc:  # noqa: BLE001
                return "", f"pdftotext 失败：{type(exc).__name__}: {exc}", None
            last_rc, last_err = proc.returncode, proc.stderr.strip()
            partial = ""
            if out_txt.exists():
                try:
                    partial = out_txt.read_text(encoding="utf-8", errors="replace")
                except Exception:  # noqa: BLE001
                    partial = ""
            if partial and len(normalize(partial)) >= MIN_TEXT_CHARS_DEFAULT:
                if proc.returncode == 0:
                    return partial, None, None
                # 部分 PDF 结构损坏（缺 trailer/xref 等）但文本层可读：pdftotext
                # 以非 0 退出码返回的同时仍能写出完整文本。此时不硬失败：按可用
                # 文本继续，并写非阻断提示声明工具报错，供人工复核文本完整性。
                warn = (f"pdftotext 退出码 {proc.returncode}（{last_err[:120]}），"
                        f"但已抽出 {len(normalize(partial))} 字符文本（mode={mode}）；"
                        f"按可用文本继续，请人工复核文本完整性。")
                return partial, None, warn
            if proc.returncode == 0 and not partial:
                return "", "pdftotext 未产出文本文件。", None
        return "", f"pdftotext 退出码 {last_rc}：{last_err[:200]}", None
    # TXT input
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return path.read_text(encoding=enc), None, None
        except Exception:
            continue
    return "", f"无法读取文本文件：{path}", None


def build_paper(paras: list[tuple[str, str]], prefix: str) -> list[dict]:
    out = []
    for i, (kind, text) in enumerate(paras, 1):
        out.append({"paragraph_id": f"{prefix}-{i}", "kind": kind, "text": text})
    return out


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
    warns = []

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
        text, gap, warn = extract_text(path, cache)
        if gap:
            gaps.append(f"{idx}: {gap}")
            return rec, None, None
        if warn:
            warns.append(f"{idx}: {warn}")
        clean = normalize(text)
        if len(clean) < int(opts.get("min_chars", MIN_TEXT_CHARS_DEFAULT)):
            gaps.append(f"{idx}: 正文文本仅 {len(clean)} 字符（< {opts.get('min_chars', MIN_TEXT_CHARS_DEFAULT)}），"
                        f"疑似无文本层（扫描件/图片 PDF）或空文件：{path}")
            return rec, None, None
        # 段落切分在**原始文本**上进行（保留换行/换页结构），
        # 由 split_paragraphs 内部对每个段落单独归一。
        paras = split_paragraphs(text)
        if not paras:
            gaps.append(f"{idx}: 未切出任何段落：{path}")
            return rec, None, None
        return rec, paras, path

    rec1, paras1, src1 = paper_record("1")
    rec2, paras2, src2 = paper_record("2")

    gaps_md = out_dir / "corpus-gaps.md"
    if gaps:
        gaps_md.write_text(
            "# corpus-gaps — 语料构建缺口\n\n未产出 corpus 文件，原因如下（不伪造段落）：\n\n" +
            "\n".join(f"- {g}" for g in gaps) + "\n", encoding="utf-8")
        print(json.dumps({"status": "failed", "gaps": gaps,
                          "out": str(out_dir),
                          "hint": "无文本层的 PDF 请先 OCR/改用 TXT，或直接提供平台 JATS 材料"},
                         ensure_ascii=False, indent=2))
        return 1
    if warns:
        # 非阻断提示：语料已产出，但工具报错/降级需人工复核（不伪造、不静默）。
        gaps_md.write_text(
            "# corpus-gaps — 非阻断提示（语料已产出）\n\n" +
            "以下为构建过程中的工具报错/降级提示，语料已按可用文本产出，请人工复核：\n\n" +
            "\n".join(f"- {w}" for w in warns) + "\n", encoding="utf-8")
    elif gaps_md.exists():
        # 成功重建后清理上一次失败留下的陈旧缺口声明，避免误导。
        gaps_md.unlink()

    doi1, doi2 = rec1["doi"] or "paper-1", rec2["doi"] or "paper-2"
    p1 = build_paper(paras1, opts["prefix1"])
    p2 = build_paper(paras2, opts["prefix2"])

    primary = {"source_id": doi1, "title": rec1["title"], "paragraphs": p1}
    secondary = {"source_id": doi2, "title": rec2["title"], "paragraphs": p2}
    material = {"paragraphs": [
        {"source_id": doi1, "paragraph_id": x["paragraph_id"], "kind": x["kind"], "text": x["text"]} for x in p1
    ] + [
        {"source_id": doi2, "paragraph_id": x["paragraph_id"], "kind": x["kind"], "text": x["text"]} for x in p2
    ]}

    h1 = dump(out_dir, "primary-material.json", primary)
    h2 = dump(out_dir, "secondary-material.json", secondary)
    hm = dump(out_dir, "material.json", material)

    t1 = sum(1 for x in p1 if x["kind"] == "table")
    t2 = sum(1 for x in p2 if x["kind"] == "table")
    manifest = {
        "papers": [
            {**rec1, "sha256_primary_material": h1, "sha256_merged_index_entries": hm,
             "material_file": "primary-material.json", "paragraph_count": len(p1),
             "table_paragraph_count": t1,
             "input_file": str(src1) if src1 else None},
            {**rec2, "sha256_secondary_material": h2, "sha256_merged_index_entries": hm,
             "material_file": "secondary-material.json", "paragraph_count": len(p2),
             "table_paragraph_count": t2,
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
            {"doi": doi1, "title": rec1["title"], "paragraphs": len(p1), "table_paragraphs": t1,
             "input_file": str(src1) if src1 else None, "sha256_primary_material": h1},
            {"doi": doi2, "title": rec2["title"], "paragraphs": len(p2), "table_paragraphs": t2,
             "input_file": str(src2) if src2 else None, "sha256_secondary_material": h2},
        ],
        "material_sha256": hm,
        "warnings": warns,
        "files": ["corpus-manifest.json", "material.json", "primary-material.json",
                  "secondary-material.json"] + (["case.json", "task.md"] if not opts["no_case"] else []),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
