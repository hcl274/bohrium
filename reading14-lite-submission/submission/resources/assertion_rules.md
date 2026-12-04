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
- 不确定用哪个谓词时，选最保守的（`reports` / `uses`），不发明新谓词。

## 去重与合并

见 `dedup_rules.md`。
