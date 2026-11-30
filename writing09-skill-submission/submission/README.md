# methods-experiments-writing

把散落的实验材料（配置/日志/代码/CSV/LAMMPS/SLURM/数据说明/依赖）自动抽取成带 `file:line` 的事实库与有序步骤序列，Agent 写自然正文，脚本自动把正文每个数字/版本/命令/模型名回映射到材料，抓无来源数字/版本(N01/V01)、串条件值(X01/T02)、捏造完整命令/GPU(P02/N02)、占位符(M01)、冲突值(C1)。交付 methods.md + docx + PDF 预览 + 参数表(name/value/unit/object/scope/source/status) + fact_map + 问题清单 + result.json 契约校验。

## 解决什么问题

基础 Agent 做方法与实验章节的失败模式，本 Skill 用脚本固定：

1. 编造数值 → build 自动把正文每个数字回映射到材料，抓 N01（无来源数字）。
2. 参数与配置/日志不一致 → 自动抽取事实 + 冲突检测（C#，lr/learning_rate 等同义键归并）+ 取值优先级。
3. 串条件值 → X01（数值出现在错误阶段）/ T02（同数值多作用域未指明条件）。
4. 数字/命令无来源 → fact_map.json + 逐句回映射 + P02（捏造命令）。
5. 占位符当事实 → M01（待定/TBD/XX）。
6. 缺六类要素 → 自动缺口检测（G#）+ 有序步骤序列 + questions.md 追问清单。
7. 材料只有自由文本笔记、没有标准配置格式 → 仍按「参数名 + 动词/句式 + 数值」「数值 + 计数名词」抽取参数（学习率设为 2e-5 / batch size 取 32 / 训练 5 个 epoch / learning rate of 2e-5），参数名经 lr↔learning_rate、batch↔batch_size 等别名归并。
8. 只有 Markdown 无法核验 → 附 docx + PDF 预览 + 参数表 + 来源映射 + 契约校验。

## 方法

自动抽取（config/log/code/LAMMPS/SLURM/CSV/notes/PDF 文本层，含 GBK 解码）+ 散文参数抽取（无标准配置格式时的「参数名 + 动词 + 数值」与「数值 + 计数名词」句式，中英双语）+ 有序步骤提取 + 语义类别/兼容作用域冲突检测 + 同义参数键归并 + 取值优先级（log > cli > config > code > notes）+ 正文回映射校验（N01/V01/X01/T02/C1/M01/N02/P02，含百分数量纲 80%↔0.8、前置/后置枚举作用域与完整命令精确匹配）+ 六类要素缺口检测 + output_contract 回填后重读校验。单脚本多子命令（`extract / build / finalize / selftest`）。

## 依赖

Python 标准库实现主流程；读取 PDF 文本层调用预装 `pdftotext`（不可用/无文本层则声明解析缺口），可选 pandoc/python-docx/libreoffice 生成 PDF/DOCX 预览（缺则跳过并声明）。

## 输入 / 输出

- 输入：`/input/`（配置 `.yaml/.json/.toml/.ini`、日志 `.log`、代码 `.py`、`in.*`/`.slurm`、`.csv/.tsv`、`.md/.txt`、真实 `.pdf` 文本层、`requirements.txt`、`case.json`、`task.md`）
- 工作：`/app/work/brief.md`（数据/步骤/设置/对照/复现/限制六段清单与冲突缺口）
- 输出：`/app/output/`
  - `methods.md` + `methods.docx`（可编辑）+ `methods_preview.pdf`（预览）
  - `config-check.json`（带来源的配置核对与正文行定位）、`hyperparameters.json`（训练参数候选）
  - `param_table.csv/.md`（名称/取值/单位/作用对象/作用域/来源/状态）
  - `fact_map.json`（正文↔事实映射）、`questions.md`（缺口+冲突追问）
  - `review.md`、`check_report.json`、`result.json`（回填 output_contract + `missing_information` + `contract_validation` + 逐项 `verification.checks`）
  - 参数表只保留数据/训练/评价/环境/硬件/基线参数，排除指标结果、命令和重复日志回声。

## 调用步骤

```bash
python3 scripts/methods.py extract   # 自动抽取事实，并生成 work/brief.md 六段式写作 brief
# 读 brief.md，按六段结构写 work/draft.md（自然正文，无需标记）
python3 scripts/methods.py build     # 回映射校验 → review.md
python3 scripts/methods.py finalize  # 组装输出
python3 scripts/methods.py selftest  # 负例自检
```

## 限制与失败处理

- 无正文且无事实：标 `failed`，不编造。
- 材料缺要素 / 必填字段为空：标 `partial` + questions.md 追问；空字段写入 `missing_information`（字段 + 原因）。
- `status` 由「必填字段非空 + 证据校验 fail==0 + 无未决冲突/缺口/warn」共同决定；未决项进入 questions.md 和 pending_human，不由“无报错就 ok”决定。
- 编码乱码：gb18030 自动解码，失败则如实声明。
- PDF/DOCX 预览依赖 pandoc/python-docx，缺失时跳过并注明。

## 示例

- `examples/example_result.json` 示意输出（标注为示例，非正式案例结果）。
