# 开发期缺陷回归与消融记录

日期：2026-11-30（UTC）  
范围：本文件记录 **Skill 包外的自建开发夹具**，用于定位实现缺陷和验证消融；不是平台固定案例，不是官方得分，也不包含预制答案。正式三案例由平台用官方 DeepSeek Harness 运行。

## 1. 对照设置

- **V0**：`bohrium/skill-optimization/writing13/V0/`，优化前快照。
- **candidate v1.6.0**：本包，版本 `1.6.0`；脚本 SHA-256 由提交时计算。
- 运行环境：TeX Live 2023/Debian，XeTeX 3.141592653-2.6-0.999995，Python 3.12。
- 同一夹具、同一输入、同一命令序列；只替换 `LATEX_SCRIPT`。

## 2. 定向缺陷集（自建）

命令：

```bash
LATEX_SCRIPT=<本包>/scripts/latex.py RUN_LABEL=... \
python3 -B <开发测试目录>/run_targeted.py
```

| 编号 | 缺陷 | V0 | candidate v1.6.0 | 证据 |
|---|---|---|---|---|
| 01 | Markdown 引用键被数学化/转义 | 失败 | 通过 | 引用键保持 `smith_2020`，表格公式 `$x_i$` 保留 |
| 02 | 子文件中的 bibliography 不触发 BibTeX | 失败 | 通过 | 全源码树检测 `.bib`，最终 `unresolved_citations=[]` |
| 03 | 失败重建遗留旧 PDF | 失败 | 通过 | `build=error`、`compiled_pdf=null`，输出目录无旧 PDF |
| 04 | 台账假 evidence 放行 | 失败 | 通过 | `done` 但 evidence 不存在 → `task_evidence_missing` |
| 05 | 嵌入稿件 EOF 表格未闭合 | 失败 | 通过 | 生成 `\end{tabularx}`，编译通过 |
| 06 | 重复要求重复播种 | 失败 | 通过 | 相同要求只保留 1 项 |
| 07 | `pending_human` 被静默判 ok | 失败 | 通过 | 明确未完成 → `partial` |

**V0 0/7，candidate v1.6.0 7/7。** 这组对照只证明上述实现缺陷被修复，不外推到平台三案例。

## 3. 既有回归

命令（开发测试目录，材料不进包）：

```bash
LATEX_SCRIPT=<本包>/scripts/latex.py \
python3 -B <开发测试目录>/run_regression.py
```

candidate v1.6.0 **15/15 通过**，覆盖：环境/引擎级联、两个独立根因、自定义宏与缺宏包区分、多文件模板、BibTeX 收敛、字体错配、旧 PDF、fact guard、自定义契约、全工程 lint、编译后源码变化、scaffold 保真、级联假设驳回、非标准案例文件名、模板/二进制/bib 改动记录。

## 4. 端到端样本

命令：

```bash
LATEX_SCRIPT=<本包>/scripts/latex.py RUN_LABEL=... \
python3 -B <开发测试目录>/run_samples.py
```

三个自建/保留样本均为 `build=ok`、`status=ok`：

1. Markdown 表格位于 EOF：生成 `main.tex`，真实 PDF 1 页，数值与列结构保留。
2. 已存在且有效的 `.tex`：不覆盖源码，真实编译，`changes=[]`。
3. 子目录主文件 + 子文件 + `.sty` + `.bib`：保留目录结构，BibTeX 收敛，PDF 1 页。

本包 `finalize` 还会在输出目录留下 `build.json`、`logs/build.log`、`logs/main.log`、`verification.json`、`requirements.json`，因此审阅者不需要访问 `/app/work`。

## 5. 新增闭环（v1.6.0）

- **单命令 `run`**：`prep→scaffold→lint→build→repair→check→finalize`，正常路径一次调用完成；预算紧张时减少反复手工调用。
- **安全 `repair`**：仅当日志把未定义命令/环境明确映射到缺宏包，或 Unicode/字体要求与当前引擎错配且 `xelatex` 可用时修改导言区；不改公式、表格、正文事实或引用键。自建缺 `siunitx` 夹具从 `build=error` 变为 `build=ok`，改动仅一行 `\usepackage{siunitx}`。
- **`doctor`**：探测 `xelatex/pdflatex/bibtex/biber/pdftotext/pdfinfo` 与 TeX 版本，写出 `work/doctor.json`；缺失工具如实返回 `null`，不伪造能力。

## 6. 限制（必须保留）

- 上述数字是**开发期自建夹具**结果，不是平台固定案例得分；不能用它推断正式排名。
- 未在真实 biber/biblatex、复杂中文 ctex/xeCJK 字体组合、期刊双栏模板上做完整矩阵。
- `SOURCE_DATE_EPOCH` 只去除时间戳来源；跨干净目录重建的 PDF **不保证字节一致**，本包只声明记录命令、源码/PDF 哈希和页数，不宣称已证明字节可复现。
- 自动 `repair` 不处理数学定界符、环境错配、重复 label、缺文件等需要语义判断的错误；这些必须由 Agent 按 `verify` 闭环修复。
- 台账 evidence 只验证路径真实存在，不能自动证明每项科学修改语义正确；作者仍需逐项核对公式、表格数值、引用和模板要求。

## 7. v1.7.0 构建回归

使用仓库快照 `1e7b326` 和 v1.7.0 对照运行相同的七组自建输入。两版均通过公开 `run` 入口，分别使用干净的输入、工作和输出目录。工具为本机 TeX Live 的 XeLaTeX、pdfLaTeX 与 BibTeX。

| 自建输入 | v1.6.0 | v1.7.0 |
|---|---|---|
| 无交叉引用的一段正文 | 3 轮 XeLaTeX，ok | 1 轮 XeLaTeX，ok |
| 含未加载的草稿，草稿有 `\bibliography{unused}` | 误启 BibTeX，failed | 1 轮 XeLaTeX，ok |
| 正文引用同一文件内的章节标签 | 3 轮 XeLaTeX，ok | 2 轮 XeLaTeX，ok |
| 被 `\input` 加载的子文件含引用及 BibTeX 声明 | 4 轮 XeLaTeX + 1 轮 BibTeX，ok | 3 轮 XeLaTeX + 1 轮 BibTeX，ok |
| `case.json` 指定 pdfLaTeX，正文单独提供 | 误用 XeLaTeX | 1 轮 pdfLaTeX，ok，保留数值型 case_id |
| 空文档搭配输入目录中的同名旧 PDF | 误报 ok，交付旧 PDF | failed，无输出 PDF |
| 正文引用不存在的键 | partial | partial，保留未解析项 |

本机未安装真实 Biber。正式三案例和新平台分数仍待平台验证。后端选择与按需重跑的设计参考 [CTAN latexmk 手册](https://tug.ctan.org/support/latexmk/latexmk.pdf)。
