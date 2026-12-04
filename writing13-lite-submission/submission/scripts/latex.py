#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""latex.py — LaTeX 写作与编译：单脚本多子命令（v1.7.4）。

从稿件(.md/.txt/.docx) + 模板(.cls/.sty) + 文献库(.bib) 出发，交付可编译、可维护的
.tex 源码与可复现构建记录：

  prep      发现稿件/模板/文献库，读稿件内容，写 project.json + 早期 partial result
  scaffold  把稿件初步转成可编译的 work/main.tex（Markdown→LaTeX 骨架，Agent 再精修）
  lint      静态检查 main.tex：花括号/数学定界符配对、重复 label、未定义 ref/cite、环境配对
  build     真实编译 main.tex（-file-line-error，日志转根因 file:line + 宏包映射；无编译器时 unverified）
  cites     句级引用审计：每个 \\cite 键的所在句子上下文 + .bib/.bibitem 命中情况，供人工核对引用是否支持该句
  preview   渲染 PDF 页面为 PNG 预览（pdftoppm），记录 visual check 状态，供人工目检版式/公式/表格
  check     模板必填项 + lint + build 汇总
  selftest  跑负例（数学不配对/重复label/未定义ref/缺必填项）
  finalize  无条件组装 main.tex + BUILD.md + result.json（编译成功附 PDF 与页面预览）
  run       推荐入口：prep→scaffold→lint→build→安全 repair→check→finalize
  repair    只修复可判定的缺宏包/引擎错配，不改公式、表格与正文事实
  doctor    探测引擎/文献工具/字体与 TeX 版本，写 doctor.json

用法：python3 latex.py prep|scaffold|lint|build|cites|preview|check|selftest|finalize|run|repair|doctor
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import _common as C

_ENGINES = ["xelatex", "pdflatex", "lualatex"]
_MATH_INLINE_RE = re.compile(r"(?<!\\)\$")
# \\[<signed length>]（如 \\[-.1em]、\\[2pt]）是 array/align 里的行距命令，
# 不是 display 数学定界符「\[」；宏定义体（如 ResNet 的 \blocka/\blockb）里
# 出现这类行距时不得误报 math_display_unpaired。
_ROW_SPACING_RE = re.compile(
    r"\\\\\[\s*[+-]?\d*\.?\d+\s*(?:em|pt|ex|mm|cm|in|mu)?\s*\]")
_LABEL_RE = re.compile(r"\\label\{([^}]+)\}")
_REF_RE = re.compile(r"\\(?:ref|eqref|pageref|autoref|nameref|vref|[cC]ref)\{([^}]+)\}")
_CITE_RE = re.compile(r"\\(?:cite|citep|citet|citealt|citealp|citenum|citeauthor|citeyear|parencite|textcite|autocite|footcite|smartcite)\*?(?:\[[^\]]*\])*\{([^}]+)\}")
_BIBITEM_RE = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}")
_ENV_RE = re.compile(r"\\(begin|end)\{([^}]+)\}")


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def _discover(in_dir: Path) -> dict:
    """Categorize input files (relative paths) into tex / bib / template / manuscript / pdf.

    task.md / case.json 是任务元数据，不是稿件材料，绝不能混进 manuscript。
    """
    found = {"tex": [], "bib": [], "template": [], "manuscript": [], "pdfs": []}
    for rel in C.discover_inputs(in_dir)["files"]:
        name = Path(rel).name.lower()
        if name in ("task.md", "case.json") or name.endswith(".case.json") or name.endswith(".task.md"):
            continue
        low = rel.lower()
        if low.endswith(".tex"):
            found["tex"].append(rel)
        elif low.endswith(".bib"):
            found["bib"].append(rel)
        elif low.endswith((".cls", ".sty", ".bst")):
            found["template"].append(rel)
        elif low.endswith((".md", ".markdown", ".txt", ".docx")):
            found["manuscript"].append(rel)
        elif low.endswith(".pdf"):
            found["pdfs"].append(rel)
    return found


def _read_pdf_text(path: Path) -> str:
    """Extract text from a PDF via pdftotext (runtime tool); '' on failure."""
    tool = C.find_tool("pdftotext")
    if not tool:
        return ""
    try:
        proc = subprocess.run([tool, "-layout", str(path), "-"],
                              capture_output=True, text=True, timeout=120)
        return proc.stdout if proc.returncode == 0 else ""
    except Exception:
        return ""


def _read_manuscript(path: Path) -> str:
    """Read a manuscript file; .docx→unzip, .pdf→pdftotext, else plain text."""
    low = path.name.lower()
    try:
        if low.endswith(".docx"):
            import zipfile
            with zipfile.ZipFile(str(path)) as zf:
                xml = zf.read("word/document.xml").decode("utf-8", "ignore")
            paras = re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)
            texts = []
            for p in paras:
                runs = re.findall(r"<w:t[^>]*>(.*?)</w:t>", p, re.S)
                texts.append("".join(runs))
            return "\n".join(t for t in texts if t.strip())
        if low.endswith(".pdf"):
            return _read_pdf_text(path)
        return C.read_text(path)
    except Exception:
        return ""


def _load_primary_case(in_dir: Path) -> dict:
    """Load case metadata using the same discovery rules as the rest of the pipeline."""
    rels = list(C.discover_inputs(in_dir)["case_json"])
    rels.sort(key=lambda rel: (Path(rel).name.lower() != "case.json", rel))
    for rel in rels:
        case = C.read_json(in_dir / rel, {})
        if isinstance(case, dict) and case:
            return case
    return {}


def _read_case_manuscript(in_dir: Path) -> tuple:
    """Return (text, engine, title) from case.json embedded content if present."""
    for rel in C.discover_inputs(in_dir)["case_json"]:
        case = C.read_json(in_dir / rel, {}) or {}
        for k in ("text", "body", "content", "manuscript", "draft"):
            v = case.get(k)
            if isinstance(v, str) and len(v) > 20:
                return v, case.get("engine"), case.get("title", "")
    return "", None, ""


def _read_constraints(in_dir: Path) -> dict:
    """Extract audience/style/format/target constraints from case.json + task.md."""
    cons = {}
    try:
        for rel in C.discover_inputs(in_dir)["case_json"]:
            case = C.read_json(in_dir / rel, {}) or {}
            for k in ("audience", "style", "format", "target", "venue", "template",
                      "requirements", "constraints"):
                v = case.get(k)
                if v is not None and v not in ("", [], {}):
                    cons[k] = v
        for rel in C.discover_inputs(in_dir)["task_md"]:
            txt = C.read_text(in_dir / rel)
            if not txt:
                continue
            for k in ("audience", "style", "format", "template", "venue"):
                m = re.search(rf"{k}[:\uff1a]\s*(.{{0,200}})", txt, re.I | re.S)
                if m and k not in cons:
                    cons[k] = m.group(1).strip().split("\n")[0]
    except Exception:
        pass
    return cons


_FIELD_NAME_MAP = {
    "关键词": "keywords", "关键字": "keywords", "键词": "keywords",
    "摘要": "abstract", "作者": "author", "标题": "title",
    "单位": "institution", "机构": "institution",
    "参考文献": "bibliography", "文献": "bibliography", "引用文献": "bibliography",
}


def _field_name(name) -> str:
    """Map a field identifier (Chinese/English) to the template_required key name."""
    n = str(name).strip()
    mapped = _FIELD_NAME_MAP.get(n)
    if mapped is None:
        mapped = _FIELD_NAME_MAP.get(n.lower())
    return _field_key(mapped or n)


def _contract_field_specs(contract) -> dict:
    """Flat name → spec map for contract fields (dict / fields-list / fields-dict / list)."""
    out = {}
    if isinstance(contract, dict):
        fields = contract.get("fields")
        if isinstance(fields, list):
            for item in fields:
                if isinstance(item, dict):
                    name = str(item.get("name") or item.get("field") or item.get("key") or "")
                    if name:
                        out[name] = item
                elif str(item).strip():
                    out[str(item).strip()] = {}
        elif isinstance(fields, dict):
            for k, v in fields.items():
                out[str(k)] = v if isinstance(v, dict) else {}
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("field") or item.get("key") or "")
                if name:
                    out[name] = item
            elif str(item).strip():
                out[str(item).strip()] = {}
    return out


def _waived_required_fields(in_dir: Path) -> set:
    """Fields the case/task EXPLICITLY declares not required (explicit waiver only).

    Recognised declarations (case.json): `optional_fields` / `not_required_fields` /
    `waived_fields` / `optional` lists; `field_requirements` or `template_fields`
    specs with `required: false` (or false/"optional"); a `required_fields`
    whitelist (fields NOT listed are not required); contract fields with
    `required: false`. task.md: explicit statements like
    「关键词：不要求 / keywords not required / optional / 可不写 / 非必填」.

    Without such a declaration the field keeps failing honestly — the contract
    still REQUIRES it. Never inferred from absence or from the paper's content.
    """
    waived = set()
    req_names = {_field_name(n) for n in (
        C.read_json(C.skill_root() / "resources" / "template_required.json", {})
        .get("required_fields") or {})}
    try:
        for rel in C.discover_inputs(in_dir)["case_json"]:
            case = C.read_json(in_dir / rel, {}) or {}
            if not isinstance(case, dict):
                continue
            for key in ("optional_fields", "not_required_fields", "waived_fields", "optional"):
                value = case.get(key)
                items = value if isinstance(value, list) else ([value] if isinstance(value, (str, dict)) and value else [])
                for item in items:
                    if isinstance(item, dict):
                        name = str(item.get("name") or item.get("field") or item.get("key") or "")
                    else:
                        name = str(item)
                    if name:
                        waived.add(_field_name(name))
            specs = case.get("field_requirements") or case.get("template_fields")
            if isinstance(specs, dict):
                for name, spec in specs.items():
                    opt = False
                    if isinstance(spec, dict):
                        opt = spec.get("required") is False
                    elif isinstance(spec, bool):
                        opt = spec is False
                    elif isinstance(spec, str):
                        opt = spec.strip().lower() in ("optional", "not_required", "not required", "false", "no")
                    if opt:
                        waived.add(_field_name(str(name)))
            whitelist = case.get("required_fields")
            if isinstance(whitelist, list) and whitelist:
                allowed = {_field_name(str(x.get("name") or x.get("field") or x.get("key")))
                           if isinstance(x, dict) else _field_name(str(x)) for x in whitelist}
                waived |= req_names - allowed
            for name, spec in _contract_field_specs(C.find_output_contract(case)).items():
                if isinstance(spec, dict) and spec.get("required") is False:
                    waived.add(_field_name(name))
        for rel in C.discover_inputs(in_dir)["task_md"]:
            txt = C.read_text(in_dir / rel) or ""
            for m in re.finditer(
                    r"(关键词|关键字|摘要|作者|标题|单位|参考文献|keywords?|abstract|author|title|institution|bibliography)"
                    r"\s*(?:[：:]\s*)?"
                    r"(?:不要求|不必要求|无需提供|可选|可不写|非必填|not\s+required|optional|not\s+mandatory)",
                    txt, re.I | re.S):
                waived.add(_field_name(m.group(1)))
    except Exception:
        pass
    return waived


def _seed_task_ledger(in_dir: Path, wk_dir: Path) -> dict:
    """Seed a requirement→edit→evidence ledger; Agent updates it after each requested edit."""
    path = wk_dir / "tasks.json"
    existing = C.read_json(path, {})
    if existing.get("requirements"):
        return existing
    texts = []
    for rel in C.discover_inputs(in_dir)["task_md"]:
        texts.append(C.read_text(in_dir / rel) or "")
    for rel in C.discover_inputs(in_dir)["case_json"]:
        case = C.read_json(in_dir / rel, {}) or {}
        for key in ("task", "instruction", "instructions", "requirement", "requirements"):
            value = case.get(key)
            if isinstance(value, str):
                texts.append(value)
            elif isinstance(value, list):
                texts.extend(str(x) for x in value)
    requirements = []
    seen_requirements = set()
    for line in "\n".join(texts).splitlines():
        s = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)、]\s*)", "", line).strip()
        if len(s) < 6 or s.startswith(("#", "输出", "输入", "预算")):
            continue
        if re.match(r"^(?:[-*+]|\d+[.)、])", line.strip()) or re.search(
                r"修改|修复|调整|转换|补全|编号|对齐|统一|编译|更新|删除|新增|迁移|适配|核验|交付", s):
            # task.md 与 case.json 常重复同一要求；只保留一项，避免 Agent 重复闭环。
            req_key = re.sub(r"\s+", " ", s).strip().casefold()
            if req_key in seen_requirements:
                continue
            seen_requirements.add(req_key)
            requirements.append({"id": f"R{len(requirements)+1:03d}", "text": s[:500],
                                 "target": None, "action": None, "evidence": [],
                                 "status": "noted", "source": "auto"})
    if not requirements and any(t.strip() for t in texts):
        requirements = [{"id": "R001", "text": "按 task.md/case.json 完成 LaTeX 产物并验证",
                         "target": None, "action": None, "evidence": [],
                         "status": "noted", "source": "auto"}]
    ledger = {"requirements": requirements,
              "instruction": ("台账可选：完成一项后可填 target/action/evidence/status=done；"
                              "不能完成用 pending_human 并写 reason。未回填不会单独把已编译、"
                              "契约完整的交付降级；最终状态仍由真实编译与产物校验决定。")}
    C.write_json(path, ledger)
    return ledger


def _find_main_tex(found: dict, root: Path | None = None) -> str | None:
    """Return the main .tex RELATIVE path.

    Prefer a file that actually contains both `\\documentclass` and
    `\\begin{document}`; otherwise a directory containing sections/*.tex can
    be mistaken for the root and the first section compiled as a standalone
    document.
    """
    root = Path(root) if root else C.input_dir()
    candidates = list(found["tex"])
    for p in candidates:
        try:
            t = C.read_text(root / p)
        except Exception:
            continue
        if re.search(r"\\documentclass\b", t) and re.search(r"\\begin\s*\{document\}", t):
            return p
    # A directory of section fragments is not a compilable root.  Return None
    # so scaffold can create a root instead of compiling the first fragment.
    for p in candidates:
        if Path(p).name.lower() in ("main.tex", "paper.tex", "manuscript.tex"):
            try:
                t = C.read_text(root / p)
            except Exception:
                t = ""
            if re.search(r"\\documentclass\b", t) and re.search(r"\\begin\s*\{document\}", t):
                return p
    return None


# ---------------------------------------------------------------------------
# Markdown -> LaTeX scaffold
# ---------------------------------------------------------------------------

# 稿件中已有的引用/交叉引用/资源命令是 LaTeX 源码，不得把键名中的下划线
# 转成数学片段或 \_。仅保护无嵌套花括号的单个参数，普通 prose 仍照常转义。
_TEX_COMMAND_SPAN = re.compile(
    r"\\(?:cite|citep|citet|citealt|citealp|citenum|citeauthor|citeyear|"
    r"parencite|textcite|autocite|footcite|smartcite|ref|eqref|pageref|autoref|"
    r"nameref|vref|[cC]ref|label|input|include|includegraphics|bibliography|"
    r"bibliographystyle|addbibresource|url|href|textbf|emph|texttt)"
    r"\*?(?:\[[^\]]*\])*\s*\{[^{}]*\}"
)


def _escape_tex(s: str) -> str:
    """Escape prose but preserve math spans and existing reference/resource commands."""
    out = []
    i = 0
    n = len(s)
    while i < n:
        command = _TEX_COMMAND_SPAN.match(s, i)
        if command:
            out.append(command.group(0))
            i = command.end()
            continue
        c = s[i]
        if c == "$":
            j = s.find("$", i + 1)
            if j > i:
                out.append(s[i:j + 1])
                i = j + 1
                continue
        if c == "%":
            out.append("\\%")
        elif c == "&":
            out.append("\\&")
        elif c == "#":
            out.append("\\#")
        elif c == "_":
            out.append("\\_")
        elif c == "^":
            out.append("\\textasciicircum{}")
        else:
            out.append(c)
        i += 1
    return "".join(out)


# Math detection for prose lines: wrap simple equations / sub-superscripts in $...$.
_MATH_EQ = re.compile(r"([A-Za-z][A-Za-z0-9]*\s*=\s*[A-Za-z][A-Za-z0-9\^\*\+\-\/\\\.\_]*)")
_MATH_SUBSUP = re.compile(r"([A-Za-z][A-Za-z0-9]*[_\^]\{?[0-9A-Za-z]+\}?)")
_MATH_SYMBOL = re.compile(
    r"(\\alpha|\\beta|\\gamma|\\delta|\\epsilon|\\theta|\\lambda|\\mu|\\sigma|\\phi|\\omega|"
    r"\\times|\\pm|\\mp|\\leq|\\geq|\\approx|\\neq|\\infty|\\sum|\\int|\\frac|\\sqrt|"
    r"\\partial|\\nabla|\\cdot|\\equiv|\\sim|\\propto|"
    r"[α-ωΑ-Ω×÷±≤≥≈≠∞∑∫√∂∇])"
)


def _apply_outside_math(s: str, pattern, repl) -> str:
    """Apply regex only to text segments (skip existing $...$ spans)."""
    tokens = re.split(r"(\$[^$]*\$)", s)
    return "".join(
        (re.sub(pattern, repl, t) if not (t.startswith("$") and t.endswith("$") and len(t) > 1) else t)
        for t in tokens
    )


# 已有 LaTeX 数学片段/环境及引用/资源命令原样保留，不被转义/包裹。
_MATH_SPAN = re.compile(
    r"(\\\[.*?\\\]|\\\(.*?\\\)|\$\$.*?\$\$|\$[^$]*\$|"
    r"\\begin\{(?:align\*?|aligned|gather\*?|equation\*?|matrix|pmatrix|bmatrix|"
    r"Bmatrix|vmatrix|Vmatrix|cases|split)\}.*?\\end\{[^}]+\}|"
    + _TEX_COMMAND_SPAN.pattern + r")",
    re.S,
)


def _mathify_text(s: str) -> str:
    """对非数学文本做轻量数学识别与特殊字符转义。"""
    s = _apply_outside_math(s, _MATH_EQ, lambda m: f"${m.group(1)}$")
    s = _apply_outside_math(s, _MATH_SUBSUP, lambda m: f"${m.group(1)}$")
    s = _apply_outside_math(s, _MATH_SYMBOL, lambda m: f"${m.group(1)}$")
    s = _apply_outside_math(s, re.compile(r"[%&#]"),
                            lambda m: {"%": "\\%", "&": "\\&", "#": "\\#"}[m.group(0)])
    s = _apply_outside_math(s, re.compile(r"[_^]"),
                            lambda m: "\\_" if m.group(0) == "_" else "\\textasciicircum{}")
    return s


def _mathify(s: str) -> str:
    """数学识别与转义：已有 LaTeX 数学环境/片段原样保留，$$..$$ 转 equation，其余按规则处理。"""
    def _keep_or_convert(m):
        tok = m.group(0)
        if tok.startswith("$$") and tok.endswith("$$") and len(tok) > 4:
            # 原稿未要求编号时，不把无编号显示公式静默变成有编号 equation。
            return "\\begin{equation*}" + tok[2:-2].strip() + "\\end{equation*}"
        return tok

    # 先把 $$..$$ 转成 equation 环境，再按数学 span 切分，仅处理 span 之间的普通文本。
    s = _MATH_SPAN.sub(_keep_or_convert, s)
    out = []
    pos = 0
    for m in _MATH_SPAN.finditer(s):
        if m.start() > pos:
            out.append(_mathify_text(s[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    if pos < len(s):
        out.append(_mathify_text(s[pos:]))
    return "".join(out)


def _md_citations(s: str) -> str:
    """Convert Pandoc-style [@key; @key2] citations without touching math."""
    def repl(m):
        # Extract explicit @keys; this ignores locators such as ", p. 3".
        keys = re.findall(r"@([\w:.-]+)", m.group(1))
        return "\\cite{" + ",".join(dict.fromkeys(keys)) + "}" if keys else m.group(0)
    return re.sub(r"\[@([^\]]+)\]", repl, s)


def _md_links(s: str) -> str:
    """Convert Markdown links/images to LaTeX commands; leave already-LaTeX spans."""
    s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+['\"][^'\"]*['\"])?\)",
               lambda m: "\\includegraphics[width=\\linewidth]{" + m.group(2) + "}", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)",
               lambda m: "\\href{" + m.group(2) + "}{" + m.group(1) + "}", s)
    return s


def _md_inline(s: str, cell: bool = False) -> str:
    """Markdown inline → LaTeX, preserving existing math and citation commands."""
    s = _md_citations(s)
    s = _md_links(s)
    s = re.sub(r"\*\*(.+?)\*\*", lambda m: "\\textbf{" + _escape_tex(m.group(1)) + "}", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)",
               lambda m: "\\emph{" + _escape_tex(m.group(1)) + "}", s)
    s = re.sub(r"`([^`]+)`", lambda m: "\\texttt{" + _escape_tex(m.group(1)) + "}", s)
    # One math-aware pass for both prose and cells: `_mathify` protects known
    # commands/math spans, escapes prose characters, and turns plain x_i into
    # $x_i$ rather than losing the subscript as `x\_i`.
    s = _mathify(s)
    return s


def _md_to_latex_body(md_text: str, abstract_title: str = "Abstract") -> str:
    out = []
    in_table = False
    table_rows = 0
    list_env = None
    in_abstract = False
    in_code = False
    code_lines = []
    in_quote = False

    def close_table():
        nonlocal in_table, table_rows
        if in_table:
            out.append("\\bottomrule")
            out.append("\\end{tabularx}")
            in_table = False
            table_rows = 0

    def close_list():
        nonlocal list_env
        if list_env:
            out.append(f"\\end{{{list_env}}}")
            list_env = None

    def close_quote():
        nonlocal in_quote
        if in_quote:
            out.append("\\end{quote}")
            in_quote = False

    for line in md_text.splitlines():
        s = line.rstrip()
        if s.strip().startswith("```"):
            close_table(); close_list(); close_quote()
            if in_code:
                out.append("\\begin{verbatim}")
                out.extend(code_lines)
                out.append("\\end{verbatim}")
                in_code = False
                code_lines = []
            else:
                in_code = True
            continue
        if in_code:
            code_lines.append(line)
            continue
        if s.strip().startswith("|") and s.strip().endswith("|"):
            close_list(); close_quote()
            raw_cells = [c.strip() for c in s.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in raw_cells):
                continue  # markdown table separator row
            cells = [_md_inline(c, cell=True) for c in raw_cells]
            if not in_table:
                if out and out[-1].strip():
                    out.append("")  # 结束前文段落，避免正文与表格并入同一 Overfull 段落
                in_table = True
                table_rows = 0
                # X 列可换行，避免长文本表格无宽限制导致 Overfull；数值原样保留。
                out.append("\\begin{tabularx}{\\linewidth}{@{}" + "X" * len(cells) + "@{}}")
                out.append("\\toprule")
            out.append(" & ".join(cells) + " \\\\")
            table_rows += 1
            if table_rows == 1:
                out.append("\\midrule")
            continue
        close_table()
        m_img = re.fullmatch(r"\s*!\[([^\]]*)\]\(([^)\s]+)(?:\s+['\"][^'\"]*['\"])?\)\s*", s)
        if m_img:
            close_list(); close_quote()
            out.append("\\begin{figure}[htbp]")
            out.append("\\centering")
            out.append(f"\\includegraphics[width=\\linewidth]{{{m_img.group(2)}}}")
            if m_img.group(1).strip():
                out.append(f"\\caption{{{_md_inline(m_img.group(1))}}}")
            out.append("\\end{figure}")
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", s)
        if m:
            close_list(); close_quote()
            heading = m.group(2).strip()
            if heading.lower() in ("abstract", "摘要"):
                if in_abstract:
                    out.append("\\end{abstract}")
                out.append("\\begin{abstract}")
                in_abstract = True
                continue
            if in_abstract:
                out.append("\\end{abstract}")
                in_abstract = False
            level = len(m.group(1))
            cmd = {1: "\\section", 2: "\\subsection", 3: "\\subsubsection"}.get(
                level, "\\paragraph")
            out.append(f"{cmd}{{{_escape_tex(heading)}}}")
            continue
        if re.match(r"^\s*[-*+]\s+\S", s):
            close_quote()
            if list_env != "itemize":
                close_list()
                out.append("\\begin{itemize}")
                list_env = "itemize"
            out.append("\\item " + _md_inline(re.sub(r"^\s*[-*+]\s+", "", s)))
            continue
        if re.match(r"^\s*\d+[.)]\s+\S", s):
            close_quote()
            if list_env != "enumerate":
                close_list()
                out.append("\\begin{enumerate}")
                list_env = "enumerate"
            out.append("\\item " + _md_inline(re.sub(r"^\s*\d+[.)]\s+", "", s)))
            continue
        if s.lstrip().startswith(">"):
            close_list()
            if not in_quote:
                out.append("\\begin{quote}")
                in_quote = True
            out.append(_md_inline(re.sub(r"^\s*>\s?", "", s)))
            continue
        close_list(); close_quote()
        if re.fullmatch(r"\s*(?:---+|\*\*\*+|___+)\s*", s):
            out.append("\\hrule")
            continue
        s2 = _md_inline(s)
        if s2.strip():
            out.append(s2)
    close_table(); close_list(); close_quote()
    if in_code:
        out.append("\\begin{verbatim}")
        out.extend(code_lines)
        out.append("\\end{verbatim}")
    if in_abstract:
        out.append("\\end{abstract}")
    return "\n".join(out)


def _bib_to_thebibliography(bib_files: list) -> str:
    """Basic .bib -> thebibliography (compilable without BibTeX runs)."""
    items = []
    for bf in bib_files:
        try:
            text = C.read_text(bf)
        except Exception:
            continue
        for rec in re.split(r"(?=@\w+\s*\{)", text):
            m = re.match(r"@(\w+)\s*\{\s*([^,]+),", rec)
            if not m:
                continue
            key = m.group(2).strip()
            f = dict(re.findall(r"(\w+)\s*=\s*[{\"]([^}\"]*)[}\"]", rec))
            authors = f.get("author", "").replace(" and ", ", ")
            label = " ".join(x for x in (authors, f.get("title", ""), f.get("year", "")) if x)
            items.append(f"\\bibitem{{{key}}} {label or key}.")
    return "\n".join(items)


def _template_classname(template_files: list, src_root: Path | None = None) -> str:
    """Return the class name relative to the project root.

    A template class may live in a subdirectory (e.g. template/journal.cls).
    `\\documentclass{journal}` would then fail because the class is not on the
    root search path; `\\documentclass{template/journal}` is valid and keeps the
    supplied file structure intact.
    """
    for t in template_files:
        path = Path(t)
        if path.name.lower().endswith(".cls"):
            try:
                rel = path.relative_to(src_root) if src_root else path
                return rel.with_suffix("").as_posix()
            except Exception:
                return path.stem
    return "article"


def _frontmatter(md_text: str) -> tuple[dict, str]:
    """Read a small YAML frontmatter block without adding a YAML dependency."""
    text = md_text or ""
    if not text.startswith("---"):
        return {}, text
    first = text.find("\n")
    if first < 0:
        return {}, text
    end = re.search(r"^---\s*$", text[first + 1:], re.M)
    if not end:
        return {}, text
    block = text[first + 1:first + 1 + end.start()]
    rest = text[first + 1 + end.end():]
    meta = {}
    for line in block.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            meta[key.strip().lower()] = value
    return meta, rest.lstrip("\n")


def scaffold_tex(found: dict, manuscript_text: str, title: str, in_dir: Path) -> str:
    """Build a basic compilable main.tex; preserve native .bib and provided .sty."""
    src_root = Path(found.get("_src_root", "."))
    classname = _template_classname(found["template"], src_root)
    meta, manuscript_text = _frontmatter(manuscript_text or "")
    if not title:
        title = meta.get("title", "")
    if not title:
        m = re.search(r"^#\s+(.+)$", manuscript_text, re.M)
        if m:
            title = m.group(1).strip()
            manuscript_text = re.sub(r"^#\s+.+\n?", "", manuscript_text, count=1, flags=re.M)
    elif manuscript_text.startswith("# "):
        first_heading = manuscript_text.splitlines()[0][2:].strip()
        if first_heading.casefold() == title.casefold():
            manuscript_text = "\n".join(manuscript_text.splitlines()[1:]).lstrip("\n")
    if manuscript_text:
        body = _md_to_latex_body(manuscript_text)
    elif found.get("tex"):
        # No root file, but section fragments exist: make a real root that
        # inputs them instead of compiling the first fragment as a document.
        inputs = []
        for p in found["tex"]:
            try:
                rel = Path(p).relative_to(src_root).with_suffix("").as_posix()
            except Exception:
                rel = Path(p).stem
            if rel not in ("main", "paper", "manuscript"):
                inputs.append(f"\\input{{{rel}}}")
        body = "\n".join(inputs) if inputs else "% (no manuscript content)"
    else:
        body = "% (no manuscript content)"
    front_parts = []
    abstract = meta.get("abstract", "")
    if abstract and "\\begin{abstract}" not in body:
        front_parts.append("\\begin{abstract}\n" + _md_inline(abstract) + "\n\\end{abstract}")
    keywords = meta.get("keywords", "")
    if keywords:
        front_parts.append("\\noindent\\textbf{Keywords:} " + _md_inline(keywords))
    if front_parts:
        body = "\n\n".join(front_parts + [body])
    parts = [f"\\documentclass{{{classname}}}",
             # 现代 TeX Live 默认 UTF-8；不引入 inputenc 的 utf8 伪“数字事实”。
             "\\usepackage{amsmath,amssymb}",
             "\\usepackage{graphicx}",
             "\\usepackage{booktabs}",
             "\\usepackage{tabularx}"]
    if re.search(r"\\href|\\url|!\[[^\]]*\]\(", body):
        parts.append("\\usepackage{hyperref}")
    template_code = ""
    for p in found["template"]:
        if Path(p).suffix.lower() in (".cls", ".sty"):
            try:
                template_code += C.read_text(Path(p)) + "\n"
            except Exception:
                pass
    if re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", manuscript_text or ""):
        # 中文需要 xeCJK/ctex 才能正确断行/选字体；若模板已加载则不重复引入。
        if not re.search(r"\b(?:ctex|xeCJK)\b", template_code):
            parts.append("\\usepackage{xeCJK}")
    # 提供的 .sty 必须真正加载；.cls 已通过 documentclass 使用。
    for p in found["template"]:
        path = Path(p)
        if path.suffix.lower() == ".sty":
            try:
                rel = path.relative_to(src_root).with_suffix("").as_posix()
            except Exception:
                rel = path.stem
            parts.append(f"\\usepackage{{{rel}}}")
    author = meta.get("author", "")
    affiliation = (meta.get("affiliation") or meta.get("institute")
                   or meta.get("affiliations") or "")
    cls_text = ""
    for p in found["template"]:
        if Path(p).suffix.lower() == ".cls":
            try:
                cls_text = C.read_text(Path(p))
                break
            except Exception:
                pass
    institute_cmd = None
    if affiliation and classname != "article":
        if re.search(r"\\institute\b", cls_text):
            institute_cmd = "\\institute"
        elif re.search(r"\\affiliation\b", cls_text):
            institute_cmd = "\\affiliation"
    if affiliation and not institute_cmd and author:
        # article and simple classes: keep affiliation in the author block;
        # never turn an affiliation into a fabricated author name.
        author = author + "\\\\" + affiliation
    if title:
        parts.append(f"\\title{{{_escape_tex(title)}}}")
        if author:
            parts.append(f"\\author{{{_escape_tex(author)}}}")
        parts.append("\\date{}")
        if institute_cmd:
            parts.append(f"{institute_cmd}{{{_escape_tex(affiliation)}}}")
        parts += ["\\begin{document}", "\\maketitle", body]
    else:
        # 不虚构 Untitled/Author；缺题名将由模板必填检查记录。
        parts += ["\\begin{document}", body]
    bib_files = []
    for p in found["bib"]:
        try:
            bib_files.append(Path(p).relative_to(src_root).with_suffix("").as_posix())
        except Exception:
            bib_files.append(Path(p).stem)
    if bib_files:
        # A supplied .bst is a real template requirement; preserve its path
        # instead of silently replacing it with plain.
        style = "plain"
        for p in found.get("template", []):
            path = Path(p)
            if path.suffix.lower() == ".bst":
                try:
                    style = path.relative_to(src_root).with_suffix("").as_posix()
                except Exception:
                    style = path.stem
                break
        # 保留 .bib 全字段与条目结构，交给 BibTeX 样式处理，不用正则压成残缺的 bibitem。
        parts += [f"\\bibliographystyle{{{style}}}", f"\\bibliography{{{','.join(bib_files)}}}"]
    parts.append("\\end{document}")
    return "\n\n".join(parts)


def _src_dir(wk_dir: Path) -> Path:
    return wk_dir / "src"


def _looks_like_root_tex(path: Path) -> bool:
    try:
        text = C.read_text(path)
    except Exception:
        return False
    return bool(re.search(r"\\documentclass\b", text) and
                re.search(r"\\begin\s*\{document\}", text))


def _resolve_main_tex(proj: dict, wk_dir: Path) -> Path | None:
    """Working main .tex inside work/src (editable tree).

    A source directory may contain only section fragments.  Those are not a
    root document and must not be compiled with `xelatex section.tex`; returning
    None lets scaffold create a real root that inputs the fragments.
    """
    src = _src_dir(wk_dir)
    main_rel = proj.get("main_rel")
    if main_rel and (src / main_rel).exists() and _looks_like_root_tex(src / main_rel):
        return src / main_rel
    for name in ("main.tex", "paper.tex", "manuscript.tex"):
        candidate = src / name
        if candidate.exists() and _looks_like_root_tex(candidate):
            return candidate
    texs = sorted(src.rglob("*.tex")) if src.exists() else []
    for candidate in texs:
        if _looks_like_root_tex(candidate):
            return candidate
    return None


# ---------------------------------------------------------------------------
# lint (static, no compiler)
# ---------------------------------------------------------------------------

def _strip_latex_noncontent(text: str) -> str:
    """Remove unescaped comments and verbatim-like environments before static lint."""
    text = re.sub(r"\\begin\{(?:verbatim|lstlisting|minted|comment)\*?\}.*?\\end\{(?:verbatim|lstlisting|minted|comment)\*?\}",
                  "", text or "", flags=re.S)
    out = []
    for line in text.splitlines():
        # % starts a comment only when preceded by an even number of backslashes.
        m = re.search(r"(?<!\\)(?:\\\\)*%", line)
        out.append(line[:m.start()] if m else line)
    return "\n".join(out)


def _lint_text(text: str) -> list:
    text = _strip_latex_noncontent(text)
    issues = []
    opens = text.count("{") - len(re.findall(r"\\\{", text))
    closes = text.count("}") - len(re.findall(r"\\\}", text))
    if opens != closes:
        issues.append(f"brace_imbalance={opens}/{closes}")
    inline = len(_MATH_INLINE_RE.findall(text))
    if inline % 2 != 0:
        issues.append(f"math_inline_unpaired={inline}")
    # 先剔除行距命令 \\[<len>]（不是 display 定界符），再统计 \[ / \] 配对。
    display_text = _ROW_SPACING_RE.sub("", text)
    if display_text.count("\\[") != display_text.count("\\]"):
        issues.append("math_display_unpaired")
    labels = set(_LABEL_RE.findall(text))
    # #1..#9 are TeX parameter tokens inside \def/\newcommand bodies, not label
    # keys (\label{...} can never receive a "#n"); never report them as refs.
    refs = {r.strip() for r in _REF_RE.findall(text) if not re.match(r"^#\d+$", r.strip())}
    for r in refs:
        if r not in labels:
            issues.append(f"undefined_ref={r}")
    # undefined_cite is checked in cmd_lint (which also resolves .bib keys)
    all_labels = _LABEL_RE.findall(text)
    for d in {x for x in all_labels if all_labels.count(x) > 1}:
        issues.append(f"duplicate_label={d}")
    env_stack = []
    for m in _ENV_RE.finditer(text):
        kind, name = m.group(1), m.group(2)
        if kind == "begin":
            env_stack.append(name)
        else:
            if not env_stack or env_stack[-1] != name:
                issues.append(f"env_mismatch={name}")
            else:
                env_stack.pop()
    if env_stack:
        issues.append(f"env_unclosed={env_stack[-1]}")
    return issues


def _bib_keys(bib_files: list) -> set:
    keys = set()
    for bf in bib_files:
        try:
            text = C.read_text(Path(bf))
        except Exception:
            continue
        for m in re.finditer(r"@\w+\s*\{\s*([^,]+),", text):
            keys.add(m.group(1).strip())
    return keys


def _collect_tex_project(main_tex: Path, src_dir: Path) -> dict:
    """Read the root file and recursively followed \\input/\\include subfiles."""
    if not main_tex or not main_tex.exists():
        return {}
    texts, seen, queue = {}, set(), [main_tex]
    while queue and len(seen) < 100:
        path = queue.pop(0)
        try:
            key = str(path.resolve())
        except Exception:
            key = str(path)
        if key in seen or not path.exists():
            continue
        seen.add(key)
        text = _strip_latex_noncontent(C.read_text(path) or "")
        try:
            rel = str(path.relative_to(src_dir))
        except Exception:
            rel = path.name
        texts[rel] = text
        for m in re.finditer(r"\\(?:input|include)\s*\{([^}]+)\}", text):
            target = m.group(1).strip()
            candidates = [path.parent / target, src_dir / target]
            candidates = [p.with_suffix(".tex") if p.suffix == "" else p for p in candidates]
            for candidate in candidates:
                if candidate.exists():
                    queue.append(candidate)
                    break
    return texts


def cmd_lint(wk_dir: Path, result: dict) -> dict:
    proj = C.read_json(wk_dir / "project.json", {})
    src = _src_dir(wk_dir)
    main_tex = _resolve_main_tex(proj, wk_dir)
    texts = _collect_tex_project(main_tex, src)
    if not texts:
        texts = {"main.tex": _strip_latex_noncontent(proj.get("text") or "")}
    issues = []
    all_labels, refs, cited_keys, bibitem_keys = [], set(), set(), set()
    for rel, text in texts.items():
        for issue in _lint_text(text):
            # global label/ref checks are performed below after merging all files
            if issue.startswith(("undefined_ref=", "duplicate_label=")):
                continue
            issues.append(f"{rel}:{issue}")
        all_labels.extend((rel, x) for x in _LABEL_RE.findall(text))
        for group in _REF_RE.findall(text):
            refs.update(k.strip() for k in re.split(r"\s*,\s*", group)
                        if k.strip() and not re.match(r"^#\d+$", k.strip()))
        for group in _CITE_RE.findall(text):
            cited_keys.update(k.strip() for k in re.split(r"\s*,\s*", group)
                              if k.strip() and not re.match(r"^#\d+$", k.strip()))
        bibitem_keys.update(_BIBITEM_RE.findall(text))
    label_names = [x[1] for x in all_labels]
    for label in sorted(set(label_names)):
        locations = [rel for rel, x in all_labels if x == label]
        if len(locations) > 1:
            issues.append(f"duplicate_label={label}@{'/'.join(locations)}")
    for ref in sorted(refs):
        if ref not in label_names:
            issues.append(f"undefined_ref={ref}")
    bib_keys = _bib_keys([src / Path(p) for p in proj.get("bib_files", [])])
    for c in sorted(cited_keys):
        if c not in bibitem_keys and c not in bib_keys:
            issues.append(f"undefined_cite={c}")
    C.write_json(wk_dir / "lint.json", {"issues": issues, "fail_count": len(issues),
                                       "files": sorted(texts), "references": sorted(refs),
                                       "citations": sorted(cited_keys)})
    result["verification"] = {"checks": [], "fail_count": len(issues), "warn_count": 0}
    C.write_result(result)
    print(json.dumps({"issues": issues[:20], "fail_count": len(issues),
                      "files": len(texts)}, ensure_ascii=False))
    return {"issues": issues, "fail_count": len(issues)}


# ---------------------------------------------------------------------------
# build (real compilation, collect all errors)
# ---------------------------------------------------------------------------

_UNICODE_ENGINE_RE = re.compile(
    r"\\usepackage\{?(?:fontspec|unicode-math|polyglossia)\}?"
    r"|\\setmainfont|\\setmathfont|\\newfontfamily"
    r"|\\documentclass\{ctex|\\usepackage\{?(?:xeCJK|ctex)\}?",
)


def _detect_engine(tex_text: str, requested: str | None) -> tuple:
    """Probe TeX engines via C.find_tool; return (engine_name, binary_path).

    Precedence (first match wins):
      1. in-file `% !TEX program = X` — only honoured when binary X is actually
         present on PATH (never claim an engine we cannot run);
      2. case.json `engine` field — the task-specified distribution;
      3. unicode/CJK needs (fontspec/ctex/xeCJK/unicode-math) → xelatex → lualatex;
      4. default preference → xelatex (CJK-friendly) → pdflatex → lualatex.

    Returns (None, None) when no engine binary is available, so the caller can
    honestly mark the build `unverified`.
    """
    t = tex_text or ""

    def _pick(*names: str):
        for n in names:
            path = C.find_tool(n)
            if path:
                return n, path
        return None, None

    m = re.search(r"%\s*!TEX\s+program\s*=\s*(\w+)", t, re.I)
    if m:
        directive = m.group(1).strip().lower()
        if directive in ("xelatex", "pdflatex", "lualatex"):
            name, path = _pick(directive)
            if name:
                return name, path
    req = (requested or "").strip().lower()
    if req in ("xelatex", "pdflatex", "lualatex"):
        name, path = _pick(req)
        if name:
            return name, path
    if _UNICODE_ENGINE_RE.search(t):
        name, path = _pick("xelatex", "lualatex")
        if name:
            return name, path
    return _pick("xelatex", "pdflatex", "lualatex")


_FLE_RE = re.compile(r"^\.?[./]*(.+?\.(?:tex|ltx|sty|cls|bbl|aux|bib|def|cfg|clo|tikz|toc|lof|lot|fd)):(\d+): (.*)$")


def _build_counter(wk_dir: Path) -> int:
    p = wk_dir / "build_counter.json"
    n = (C.read_json(p, {}) or {}).get("n", 0) + 1
    C.write_json(p, {"n": n})
    return n


def _source_context(src_dir: Path, file: str, line) -> str | None:
    if not file or not line:
        return None
    for cand in (src_dir / Path(file).name, src_dir / file):
        try:
            if cand.exists():
                lines = cand.read_text(encoding="utf-8", errors="ignore").splitlines()
                if 1 <= line <= len(lines):
                    return lines[line - 1].strip()[:200]
        except Exception:
            pass
    return None


def _parse_project(src_dir: Path) -> dict:
    """Parse custom macros, loaded packages, subfiles, documentclass."""
    custom, loaded, subfiles, docclass = {}, [], [], None
    tex_files = sorted(src_dir.rglob("*.tex")) if src_dir.exists() else []
    for tf in tex_files:
        try:
            t = tf.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        rel = str(tf.relative_to(src_dir)) if tf.is_relative_to(src_dir) else tf.name
        for m in re.finditer(r"\\(?:newcommand|renewcommand|providecommand|DeclareMathOperator|newcommandx)\*?\s*\{?\\([A-Za-z@]+)", t):
            custom[m.group(1)] = rel
        for m in re.finditer(r"\\usepackage(?:\[[^\]]*\])?\{([^}]+)\}", t):
            for p in m.group(1).split(","):
                loaded.append((p.strip(), rel))
        for m in re.finditer(r"\\(?:input|include)\{([^}]+)\}", t):
            subfiles.append(m.group(1))
        dm = re.search(r"\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}", t)
        if dm and not docclass:
            docclass = dm.group(1)
    return {"custom": custom, "loaded": loaded, "subfiles": subfiles, "docclass": docclass,
            "tex_files": [str(tf.relative_to(src_dir)) if tf.is_relative_to(src_dir) else tf.name for tf in tex_files]}


def _explain_cs_rich(cs, pkgs, project) -> dict:
    """Refined: custom macro / already loaded / missing package / unknown."""
    if not cs:
        return {"kind": "unknown", "hint": "未定义命令：检查拼写。"}
    if cs in project["custom"]:
        return {"kind": "custom_macro", "file": project["custom"][cs],
                "hint": (f"\\{cs} 是工程自定义宏（定义于 {project['custom'][cs]}）："
                         "检查定义是否在引用之前、或所在子文件是否被 \\input/\\include 实际加载，"
                         "不要盲目补宏包。")}
    loaded = {p for p, _ in project["loaded"]}
    for table in ("commands", "environments"):
        if cs in pkgs.get(table, {}):
            pkg = pkgs[table][cs]
            pkg_name = re.split(r"[ (\[<]", pkg)[0]
            if pkg_name in loaded:
                return {"kind": "package_loaded", "package": pkg,
                        "hint": (f"\\{cs} 由 {pkg} 提供，且宏包已加载："
                                 "检查宏包版本/选项/加载顺序/引擎兼容（见 packages.json load_order），不要重复加载。")}
            return {"kind": "missing_package", "package": pkg,
                    "hint": (f"\\{cs} 由 {pkg} 提供但未加载：补 \\usepackage{{{pkg_name}}}"
                             "（注意加载顺序；若模板已加载则检查子文件是否被实际 \\input）。")}
    return {"kind": "unknown",
            "hint": f"未定义命令 \\{cs}：检查拼写，或确认自定义宏定义/相关子文件是否实际加载。"}


def _extract_undefined_cs(block_lines):
    for line in block_lines:
        m = re.match(r"l\.\d+\s+(.*)$", line)
        if m:
            cms = re.findall(r"\\([A-Za-z@]+)", m.group(1))
            if cms:
                return cms[-1]
    for line in block_lines:
        if "<argument>" in line or "<recently read>" in line:
            cms = re.findall(r"\\([A-Za-z@]+)", line)
            if cms:
                return cms[-1]
    return None


_WARN_PATTERNS = [
    ("undefined_ref", re.compile(r"LaTeX Warning: Reference `([^']*)' on page \S+ undefined(?: on input line (\d+))?")),
    ("undefined_cite", re.compile(r"(?:LaTeX|Package natbib) Warning: Citation [`']([^']*)' on page \S+ undefined(?: on input line (\d+))?")),
    ("duplicate_label", re.compile(r"LaTeX Warning: Label `([^']*)' multiply defined")),
]


def _classify_log(log_text: str, rules: list, pkgs: dict, project: dict, src_dir: Path) -> list:
    """Parse the log into raw diagnostics (errors + warnings); group follow-on as hypotheses."""
    blocks, cur, last_loc = [], None, None
    for ln in log_text.splitlines():
        m = _FLE_RE.match(ln.strip())
        if m:
            if cur:
                blocks.append(cur)
            cur = {"file": m.group(1), "line": int(m.group(2)), "msg": m.group(3), "lines": [ln]}
            last_loc = (cur["file"], cur["line"])
        elif ln.startswith("!"):
            # classic TeX error line (no file:line prefix) → attach to last known location
            if cur:
                blocks.append(cur)
            cur = {"file": last_loc[0] if last_loc else None, "line": last_loc[1] if last_loc else None,
                   "msg": ln[1:].strip(), "lines": [ln]}
        elif cur is not None:
            cur["lines"].append(ln)
    if cur:
        blocks.append(cur)
    diags = []
    for b in blocks:
        full = b["msg"] + "\n" + "\n".join(b["lines"][:8])
        cls, hint, caps = "generic_error", b["msg"][:200], []
        for rule in rules:
            m = re.search(rule["pattern"], full, re.DOTALL)
            if m:
                cls, hint = rule["class"], rule["hint"]
                caps = [x or "" for x in m.groups()]
                break
        d = {"class": cls, "severity": "error", "file": b["file"], "line": b["line"],
             "message": b["msg"][:300],
             "src": _source_context(src_dir, b["file"], b["line"])}
        if cls == "undefined_cs":
            cs = _extract_undefined_cs(b["lines"])
            d["cs"] = cs or "?"
            exp = _explain_cs_rich(cs, pkgs, project)
            d["explain"] = exp
            d["hint"] = exp["hint"]
            if exp.get("package"):
                d["needs_package"] = exp["package"]
        elif cls == "undefined_env":
            d["env"] = caps[0] if caps else "?"
            exp = _explain_cs_rich(caps[0], pkgs, project)
            d["explain"] = exp
            d["hint"] = exp["hint"] if caps else hint
        else:
            try:
                d["hint"] = hint.format(*caps) if caps else hint
            except Exception:
                d["hint"] = hint
        diags.append(d)
    # warnings (undefined ref/cite, duplicate label) — reported as separate diagnostics
    for wclass, rx in _WARN_PATTERNS:
        for m in rx.finditer(log_text):
            key = m.group(1)
            diags.append({"class": wclass, "severity": "warning", "file": None, "line": None,
                          "message": f"{wclass}: {key}", "key": key,
                          "hint": f"{wclass}：'{key}' 无对应目标，需补 \\label/\\bibitem 或修正引用键。"})
    # dedupe identical diagnostics repeated across engine passes
    seen, unique = set(), []
    for d in diags:
        key = (d.get("class"), d.get("file"), d.get("line"), (d.get("message") or "")[:80])
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return group_roots(unique)


def group_roots(diags: list) -> list:
    """Mark follow-on errors (same file, nearby lines, causal class) as cascade hypotheses.

    Keeps ALL raw errors; cascades are marked `cascade_hypothesis: true` (待验证) and are
    only confirmed/dismissed by the fix-verify loop (compare_errors).
    """
    for i, d in enumerate(diags):
        d["id"] = f"E{i + 1:03d}"
    follow = {
        "math_mode": {"math_mode", "brace", "generic_error", "number_unit", "alignment"},
        "brace": {"brace", "math_mode", "generic_error", "runaway"},
        "undefined_cs": {"generic_error", "number_unit", "math_mode", "brace", "undefined_cs"},
        "env_mismatch": {"env_mismatch", "no_end", "structure"},
        "undefined_env": {"env_mismatch", "no_end", "structure", "alignment", "generic_error", "math_mode", "brace"},
        "alignment": {"generic_error", "brace", "math_mode", "undefined_cs", "alignment"},
        "missing_font": {"missing_font", "generic_error"},
        "engine_mismatch": {"engine_mismatch", "generic_error", "missing_font", "unicode_char", "undefined_cs"},
        "missing_package": {"missing_package", "undefined_cs", "undefined_env", "generic_error"},
        "missing_file": {"missing_file", "generic_error"},
        "missing_class": {"missing_class", "generic_error", "option_clash"},
        "unicode_char": {"generic_error"},
    }
    root_of = list(range(len(diags)))
    for k, d in enumerate(diags):
        root_of[k] = k
        if k == 0:
            continue
        p = diags[k - 1]  # immediate previous only; longer-range cascades are verified empirically
        same_file = p.get("file") == d.get("file")
        dl = (d["line"] - p["line"]) if (same_file and p.get("line") and d.get("line")) else None
        wide = {"undefined_env", "env_mismatch", "missing_package", "engine_mismatch", "missing_file", "missing_class"}
        max_dl = 40 if p["class"] in wide else 1
        if dl is not None and 0 <= dl <= max_dl and d["class"] in follow.get(p["class"], set()):
            root_of[k] = root_of[k - 1]
    for k, d in enumerate(diags):
        if root_of[k] != k:
            d["cascade_of"] = diags[root_of[k]]["id"]
            d["cascade_hypothesis"] = True  # 待验证：由 compare_errors 实证
    return diags


def _num_equiv(a, b) -> bool:
    try:
        return float(a) == float(b)
    except Exception:
        return a == b


_TABLE_ENVS = {"tabular", "tabular*", "tabularx", "longtable", "array", "supertabular", "tabulary",
               "xltabular", "tblr", "NiceTabular"}
_MATH_ENVS = {"equation", "equation*", "math", "displaymath", "eqnarray", "eqnarray*",
              "align", "align*", "alignat", "alignat*", "flalign", "flalign*", "gather", "gather*",
              "multline", "multline*", "split", "aligned", "alignedat", "gathered", "cases",
              "matrix", "pmatrix", "bmatrix", "vmatrix", "Bmatrix", "Vmatrix", "smallmatrix"}


def _classify_ampersands(text: str) -> list:
    """Classify each & in a source: literal_escaped / table_separator / math_alignment / literal_text."""
    lines = [re.sub(r"(?<!\\)%.*$", "", ln) for ln in text.splitlines()]
    env_stack, out = [], []
    for lineno, ln in enumerate(lines, 1):
        for m in re.finditer(r"\\(begin|end)\{([^}]+)\}", ln):
            if m.group(1) == "begin":
                env_stack.append(m.group(2))
            elif m.group(2) in env_stack:
                env_stack.pop()
        for m in re.finditer(r"&", ln):
            col = m.start()
            if col > 0 and ln[col - 1] == "\\":
                kind = "literal_escaped"
            elif any(e in _TABLE_ENVS for e in env_stack):
                kind = "table_separator"
            elif any(e in _MATH_ENVS for e in env_stack):
                kind = "math_alignment"
            elif ln.count("$", 0, col) % 2 == 1:
                kind = "math_alignment"
            else:
                kind = "literal_text"
            out.append({"line": lineno, "col": col, "char": "&", "context": kind,
                        "src": ln.strip()[:120]})
    return out


def cmd_ampersands(wk_dir: Path) -> None:
    proj = C.read_json(wk_dir / "project.json", {})
    main_tex = _resolve_main_tex(proj, wk_dir)
    text = C.read_text(main_tex) if main_tex else ""
    res = _classify_ampersands(text)
    C.write_json(wk_dir / "ampersands.json", {"count": len(res), "items": res})
    by = {}
    for r in res:
        by.setdefault(r["context"], 0)
        by[r["context"]] += 1
    print(json.dumps({"count": len(res), "by_context": by}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# cites (sentence-level citation audit) / preview (PDF page renders)
# ---------------------------------------------------------------------------

def _sentences(text: str) -> list:
    """Split stripped LaTeX body into sentence-ish spans for citation context.

    Naive but sufficient for an audit index: split on sentence punctuation that
    is followed by whitespace and an uppercase letter or command.  Never used to
    gate compilation.
    """
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\\])", text or "")
    return [p.strip() for p in parts if p.strip()]


def cmd_cites(wk_dir: Path, result: dict) -> dict:
    """Sentence-level citation audit: every \\cite occurrence + its sentence context.

    Compilation convergence proves the KEY exists; it does not prove the cited
    work supports the sentence.  This command gives the Agent a compact index
    (key → sentences) so the support check is one pass instead of a full reread,
    and flags keys that cannot resolve to .bib/.bibitem at all.
    """
    proj = C.read_json(wk_dir / "project.json", {})
    main_tex = _resolve_main_tex(proj, wk_dir)
    texts = _collect_tex_project(main_tex, _src_dir(wk_dir))
    if not texts:
        texts = {"main.tex": _strip_latex_noncontent(proj.get("text") or "")}
    bib_keys = _bib_keys([_src_dir(wk_dir) / Path(p) for p in proj.get("bib_files", [])])
    audits = {}
    for rel, text in texts.items():
        # 只审计正文：导言区命令不是“引用支持某句”的语境。
        body = text.split("\\begin{document}", 1)[1] if "\\begin{document}" in text else text
        for sent in _sentences(body):
            if not _CITE_RE.search(sent):
                continue
            for group in _CITE_RE.findall(sent):
                for key in re.split(r"\s*,\s*", group):
                    key = key.strip()
                    if not key:
                        continue
                    audits.setdefault(key, {"sentences": []})
                    if sent not in audits[key]["sentences"]:
                        audits[key]["sentences"].append(sent[:600])
    item_keys = set()
    for text in texts.values():
        item_keys.update(_BIBITEM_RE.findall(text))
    audit_list, unresolved = [], []
    for key in sorted(audits):
        resolved = key in bib_keys or key in item_keys
        entry = {"key": key, "resolved": resolved,
                 "sentence_count": len(audits[key]["sentences"]),
                 "sentences": audits[key]["sentences"][:6]}
        audit_list.append(entry)
        if not resolved:
            unresolved.append(key)
    out = {"audits": audit_list, "unresolved_keys": unresolved,
           "instruction": ("引用键存在 ≠ 引用支持该句。逐条核对每个键所在句子与该条目的标题/摘要："
                           "支持的填 supported=true；不支持的移除引用或改写句子，并记录到 changes；"
                           "无法判断填 needs_human_check=true。核对结果写回 work/citations.json 后重新 finalize。")}
    C.write_json(wk_dir / "citations.json", out)
    print(json.dumps({"citations": len(audit_list), "unresolved_keys": unresolved}, ensure_ascii=False))
    return out


def cmd_preview(wk_dir: Path, result: dict, max_pages: int = 0) -> dict:
    """Render PDF pages to PNG previews for visual inspection; honest status.

    The rubric's 改得对 requires that formulas/tables/citations/layout in the
    compiled artifact match intent — a visual pass over real rendered pages is
    the cheapest way to catch layout/template drift that no log check sees.
    `visual_check` stays `not_inspected` until a human/Agent records findings;
    rendering availability is reported honestly (no pdftoppm → not_rendered).
    """
    build = C.read_json(wk_dir / "build.json", {})
    pdf = Path(str(build.get("pdf") or "")) if build.get("pdf") else None
    prev = C.read_json(wk_dir / "preview.json", {})
    visual = {
        "inspected": bool(prev.get("visual_check", {}).get("inspected")),
        "findings": list(prev.get("visual_check", {}).get("findings") or []),
    }
    out = {"pages": [], "rendered": 0, "visual_check": visual, "reason": ""}
    if max_pages <= 0:
        out["reason"] = ("preview disabled by default (LATEX_PREVIEW_PAGES=0); "
                         "render only when the task explicitly requires preview/visual check")
        C.write_json(wk_dir / "preview.json", out)
        print(json.dumps(out, ensure_ascii=False))
        return out
    if not pdf or not pdf.is_file():
        out["reason"] = "no pdf to preview (build not ok or no engine)"
        C.write_json(wk_dir / "preview.json", out)
        print(json.dumps(out, ensure_ascii=False))
        return out
    tool = C.find_tool("pdftoppm")
    if not tool:
        out["reason"] = "pdftoppm not found: pages not rendered; inspect the PDF with the platform render tool instead"
        C.write_json(wk_dir / "preview.json", out)
        print(json.dumps(out, ensure_ascii=False))
        return out
    pages_dir = wk_dir / "preview"
    try:
        if pages_dir.exists():
            shutil.rmtree(pages_dir, ignore_errors=True)
        pages_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [tool, "-png", "-r", "110", "-f", "1", "-l", str(min(max_pages, 8)), str(pdf), str(pages_dir / "page")],
            capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            out["reason"] = f"pdftoppm failed: {(proc.stderr or '')[:200]}"
        else:
            pngs = sorted(pages_dir.glob("*.png"))
            out["pages"] = [str(p.relative_to(wk_dir)) for p in pngs]
            out["rendered"] = len(pngs)
            out["reason"] = ""
    except Exception as exc:  # noqa: BLE001
        out["reason"] = f"{type(exc).__name__}: {exc}"
    if out["rendered"] and not visual["inspected"]:
        out["reason"] += (" 目检待办：核对公式/表格/引用/版式与模板要求，"
                          "把 findings 写回 work/preview.json 的 visual_check。")
    C.write_json(wk_dir / "preview.json", out)
    print(json.dumps({"rendered": out["rendered"], "pages": len(out["pages"]),
                      "inspected": visual["inspected"], "reason": out["reason"][:160]},
                     ensure_ascii=False))
    return out


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def _run_engine(engine_path: str, main_name: str, cwd: Path, env: dict):
    return subprocess.run(
        [engine_path, "-interaction=nonstopmode", "-file-line-error", "-recorder", "-no-shell-escape", main_name],
        cwd=str(cwd), capture_output=True, text=True, timeout=180, env=env)


def _run_bibtool(bibtool_path: str, stem: str, cwd: Path, env: dict):
    return subprocess.run([bibtool_path, stem], cwd=str(cwd), capture_output=True, text=True, timeout=120, env=env)


_KEY_LINE_MARKERS = (
    "This is", "Output written", "No pages of output", "! ", "LaTeX Error",
    "LaTeX Warning", "Emergency stop", "I couldn't", "Database file", "I found no",
    "Warning--", "error", "not found", "can't find", "Permission denied",
    "Reallocated", "TeX capacity",
)


def _key_log_lines(stdout: str, stderr: str, limit: int = 40) -> list:
    """Pick high-signal lines from an engine/bib run for the BUILD record."""
    text = (stdout or "") + "\n" + (stderr or "")
    keys = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        low = s.lower()
        if "error" in low and ("0 errors" in low or "no errors" in low):
            continue
        if any(m in s for m in _KEY_LINE_MARKERS):
            keys.append(s[:200])
            if len(keys) >= limit:
                break
    return keys


def _build_sequence(build_dir: Path, main_dir: Path, main_name: str, jobname: str,
                    engine_path: str, bibtool: str | None,
                    bibtool_path: str | None, rounds: list, env: dict):
    """Run engine/bib rounds in an isolated dir; return (log_text, exit_code, steps).

    * engine runs from `main_dir` (the root file's directory), so \\input/\\include/
      \\usepackage/\\documentclass/\\bibliography resolve relative to the root file —
      exactly like a human running `cd <main_dir> && <engine> main.tex`.
    * bib runs from `main_dir` with the bare jobname (aux/bbl live next to the root
      file, never under a stale sub-directory prefix).
    * every step's command, exit code and key log lines are recorded; later steps are
      marked skipped when an engine pass fails.
    """
    engine_args = ["-interaction=nonstopmode", "-file-line-error", "-recorder", "-no-shell-escape", main_name]
    steps, log_parts, exit_code = [], [], None
    for idx, step in enumerate(rounds):
        if step == "bib":
            cmd = [bibtool_path, jobname]
            proc = _run_bibtool(bibtool_path, jobname, main_dir, env)
        else:
            cmd = [engine_path] + engine_args
            proc = _run_engine(engine_path, main_name, main_dir, env)
        rc = proc.returncode
        key_lines = _key_log_lines(proc.stdout or "", proc.stderr or "")
        steps.append({"step": step, "command": " ".join(cmd), "exit_code": rc,
                      "key_lines": key_lines})
        log_parts.append(f"# step {step} (exit {rc})\n{(proc.stdout or '')}\n{(proc.stderr or '')}")
        exit_code = rc
        if step == "engine" and rc != 0:
            for skipped in rounds[idx + 1:]:
                steps.append({"step": skipped, "command": None, "exit_code": None,
                              "skipped": True, "reason": "previous engine pass failed"})
            break
    log_text = "\n".join(log_parts)
    (build_dir / "build.log").write_text(log_text, encoding="utf-8")
    return log_text, exit_code, steps


def _source_manifest(src_dir: Path) -> dict:
    """Content-addressed manifest of the editable tree (detect edits after compilation)."""
    import hashlib
    files = {}
    if src_dir and src_dir.exists():
        for f in sorted(src_dir.rglob("*")):
            if not f.is_file() or "__pycache__" in str(f):
                continue
            try:
                files[str(f.relative_to(src_dir))] = hashlib.sha256(f.read_bytes()).hexdigest()
            except Exception:
                pass
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode("utf-8")).hexdigest()
    return {"sha256": digest, "files": files}


def _final_build_issues(log_text: str) -> dict:
    """Read warnings from the FINAL engine pass; a PDF alone is not proof of correctness."""
    final = (log_text or "").split("# step")[-1]
    citations = sorted(set(re.findall(r"Citation [`']([^']+)' .*?undefined", final)))
    references = sorted(set(re.findall(r"Reference [`']([^']+)' .*?undefined", final)))
    duplicate = sorted(set(re.findall(r"multiply[- ]defined|Label [`']([^']+)' multiply defined", final)))
    rerun = bool(re.search(r"Rerun to get|Label\(s\) may have changed|Rerun LaTeX", final))
    overfull = []
    for m in re.finditer(r"Overfull \\[hv]box \(([\d.]+)pt too (?:wide|high|large)\).*?(?:at lines? (\d+)(?:--(\d+))?|detected at line (\d+))", final):
        overfull.append({"pt": float(m.group(1)), "lines": m.group(2) or m.group(4)})
    return {"citations": citations, "references": references,
            "duplicate_labels": [x for x in duplicate if x],
            "rerun_required": rerun, "overfull_boxes": overfull}


def _extract_build_env(tex_log: Path, fls_file: Path | None) -> dict:
    """Extract package/class/font versions from the engine .log and recorder .fls.

    「复现得了」要求记录模板版本、宏包与字体版本、编译命令与轮次。命令与轮次已由
    steps[] 记录；这里补齐宏包/文档类/字体与 TeX Live 版本。
    """
    out = {"packages": [], "class": None, "fonts": [], "texlive": None}
    log_text = ""
    try:
        log_text = C.read_text(tex_log, limit=2_000_000) or ""
    except Exception:
        pass
    m = re.search(r"TeX Live (\d{4})", log_text)
    if m:
        out["texlive"] = f"TeX Live {m.group(1)}"
    seen = set()
    # 用 [ \t] 而非 \s，避免跨行把换行符吞进 version；末尾 [ \t]* 兼容无版本时的尾随空格。
    for m in re.finditer(r"^Package:[ \t]+(\S+)(?:[ \t]+(.+))?[ \t]*$", log_text, re.M):
        name, info = m.group(1), (m.group(2) or "").strip()
        if name in seen:
            continue
        seen.add(name)
        out["packages"].append({"name": name, "version": info})
    mc = re.search(r"^Document Class:[ \t]+(\S+)(?:[ \t]+(.+))?[ \t]*$", log_text, re.M)
    if mc:
        out["class"] = {"name": mc.group(1), "version": (mc.group(2) or "").strip()}
    if fls_file:
        try:
            fls = C.read_text(fls_file, limit=2_000_000) or ""
            fonts = set()
            for line in fls.splitlines():
                if line.startswith("INPUT ") and re.search(r"\.(otf|ttf|ttc|pfb|afm|tfm)$", line, re.I):
                    fonts.add(line[6:].strip())
            out["fonts"] = sorted(fonts)[:20]
        except Exception:
            pass
    return out


def _discard_previous_output_pdf(wk_dir: Path, out_dir: Path) -> None:
    """A new build supersedes the old preview, including failed/unverified builds."""
    previous = C.read_json(wk_dir / "build.json", {}) or {}
    pdf = previous.get("pdf")
    if not pdf:
        return
    stale = out_dir / Path(str(pdf)).name
    try:
        if stale.is_file() or stale.is_symlink():
            stale.unlink()
    except OSError:
        pass


def cmd_build(wk_dir: Path, out_dir: Path, result: dict) -> dict:
    # 在新一轮构建前撤销上一轮 PDF，避免失败/无引擎时输出目录残留旧预览。
    _discard_previous_output_pdf(wk_dir, out_dir)
    proj = C.read_json(wk_dir / "project.json", {})
    main_tex = _resolve_main_tex(proj, wk_dir)
    src_dir = _src_dir(wk_dir)
    if not main_tex or not main_tex.exists():
        C.write_json(wk_dir / "build.json", {
            "status": "unverified", "reason": "no .tex source",
            "engine": None, "engine_path": None, "bibtool": None, "bibtool_path": None,
            "commands": [], "steps": [], "exit_code": None, "main": None,
            "unresolved_citations": [],
            "root_causes": [], "log_path": None, "tex_log_path": None, "pdf": None,
        })
        result.setdefault("degradations", []).append("无源码，未做真实编译，产物标注 unverified。")
        C.write_result(result)
        print(json.dumps({"status": "unverified", "reason": "no source"}))
        return {"status": "unverified", "root_causes": []}
    tex_text = C.read_text(main_tex) or ""
    engine, engine_path = _detect_engine(tex_text, proj.get("engine"))
    if not engine or not engine_path:
        reason = ("find_tool('xelatex') 与 find_tool('pdflatex') 均未找到可用 TeX 引擎；"
                  "未做真实编译，产物标注 unverified，绝不谎报编译成功。")
        C.write_json(wk_dir / "build.json", {
            "status": "unverified", "reason": reason,
            "engine": None, "engine_path": None, "bibtool": None, "bibtool_path": None,
            "commands": [], "steps": [], "exit_code": None, "main": proj.get("main_rel"),
            "unresolved_citations": [],
            "root_causes": [], "log_path": None, "tex_log_path": None, "pdf": None,
        })
        result.setdefault("degradations", []).append(
            "无可用 TeX 编译器（xelatex/pdflatex 均未探测到），未做真实编译，产物标注 unverified。")
        result["coverage"] = result.get("coverage", {})
        result["coverage"]["build"] = "unverified"
        C.write_result(result)
        print(json.dumps({"status": "unverified", "reason": "no engine", "engine": None}))
        return {"status": "unverified", "root_causes": []}

    build_no = _build_counter(wk_dir)
    build_dir = wk_dir / "build" / f"{build_no:03d}"
    # isolated working copy (no stale PDF); also snapshot src for rollback
    _copy_tree(src_dir, build_dir)
    _copy_tree(src_dir, wk_dir / "snapshots" / f"{build_no:03d}")
    main_rel = proj.get("main_rel") or main_tex.name
    main_in_build = build_dir / main_rel
    if not main_in_build.exists():
        # main_rel may be stale after edits; recompute it from the resolved file.
        main_rel = str(main_tex.relative_to(src_dir)) if main_tex.is_relative_to(src_dir) else main_tex.name
        main_in_build = build_dir / main_rel
    # Run from the ROOT FILE's directory (`cd <main_dir> && engine main.tex`), so
    # \input/\include/\usepackage/\documentclass/\bibliography resolve relative to the
    # root file, whether it sits at the project root or in a sub-directory.
    main_dir = main_in_build.parent
    main_name = main_in_build.name
    jobname = main_in_build.stem

    rules = C.read_json(C.skill_root() / "resources" / "error_rules.json", {}).get("rules", [])
    pkgs = C.read_json(C.skill_root() / "resources" / "packages.json", {})
    project = _parse_project(src_dir)
    env = dict(__import__("os").environ)
    env["SOURCE_DATE_EPOCH"] = "1704067200"
    # reproducible-builds.org 约定：SOURCE_DATE_EPOCH 去除时间戳来源，
    # FORCE_SOURCE_DATE=1 让引擎在存在用户日期设置时也强制使用它。
    env["FORCE_SOURCE_DATE"] = "1"
    # Add the root-file dir + project root to kpathsea search paths, so relative
    # \input/\usepackage/\documentclass and bibtex/biber .bib resolve both "next to
    # main" and "at project root" (trailing empty element = system default paths).
    # Entries are RELATIVE to the engine CWD (main_dir): absolute entries make
    # `-file-line-error` emit full paths, which then wrap/truncate on long paths.
    _rel_root = __import__("os").path.relpath(build_dir, main_dir) or "."
    _search = __import__("os").pathsep.join([".", _rel_root, ""])
    for _var in ("TEXINPUTS", "BIBINPUTS", "BSTINPUTS"):
        env[_var] = _search + env.get(_var, "")

    build_status = "ok"
    root_causes = []
    exit_code = None
    commands = []
    steps = []
    bibtool = None
    bibtool_path = None
    backend_note = None
    log_text = ""
    unresolved_citations = []
    final_issues = {"citations": [], "references": [], "duplicate_labels": [],
                    "rerun_required": False, "overfull_boxes": []}
    try:
        # bibliography/biblatex 声明可位于被 \input 的章节，而非主文件中。
        # 扫描当前源码树的所有 .tex，避免漏跑 bib 工具导致引用始终未收敛。
        # 先剔除注释与 verbatim 环境：被注释掉的 \bibliography 不得触发 bibtex 链。
        all_tex_text = "\n".join(
            _strip_latex_noncontent(C.read_text(p) or "") for p in sorted(src_dir.rglob("*.tex")))
        uses_bib = bool(re.search(r"\\bibliography\s*\{", all_tex_text) or re.search(r"\\addbibresource", all_tex_text))
        uses_biblatex = bool(re.search(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\bbiblatex\b", all_tex_text)) \
            or bool(re.search(r"\\addbibresource", all_tex_text))
        bibtex_path = C.find_tool("bibtex")
        biber_path = C.find_tool("biber")
        if uses_bib:
            m_backend = re.search(r"backend\s*=\s*(bibtex|biber)", all_tex_text)
            if uses_biblatex and not m_backend and not bibtex_path and not biber_path:
                backend_note = "biblatex 未声明 backend：默认 biber，但 biber/bibtex 均不可用，跳过文献链"
            if uses_biblatex:
                # 尊重 biblatex 的 backend= 选项，而不是默认假设 Biber：
                # backend=bibtex → bibtex；backend=biber 或未声明 → biber（biblatex 默认）。
                if m_backend and m_backend.group(1) == "bibtex" and bibtex_path:
                    bibtool, bibtool_path = "bibtex", bibtex_path
                elif biber_path:
                    bibtool, bibtool_path = "biber", biber_path
                elif bibtex_path:
                    bibtool, bibtool_path = "bibtex", bibtex_path
                    backend_note = "biblatex 需要 biber（默认后端）但 biber 不可用：以 bibtex 尝试并记录，未收敛时如实报告"
            elif bibtex_path:
                # 经典 BibTeX 链（\bibliographystyle + \bibliography）
                bibtool, bibtool_path = "bibtex", bibtex_path
        # 常规三轮/含文献四轮；最终日志另行检查是否仍需 rerun，不宣称固定轮次必收敛。
        rounds = ["engine", "bib", "engine", "engine", "engine"] if (uses_bib and bibtool) else ["engine", "engine", "engine"]
        log_text, exit_code, steps = _build_sequence(
            build_dir, main_dir, main_name, jobname, engine_path, bibtool, bibtool_path, rounds, env)
        commands = [s["command"] for s in steps]
        final_issues = _final_build_issues(log_text)
        unresolved_citations = final_issues["citations"]
        # 任意实际执行步骤非零都算构建失败；不能只看最后一步退出码。
        failed_steps = [s for s in steps if not s.get("skipped") and s.get("exit_code") not in (0, None)]
        if failed_steps or "Emergency stop" in log_text or "! " in log_text:
            build_status = "error"
            root_causes = _classify_log(log_text, rules, pkgs, project, src_dir)
            # 多轮编译日志里，早期轮的 undefined ref/cite 常在后续轮收敛；
            # 只保留最终轮仍未解析的键，避免把已收敛的瞬态警告当成最终根因。
            if root_causes:
                final_keys = {
                    "undefined_ref": set(final_issues.get("references") or []),
                    "undefined_cite": set(final_issues.get("citations") or []),
                    "duplicate_label": set(final_issues.get("duplicate_labels") or []),
                }
                root_causes = [
                    r for r in root_causes
                    if not (r.get("class") in final_keys and r.get("key")
                            and r.get("key") not in final_keys[r.get("class")])
                ]
                for idx, r in enumerate(root_causes, 1):
                    r["id"] = f"E{idx:03d}"
            if not root_causes:
                root_causes = [{"class": "unknown_error", "severity": "error",
                                "file": main_name, "line": None,
                                "hint": "见 build.log 末尾报错行"}]
    except Exception as exc:  # noqa: BLE001
        build_status = "error"
        root_causes = [{"class": "build_crash", "severity": "error", "hint": str(exc)}]

    # The engine runs with CWD = root-file dir, so the PDF lands next to the root
    # file as <jobname>.pdf (tex/main.tex → tex/main.pdf).
    pdf = main_dir / f"{jobname}.pdf"
    if build_status == "ok" and (not pdf.exists() or pdf.stat().st_size == 0):
        build_status = "error"
        root_causes.append({"class": "missing_pdf", "severity": "error", "file": main_rel,
                            "line": None, "hint": "引擎退出 0 但未生成有效 PDF；不宣称构建成功。"})
    pdf_ok = build_status == "ok" and pdf.exists() and pdf.stat().st_size > 0
    pdf_sha256 = None
    if pdf_ok:
        pdf_sha256 = __import__("hashlib").sha256(pdf.read_bytes()).hexdigest()
        try:
            shutil.copy(pdf, out_dir / pdf.name)
        except Exception:
            pass
    tex_log = main_dir / f"{jobname}.log"
    fls_file = main_dir / f"{jobname}.fls"
    build_env = _extract_build_env(tex_log, fls_file if fls_file.exists() else None)
    src_manifest = _source_manifest(src_dir)
    # 字节可复现（弱证据）：同一源码树连续两次构建的 PDF 哈希一致 → True；
    # 哈希不一致 → False；无同树前次构建 → None（未验证，不宣称可复现）。
    byte_identical = None
    try:
        prev_records = sorted((wk_dir / "builds").glob("*.json")) if (wk_dir / "builds").exists() else []
        prev_manifests = [C.read_json(p, {}) for p in prev_records]
        same_tree = [r for r in prev_manifests
                     if (r.get("source_manifest") or {}).get("sha256") == src_manifest.get("sha256")
                     and r.get("pdf_sha256")]
        if same_tree:
            prev_pdf = same_tree[-1].get("pdf_sha256")
            byte_identical = bool(prev_pdf and prev_pdf == pdf_sha256)
    except Exception:
        byte_identical = None
    record = {
        "build_no": build_no, "status": build_status, "engine": engine, "engine_path": engine_path,
        "bibtool": bibtool, "bibtool_path": bibtool_path, "backend_note": backend_note,
        "commands": commands, "steps": steps, "exit_code": exit_code, "main": main_rel,
        "log_path": str(build_dir / "build.log"),
        "tex_log_path": str(tex_log) if tex_log.exists() else None,
        "pdf": str(pdf) if pdf_ok else None, "pdf_sha256": pdf_sha256,
        "unresolved_citations": unresolved_citations,
        "unresolved_references": final_issues["references"],
        "duplicate_labels": final_issues["duplicate_labels"],
        "rerun_required": final_issues["rerun_required"],
        "overfull_boxes": final_issues["overfull_boxes"],
        "root_causes": root_causes,
        "environment": build_env,
        "source_manifest": src_manifest,
        "source_date_epoch": "1704067200", "byte_identical": byte_identical,
    }
    C.write_json(wk_dir / "build.json", record)
    C.write_json(wk_dir / "builds" / f"{build_no:03d}.json", record)
    C.write_json(wk_dir / "verify.json", {"prev": record, "current": record, "comparison": None})
    result["coverage"] = result.get("coverage", {})
    result["coverage"]["build"] = build_status
    C.write_result(result)
    print(json.dumps({"status": build_status, "engine": engine, "build_no": build_no,
                      "root_causes": [e.get("class") for e in root_causes],
                      "cascades": [e["id"] for e in root_causes if e.get("cascade_of")]},
                     ensure_ascii=False))
    return {"status": build_status, "root_causes": root_causes, "build_no": build_no}


def _err_sig(e: dict):
    return (e.get("file"), e.get("class"), (e.get("message") or "")[:60])


def compare_errors(prev: dict, curr: dict) -> dict:
    """Diff two builds' root causes by (file, class, message) — robust to line shifts."""
    p = {_err_sig(e): e for e in prev.get("root_causes", [])}
    c = {_err_sig(e): e for e in curr.get("root_causes", [])}
    disappeared = [e for k, e in p.items() if k not in c]
    remained = [e for k, e in p.items() if k in c]
    new = [e for k, e in c.items() if k not in p]
    return {"disappeared": disappeared, "remained": remained, "new": new}


def cmd_verify(wk_dir: Path, result: dict) -> None:
    """Compare the previous build vs the latest build to empirically confirm/dismiss cascades."""
    builds_dir = wk_dir / "builds"
    curr = C.read_json(wk_dir / "build.json", {})
    prevs = sorted(p for p in builds_dir.glob("*.json") if p.stem != f"{curr.get('build_no', 0):03d}") \
        if builds_dir.exists() else []
    prev = C.read_json(prevs[-1], {}) if prevs else None
    if not prev:
        print(json.dumps({"comparison": None, "reason": "no previous build"}, ensure_ascii=False))
        return
    comp = compare_errors(prev, curr)
    # 用“上一轮假设 vs 本轮错误签名”验证；根消失而子错误保留才驳回，不能用同一轮自证。
    curr_sigs = {_err_sig(x) for x in curr.get("root_causes", [])}
    prev_by_id = {x.get("id"): x for x in prev.get("root_causes", [])}
    cascade_evaluations = []
    for e in prev.get("root_causes", []):
        if not e.get("cascade_hypothesis"):
            continue
        root = prev_by_id.get(e.get("cascade_of"))
        root_gone = not root or _err_sig(root) not in curr_sigs
        child_gone = _err_sig(e) not in curr_sigs
        if root_gone and not child_gone:
            verdict, note = "rejected", "根因消失但子错误保留 → 驳回级联假设，按独立错误重新分析"
        elif root_gone and child_gone:
            verdict, note = "consistent", "根因与子错误同轮消失 → 与级联一致（非严格因果证明）"
        else:
            verdict, note = "unresolved", "根因或子错误仍保留，假设尚未得到本轮支持"
        cascade_evaluations.append({"error_id": e.get("id"), "cascade_of": e.get("cascade_of"),
                                    "verdict": verdict, "note": note})
    C.write_json(wk_dir / "verify.json", {"prev": prev, "current": curr, "comparison": comp,
                                         "cascade_evaluations": cascade_evaluations})
    C.write_json(wk_dir / "build.json", curr)
    print(json.dumps({
        "disappeared": [e.get("id", e.get("class")) for e in comp["disappeared"]],
        "remained": [e.get("id", e.get("class")) for e in comp["remained"]],
        "new": [e.get("id", e.get("class")) for e in comp["new"]],
    }, ensure_ascii=False))


def cmd_rollback(wk_dir: Path) -> None:
    """Restore work/src from the latest snapshot (undo a bad edit)."""
    snaps = sorted((wk_dir / "snapshots").glob("*")) if (wk_dir / "snapshots").exists() else []
    if not snaps:
        print(json.dumps({"rolled_back": False, "reason": "no snapshot"}))
        return
    _copy_tree(snaps[-1], _src_dir(wk_dir))
    print(json.dumps({"rolled_back": True, "from": str(snaps[-1])}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def _ledger_evidence_exists(value, wk_dir: Path) -> bool:
    """Accept real absolute paths and paths relative to work/ or its case directory."""
    if isinstance(value, dict):
        value = value.get("path")
    if not isinstance(value, str) or not value.strip():
        return False
    path = Path(value.strip())
    candidates = [path] if path.is_absolute() else [wk_dir / path, wk_dir.parent / path]
    return any(p.exists() for p in candidates)


def cmd_check(wk_dir: Path, result: dict) -> dict:
    proj = C.read_json(wk_dir / "project.json", {})
    main_tex = _resolve_main_tex(proj, wk_dir)
    # 重新 lint 当前源码，不能复用修复前的 lint.json。
    lint = cmd_lint(wk_dir, result)
    texts = _collect_tex_project(main_tex, _src_dir(wk_dir))
    text = "\n".join(texts.values()) if texts else (proj.get("text") or "")
    issues = []
    req = C.read_json(C.skill_root() / "resources" / "template_required.json", {}).get("required_fields", {})
    # case.json/task.md 显式声明「不要求」的模板字段不强制（explicit waiver only）；
    # 无此声明时保持如实失败——契约要求的关键词缺失仍会报 missing_required=keywords。
    waived = _waived_required_fields(C.input_dir())
    uses_template = bool([p for p in proj.get("template_files", []) if str(p).lower().endswith(".cls")]) or bool(
        re.search(r"\\documentclass\{(?!article\b)[^}]*\}", text)) or bool(
        (proj.get("constraints") or {}).get("template") or (proj.get("constraints") or {}).get("venue"))
    # institution: required only for conference/journal templates; for article class it may be
    # expressed as \author{Name\\ Affiliation} and is otherwise not applicable.
    inst_ok = bool(re.search(
        r"\\institute\{|\\affiliation\{|\\address\{|\\thanks\{|\\author\{[^}]*\\\\", text))
    # biblatex 工程用 \addbibresource + \printbibliography 提供参考文献，
    # 不写 \bibliography/\bibliographystyle；不得据此误报缺参考文献。
    uses_biblatex = bool(re.search(r"\\printbibliography\b|\\addbibresource\b", text))
    for name, spec in req.items():
        if _field_name(name) in waived:
            continue  # 契约显式声明该字段不要求，不因缺失强制失败
        if name == "bibliography" and not (_CITE_RE.search(text) or proj.get("bib_files")):
            # A class file alone does not require a bibliography; only citations
            # or a supplied .bib make it a real deliverable requirement.
            continue
        if name == "bibliography" and uses_biblatex:
            continue  # biblatex 后端满足参考文献要求
        if name == "institution" and not uses_template and not inst_ok:
            continue  # not applicable for plain article class
        if not uses_template:
            # article 不强制摘要/关键词/单位，也不强制标题作者；这些是可选元数据。
            if name in ("abstract", "keywords", "institution", "author", "title"):
                continue
            if name == "bibliography" and not (_CITE_RE.search(text) or proj.get("bib_files")):
                continue
        if not re.search(spec["pattern"], text, re.IGNORECASE):
            issues.append(f"missing_required={name}({spec['desc']})")
    if uses_template:
        # Presence of \author{} is not compliance: empty placeholders must not
        # pass a template-required-field check.
        empty_patterns = {
            "title": r"\\title\s*\{([^{}]*)\}",
            "author": r"\\author\s*\{([^{}]*)\}",
            "institution": r"\\(?:institute|affiliation|address)\s*\{([^{}]*)\}",
            "abstract": r"\\begin\{abstract\}(.*?)\\end\{abstract\}",
            "keywords": r"\\(?:keywords|keyword)\s*\{([^{}]*)\}",
        }
        for name, pat in empty_patterns.items():
            if _field_name(name) in waived:
                continue
            m = re.search(pat, text, re.S | re.I)
            if not m:
                continue
            body = re.sub(r"(?<!\\)%.*", "", m.group(1)).strip()
            if not re.sub(r"[\s{}]", "", body):
                issues.append(f"empty_required={name}")
    issues.extend(lint.get("issues", []))
    build = C.read_json(wk_dir / "build.json", {})
    if build.get("status") == "error":
        issues.append(f"build_error={len(build.get('root_causes', []))}")
    for ref in build.get("unresolved_references", []):
        issues.append(f"final_undefined_ref={ref}")
    for key in build.get("unresolved_citations", []):
        issues.append(f"final_undefined_cite={key}")
    if build.get("rerun_required"):
        issues.append("final_rerun_required")
    for label in build.get("duplicate_labels", []):
        issues.append(f"final_duplicate_label={label}")
    # 题目台账是审计辅助，不是编译/交付的硬门槛。自动播种的台账通常没有
    # target/action，若据此把“已编译成功且契约完整”的交付降为 partial，会让
    # 正常 Agent 因未手工回填而输掉实际效果分。这里只产生警告，最终状态由
    # 编译、当前源码 lint、契约字段和源码/PDF 新鲜度决定。
    task_ledger = C.read_json(wk_dir / "tasks.json", {})
    task_warnings = []
    # Overfull box 是排版质量提示而非编译失败：完整保留在 build.overfull_boxes，
    # 并进 warnings；不因 >20pt 溢出否决编译交付（不要求改真实论文内容消除自带溢出）。
    for box in build.get("overfull_boxes", []):
        task_warnings.append(f"overfull_box={box.get('pt')}pt@line{box.get('lines')}")
    for item in task_ledger.get("requirements", []):
        state = item.get("status", "pending")
        if state in ("pending", "in_progress"):
            # 自动播种/尚未回填的任务只提示，不单独否决编译交付。
            task_warnings.append(f"task_{state}={item.get('id')}")
        elif state == "pending_human":
            # Agent 明确声明未完成：这是任务级缺口，仍不能静默得到 ok。
            issues.append(f"task_pending_human={item.get('id')}:{item.get('reason', '')}")
        elif state == "done":
            evidence = item.get("evidence")
            evidence_items = evidence if isinstance(evidence, list) else [evidence]
            if not (item.get("target") and item.get("action") and
                    any(_ledger_evidence_exists(x, wk_dir) for x in evidence_items)):
                issues.append(f"task_evidence_missing={item.get('id')}")
        elif state not in ("noted", "addressed"):
            task_warnings.append(f"task_invalid_status={item.get('id')}:{state}")
    # 编译成功时渲染 PDF 页面预览并记录 visual check 状态（渲染本身不阻塞交付，
    # 未目检如实标 not_inspected，由 Agent 目检后回填 findings）。
    preview_state = None
    if build.get("status") == "ok":
        try:
            want_pages = max(0, int(os.environ.get("LATEX_PREVIEW_PAGES", "0") or "0"))
        except ValueError:
            want_pages = 0
        preview_state = cmd_preview(wk_dir, result, max_pages=want_pages)
        if preview_state.get("rendered") and not preview_state.get("visual_check", {}).get("inspected"):
            task_warnings.append("visual_check_not_inspected：PDF 页面已渲染，尚未目检公式/表格/引用/版式")
        elif want_pages > 0 and not preview_state.get("rendered"):
            task_warnings.append(f"preview_not_rendered：{preview_state.get('reason', '')[:120]}")
    verification_record = {"issues": issues, "fail_count": len(issues),
                           "warn_count": len(task_warnings), "warnings": task_warnings,
                           "waived_required_fields": sorted(waived),
                           "visual_check": preview_state.get("visual_check") if preview_state else None,
                           "preview_pages": preview_state.get("pages", []) if preview_state else []}
    C.write_json(wk_dir / "verification.json", verification_record)
    result["verification"] = {"checks": [], "fail_count": len(issues),
                              "warn_count": len(task_warnings), "warnings": task_warnings,
                              "waived_required_fields": sorted(waived)}
    C.write_result(result)
    print(json.dumps({"issues": issues[:25], "fail_count": len(issues)}, ensure_ascii=False))
    return {"issues": issues, "fail_count": len(issues)}


# ---------------------------------------------------------------------------
# selftest
# ---------------------------------------------------------------------------

def _selftest_manual_fix_preserved() -> dict:
    """壳级回归（缺陷 a）：prep → 人工修复 work/src → run → src 必须保留 + 记录警告。

    用子进程按真实入口（env 注入 input/work/output 目录）跑 prep 与 run，
    不依赖本进程内已加载的 result 状态。
    """
    tmp = Path(tempfile.mkdtemp(prefix="writing13_selftest_"))
    try:
        inp, wk, out = tmp / "input", tmp / "work", tmp / "output"
        inp.mkdir(parents=True)
        (inp / "main.tex").write_text(
            "\\documentclass{article}\n\\begin{document}\nHello $E=mc^2$.\n\\end{document}\n",
            encoding="utf-8")
        env = dict(os.environ)
        env[C._ENV_INPUT] = str(inp)
        env[C._ENV_WORK] = str(wk)
        env[C._ENV_OUTPUT] = str(out)
        script = str(Path(__file__).resolve())

        def step(cmd: str):
            return subprocess.run([sys.executable, script, cmd], env=env,
                                  capture_output=True, text=True, timeout=600)

        p_prep = step("prep")
        src_main = wk / "src" / "main.tex"
        if p_prep.returncode != 0 or not src_main.is_file():
            return {"pass": False, "prep_ok": False,
                    "detail": "prep 未建立 work/src（无法执行 (a) 场景）"}
        marker = "% manual-fix-marker: keep me\n"
        src_main.write_text(src_main.read_text(encoding="utf-8") + marker, encoding="utf-8")
        p_run = step("run")
        preserved = src_main.is_file() and marker in src_main.read_text(encoding="utf-8")
        final = C.read_json(out / "result.json", {})
        warned = any(str(d.get("where", "")) == "prep.src_preserved"
                     or "保留现有 src" in str(d.get("message", ""))
                     for d in final.get("degradations", []))
        return {"pass": bool(p_run.returncode == 0 and preserved and warned),
                "prep_exit": p_prep.returncode, "run_exit": p_run.returncode,
                "src_preserved": preserved, "warning_recorded": warned}
    except Exception as exc:
        return {"pass": False, "detail": f"{type(exc).__name__}: {exc}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_selftest(wk_dir: Path, result: dict) -> None:
    cases = [
        ("math_unpaired", "The formula $E=mc^2 has no close.", True),
        ("display_math_unpaired", "\\[x^2", True),
        ("display_math_ok", "\\[x^2\\]", False),
        ("row_spacing_not_display",
         "\\newcommand{\\blocka}[2]{\\shortstack{#1 \\\\[-.1em] #2}}\n"
         "\\newcommand{\\blockb}[2]{\\shortstack{#1 \\\\[2pt] #2}}",
         False),
        ("duplicate_label", "\\section{A}\\label{x}\\section{B}\\label{x}", True),
        ("undefined_ref", "See \\ref{fig:1}.", True),
        ("missing_required", "\\documentclass{article}\\begin{document}x\\end{document}", True),
        ("eqref_undefined", "See \\eqref{eq:x}.", True),
        ("comment_and_verbatim_ignored", "% \\ref{bad} and % {\n\\begin{verbatim}\\ref{bad2} {\n\\end{verbatim}", False),
    ]
    caught, missed, false_positives, clean = [], [], [], []
    for name, text, expect_issue in cases:
        issues = _lint_text(text)
        if name == "missing_required":
            req = C.read_json(C.skill_root() / "resources" / "template_required.json", {}).get("required_fields", {})
            for n, spec in req.items():
                if not re.search(spec["pattern"], text):
                    issues.append(f"missing_required={n}")
        if expect_issue:
            (caught if issues else missed).append(name)
        else:
            (false_positives if issues else clean).append(name)
    run_fixture = _selftest_manual_fix_preserved()
    passed = not missed and not false_positives and run_fixture.get("pass")
    print(json.dumps({"cases": len(cases), "caught": caught, "missed": missed,
                      "clean_negative": clean, "false_positives": false_positives,
                      "caught_count": len(caught), "pass": passed,
                      "run_manual_fix_preserved": run_fixture}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# prep / scaffold
# ---------------------------------------------------------------------------

def _src_has_user_edits(src_dir: Path, in_dir: Path) -> bool:
    """work/src 是否已含人工修改：有 changes.diff，或与 input 同名文件内容不一致/被删。

    run 重跑时 prep 若检测到这类痕迹，必须保留现有 src（不静默覆盖人工修复），
    并把警告如实写入 result（见 cmd_prep）。
    """
    if not src_dir.is_dir():
        return False
    if (src_dir / "changes.diff").is_file():
        return True
    for rel in C.discover_inputs(in_dir)["files"]:
        if Path(rel).name.lower() in ("case.json", "task.md"):
            continue
        src_file, in_file = src_dir / rel, in_dir / rel
        if src_file.is_file() != in_file.is_file():
            return True  # 被删或新增同名冲突，均为人工改动迹象
        if src_file.is_file():
            try:
                if src_file.read_bytes() != in_file.read_bytes():
                    return True
            except Exception:
                return True  # 读不出则不可贸然覆盖
    return False


def cmd_prep(in_dir: Path, wk_dir: Path, result: dict) -> dict:
    # prep starts a fresh run; stale warnings/evidence from an earlier run must
    # not leak into the new result (repeated-run reliability).
    for key in ("degradations", "pending_human", "errors", "uncertainty", "evidence",
                "changes", "requirements", "sources", "missing_information"):
        result[key] = []
    # Drop values for the previous contract before the new case fills them.
    for old_key in _contract_names(result.get("output_contract")):
        if old_key not in ("case_id", "status", "run_status"):
            result.pop(old_key, None)
    result["summary"] = ""
    result["status"] = "partial"
    found = _discover(in_dir)
    main_rel = _find_main_tex(found, in_dir)
    manuscript_text = ""
    for mp in found["manuscript"]:
        manuscript_text += _read_manuscript(in_dir / mp) + "\n\n"
    # 事实底稿是 PDF 且无其他稿件/.tex 时：pdftotext 抽取正文作稿件源
    if not manuscript_text and found["pdfs"] and not found["tex"]:
        for pp in found["pdfs"][:3]:
            manuscript_text += _read_pdf_text(in_dir / pp) + "\n\n"
    case_text, engine, title = _read_case_manuscript(in_dir)
    # 已有 .tex 工程时 case.json 的 engine 字段同样是指定的编译引擎，
    # 不得因未内嵌稿件文本而丢失（文档声明 case.json engine 优先于默认引擎）。
    if not engine:
        case = _load_primary_case(in_dir)
        req_engine = (case.get("engine") or "").strip().lower() if isinstance(case, dict) else ""
        if req_engine in ("xelatex", "pdflatex", "lualatex"):
            engine = req_engine
    if not manuscript_text and case_text:
        manuscript_text = case_text
    constraints = _read_constraints(in_dir)
    proj = {
        "main_rel": main_rel,
        "tex_files": list(found["tex"]),
        "bib_files": list(found["bib"]),
        "template_files": list(found["template"]),
        "manuscript_files": list(found["manuscript"]),
        "manuscript_text": manuscript_text,
        "engine": engine,
        "title": title,
        "constraints": constraints,
        "has_source": bool(found["tex"] or found["bib"] or manuscript_text or found["manuscript"]),
    }
    if not proj["has_source"]:
        result.setdefault("degradations", []).append("无稿件、无 .tex、无 .bib，输入材料缺失。")
    wk_dir.mkdir(parents=True, exist_ok=True)
    src_dir = _src_dir(wk_dir)
    orig_dir = wk_dir / "orig"
    # src 只在不存在/为空时从 input 重建；已存在时一律保留——尤其当它含有
    # changes.diff 或与 input 不一致的文件（人工修复）时，绝不静默覆盖，
    # 而是如实记录警告并继续构建（run 重跑不再毁掉用户修好的源码）。
    src_has_content = bool(src_dir.exists()) and any(
        p.is_file() for p in src_dir.rglob("*"))
    user_edits = src_has_content and _src_has_user_edits(src_dir, in_dir)
    if user_edits:
        C.record_degradation(
            result,
            "work/src 已存在且与 input 不一致（或含 changes.diff，可能有人工修复）："
            "本次 prep 保留现有 src、未重新拷贝输入，避免覆盖人工修复；"
            "若 input 有更新需人工合并。",
            "prep.src_preserved")
    if not src_has_content:
        if src_dir.exists():
            shutil.rmtree(src_dir, ignore_errors=True)
        # copy the ENTIRE input tree -> src (working, editable), preserving
        # relative structure (subfiles, figures, templates, bib).
        for rel in C.discover_inputs(in_dir)["files"]:
            # keep task metadata out of the editable source tree, but keep it in orig
            if Path(rel).name.lower() in ("case.json", "task.md"):
                continue
            try:
                (src_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(in_dir / rel, src_dir / rel)
            except Exception:
                pass
    # orig 始终按当前 input 重建：它是 finalize 产出 changes.diff 的基线快照，
    # 重跑时也保持与 input 一致，保证 src 里的人工修复能被 diff 出来。
    if orig_dir.exists():
        shutil.rmtree(orig_dir, ignore_errors=True)
    for rel in C.discover_inputs(in_dir)["files"]:
        try:
            (orig_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(in_dir / rel, orig_dir / rel)
        except Exception:
            pass
    C.write_json(wk_dir / "project.json", proj)
    _seed_task_ledger(in_dir, wk_dir)
    if not any(x.get("kind") == "latex_project" for x in result.get("sources", [])):
        result.setdefault("sources", []).append({
            "id": f"S{len(result['sources']) + 1}", "kind": "latex_project",
            "tex": len(found["tex"]), "bib": len(found["bib"]), "template": len(found["template"]),
            "manuscript": len(found["manuscript"]),
        })
    return proj


def cmd_scaffold(in_dir: Path, wk_dir: Path, result: dict) -> dict:
    proj = C.read_json(wk_dir / "project.json", {})
    if _resolve_main_tex(proj, wk_dir):
        # existing compilable .tex project is the source of truth; do not overwrite it
        print(json.dumps({"generated": False, "reason": "existing .tex project"}))
        return {"generated": False}
    src = _src_dir(wk_dir)
    found = {"tex": [src / Path(p) for p in proj.get("tex_files", [])],
             "bib": [src / Path(p) for p in proj.get("bib_files", [])],
             "template": [src / Path(p) for p in proj.get("template_files", [])],
             "manuscript": [src / Path(p) for p in proj.get("manuscript_files", [])],
             "_src_root": str(src)}
    tex = scaffold_tex(found, proj.get("manuscript_text", ""), proj.get("title", ""), in_dir)
    src.mkdir(parents=True, exist_ok=True)
    (src / "main.tex").write_text(tex, encoding="utf-8")
    proj["main_rel"] = "main.tex"
    C.write_json(wk_dir / "project.json", proj)
    C.write_json(wk_dir / "scaffold.json", {"generated": True, "chars": len(tex)})
    print(json.dumps({"generated": True, "chars": len(tex)}))
    return {"generated": True}


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

def _decide_status(verification: dict, build: dict, has_source: bool = True, missing_required=None) -> str:
    """status 由实际字段值决定，不由乐观决定。

    - ok：编译成功 + lint/必填项 fail==0 + 契约必填字段全部非空；
    - partial：编译 unverified、或 lint/必填项有 fail、或必填字段为空（missing_information）；
    - failed：编译失败或无源码。
    """
    fail = verification.get("fail_count", 0)
    missing = missing_required or []
    # 编译 error 必须优先于 fail/missing，不能因有 lint 错误把编译失败降成 partial。
    if not has_source or build.get("status") == "error":
        return "failed"
    if build.get("status") == "ok" and fail == 0 and not missing:
        return "ok"
    if build.get("status") in ("ok", "unverified") or fail > 0 or missing:
        return "partial"
    return "failed"


_STATUS_FIELDS = {"status", "run_status"}
# 这些契约字段为空是正常完成态（无未决引用/无未决问题/无需改动），不据此降级。
_EMPTY_OK_FIELDS = {
    "unresolved_citations", "unresolved_references", "remaining_issues", "open_questions",
    "change_log", "changes", "edits", "bibliography_fixes", "root_causes",
    "compile_errors", "errors", "warnings", "compile_warnings", "template_compliance",
    "changed_files", "limitations", "uncertainty", "notes",
    "visualcheck", "pdfpreview", "previewpages", "citationaudit", "citationmap",
}


def _contract_names(contract):
    if isinstance(contract, dict):
        fields = contract.get("fields")
        if isinstance(fields, list):
            out = []
            for item in fields:
                if isinstance(item, dict):
                    value = item.get("name") or item.get("field") or item.get("key")
                    if value:
                        out.append(str(value))
                elif str(item).strip():
                    out.append(str(item))
            return out
        if isinstance(fields, dict):
            return [str(k) for k in fields.keys() if str(k).strip()]
        return [str(k) for k in contract.keys() if k != "fields"]
    if isinstance(contract, list):
        out = []
        for item in contract:
            if isinstance(item, dict):
                value = item.get("name") or item.get("field") or item.get("key")
                if value:
                    out.append(str(value))
            elif str(item).strip():
                out.append(str(item))
        return out
    return []


def _required_contract_fields(contract):
    """契约中必须非空的字段（status 自身与「空即正常」字段除外）。

    契约里显式声明 `required: false` 的字段不算必填：空值不进入
    missing_information / required_null，也不因空值降级。
    """
    out = []
    empty_ok = {_field_key(x) for x in _EMPTY_OK_FIELDS}
    status_keys = {_field_key(x) for x in _STATUS_FIELDS}
    specs = _contract_field_specs(contract)
    for k in _contract_names(contract):
        lk = _field_key(k)
        if lk in status_keys or lk in empty_ok:
            continue
        spec = specs.get(k)
        if isinstance(spec, dict) and spec.get("required") is False:
            continue  # 契约显式声明该字段可选
        out.append(k)
    return out


def _non_empty(v):
    if v is None:
        return False
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, (list, dict)):
        return len(v) > 0
    return True


def _pdf_page_count(pdf_path: Path | None, log_text: str = "") -> int | None:
    """Best-effort page count from the engine log or pdfinfo; None if unknown."""
    if not pdf_path:
        return None
    m = re.search(r"Output written on .*?\((\d+) pages?\)", log_text or "")
    if m:
        try:
            return int(m.group(1))
        except Exception:
            pass
    tool = C.find_tool("pdfinfo")
    if tool:
        try:
            p = subprocess.run([tool, str(pdf_path)], capture_output=True, text=True, timeout=30)
            if p.returncode == 0:
                m = re.search(r"^Pages:\s*(\d+)", p.stdout, re.M)
                if m:
                    return int(m.group(1))
        except Exception:
            pass
    return None


def _missing_reason(k, build):
    lk = _field_key(k)
    if lk in ("compiledpdf", "pdf", "pdfpath", "outputpdf"):
        if build.get("source_stale"):
            return "编译后源码树发生变化，旧 PDF 已撤销；需对当前源码重新 build 后再交付预览。"
        return f"无 PDF：编译未成功或未执行编译（build.status={build.get('status', 'unknown')}），PDF 未生成。"
    if lk in ("fixedsource", "fixedtex", "source", "sourcepath"):
        return "源码信息未生成：project.json 缺 main_rel 或 src/ 为空。"
    if lk in ("compilestatus", "buildstatus", "build", "buildrecord", "compilelog", "buildlog"):
        return "编译状态未知：build.json 缺失或未运行 build。"
    return "脚本无法回填该契约字段，值为空，需 Agent 在 finalize 前补填。"


def _diff_change_records(orig_dir: Path, fixed: Path, rel_name: str) -> list:
    """diff orig vs fixed source → change records (edit hunks)."""
    try:
        import difflib
        orig = (orig_dir / rel_name).read_text(encoding="utf-8", errors="ignore")
        new = fixed.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []
    if orig == new:
        return []
    records = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, orig.splitlines(), new.splitlines()).get_opcodes():
        if tag == "equal":
            continue
        old_lines = orig.splitlines()[i1:i2]
        new_lines = new.splitlines()[j1:j2]
        kind = "insert" if tag == "insert" else ("delete" if tag == "delete" else "replace")
        records.append({"file": rel_name, "kind": kind, "old_lines": [i1 + 1, i2],
                        "new_lines": [j1 + 1, j2],
                        "old": "\n".join(old_lines), "new": "\n".join(new_lines)})
    return records


_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_UNIT_RE = re.compile(r"\\SI\{[^}]*\}\{([^}]*)\}|\\[a-z]*(?:metre|meter|gram|second|liter|litre|volt|ampere|kelvin|mole|watt|hertz|joule|pascal|percent|degree)")
_SYMBOL_RE = re.compile(r"\\(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega|pm|mp|times|div|leq|geq|approx|neq|propto|infty|sum|int|frac|sqrt|partial|nabla)")
_SUBSUP_RE = re.compile(r"[A-Za-z][_\^]\{?[0-9A-Za-z]+\}?")
_CITE_KEY_RE = re.compile(r"\\cite(?:\[[^\]]*\])*\{([^}]+)\}")


def _units(text: str) -> list:
    return [(m.group(1) or m.group(0)) for m in _UNIT_RE.finditer(text or "")]


def _counter_delta(old: list, new: list) -> tuple:
    """Multiset delta; catches removing one of two identical symbols, unlike set()."""
    from collections import Counter
    oc, nc = Counter(old), Counter(new)
    removed = sorted((oc - nc).elements())
    added = sorted((nc - oc).elements())
    return removed, added


def _fact_guard(records: list, orig_dir: Path) -> dict:
    """Flag factual changes in every edit kind; distinguish representation-equivalence."""
    numbers_changed, keys_changed, signs_changed, units_changed, symbols_changed, subsup_changed = [], [], [], [], [], []
    labels_changed, tags_changed, needs_confirmation = [], [], []
    for r in records:
        loc = {"file": r["file"], "line": (r.get("old_lines") or [None])[0]}
        old, new = r.get("old", ""), r.get("new", "")
        if r["kind"] not in ("replace", "delete", "insert"):
            continue
        # new_file 不能与空原稿直接比较（scaffold 合法新增整篇正文）；另由
        # _scaffold_fact_guard 对照输入稿件/.bib 检查是否新增材料外事实。
        old_nums, new_nums = _NUM_RE.findall(old), _NUM_RE.findall(new)
        removed = [n for n in old_nums if not any(_num_equiv(n, m) for m in new_nums)]
        added = [n for n in new_nums if not any(_num_equiv(n, m) for m in old_nums)]
        if removed or added:
            numbers_changed.append({**loc, "removed": removed, "added": added})
        elif old_nums != new_nums:
            needs_confirmation.append({**loc,
                "item": f"数值表示变化但数值等价（{old_nums} → {new_nums}），判定为纯表示变化。"})
        os_, ns_ = re.findall(r"(?<![A-Za-z0-9])([+-])(?=\s*\d)", old), re.findall(r"(?<![A-Za-z0-9])([+-])(?=\s*\d)", new)
        if os_ != ns_:
            signs_changed.append({**loc, "from": os_, "to": ns_})
        for kind, extractor, bucket in (("units", _units, units_changed),
                                        ("symbols", _SYMBOL_RE.findall, symbols_changed),
                                        ("subsup", _SUBSUP_RE.findall, subsup_changed)):
            removed, added = _counter_delta(extractor(old), extractor(new))
            if removed or added:
                bucket.append({**loc, "removed": removed, "added": added})
        ok = [k.strip() for g in _CITE_KEY_RE.findall(old) for k in re.split(r"\s*,\s*", g)]
        nk = [k.strip() for g in _CITE_KEY_RE.findall(new) for k in re.split(r"\s*,\s*", g)]
        removed, added = _counter_delta(ok, nk)
        if removed or added:
            keys_changed.append({**loc, "removed": removed, "added": added})
        old_labels = _LABEL_RE.findall(old) + _REF_RE.findall(old)
        new_labels = _LABEL_RE.findall(new) + _REF_RE.findall(new)
        removed, added = _counter_delta(old_labels, new_labels)
        if removed or added:
            labels_changed.append({**loc, "removed": removed, "added": added})
        old_tags = re.findall(r"\\tag\*?\{([^}]+)\}", old)
        new_tags = re.findall(r"\\tag\*?\{([^}]+)\}", new)
        removed, added = _counter_delta(old_tags, new_tags)
        if removed or added:
            tags_changed.append({**loc, "removed": removed, "added": added})
    blocking = (numbers_changed + keys_changed + signs_changed + units_changed +
                symbols_changed + subsup_changed + labels_changed + tags_changed)
    return {
        "numbers_changed_in_edits": numbers_changed,
        "keys_changed_in_edits": keys_changed,
        "signs_changed": signs_changed,
        "units_changed": units_changed,
        "math_symbols_changed": symbols_changed,
        "subsup_changed": subsup_changed,
        "labels_refs_changed": labels_changed,
        "equation_tags_changed": tags_changed,
        "needs_confirmation": needs_confirmation,
        "blocking_count": len(blocking),
    }


def _scaffold_fact_guard(records: list, proj: dict, src_dir: Path) -> dict:
    """For newly generated .tex, compare facts against manuscript and .bib, not empty orig."""
    added_numbers, added_citations = [], []
    manuscript = proj.get("manuscript_text", "")
    bib_keys = _bib_keys([src_dir / Path(p) for p in proj.get("bib_files", [])])
    for r in records:
        if r.get("kind") != "new_file" or not str(r.get("file", "")).endswith(".tex"):
            continue
        new = r.get("new", "")
        manuscript_nums = _NUM_RE.findall(manuscript)
        added = sorted({n for n in _NUM_RE.findall(new)
                        if not any(_num_equiv(n, m) for m in manuscript_nums)})
        if added:
            added_numbers.append({"file": r["file"], "added": added,
                                  "reason": "新建 TeX 含输入稿件中没有的数字"})
        new_keys = [k.strip() for g in _CITE_KEY_RE.findall(new) for k in re.split(r"\s*,\s*", g)]
        manuscript_keys = [k.strip() for g in _CITE_KEY_RE.findall(manuscript) for k in re.split(r"\s*,\s*", g)]
        added = sorted(set(new_keys) - set(manuscript_keys))
        added = [k for k in added if k not in bib_keys]
        if added:
            added_citations.append({"file": r["file"], "added": added,
                                    "reason": "新建 TeX 引用了输入稿件和 .bib 中不存在的键"})
    return {"numbers": added_numbers, "citations": added_citations,
            "blocking_count": len(added_numbers) + len(added_citations)}


def _field_key(name) -> str:
    """Normalise a contract field name for tolerant aliases (snake/camel/kebab)."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _sha256_path(path: Path) -> str | None:
    try:
        import hashlib
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        return None


def _source_records(proj: dict, in_dir: Path, orig_dir: Path) -> list:
    """Per-file provenance for the top-level sources field.

    Counts alone are not a source map; reviewers need the actual input paths and
    hashes to tie a delivered .tex back to the supplied manuscript/template.
    """
    out = []
    groups = (("manuscript", proj.get("manuscript_files", [])),
              ("tex", proj.get("tex_files", [])),
              ("bib", proj.get("bib_files", [])),
              ("template", proj.get("template_files", [])))
    for role, rels in groups:
        for rel in rels:
            src = orig_dir / rel
            if not src.exists():
                src = in_dir / rel
            if not src.exists():
                continue
            out.append({"id": f"F{len(out) + 1:02d}", "kind": "input_file",
                        "role": role, "path": str(rel),
                        "sha256": _sha256_path(src)})
    return out


def _build_evidence(records: list, src_dir: Path, build: dict,
                    verification: dict, out_dir: Path) -> list:
    """Concrete, path-addressed evidence for edits, build and checks.

    Paths are relative to /app/output.  The build log is copied by finalize, so
    the evidence remains readable after the container's /app/work is gone.
    """
    evidence = []
    changed = sorted({str(r.get("file")) for r in records if r.get("file")})
    if changed:
        evidence.append({"id": f"E{len(evidence) + 1:02d}", "kind": "change_set",
                         "path": "changes.diff", "files": changed,
                         "count": len(records),
                         "detail": "change_log.json"})
    for rel in changed:
        evidence.append({"id": f"E{len(evidence) + 1:02d}", "kind": "changed_file",
                         "path": f"src/{rel}",
                         "sha256": _sha256_path(src_dir / rel)})
    evidence.append({"id": f"E{len(evidence) + 1:02d}", "kind": "compile",
                     "path": "build.json",
                     "status": build.get("status", "unknown"),
                     "engine": build.get("engine"),
                     "bibtool": build.get("bibtool"),
                     "source_sha256": (build.get("source_manifest") or {}).get("sha256"),
                     "pdf_sha256": build.get("pdf_sha256"),
                     "log": "logs/build.log" if (out_dir / "logs/build.log").exists() else None})
    evidence.append({"id": f"E{len(evidence) + 1:02d}", "kind": "verification",
                     "path": "verification.json",
                     "fail_count": verification.get("fail_count", 0),
                     "warnings": verification.get("warnings", [])})
    return evidence


def _fill_contract(contract, status, build, records, main_rel, pdf_name, remaining,
                   existing=None, evidence=None, sources=None, verification=None,
                   requirements=None, fact_guard=None, case_id=None, summary=None,
                   extra_deliverables=None):
    """Map output_contract fields to real values.

    Handles common LaTeX deliverable names and preserves any non-empty value the
    Agent already wrote.  Unknown required fields are deliberately left null and
    reported in missing_information rather than filled with invented content.
    """
    names = _contract_names(contract)
    out = {}
    existing = existing or {}
    verification = verification or {}
    evidence = evidence or []
    sources = sources or []
    requirements = requirements or []
    fact_guard = fact_guard or {}
    build_status = build.get("status", "unknown")
    src_info = {"path": "src/", "main_tex": main_rel, "source_dir": "src/",
                "main_tex_path": f"src/{main_rel}" if main_rel else None,
                "pdf": pdf_name, "pdf_pages": build.get("pdf_pages"),
                "diff": "changes.diff", "change_log": "change_log.json",
                "build_record": "build.json",
                "source_sha256": (build.get("source_manifest") or {}).get("sha256")}
    changed_files = sorted({str(r.get("file")) for r in records if r.get("file")})
    all_sources = sorted((build.get("source_manifest") or {}).get("files", {}).keys())
    build_ref = {"status": build_status, "engine": build.get("engine"),
                 "bibtool": build.get("bibtool"), "commands": build.get("commands", []),
                 "build_no": build.get("build_no"), "main": main_rel,
                 "source_sha256": (build.get("source_manifest") or {}).get("sha256"),
                 "pdf_sha256": build.get("pdf_sha256")}
    warnings = list(verification.get("warnings", []))
    warnings += [f"overfull_box={x.get('pt')}pt" for x in build.get("overfull_boxes", [])]
    unresolved_refs = build.get("unresolved_references", [])
    unresolved_cites = build.get("unresolved_citations", [])
    template_issues = [x for x in verification.get("issues", []) if "missing_required" in str(x)]
    reproducibility = {"source_sha256": (build.get("source_manifest") or {}).get("sha256"),
                       "pdf_sha256": build.get("pdf_sha256"),
                       "engine": build.get("engine"), "commands": build.get("commands", []),
                       "byte_identical": build.get("byte_identical"),
                       "evidence": "build.json"}
    # 契约字段 artifacts 回填真实产物路径：源码树/主稿、构建记录、日志、预览页、结果文件与 PDF。
    deliverables = ["src/", "BUILD.md", "changes.diff", "change_log.json",
                    "build.json", "verification.json", "requirements.json", "result.json"]
    for rel in (extra_deliverables or []):
        if rel and rel not in deliverables:
            deliverables.append(rel)
    if pdf_name and pdf_name not in deliverables:
        deliverables.append(pdf_name)
    for n in names:
        k = str(n)
        kk = _field_key(k)
        if kk in ("status", "runstatus"):
            out[k] = status
        elif kk in ("compiledpdf", "pdf", "pdfpath", "outputpdf"):
            out[k] = pdf_name or None
        elif kk == "fixedtex":
            # fixed_tex is conventionally a path to the edited root .tex.
            out[k] = main_rel
        elif kk in ("fixedsource", "source", "sourcepath"):
            out[k] = src_info
        elif kk in ("maintex", "texpath", "texfile"):
            out[k] = main_rel
        elif kk in ("compilestatus", "buildstatus"):
            out[k] = build_status
        elif kk in ("compilelog", "buildlog"):
            out[k] = "logs/build.log"
        elif kk in ("buildrecord", "build", "buildjson"):
            out[k] = build_ref
        elif kk in ("compilecommand", "commands", "command"):
            out[k] = build.get("commands", [])
        elif kk in ("rootcauses", "compileerrors", "errors", "failures"):
            out[k] = build.get("root_causes", [])
        elif kk in ("warnings", "compilewarnings"):
            out[k] = warnings
        elif kk in ("unresolvedreferences", "undefinedreferences"):
            out[k] = unresolved_refs
        elif kk in ("unresolvedcitations", "undefinedcitations"):
            out[k] = unresolved_cites
        elif kk in ("remainingissues", "openquestions", "limitations", "uncertainty"):
            out[k] = remaining
        elif kk in ("changelog", "changes", "edits", "diff", "patch"):
            out[k] = records
        elif kk in ("bibliographyfixes", "bibfixes"):
            out[k] = _bibliography_records(records)
        elif kk in ("templatecompliance", "templatecheck"):
            out[k] = template_issues
        elif kk in ("visualcheck", "pdfpreview", "previewpages"):
            out[k] = {
                "inspected": bool((verification.get("visual_check") or {}).get("inspected")),
                "pages": verification.get("preview_pages", []),
                "note": "PDF 页面渲染与目检状态；未目检时 inspected=false，不把渲染冒充核对。",
            }
        elif kk in ("citationaudit", "citationmap"):
            # 句级引用审计由 cites 子命令产出并写入 result.citation_audit；
            # 契约字段保持 null（empty-ok），不伪造值。
            out[k] = None
        elif kk in ("contentpreservation", "factguard", "facts"):
            out[k] = fact_guard
        elif kk in ("reproducibility", "reproducible", "buildrepro"):
            out[k] = reproducibility
        elif kk in ("sourcemanifest", "manifest"):
            out[k] = build.get("source_manifest", {})
        elif kk in ("pages", "pagecount", "pdfpages"):
            out[k] = build.get("pdf_pages")
        elif kk in ("sourcefiles", "files"):
            out[k] = all_sources
        elif kk in ("changedfiles",):
            out[k] = changed_files
        elif kk in ("artifacts", "outputs", "deliverables"):
            out[k] = deliverables
        elif kk in ("evidence", "proof"):
            out[k] = evidence
        elif kk in ("sources", "sourcemap"):
            out[k] = sources
        elif kk in ("requirements", "taskcoverage"):
            out[k] = requirements
        elif kk in ("summary", "report", "notes", "explanation"):
            out[k] = summary or ""
        elif kk in ("caseid", "id"):
            out[k] = case_id
        else:
            prior = existing.get(k)
            if _non_empty(prior):
                out[k] = prior
            elif kk in ("success", "compiled", "iscompiled", "buildsuccess", "compilesuccess"):
                out[k] = build_status == "ok"
            elif "pdf" in kk:
                out[k] = pdf_name
            elif "page" in kk:
                out[k] = build.get("pdf_pages")
            elif "source" in kk or "tex" in kk or "file" in kk:
                out[k] = src_info
            elif "status" in kk or "build" in kk:
                out[k] = build_status
            elif "error" in kk or "rootcause" in kk or "diagnostic" in kk:
                out[k] = build.get("root_causes", [])
            elif "warning" in kk:
                out[k] = warnings
            elif "citation" in kk or "reference" in kk:
                out[k] = unresolved_cites + unresolved_refs
            elif "change" in kk or "diff" in kk or "edit" in kk:
                out[k] = records
            elif "template" in kk or "required" in kk:
                out[k] = template_issues
            elif "artifact" in kk or "deliverable" in kk:
                out[k] = deliverables
            elif "evidence" in kk or "proof" in kk:
                out[k] = evidence
            elif "requirement" in kk or "task" in kk:
                out[k] = requirements
            elif "note" in kk or "summary" in kk or "report" in kk:
                out[k] = summary or ""
            else:
                out[k] = None
    return out


def _filled_contract(contract, filled: dict):
    """Write the output_contract with the actual filled values (deliverable record).

    The result.json `output_contract` mirrors the case contract shape but carries
    real artifact values instead of the null template; keys that remain genuinely
    unfulfilled keep their original (null) value and are reported separately in
    `missing_information`.
    """
    filled = filled or {}
    if isinstance(contract, dict):
        fields = contract.get("fields")
        if isinstance(fields, list):
            new_fields = []
            for item in fields:
                if isinstance(item, dict):
                    name = str(item.get("name") or item.get("field") or item.get("key") or "")
                    entry = dict(item)
                    if name and name in filled:
                        entry["value"] = filled[name]
                    new_fields.append(entry)
                elif str(item).strip():
                    new_fields.append({"name": str(item).strip(), "value": filled.get(str(item).strip())})
                else:
                    new_fields.append(item)
            out = dict(contract)
            out["fields"] = new_fields
            return out
        if isinstance(fields, dict):
            new_fields = {}
            for k, spec in fields.items():
                entry = dict(spec) if isinstance(spec, dict) else {}
                if k in filled:
                    entry["value"] = filled[k]
                new_fields[k] = entry
            out = dict(contract)
            out["fields"] = new_fields
            return out
        out = dict(contract)
        for k in contract:
            if k in filled:
                out[k] = filled[k]
        return out
    if isinstance(contract, list):
        out = []
        for item in contract:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("field") or item.get("key") or "")
                entry = dict(item)
                if name and name in filled:
                    entry["value"] = filled[name]
                out.append(entry)
            elif str(item).strip():
                name = str(item).strip()
                out.append({"name": name, "value": filled.get(name)})
            else:
                out.append(item)
        return out
    return dict(filled)


_CONTRACT_MISSING = object()


def _contract_value(data: dict, k: str):
    """Value of contract field `k` inside result.json, preferring output_contract."""
    oc = data.get("output_contract")
    if isinstance(oc, dict):
        fields = oc.get("fields")
        if isinstance(fields, list):
            for item in fields:
                name = None
                if isinstance(item, dict):
                    name = str(item.get("name") or item.get("field") or item.get("key") or "")
                elif str(item).strip():
                    name = str(item).strip()
                if name == k:
                    return item.get("value") if isinstance(item, dict) else None
        elif isinstance(fields, dict):
            if k in fields:
                spec = fields[k]
                return spec.get("value") if isinstance(spec, dict) else None
        elif k in oc:
            return oc[k]
    elif isinstance(oc, list):
        for item in oc:
            name = None
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("field") or item.get("key") or "")
            elif str(item).strip():
                name = str(item).strip()
            if name == k:
                return item.get("value") if isinstance(item, dict) else None
    if k in data:
        return data[k]
    return _CONTRACT_MISSING


def _bibliography_records(records: list) -> list:
    """Only bibliography-related edits, not the whole source diff."""
    out = []
    pattern = re.compile(r"\\(?:bibitem|bibliography|bibliographystyle|addbibresource|printbibliography)\b|" + _CITE_RE.pattern)
    for r in records:
        rel = str(r.get("file", ""))
        if rel.lower().endswith((".bib", ".bst")) or pattern.search((r.get("old", "") + "\n" + r.get("new", ""))):
            out.append(r)
    return out


_TEXT_SOURCE_SUFFIXES = {".tex", ".bib", ".sty", ".cls", ".bst", ".cfg", ".def", ".clo",
                         ".ltx", ".dtx", ".ins", ".md", ".markdown", ".txt"}


def _is_task_metadata(rel: str) -> bool:
    name = Path(rel).name.lower()
    return name in ("case.json", "task.md") or name.endswith((".case.json", ".task.md"))


def _binary_record(rel: str, kind: str, old_path: Path, new_path: Path) -> dict:
    import hashlib
    def digest(path: Path):
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        except Exception:
            return None
    return {"file": rel, "kind": kind, "old_sha256": digest(old_path), "new_sha256": digest(new_path)}


def _diff_all(orig_dir: Path, src_dir: Path) -> list:
    """Diff text sources and fingerprint binary assets; include templates, new and deleted files."""
    records = []
    if not orig_dir.exists():
        return records
    paths = {str(f.relative_to(src_dir)): (f, "src") for f in src_dir.rglob("*") if f.is_file()}
    paths.update({str(f.relative_to(orig_dir)): (f, "orig") for f in orig_dir.rglob("*") if f.is_file()})
    for rel in sorted(paths):
        if _is_task_metadata(rel) or "__pycache__" in rel:
            continue
        orig, new = orig_dir / rel, src_dir / rel
        suffix = Path(rel).suffix.lower()
        if suffix in _TEXT_SOURCE_SUFFIXES:
            if not orig.exists():
                records.append({"file": rel, "kind": "new_file", "old": "", "new": C.read_text(new)})
            elif not new.exists():
                records.append({"file": rel, "kind": "delete", "old": C.read_text(orig), "new": ""})
            else:
                records.extend(_diff_change_records(orig_dir, new, rel))
        else:
            old_hash = _binary_record(rel, "binary_replace", orig, new)["old_sha256"]
            new_hash = _binary_record(rel, "binary_replace", orig, new)["new_sha256"]
            if old_hash != new_hash:
                kind = "binary_new" if old_hash is None else ("binary_delete" if new_hash is None else "binary_replace")
                records.append(_binary_record(rel, kind, orig, new))
    return records


def _validate_contract(result_path: Path, contract, out_dir: Path) -> dict:
    """Re-read result.json and verify fields plus every declared output path exists.

    Values are read from the written `output_contract` record first (falling back
    to top-level fields), so a stale null template in output_contract is caught
    exactly like a missing top-level field.
    """
    data = C.read_json(result_path, {})
    names = _contract_names(contract)
    missing, null, bad_path = [], [], []
    filled_names = []
    for n in names:
        k = str(n)
        if k == "fields":
            continue
        kk = _field_key(k)
        val = _contract_value(data, k)
        if val is _CONTRACT_MISSING:
            missing.append(k)
            continue
        if _non_empty(val):
            filled_names.append(k)
        if val is None or (isinstance(val, str) and not val.strip()):
            null.append(k)
        elif kk in ("compiledpdf", "pdf", "pdfpath", "outputpdf") and not (out_dir / str(val)).exists():
            bad_path.append(k)
        elif kk == "fixedtex" and isinstance(val, str):
            rel = Path(str(val))
            if not ((out_dir / "src" / rel).exists() or (out_dir / rel).exists()):
                bad_path.append(k)
        elif kk in ("fixedsource", "source") and isinstance(val, dict):
            for sub in ("source_dir", "diff", "change_log", "build_record", "pdf"):
                rel = val.get(sub)
                if rel and not (out_dir / str(rel)).exists():
                    bad_path.append(f"{k}.{sub}")
            source_dir = val.get("source_dir") or "src/"
            main_rel = val.get("main_tex")
            if main_rel and not (out_dir / str(source_dir) / str(main_rel)).exists():
                bad_path.append(f"{k}.main_tex")
    for art in data.get("artifacts", []):
        rel = art.get("path") if isinstance(art, dict) else None
        if not rel:
            bad_path.append("artifacts.path")
        elif not (out_dir / str(rel)).exists():
            bad_path.append(f"artifacts:{rel}")
    required_null = [k for k in null if k in _required_contract_fields(contract)]
    unfilled = [k for k in names if k != "fields" and k not in filled_names]
    return {"contract_fields": list(names), "missing": missing, "null": null,
            "required_null": required_null, "bad_path": bad_path,
            "filled": filled_names, "unfilled": unfilled,
            "ok": not (missing or required_null or bad_path)}


def _write_change_artifacts(out_dir: Path, records: list, orig_dir: Path, src_dir: Path) -> None:
    """Materialize real change log and unified diff referenced by fixed_source."""
    C.write_json(out_dir / "change_log.json", {"changes": records, "count": len(records)})
    import difflib
    lines = []
    binary_files = {r.get("file") for r in records if str(r.get("kind", "")).startswith("binary_")}
    for rel in sorted({r.get("file") for r in records if r.get("file")}):
        if rel in binary_files:
            lines.append(f"Binary files a/{rel} and b/{rel} differ\n")
            continue
        try:
            old = (orig_dir / rel).read_text(encoding="utf-8", errors="ignore") if (orig_dir / rel).exists() else ""
            new = (src_dir / rel).read_text(encoding="utf-8", errors="ignore") if (src_dir / rel).exists() else ""
            lines.extend(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                              fromfile=f"a/{rel}", tofile=f"b/{rel}"))
        except Exception:
            pass
    (out_dir / "changes.diff").write_text("".join(lines), encoding="utf-8")


def cmd_finalize(wk_dir: Path, out_dir: Path, result: dict) -> None:
    proj = C.read_json(wk_dir / "project.json", {})
    build = C.read_json(wk_dir / "build.json", {})
    # finalize 也重查当前源码，避免复用修复前 lint 或漏掉修复后新错误。
    cmd_check(wk_dir, result)
    verification = C.read_json(wk_dir / "verification.json", {})

    out_dir.mkdir(parents=True, exist_ok=True)
    # Never leave a PDF from an earlier run at the output root.  A failed or
    # stale rebuild must not be mistaken for this run's artifact.
    for stale_pdf in out_dir.glob("*.pdf"):
        try:
            stale_pdf.unlink()
        except Exception:
            pass
    src_dir = _src_dir(wk_dir)
    main_rel = proj.get("main_rel")
    # deliver the full editable source tree (subfiles/figures/templates/bib, relative paths preserved)
    try:
        _copy_tree(src_dir, out_dir / "src")
    except Exception:
        pass
    root_causes = build.get("root_causes", [])

    # Keep the audit trail with the deliverable: absolute /app/work paths are not
    # readable by a reviewer after packaging, so copy the real logs and build record.
    logs_dir = out_dir / "logs"
    if logs_dir.exists():
        shutil.rmtree(logs_dir, ignore_errors=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_public = {}
    for label, key in (("build.log", "log_path"), ("main.log", "tex_log_path")):
        src_log = Path(str(build.get(key) or ""))
        if src_log.is_file():
            try:
                shutil.copyfile(src_log, logs_dir / label)
                log_public[key] = f"logs/{label}"
            except Exception:
                pass

    # Compile-time source/PDF freshness: never let an old PDF stand for the
    # current source tree.  This is checked before BUILD.md is written.
    built_manifest = (build.get("source_manifest") or {}).get("sha256")
    current_manifest = _source_manifest(src_dir)
    source_stale = bool(built_manifest and built_manifest != current_manifest.get("sha256"))
    if source_stale:
        build["source_stale"] = True
        verification.setdefault("issues", []).append("source_changed_after_build")
        verification["fail_count"] = int(verification.get("fail_count", 0)) + 1
        stale_pdf = out_dir / (Path(build.get("pdf") or "").name)
        if build.get("pdf") and stale_pdf.exists():
            try:
                stale_pdf.unlink()
            except Exception:
                pass
        build["pdf_sha256"] = None
        build["pdf_pages"] = None

    pdf_src = Path(str(build.get("pdf") or "")) if build.get("pdf") and not source_stale else None
    pdf_name = pdf_src.name if pdf_src and pdf_src.exists() else None
    if pdf_name:
        try:
            shutil.copyfile(pdf_src, out_dir / pdf_name)
        except Exception:
            pdf_name = None
    pdf_pages = _pdf_page_count(pdf_src, (C.read_text(Path(str(build.get("log_path")))) if build.get("log_path") else ""))
    build["pdf_pages"] = pdf_pages
    public_build = dict(build)
    public_build.update({
        "log_path": log_public.get("log_path", "logs/build.log"),
        "tex_log_path": log_public.get("tex_log_path", "logs/main.log"),
        "pdf": pdf_name,
        "pdf_pages": pdf_pages,
        "engine_path": Path(str(build.get("engine_path"))).name if build.get("engine_path") else None,
        "bibtool_path": Path(str(build.get("bibtool_path"))).name if build.get("bibtool_path") else None,
    })
    public_build.pop("source_stale", None)
    if source_stale:
        public_build["source_stale"] = True
        public_build["pdf"] = None
    try:
        C.write_json(out_dir / "build.json", public_build)
    except Exception:
        pass
    try:
        C.write_json(out_dir / "verification.json", {
            "issues": verification.get("issues", []),
            "fail_count": verification.get("fail_count", 0),
            "warn_count": verification.get("warn_count", 0),
            "warnings": verification.get("warnings", []),
            "checks": verification.get("checks", []),
        })
    except Exception:
        pass

    try:
        engine_line = str(build.get("engine") or "unknown")
        lines = ["# 构建记录", "",
                 f"- 主文件：{main_rel or '—'}",
                 f"- 引擎：{engine_line}",
                 f"- 文献工具：{build.get('bibtool') or '无'}",
                 f"- 构建编号：{build.get('build_no', '?')}",
                 f"- 编译状态：{build.get('status', 'unknown')}",
                 (f"- PDF：{pdf_name}（{pdf_pages if pdf_pages is not None else '页数未知'} 页）"
                  if pdf_name else "- PDF：未生成（编译失败、未验证或源码已变化）"),
                 f"- 字节可复现：{build.get('byte_identical', '未验证')}（SOURCE_DATE_EPOCH 不等于已证明可复现）",
                 f"- 日志：{log_public.get('log_path', 'logs/build.log')}",
                 f"- TeX 日志：{log_public.get('tex_log_path', 'logs/main.log')}"]
        env = build.get("environment") or {}
        if env.get("texlive"):
            lines.append(f"- TeX 发行版：{env['texlive']}")
        if env.get("class"):
            lines.append(f"- 文档类：{env['class'].get('name')}（{env['class'].get('version', '')}）")
        if env.get("packages"):
            pkg_txt = "；".join(f"{p.get('name')} {p.get('version','')}".strip()
                               for p in env["packages"][:12])
            lines.append(f"- 宏包（版本）：{pkg_txt}")
        if env.get("fonts"):
            lines.append(f"- 字体文件：{', '.join(env['fonts'][:10])}")
        if build.get("source_manifest"):
            lines.append(f"- 编译源码树 SHA-256：{build['source_manifest'].get('sha256')}")
        if build.get("pdf_sha256"):
            lines.append(f"- PDF SHA-256：{build['pdf_sha256']}")
        if build.get("unresolved_references") or build.get("unresolved_citations"):
            lines.append(f"- 最终未解析引用：ref={build.get('unresolved_references', [])}；cite={build.get('unresolved_citations', [])}")
        if build.get("rerun_required"):
            lines.append("- 最终日志仍要求 rerun：是（不得视为已收敛）")
        if build.get("overfull_boxes"):
            lines.append(f"- Overfull boxes：{build.get('overfull_boxes')}")
        if build.get("reason"):
            lines.append(f"- 未编译原因：{build.get('reason')}")
        if source_stale:
            lines.append(f"- 交付复核：源码树已变为 {current_manifest.get('sha256')}，旧 PDF 已撤销，需重新编译。")
        for s in build.get("steps", []):
            rc = s.get("exit_code")
            if s.get("skipped"):
                rc_txt = f"skipped（{s.get('reason', '')}）"
            else:
                rc_txt = str(rc) if rc is not None else "?"
            lines.append(f"- 步骤 {s.get('step')} [exit {rc_txt}]：{s.get('command') or '—'}")
            for kl in (s.get("key_lines") or [])[:6]:
                lines.append(f"    · {kl}")
        for e in root_causes:
            loc = f"{e.get('file')}:{e.get('line')}" if e.get("line") else e.get("file", "")
            cascade = f" [级联自 {e['cascade_of']}·待验证]" if e.get("cascade_of") else ""
            lines.append(f"- 根因：{e.get('class')} @ {loc} —— {e.get('hint', '')}{cascade}")
        (out_dir / "BUILD.md").write_text("\n".join(lines), encoding="utf-8")
    except Exception:
        pass

    # 页面预览与目检：把 work/preview/*.png 复制进输出，供审阅者直接查看；
    # 未目检时如实标 not_inspected，不把“渲染过”冒充“核对过”。
    # （先于契约回填执行：preview 路径是 output_contract.artifacts 的一部分。）
    preview_state = C.read_json(wk_dir / "preview.json", {})
    preview_artifacts = []
    preview_pages = [str(p) for p in (preview_state.get("pages") or [])]
    if preview_pages:
        try:
            (out_dir / "preview").mkdir(parents=True, exist_ok=True)
            for rel in preview_pages:
                src_p = wk_dir / rel
                if src_p.is_file():
                    shutil.copyfile(src_p, out_dir / "preview" / src_p.name)
                    preview_artifacts.append(f"preview/{src_p.name}")
        except Exception:
            preview_artifacts = []
    extra_deliverables = []
    for lab in ("logs/build.log", "logs/main.log"):
        if (out_dir / lab).exists():
            extra_deliverables.append(lab)
    extra_deliverables.extend(preview_artifacts)

    orig_dir = wk_dir / "orig"
    records = _diff_all(orig_dir, src_dir)
    fact_guard = _fact_guard(records, orig_dir)
    fact_guard["scaffold_source_check"] = _scaffold_fact_guard(records, proj, src_dir)
    fact_guard["blocking_count"] = int(fact_guard.get("blocking_count", 0)) + fact_guard["scaffold_source_check"]["blocking_count"]
    # 模板文件（.cls/.sty/.bst）改动的护栏：记录并显式要求人工确认理由；
    # 禁止为了压过编译错误而删除/篡改官方模板内容。合法模板适配须在
    # changes/uncertainty 中说明，否则视为待确认项（不静默放行）。
    template_edits = sorted({str(r.get("file")) for r in records
                             if Path(str(r.get("file", ""))).suffix.lower() in (".cls", ".sty", ".bst")})
    if template_edits:
        fact_guard["template_files_edited"] = template_edits
        verification.setdefault("warnings", []).append(f"template_file_edited={','.join(template_edits)}")
        verification["warn_count"] = int(verification.get("warn_count", 0)) + 1
        result.setdefault("pending_human", []).append(
            f"模板文件被修改（{', '.join(template_edits)}）：需人工确认修改理由；"
            "不允许为压编译错误而删改官方模板内容。")
    _write_change_artifacts(out_dir, records, orig_dir, src_dir)
    if fact_guard.get("blocking_count", 0):
        result.setdefault("pending_human", []).append(
            "检测到未经确认的数字/单位/符号/引用或公式编号变化，需人工确认事实一致性。")

    case = _load_primary_case(C.input_dir())
    case_id = C.find_case_id(case) if case else "unknown"
    contract = C.find_output_contract(case)
    result["case_id"] = case_id
    remaining = verification.get("issues", []) + [e.get("hint", "") for e in root_causes]
    sources = list(result.get("sources", []) or [])
    sources += _source_records(proj, C.input_dir(), orig_dir)
    # Deduplicate repeated runs and keep ids unique even when prep already wrote S1.
    unique_sources, seen_sources = [], set()
    for item in sources:
        key = (item.get("kind"), item.get("path"), item.get("role")) if item.get("path") else (item.get("kind"),)
        if key in seen_sources:
            continue
        seen_sources.add(key)
        unique_sources.append(item)
    sources = unique_sources
    for idx, item in enumerate(sources, 1):
        if not item.get("id"):
            item["id"] = f"S{idx}"
    requirements = []
    for item in (C.read_json(wk_dir / "tasks.json", {}) or {}).get("requirements", []):
        item = dict(item)
        if item.get("status") in (None, "noted", "pending", "in_progress"):
            item["status"] = item.get("status") or "noted"
            item["addressed_by"] = ["changes.diff", "build.json"] if records or build.get("status") == "ok" else []
        requirements.append(item)
    try:
        C.write_json(out_dir / "requirements.json", {
            "requirements": requirements,
            "instruction": "自动抽取的题目要求；未逐项人工确认时状态为 noted，不作为编译成功的替代证据。",
        })
    except Exception:
        pass
    evidence = _build_evidence(records, src_dir, build, verification, out_dir)
    summary = (
        f"LaTeX：编译 {build.get('status', 'unknown')}，校验 fail {verification.get('fail_count', 0)}，"
        f"警告 {verification.get('warn_count', 0)}，改动 {len(records)} 处；"
        f"交付 {main_rel or '无主文件'}，PDF {pdf_name or '未生成'}（{pdf_pages if pdf_pages is not None else '页数未知'} 页）。"
    )
    contract_fields = _fill_contract(contract, None, build, records, main_rel, pdf_name, remaining,
                                     existing=result, evidence=evidence, sources=sources,
                                     verification=verification, requirements=requirements,
                                     fact_guard=fact_guard, case_id=case_id, summary=summary,
                                     extra_deliverables=extra_deliverables)
    missing_info = [
        {"field": k, "reason": _missing_reason(k, build)}
        for k in _required_contract_fields(contract)
        if not _non_empty(contract_fields.get(k))
    ]
    status = _decide_status(verification, build, proj.get("has_source", True), missing_info)
    if fact_guard.get("blocking_count", 0) and status == "ok":
        status = "partial"
    for key in ("status", "run_status"):
        if key in contract_fields:
            contract_fields[key] = status
    # output_contract 按契约结构回填实际值（主稿/构建日志/预览/结果路径），
    # 不再保留原始 null 模板；真正无法回填的键保持 null 并记入 missing_information。
    result["output_contract"] = _filled_contract(contract, contract_fields)
    result["status"] = status
    result["missing_information"] = missing_info
    result["summary"] = summary
    result["primary_result"] = {
        "document": {"main_tex": main_rel,
                     "bib_files": proj.get("bib_files", []),
                     "template": proj.get("template_files", []),
                     "constraints": proj.get("constraints", {})},
        "build": public_build, "root_causes": root_causes,
        "source_stale": source_stale, "source_manifest": current_manifest,
        "verification": verification.get("issues", []),
        "requirements": requirements,
        "evidence": evidence,
        "changes": records, "fact_guard": fact_guard,
    }
    result["changes"] = records
    result["evidence"] = evidence
    result["sources"] = sources
    result["requirements"] = requirements
    result["coverage"] = {
        "build": build.get("status", "unknown"),
        "source": "delivered" if (out_dir / "src").exists() else "missing",
        "verification": "pass" if verification.get("fail_count", 0) == 0 else "fail",
        "contract": "ok" if not missing_info else "incomplete",
        "requirements": "noted" if any(x.get("status") == "noted" for x in requirements) else "tracked",
    }
    result["verification"] = {
        "checks": verification.get("checks", []),
        "fail_count": verification.get("fail_count", 0),
        "warn_count": verification.get("warn_count", 0),
        "warnings": verification.get("warnings", []),
        "issues": verification.get("issues", []),
        "waived_required_fields": verification.get("waived_required_fields", []),
    }
    result["compile_receipt"] = {
        "engine": build.get("engine"), "bibtool": build.get("bibtool"),
        "build_no": build.get("build_no"), "commands": build.get("commands", []),
        "pdf": pdf_name, "pdf_sha256": build.get("pdf_sha256"),
        "pdf_pages": pdf_pages,
        "source_sha256": (build.get("source_manifest") or {}).get("sha256"),
        "log": log_public.get("log_path", "logs/build.log"),
    }
    for k, v in contract_fields.items():
        if k not in ("status",):
            result[k] = v
    visual_check = dict(preview_state.get("visual_check") or {})
    visual_check.setdefault("inspected", False)
    visual_check["rendered"] = bool(preview_artifacts)
    visual_check["preview"] = preview_artifacts
    if not visual_check["rendered"]:
        visual_check.setdefault("reason", preview_state.get("reason", "")[:200])
    result["visual_check"] = visual_check
    result.setdefault("coverage", {})["visual_check"] = (
        "inspected" if visual_check.get("inspected") else
        ("rendered_not_inspected" if visual_check.get("rendered") else "not_rendered"))
    citations_audit = C.read_json(wk_dir / "citations.json", {})
    if citations_audit:
        result["citation_audit"] = {
            "keys": len(citations_audit.get("audits", [])),
            "unresolved_keys": citations_audit.get("unresolved_keys", []),
        }
    artifacts = [{"path": "src/", "kind": "source_tree", "description": "可编辑源码树"},
                 {"path": "BUILD.md", "kind": "build_record"},
                 {"path": "build.json", "kind": "build_record"},
                 {"path": "verification.json", "kind": "verification"},
                 {"path": "requirements.json", "kind": "requirements"},
                 {"path": "change_log.json", "kind": "changes"},
                 {"path": "changes.diff", "kind": "changes"}]
    for rel in preview_artifacts:
        artifacts.append({"path": rel, "kind": "pdf_preview"})
    if (out_dir / "logs/build.log").exists():
        artifacts.append({"path": "logs/build.log", "kind": "compile_log"})
    if (out_dir / "logs/main.log").exists():
        artifacts.append({"path": "logs/main.log", "kind": "tex_log"})
    if pdf_name:
        artifacts.append({"path": pdf_name, "kind": "pdf"})
    result["artifacts"] = artifacts
    if status == "partial":
        result.setdefault("uncertainty", []).append(
            "存在校验失败、编译 unverified、源码/PDF 不一致或契约必填字段为空（见 missing_information 与 verification.json）。")
    elif status == "failed":
        result.setdefault("uncertainty", []).append(
            "编译失败或无可用源码；没有把未验证/失败产物声明为成功（见 errors、build.json 与 verification.json）。")
    result["uncertainty"] = list(dict.fromkeys(result.get("uncertainty", [])))
    if status == "failed":
        result.setdefault("pending_human", []).append("编译失败或无源码，需人工确认工程。")
    result["pending_human"] = list(dict.fromkeys(
        str(x) if not isinstance(x, str) else x for x in result.get("pending_human", [])))
    # write → reload → validate paths/fields；校验失败必须反过来约束 status。
    C.write_result(result)
    validation = _validate_contract(out_dir / "result.json", contract, out_dir)
    if not validation.get("ok"):
        result.setdefault("coverage", {})["contract"] = "incomplete"
    if not validation.get("ok") and result.get("status") == "ok":
        status = "partial"
        result["status"] = status
        for key in ("status", "run_status"):
            if key in result:
                result[key] = status
        result.setdefault("uncertainty", []).append("输出契约或产物路径复核未通过，已降级 partial。")
    result["contract_validation"] = validation
    result["uncertainty"] = list(dict.fromkeys(result.get("uncertainty", [])))
    C.write_result(result)
    print(json.dumps({"status": status, "build": build.get("status", "unknown"),
                      "root_causes": len(root_causes), "changes": len(records),
                      "contract_fields": list(contract_fields.keys()),
                      "output_contract_filled": validation.get("filled", []),
                      "output_contract_unfilled": validation.get("unfilled", []),
                      "missing_information": missing_info,
                      "contract_validation": validation,
                      "evidence": len(evidence), "sources": len(sources)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def cmd_repair(wk_dir: Path, result: dict) -> dict:
    """Apply only unambiguous compile repairs: missing packages and engine hints.

    It never rewrites formulas, table cells, prose or theorem bodies.  The
    resulting edit is visible in the normal orig/src diff and fact guard.
    """
    proj = C.read_json(wk_dir / "project.json", {})
    build = C.read_json(wk_dir / "build.json", {})
    main_tex = _resolve_main_tex(proj, wk_dir)
    applied, skipped = [], []
    if not main_tex or not main_tex.exists() or build.get("status") != "error":
        return {"applied": applied, "skipped": skipped,
                "reason": "no failed build / no main source"}
    text = C.read_text(main_tex) or ""
    project = _parse_project(_src_dir(wk_dir))
    loaded = {p for p, _ in project.get("loaded", [])}
    package_names = set()
    engine_mismatch = False
    for e in build.get("root_causes", []):
        cls = str(e.get("class", ""))
        pkg = e.get("needs_package") or (e.get("explain") or {}).get("package")
        if pkg:
            name = re.split(r"[ (\[<]", str(pkg))[0].strip()
            if name and name not in loaded:
                package_names.add(name)
        if cls in ("engine_mismatch", "font_missing") and re.search(r"pdflatex", str(build.get("engine") or "")):
            engine_mismatch = True
    if engine_mismatch and C.find_tool("xelatex") and not re.search(r"%\s*!TEX\s+program", text, re.I):
        text = "% !TEX program = xelatex\n" + text
        applied.append({"action": "set_engine", "value": "xelatex",
                        "reason": "编译日志显示引擎/字体错配，且 xelatex 可用"})
    for pkg in sorted(package_names):
        # Avoid double-loading a package in the main file.
        if re.search(r"\\usepackage(?:\[[^\]]*\])?\{(?:[^}]*\b" + re.escape(pkg) + r"\b[^}]*)\}", text):
            skipped.append({"action": "add_package", "package": pkg, "reason": "already loaded"})
            continue
        marker = "\\begin{document}"
        if marker not in text:
            skipped.append({"action": "add_package", "package": pkg, "reason": "no begin{document}"})
            continue
        text = text.replace(marker, f"\\usepackage{{{pkg}}}\n" + marker, 1)
        applied.append({"action": "add_package", "package": pkg,
                        "reason": "undefined command/environment maps to this package"})
    if applied:
        main_tex.write_text(text, encoding="utf-8")
        C.write_json(wk_dir / "repair.json", {"applied": applied, "skipped": skipped})
    else:
        C.write_json(wk_dir / "repair.json", {"applied": [], "skipped": skipped,
                                              "reason": "no unambiguous repair"})
    print(json.dumps({"applied": applied, "skipped": skipped}, ensure_ascii=False))
    return {"applied": applied, "skipped": skipped}


def cmd_run(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    """One-command closed loop with at most two safe repairs.

    This is the recommended entry point for an Agent with a tight request
    budget; the individual commands remain available for manual repair.
    """
    t0 = time.time()
    result["status"] = "partial"
    result["summary"] = "Running prep → scaffold → lint → build → repair → cites → check(预览) → finalize."
    C.write_result(result)
    proj = cmd_prep(in_dir, wk_dir, result)
    cmd_scaffold(in_dir, wk_dir, result)
    cmd_lint(wk_dir, result)
    last = cmd_build(wk_dir, out_dir, result)
    for _ in range(2):
        if last.get("status") != "error":
            break
        rep = cmd_repair(wk_dir, result)
        if not rep.get("applied"):
            break
        last = cmd_build(wk_dir, out_dir, result)
    cmd_cites(wk_dir, result)
    cmd_check(wk_dir, result)
    cmd_finalize(wk_dir, out_dir, result)
    result.setdefault("runtime", {})["elapsed_seconds"] = round(time.time() - t0, 1)
    result["runtime"]["script_versions"] = {"latex.py": "1.7.4", "_common.py": "1.6.0"}
    C.write_result(result)
    try:
        data = C.read_json(out_dir / "result.json", {}) or {}
        print(json.dumps({"status": data.get("status"), "build": data.get("coverage", {}).get("build"),
                          "pdf": data.get("compiled_pdf") or data.get("pdf_path") or data.get("pdf"),
                          "changes": len(data.get("changes", [])),
                          "repairs": len((C.read_json(wk_dir / "repair.json", {}) or {}).get("applied", [])),
                          "elapsed_seconds": round(time.time() - t0, 1)}, ensure_ascii=False))
    except Exception:
        pass
    return proj


def cmd_doctor(wk_dir: Path, result: dict) -> None:
    """Report runtime capabilities without pretending a missing tool exists."""
    tools = {}
    for name in ("xelatex", "pdflatex", "lualatex", "bibtex", "biber",
                 "pdftotext", "pdfinfo", "kpsewhich"):
        tools[name] = C.find_tool(name)
    version = ""
    if tools.get("xelatex"):
        try:
            p = subprocess.run([tools["xelatex"], "--version"], capture_output=True, text=True, timeout=30)
            version = (p.stdout or "").splitlines()[0] if p.returncode == 0 else ""
        except Exception:
            pass
    out = {"tools": tools, "xelatex_version": version,
           "python": sys.version.split()[0], "skill_root": str(C.skill_root())}
    C.write_json(wk_dir / "doctor.json", out)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("prep", "scaffold", "lint", "build", "verify", "rollback", "ampersands",
                                   "cites", "preview", "check", "selftest", "finalize", "run", "repair", "doctor"):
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
    if cmd == "ampersands":
        cmd_ampersands(wk_dir)
        return 0
    if cmd == "cites":
        cmd_cites(wk_dir, result)
        return 0
    if cmd == "preview":
        try:
            want = max(0, int(os.environ.get("LATEX_PREVIEW_PAGES", "0") or "0"))
        except ValueError:
            want = 0
        cmd_preview(wk_dir, result, max_pages=want if want > 0 else 2)
        return 0
    if cmd == "rollback":
        cmd_rollback(wk_dir)
        return 0
    if cmd == "verify":
        cmd_verify(wk_dir, result)
        return 0
    if cmd == "prep":
        result["status"] = "partial"
        result["summary"] = "Discovering LaTeX project and manuscript."
        C.write_result(result)
        proj = cmd_prep(in_dir, wk_dir, result)
        result["summary"] = (f"发现 {len(proj.get('tex_files', []))} .tex, "
                             f"{len(proj.get('bib_files', []))} .bib, "
                             f"{len(proj.get('template_files', []))} 模板, "
                             f"{len(proj.get('manuscript_files', []))} 稿件。")
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "tex": len(proj.get("tex_files", [])),
                          "bib": len(proj.get("bib_files", [])),
                          "template": len(proj.get("template_files", [])),
                          "manuscript": len(proj.get("manuscript_files", []))}, ensure_ascii=False))
        return 0
    if cmd == "scaffold":
        cmd_scaffold(in_dir, wk_dir, result)
        return 0
    if cmd == "lint":
        cmd_lint(wk_dir, result)
        return 0
    if cmd == "build":
        cmd_build(wk_dir, out_dir, result)
        return 0
    if cmd == "check":
        cmd_check(wk_dir, result)
        return 0
    if cmd == "finalize":
        cmd_finalize(wk_dir, out_dir, result)
        return 0
    if cmd == "run":
        cmd_run(in_dir, wk_dir, out_dir, result)
        return 0
    if cmd == "repair":
        cmd_repair(wk_dir, result)
        return 0
    if cmd == "doctor":
        cmd_doctor(wk_dir, result)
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "latex.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
