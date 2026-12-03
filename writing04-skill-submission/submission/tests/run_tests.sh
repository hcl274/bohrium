#!/usr/bin/env bash
# 端到端自测：在临时目录里以环境变量覆盖 /input、/app/work、/app/output，
# 跑完整流程（prepare→dedup→renumber→place→check→verify→finalize）并断言产物。
# 用法：bash tests/run_tests.sh
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPTS="$HERE/../scripts"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export WEEKLY_INPUT_DIR="$HERE/fixtures"
export WEEKLY_WORK_DIR="$TMP/work"
export WEEKLY_OUTPUT_DIR="$TMP/output"
PY="python3"

fail=0
step() { echo "== $1"; }
assert() { # assert <desc> <cond(0|1)>
  if [ "$2" = "1" ]; then echo "PASS: $1"; else echo "FAIL: $1"; fail=1; fi
}

step "selftest（负例自测）"
"$PY" "$SCRIPTS/cite.py" selftest > "$TMP/selftest.json"
assert "selftest 退出码 0（无漏检）" "$([ $? -eq 0 ] && echo 1 || echo 0)"

step "prepare"
"$PY" "$SCRIPTS/cite.py" prepare > "$TMP/prepare.out"
assert "prepare 退出码 0" "$([ $? -eq 0 ] && echo 1 || echo 0)"

step "dedup（DOI 相同合并）"
"$PY" "$SCRIPTS/cite.py" dedup > "$TMP/dedup.out"
assert "dedup 退出码 0" "$([ $? -eq 0 ] && echo 1 || echo 0)"
assert "dedup 合并 1 组" "$(grep -q '"merged_groups": 1' "$TMP/dedup.out" && echo 1 || echo 0)"

step "renumber（首次出现顺序重排）"
"$PY" "$SCRIPTS/cite.py" renumber > "$TMP/renumber.out"
renumber_rc=$?
assert "renumber 退出码 0" "$([ $renumber_rc -eq 0 ] && echo 1 || echo 0)"

step "renumber 事务式审计快照（1.5.0）"
audit_ok=$("$PY" -c "import json,sys; d=json.load(open('$TMP/work/citation_audit.json', encoding='utf-8')); print(1 if d.get('status')=='applied' and d.get('base_sha256') and d.get('after_sha256') and isinstance(d.get('before'), dict) and isinstance(d.get('after'), dict) else 0)" 2>/dev/null || echo 0)
assert "citation_audit.json 状态 applied（base/after 哈希与 before/after 快照齐备）" "$audit_ok"

step "place（段末整段引用重定位）"
"$PY" "$SCRIPTS/cite.py" place > "$TMP/place.out"
assert "place 退出码 0" "$([ $? -eq 0 ] && echo 1 || echo 0)"
assert "place 完成 3 处重定位" "$(grep -q '"relocated": 3' "$TMP/place.out" && echo 1 || echo 0)"

step "check（编号连续、无未合并重复）"
"$PY" "$SCRIPTS/cite.py" check > "$TMP/check.out"
check_rc=$?
assert "check 退出码 0（0 个 fail）" "$([ $check_rc -eq 0 ] && echo 1 || echo 0)"
assert "check 报告无 issues" "$(grep -qF '"issues": []' "$TMP/check.out" && echo 1 || echo 0)"

step "verify（离线论断-条目匹配）"
"$PY" "$SCRIPTS/cite.py" verify > "$TMP/verify.out"
verify_rc=$?
assert "verify 退出码 0 或 1（有产物即可）" "$([ $verify_rc -eq 0 ] || [ $verify_rc -eq 1 ] && echo 1 || echo 0)"
assert "verification_claim.json 存在" "$([ -s "$TMP/work/verification_claim.json" ] && echo 1 || echo 0)"

step "finalize"
"$PY" "$SCRIPTS/cite.py" finalize > "$TMP/finalize.out"
assert "finalize 退出码 0" "$([ $? -eq 0 ] && echo 1 || echo 0)"

step "产物断言"
"$PY" "$HERE/checks.py" "$TMP/output"
assert "checks.py 全部通过" "$([ $? -eq 0 ] && echo 1 || echo 0)"

echo
if [ "$fail" = "0" ]; then echo "ALL TESTS PASSED"; else echo "SOME TESTS FAILED"; fi
exit $fail
