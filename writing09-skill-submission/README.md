# 写作09｜方法与实验章节写作

当前 Skill 为 **v2.4.0**。平台用三个固定案例评估实际效果、使用增益、创新增益、可靠体验和生态贡献。提交目录为 [submission/](submission/)，入口是 [SKILL.md](submission/SKILL.md)。运行时读取案例材料与原始契约，交付可编辑章节、参数表、证据定位及待作者确认事项。 [官方题面](https://play.bohrium.com/challenge/product-arena-05-64faa4a2/guide)

## 前版不足、修改与验证

用相同自建配置和草稿对照运行 v2.3.0 与 v2.4.0，依次执行 `extract`、`build`、修改草稿、`finalize`。训练和测试的 batch size 都是 32，首次校验后把训练正文的值改为 987。

| 核对项 | v2.3.0 | v2.4.0 |
|---|---|---|
| 同名同值、不同作用域 | 参数表仅保留 train | 分别保留 train 和 test，均带事实 ID 和来源行 |
| 校验后再修改草稿 | 沿用旧报告，漏报 987 | 终稿重新校验，将 987 标为无来源 |
| 自建契约的七个字段 | 六个字段为空 | 七个字段均回填，保留数值型 `case_id` |
| 配置核对与训练参数 | 没有独立 JSON 文件 | 生成 `config-check.json` 和 `hyperparameters.json` |
| 删除草稿后再次打包 | 可能保留旧正文、预览或报告 | 清除旧产物并重新生成空草稿的报告 |

可通过 `python3 submission/scripts/methods.py selftest` 运行内置检查。端到端对照使用 `WEEKLY_INPUT_DIR`、`WEEKLY_WORK_DIR`、`WEEKLY_OUTPUT_DIR` 指定相互独立的输入、工作和输出目录。

## 本版边界

配置核对能定位正文数值与材料来源。表格原样保留、步骤顺序、实验可比性和限制陈述仍需执行 Agent 对照原材料逐条审阅。复杂配置与扫描型 PDF 的抽取受现有解析能力限制。正式案例表现尚待平台验证。

## 参考

GitHub 查到同一题号的公开 Skill。本版参考其配置核对和来源定位思路，沿用仓库原有事实抽取与写稿校验实现。其示例契约用于启发自建回归，正式运行仍以输入案例的 `output_contract` 为准。 [同题公开实现](https://github.com/CFZWzsc/bohr-p4-product-arena-05-64faa4a2/tree/36f4e95ee5e220ad9c55fcd4e649395eb8a0f125)
