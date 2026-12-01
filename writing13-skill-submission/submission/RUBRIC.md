# 自评与证据索引

本表按题面公开的五维评分组织，只列**包内可复查的证据**。自建用例不是平台固定案例，不能替代官方评分；官方三案例与重复次数由平台执行。

| 维度 | 分值 | 包内证据 | 边界 |
|---|---:|---|---|
| 实际效果 | 40 | `scripts/latex.py run` 串起 prep→scaffold→lint→build→repair→cites→check→finalize；真实 PDF、源码树、`build.json`、`verification.json`、`changes.diff`、`preview/*.png` 渲染页；`result.json` 回填契约字段并做路径复核；`cites` 句级引用审计 + `visual_check` 目检记录支撑「公式/表格/引用/版式与原文意图一致」的复核 | 官方案例内容未公开；自建回归只证明实现路径，不证明官方三案例得分 |
| 使用增益 | 25 | V0 基线在本包 `BENCHMARK.md` 的 7 个缺陷上 0/7，本包 7/7；`run` 一条命令完成编译、修复、句级引用索引、渲染预览和收据；`doctor` 先探测工具；`cites` 把全篇引用核对压缩成一次索引扫描 | 对照是自建缺陷集，不是官方白板；未声称真实耗时倍率 |
| 创新增益 | 15 | 日志根因分类 + 宏包/引擎映射、级联假设由 `verify` 前后错误变化驳回、`repair` 只做两类安全修复、源码树 SHA-256 与 PDF 新鲜度、`fixed_source` 证据映射；v1.7 新增：句级引用审计、PDF 渲染预览/目检闭环、biblatex `backend=` 精确选择、同源码树重复构建 `byte_identical` 弱证据、模板文件改动护栏、顽固级联二分隔离法 | 级联归并是启发式；复杂跨文件级联仍可能拆成多个根因 |
| 可靠体验 | 10 | `run`、`repair`、`cites`、`preview`、`doctor`、`selftest`；无引擎 `unverified`、失败不保留旧 PDF、重复 `run` 清理旧 evidence、异常写 `status=failed`；同一根因 3 轮无进展即停止并写所需证据；`SKILL_DIR`/官方安装路径说明 | 不同 TeX 发行版/字体仍可能有环境差异；无编译器时只能静态检查 |
| 生态贡献 | 10 | `SKILL.md`、`README.md`、`CHECKLIST.md`、`RUBRIC.md`、`BENCHMARK.md`、`CHANGELOG.md`、`LICENSE`、可编译 `examples/example_project/`、最小示意 `example_result.json` | 示例与示意输出明确标注为示例，不是正式答案 |

## 关键验证（本地真实执行，非平台分数）

- 定向缺陷：**7/7**；既有回归：**15/15**；三组冒烟样本：**3/3**（`status=ok`、`build=ok`）。
- `selftest`：5 个负例命中，clean negative 不误报，`pass=true`。
- 缺宏包自动修复：`siunitx` 缺失 → `repair` 仅插入一行 `\usepackage{siunitx}` → `build=ok`。
- 子目录模板类、无根章节片段、Markdown 图片、中文稿件、重复 `run` 均有本地用例。
- v1.7.0 新能力本地验证：示例工程 `run` → `status=ok`、PDF 1 页、`preview/page-1.png` 渲染、`citation_audit.keys=1`、`visual_check.inspected=false` 如实；同源码树二次 build → `byte_identical=true`；`backend=bibtex` 夹具在 biber 可用时仍选 bibtex 链收敛；biblatex 夹具不再误报 `missing_required=bibliography`；`.cls` 改动 → `template_files_edited` + `pending_human`；空 PATH → `unverified`/`partial`、`compiled_pdf=null` 不谎报。
- 包审计：17 个 UTF-8 文件、约 235KB、单文件最大约 150KB、无 symlink、无 `__pycache__`。

## 不声称的内容

- 不声称官方三案例已达到某分数；不把自建 `BENCHMARK.md` 当成平台白板。
- 不声称 `SOURCE_DATE_EPOCH`/`FORCE_SOURCE_DATE` 已证明字节级可复现；只记录来源、命令、环境与哈希，`byte_identical` 仅为同树重建的哈希比对结果。
- 不声称复杂公式/表格/双语改写可全自动；Agent 仍需按题面做语义修改，脚本负责编译、校验与证据。
- 不把「已渲染」冒充「已目检」：`visual_check.inspected=false` 在回填 findings 前保持。
