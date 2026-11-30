# 置信度 rubric（confidence）

每条断言必须标注置信度，依据可复现：

| 置信度 | 判据 | confidence_basis |
|---|---|---|
| high | 原文直接陈述，证据逐字可定位到结果/结论/方法参数句 | direct_evidence |
| medium | 原文直接陈述但带条件/限定，或证据跨句 | direct_evidence |
| low | 需推理/归纳才能得出，或依赖他人被引结论 | indirect_inference |

规则：
1. 没有逐字证据的断言不得标 high。
2. `confidence_basis` 与 `confidence` 必须自洽：`indirect_inference` 只能标 `low`；`high` 必须是 `direct_evidence`。
3. 无法判断真假的断言不写入（或写入并在 conditions 注明"待人工确认"，confidence=low）。
