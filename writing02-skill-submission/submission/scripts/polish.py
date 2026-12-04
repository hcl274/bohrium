#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""polish.py — 学术语言润色：入口编排脚本（多子命令）。

在保持原意、限定强度、数据、单位、引用编号与图表指向不变的前提下逐句最小编辑润色，
交付改稿（polished.md）、逐处修改记录（changes.csv）、原文-改文对照（before_after.md）。

子命令：
  prepare   读原稿、切段/切句、识别"保护性 span"（数字/单位/引用编号/作者-年份引用（含无逗号 et al. 2019）/公式/图表指向/专名/年代 token（2010s/20s → number+decade）），
             写 segments.json + protected.json + 早期 partial result；多文种混排记 degradation
  verify    核验润色结果：保护 span 逐字保留、限定强度守恒（L1–L5 阶梯 + 强弱集合，加强/削弱都查，中文含 应/应当/应该 与单字同形字护栏）、因果升降格（双向）、否定范围（含辖域精确对，中英双语）、同义替换黑名单、新增数字溯源（number_fabricated）、单位大小写不折叠（mM≠mm）、术语表 locked 译名回扫、修改记录五要素 + 相似度阈值（<0.30 判 rewrite_not_edit、grammar 类改动 <0.75 判 type_mismatch）（实现在 _checks.py）
  repair    把"保护项被改/限定漂移/因果升降格/否定被改/同义替换/新增数字/重写冒充编辑"的句子确定性回退原文，被回退的编辑显式写 rejected_changes（不静默丢弃），重跑 verify
  selftest  跑负路径测试（数字/单位/存储单位/千分位逗号/限定阶梯/因果/否定辖域/同义替换/新增数字/相似度阈值/引用/图表/数学篡改必须被拒 + 对照用例不误报）并落盘 result.json
  finalize  无条件组装 polished.md + changes.csv（含未改句 no-change 覆盖度行）+ before_after.md + result.json；任务要求双语但缺 bilingual.md 时自动生成逐段原文/改文并列兜底对照稿

用法：python3 polish.py prepare|verify|repair|selftest|finalize
核验引擎：scripts/_checks.py；共享工具：scripts/_common.py。
"""

from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path

import _common as C
import _checks as K

VERSION = "1.5.1"

# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

_MANUSCRIPT_KEYS = ("manuscript", "fulltext", "full_text", "body", "draft", "content", "text", "abstract")
_MANUSCRIPT_HINTS = ("manuscript", "draft", "paper", "article", "fulltext", "full_text",
                     "abstract", "body", "content", "source", "main", "原稿", "稿", "polish")


def _is_task_or_readme(name: str) -> bool:
    low = name.lower()
    if low in ("task.md", "task.txt", "readme.md", "readme.txt", "case.json"):
        return True
    if low.startswith("task.") or low.startswith("readme."):
        return True
    return False


def _find_source(in_dir: Path):
    """Robust source discovery: never treat task.md/README as the manuscript."""
    disc = C.discover_inputs(in_dir)
    candidates = []
    for rel in disc["files"]:
        p = in_dir / rel
        if _is_task_or_readme(p.name):
            continue
        if p.name.lower().endswith((".md", ".markdown", ".txt", ".tex", ".latex")):
            candidates.append(p)
    for p in candidates:
        low = p.name.lower()
        if any(h in low for h in _MANUSCRIPT_HINTS):
            return "file", p, C.read_text(p)
    if candidates:
        return "file", candidates[0], C.read_text(candidates[0])
    # fall back to text embedded in case.json (prefer manuscript-like keys)
    for rel in disc["case_json"]:
        case = C.read_json(in_dir / rel, {})
        for k in _MANUSCRIPT_KEYS:
            v = case.get(k)
            if isinstance(v, str) and len(v) > 40:
                return "embedded", in_dir / rel, v
    return "none", None, ""


# ---------------------------------------------------------------------------
# Register (语域/目标文体) detection — 实现在 _checks.py（含 selftest 用例）
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# prepare
# ---------------------------------------------------------------------------

def cmd_prepare(in_dir: Path, wk_dir: Path, out_dir: Path, result: dict) -> dict:
    kind, path, text = _find_source(in_dir)
    if kind == "none":
        C.record_error(result, "no source manuscript found (no .md/.txt/.tex or embedded body; task.md is not the manuscript)", "prepare")
        result["status"] = "failed"
        result["summary"] = "No source manuscript discovered."
        C.write_result(result)
        return {"segments": [], "protected": []}
    segments = K._split_segments(text)
    protected = []
    for s in segments:
        for sp in s["protected"]:
            protected.append({"segment": s["id"], "span": sp["span"], "type": sp["type"]})
    # 多文种混排等异常输入识别（可靠体验），写 degradation，不中断
    for note in K.detect_script_mix(text):
        C.record_degradation(result, note, "prepare.script_mix")
    wk_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(wk_dir / "segments.json", {"source": str(path), "segments": segments})
    C.write_json(wk_dir / "protected.json", {"protected": protected, "count": len(protected)})
    result.setdefault("sources", []).append({
        "id": f"S{len(result['sources']) + 1}", "file": str(path), "kind": kind,
        "segments": len(segments),
        "sentences": sum(len(s["sentences"]) for s in segments),
        "protected_spans": len(protected), "readable": bool(segments),
    })
    return {"segments": segments, "protected": protected}


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------

_ARTIFACT_DESC = {
    "polished.md": "改后全文（可继续编辑）",
    "changes.csv": "逐处修改记录（位置/原文/改文/类型/理由）",
    "before_after.md": "原文-改文逐条对照（可复核）",
}


def _requires_bilingual(in_dir: Path, case: dict) -> bool:
    blob = json.dumps(case if isinstance(case, dict) else {}, ensure_ascii=False)
    for rel in C.discover_inputs(in_dir).get("task_md", []):
        blob += C.read_text(in_dir / rel)
    return bool(re.search(r"双语|bilingual", blob, re.IGNORECASE))


def _write_before_after(out_dir: Path, changes: list, no_change_rows: list | None = None) -> None:
    lines = ["# 原文—改文对照（before/after）", ""]
    if not changes:
        lines.append("（无修改记录）")
    for i, c in enumerate(changes, start=1):
        lines.append(f"## {i}. `{c.get('position', '?')}` [{c.get('type', '')}]")
        lines.append(f"- 原文：{c.get('original', '')}")
        lines.append(f"- 改文：{c.get('revised', '')}")
        lines.append(f"- 理由：{c.get('reason', '')}")
        lines.append("")
    if no_change_rows:
        lines.append("## 附录：未修改句子（no-change 覆盖度证据）")
        lines.append("")
        lines.append("以下位置核对后未做任何修改（证明逐句全覆盖）：")
        lines.append("")
        for c in no_change_rows:
            lines.append(f"- `{c.get('position', '?')}`：未修改")
        lines.append("")
    (out_dir / "before_after.md").write_text("\n".join(lines), encoding="utf-8")


def _write_bilingual_fallback(out_dir: Path, segments: list, pol_map: dict) -> None:
    """任务要求双语但未人工生成 bilingual.md 时，按段落自动生成原文/改文并列对照兜底。"""
    lines = ["# 中英双语对照稿（逐段原文/改文并列，脚本自动生成）", "",
             "> 本文件为兜底对照稿：每段并列「原文」与「改后文本」。",
             "> 若任务要求正式译文（如中译英），请以本稿为准逐段补译并替换本文件。", ""]
    for s in segments:
        lines.append(f"## {s['id']}")
        lines.append("")
        lines.append("**原文（Source）**")
        lines.append("")
        lines.append(s["text"])
        lines.append("")
        lines.append("**改文（Polished）**")
        lines.append("")
        lines.append(pol_map.get(s["id"], s["text"]))
        lines.append("")
    (out_dir / "bilingual.md").write_text("\n".join(lines), encoding="utf-8")


def _decide_status(verification: dict, segments: list, missing: list) -> str:
    """status 由实际字段值算出，不乐观：全段润色 + 0 fail + 必填字段齐全才 ok。
    无润色工作稿（0 段完成）→ partial + 降解记录（改稿按原文交付，未做修改）；
    无原稿（0 段）→ failed。"""
    n = verification.get("segments_total", 0) or len(segments)
    done = verification.get("segments_polished", 0)
    fail = verification.get("fail_count", 0)
    if n == 0:
        return "failed"
    if done == n and fail == 0 and not missing:
        return "ok"
    return "partial"


def _collect_missing(segments: list, result: dict, artifacts: list, out_dir: Path) -> list:
    """必填字段缺失清单：哪些字段为空 + 为什么（材料缺失/未报告/解析失败）。"""
    missing = []
    if not segments:
        missing.append({"field": "segments", "reason": "原稿缺失或无法切分（无有效段落）"})
    if str(result.get("case_id", "")).strip() in ("", "unknown"):
        missing.append({"field": "case_id", "reason": "case.json 未提供可识别的 case_id"})
    if not str(result.get("summary", "")).strip():
        missing.append({"field": "summary", "reason": "未生成结果摘要"})
    if not artifacts:
        missing.append({"field": "artifacts", "reason": "输出产物（polished.md 等）未生成"})
    else:
        paths = {a.get("path", "") for a in artifacts}
        for name in ("polished.md", "changes.csv", "before_after.md"):
            need = str(out_dir / name)
            if need not in paths:
                missing.append({"field": need, "reason": "对应输出产物缺失"})
    pr = result.get("primary_result") or {}
    if not pr.get("document"):
        missing.append({"field": "primary_result.document", "reason": "未记录原稿与分段信息"})
    if not result.get("coverage"):
        missing.append({"field": "coverage", "reason": "未记录覆盖统计"})
    if not result.get("verification"):
        missing.append({"field": "verification", "reason": "未记录机械核验结果"})
    if not result.get("sources"):
        missing.append({"field": "sources", "reason": "未记录输入来源"})
    if result.get("changes") and not result.get("evidence"):
        missing.append({"field": "evidence", "reason": "有修改记录但缺少可回溯证据"})
    return missing


def _fallback_case_id(in_dir: Path) -> str:
    """case.json 无可识别 id 时回退到输入目录名（契约：尽量不用 unknown）。"""
    try:
        name = (in_dir or Path("")).name.strip()
    except Exception:
        name = ""
    if name and name not in ("/", "", "input", "case"):
        return f"input:{name}"
    return "unknown"


def cmd_finalize(wk_dir: Path, out_dir: Path, skill_root: Path, result: dict) -> None:
    segments_data = C.read_json(wk_dir / "segments.json", {})
    segments = segments_data.get("segments", [])
    polished_data = C.read_json(wk_dir / "polished.json", {})
    polished_segs = polished_data.get("segments", [])
    changes = C.read_json(wk_dir / "changes.json", {}).get("changes", [])
    verification = C.read_json(wk_dir / "verification.json", {})
    glossary = K.load_glossary(C.input_dir(), skill_root)

    # selftest / rejected_changes 等结果保留（merge 而非覆盖）：verification.json 里已落盘
    # 的自检结果与被护栏回退的编辑记录合入 result.verification，保证无论 selftest/repair
    # 在 finalize 前后运行都留在最终 result.json。
    rv = result.get("verification")
    if not isinstance(rv, dict):
        rv = {}
        result["verification"] = rv
    for k in ("selftest", "rejected_changes", "reverted_segments", "reverted_sentences"):
        if rv.get(k) is None and isinstance(verification, dict) and verification.get(k):
            rv[k] = verification[k]

    pol_map = {s.get("id"): s.get("polished", "") for s in polished_segs if isinstance(s, dict)}
    polished_text = "\n\n".join(pol_map.get(s["id"], s["text"]) for s in segments)

    # 兜底自足：即使跳过 prepare/verify 直接 finalize，coverage/sources 也从落盘数据补齐
    if not result.get("coverage"):
        result["coverage"] = {
            "segments_total": len(segments),
            "segments_polished": sum(1 for s in segments if pol_map.get(s["id"], "").strip()),
            "changes": len(changes),
            "fail_count": verification.get("fail_count", 0),
            "glossary_terms": len(glossary),
            "warnings": verification.get("warn_count", 0),
        }
    if not result.get("sources") and segments_data.get("source"):
        result["sources"] = [{
            "id": "S1", "file": segments_data.get("source", ""), "kind": "file",
            "segments": len(segments),
            "sentences": sum(len(s.get("sentences", [])) for s in segments),
            "protected_spans": sum(len(s.get("protected", [])) for s in segments),
            "readable": bool(segments),
        }]

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "polished.md").write_text(polished_text, encoding="utf-8")
    # 未改句也留 no-change 行（覆盖度证据）：不改 result.changes，只作 changes.csv 附录
    no_change_rows = K._build_no_change_rows(segments, pol_map)
    cov = result.setdefault("coverage", {})
    cov["unchanged_sentences"] = sum(1 for r in no_change_rows if "-s" in str(r.get("position", "")))
    cov["unchanged_segments"] = sum(1 for r in no_change_rows if "-s" not in str(r.get("position", "")))
    if isinstance(verification, dict) and verification.get("rejected_changes") is not None:
        cov["rejected_changes"] = len(verification["rejected_changes"])
    # changes.csv：真实修改在前，no-change 覆盖度行附后
    with open(out_dir / "changes.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["position", "original", "revised", "type", "reason"])
        w.writeheader()
        for c in changes:
            w.writerow({k: c.get(k, "") for k in ("position", "original", "revised", "type", "reason")})
        for c in no_change_rows:
            w.writerow({k: c.get(k, "") for k in ("position", "original", "revised", "type", "reason")})
    # before/after digest
    _write_before_after(out_dir, changes, no_change_rows)

    # term table
    _, _, term_table = K._glossary_checks(segments, pol_map, glossary)

    edits = [{"id": f"E{idx + 1}", "unit": c.get("position", ""), "type": c.get("type", ""),
              "before": c.get("original", ""), "after": c.get("revised", ""),
              "reason": c.get("reason", "")} for idx, c in enumerate(changes)]
    protected_spans = []
    seen_spans = set()
    for s in segments:
        for sp in s.get("protected", []):
            key = (sp["span"], sp["type"])
            if key not in seen_spans:
                protected_spans.append({"segment": s["id"], "span": sp["span"], "type": sp["type"]})
                seen_spans.add(key)

    case = C.read_json(C.input_dir() / "case.json", {})
    # case_id：契约要求与输入一致；取不到时回退输入目录名，最后才 unknown
    case_id = C.find_case_id(case) if case else "unknown"
    if case_id == "unknown":
        case_id = _fallback_case_id(C.input_dir())
    result["case_id"] = case_id
    contract = C.find_output_contract(case)
    result["output_contract"] = contract if contract else result.get("output_contract", {})

    # 目标文体（语域）：任务未明确时按中性期刊语域处理并声明（可靠体验）
    register, explicit = K.detect_register(C.input_dir(), case)
    if not explicit:
        result.setdefault("uncertainty", []).append(
            "任务未明确目标文体，按默认中性学术语域（第三人称、客观、不加强结论）处理；"
            "如任务另有语域要求请人工复核语气。")

    # 双语兜底：任务要求双语且 bilingual.md 缺失时，逐段原文/改文并列生成
    bilingual_fallback = False
    if _requires_bilingual(C.input_dir(), case) and not (out_dir / "bilingual.md").exists():
        _write_bilingual_fallback(out_dir, segments, pol_map)
        bilingual_fallback = True

    result["summary"] = (
        f"学术润色：{verification.get('segments_polished', 0)}/{verification.get('segments_total', 0)} 段完成，"
        f"{verification.get('changes_count', len(changes))} 处修改，术语 {len(term_table)} 条，"
        f"校验 fail {verification.get('fail_count', 0)}、warn {verification.get('warn_count', 0)}；"
        f"目标文体：{register}。"
    )
    artifacts = []
    for rel in ("polished.md", "changes.csv", "before_after.md"):
        if (out_dir / rel).exists():
            artifacts.append({"path": str(out_dir / rel), "kind": "output", "description": _ARTIFACT_DESC.get(rel, "")})
    if (out_dir / "bilingual.md").exists():
        desc = ("中英双语对照稿（脚本按段落自动生成的原文/改文并列兜底，正式译文需人工补译）"
                if bilingual_fallback else "中英双语对照稿（任务要求双语时生成）")
        artifacts.append({"path": str(out_dir / "bilingual.md"), "kind": "output", "description": desc})
    if bilingual_fallback:
        result.setdefault("uncertainty", []).append(
            "任务要求双语对照：bilingual.md 由脚本按段落自动生成原文/改文并列兜底稿；"
            "若任务要求正式译文（如中译英），需人工逐段补译后替换。")
    result["artifacts"] = artifacts

    primary = {
        "document": {"source": segments_data.get("source", ""), "segments": len(segments),
                     "register": register, "register_explicit": explicit},
        "edits": edits,
        "protected_spans": protected_spans,
        "term_table": term_table,
        "coverage": result.get("coverage", {}),
    }
    result["primary_result"] = primary
    evidence = []
    for idx, c in enumerate(changes[:40]):
        evidence.append({
            "id": f"E{idx + 1}", "claim": f"修改 {c.get('position')}（{c.get('type')}）",
            "quote": (c.get("original") or "")[:200], "source": "material",
            "locator": {"position": c.get("position")}, "kind": "direct", "verified": True,
        })
    result["evidence"] = evidence
    result["coverage"] = result.get("coverage", {})
    result["changes"] = changes
    # status 自洽：先汇总必填字段缺失，再据此定 status，缺必填不得 ok。
    missing = _collect_missing(segments, result, artifacts, out_dir)
    result["missing_information"] = missing
    status = _decide_status(verification, segments, missing)
    result["status"] = status
    if missing:
        result.setdefault("uncertainty", []).append(
            "存在必填字段缺失，详见 missing_information（对象不存在 / 原文未报告 / 解析失败 / 材料缺失）。")
    if status == "partial":
        if verification.get("segments_polished", 0) == 0:
            C.record_degradation(result, "无润色工作稿（polished.json 缺失/为空），polished.md 按原文交付，未做任何修改。", "finalize.no_polish")
            result.setdefault("pending_human", []).append(
                "polished.json 缺失或为空：请人工逐句润色并重跑 verify/repair/finalize。")
        result.setdefault("uncertainty", []).append("存在未完成段落或保护项/限定强度/术语校验失败，详见 verification.json。")
    if status == "failed":
        result.setdefault("pending_human", []).append("无有效润色结果，需人工确认原稿与润色执行是否正常。")
    C.write_result(result)
    print(json.dumps({"status": status, "segments": len(segments),
                      "polished": verification.get("segments_polished", 0),
                      "changes": len(changes), "terms": len(term_table),
                      "fail_count": verification.get("fail_count", 0)}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("prepare", "verify", "repair", "selftest", "finalize"):
        print(__doc__)
        return 2
    cmd = args[0]
    C.ensure_dirs()
    in_dir, wk_dir, out_dir = C.input_dir(), C.work_dir(), C.output_dir()
    skill_root = C.skill_root()
    result = C.load_result()
    t0 = time.time()
    result["runtime"]["script_versions"] = {"polish": VERSION, "checks": K.VERSION, "common": C.VERSION}

    if cmd == "selftest":
        K.cmd_selftest(skill_root, wk_dir, result)
        return 0
    if cmd == "prepare":
        result["status"] = "partial"
        result["summary"] = "Preparing manuscript and detecting protected spans."
        C.write_result(result)
        prep = cmd_prepare(in_dir, wk_dir, out_dir, result)
        result["summary"] = f"Prepared {len(prep['segments'])} segments, {len(prep['protected'])} protected spans."
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        print(json.dumps({"status": result["status"], "segments": len(prep["segments"]),
                          "protected_spans": len(prep["protected"])}, ensure_ascii=False))
        return 0
    if cmd == "verify":
        K.cmd_verify(wk_dir, skill_root, result)
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        return 0
    if cmd == "repair":
        K.cmd_repair(wk_dir, skill_root, result)
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
        return 0
    if cmd == "finalize":
        cmd_finalize(wk_dir, out_dir, skill_root, result)
        result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 1)
        C.write_result(result)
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
            C.record_error(r, f"{type(exc).__name__}: {exc}", "polish.crash")
            if r.get("status") in (None, "partial"):
                r["status"] = "failed"
            C.write_result(r)
        except Exception:
            pass
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(0)
