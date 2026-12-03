# 断言拆解规则（assertion_rules）

目标：把论文关键结论拆成"每条可独立判断真假"的单一断言，绑定最小充分证据，输出可机器读取结构。

## 粒度判据

1. **一条断言一个主张**：含 and/or/but/因果/让步的复合句必须拆成多条，每条只保留一个可判真假的谓词。
   - 反例：`We propose method M and it achieves 95% accuracy` → 拆成 `proposes(M)` 与 `achieves(M, 95%)` 两条。
2. **保留条件与限定**：结论成立的前提（数据集、超参、温度、压力、适用范围）写进 `conditions`，不省略。
3. **主体明确**：`subject` 是"被断言的实体"（方法/材料/指标/结论对象），不是作者。作者姓名只能出现在 provenance.authors，不进入 subject。
4. **本文结论 vs 他人结论**：作者自述结论与被引他人结论分开；他人结论若被引作前提，`confidence_basis=indirect_inference` 且 conditions 注明"据 [n] 引用"。

## 证据最小充分性判据

1. `evidence[].quote` 必须逐字来自原文（允许去换行与连字符，不改写/翻译/拼接）。
2. 一条断言绑定最小充分证据：能支撑该断言的原文片段（通常是结果句、图表数据句、方法参数句），而非整段。
3. 证据类型：直接陈述 → `type=direct`；需要推理/跨句组合 → `type=indirect`。
4. 每条断言至少 1 条 evidence，缺失时 `check` 判 fail。

## 关系方向与受控词表

- `predicate` 只能取 `predicates.json` 受控词表值，方向必须正确：`A outperforms B` 不能写成 `B outperforms A`。
- 词表中每个谓词带 `direction.subject_role/object_role`（如 `outperforms`：subject=method、object=baseline；`consists_of`：subject=整体、object=部件；`is_limited_by`：subject=受限方、object=限制因素），写断言前先查表核对谁→谁。
- **弱关系优先**：拿不准因果时用 `associated_with`（弱关系，不宣称因果），不用 `causes`；`causes` 只有在 quote 含因果标记（decouples / leads to / causes / enables / due to …）时才可用。`predicates.json` 每个强谓词都带 `weak_alternative` 备选。
- 不确定用哪个谓词时，选最保守的（`reports` / `uses` / `associated_with`），不发明新谓词。

## 原子性硬约束（check 机械判定）

1. **compound_predicate**（warn）：一条断言含 "A and B" 式并列谓语 → 拆成多条。
2. **contrast_bundled**（warn）：对比双方（whereas/while/but/although…）捆在一条 → 拆分后分别断言。
3. **claim_too_long**（fail）：subject+predicate+object+conditions 合计 >45 词 → 拆分。
4. **many_numbers**（fail）：断言含 ≥4 个独立数字 token（小数/百分数/整数各算一个；`R50`/`top-1`/`IN-1M` 这类字母数字混排不计）→ 拆分或把参数移入 conditions。
5. **number_not_in_any_quote**（fail）：subject/object 中的数字必须出现在该断言的至少一条 quote 中。
6. **duplicate_claim**（fail）：两条断言去除停用词后的 token 集合 Jaccard ≥0.85 → 去重合并（记录在 verification.duplicate_claims 与 result.changes）。

## 语义保真（check 机械判定，V14–V18 风格）

- quote 含否定（not/no/never/without/cannot）而断言丢失 → `negation_lost`（fail）。
- quote 含情态（may/might/could/can/suggests/likely）而断言丢失 → `modality_lost`（fail）。
- quote 含条件（if/when/under/unless）而断言丢失 → `conditional_lost`（fail）。
- quote 含比较（than/versus/compared to/outperforms/better）而断言丢失 → `comparison_lost`（fail）。
- 断言因果（`causes` 或 causes/leads to/induces/due to）而 quote 只有相关词（associated/correlated）→ `causal_from_correlational`（fail）；quote 连因果/相关标记都没有 → `consider_weak_relation`（warn，建议 `associated_with`）。

## quote 收缩与候选句挖掘

- `extract` 自动产出 `work/candidates.json`：按结果动词（+2）/数字（每个 +1，封顶 3）/因果标记（+2）/比较（+1）/否定（+1）给句子打分，取 top-k（默认 10，`NANOPUB_CANDIDATE_TOP_K` 可调）作为候选断言源句。
- `contract` 把每条证据 quote 自动收缩到**最小支持子句**：以标点/连词（and/but/which/suggesting…）为界，保住断言 subject/object 关键 token、数字与否定/情态/条件/比较/因果标记词；收缩结果必须是原文连续子串（逐字校验），且**不会比原 quote 更长**；`contract --apply` 写回 `work/assertions.json`，重跑 `check` 确认。
- finalize 为每条 quote 补 `char_start/char_end`（UTF-8 字节区间，相对 locator 段落文本）。

## 去重与合并

见 `dedup_rules.md`（含 Jaccard≥0.85 近似重复：见上「原子性硬约束」第 6 条）。
