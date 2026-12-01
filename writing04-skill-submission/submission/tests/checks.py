#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端产物断言（供 tests/run_tests.sh 调用）。

用法：
  python3 tests/checks.py <output_dir>          # 全部断言，全部通过退出 0
  python3 tests/checks.py <output_dir> numbering # 仅编号连续断言
"""
import json
import re
import sys
from pathlib import Path


def check_all(out_dir: Path) -> int:
    fails = []

    result_path = out_dir / "result.json"
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: result.json 不可解析: {exc}")
        return 1

    for rel in ("manuscript.md", "bibliography.csv", "bibliography.bib",
                "bibliography.ris", "ledger.csv", "dedup_report.md",
                "citation_placement.json"):
        if not (out_dir / rel).is_file() or (out_dir / rel).stat().st_size == 0:
            fails.append(f"缺失产物 {rel}")

    bib_rows = 0
    if (out_dir / "bibliography.csv").is_file():
        bib_rows = len((out_dir / "bibliography.csv").read_text(encoding="utf-8").splitlines()) - 1
    if bib_rows != 4:
        fails.append(f"bibliography.csv 合并后应为 4 条，实际 {bib_rows}")

    if (out_dir / "manuscript.md").is_file():
        text = (out_dir / "manuscript.md").read_text(encoding="utf-8")
        if "[1,2,3]" in text:
            fails.append("稿件仍有段末整段引用 [1,2,3] 残留")
        seen = set()
        for m in re.finditer(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", text):
            for part in m.group(1).split(","):
                part = part.strip()
                if "-" in part or "–" in part:
                    a, b = re.split(r"[-–]", part)
                    seen.update(range(int(a), int(b) + 1))
                elif part.isdigit():
                    seen.add(int(part))
        if seen != {1, 2, 3, 4}:
            fails.append(f"正文编号集合应为 {{1,2,3,4}}，实际 {sorted(seen)}")

    if result.get("status") not in ("ok", "partial"):
        fails.append(f"status 应为 ok/partial，实际 {result.get('status')}")

    for key in ("case_id", "status", "summary", "manuscript",
                "bibliography_count", "citation_analysis"):
        if key not in result:
            fails.append(f"output_contract 字段 {key} 未回填为顶层 key")

    if not any("manuscript" in (m.get("field") or "") for m in result.get("missing_information", [])):
        fails.append("missing_information 未记录未填充的合同字段 manuscript")

    if fails:
        for f in fails:
            print(f"FAIL: {f}")
        return 1
    print("PASS: 全部产物断言通过")
    return 0


if __name__ == "__main__":
    out = Path(sys.argv[1])
    sys.exit(check_all(out))
