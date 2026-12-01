# CHANGELOG

## 2.4.0（当前）

针对 写作09｜方法与实验章节写作（product-arena-05-64faa4a2）第六轮优化：

- **新增 D01/D02/D03 章节结构核查**：build 机器核查正文六段（数据与划分/方法与步骤/实验设置与参数/对照与评价/复现清单/限制与待确认）标题存在（D01 缺节）、内容非空（D02 节空）、内容不过短（D03 warn）；六段必须用 `## 标题` 成节，不再允许“只写一段摘要”。对应 `verification.checks` 新增 V-SECTIONS。
- **新增 R01 划分比例溯源**：正文 8:2 / 8:1:1 等比例必须命中材料的 `split_ratio` 事实；时间（12:30）与无划分语境的数字不误报。对应 V-RATIO。
- **笔记抽取增强**：`extract_doc` 新增 Markdown 参数表（| 参数 | 取值 |）、软件版本（PyTorch 2.0.1、CUDA 11.8 → software 事实）、代码块完整命令（→ command 事实）、统计显著性（p<0.05 → p_value；91.2±0.3 → mean/std 事实）、划分比例（8:2/8:1:1 → split_ratio 事实）、n = 5 重复次数。
- **统计缺口追问**：材料存在对照比较语境与评价指标、但无任何统计显著性/误差记号时，自动补 G# 缺口（statistics），进入 questions.md / pending_human，不据此编造数值。
- **X01 假阳性修正**：「训练与验证使用以下设置：…」类共享条件句不再做逐值枚举绑定（避免 batch_size 错绑到 val）；「训练、验证和测试分别包含 800、100、100」仍按位置绑定。
- **有序列表序号排除**：正文 `1. 2. 3.` 列表行首序号不再被当作无来源数值（N01 假阳性）。
- **JSON 合法性与鲁棒性（防 RuntimeError）**：`_scalar` 将 nan/inf/infinity 记号保留为字符串；`_common.write_json` / `write_result` 递归清洗非有限浮点并以 `allow_nan=False` 落盘，result.json 永不出现裸 NaN/Infinity 记号（严格 JSON 校验器不会崩）。
- **契约字段同义表扩充**：methods_text/methods_content/chapter_text/manuscript_text/parameter_list/source_mapping/evidence_map/provenance_map 等字段名按语义类别回填，减少“脚本能填却报缺失”的假阳性。
- **参数表清洗**：纯计数量词键（条/个/次/步/批/张/帧）不再进入参数表。
- **写作 brief 强化**：六段标题要求、复做测试、方法≠结果、软件带版本、统计带来源、数值写条件六条自检；中英双语。
- **selftest 扩到 34 例**：新增缺节/节空/比例溯源 4 例回映射负例 + 8 例抽取级自检（表格/版本/命令/统计/比例/NaN 安全）。
- frontmatter `description` 缩短（<1KB）并更新能力描述，降低装载器长度限制风险。

## 2.3.0

- extract 生成 work/brief.md 六段式写作 brief；result.verification.checks 写入十项逐项台账；参数表按数据/训练/评价/环境/硬件/基线分区并排除指标结果/命令/日志回声；修复 split seed 被误标 test 的 X01 假阳性；「重复 3 次」抽成 repeats 而非量词「次」。

## 2.2.0 及更早

- 自动事实抽取（config/log/code/LAMMPS/SLURM/CSV/notes/PDF 文本层 + GBK 解码）；N01/V01/X01/T02/C1/M01/N02/P02 回映射校验；散文参数抽取；百分数量纲 80%↔0.8；同义参数键归并；取值优先级；output_contract 回填 + contract_validation；status 由必填字段非空 + 证据校验共同决定；missing_information。
