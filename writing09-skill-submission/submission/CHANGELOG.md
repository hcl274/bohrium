# CHANGELOG

## 2.4.2（当前）

针对 LoRA 真实论文材料（lora.pdf + notes.md + config.yaml + train.log）修复：

- `_PROSE_PARAM_NAMES` 缺 rank/r/α："秩 r 设置为 8""α 固定为 16" 等散文参数不抽取、注入冲突无法触发。新增 "rank r/秩 r/秩/rank/lora rank"→r、"α/alpha/缩放因子/lora_alpha"→alpha；`_PROSE_CONN` 增加"固定为|定为"；`_PARAM_ALIASES` 增加 lora_r/lora_rank/rank→r、lora_alpha→alpha。
- 验证：r=8（notes.md:12、lora.pdf:575/621）、r=16（config.yaml:5）、α=16、dropout=0.05 全部带 file:line 抽取；注入 r 冲突被 C1 捕获；N01 命中注入的无来源数；selftest 46/46 无回归。
- 非阻塞记录（未改）：PDF 表格行泄漏跨模型噪声（dataset="of/is/a"、r=-4 等）会制造少量噪音冲突；10,000×/350GB/35MB 等 GB/MB 单位值未抽取为事实。

## 2.4.1

针对真实论文端到端测试（Attention Is All You Need：notes.md + config.json + train.log + results.csv + attention.pdf）修复抽取与冲突检测缺陷：

- **GPU/硬件抽取补全（原 setup 覆盖 0 → 1）**：`GPU_RE` 扩展 P100/P40/K80/K40/M40/TPU(v1-5)/H200 等型号；笔记/PDF 文本（extract_doc）与日志（extract_log）新增硬件型号 + 数量抽取（8 NVIDIA P100 GPUs → gpu=P100、gpus=8）；配置中 `hardware.*` 路径与 gpu_model/gpus 等键转为 hardware 类事实；GPU 名归一化（NVIDIA P100≡P100），TFLOPS 换算引用行不抽取。N02 回映射随 GPU_RE 扩展同步生效。新增 selftest 正负例（P100 日志/笔记/配置/TPU、N02 捏造 GPU）。
- **千分位数字解析（原 steps=0 → 100000）**：通用单位规则与规模/划分规则改用 `NUM_RE` 千分位解析 + k/K/M 后缀（100,000 steps → steps=100000；100K 步 → 100000）；数字后紧跟单位量词的「训练 100K 步」不再产生 训练=100 噪声事实；warmup 4000 步独立为 warmup_steps 键，不混入训练步数。
- **CSV 多行结果表不再洪水化冲突（原 C5–C9 全部消失）**：每行事实绑定行实体作用域（首列模型/方法名归一化，重名加行号），冲突检测按实体分组；同一列内跨行重复的相同取值折叠为一条。结果列是逐行变化的结果，不是同一标量参数的备选取值。
- **PDF 噪声过滤（原 C1 test=2014 / p_value=0.1 假冲突消失）**：规模规则 ASCII 关键词加双侧词边界（newstest2014/newstest2013 不再拆出 test=2014/2013）；统计显著性正则 p 前加词边界（Pdrop = 0.1 不再当 p 值证据）。
- **模型变体作用域**：base/big/small/large 上下文给计数事实打变体作用域，冲突检测按变体分组（base 100,000 steps vs big 300,000 steps 是合法差异，不报冲突）；同时保留 general 值对显式阶段的兼容归并规则。
- **selftest 34 → 46 例**：新增 unsourced_gpu_n02/sourced_gpu_ok 回映射例 + gpu_doc/gpu_log/gpu_config/tpu 硬件、千分位步数、CSV 行实体与同值折叠、Pdrop 与 newstest2014 噪声、dropout 冲突保留 8 例抽取自检。
- 版本号 2.4.1（SKILL.md frontmatter / methods.py / script_versions）。

## 2.4.0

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
