# academic-language-polish

对学术文本做**逐句最小编辑**润色，交付改稿与逐处修改记录，守住原意、限定强度、否定范围、数据、单位、引用、公式与图表指向不变。当前版本 **1.5.0**。

## 解决什么问题

基础 Agent 润色的失败模式，本 Skill 用脚本固定：

1. 整段重写导致限定词消失/加强 → 限定强度 L1–L5 五级阶梯检查（`可能`↔`会`、`应`↔`可能`、`may`↔`will`、`proves`↔`suggests` **双向**，中英文都查，层级漂移即报错；中文单字限定词带同形字护栏，「应用/会议」等合成词不误当语气词）+ 整句相似度 <0.30 判 `rewrite_not_edit`、grammar 类改动 <0.75 判 `type_mismatch`。
2. 顺手改数字/单位/引用/图表/公式 → 保护 span 逐字校验（单位大小写不折叠，mM≠mm），被改即 fail 并由 `repair` 回退原文；改文凭空新增数字判 `number_fabricated`。作者-年份引用（含无逗号 `Devlin et al. 2019`）整体保护；年代 token（`2010s/1980s/20s`）注册为 `number`+`decade`，`20 ms` 等真单位不受影响。
3. 关联被说成因果、结论被偷偷加强或软化 → 因果升降格双向检查（`associated→causes`、`causes→associated` 都报错）。
4. 否定被删或辖域被改写 → 否定范围保持 + 辖域精确对（`not all`≠`none`、`did not show significant difference`≠`showed no difference`、`cannot be excluded`≠`is excluded`、中文 `不全是`≠`都没有`、`并非所有`≠`没有一个`）。
5. 过度同义替换偏移含义 → 同义替换黑名单（`validate`≠`verify`、`estimate`≠`calculate`、`significant`≠`important`，双向）。
6. 术语跨章节漂移 → 术语表 + `status=locked` 全篇回扫 + 缩写首次出现检查。
7. 无修改记录或缺理由 → `changes.csv` 五要素强制，且原文/改文必须可回溯到对应文本。
8. repair 回退的编辑 → 显式写 `rejected_changes`（含 reject_reasons），不静默丢弃；未改句在 changes.csv 留 no-change 行证明逐句全覆盖。
9. 纯问答误触发改写 → SKILL.md 写清触发边界与不适用场景。

## 方法

保护 span 检测 + 限定强度守恒（L1–L5 双向）+ 因果升降格 + 否定范围/辖域 + 同义替换黑名单 + 新增数字溯源 + 相似度阈值 + 术语表回扫 + 修改记录五要素 + 确定性回退（repair + rejected_changes）+ 未改句 no-change 覆盖度 + 负路径测试。子命令 `prepare / verify / repair / selftest / finalize`，入口 `scripts/polish.py`，核验引擎 `scripts/_checks.py`。

## 依赖

纯 Python 标准库（3.10+），无第三方依赖。

## 输入 / 输出

- 输入：`/input/`（原稿 `.md/.txt/.tex` 或 `case.json` 内嵌正文、术语表、风格约束、`case.json`、`task.md`）
- 输出：`WEEKLY_OUTPUT_DIR`（未设置时默认 `/app/output/`）；`result.json` 的 `artifacts[].path` 一律取实际输出目录，随环境变量一致
  - `polished.md` 改后全文（可继续编辑）
  - `changes.csv` 位置/原文/改文/类型/理由（真实修改在前，未改句 no-change 覆盖度行附后）
  - `before_after.md` 原文—改文逐条对照（含未改句附录）
  - `bilingual.md` 任务要求双语时：人工生成；缺失时脚本按段落自动生成原文/改文并列兜底对照稿
  - `result.json` 17 字段结构化结果（含 edits/protected_spans/term_table/missing_information/selftest/rejected_changes）

## 调用步骤

```bash
python3 scripts/polish.py prepare     # 切段/切句 + 识别保护 span + 多文种混排检测
# 逐句润色，写 work/polished.json + work/changes.json（任务要求双语时写 work/bilingual.json 或人工写好 bilingual.md）
python3 scripts/polish.py verify      # 保护 span + 限定阶梯 + 因果 + 否定 + 同义替换 + 数字溯源 + 相似度阈值 + 术语 + 五要素
python3 scripts/polish.py repair      # 违规句级回退原文（无法逐句映射才整段回退）；被回退编辑写 rejected_changes
python3 scripts/polish.py finalize    # 组装 polished.md + changes.csv(+no-change 行) + before_after.md(+bilingual.md 兜底) + result.json
python3 scripts/polish.py selftest    # 负路径测试（35 例篡改必须被拒）+ 对照用例（6 例不误报）+ span 检测断言
                                       # + 语域判定断言 + verify/repair 端到端断言（含 rejected_changes）+ 相似度阈值断言
                                       # + no-change 行断言，结果落盘 result.verification.selftest；
                                       # verify/repair/finalize 均 merge 保留，无论 selftest 先后运行都留在最终 result.json
```

## 限制与失败处理

- 数字、单位（大小写敏感，mM≠mm）、引用编号、公式、图表指向逐字不变，动了即 fail 并可由 repair 回退。
- 限定强度 L1–L5 阶梯双向守恒（加强/削弱都查）；因果升降格双向检查；否定范围与辖域精确对保持。
- 同义替换黑名单（validate≠verify 等）双向检查；改文新增数字必须能溯源到原文同段。
- 整句相似度 <0.30 判 rewrite_not_edit、grammar 类改动 <0.75 判 type_mismatch（difflib，短片段跳过防误报）。
- repair 回退的编辑显式记录在 `verification.rejected_changes` 与 `work/rejected_changes.json`；未改句在 changes.csv 留 no-change 行。
- `status=locked` 术语缺失会判 fail；术语表冲突以第一条为准并写入 uncertainty。
- 包内默认术语（`resources/glossary.json`）仅在原文/改文中实际命中时进入 `term_table`（并标 `default=true`），0 命中不混入结果。
- 原稿缺失：写 degradation 且 `status=failed`；`task.md`/`README` 不会被当作原稿。
- 目标文体未明确：默认中性学术语域并写入 uncertainty；中英日混排：日文原样保留并写 degradation。
- `case.json` 无 case_id：回退输入目录名（`input:<目录名>`）。
- 纯内容问答不触发改写。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 真实材料 A/B 对照

见 `docs/usage-gain.md`：无护栏通用改写 vs 本包在同一核验器下的违规数对照（13 → 0），基线材料在 `docs/usage-gain/baseline/`。

## 变更历史

见 `CHANGELOG.md`。
