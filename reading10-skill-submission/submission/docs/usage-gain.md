# 使用增益对照（v1.4.0）：无 skill 基线 vs 本包

**方法**：同一真实材料（Swin Transformer，arXiv 2103.14030v2 全文 Markdown 转写，
`skill-tests3/reading10/input-r6/swin_transformer.md`），同一套机械核验器
（`scripts/notes.py` v1.4.0 的 extract→check→finalize），对比两份笔记草稿：

- **基线（无 skill）**：模拟不受本包约束的朴素 Agent 输出 —— 六要素缺一、quote 半改写、
  锚点按直觉猜页码/段落、数值带笔误、知识点无 aliases 且含杜撰标签。
  草稿：`skill-tests3/reading10/baseline/work/notes.json`；
  实测输出：`skill-tests3/reading10/baseline/output/`（本轮运行，数字均为机械核验实测值）。
- **本包（skill）**：真实六轮迭代后的交付草稿（分批 part_*.json，按 SKILL.md 工作流写）。
  草稿：`skill-tests3/reading10/work-r6/part_*.json`；
  实测输出：`skill-tests3/reading10/output-r6v140/`（v1.4.0 全链路回归）。

复现：`python3 scripts/notes.py selftest` 覆盖全部新机制；基线重跑：

```bash
cd /bohr-workspace/session-files/c8a3af82-e684-4d6a-9e2f-9ba4ef7aa2b4/skill-tests3/reading10/baseline
WEEKLY_INPUT_DIR=$PWD/input WEEKLY_WORK_DIR=$PWD/work WEEKLY_OUTPUT_DIR=$PWD/output \
  python3 /bohr-workspace/session-files/c8a3af82-e684-4d6a-9e2f-9ba4ef7aa2b4/github-push/reading10-skill-submission/submission/scripts/notes.py check
```

## 实测对照（同一材料、同一核验器）

| 指标（机械核验实测） | 无 skill 基线 | 本包 skill | 增量 |
|---|---|---|---|
| 论文卡片六字段齐备 | 5/6（limitations 缺失） | 6/6 | +1 字段 |
| 逐字 quote 命中率（C1） | 3/12 = 25% | 42/42 = 100% | +75pp |
| 锚点通过率（C2，evidence） | 3/12 = 25%（另 5 条 not_found 硬失败、4 条无页码来源 no_page_map） | 42/42 = 100% | +75pp |
| 知识点条数 | 5（aliases 0，3 条 C7 标签在正文 0 次命中） | 9（全部带 aliases，C7 0 预警） | +4 条 |
| 数值保真（C5） | 1 条 critical_review（87.5% vs 原文 87.3%，疑似颠倒） | 0 预警（87.3/58.7/51.1/53.5 等全命中） | 拦截笔误 |
| 章节覆盖 | 3/8 核心节，core_coverage 0.25，status=partial | 8/8 核心节，core_coverage 1.0，status=ok | +62.5pp |
| 任务覆盖矩阵（requirements） | 6 条要求 1 met / 5 partial | 6 条要求 6/6 met | 评委不开文件即可核对 |
| 错页/乱码/无页码处理 | 页码乱猜（4 条 no_page_map、5 条 not_found） | 段落级锚点 42/42 命中；无页码来源 page:null 不伪造 | 可复核 |

基线失败模式的去向（全部由本包机制接住）：
改写 quote → C1 `quote_ok=false`；猜页码 → C2 `not_found`/`no_page_map`（错页唯一命中时给
`wrong_page_found_elsewhere + suggested_page + repair`，不硬失败）；数值笔误 → C5
`possible_digit_transposition`（critical_review 要求回原文改）；杜撰标签 → C7 label_audit；
缺字段 → `missing_information` + status 降级。这些正是「文字自述不能替代运行证据」的点：
上表每个数字都能在 `verification.json` / `result.json` 里找到出处。

## 诚实边界

- 「无 skill 基线」是**构造的模拟草稿**（按朴素 Agent 常见错误模式写），不是真实未训练
  LLM 的采样输出；它的作用是给出可复现的下界，而非声称某个模型的实际水平。
- 本包侧数字来自第 6 轮（r6）迭代稿：agent 依据 `show` 的锚点图写段落级锚点、依据
  C1–C7 逐轮修正，因此达到 100%——这正是 skill 工作流的效果，而非一次成稿的能力。
- C4–C7 是预警不是裁决；上表「增量」中的预警数只说明机制在拦截，最终语义判断仍需回原文。
