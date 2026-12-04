# methods-experiments-writing

把散落的实验材料（配置/日志/代码/CSV/LAMMPS/SLURM/数据说明/依赖/自由文本笔记/PDF 文本层）自动抽取成带 `file:line` 的事实库与六段写作 brief，Agent 写自然正文，脚本自动把正文每个数字/版本/命令/模型名/划分比例/统计显著性回映射到材料，抓无来源数字/版本/比例(N01/V01/R01)、串条件值(X01/T02)、捏造完整命令/GPU(P02/N02)、占位符(M01)、冲突值(C1)、缺节/节空/节过短(D01/D02/D03)、含糊词(W01)；N01 对模型名/数据集名(ResNet-50/CIFAR-10)/DOI/arXiv/日期/图表号豁免降误报；build 先对自写句去模板化（humanize，`>` 引文行/代码块不动），再逐字校验每条事实 quote 为材料原文连续片段（Q01，找回失败退回 file:line 重取或标 uncertainty）。交付 methods.md + 参数表(name/value/unit/object/scope/source/quote/status) + fact_map + 问题清单 + result.json 契约校验（docx/PDF 预览默认关闭，`WEEKLY_METHODS_BINARIES=1` 才生成）。

## 解决什么问题

基础 Agent 做方法与实验章节的失败模式，本 Skill 用脚本固定：

1. 编造数值 → build 自动把正文每个数字回映射到材料，抓 N01（无来源数字）。
2. 参数与配置/日志不一致 → 自动抽取事实 + 冲突检测（C#，lr/learning_rate 等同义键归并）+ 取值优先级。
3. 串条件值 → X01（数值出现在错误阶段）/ T02（同数值多作用域未指明条件）。
4. 数字/命令无来源 → fact_map.json + 逐句回映射 + P02（捏造命令）。
5. 占位符当事实 → M01（待定/TBD/XX）。
6. 缺六类要素 → 自动缺口检测（G#）+ 有序步骤序列 + questions.md 追问清单。
7. 材料只有自由文本笔记、没有标准配置格式 → 仍按「参数名 + 动词/句式 + 数值」「数值 + 计数名词」抽取参数（学习率设为 2e-5 / batch size 取 32 / 训练 5 个 epoch / learning rate of 2e-5），参数名经 lr↔learning_rate、batch↔batch_size 等别名归并；Markdown 参数表（| 参数 | 取值 |）、软件版本（PyTorch 2.0.1、CUDA 11.8）、代码块完整命令、统计表述（p<0.05、91.2±0.3）与划分比例（8:2/8:1:1）同样被抽取。
8. 只写一段摘要 / 缺六段章节 → build 机器核查六段标题存在与内容非空（D01 缺节、D02 节空、D03 节过短），正文划分比例无来源 → R01。
9. 只有 Markdown 无法核验 → 附参数表（含逐字 quote）+ 来源映射 + 契约校验；docx/PDF 预览可选（默认关闭）。
10. 材料含 nan/inf 记号 → 保留为字符串，所有 JSON 落盘经 NaN/Infinity 清洗（allow_nan=False），result.json 始终是合法 JSON，严格校验器不会崩。

## 方法

自动抽取（config/log/code/LAMMPS/SLURM/CSV/notes/PDF 文本层，含 GBK 解码）+ 散文参数抽取（无标准配置格式时的「参数名 + 动词 + 数值」与「数值 + 计数名词」句式，中英双语）+ Markdown 参数表抽取 + 软件版本/代码块命令/统计显著性/划分比例抽取 + 有序步骤提取 + 语义类别/兼容作用域冲突检测 + 同义参数键归并 + 取值优先级（log > cli > config > code > notes）+ 正文回映射校验（N01/V01/X01/T02/C1/M01/N02/P02/D01/D02/D03/R01/W01，含百分数量纲 80%↔0.8、N01 标识符豁免白名单、前置/后置枚举作用域、共享条件句识别与完整命令精确匹配）+ 自写句去模板化（humanize）+ 事实 quote 逐字找回校验（Q01）+ 六段章节结构核查 + 六类要素缺口检测 + coverage.files_read/files_not_read + output_contract 回填后重读校验 + JSON NaN 清洗。单脚本多子命令（`extract / build / finalize / selftest`）。

## 依赖

Python 标准库实现主流程；读取 PDF 文本层调用预装 `pdftotext`（不可用/无文本层则声明解析缺口），可选 pandoc/python-docx/libreoffice 生成 PDF/DOCX 预览（缺则跳过并声明）。

## 输入 / 输出

- 输入：`/input/`（配置 `.yaml/.json/.toml/.ini`、日志 `.log`、代码 `.py`、`in.*`/`.slurm`、`.csv/.tsv`、`.md/.txt`、真实 `.pdf` 文本层、`requirements.txt`、`case.json`、`task.md`）
- 工作：`/app/work/brief.md`（数据/步骤/设置/对照/复现/限制六段清单与冲突缺口）
- 输出：`/app/output/`
  - `methods.md`（docx/PDF 预览默认关闭，`WEEKLY_METHODS_BINARIES=1` 才生成）
  - `param_table.csv/.md`（名称/取值/单位/作用对象/作用域/来源/quote/状态，quote 为材料原文连续片段）
  - `fact_map.json`（正文↔事实映射）、`questions.md`（缺口+冲突追问）
  - `review.md`、`check_report.json`、`result.json`（回填 output_contract + `missing_information` + `contract_validation` + `coverage.files_read/files_not_read` + 逐项 `verification.checks`）
  - 参数表只保留数据/训练/评价/环境/硬件/基线参数，排除指标结果、命令和重复日志回声。

## 调用步骤

```bash
python3 /skills/weekly-skill/scripts/methods.py extract   # 自动抽取事实，并生成 work/brief.md 六段式写作 brief
# 读 brief.md，按六段结构写 work/draft.md（自然正文，无需标记）
python3 /skills/weekly-skill/scripts/methods.py build     # 回映射校验 → review.md
python3 /skills/weekly-skill/scripts/methods.py finalize  # 组装输出
python3 /skills/weekly-skill/scripts/methods.py selftest  # 负例自检
```

## 限制与失败处理

- 无正文且无事实：标 `failed`，不编造。
- 材料缺要素 / 必填字段为空：标 `partial` + questions.md 追问；空字段写入 `missing_information`（字段 + 原因）。
- `status` 由「必填字段非空 + 证据校验 fail==0 + 无未决冲突/缺口/warn」共同决定；未决项进入 questions.md 和 pending_human，不由“无报错就 ok”决定。
- 编码乱码：gb18030 自动解码，失败则如实声明。
- PDF/DOCX 预览依赖 pandoc/python-docx，缺失时跳过并注明。
- nan/inf 记号保留为字符串；JSON 落盘 NaN/Infinity 清洗，不产生非法 JSON。

## 示例

- `examples/example_result.json` 示意输出（synthetic 合成示例，非正式案例结果）。

## 版本

- 2.7.1（当前）：DDPM 论文第 7 轮新论文自测修复：β 调度 CLI `--beta1`/`--betaT` 与 config `beta_1`/`beta_T` 归并到同一规范键（beta1→beta_1、betat/betaT→beta_t），消除参数表重复行与 CLI/config 不一致时冲突检测漏报；`verification.checks` 无划分比例时也写入 V-RATIO 零命中台账（与 V-SRC-VER/V-SRC-CMD 一致）。selftest 113→117 例。DDPM r7 全链路 40 事实/40 quote 逐字/19 数值全溯源/status=ok 无回归。
- 2.7.0：最后冲刺收敛版。①回映射容差收口：rounds_to 须同时满足 舍入一致 + |Δ|≤1% + 相对差<0.5% + 整数部分不变，0.999 写成 "1"、9.97 写成 "10" 跨整数舍入报 N01（精确命中优先已在 2.6.5，0.912→0.91234 兜底不回归）。②裸年份豁免：in/于/年/~ + 4 位数字且在材料同段存在该年份文本 → 豁免 N01（fact_map 记 type=year），材料无该年份或 "2015 个样本" 照常 N01。③k/K 后缀统一千倍解析（90k/90K → 90000；此前 90k 静默跳过、90K 当 90；KB/kb 字节单位除外）。④打包卫生守卫：finalize 前扫描包目录，__pycache__/.pyc/.DS_Store/非白名单二进制 → warning 并拒绝进包清单（明细不进 result 体积）；examples 审计：零第三方 import、全部标注 synthetic、示例脚本逐个 py_compile + 冒烟。⑤selftest 93→113 例（容差边界/裸年份正反/k-K 后缀/卫生守卫/examples 审计），MAE r6 全链路回归不劣化（57 事实/57 quote 逐字/status=ok）。⑥死代码清理（parse_num/value_nums/_line_finder）。
- 2.6.5：MAE 论文新论文自测修复：斜杠型号标识符（ViT-L/16 / ViT-H/14）进入 N01 豁免白名单（此前 "/16" 的数字按值误映射到 backbone 事实）；正文数值回映射精确命中优先于四舍五入容差（1.0 不再被 0.999 抢来源）；selftest 90→93 例。
- 2.6.1：Adam 论文真实材料全新自测修复：> 引文行不参与数值/版本/比例溯源（原文 784/10,000/5-10x/2015 不再误报 N01）、M01 占位符整词匹配（NA 不再命中 convolutional/alternating 内部 "na"）、5x5/3x3 形状数值参与溯源、Algorithm/Eq./Listing 编号豁免、"tested" 形容词不再绑定 test 作用域、humanize 句首 In order to→To、V-VAGUE/V-STYLE 零命中也写台账、quote_status 逐条持久化到 fact_map；selftest 76→83 例。
- 2.6.0：W01 含糊词拦截、humanize 去模板化（只动自写句）、N01 标识符豁免白名单（模型名/数据集名/DOI/arXiv/日期/图表号）、quote 逐字找回校验（Q01，失败退回重取或标 uncertainty）、参数表 quote 列、coverage.files_read/files_not_read、V-VAGUE/V-STYLE/V-QUOTE 台账、故障注入自测 59→76 例、docs/usage-gain.md 真实案例 A/B 对照。
- 2.5.0：finalize 默认只产出文本工件（不生成 docx/PDF，设 `WEEKLY_METHODS_BINARIES=1` 才开启），result.json 精简（evidence/facts 短引用、fact_map 计数+指向、source_map 剥 quote），修复平台 standalone judge 对二进制/超大 JSON 的 RuntimeError（A/B 对照：纯文本 v1.0.0 正常出分、含二进制 v2.x 全部崩溃）。
- 2.4.4：脚本调用改为绝对路径 `/skills/weekly-skill/scripts/methods.py`。
- 2.4.3：PDF 表格行噪声过滤（数值单元格主导/多列对齐行不抽取参数，RoBERTa/DeBERTa/GPT-2 超参数表不再泄漏 batch size/epochs/α 等跨模型冲突）；PDF 按节跟踪模型作用域（D.1 RoBERTa 的 seq len 128、D.3 GPT-2 的 5 epochs、RTX8000 属 GPT-2），general 值只对 train/val/test/baseline 阶段归并；数据集名/版本捕获排除停用词与纯数字论文版本（"dataset of/is/a"、"Version 2" 不再成噪声）；"rank-4" 连字符不再拆成 rank=-4；GB/MB 单位值抽取（350GB→35MB→storage、1.2TB→350GB→gpu_memory、10,000×/3 times→ratio、18M→trainable_params）；正文纯章节引用（7.1 节/Section 7.1/附录 B）不再误报 N01。selftest 59 例。
- 2.4.2：散文参数抽取补 rank r/α（"秩 r 设置为 8""α 固定为 16" → r/alpha，lora_r/lora_rank/lora_alpha 别名归并），LoRA 材料 r/α/dropout 全部带 file:line 抽取、注入冲突被 C1 捕获；selftest 46 例。
- 2.4.1：P100/V100/A100/TPU 等 GPU/硬件型号与数量抽取（硬件事实 → setup 覆盖与 N02 回映射）、千分位数字解析（100,000 steps → 100000）、CSV 行实体作用域与同列同值折叠（结果表不再误报冲突）、PDF 噪声过滤（newstest2014 不拆 test=2014、Pdrop 不当 p 值、TFLOPS 换算行不抽取硬件、warmup 步数独立键）、模型变体作用域（base/big 步数不互报冲突）、selftest 46 例。
- 2.4.0：D01/D02/D03 章节结构核查、R01 划分比例溯源、Markdown 参数表/软件版本/代码块命令/统计显著性抽取、共享条件句 X01 修正、有序列表序号排除、NaN/Infinity JSON 清洗、契约字段同义表扩充、统计缺口追问、selftest 34 例。
- 历史变更见 `CHANGELOG.md`。
