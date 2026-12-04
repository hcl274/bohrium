# CHANGELOG

## 2.7.1（当前）

针对 DDPM（Denoising Diffusion Probabilistic Models）论文（Ho, Jain & Abbeel, NeurIPS 2020, arXiv:2006.11239v2）第 7 轮新论文自测（skill-tests3/writing09/input-r7：config.yaml〔T=1000/β1=1e-4/βT=0.02/lr=2e-4/batch=128/dropout=0.1/EMA=0.9999/CIFAR10/TPU v3-8 等〕+ notes.md〔第 3/4 节真实数字/引文〕+ train.log〔合成 fixture，标注 synthetic-test-fixture〕+ case.json/task.md，extract→build→finalize）发现并保守修复：

- **β 调度 CLI/config 键未归并**：DDPM 前向过程方差调度的 CLI `--beta1`/`--betaT` 与 config `beta_1`/`beta_T` 是同一物理量（方差调度的起点/终点），但 `_canon_key` 未归并（beta1 vs beta_1、betat vs beta_t 四个键），导致参数表出现重复行，且 CLI/config 取值不一致时冲突检测漏报（同键不同值才触发 C1）。`_PARAM_ALIASES` 补 `beta1→beta_1`、`betat→beta_t`（betaT 经 lowercase 落到 betat 再归并）。
- **V-RATIO 零命中台账缺失**：`_verification_checks` 只在正文存在划分比例时写 V-RATIO，无比例（DDPM 无 train/val 划分）的干净终稿 verification.checks 缺该条目，与 SKILL 承诺的「逐项写入」及 V-SRC-VER/V-SRC-CMD 的零命中台账不一致。改为无比例时也写 `checked=0/passed=0/failed=0`。

验证（ddpm-methods-r7-001）：40 事实/0 冲突/0 缺口；正文 19/19 数值溯源、0 N01/V01/X01/P02/N02/D0x/R01/W01、40/40 quote 逐字命中、coverage.files_read=config.yaml/notes.md/train.log；W01/humanize 引文行豁免（`>` 行 approximately/several/in order to/robust and reliable 不动）、N01 标识符豁免（CIFAR10/FID/IS/β1/βT/T/arXiv:2006.11239v2/DOI 10.48550/arXiv.2006.11239/日期 2020-12-16/Table 1）均通过；打包卫生守卫正确拦截 scripts/__pycache__ 并记 1 条 degradation；selftest 113→117 例（新增 beta_cli_config_alias_canonical/conflict/same_value_ok、v_ratio_ledger_zero_hit_written）。

## 2.7.0

最后冲刺收敛版（不新增产出字段、不动 output_contract 字段名）。变更：

- **回映射容差收口**：`rounds_to` 原来允许 1.0↔0.999 互认（容差 1%，精确命中优先已在 2.6.5 兜底，但无精确命中时 0.999 仍可冒充 "1" 的来源）。改为四关全过才容差：舍入一致 + |Δ|≤1%×|fact_val| + 相对差<0.5% + 整数部分不变（int(fact)==int(text)）。0.999 写成 "1"、9.97 写成 "10" 这类跨整数舍入 → N01；0.912→0.91234 兜底、0.9044→"0.9" 边界不回归。
- **裸年份豁免**：正文 4 位年份（19xx/20xx）在年份语境（in/于/年/~/( 前导或 年/)/） 后随）且材料文本同段存在该年份文本 → 豁免 N01，fact_map 记 type=year（不计 unsourced）；材料无该年份、或 "2015 个样本" 这类无年份语境的数值照常 N01（防放过真数值）。材料文本 = 输入文件（跳过 case.json/task.md/PDF 二进制）+ 全部事实 quote 拼接。
- **k/K 后缀统一千倍解析**：`NUM_RE` 增加 `[kK](?![Bb])` 后缀，正文与事实两侧 90k/90K 均解析为 90,000（此前 90k 被当标识符静默跳过、90K 被当 90）；KB/kb 字节单位不按千倍（10KB → 10）。
- **打包卫生守卫**：finalize 前 `_package_hygiene` 扫描包目录，发现 __pycache__/.pyc/.pyo/.DS_Store/非白名单二进制 → stderr 逐条 warning 并拒绝进包清单（明细不进 result.json，只记 1 条 degradation 计数）；`_audit_examples` 审计 examples/（零第三方 import、全部标注 synthetic、示例脚本逐个 py_compile 语法编译 + 冒烟运行）。examples/example_result.json 补 `"synthetic": true` 标注并新增 examples/README.md。
- **selftest 93→113**：新增 round_cross_integer_not_tolerated / round_rel_boundary_tolerated / round_rel_boundary_rejected（容差边界）、bare_year_en/zh/tilde_exempt、bare_year_absent_in_material_n01、bare_year_no_context_still_n01（裸年份正反）、k_suffix_thousand_ok、K_suffix_thousand_ok、k_suffix_unsourced_n01、K_byte_unit_not_thousand（k/K 3 组）、kK_suffix_thousand_parse、exact_match_priority_over_tolerance、hygiene_catches_pycache_pyc、hygiene_catches_ds_store_binary、audit_third_party_import_flagged、audit_synthetic_missing_flagged、audit_py_compile_smoke_ok、audit_clean_marked_ok（函数级）。
- **死代码清理**：删除无调用方的 parse_num / value_nums / _line_finder；methods.py 头部文档串压缩。拆瘦评估：仅删全部注释+文档串只能降到约 162KB（>150KB 目标），再降须压缩面向审阅者的中文问题文案（属功能性输出），风险大于收益，按任务授权不做硬拆。

回归（mae-methods-r6-001，input-r6 → extract/build/finalize 全链路）：57 事实/0 冲突/0 缺口、57/57 quote 逐字命中、正文数值 29/29 映射、fail 0/warn 0、status=ok、contract_validation ok，与 2.6.5 基线完全一致（不劣化）。

## 2.6.5

针对 MAE（Masked Autoencoders）论文（He et al., CVPR 2022, arXiv:2111.06377v3）第 6 轮新论文自测（skill-tests3/writing09/input-r6：config.yaml〔mask_ratio=0.75/ViT-L/16/decoder 8×512/lr=1.5e-4/batch=4096/epochs=800/ImageNet-1K/fine-tune lr=1e-3 等〕+ notes.md〔第 3/4 节真实数字/引文〕+ train.log〔合成 fixture，标注 synthetic-test-fixture〕+ case.json/task.md，extract→build→finalize）发现并保守修复：

- **斜杠型号标识符未豁免**：`_N01_EXEMPT_RE` 认 `ResNet-50/CIFAR-10` 类「字母-数字」但不认 `ViT-L/16`/`ViT-H/14` 类「字母-字母/数字」斜杠型号，正文「ViT-L/16」里的 16 会被当普通数值，按值误映射到 `backbone=ViT-L/16` 事实（材料恰好含该值时零 N01 但溯源路径错误，缺该事实时即误报 N01）。补 `\b[A-Za-z][A-Za-z0-9._-]*-[A-Za-z]+/\d+(?:\.\d+)?\b` 斜杠型号分支，16/14 不再进入数值扫描；型号后的普通数值（ViT-L/16 的主干深度为 64）照常 N01。
- **四舍五入容差抢精确来源**：正文「cutmix 为 1.0」会同时命中 `cutmix=1.0` 与 `β2=0.999`（`rounds_to` 允许 1.0↔0.999，容差 1%），且按事实顺序 β2 先出现，fact_map 把 1.0 误指向 β2。`_map_number` 改为精确命中（`nums_close`）优先、容差命中（`rounds_to`）兜底，1.0 稳定映射到 cutmix，0.912→0.91234 的容差兜底不回归。

验证（mae-methods-r6-001）：57 事实/0 冲突/0 缺口；W01/humanize 引文行豁免（`>` 行 approximately/several/in order to/robust and reliable 不动，自写句 In order to → To 自动去除）、N01 标识符豁免（ViT-L/16/ImageNet-1K/mask_ratio/75%/arXiv:2111.06377v3/DOI 10.48550/arXiv.2111.06377/日期 2021-12-19）均通过；quote 逐字 57/57 命中；coverage.files_read=config.yaml/notes.md/train.log；selftest 全过（新增 slash_model_identifier_exempt/slash_identifier_value_after_still_n01/rounded_fallback_still_ok 3 例，90→93）。

## 2.6.4

针对 Label Smoothing 论文（Müller, Kornblith & Hinton, NeurIPS 2019, arXiv:1906.02629v3）第 5 轮新论文自测（skill-tests3/writing09/input-r5：config.yaml〔α=0.1/温度 T=1.9/1.4/1.13/lr=0.1/batch=128/iterations=64000/epochs=100/CIFAR-10/ImageNet 等〕+ notes.md〔第 3/4 节真实数字/引文〕+ train.log〔合成 fixture，标注 synthetic-test-fixture〕+ case.json/task.md，extract→build→finalize）发现并保守修复：

- **β（beta）散文参数缺失**：`_PROSE_PARAM_NAMES` 认 α/γ/π/σ 但不认 β，正文「β = 1」会按数值 1 误映射到梯度裁剪 `grad_clip_norm=1.0` 或 GPU 数等无关事实，fact_map/参数表溯源失真（无 N01 报错，但来源错误）。补 `beta/β` 规范键，与 α/γ/π/σ 同级。

验证（label-smoothing-methods-r5-001）：51 事实/0 冲突/0 缺口；W01/humanize 引文行豁免（`>` 行 approximately/several/in order to/robust and reliable 不动，自写句 In order to → To 自动去除）、N01 标识符豁免（CIFAR-10/CIFAR-100/ImageNet/α/β/Temperature/arXiv:1906.02629v3/DOI 10.48550/arXiv.1906.02629/2020-06-10）均通过；quote 逐字 51/51 命中；coverage.files_read=config.yaml/notes.md/train.log；selftest 全过（新增 prose_beta_distillation/beta_semantic_not_grad_clip 2 例，88→90）。

## 2.6.3

针对 Focal Loss / RetinaNet 论文（Lin et al., ICCV 2017, arXiv:1708.02002）全新自测（skill-tests3/writing09/input-r4：config.yaml〔α=0.25/γ=2/lr=0.01/90k 迭代/COCO 等〕+ notes.md〔第 4/5 节真实数字/引文〕+ train.log〔合成 fixture，标注 synthetic-test-fixture〕+ case.json/task.md，extract→build 两轮→finalize）发现并保守修复：

- **aspect ratio 被误抽为 split_ratio**：划分比例触发词含 bare `ratio`，锚点「aspect ratios {1:2, 1:1, 2:1}」与「positive-to-negative ratio 1:3」被当成 train/val/test 划分，制造 split_ratio 噪声与 C3 冲突。extract 与 R01 两侧触发词去掉 bare `ratio`（保留 划分/比例/split/train/test/val），数据划分语境照常识别。
- **同一标识符大小写/分隔符误报冲突**：config `ResNet-50-FPN`/`COCO` 与日志 CLI `resnet50_fpn`/`coco` 被 C1/C2 误报为冲突。`find_conflicts` 新增 `_value_sig`：数值/数值串按数值精确比较，非数值标识符归一化（小写、去连字符/下划线）后再比较，SGD vs Adam 仍照常冲突。
- **运行时间 ms 假冲突**：`122 ms per image compared to 172 ms` 两个不同对象时延被 `_UNIT_COUNT_RE` 抽成同键 `ms` 事实并报 C4。`_UNIT_COUNT_RE` 去掉 `ms`（运行时延是结果而非方法参数，ps/ns/fs 等仿真时间步保留）。
- **γ/π/σ 希腊字母散文参数**：`_PROSE_PARAM_NAMES` 只认 α 不认 γ/π/σ，Focal Loss 的 `γ = 2`、`π = .01`、`σ = 0.01` 无法从笔记精确溯源。补 `gamma/γ`、`prior/π`、`sigma/σ` 规范键。

验证（focal-loss-methods-r4-001）：59 事实/0 冲突/0 缺口；W01/humanize 引文行豁免、N01 标识符豁免（RetinaNet/ResNet-50-FPN/trainval35k/COCO/γ/α/arXiv:1708.02002v2/DOI 10.48550/arXiv.1708.02002/2018-02-07）均通过；quote 逐字全部命中；coverage.files_read=config.yaml/notes.md/train.log；selftest 全过（新增 aspect_ratio_not_split/unit_ms_not_extracted/prose_gamma_alpha_prior/identifier_spelling_not_conflict/distinct_optimizer_conflict_kept 5 例）。

## 2.6.2

针对 AdamW 论文（Loshchilov & Hutter, ICLR 2019, arXiv:1711.05101）全新自测（skill-tests3/writing09/input-r3：config.yaml + notes.md〔第 4/5 节真实数字/引文〕+ train.log〔合成 fixture，标注 synthetic-test-fixture〕+ case.json/task.md，extract→build 两轮→finalize）发现并保守修复：

- **D01 复现章节标题误报**：`SECTION_HEADING_KEYWORDS["reproducibility"]` 的关键词 `reproducib`/`reproduce` 均不是 `Reproduction` 的子串（`reproduction` 第 8 个字符是 t 而非 e/i），导致 SKILL 示例标题「Reproduction and limitations」被判缺节 D01。改为 `reproduc` 前缀，覆盖 reproduce/reproduction/reproducible/reproducibility，不再误报。

验证（adamw-methods-r3-001）：37 事实/0 冲突/0 缺口；终稿 17/17 数值溯源、0 N01/V01/X01/P02/N02/D0x/R01、37/37 quote 逐字命中、coverage.files_read=config.yaml/notes.md/train.log；W01 对 approximately/several 自写句拦截、`>` 引文行豁免验证通过；humanize 只动自写句（It is worth noting that 去除，引文行 in order to/robust and reliable 不动）验证通过；CIFAR-10/ImageNet32x32/arXiv:1711.05101v3/DOI 10.48550/arXiv.1711.05101/日期 2019-01-04 全部不误报。

## 2.6.1

针对 Adam 论文真实材料全新自测（skill-tests3/writing09/input-new：config.yaml + notes.md〔adam.txt 第 6 节逐字摘录〕+ train.log〔合成 fixture，标注 synthetic-test-fixture〕+ case.json/task.md，extract→build 两轮→finalize）发现并修复：

- **> 引文行不参与数值/版本/比例溯源**：引文是材料原文逐字摘录，但 `_extract_prose_numbers/_extract_prose_versions/_extract_prose_ratios` 仍扫描引文行，把 784/10,000/5-10x/2/1000/2015 等原文数字误报 N01（与 W01/humanize 对引文行豁免的设计矛盾）。修复后引文行逐字保留且零误报。
- **M01 占位符整词匹配**：PLACEHOLDER_RE 的 NA/N/A 无词边界，命中 convolutional/alternating/unavailable 内部的 "na"（真实材料 4 处误报）。拉丁短词（XX/TBD/TODO/N/A/NA/unknown/placeholder）改为整词匹配。
- **5x5/3x3 形状数值不逃逸**：num_token_spans 把「x/× 后跟数字」的写法当标识符跳过，无来源核尺寸逃过 N01；现按单位写法参与溯源（selftest：卷积核大小为 5x5 → N01）。
- **Algorithm/Eq./Listing 编号豁免**：与图表号同类；此前 Algorithm 1 的 "1" 经 rounds_to 容差误映射到 β2=0.999 等无关事实，现按标识符豁免。
- **"tested" 形容词不再绑定 test 作用域**：the tested machine learning problems 曾把默认 α=0.001 抽成 test 专用值（可致 T02 假歧义）；只保留 tested on/against/with 的评测动词用法。
- **humanize 句首大写**：In order to 位于句首（行首/句点后）替换为 To，不再产出 ". to make ..." 小写句首病句。
- **V-VAGUE/V-STYLE 零命中台账**：build 每轮都执行扫描，零命中也写 checked=1/passed=1；干净终稿的 verification.checks 不再缺这两条（SKILL 承诺逐项写入）。
- **quote_status 持久化**：build 每轮把 verified/repaired/unverified 写回 facts.json/state.json，交付 fact_map.json 逐条带 quote_status（此前仅在异常时落盘，全过时字段缺失）。
- **selftest 76 → 83 例**：新增引文行数值/版本豁免、5x5 N01、Algorithm 编号豁免、NA 词边界正反例、句首 In order to 回归用例。

验证（adam-methods-001）：26 事实/0 冲突/1 缺口（setup：论文未报告硬件/软件/种子，如实标 partial 并进 missing_information/pending_human）；终稿 10/10 数值溯源、0 N01/V01/W01/P02/D0x/R01、26/26 quote 空白规范化后逐字命中 adam.txt 原文、coverage.files_read=config.yaml/notes.md/train.log；W01 对 approximately/several 自写句拦截、引文行豁免验证通过；humanize 只动自写句（引文行/代码块不动）验证通过；CIFAR-10/c64-c64-c128-1000/arXiv:1412.6980/DOI 10.48550/arXiv.1412.6980/日期 2014-12-22/Figure 3/Algorithm 1 全部豁免不误报。

## 2.6.0

写作09 竞争情报提炼优化（情报来源：CFZWzsc 引文逐字闸门、Sumnesoon 含糊词检测、Quanta-Byte 标识符豁免、cz-ssb/gelandema 故障注入自测）：

- **W01 含糊词拦截（fail）**：build 对正文自写句扫描「适当/若干/较大/较多/大致/大约/大概/略微/稍微/approximately/approx/several/roughly/numerous/a number of 等」模糊量词并判 fail；`>` 引文行与代码块不检查（材料原文逐字保留）。
- **humanize 去模板化（自动修复）**：build 先对自写句删除/替换「值得注意的是/值得一提/It is worth noting that/delve into/dive into/robust and reliable/in order to」等 AI 腔模板，只动自写句（引文行/代码块不动），修改逐条写入 review.md 与 result.changes；不引入新数值，不影响 N01 溯源。
- **N01 标识符豁免白名单**：模型名/数据集名（ResNet-50/CIFAR-10/GPT-2/stage-1）、DOI（10.1145/…）、arXiv 编号（2005.14165v4）、日期（2024-01-15、2024 年 1 月 15 日）、图表号（图 3/Table 2/图 1-2）不参与数值溯源，降误报；其后的普通数值照常拦（selftest：`ResNet-50 的主干深度为 64` 仍 N01）。
- **quote 逐字纪律（Q01）**：build 对全部事实 quote 做空白规范化子串找回校验（保留连字符的严格匹配 + 软连字符拼合回退），失败退回 file:line 原文行重取（repaired），仍失败标 `quote_status=unverified` 并写 Q01（warn）+ finalize 的 uncertainty；参数表新增 quote 列（CSV/MD 完整、result.json 截 80 字符保精简）。修复 `normalize_quote` 吞行尾破折号导致「Arithmetic 2D-」类逐字 quote 假阴性的缺陷。
- **coverage.files_read/files_not_read**：按 extract 的逐文件读取状态列出材料读取/未读取清单。
- **verification.checks 扩充**：新增 `V-VAGUE`（无含糊词）、`V-STYLE`（AI 腔已去除）、`V-QUOTE`（quote 为原文连续片段）。
- **故障注入自测**：selftest 59 → 76 例全过（新增含糊词×2/引文行豁免/标识符豁免×2/豁免后普通数值、humanize 只动自写句×6、quote 逐字/伪造/退回重取/无法找回×5）。
- **docs/usage-gain.md**：gpt3-methods-001 真实案例「无校验基线 vs 本包」对照：基线稿 6 fail（N01×1/W01×2/P02×1/D02×2）+3 warn（M01×2/Q01×1）全被拦下，修正稿 18/18 数值溯源、174/174 quote 命中、0 误报。
- 版本号 2.6.0（SKILL.md frontmatter / methods.py / script_versions）。

## 2.5.0

针对平台 standalone judge 崩溃（"Standalone evaluation failed: RuntimeError"，9 次 evaluation_error）的稳健性修复：

- **默认关闭二进制工件**：finalize 默认不再生成 `methods.docx`/`methods_preview.pdf`（A/B 对照证明第 1 轮纯文本工件版本两次正常出分，含二进制工件的 v2.x 全部崩溃）；设置 `WEEKLY_METHODS_BINARIES=1` 才生成。
- **result.json 精简**：evidence/facts 只保留 80 字符短引用；`primary_result.fact_map` 改为计数+指向 `outputs/fact_map.json`；契约 `source_map` 剥离 fact 内 quote 长文本；完整溯源数据保留在 fact_map.json/facts.md。
- 输出形态回归 v1.0.0 的「纯文本工件」安全配置，同时保留 v2.x 的抽取/回映射/11 项校验能力。

## 2.4.4

- 脚本调用改为绝对路径 `/skills/weekly-skill/scripts/methods.py`（A/B 对照后判定与崩溃无关，但保留为正确约定）。

## 2.4.3

针对 LoRA 论文材料（lora.pdf）的噪声冲突与单位值/章节引用缺陷修复：

- **PDF 表格行噪声过滤**：新增 `_is_table_cell_line`（数值单元格主导或长空白多列对齐的行）分类，PDF 文本层只在正文句子行抽取参数/数据集/统计/比例（GPU/硬件与步骤不受限）。RoBERTa/DeBERTa/GPT-2 超参数表里的 batch size 16/32、epochs 10/30、learning rate 5E-04、LoRA α 8/32、CLS Dropout 0.15、Warmup Ratio 0.06 等不再泄漏成跨模型噪声事实；真实值 r=8/16、α=16、dropout=0.05 仍可从笔记散文/config 抽取。
- **PDF 按节跟踪模型作用域**：节标题（D.1 RO BERTA / D.3 GPT-2 / D.4 GPT-3）与正文模型名跟踪 gpt3/gpt2/roberta/deberta 作用域，参数与 GPU 事实打模型作用域；`find_conflicts` 的 general 值只对显式阶段（train/val/test/baseline）归并。D.1 RoBERTa 的 seq len 128、D.3 GPT-2 的 5 epochs、GPT-2 medium 的 RTX8000 不再与 GPT-3 章节互报冲突；general 值之间仍单独互相比对（config r=16 vs notes r=8 注入冲突照常被 C1 捕获）。
- **数据集名/版本捕获清洗**：`_clean_name_token` 排除停用词与单字母（dataset of/is/a、corpus for、benchmark and、"Full version available" 不再成噪声事实）；PDF 里 "(Version 2)" 纯数字论文版本号不算数据集版本。
- **散文参数 gap 校验**：名称与数值之间只允许空白/连接语，"rank-4" 不再拆成 rank=-4、"| 32 |" 表格残片不再当参数；`_PROSE_PARAM_NAMES` 补 dropout 概率/权重衰减因子 等写法。
- **GB/MB 与 ×-fold 单位值抽取**：`_extract_unit_value_facts` 抽取 350GB→35MB（storage）、1.2TB→350GB（gpu_memory）、10,000×/10000x/3 times（ratio，按 params/memory 上下文分作用域）、18M（trainable_params，base/big 变体分作用域）；"从 X 降到 Y" 合并为一条事实（两个数值都可回映射），多值算式行与 "8 x NVIDIA Tesla V100" 硬件计数不误抽；UNIT_AFTER 补 x/×/times/fold/TB，正文 350GB/35MB/1.2TB/10,000×/3×/18M 均可回映射。
- **N01 章节引用豁免**：正文纯章节引用（7.1 节 / Section 7.1 / 第 3 章）不再误报无来源数字；普通数值（学习率为 7.1、19 小时）照常抓 N01。
- **基线名事实**：论文正文对照段的 Fine-Tuning/AdapterH/BitFit 等 → baseline 事实（非数值名称不参与冲突检测），结果表统计噪声过滤后 baseline 要素覆盖不回退。
- 验证：lora.pdf 材料事实 385 → 147、噪声冲突 14 → 1（仅注入的 r 冲突），六类覆盖 1/1/1/1/1/1、缺口 0；attention.pdf 案例与 2.4.2 基线一致（2 冲突/2 缺口）；selftest 46 → 59 例全过。
- 版本号 2.4.3（SKILL.md frontmatter / methods.py / script_versions）。

## 2.4.2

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
