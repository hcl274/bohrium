# 三张台账 Schema

## fact_ledger（事实台账）

当前实现：`facts.json` 每条为 `id,file,line,kind,key,value,quote,path,scope`；`fact_map.json` 记录正文行、数字/版本/完整命令到事实 ID 的回映射。正文用自然语言，不要求 `[S#]` 标记。

## parameter_ledger（参数台账）

当前 `param_table.csv/.md`：`name,value,unit,object,scope,source,status`——名称/取值/单位/作用对象/作用域/`file:line` 来源齐全；冲突行标 `conflicting`，不得抹掉其他来源。

## evidence_matrix（证据矩阵，六行）

`element,status,evidence,source_number`——六行对应 步骤/设置/参数/数据集/基线/复现限制；`status` 取 `covered|partial|missing`。

## 缺口与冲突

- 缺口：G# 含 `element,description,impact,action`，写入 `questions.md`、`pending_human` 和 `coverage.missing`；含 repetition 显式缺失与对照语境下统计方式缺失两类。
- 冲突：同一语义参数在兼容作用域出现不同取值时不合并，C# 含全部 `values` 与 `fact_ids`，写入 `questions.md`；正文标 `【待作者确认】`。

## 章节结构与比例（v2.4+）

- D01 缺节 / D02 节空（fail）、D03 节过短（warn）：build 按六段标题关键词（中英）核查正文结构，对应 `verification.checks` 的 V-SECTIONS。
- R01：正文划分比例（8:2/8:1:1）必须命中材料 `split_ratio` 事实，对应 V-RATIO。
- JSON 落盘统一经 NaN/Infinity 清洗（allow_nan=False），`result.json` 始终为合法 JSON。
