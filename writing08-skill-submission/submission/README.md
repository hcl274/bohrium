# intro-related-work-writing（v1.5.0）

基于给定素材写出可直接进论文的引言与相关工作（研究背景/相关工作/研究空白/贡献），引用落在具体论断，交付可复核的来源清单与论断—来源映射。

## 解决什么问题

基础 Agent 写引言与相关工作的失败模式，本 Skill 用「模板 + 规则 + 机械核验」固定：

1. 编造文献/作者/年份/数字 → 只用素材，缺失标 `unknown`；引句模糊匹配中引句出现源窗口没有的数字或否定极性相反直接拒绝（`claim_N_quote_number_mismatch` / `claim_N_quote_polarity_flip`；诚实转述省略表号/图号等邻近数字不误拒）。
2. 相关工作按年份逐篇罗列 → 分组矩阵（问题/方法/数据）+ `related_work_no_grouping` 校验。
3. 空白凭空说"尚未研究" → 空白两票制：每个带引用空白句 ≥2 篇已引工作、每篇有非空 limitation，措辞与 limitation 词面交集 ≥2 个实词（`gap_under_supported` / `gap_not_derived`），并拦截无范围的绝对化空白写法（`gap_overclaims_literature`）。
4. 贡献无锚点 → 每条贡献必须有 图/表/节/实验/结果/数据 锚点（`contributions_missing_anchor`）；贡献动词强度与论断映射匹配（8 类校准表，`contribution_verb_strength_mismatch`）。
5. "近年来受到广泛关注"空转铺垫 → 双语容差正则四组（空转 7 条/空白夸大 6 条/贡献夸大 7 条/占位符），逐句拦截。
6. 引用挂空/编号不一致 → 编号一致性 + 逐句核查引用与对应论断（`citation_occurrence_without_claim`）。
7. 四段彼此割裂 → 相邻段落尾/头部共享关键词校验（`section_bridge_weak` 警告）+ 钩子句/衔接句式模板。
8. 引用错配/超范围转述 → 交叉核验（审稿模式）清单，按严重度处置并留痕。
9. 弱来源冒充强证据 → access 分级（full_text→unreadable 六级），metadata_only 及以下禁标 `support=direct`。
10. 删除文献后编号错乱 → `renumber N` 统一前移正文/claim_map/gap_response_map/comparison_matrix/sources（`source_documents` 键同步、`basis_ids` 保留、被删矩阵行写入报告），`change_log` 每个移动编号各留一条记录。
11. 预算不可复核 → `tick` 把模型请求数与耗时写回 `result.runtime`。
12. 任务不是标准四段式 → `prep` 自动分流 full / related_work_only / rewrite / contribution_check 四种任务模式（关键词+结构启发式，冲突/歧义保守退回 full），check 按模式启用检查子集：related_work_only 不强制四段与贡献段、contribution_check 只查贡献锚点与动词强度、rewrite 按声明章节；已写段落照查不掩盖。
13. 空白推导链条不完整 → gap_response_map 链接可选五测链（derived_from→inference_scope→consequence→target_response→target_evidence），带字段即核验：起点/终点缺失 fail（`gap_chain_start_missing`/`gap_chain_end_missing`），中间断裂 warn（`gap_chain_broken`）；旧数据无五字段不强制。

校验收益的量化对照见 `docs/usage-gain.md`（skill-tests3/writing08 真实案例：无校验基线 18 项 fail → 本包校验稿 0 项 fail）。

## 方法

来源库建立 + 任务规格提取（目标期刊/语言/引用格式/体裁/受众/必写章节/**任务模式**）+ 逐段可执行模板 + 六条铁律 + 论断—来源映射 + 空白回应映射（`gap_response_map`，可选五测链）+ 跨文献比较矩阵（`comparison_matrix`）+ 机械核验。单脚本多子命令（`prep / sources / check / selftest / map / renumber / tick / finalize`）。

`prep` 在有来源且尚无 Agent 稿件时提前输出可续写的 `starter_draft.md`（摘录保留出处，空白与贡献标待确认），`finalize` 的兜底结果为 `partial`；这样即使预算耗尽也有可继续编辑的部分交付。

`prep` 优先按文献记录里的 `text_file` 关联输入文本，也支持唯一的文献键同名文件或文献摘要；PDF 用环境中的 `pdftotext` 按页读取文本层。`check` 与 `finalize` 在该引用来源自己的文件（text/pdf_text，规范化 + 连字符容差）中查找引句并记录文件、页与行号；被引来源的原文文件不在输入中时如实标 `quote_status=source_not_provided`，不冒充已核验。`evidence[].verified=true` 只表示「论断挂到带引用正文句 + 引句落在被引文献文件中」，语义支撑仍需按审稿模式清单逐条对照。

## 依赖

核心使用 Python 标准库。PDF 文本层读取使用可选的系统工具 `pdftotext`，扫描件及不可读 PDF 需 Agent 补证（标 `pending_human`）。

## 输入 / 输出

- 输入：`/input/`（论文/摘要/文献库 `.bib/.ris/.json`、`case.json`、`task.md`）
- 输出：`/app/output/`
  - `manuscript.md` 四段式引言与相关工作
  - `sources_used.md` 编号来源清单
  - `claim_source_map.md` 论断→来源映射
  - `change_log.md` 修改记录
  - `verification.json` 终稿重新校验的报告
  - `comparison_matrix.json` 提供比较底稿时生成，记录同维度分组、局限及各自出处
  - `gap_response_alignment.json` 有提供空白回应映射时记录两段正文和本文证据定位
  - `result.json` 结构化结果（16 必填顶层字段 + `missing_information`；`evidence` 由 claim_map 逐条生成，`sources` 为逐条来源记录，`status` 由字段值与校验结果算出；`output_contract` 的声明字段（如 `manuscript`/`claim_source_map`/`comparison_matrix`）用实际产物值回填，与顶层同名字段一致；`genre` 与 `audience` 为独立字段，分别存于 `task_spec` 与 result 顶层）

## 调用步骤

```bash
python3 scripts/intro.py prep       # 建来源库 + 任务规格（含 starter_draft 兜底稿）
# 写 manuscript.json + claim_map.json（模板见 SKILL.md）
python3 scripts/intro.py check      # 四段齐且按序/引用可回/分组/空白引用/贡献锚点/映射/承接
python3 scripts/intro.py tick 3 45  # 记录预算消耗（3 次请求 / 45 秒）
python3 scripts/intro.py renumber 4 # 可选：删除来源 4 后统一重编号
python3 scripts/intro.py finalize   # 组装 manuscript.md + sources_used.md + claim_source_map.md + change_log.md + result.json
python3 scripts/intro.py selftest   # 正/负例夹具验证校验器本身
```

## 限制与失败处理

- 只用素材，不编造；引用查不到原文标 `unknown`，写 `pending_human`。
- 素材缺失/文献库空：写 degradation 且 `status=failed`。
- 校验器只做可机械核验的部分（结构/引用/分组信号/锚点/映射/承接/引句定位）；语义层面的"转述是否与原文一致、引用是否支撑论断"按审稿模式清单对照原文完成，缺原文时如实标 `pending_human`。
- `renumber` 会把重编号传播到正文/claim_map/gap_response_map/comparison_matrix/sources/verification，`change_log` 每个移动编号各留一条记录；绑定被删来源的比较矩阵行会被删除并写入报告，引用这些行的 `gap_response_map.basis_ids` 需按报告补写。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 版本

见 `CHANGELOG.md`。源码仓库：见 `GITHUB_URL.txt`。
