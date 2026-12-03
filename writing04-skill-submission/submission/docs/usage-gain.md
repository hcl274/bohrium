# 收益对照：无校验基线 vs 本包（真实案例，1.5.0）

本文件用**同一份真实测试案例**（`skill-tests3/writing04`，case_id `w04-bert-refs-001`）量化
「基础 Agent 无校验基线」与本包的差异：漏检多少、误改多少，数字全部来自可复现脚本
`docs/baseline_sim.py` 与真实管线运行日志（`output-1.5.0/*.out`）。

## 1. 方法与样本

- **样本**：BERT 稿件 `input/manuscript.md`（18 行正文，21 处数值引用标记 `[N]`）+ `input/refs.bib`
  （20 条真实文献，含 1 组 arXiv/正式版重复 `vaswani2017arxiv`/`vaswani2017neurips`）。
  测试案例注入的缺陷：① 1 处编号乱序（编号需按首次出现重排）；② 1 处无条目引用
  `[42]`（SQuAD v2.0 句引用了文献库不存在的第 42 条）。
- **基线（无校验）**：不跑 check/verify，重排用「顺序全局替换」——
  - `naive1`：按标记出现顺序逐个 `text.replace("[3,5]", "[1-2]")`（标记级串级替换）；
  - `naive2`：按旧编号升序逐个 `text.replace("[5]", "[1]")`（编号级串级替换）。
  这是基础 Agent 不借助本包时最常见的编号同步写法。
- **本包**：`prepare → dedup → renumber（事务式）→ place → check → verify → finalize`，
  环境变量指向同一输入，工作目录 `work-1.5.0/`、产物 `output-1.5.0/`（本次运行保留）。
- **对照口径**：以本包事务式结果（预期文本核验 + 一次性应用）为正确基准，统计基线
  最终稿中与正确编号不一致的引用标记数（误改引用数）；漏检数 = 基线不跑 check/verify
  而放过的缺陷数。

## 2. 结果

运行 `python3 docs/baseline_sim.py skill-tests3/writing04/input`（2026-12-03 实测输出）：

```json
{
  "bibliography_entries_before_dedup": 20,
  "bibliography_entries_after_dedup": 19,
  "citation_markers": 21,
  "out_of_range_citations": [42],
  "baseline_naive1_mis_edited_markers": 5,
  "baseline_naive2_mis_edited_markers": 8,
  "package_mis_edited_markers": 0,
  "suspicious_claim_entry_pairs": 7,
  "baseline_missed_issues": 8,
  "package_detected_issues": 8,
  "transactional_ok": true
}
```

| 指标 | 基线 naive1 | 基线 naive2 | 本包 1.5.0 |
|---|---|---|---|
| 误改引用标记数（21 个标记中） | **5** | **8** | **0** |
| 编号越界 `[42]` | 漏检 | 漏检 | check 硬捕获（exit 1） |
| 论断—文献可疑对（7 处） | 漏检 | 漏检 | verify 五档：7 处 unverified 进 `pending_human` |
| 漏检合计 | 8 | 8 | **0** |
| 失败可否回滚 | 否（稿已污染） | 否 | 是（事务中止不写主稿） |

- **误改**：naive1 的 5 处、naive2 的 8 处错位全部来自「连续全局替换」的串级碰撞
  （上一轮替换产生的新编号被下一轮当旧编号再替换）。本包 renumber 先对稿件算
  `base_sha256`，逐条 old→new 映射经**预期文本核验**后**一次性应用**，再核验每个新
  标记落在预期偏移处，21 个标记 0 误改；`work-1.5.0/citation_audit.json` 留存
  before/after 快照（实测 `base_sha256=1dc5207279e7c247…`、`after_sha256=6453b6bf9fb4d1aa…`）。
- **漏检**：基线没有 check，`[42]` 越界引用静默留在稿中；没有 verify，7 处论断—文献
  可疑对（如「MultiNLI accuracy to 86.7% … [5]」挂到 SemEval STS 条目）无人知晓。
  本包 check 报 `citation_without_entry=42` 退出码 1；verify 五档判定把这 7 处标
  `unverified`（离线证据不足，待人工复核），同时把旧版二进制判据会**误判为 mismatch
  硬失败**的正确引用救回来：GELU→`Gaussian Error Linear Units` 经首字母缩写对齐判
  `direct`，`question answering [6]`→SQuAD 经前缀容错判 `partial/direct`，
  硬失败（contradicts）从旧版的 7 降为 **0**。

## 3. 复现步骤

```bash
SKILL=<本包目录>; BASE=skill-tests3/writing04
export WEEKLY_INPUT_DIR="$BASE/input" \
       WEEKLY_WORK_DIR="$BASE/work-1.5.0" \
       WEEKLY_OUTPUT_DIR="$BASE/output-1.5.0"
mkdir -p "$WEEKLY_WORK_DIR" "$WEEKLY_OUTPUT_DIR"
cd "$SKILL"
for cmd in prepare dedup renumber place anchor check verify finalize; do
  python3 scripts/cite.py "$cmd" > "$BASE/output-1.5.0/$cmd.out" 2>&1; echo "$cmd rc=$?"
done
python3 scripts/cite.py selftest
python3 docs/baseline_sim.py "$BASE/input"
```

实测各步退出码与输出（2026-12-03，`output-1.5.0/*.out`）：

```text
prepare  rc=0   {"status":"partial","entries":20,"citations":21}
dedup    rc=0   {"merged_groups":1,"candidates":0,"entries_after":19}
renumber rc=0   {"ok":true,"cited":19,"entries":19,"markers_renumbered":25,...}
place    rc=0   {"relocated":0,"needs_review":0,"placements":24}
anchor   rc=0   {"ok":true,"anchors":21}
check    rc=1   {"fail_count":1,"issues":["citation_without_entry=42"]}   ← 如实硬失败
verify   rc=0   {"contradicts":0,"unverified":7,"support_counts":{...}}
finalize rc=0   {"status":"partial","entries":19,"dedup":1,"fail_count":1}
selftest rc=0   {"cases":24,"caught_count":24}
```

- `check` 退出码 1 是**预期行为**：测试案例故意注入的 `[42]` 无条目引用被硬捕获，
  finalize 仍无条件收尾并把 `status` 降为 `partial`（诚实报告，不静默）。
- 基线脚本 `docs/baseline_sim.py` 只依赖标准库与本包 `scripts/`，不产生任何文件。
- 对照输出稿件与旧版正确结果逐字节一致（`diff` 为空），说明新护栏没有改变编号结果，
  只加了事务保障与审计。

## 4. 结论

同一案例：基线误改 5–8 个引用标记、漏检 8 处缺陷且无回滚；本包 0 误改、8 处缺陷
全部如实检出（1 处硬失败 + 7 处人工复核清单），事务失败时不写主稿并可回滚。
离线判据的边界也如实标注：`unverified` 不是「证明不匹配」，只进 `pending_human`。
