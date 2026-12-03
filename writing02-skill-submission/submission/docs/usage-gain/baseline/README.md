# baseline 材料说明（docs/usage-gain.md 的复现材料）

本目录保存「无护栏通用改写」基线侧的全部材料，供用同一核验器复跑对照：

- `input/`：真实输入（skill-tests3/writing02/input 的 draft.md / case.json / task.md 副本）。
- `work/polished.json`：基线改写稿（7 段，逐段 `polished` 全文）。
- `work/changes.json`：基线侧 9 条修改记录（位置/原文/改文/类型/理由）。
- `output/verification.json`：基线侧 `python3 scripts/polish.py verify` 的实际输出
  （13 处 issue、5 项检查失败；由本包 v1.4.0 核验器生成）。

**基线稿来源**：本开发环境无外部 LLM 通道（Bohrium OpenAPI 仅数据平台接口，无
chat/completions），基线稿按无护栏通用润色的典型输出模式离线构造，逐处复现情报报告
记载的无护栏改写失败类。不代表任何具体模型的实时采样，详见 `docs/usage-gain.md` §1。

复跑（包根目录）：

```bash
export WEEKLY_INPUT_DIR=$PWD/docs/usage-gain/baseline/input
export WEEKLY_WORK_DIR=$(mktemp -d) WEEKLY_OUTPUT_DIR=$(mktemp -d)
python3 scripts/polish.py prepare
cp docs/usage-gain/baseline/work/polished.json docs/usage-gain/baseline/work/changes.json "$WEEKLY_WORK_DIR/"
python3 scripts/polish.py verify
```
