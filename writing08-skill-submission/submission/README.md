# intro-related-work-writing

基于给定素材写出可直接进论文的引言与相关工作（研究背景/相关工作/研究空白/贡献），引用落在具体论断，交付可复核的来源清单与论断—来源映射。

## 解决什么问题

基础 Agent 写引言与相关工作的失败模式，本 Skill 用「模板 + 规则 + 机械核验」固定：

1. 编造文献/作者/年份/数字 → 只用素材，缺失标 `unknown`。
2. 相关工作按年份逐篇罗列 → 分组矩阵（问题/方法/数据）+ `related_work_no_grouping` 校验。
3. 空白凭空说"尚未研究" → 空白段必须含已引文献，校验也会拦截常见无范围的绝对化空白写法。
4. 贡献无锚点 → 每条贡献必须有 图/表/节/实验/结果/数据 锚点（`contributions_missing_anchor` 校验）。
5. "近年来受到广泛关注"空转铺垫 → 禁用词表 + 校验拦截。
6. 引用挂空/编号不一致 → 编号一致性 + 逐句核查引用与对应论断（`citation_occurrence_without_claim`）。

## 方法

`prep` 在有来源且尚无 Agent 稿件时提前输出可续写的 `starter_draft.md`。摘录保留出处。研究空白与贡献留作待确认，`finalize` 的兜底结果为 `partial`。


`prep` 优先按文献记录里的 `text_file` 关联输入文本，也支持唯一的文献键同名文件或文献摘要。`check` 与 `finalize` 在指定文献内查找引句并记录文件和可定位的行号。研究空白段的每个引用都需要本来源的引句。现阶段未自动核实该引句的语义支持范围或本文贡献。


来源库建立 + 任务规格提取（目标期刊/语言/引用格式）+ 逐段可执行模板 + 六条铁律 + 论断—来源映射 + 机械核验。单脚本多子命令（`prep / sources / check / selftest / map / finalize`）。

## 依赖

核心使用 Python 标准库。PDF 文本层读取使用可选的系统工具 `pdftotext`，扫描件及不可读 PDF 需 Agent 补证。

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
  - `result.json` 结构化结果（16 必填顶层字段 + `missing_information`；`evidence` 由 claim_map 逐条生成，`sources` 为逐条来源记录，`status` 由字段值与校验结果算出）

## 调用步骤

```bash
python3 scripts/intro.py prep       # 建来源库 + 任务规格
# 写 manuscript.json + claim_map.json（模板见 SKILL.md）
python3 scripts/intro.py check      # 四段齐且按序/引用可回/分组/空白引用/贡献锚点/映射
python3 scripts/intro.py finalize   # 组装 manuscript.md + sources_used.md + claim_source_map.md + change_log.md + result.json
python3 scripts/intro.py selftest   # 正/负例夹具验证校验器本身
```

## 限制与失败处理

- 只用素材，不编造；引用查不到原文标 `unknown`。
- 素材缺失/文献库空：写 degradation 且 `status=failed`。
- 校验器只做可机械核验的部分（结构/引用/分组信号/锚点/映射）；语义层面的"转述是否与原文逐字一致"仍需人工或对照原文，缺原文时如实标 `pending_human`。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。
