# examples — synthetic 合成示例

本目录所有文件均为 **synthetic（合成）示例**：仅为说明技能接口与输出字段结构
而构造，不是任何正式案例的答案或结果，不代表任何真实任务输出。

- `example_result.json`：`result.json` 的最小字段结构示例（根对象含
  `"synthetic": true` 标注）。
- 本目录不引入任何第三方库依赖；示例脚本（如有）只使用 Python 标准库，
  可独立运行。平台会扫描本目录：第三方 import、未标注 synthetic 的文件
  或不可独立运行的脚本都会被 `methods.py selftest`/`finalize` 的
  examples 审计守卫标记。
