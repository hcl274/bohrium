# 自评与证据索引

本表按题面公开的五维评分组织，只列**包内可复查的证据**。自建用例不是平台固定案例，不能替代官方评分；官方三案例与重复次数由平台执行。

| 维度 | 分值 | 包内证据 | 边界 |
|---|---:|---|---|
| 实际效果 | 40 | `scripts/latex.py run` 串起 prep→scaffold→lint→build→repair→check→finalize；真实 PDF、源码树、`build.json`、`verification.json`、`changes.diff`；`result.json` 回填契约字段并做路径复核 | 官方案例内容未公开；自建回归只证明实现路径，不证明官方三案例得分 |
| 使用增益 | 25 | V0 基线在本包 `BENCHMARK.md` 的 7 个缺陷上 0/7，本包 7/7；`run` 一条命令完成编译、修复和收据；`doctor` 先探测工具 | 对照是自建缺陷集，不是官方白板；未声称真实耗时倍率 |
| 创新增益 | 15 | 日志根因分类 + 宏包/引擎映射、级联假设由 `verify` 前后错误变化驳回、`repair` 只做两类安全修复、源码树 SHA-256 与 PDF 新鲜度、`fixed_source` 证据映射 | 级联归并是启发式；复杂跨文件级联仍可能拆成多个根因 |
| 可靠体验 | 10 | `run`、`repair`、`doctor`、`selftest`；无引擎 `unverified`、失败不保留旧 PDF、重复 `run` 清理旧 evidence、异常写 `status=failed`；`SKILL_DIR`/官方安装路径说明 | 不同 TeX 发行版/字体仍可能有环境差异；无编译器时只能静态检查 |
| 生态贡献 | 10 | `SKILL.md`、`README.md`、`CHECKLIST.md`、`RUBRIC.md`、`BENCHMARK.md`、`CHANGELOG.md`、`LICENSE`、可编译 `examples/example_project/`、最小示意 `example_result.json` | 示例与示意输出明确标注为示例，不是正式答案 |

## 关键验证（本地真实执行，非平台分数）

- 定向缺陷：**7/7**；既有回归：**15/15**；三组冒烟样本：**3/3**（`status=ok`、`build=ok`）。
- `selftest`：5 个负例命中，clean negative 不误报，`pass=true`。
- 缺宏包自动修复：`siunitx` 缺失 → `repair` 仅插入一行 `\usepackage{siunitx}` → `build=ok`。
- 子目录模板类、无根章节片段、Markdown 图片、中文稿件、重复 `run` 均有本地用例。
- 包审计：17 个 UTF-8 文件、约 211KB、单文件最大约 136KB、无 symlink、无 `__pycache__`。

## 不声称的内容

- 不声称官方三案例已达到某分数；不把自建 `BENCHMARK.md` 当成平台白板。
- 不声称 `SOURCE_DATE_EPOCH` 已证明字节级可复现；只记录来源、命令、环境与哈希。
- 不声称复杂公式/表格/双语改写可全自动；Agent 仍需按题面做语义修改，脚本负责编译、校验与证据。
