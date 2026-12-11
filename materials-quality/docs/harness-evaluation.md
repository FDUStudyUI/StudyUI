# 执行与科学正确性评测

当前 `studyui` 评测通过内部 HTTP 调用正在运行的原生 ZCode 会话。已移除 Python Harness、DSH headless/SDK 与逐轮 ZCode CLI 的评测入口。历史结果及原实验背景见 [旧版记录](development/harness-evaluation-legacy.md)，其数字不计入当前内核成功率。

## 分开回答三个问题

1. **是否成功建流**：真实 ZCode 运行完成且产出可加载、可执行的工作流。超时、工具失败、未决审批均保留在相应分母和失败类别中。
2. **结果能否复现**：冻结输入数据、工作流参数、源码/依赖与哈希，冷启动再次执行，对照原结果与独立解析真值。
3. **所选方法是否正确**：用冻结的方法规范和反例验证单位、基线、拟合区间、候选规则、统计试验单位等；数值可以重复不等于方法适用。

## 运行模式

`materials_quality.evaluation.benchmark_suite` 提供：

| 模式 | 运行对象 | 计入智能体成功率 |
|---|---|---|
| `reference` | 冻结参考工作流 | 否 |
| `protocol` | 确定性材料协议编译与方法检查 | 否 |
| `agent_live` | 正在运行的 ZCode 内核与真实模型 | 是 |

旧 `agent_scripted` 模式改为 `protocol`，报告中的 `agent_measured` 明确区分是否测量真实智能体。

```bash
cd materials-quality
PYTHONPATH=src python -m materials_quality.evaluation.benchmark_suite --help
PYTHONPATH=src python scripts/evaluate_material_instruments.py --help
PYTHONPATH=src python scripts/evaluate_agent_stability.py --help
```

真实内核运行前应启动 StudyUI，并向评测进程配置服务间 `STUDYUI_KERNEL_URL`、`STUDYUI_KERNEL_TOKEN` 及与服务相同的 `STUDYUI_WORKFLOWS_DIR`。token 通过环境注入，不能写入日志或提交仓库。模型和权限采用当前内核配置，报告需同时记录该配置；脚本不会偷偷换用旧模型循环。

`evaluate_harnesses.py` 保留固定合成材料任务、确定性评分及外部 Claude Code / Codex / MatOS 对照。StudyUI 通过同一个 `/studyui/kernel/evaluate` 运行。外部对照各自的凭据与模型路由单独配置，不能把未运行的工具记录为通过。

真实仪器示例和数据来源见 [材料任务](material-tasks.md)。合成光谱及统计独立参照见 [数值评测](evaluation-reliability.md)。具体通过数量以对应提交的测试日志、环境和运行清单为准。
