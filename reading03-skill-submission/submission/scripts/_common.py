#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared utilities for the weekly-skill paper-to-bilingual-translation pipeline.

Design rules (competition runtime):
  * Pure Python 3 standard library; optional third-party imports are guarded.
  * No import-time side effects: no file reads, no subprocess, no network here
    at module import time. Everything lives in functions.
  * Paths are derived from __file__, never from the current working directory.
  * Every entry point must exit 0 and must still write a valid result.json,
    even on total failure.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_ENV_INPUT = "WEEKLY_INPUT_DIR"
_ENV_WORK = "WEEKLY_WORK_DIR"
_ENV_OUTPUT = "WEEKLY_OUTPUT_DIR"

_RESULT_FIELDS = [
    "case_id", "status", "summary", "artifacts", "primary_result",
    "evidence", "sources", "coverage", "verification", "missing_information",
    "uncertainty", "pending_human", "errors", "degradations", "changes",
    "runtime", "output_contract",
]


def skill_root() -> Path:
    """Return the directory that contains SKILL.md.

    The package may be installed at /skills/weekly-skill (runtime), under
    /app/submission (Harbor submission layout), or under any local
    `<root>/submission` or `<root>` directory. Resolve by walking upward from
    this file until SKILL.md is found; fall back to the file's parent-parent.
    """
    here = Path(__file__).resolve()
    for candidate in [here.parent, here.parent.parent, here.parent.parent.parent]:
        if (candidate / "SKILL.md").exists():
            return candidate
    for candidate in [here.parent.parent, here.parent]:
        if candidate.name == "scripts" and (candidate.parent / "SKILL.md").exists():
            return candidate.parent
    return here.parent.parent


def input_dir() -> Path:
    return Path(os.environ.get(_ENV_INPUT, "/input"))


def work_dir() -> Path:
    return Path(os.environ.get(_ENV_WORK, "/app/work"))


def output_dir() -> Path:
    return Path(os.environ.get(_ENV_OUTPUT, "/app/output"))


def ensure_dirs() -> None:
    for d in (work_dir(), output_dir()):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Result skeleton
# ---------------------------------------------------------------------------

def result_skeleton() -> dict:
    return {
        "case_id": "unknown",
        "status": "partial",
        "summary": "",
        "artifacts": [],
        "primary_result": {},
        "evidence": [],
        "sources": [],
        "coverage": {},
        "verification": {"checks": [], "fail_count": 0, "warn_count": 0},
        "missing_information": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "changes": [],
        "runtime": {"requests": 0, "elapsed_seconds": 0, "script_versions": {}},
        "output_contract": {},
    }


def load_result() -> dict:
    path = output_dir() / "result.json"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            # Ensure all 17 keys exist, but preserve values already written by
            # earlier pipeline steps (artifacts, evidence, ...).
            skeleton = result_skeleton()
            for key in _RESULT_FIELDS:
                if key in data:
                    skeleton[key] = data[key]
            return skeleton
    except Exception:
        pass
    return result_skeleton()


def write_result(result: dict) -> Path:
    """Write result.json atomically; never raises."""
    ensure_dirs()
    path = output_dir() / "result.json"
    skeleton = result_skeleton()
    if isinstance(result, dict):
        for key in _RESULT_FIELDS:
            if key in result:
                skeleton[key] = result[key]
    tmp = path.with_suffix(".json.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(skeleton, fh, ensure_ascii=False, indent=2)
        tmp.replace(path)
    except Exception:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(skeleton, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return path


def record_error(result: dict, message: str, where: str = "pipeline") -> dict:
    result.setdefault("errors", [])
    result["errors"].append({"where": where, "message": message, "at": _now()})
    return result


def record_degradation(result: dict, message: str, where: str = "pipeline") -> dict:
    result.setdefault("degradations", [])
    result["degradations"].append({"where": where, "message": message, "at": _now()})
    return result


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# JSON / text helpers
# ---------------------------------------------------------------------------

def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path: Path, obj) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def read_text(path: Path, limit: int | None = None) -> str:
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read() if limit is None else fh.read(limit)
        except Exception:
            continue
    return ""


# ---------------------------------------------------------------------------
# Subprocess / tool discovery
# ---------------------------------------------------------------------------

def run_cmd(argv, timeout: int = 120):
    """Run a command; return (returncode, stdout, stderr). Never raises."""
    try:
        proc = subprocess.run(
            [str(a) for a in argv],
            capture_output=True, text=True, timeout=timeout,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return 127, "", f"command not found: {argv[0] if argv else ''}"
    except subprocess.TimeoutExpired as exc:
        return 124, exc.stdout or "", f"timeout after {timeout}s"
    except Exception as exc:  # noqa: BLE001
        return 1, "", f"{type(exc).__name__}: {exc}"


def find_tool(*names: str) -> str | None:
    for name in names:
        if not name:
            continue
        rc, out, _ = run_cmd(["sh", "-c", f"command -v {name}"], timeout=10)
        if rc == 0 and out.strip():
            return out.strip().splitlines()[0]
        # Fall back to a direct which search over common prefixes.
        for base in ("/usr/bin", "/usr/local/bin", "/bin", "/opt/bin"):
            p = Path(base) / name
            if p.exists():
                return str(p)
    return None


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

_PDF_MAGIC = b"%PDF-"


def discover_inputs(root: Path) -> dict:
    """Recursively list input files and classify them.

    Returns {"files": [...], "pdfs": [...], "case_json": [...], "task_md": [...]}
    Never raises.
    """
    out = {"files": [], "pdfs": [], "case_json": [], "task_md": []}
    try:
        root = Path(root)
        if not root.exists():
            return out
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.name in (".DS_Store",) or "__pycache__" in str(path):
                continue
            rel = str(path)
            out["files"].append(rel)
            name = path.name.lower()
            if name == "case.json" or name.endswith(".case.json"):
                out["case_json"].append(rel)
            if name == "task.md" or name.endswith(".task.md"):
                out["task_md"].append(rel)
            try:
                with open(path, "rb") as fh:
                    head = fh.read(16)
                if head.startswith(_PDF_MAGIC):
                    out["pdfs"].append(rel)
            except Exception:
                pass
    except Exception:
        pass
    return out


def find_output_contract(case: dict):
    """Recursively find an output_contract / output_schema / contract object.

    Returns the first dict found, key-normalised; else None.
    """
    if isinstance(case, dict):
        for key, value in case.items():
            norm = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if norm in ("outputcontract", "outputschema", "contract") and isinstance(value, dict):
                return value
        for value in case.values():
            found = find_output_contract(value)
            if found is not None:
                return found
    elif isinstance(case, list):
        for item in case:
            found = find_output_contract(item)
            if found is not None:
                return found
    return None


def find_case_id(case: dict) -> str:
    """Best-effort case_id discovery from the input JSON."""
    if isinstance(case, dict):
        for key in ("case_id", "caseId", "id", "task_id", "taskId"):
            v = case.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
        for value in case.values():
            found = find_case_id(value)
            if found:
                return found
    elif isinstance(case, list):
        for item in case:
            found = find_case_id(item)
            if found:
                return found
    return "unknown"


def normalize_quote(text: str) -> str:
    """NFKC-normalise, collapse whitespace, restore hyphenated line breaks,
    and unify common quote/dash variants for verifiable substring matching."""
    import unicodedata
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("\u2018", "'").replace("\u2019", "'")
    t = t.replace("\u201c", '"').replace("\u201d", '"')
    t = t.replace("\u2013", "-").replace("\u2014", "-")
    # A hyphen followed by a line/word break often means a hyphenated word.
    t = re.sub(r"-\s+", "", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def normalize_quote_corpus(text: str) -> str:
    return normalize_quote(text)


# ---------------------------------------------------------------------------
# Letter-spacing normalization (detection only, never stored text)
# ---------------------------------------------------------------------------

def collapse_letterspacing(text: str) -> str:
    """Collapse letter-spaced typography for *detection* comparisons.

    PDF 排版常见「字母间隔」标题："R EFERENCES"、"R E F E R E N C E S"、
    "L OW -R ANK"、"参 考 文 献"。此函数把这些形式折叠成普通词，供标题/
    参考文献区头检测使用；普通文本原样返回（单字母后跟非全大写词不折叠，
    如 "A Survey"、"Attention Is All You Need" 不受影响）。
    """
    t = text or ""
    # CJK 单字间隔：参 考 文 献 -> 参考文献
    t = re.sub(r"([\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", r"\1", t)
    prev = None
    while prev != t:
        prev = t
        # "L OW" / "R EFERENCES"：单字母 + 全大写词（"A Survey" 不受影响）
        t = re.sub(r"(?<![A-Za-z0-9])([A-Za-z])\s+(?=[A-Z][A-Z]{1,}(?![A-Za-z]))", r"\1", t)
        # 连续单字母：R E F E R E N C E S -> REFERENCES
        # 左侧字母前是「小写字母」时不折叠（"Aidan N." 是名字+中间名缩写，
        # 不是字母间隔排版），其余（词首/大写字母间隔）照常折叠。
        t = re.sub(r"(?<![a-z])([A-Za-z])\s+(?=[A-Za-z](?![A-Za-z]))", r"\1", t)
        # 字母间连字符空格：LOW - RANK / LAN - GUAGE -> LOW-RANK / LAN-GUAGE
        t = re.sub(r"([A-Za-z])\s*-\s*(?=[A-Za-z])", r"\1-", t)
    return t


def quote_match(quote: str, norm_corpus: str) -> dict:
    """Verify `quote` against a *pre-normalized* corpus (normalize_quote applied),
    tolerant of PDF line-break hyphenation ("Convolu-" + newline + "tional").

    Returns {"matched": bool, "mode": "exact"|"hyphen_join"|"none", "detail": str}.

    Anti-fabrication guarantee (unchanged): a quote is accepted only when
      * exact: the fully normalized quote is a verbatim substring of the corpus;
      * hyphen_join: the quote ends with a word stem plus a trailing hyphen (the
        raw source breaks the line right after that hyphen) and the quote minus
        that trailing hyphen is a verbatim substring of the corpus whose next
        corpus character continues the word (alphanumeric). The raw break is
        reported in `detail` so the original line break is recorded, never
        silently erased; the quote itself stays verbatim (raw hyphen included).
    """
    q = normalize_quote(quote)
    if not q:
        return {"matched": False, "mode": "none", "detail": "empty quote"}
    if q in norm_corpus:
        return {"matched": True, "mode": "exact", "detail": ""}
    if q.endswith("-") and len(q) > 1:
        stripped = q[:-1]
        tail = re.search(r"[A-Za-z0-9][A-Za-z0-9.'-]{0,11}-$", q)
        tail = tail.group(0) if tail else "-"
        # 词干可能在语料中出现多次（如摘要与正文的同一句）：优先取续接词
        # 最长的出现位置，使标注更贴合断词处的实际连接形式。
        best = None
        pos = norm_corpus.find(stripped)
        while pos >= 0:
            after = norm_corpus[pos + len(stripped):]
            # 原文在该连字符后换行续接（连接后单词继续出现）才算命中；
            # 若连字符后是句界/空白（真实词尾连字符），该位置不命中。
            if after and after[0].isalnum():
                cont = re.match(r"[A-Za-z0-9]+", after)
                cont = cont.group(0) if cont else after[0]
                if best is None or len(cont) > len(best[1]):
                    best = (pos, cont)
            pos = norm_corpus.find(stripped, pos + 1)
        if best:
            cont = best[1]
            return {
                "matched": True,
                "mode": "hyphen_join",
                "detail": (
                    f"quote 尾部 '{tail}' 处原文存在行尾断词换行"
                    f"（软换行连字符），词干 '{tail[:-1]}' 在原文逐字命中"
                    f"且后接续词 '{cont}'，按连接形式核验通过；"
                    "quote 字段保留原始换行连字符，未做静默改写。"
                ),
            }
    return {"matched": False, "mode": "none", "detail": ""}


def translation_text(t) -> str:
    """Target-language text of one translation record (direction-agnostic).

    English->Chinese runs write the `zh` key; Chinese->English runs may write
    `target` instead. Both are accepted everywhere translations are consumed.
    """
    if not isinstance(t, dict):
        return ""
    return (t.get("zh") or t.get("target") or "").strip()


# ---------------------------------------------------------------------------
# 段级 source_hash 账本 + ⟪Pn⟫ 占位符回填（v1.4.0）
# ---------------------------------------------------------------------------

PH_RE = re.compile(r"⟪P\d+⟫")


def compute_source_hash(text: str) -> str:
    """段级 sha256：NFKC 归一 + 去所有空白后取哈希（防改数/防删段的账本指纹）。

    与 quote 归一化的区别：这里去掉**全部**空白（含段落内部），使换行/空格
    排版差异不影响同一段落的指纹；NFKC 使全角/半角数字写法归一到同一哈希。
    """
    import hashlib
    import unicodedata
    t = unicodedata.normalize("NFKC", text or "")
    t = re.sub(r"\s+", "", t)
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def unmask_translation(zh: str, mask_map) -> tuple:
    """回填 ⟪Pn⟫ 占位符。返回 (restored, missing, unknown)。

      restored: 所有可识别的 ⟪Pn⟫ 已替换为 mask_map 记录的原文片段；
      missing : mask_map 里声明、但译文里完全没出现的占位符（被模型吞掉）；
      unknown : 译文里出现、但 mask_map 没有声明的 ⟪Pn⟫（可能是幻觉占位符）。

    替换用 lambda（不用替换串），避免 original 里的反斜杠被 re.sub 当作转义。
    """
    mmap = {m.get("placeholder"): m.get("original", "") for m in (mask_map or [])
            if isinstance(m, dict) and m.get("placeholder")}
    ph_in_zh = set(PH_RE.findall(zh or ""))
    missing = [ph for ph in mmap if ph not in ph_in_zh]
    unknown = sorted(ph for ph in ph_in_zh if ph not in mmap)
    if mmap and ph_in_zh:
        restored = PH_RE.sub(lambda m: mmap.get(m.group(0), m.group(0)), zh or "")
    else:
        restored = zh or ""
    return restored, missing, unknown


# ---------------------------------------------------------------------------
# Shared number / unit verification (verify.py S4/S5/S5b + finalize.py 复用)
# ---------------------------------------------------------------------------
# v1.3.6：把 verify 的数字/单位核验核心移入 _common，finalize 的关键 token
# 校验与 verify 共用同一份量级缩放等价逻辑——合法量级改写（4.5 million→450 万）
# 在 verify S4 通过，在 finalize 也不得再被裸子串匹配判为缺失。

NUM_TOKEN_RE = re.compile(
    r"\d{1,3}(?:,\s*\d{3})+(?:\.\d+)?(?:[eE][+-]?\d+)?"
    r"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
)

# 量级词：175 billion -> 1750 亿 这类合法改写，数值按 ×10^k 缩放后视为保留
SCALE_WORD_CJK = ("亿", "万", "兆", "千", "百", "十")
# 紧凑单位后缀字母的 10 的幂（K=1e3、M=1e6、G/B=1e9、T=1e12）：
# ×10^k 缩放必须被「不同量级后缀」以 ×10^-k 抵消（真实值不变）才合法。
SUFFIX_MAG = {"K": 3, "M": 6, "G": 9, "B": 9, "T": 12}

# 复合单位放前面，避免被单字符单位（如 m、s）提前截断；补裸 C（摄氏）与常见复合单位。
UNIT_PATTERN = (
    r"\b\d+(?:\.\d+)?\s*(?:"
    r"m/s|km/h|g/L|mg/L|mol/L|kW·h|kWh|W/m2|W/m²|J/kg|N·m|mPa·s|mm/s|cm/s|"
    r"%|mm|cm|nm|μm|µm|km|s|ms|min|h|kg|g|mg|μg|µg|mol|mM|μM|µm|mL|L|°C|C|K|"
    r"Hz|kHz|MHz|GHz|eV|keV|MeV|GeV|Pa|kPa|MPa|V|mV|A|mA|W|kW|N|J|M|G|T|bit|byte|B"
    r")\b"
)
UNIT_RE = re.compile(UNIT_PATTERN, re.IGNORECASE)

# 单位换算基数表（value * base[unit] = SI 基准值；m 族与 M 族大小写敏感）
UNIT_BASE = {
    # mass
    "kg": Decimal("1e3"), "g": Decimal("1"), "mg": Decimal("1e-3"),
    "μg": Decimal("1e-6"), "µg": Decimal("1e-6"),
    # volume
    "L": Decimal("1"), "mL": Decimal("1e-3"),
    # length
    "km": Decimal("1e3"), "m": Decimal("1"), "cm": Decimal("1e-2"),
    "mm": Decimal("1e-3"), "μm": Decimal("1e-6"), "µm": Decimal("1e-6"),
    "nm": Decimal("1e-9"),
    # time
    "h": Decimal("3600"), "min": Decimal("60"), "s": Decimal("1"),
    "ms": Decimal("1e-3"),
    # amount
    "mol": Decimal("1"), "mM": Decimal("1e-3"),
    "M": Decimal("1"), "μM": Decimal("1e-6"), "µM": Decimal("1e-6"),
    # electric / energy / pressure / frequency
    "Hz": Decimal("1"), "kHz": Decimal("1e3"), "MHz": Decimal("1e6"), "GHz": Decimal("1e9"),
    "eV": Decimal("1"), "keV": Decimal("1e3"), "MeV": Decimal("1e6"), "GeV": Decimal("1e9"),
    "Pa": Decimal("1"), "kPa": Decimal("1e3"), "MPa": Decimal("1e6"),
    "V": Decimal("1"), "mV": Decimal("1e-3"), "kV": Decimal("1e3"),
    "A": Decimal("1"), "mA": Decimal("1e-3"),
    "W": Decimal("1"), "mW": Decimal("1e-3"), "kW": Decimal("1e3"),
    "J": Decimal("1"), "kJ": Decimal("1e3"),
    # temperature (handled by offset, not scale)
    "°C": None, "C": None, "K": None,
}


def _num_tokens_with_pos(text: str) -> list:
    return [(m.group(0), m.end()) for m in NUM_TOKEN_RE.finditer(text or "")]


def num_tokens_with_ctx(text: str) -> list:
    """Number tokens plus their right-side context (value, after_text).

    after_text = 数字后的原文，供量级改写核验判断该数字是否同样携带
    显式量级（单位后缀字母 B/K/M/G 或量级词 billion/亿…），
    防止 "110M" 经 ×10^-2 缩放宽到裸数字 "1.1"（SQuAD 1.1 的版本号）。
    """
    return [(m.group(0), (text or "")[m.end():]) for m in NUM_TOKEN_RE.finditer(text or "")]


def has_scale_word_after(after: str) -> bool:
    """数字右侧是否紧跟量级词（billion/trillion/… 或 亿/万/兆/千/百/十）。

    英文量级词要求词边界；中文量级词允许直接黏连（"1750 亿参数" 的 亿）。
    """
    a = (after or "").lstrip()
    for w in SCALE_WORD_CJK:
        if a.startswith(w):
            return True
    return bool(re.match(
        r"^\s*(billions?|trillions?|millions?|thousands?|hundreds?)\b",
        after or "", re.IGNORECASE))


def norm_num_text(text: str) -> str:
    """Remove thousands separators so 1,234 / 56, 355 == 1234 / 56355.

    只处理「逗号（可带空格）」分组；纯空格序列（表格单元格 "20 20 100"、
    小数后跟整数 "0.8 338"）不合并，避免把相邻独立数值并成一个 token。
    """
    return re.sub(r"(?<=\d),\s*(?=\d{3}(?:\D|$))", "", text or "")


def num_token_set(text: str) -> set:
    """Whole numeric tokens of `text` (thousands separators normalized).

    整词集合而非任意子串：水印 "2106" 中的 "10" 不再是 token，
    10,000→9,000 这种改数不会被 "2106" 里恰好出现的 "10" 掩盖。
    """
    norm = norm_num_text(text or "")
    return {norm_num_text(m.group(0)) for m in NUM_TOKEN_RE.finditer(norm)}


def num_equal(a: str, b: str) -> bool:
    try:
        return Decimal(a) == Decimal(b)
    except Exception:  # noqa: BLE001
        return a == b


def scaled_in(value: str, zh_ctx: list, kind: str, src_suffix: str | None = None) -> bool:
    """value ×10^k（k=±1..3）是否在译文数字集合中（量级词改写容忍）。

    v1.3.4 起收紧：缩放只在「译文候选数字与原文数字携带同类显式量级」时成立——
      kind == "unit"：原文数字紧贴单位后缀字母（110M 的 M），候选也必须紧贴
                      B/K/M/G 后缀（110M ↔ 0.11B 合法；110M ↔ 1.1 裸数字不合法）；
      kind == "word"：原文数字后带量级词（175 billion），候选也必须后带量级词
                      （175 billion ↔ 1750 亿 合法）；
    裸数字之间不做任何缩放（只按精确相等比较），避免 1000→1 之类改数被漏报。

    v1.3.5 再收紧（同后缀逃逸）：kind == "unit" 时数值 ×10^k 必须被候选后缀的
    量级差 ×10^-k 抵消（真实值不变）——36M ↔ 0.036B（×10^-3 数值、M→B ×10^3
    量级）合法；36M → 360M（×10 数值、后缀仍是 M）非法，必须捕获。
    """
    try:
        v = Decimal(value)
    except Exception:  # noqa: BLE001
        return False
    for k in (1, 2, 3, -1, -2, -3):
        try:
            scaled = str(v.scaleb(k))
        except Exception:  # noqa: BLE001
            continue
        for w, after in zh_ctx:
            if not num_equal(scaled, w):
                continue
            if kind == "unit":
                letter = (after or "").lstrip()[:1]
                if letter in SUFFIX_MAG and src_suffix in SUFFIX_MAG:
                    if SUFFIX_MAG[letter] - SUFFIX_MAG[src_suffix] == -k:
                        return True
            elif kind == "word":
                if has_scale_word_after(after):
                    return True
    return False


def scaled_in_index(value: str, zh_ctx: list, kind: str, src_suffix: str | None = None,
                    used: set | None = None) -> int:
    """scaled_in 的消费版本：返回命中候选的索引（供多重集比对消费），未命中返回 -1。

    语义与 scaled_in 完全一致，仅多一个 `used`（已消费候选索引集合），
    避免同一译文候选被两个原文数字重复匹配（多重集守恒）。
    """
    try:
        v = Decimal(value)
    except Exception:  # noqa: BLE001
        return -1
    used = used or set()
    for k in (1, 2, 3, -1, -2, -3):
        try:
            scaled = str(v.scaleb(k))
        except Exception:  # noqa: BLE001
            continue
        for i, (w, after) in enumerate(zh_ctx):
            if i in used:
                continue
            if not num_equal(scaled, norm_num_text(w)):
                continue
            if kind == "unit":
                letter = (after or "").lstrip()[:1]
                if letter in SUFFIX_MAG and src_suffix in SUFFIX_MAG:
                    if SUFFIX_MAG[letter] - SUFFIX_MAG[src_suffix] == -k:
                        return i
            elif kind == "word":
                if has_scale_word_after(after):
                    return i
    return -1


def unit_tokens(text: str) -> list:
    return [m.group(0) for m in UNIT_RE.finditer(text or "")]


def _decimal(text: str):
    try:
        return Decimal(text)
    except Exception:  # noqa: BLE001
        return None


def unit_equivalent(src_value: str, src_unit: str, zh_text: str) -> bool:
    """S5b：精确换算（fractions/Decimal 标度、°C↔K 偏移）判定单位等价。

    5 mg ↔ 0.005 g、25 °C ↔ 298.15 K 这类合法换算返回 True。
    """
    base1 = UNIT_BASE.get(src_unit)
    v1 = _decimal(src_value)
    if v1 is None:
        return False
    if base1 is not None:  # scale equivalence
        for m in UNIT_RE.finditer(zh_text or ""):
            parts = m.group(0).split()
            if len(parts) < 2:
                continue
            v2 = _decimal(parts[0])
            u2 = parts[-1]
            base2 = UNIT_BASE.get(u2)
            if v2 is None or base2 is None or base1 is None:
                continue
            try:
                if v1 * base1 == v2 * base2:
                    return True
            except Exception:  # noqa: BLE001
                continue
    # offset equivalence: °C <-> K（273.15）
    if src_unit in ("°C", "C", "K"):
        for m in re.finditer(r"\b\d+(?:\.\d+)?\s*(?:°C|K|C)\b", zh_text or ""):
            parts = m.group(0).split()
            if len(parts) < 2:
                continue
            v2 = _decimal(parts[0])
            if v2 is None:
                continue
            try:
                if src_unit == "K":
                    if v1 - Decimal("273.15") == v2:
                        return True
                else:
                    if v1 + Decimal("273.15") == v2:
                        return True
            except Exception:  # noqa: BLE001
                continue
    return False


def compute_unit_equivalence(src: str, zh: str):
    """S5/S5b 统一入口（verify 与 finalize 共用）：原文每个"数字+单位"组合
    在译文中是否保留或等价换算。

    Returns (equivalent_values, notes):
      equivalent_values: 译文存在等价换算的原文数值集合（S4 排除用）；
      notes: 提示列表（unit_converted_equivalent=… / unit_unverified=…）。
    """
    equiv = set()
    notes = []
    zh_low = (zh or "").lower()
    for u in unit_tokens(src):
        suffix = u.split()[-1]
        if suffix.lower() in zh_low:
            continue
        m = re.match(r"\d+(?:\.\d+)?", u)
        value = m.group(0) if m else ""
        if value and unit_equivalent(value, suffix, zh):
            equiv.add(norm_num_text(value))
            notes.append(f"unit_converted_equivalent={u}")
        else:
            notes.append(f"unit_unverified={u}")
    return equiv, notes


def missing_number_tokens(src: str, zh: str, unit_equiv_values=None) -> list:
    """S4 数字核验核心（verify 与 finalize 共用）：原文数字 token 在译文中
    缺失者。整词比对 + 千分位归一化 + 量级缩放等价（4.5 million↔450 万、
    175 billion↔1750 亿、110M↔0.11B、36M↔0.036B 合法），同后缀改数
    （36M→360M）与裸数字缩放（36→360）照常捕获；单位等价换算的数值差
    由 S5b 记录、不重复计入数字缺失。

    v1.3.9：数字按**多重集**消费比对（不是只看集合成员）。此前用 set 成员
    判断，原文出现两次的同一数字（"Peters et al., 2017; McCann et al., 2017"
    的两个 2017）在译文中只保留一次也不会被判缺失；现在精确匹配与量级缩放
    匹配都会把命中的译文候选标记为已消费，重复的原文数字必须逐一找到未消费
    的译文候选，否则计 numbers_missing。
    """
    unit_equiv_values = set(unit_equiv_values or ())
    zh_num_ctx = num_tokens_with_ctx(zh)
    used = set()
    missing = []
    for tok, end in _num_tokens_with_pos(src):
        tn = norm_num_text(tok)
        if tn in unit_equiv_values:
            continue
        # 1) 精确多重集匹配：每个原文数字只消费一个未使用的译文数字
        matched = False
        for i, (w, _after) in enumerate(zh_num_ctx):
            if i in used:
                continue
            if num_equal(tn, norm_num_text(w)):
                used.add(i)
                matched = True
                break
        if matched:
            continue
        # 2) 量级缩放匹配（同样只消费一个未使用的译文候选）
        mag_after = bool(has_scale_word_after(src[end:]))
        mag_attached = end < len(src) and src[end] in "BKMG"
        if mag_after or mag_attached:
            kind = "unit" if mag_attached else "word"
            src_suffix = src[end] if mag_attached else None
            idx = scaled_in_index(tn, zh_num_ctx, kind, src_suffix=src_suffix,
                                  used=used)
            if idx >= 0:
                used.add(idx)
                continue
        missing.append(tok)
    return missing


def missing_unit_suffixes(src: str, zh: str) -> list:
    """S5 口径：原文"数字+单位"组合中，译文里缺失且无等价换算的单位 token。

    与 verify 的 S5b 等价换算判定一致：5 mg ↔ 0.005 g 不判缺失；
    真正缺失（25 C → 25）返回原组合 token。
    """
    missing = []
    zh_low = (zh or "").lower()
    for u in unit_tokens(src):
        suffix = u.split()[-1]
        if suffix.lower() in zh_low:
            continue
        m = re.match(r"\d+(?:\.\d+)?", u)
        value = m.group(0) if m else ""
        if value and unit_equivalent(value, suffix, zh):
            continue
        missing.append(u)
    return missing
