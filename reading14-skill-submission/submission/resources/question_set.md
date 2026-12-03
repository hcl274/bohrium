# 断言抽取题集（可复用复核问题）

用途：对任何一份已产出的 `assertions.json` 做人工/半自动复核，每题都能落到可核验证据。`nanopub.py check` 只做机械校验，本清单覆盖机器抓不到的部分。

## A. 拆得细（粒度）

1. 是否存在把整段摘要塞进一条 `object` 的断言？若有，应拆成若干单一主张。
2. 复合句（and / or / but / 因果 / 让步）是否全部拆开？保留条件和限定范围了吗？
3. 每条断言是否只含一个受控谓词、一个主体、一个可判真假的 object？
4. `conditions` 是否写明了该结论成立的前提（数据集、超参、适用范围），而不是留空让结论被误解为无条件成立？

## B. 对得上（证据）

5. 每条断言是否至少绑定 1 条证据，且 `evidence_ids` 都能解析到真实存在的 evidence？
6. `quote` 是否逐字来自原文（去换行/连字符可接受，改写、翻译、拼接不可接受）？
7. 证据是否为“最小充分片段”（支撑该断言的结果句/方法参数句/图表数据句），而不是整段？
8. 证据类型是否区分 `direct` / `indirect`，间接推理是否标注？

## C. 追得回（来源与链路）

9. `locator.page` / `locator.paragraph` / `locator.section` 是否能在原文找到对应位置？
10. provenance 的 title/authors/year/doi/venue 是否真实；拿不到是否写 `null` 而非编造？
11. publication 的 id/version 是否能唯一定位本次产出？

## D. 读得懂（结构与正确性）

12. `predicate` 是否全部在受控词表内；方向是否正确（A outperforms B 不能写成 B outperforms A）？
13. `subject` 是否为被断言实体（方法/材料/指标/结论对象），而不是作者姓名？
14. `confidence` 与 `confidence_basis` 是否自洽（`indirect_inference` 不得标 `high`）？
15. 重复断言（subject+predicate+object 归一后相同）是否已按 dedup 规则合并并记录？
16. 矛盾断言是否保留有逐字证据的一条，另一条标 low 并注明冲突？

## E. 边界与诚实性

17. 未报告、无法判断、源内冲突是否明确写出，而不是写成事实？
18. 他人被引结论是否与本论文作者自述结论区分开？

## 判定口径

- 每项只能回答“是 / 否 / 材料不支持判断”，回答“否”必须给出对应断言 id。
- 一个断言同时触发 A1 和 B6 时，优先按“证据不足”处理，不强行保留。

## E. 原子性与语义保真（v1.2.0 新增，脚本已机械判定，人工复核其提示）

16. 是否仍存在 "A and B" 并列谓语或 while/but 对比捆绑的断言（`compound_predicate`/`contrast_bundled`）？拆分建议是否已落实？
17. quote 中的否定/情态（may/suggests/could）/条件（if/when/under）/比较（than/versus）是否全部保留在断言中（否则 `*_lost` fail）？
18. 断言用 `causes` 时，quote 是否确有因果标记？只有 associated/correlated 时是否已降级为 `associated_with`（弱关系优先）？
19. `contract` 收缩后的 quote 是否仍逐字、仍能独立支撑断言（subject/object 关键 token + 数字 + 否定/情态标记都在）？
20. `finalize` 的 graph.trig 是否通过 T01–T10 自检；claims.jsonl 与 assertions.json 的 quote 字节区间（char_start/char_end）是否一致？
