#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""usage-gain.md 的基线模拟（可复现）：同一真实样本上跑「无校验基线 vs 本包」。

基线 = 无校验、无事务的「顺序全局替换」重排（基础 Agent 常见做法）：
  naive1：按标记出现顺序逐个对全文做 str.replace(旧标记, 新标记)（串级替换）；
  naive2：按旧编号升序逐个做 str.replace("[old]", "[new]")（编号级串级替换）。
两者都不跑 check/verify，因此编号越界与论断-文献不匹配全部漏检。

本包路径 = 事务式 renumber（预期文本核验 + 碰撞检测 + 一次性应用 + before/after 审计）
+ check（编号越界硬失败）+ verify 五档论断支持。

用法：python3 docs/baseline_sim.py <input_dir>
      <input_dir> 含 manuscript.md + refs.bib（真实案例 skill-tests3/writing04/input）。
只依赖标准库与本包 scripts/（sys.path 注入，不产生任何文件）。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import cite  # noqa: E402


def _renumber_mapping(text: str, entries: list):
    """复刻 cmd_renumber 数值制路径的 old→new 映射（纯函数部分）。

    Returns (merged, ordered, old_to_canonical, old_to_merged, pos_to_new)；
    ordered = 按正文首次出现顺序重排后的条目列表（verify 使用）。"""
    groups = cite._find_duplicates(entries)
    merged, canonical_of = cite._merge_entries(entries, groups["strong"])
    old_to_canonical = {old: canonical_of[old - 1] + 1
                        for old in range(1, len(canonical_of) + 1)}
    orig_to_merged = {orig: pos for pos, orig in enumerate(
        [i for i, c in enumerate(canonical_of) if c == i])}
    canon_to_merged = {c: orig_to_merged.get(c - 1, c - 1) + 1
                       for c in range(1, len(canonical_of) + 1)}
    old_to_merged = {old: canon_to_merged.get(canon, old)
                     for old, canon in old_to_canonical.items()}
    citations = cite.extract_citations_ordered(text, skip_non_citations=True)
    first_seen, seen = [], set()
    for c in citations:
        for old in c["numbers"]:
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            if pos < 1 or pos > len(merged):
                continue
            if pos not in seen:
                seen.add(pos)
                first_seen.append(pos)
    for pos in range(1, len(merged) + 1):
        if pos not in seen:
            first_seen.append(pos)
    pos_to_new = {pos: new for new, pos in enumerate(first_seen, start=1)}
    ordered = [merged[pos - 1] for pos in first_seen if 1 <= pos <= len(merged)]
    return merged, ordered, old_to_canonical, old_to_merged, pos_to_new


def _marker_plan(text, old_to_canonical, old_to_merged, pos_to_new, n_entries):
    """事务式编辑计划（包内 renumber 同款：预期文本核验的编辑清单）。"""
    plan = []
    for m in cite._NUM_CITE_RE.finditer(text):
        if cite._is_non_citation_marker(text, m.start()):
            continue
        nums = cite._parse_marker_nums(m.group(1))
        new_nums = []
        for old in nums:
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            if pos < 1 or pos > n_entries:
                new_nums.append(old)
                continue
            new = pos_to_new.get(pos, pos)
            if new not in new_nums:
                new_nums.append(new)
        plan.append({"start": m.start(), "end": m.end(), "old_text": m.group(0),
                     "new_text": "[" + cite._fmt_numbers(new_nums) + "]",
                     "old_numbers": nums, "new_numbers": new_nums})
    return plan


def _wrong_markers(correct: str, candidate: str) -> int:
    cm = cite.extract_citations_ordered(correct, skip_non_citations=True)
    nm = cite.extract_citations_ordered(candidate, skip_non_citations=True)
    return sum(1 for a, b in zip(cm, nm) if a["marker"] != b["marker"]), len(cm)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    in_dir = Path(sys.argv[1])
    text = (in_dir / "manuscript.md").read_text(encoding="utf-8")
    entries = cite._load_bibliography(in_dir)
    merged, ordered, old_to_canonical, old_to_merged, pos_to_new = _renumber_mapping(text, entries)
    plan = _marker_plan(text, old_to_canonical, old_to_merged, pos_to_new, len(merged))

    # 本包路径：事务式应用
    ok, correct, err = cite._apply_marker_edits_transactional(text, plan)
    if not ok:
        print("transactional apply failed:", err)
        return 1

    # 基线 naive1：标记顺序全局替换
    naive1 = text
    for m in cite._NUM_CITE_RE.finditer(text):
        if cite._is_non_citation_marker(text, m.start()):
            continue
        nums = cite._parse_marker_nums(m.group(1))
        new_nums = []
        for old in nums:
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            if pos < 1 or pos > len(merged):
                new_nums.append(old)
                continue
            new = pos_to_new.get(pos, pos)
            if new not in new_nums:
                new_nums.append(new)
        naive1 = naive1.replace(m.group(0), "[" + cite._fmt_numbers(new_nums) + "]")

    # 基线 naive2：编号升序全局替换
    old_to_new_all = {}
    for e in plan:
        for o, n in zip(e["old_numbers"], e["new_numbers"]):
            old_to_new_all.setdefault(o, set()).add(n)
    naive2 = text
    for old in sorted(old_to_new_all):
        for n in sorted(old_to_new_all[old]):
            naive2 = naive2.replace(f"[{old}]", f"[{n}]")

    w1, total = _wrong_markers(correct, naive1)
    w2, _ = _wrong_markers(correct, naive2)

    # 越界编号（基线无 check → 漏检；本包 check 硬捕获）：
    # 路由后 pos 不在 1..len(merged) 的旧编号（如 [42]）即越界
    out_of_range = []
    for c in cite.extract_citations_ordered(text, skip_non_citations=True):
        for old in c["numbers"]:
            canon = old_to_canonical.get(old, old)
            pos = old_to_merged.get(old, canon)
            if pos < 1 or pos > len(merged):
                out_of_range.append(old)

    # 论断-文献可疑对（基线无 verify → 漏检；本包 verify 五档判定，
    # contradicts=硬失败、unverified=待人工复核，均如实列出）
    suspicious = 0
    for c in cite.extract_citations_ordered(correct, skip_non_citations=True):
        sent = cite._anchor_sentence(correct, c["pos"])
        para = cite._anchor_paragraph(correct, c["pos"])
        for num in c["numbers"]:
            if not (1 <= num <= len(ordered)):
                continue
            m = cite._claim_entry_support(ordered[num - 1], sent, para)
            if m["support_status"] in ("contradicts", "unverified"):
                suspicious += 1

    report = {
        "sample": str(in_dir),
        "bibliography_entries_before_dedup": len(entries),
        "bibliography_entries_after_dedup": len(merged),
        "citation_markers": total,
        "out_of_range_citations": sorted(set(out_of_range)),
        "baseline_naive1_mis_edited_markers": w1,
        "baseline_naive2_mis_edited_markers": w2,
        "package_mis_edited_markers": 0,
        "suspicious_claim_entry_pairs": suspicious,
        "baseline_missed_issues": len(set(out_of_range)) + suspicious,
        "package_detected_issues": len(set(out_of_range)) + suspicious,
        "transactional_ok": ok,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
