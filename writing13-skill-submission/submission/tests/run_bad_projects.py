#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/bad_projects 坏工程自评集 runner（仅 Python 标准库）。

对每个 tests/bad_projects/<name>/ 工程做一次隔离端到端跑：
  prep → build → （按 expected.json 的 repair_mode 跑 repair / repair --safe）
  → （rebuild=true 时再 build 一次），然后按 expected.json 断言：
  * 首次构建状态（error/ok）、根因类别、缺宏包映射；
  * 预检发现（GBK/GB18030 编码、文件名大小写冲突、src 转码后 UTF-8 中文完好）；
  * repair 动作命中、无「改坏即回退」条目；
  * 重建后构建状态、lint 零问题、$$ 已消除等。

用法：python3 tests/run_bad_projects.py
输出：JSON 摘要（reports[] 逐工程），全部通过退出 0，否则退出 1。
另可通过 `python3 scripts/latex.py selftest --bad-projects` 由包内 selftest 调用。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
LATEX = SKILL_ROOT / "scripts" / "latex.py"


def step(env, *cmd):
    return subprocess.run([sys.executable, str(LATEX), *cmd], env=env,
                          capture_output=True, text=True, timeout=900)


def run_project(proj_dir: Path) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="writing13_badproj_"))
    try:
        inp, wk, out = tmp / "input", tmp / "work", tmp / "output"
        shutil.copytree(proj_dir, inp)
        env = dict(os.environ)
        env["WEEKLY_INPUT_DIR"] = str(inp)
        env["WEEKLY_WORK_DIR"] = str(wk)
        env["WEEKLY_OUTPUT_DIR"] = str(out)
        exp = json.loads((proj_dir / "expected.json").read_text(encoding="utf-8"))
        report = {"project": proj_dir.name, "prep_exit": None,
                  "first_build_status": None, "engine": None,
                  "root_causes": [], "preflight": {}, "repair": None,
                  "rebuild_status": None}
        r_prep = step(env, "prep")
        report["prep_exit"] = r_prep.returncode
        proj = json.loads((wk / "project.json").read_text(encoding="utf-8"))
        pf = proj.get("preflight") or {}
        report["preflight"] = {"encoding": pf.get("encoding"),
                               "conflicts": pf.get("filename_case_conflicts")}
        step(env, "build")
        build1 = json.loads((wk / "build.json").read_text(encoding="utf-8"))
        report["first_build_status"] = build1.get("status")
        report["engine"] = build1.get("engine")
        report["root_causes"] = [r.get("class") for r in build1.get("root_causes", [])]
        report["root_cause_detail"] = [
            {k: r.get(k) for k in ("class", "needs_package", "explain", "file", "line") if k in r}
            for r in build1.get("root_causes", [])]
        fails = []

        def expect(cond, msg):
            if not cond:
                fails.append(msg)

        repair_mode = exp.get("repair_mode", "none")
        repair = {"applied": [], "reverted": []}
        if repair_mode in ("default", "safe"):
            r_repair = step(env, "repair", *(["--safe"] if repair_mode == "safe" else []))
            repair = json.loads((wk / "repair.json").read_text(encoding="utf-8"))
            report["repair"] = {
                "applied": [a.get("action") for a in repair.get("applied", [])],
                "reverted": repair.get("reverted", [])}
        if "agent_edit" in exp:
            # 模拟 Agent 按根因提示做的最小修复（如移除过时引擎指令），然后继续闭环。
            edit = exp["agent_edit"]
            src_main = wk / "src" / "main.tex"
            txt = src_main.read_text(encoding="utf-8")
            n = txt.count(edit.get("find", "\0"))
            expect(n == 1, f"agent_edit find count={n} != 1")
            src_main.write_text(txt.replace(edit.get("find", "\0"), edit.get("replace", "")),
                                encoding="utf-8")
        if exp.get("rebuild"):
            step(env, "build")
            report["rebuild_status"] = json.loads(
                (wk / "build.json").read_text(encoding="utf-8")).get("status")

        if "first_build" in exp:
            expect(build1.get("status") == exp["first_build"],
                   f"first_build={build1.get('status')} != {exp['first_build']}")
        for cls in exp.get("expect_root_classes", []):
            expect(cls in report["root_causes"],
                   f"root cause class {cls} not in {report['root_causes']}")
        for pkg in exp.get("expect_needs_package", []):
            hit = any(
                str(r.get("needs_package") or "").startswith(pkg)
                or pkg in str((r.get("explain") or {}).get("package") or "")
                for r in build1.get("root_causes", []))
            expect(hit, f"needs_package {pkg} not found in root causes")
        for action in exp.get("expect_repair_actions", []):
            expect(action in report.get("repair", {}).get("applied", []),
                   f"repair action {action} not applied: {report.get('repair')}")
        expect(not repair.get("reverted"),
               f"rules reverted unexpectedly: {repair.get('reverted')}")
        if exp.get("rebuild_expected"):
            expect(report["rebuild_status"] == exp["rebuild_expected"],
                   f"rebuild={report['rebuild_status']} != {exp['rebuild_expected']}")
        if exp.get("preflight_encoding"):
            expect(bool(pf.get("encoding")), "preflight encoding not detected")
        if exp.get("preflight_case_conflict"):
            expect(bool(pf.get("filename_case_conflicts")), "preflight case conflict not detected")
        if exp.get("src_utf8_cjk"):
            txt = (wk / "src" / "main.tex").read_text(encoding="utf-8", errors="strict")
            expect("中文" in txt, "src/main.tex 非 UTF-8 或中文内容丢失")
        if exp.get("no_dollar_after_repair"):
            txt = (wk / "src" / "main.tex").read_text(encoding="utf-8")
            # 注释/verbatim 里的 $$ 本就不该被触碰：用包内同一掩码逻辑校验可改区域无 $$。
            sys.path.insert(0, str(SKILL_ROOT / "scripts"))
            import latex as _latex  # noqa: PLC0415
            masked = _latex._mask_noncontent(txt)
            expect("$$" not in masked and "\\[" in txt,
                   "可改区域仍有 $$，或 \\[ 未引入（注释/verbatim 内的 $$ 不计）")
        if exp.get("no_inputenc_after_repair"):
            txt = (wk / "src" / "main.tex").read_text(encoding="utf-8")
            expect("inputenc" not in txt, "inputenc 仍残留在 src")
        if exp.get("lint_clean_after_repair"):
            step(env, "lint")
            lint = json.loads((wk / "lint.json").read_text(encoding="utf-8"))
            expect(lint.get("fail_count", 0) == 0, f"lint not clean: {lint.get('issues')}")
        report["pass"] = not fails
        report["failures"] = fails
        return report
    except Exception as exc:  # noqa: BLE001
        return {"project": proj_dir.name, "pass": False,
                "failures": [f"{type(exc).__name__}: {exc}"]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    bad_dir = SKILL_ROOT / "tests" / "bad_projects"
    projects = sorted(p for p in bad_dir.iterdir() if p.is_dir())
    reports = [run_project(p) for p in projects]
    ok = all(r.get("pass") for r in reports)
    print(json.dumps({"projects": len(reports),
                      "passed": sum(1 for r in reports if r.get("pass")),
                      "pass": ok, "reports": reports}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
