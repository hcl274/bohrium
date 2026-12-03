# 收益对照：无校验基线 vs 本包（真实案例，1.5.0 基线 + 1.6.0 新增数字）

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

## 5. 1.6.0 新增数字（本轮实测，2026-12-03）

### 5.1 缩写句点句切分修复（`skill-tests3/writing04/input-r3`，ViT 稿件 65 条文献）

修复前（1.5.5）句子切分器把 `et al.` 当句末：`…following Kolesnikov et al. [25].`
被拆成 `Kolesnikov et al.` + 裸尾 `[25].`，paragraph 级重定位把裸尾引用当作「段末
整段引用」处理，产生 2 条不存在的 needs_review 决策，并按 old_number 传播成
**15 处 placement 被误标 needs_review**（summary.needs_review=15 vs 决策 2 条）。

修复后（1.6.0，大小写敏感缩写句点表 + 后随字符判据）：

| 指标 | 1.5.5 | 1.6.0 |
|---|---|---|
| `citation_placement.json` needs_review 决策 | 2（均为切分假象） | **0** |
| placement 误标 needs_review 记录 | **15** | **0** |
| 重定位（relocated） | 0 | 0（不误搬） |
| 正文编号（1..57 连续、8 条未引用条目保留文末） | 不变 | 不变 |
| verify 五档（14/36/2/0/49）与 contradicts=0 | 不变 | 不变 |

同一修复还覆盖 `Fig./Eq./cf./i.e./e.g./vs./Sec./Sect./Ref./no.` 等缩写句点
（`i.e. RGB`、`e.g. AlexNet`、`vs. AlexNet` 不再被拆成碎片），`check` 的
uncited_claim_sentences 提示同步改用缩写感知切分器。反例护栏：`et al.` 后随大写词
（真句末，如 `et al. We next…`）仍切分，不误吞句末。

### 5.2 placement 决策与位置分离（r4 遗留修复）

修复前单一 needs_review 决策按 `old_number` 全局命中，同一编号被引 7 处时 1 条决策
被传播成 7 处 placement 标记（summary/warn 计数与 `pending_human` 决策数不一致）。
1.6.0 起决策按 `(段落, old_number)` 定位，只在触发它的段末引用位置标一次
`needs_review`，其余同段同编号位置如实记录位置、不再重复传播；`summary.needs_review`
与 warn 计数一律取**决策列表长度**，与 `pending_human` 一致。selftest 新增
`placement_decision_position_separated`（同段同编号两处引用 + 1 条决策 → 恰好 1 处
placement 标记，且标在段末触发位置）。

### 5.3 SqueezeNet 全链路回归（`input-r6`，50 条真实文献 + 72 处引用 + Sect./Fig./Table 非引用数字与 9 处脚注）

`prepare→dedup→renumber→place→check→verify→finalize` 全链路实测（`output-r6` 等价目录重跑）：

```text
prepare  rc=0   {"status":"partial","entries":50,"citations":72}
dedup    rc=0   （0 组合并：50 条无重复，候选 1 组进 pending_human 不误合并）
renumber rc=0   {"ok":true,"cited":50,"markers_renumbered":81,"reordered":50,
                 "base_sha256":"99c3ce195f724c6c","after_sha256":"956d3ded8df00709"}
place    rc=0   {"relocated":0,"needs_review":0,"placements":81}
check    rc=0   {"fail_count":0,"issues":[]}
verify   rc=0   {"claims_checked":81,"contradicts":0,"unverified":28,
                 "support_counts":{"direct":12,"partial":35,"background":6,
                                    "contradicts":0,"unverified":28,"skipped":0},
                 "doi_tri_state":{"verified":0,"mismatch":0,"uncertainty":0,
                                   "unchecked":0,"skipped":50},"network_fail":0}
finalize rc=0   {"status":"ok","entries":50,"dedup":0,"fail_count":0}
```

- **编号 1..50 连续**：文末 50 条按首次出现重排，正文标记集合恰好 {1..50}，无缺口、
  无越界；Sect./Fig./Table 等 34 处非引用数字（`citations.json` 的 `non_citation_offsets`）全部排除、未被改写。
- **审计快照**：`work/citation_audit.json` status=applied，before/after 标记快照 +
  base/after 双哈希齐备（事务护栏生效）。
- **五档论断**：81 处引用逐一核验，contradicts=0（无硬失败），unverified=28 只进
  `pending_human` 不判失败；修复后 placement quote 恢复整句（如
  `Han et al. developed Network Pruning …` 不再缺头）。
- **DOI 零伪造**：文献库无 DOI 的条目输出仍无 DOI（0 条编造），DOI 三态全部
  `skipped`（离线未核验，如实标注，不冒充 verified）。
- **不劣化对照**：与 1.5.5 同输入逐项比对——编号映射、审计快照、五档计数
  （12/35/6/0/28）完全一致；仅 1 处 placement 由 kept_in_place 修正为
  same_sentence（`Caffe framework … (e.g. 1x1 and 3x3) [28]` 整句恢复后正确判定），
  needs_review 保持 0，无新增硬失败。

### 5.4 自测规模

selftest 27 例 → **30 例**：新增 `sentence_split_abbreviation_dots`（缩写句点正反例）、
`et_al_trailing_citation_kept_whole`（`…Kolesnikov et al. [1].` 不再被当裸尾引用）、
`placement_decision_position_separated`（决策只标一处位置）。全部通过，漏检退出码 1。
