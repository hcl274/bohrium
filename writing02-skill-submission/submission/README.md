# academic-language-polish

对学术文本做**逐句最小编辑**润色，交付改稿与逐处修改记录，守住原意、限定强度、否定范围、数据、单位、引用、公式与图表指向不变。当前版本 **1.3.3**。

## 解决什么问题

基础 Agent 润色的失败模式，本 Skill 用脚本固定：

1. 整段重写导致限定词消失/加强 → 限定强度守恒检查（`可能`↔`会`、`may`↔`will` **双向**，中英文都查）。
2. 顺手改数字/单位/引用/图表/公式 → 保护 span 逐字校验，被改即 fail 并由 `repair` 回退原文。
3. 术语跨章节漂移 → 术语表 + `status=locked` 全篇回扫 + 缩写首次出现检查。
4. 无修改记录或缺理由 → `changes.csv` 五要素强制，且原文/改文必须可回溯到对应文本。
5. 纯问答误触发改写 → SKILL.md 写清触发边界与不适用场景。
6. 过度同义替换偏移含义 → 最小编辑原则 + 保护 span + 否定范围保持。

## 方法

保护 span 检测 + 限定强度守恒（双向）+ 否定范围保持 + 术语表回扫 + 修改记录五要素 + 确定性回退（repair）+ 负路径测试。子命令 `prepare / verify / repair / selftest / finalize`，入口 `scripts/polish.py`，核验引擎 `scripts/_checks.py`。

## 依赖

纯 Python 标准库（3.10+），无第三方依赖。

## 输入 / 输出

- 输入：`/input/`（原稿 `.md/.txt/.tex` 或 `case.json` 内嵌正文、术语表、风格约束、`case.json`、`task.md`）
- 输出：`WEEKLY_OUTPUT_DIR`（未设置时默认 `/app/output/`）；`result.json` 的 `artifacts[].path` 一律取实际输出目录，随环境变量一致
  - `polished.md` 改后全文（可继续编辑）
  - `changes.csv` 位置/原文/改文/类型/理由
  - `before_after.md` 原文—改文逐条对照
  - `bilingual.md` 任务要求双语时：人工生成；缺失时脚本按段落自动生成原文/改文并列兜底对照稿
  - `result.json` 17 字段结构化结果（含 edits/protected_spans/term_table/missing_information/selftest）

## 调用步骤

```bash
python3 scripts/polish.py prepare     # 切段/切句 + 识别保护 span + 多文种混排检测
# 逐句润色，写 work/polished.json + work/changes.json（任务要求双语时写 work/bilingual.json 或人工写好 bilingual.md）
python3 scripts/polish.py verify      # 保护 span + 限定双向 + 否定 + 术语 + 五要素
python3 scripts/polish.py repair      # 保护/限定/否定被改的句子级回退原文（无法逐句映射才整段回退）
python3 scripts/polish.py finalize    # 组装 polished.md + changes.csv + before_after.md(+bilingual.md 兜底) + result.json
python3 scripts/polish.py selftest    # 负路径测试（21 例篡改）+ span 检测断言（number_unit/斜杠对/版本号/存储单位/千分位逗号）
                                       # + 语域判定断言 + 存储单位·千分位数字 verify/repair 端到端断言，
                                       # 结果落盘 result.verification.selftest；
                                       # verify/repair/finalize 均 merge 保留，无论 selftest 先后运行都留在最终 result.json
```

## 限制与失败处理

- 数字、单位、引用编号、公式、图表指向逐字不变，动了即 fail 并可由 repair 回退。
- 引用括号（如 `[13]`）内的数字不重复注册为数字 span，同一内容不会产生重复告警。
- 限定强度守恒（加强/削弱都查），否定范围保持。
- `status=locked` 术语缺失会判 fail；术语表冲突以第一条为准并写入 uncertainty。
- 包内默认术语（`resources/glossary.json`）仅在原文/改文中实际命中时进入 `term_table`（并标 `default=true`），0 命中不混入结果。
- 原稿缺失：写 degradation 且 `status=failed`；`task.md`/`README` 不会被当作原稿。
- 目标文体未明确：默认中性学术语域并写入 uncertainty；中英日混排：日文原样保留并写 degradation。
- `case.json` 无 case_id：回退输入目录名（`input:<目录名>`）。
- 纯内容问答不触发改写。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 变更历史

见 `CHANGELOG.md`。
