# 引言与相关工作自检清单（finalize 前逐项核对）

- [ ] 四段齐全：研究背景 / 相关工作 / 研究空白 / 贡献，且按序承接（`section_order_wrong` 已消）。
- [ ] 每个关于他人工作的论断有 `[N]` 引用；本文观点标 `【作者判断】`。
- [ ] 正文引用 `[N]` 与 sources_used 编号一一对应、连续、无挂空。
- [ ] 相关工作按 问题/方法/数据 分组比较（`related_work_no_grouping` 已消），非按年份逐篇摘要。
- [ ] 研究空白由已引文献缺口/冲突/未覆盖场景推出：每个带引用空白句 ≥2 篇已引工作、每篇有非空 limitation（`comparison_matrix` 行 / `gap_response_map.supporting_limitations` / `sources.json` 的 `limitation`），且空白措辞与 limitation 词面交集 ≥2 个实词（`gap_without_citation` / `gap_under_supported` / `gap_not_derived` 已消）。
- [ ] 每条贡献对应正文锚点（图/表/节/实验/结果/数据；`contributions_missing_anchor` 已消）；贡献句动词强度与论断映射/引句支持强度匹配（`contribution_verb_strength_mismatch` 已消）。
- [ ] 每条引用在 claim_map 中有映射（`citation_occurrence_without_claim` 已消），每条 claim 有 source_numbers + anchor。
- [ ] 相邻段落尾/头部有共享关键词或过渡句（`section_bridge_weak` 已消或确认可接受）。
- [ ] 交叉核验（审稿模式）：引用贡献错位/主题不匹配/摘要不足以支撑等严重项已处置；`evidence[].verified` 仅表示文本定位，语义支撑已逐条对照。
- [ ] 空白无过度断言（`gap_overclaims_literature` 已消，范围限定于所引/所审阅文献）。
- [ ] 引用格式与任务一致（APA/Harvard 无 `[N]` 残留、无 `author_year_unresolved`）；双语任务两稿齐备。
- [ ] 无空转铺垫、无宣传化、无绝对化、无占位符（`banned_phrase_in` / `contribution_overclaim_in` / `placeholder_in` 已消）。
- [ ] 文献元数据（作者/年份/来源）来自材料；缺失标 `unknown`；每个来源有 access 分级，metadata_only/second_hand/unreadable 的 claim 未标 `support=direct`（`claim_N_direct_support_unavailable` 已消）。
- [ ] `claim_source_map` 每条论断可回来源。
- [ ] 每条 claim 有 `quote` 时已核对被引来源自己的原文文件（`quote_status=found_in_cited_source`，含 ≥0.70 模糊命中且通过数字集合/否定极性两关）；数字篡改（`claim_N_quote_number_mismatch`）与极性翻转（`claim_N_quote_polarity_flip`）已消；原文文件缺失时如实保留 `source_not_provided` 警告并在 `uncertainty` 注明转述一致仍需人工复核。
- [ ] 删除过文献？已用 `renumber N` 重编号（正文/claim_map/gap_response_map/comparison_matrix/sources 自动前移、`change_log` 逐号留痕），按报告补写被删矩阵行的 `basis_ids` 并重跑 check；预算消耗已用 `tick` 记入 `runtime`。
- [ ] `result.json` 16 必填顶层字段 + `missing_information` 齐全、`output_contract` 回填、`case_id` 已填、`evidence`/`sources` 为逐条记录、`status` 与 `missing_information`/`fail_count` 自洽。
