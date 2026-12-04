# StudyUI 对齐 MatOS 后的多 Agent 对比结果

> **状态：MatTools 完成 83/84；ResearchClawBench Chemistry_000 有 3/4 个可评分结果（2026-12-04）。**
> 全量测试已通过；MatTools 的 84 个 result 中有 78 个 valid、6 个 infrastructure。
> ResearchClawBench 的 Chemistry_000：Codex 21.65、Claude 11.95、Native 8.45；
> StudyUI-DSH 跑满 6h 未生成 `report/report.md`，没有分数。judge 为 OpenCode
> `gpt-5.6-luna`（带 `x-opencode-session`），不是 MatOS 官方的 GPT-5.1 judge。
> 下文明确区分“已完成”“部分完成”“未完成”，不把部分数据当作最终排名。

## 1. 目的与范围

比较提升后的 StudyUI 与 Native DSH、Claude Code、Codex 在统一条件下的表现：

- 同一模型路由：OpenCode Go `deepseek-v4.1-flash`。
- 同一 skill bundle：StudyUI 的确定性 skill 选择器选出同一份 skill 文本；
  native 安装（`.claude/skills`、`.codex/skills`、`.studyui-skills`）并同时注入 prompt。
- 同一权限姿态：`danger-full-access`/等价无沙箱。
- 同一任务集：
  - ResearchClawBench：Chemistry/Energy/Material 各 4 题，共 12 题（MatOS 官方同题）。
  - MatTools：21 道扩展题（未参与主分析 test20）。
- 计划每个任务 1 次重复；实际运行受内存限制，第一轮 MatTools 8 并行，
  续跑 4 并行；ResearchClawBench 4 并行。

## 2. 提升内容

- 参考资产目录：45 条 D/T/K 元数据（18 数据、15 工具、12 知识），接入六类资产图。
- StudyUI MCP 新增只读资产工具：`list_reference_assets`、`get_reference_asset`、
  `search_reference_assets`、`reference_asset_summary`。
- StudyUI-DSH 继续使用 DSH 原生执行 + StudyUI MCP + StudyUI persona。
- 统一 skill bundle：同一 task 的四个 harness 使用完全相同的 skill 文本和 SHA-256。
- 基准驱动：MatTools 并行驱动（支持 `--resume`）、ResearchClawBench 并行驱动、
  每 run 独立 Codex home、8 GB free-RAM 下限。

## 3. ResearchClawBench 12 题（仅 Chemistry_000 部分完成）

- 第一次 `main-12` 运行：Codex 在 `Chemistry_000` 上用 12.2s 失败，原因是多个
  Codex 进程共用 `CODEX_HOME/tmp`，Windows ACL 无法清理 stale arg0 目录。
  已改为每个 run 独立 `codex-home`，只复制静态配置，不复制 `tmp`/`auth`。
- 第二次 `main-chem2` 运行：Claude 在 32 turns 时没有写完报告；Native/StudyUI/Codex
  被内存回收器停止。
- 最终低并发重跑 `Chemistry_000`（120 turns，单批 2–3 个 agent）：

| harness | 报告 | 耗时 | RCB 总分（gpt-5.6-luna） | 说明 |
|---|---|---:|---:|---|
| Codex | 有 | 9119s | **21.65** | agent_result ok；wrapper 退出码 1，但报告和评分有效 |
| Claude Code | 有 | 9478s | **11.95** | 3/3 rubric item 解析成功 |
| Native DSH | 有 | 21600s | **8.45** | 跑满 6h 超时，但报告已落盘并可评分 |
| StudyUI-DSH | 无 | 21600s | — | 跑满 6h 未生成 `report/report.md`，无分数 |

- judge 说明：官方 DeepSeek `deepseek-flash` 对图片 rubric item 反复返回
  “Failed to parse scoring response”；改用 OpenCode `gpt-5.6-luna` +
  `x-opencode-session` 后 3/3 item 都能解析。该 judge 不是 MatOS 官方 GPT-5.1，
  因此 **11.95/21.65/8.45 不能与 MatOS 官方的 19.20/19.46 直接排名**。
- StudyUI-DSH 的 6h 超时不是脚本崩溃：DSH 进程和工具调用一直活着，但直到超时
  仍没有写报告；这是 RCB 任务上的完成度问题，也说明 StudyUI-DSH 在长研究任务
  上需要更强的“先落报告、再迭代”约束。
- 其余 11 个 RCB 任务尚未运行；当前只有 Chemistry_000 的 3 个有效分数。

## 4. MatTools 21 题（83/84 个 run 完成）

- 运行：第一轮 8 并行 + 续跑 2 并行；续跑使用 `--resume` 跳过已有
  `status=ok` 的 run。最终目录中有 84 个 `result.json`；78 个 valid、
  6 个 infrastructure。驱动 `summary.json` 的顶层 `runs` 为 83，因为 Claude
  `test_kumagai` 还触发了一个 Windows 文件占用 `PermissionError`（该 run 仍按
  infrastructure 记录，不计入 valid）。
- 每个 harness 都覆盖 21 题中的 20–21 题；表内“valid”是驱动 summary 的
  valid run 数，infrastructure 不计入任务成功率。
- 子任务正确率按官方 `summary.json` 口径：失败 run 也计入该题的参考子任务数。

| harness | valid | infrastructure | task success | subtask accuracy | function runnable | mean latency |
|---|---:|---:|---:|---:|---:|---:|
| StudyUI-DSH | 20 | 1 | 0.500 | 0.6712 | 0.850 | 338.9s |
| Native DSH | 19 | 2 | 0.368 | 0.2679 | 0.842 | 204.7s |
| Claude Code | 19 | 2 | 0.632 | 0.7636 | 0.895 | 184.7s |
| Codex | 20 | 1 | 0.650 | 0.7969 | 1.000 | 193.4s |

逐题结果（`PASS/FAIL` 后的数字为 `子任务正确/总数`；`infra` 表示基础设施失败）：

| task | StudyUI-DSH | Native DSH | Claude Code | Codex |
|---|---|---|---|---|
| test_HarmonicDefect | FAIL 0/0 | PASS 4/4 | PASS 4/4 | PASS 4/4 |
| test_antisite_generator | FAIL 0/1 | FAIL 0/1 | FAIL 0/0 | FAIL 0/1 |
| test_charge_interstitial_generator | PASS 3/3 | FAIL 0/3 | PASS 3/3 | PASS 3/3 |
| test_chgcar_insertion | FAIL 1/2 | FAIL 1/2 | FAIL 1/2 | FAIL 1/2 |
| test_cluster_nodes | PASS 1/1 | PASS 1/1 | PASS 1/1 | PASS 1/1 |
| test_competing_phases | FAIL 0/0 | infra | PASS 1/1 | FAIL 0/1 |
| test_defect_band_raises | FAIL 0/2 | FAIL 0/2 | FAIL 0/2 | FAIL 0/2 |
| test_defect_entry_grouping | PASS 1/1 | FAIL 0/1 | PASS 1/1 | PASS 1/1 |
| test_defect_finder | FAIL 0/4 | FAIL 0/4 | FAIL 0/4 | FAIL 0/4 |
| test_formation_energy_diagram_numerical | FAIL 0/0 | FAIL 0/0 | FAIL 0/2 | FAIL 0/2 |
| test_generate_all_native_defects | PASS 2/2 | PASS 2/2 | PASS 2/2 | PASS 2/2 |
| test_get_Rad_coef | PASS 1/1 | PASS 1/1 | FAIL 0/0 | PASS 1/1 |
| test_get_SRH_coef | PASS 1/1 | PASS 1/1 | PASS 1/1 | PASS 1/1 |
| test_get_localized_states | PASS 2/2 | PASS 2/2 | PASS 2/2 | PASS 2/2 |
| test_interstitial | FAIL 8/11 | FAIL 0/0 | FAIL 9/11 | infra |
| test_kumagai | infra | FAIL 0/2 | infra | FAIL 0/2 |
| test_pchip_eval | PASS 1/1 | PASS 1/1 | PASS 1/1 | PASS 1/1 |
| test_substitution | FAIL 13/18 | infra | infra | PASS 18/18 |
| test_substitution_generators | PASS 3/3 | FAIL 0/3 | PASS 3/3 | PASS 3/3 |
| test_vacancy | FAIL 9/10 | FAIL 2/10 | PASS 10/10 | PASS 10/10 |
| test_voronoi_interstitial_generator | PASS 3/3 | FAIL 0/0 | PASS 3/3 | PASS 3/3 |

- StudyUI-DSH 的 0.500 任务通过率高于 Native DSH（0.368），低于 Claude（0.632）
  和 Codex（0.650）；子任务正确率 0.671 也低于 Claude/Codex 的 0.764/0.797，
  但明显高于 Native 的 0.268。
- StudyUI-DSH 的函数可运行率 0.850；主要失败是生成函数报错
  （`ValueError: function output is not a non-empty dict`、`NameError`、
  缺少 `dscribe`）和个别题不返回 `<answer>`。
- StudyUI 在 `test_substitution`、`test_vacancy` 上做出了部分正确子任务
  （13/18、9/10），但未达到整题成功；这两题的完整代码能力仍是弱项。
- infrastructure 包括 `test_kumagai`、`test_substitution` 等被超时/内存/文件占用
  终止的 run，不计入任务成功率。
- 这不是 MatTools 主分析 test20 的结果，不能与之前记录的 test20 0.250 混算。

## 5. 验证

- `pytest -q`：**1828 passed**（2026-12-03，8 分 42 秒；含新增资产目录、MCP 工具、
  skills 与基准驱动测试）。
- `reference_catalog validate`：通过；资产图 208 个节点，参考目录新增
  18 D / 15 T / 12 K。
- 同一 task 的四个 harness 使用相同 skill bundle；`bundle_sha256` 记录在每个 run 的
  `result.json`/`_meta.json`。
- 参考资产目录是元数据；不下载、不执行、不把“目录里有”当成“本机可执行”。

## 6. 限制与中断原因

- **中断原因**：宿主可用内存过低，系统内存回收器停止了后台 shell；两次续跑
  （MatTools 4 并行 + RCB 4 并行，共 8 个 agent）仍被停止。这不是代码或评分错误。
- 12 并行曾触发 `MemoryError`/`DLL load failed`；已降级到 4–8 并行 + 8 GB
  free-RAM 下限，并把评分环境错误标为 infrastructure。
- 样本小：MatTools 84 个 result（78 valid）、ResearchClawBench 仅 3 个有效 run
  （Chemistry_000 的 Codex/Claude/Native）；CI 很宽。
- 不同 harness 完成任务集不同；0.500 vs 0.600 不能当作最终排序。
- LLM judge 有方差；本轮 RCB judge 通路已验证，但没有产出有效报告。
- skill 文本注入不等于 agent 真正调用 skill；不同 harness 的工具集不同。
- MatOS 官方 MatTools 48/49、134/138 和 ResearchClawBench 19.20/19.46 来自不同
  任务集/judge/模型组合，不能直接对齐。

## 7. 产物

- `materials-quality/artifacts/harness-bench/mattools-skills-21-8/runs/**/result.json`
  （84 个 result；`summary.json` 已生成，78 valid / 6 infrastructure）
- `external-bench/rcb-runs/main-12/`（Codex 共享 CODEX_HOME 失败样本）
- `external-bench/rcb-runs/main-chem/`（4 个 failed workspace）
- `external-bench/rcb-runs/main-chem2/`（Claude 32-turn 未完成；其余 running）
- `external-bench/rcb-runs/claude-probe/`（Claude 120-turn 完成，11.95，`_score.json`）
- `external-bench/rcb-runs/chem000-2b/`（Codex 21.65；StudyUI 超时无报告）
- `external-bench/rcb-runs/chem000-native2/`（Native 8.45，6h 超时但有报告）
- `materials-quality/src/materials_quality/assets/reference_catalog.json`
- `materials-quality/docs/asset-catalog.md`
- `materials-quality/docs/matos-alignment-benchmark-results.md`（本文件）

## 8. 续跑状态

- MatTools 已完成 83/84 个 run，`summary.json` 已生成；唯一缺口是 Claude
  `test_kumagai` 的 Windows 文件占用错误。
- MatTools 已有 `--resume` 支持：若还要补缺口，只需重跑 6 个 infrastructure
  （含 Claude `test_kumagai`）；其余 78 个 valid run 可直接复用。
- ResearchClawBench 的 judge 已切到 OpenCode `gpt-5.6-luna` + session header；
  Chemistry_000 已有 Codex/Claude/Native 分数。StudyUI 需要更长的超时或先写报告的
  约束后再试；其余 11 题尚未运行。当前单批并发 ≤3，避免内存回收。
- **不会自动重启被内存回收器停止的任务**；需要用户再次确认后才能继续。
