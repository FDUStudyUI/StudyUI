# StudyUI 对齐 MatOS 后的多 Agent 对比结果

> **状态：MatTools 完成；ZCode 完成 8 个 RCB 分，Codex 补完 Material_000/002；Material_001/003 在跑（2026-12-05）。**
> 全量测试已通过；MatTools 的 84 个 result 中有 78 个 valid、6 个 infrastructure。
> RCB 图像 rubric 的 judge 改为 OpenCode `gemini-4-argon` + `x-opencode-session`；
> 它不是 MatOS 官方的 GPT-5.1 judge，分数只作同题参考，不能直接排名。
> Chemistry_000：Codex 29.85、Claude 18.05、Native 13.40；StudyUI 无报告。
> Material_002：Codex 62.90；Claude/StudyUI/Native 均无报告。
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

## 3. ResearchClawBench（Chemistry_000 与 Material_002 部分完成）

### 3.1 Chemistry_000

| harness | 报告 | 耗时 | RCB 分（gemini-4-argon） | 说明 |
|---|---|---:|---:|---|
| Codex | 有 | 9119s | **29.85** | agent_result ok；wrapper 退出码 1，但报告和评分有效 |
| Claude Code | 有 | 9478s | **18.05** | 3/3 rubric item 解析成功 |
| Native DSH | 有 | 21600s | **13.40** | 跑满 6h 超时，但报告已落盘并可评分 |
| StudyUI-DSH | 无 | 21600s | — | 跑满 6h 未生成 `report/report.md` |

### 3.2 Material_002

| harness | 报告 | 耗时 | RCB 分（gemini-4-argon） | 说明 |
|---|---|---:|---:|---|
| Codex | 有 | ~2.5h | **62.90** | 报告 48KB；3/3 item 解析成功 |
| Codex（Material_000） | 有 | 5669s | **44.50** | 1.57h；44KB 报告 |
| Codex（Material_001/003） | 待定 | — | — | 正在跑 |
| Claude Code | 无 | 6198s | — | 完成但未写 `report/report.md` |
| StudyUI-DSH | 无 | ~1h | — | 失败/无报告（已带 checkpoint） |
| Native DSH | 无 | ~1h | — | 失败/无报告（已带 checkpoint） |
| ZCode | 无 | — | — | Material 题无法完成报告；改用 Codex 补 |

### 3.3 judge 与可比性

- 官方 DeepSeek `deepseek-flash` 和 OpenCode `gpt-5.6-luna` 在图像 rubric item 上
  反复出现 “Failed to parse scoring response”；最终改用 OpenCode
  `gemini-4-argon` + `x-opencode-session`，3/3 item 均可解析。
- 该 judge 不是 MatOS 官方 GPT-5.1；Chemistry_000/Material_002 的分数不能与官方的
  19.20/19.46（12 题均值）直接排名。
- StudyUI-DSH 的 6h 超时不是脚本崩溃：DSH 进程和工具调用一直活着，但直到超时
  仍没有写报告；Material_002 已加入统一的“先写 report/report.md”checkpoint；但 StudyUI/Native
  仍在 1h 左右失败/无报告，说明仅靠 prompt checkpoint 不够。
- 其余 10 个 RCB 任务尚未运行。

### 3.4 ZCode（studyui_zcode）

- 已把 ZCode CLI 作为 `studyui_zcode` harness 接入：官方 `deepseek-flash` provider、
  StudyUI MCP stdio server、`.agents/skills` skill bundle、`--mode yolo`、`--json`，
  并禁用官方插件包以降低内存和固定工具面。
- `Chemistry_000`：**557.8s**，生成 40KB `report/report.md`，Gemini judge **11.25**。
  对比：Claude 18.05（9478s）、Codex 29.85（9119s）、Native 13.40（21600s）。
  ZCode 的分最低，但速度最快且 report_rate=1.0；`_meta` 的 `status=failed` 是
  wrapper 退出码 1，`_agent_result.status=ok`，报告和评分有效。
- `Material_002`：621s，`report_present=false`，`_agent_result` 返回空 `response`，没有
  可评分报告；这是 ZCode 在该题上的完成度问题。
- 其余 10 题在 `external-bench/rcb-runs/zcode-rcb-rest/` 以 2 并行运行；内存回收器
  停止批次前，完成/留下了以下可评分报告：

| task | report | score |
|---|---|---:|
| Chemistry_000 | 有 | 11.25 |
| Chemistry_001 | 有 | 10.10 |
| Chemistry_002 | 有（OpenCode 路由） | 9.10 |
| Chemistry_003 | 有 | 24.60 |
| Energy_000 | 有 | 47.50 |
| Energy_001 | 有 | 32.40 |
| Energy_002 | 有 | 43.70 |
| Energy_003 | 有 | 46.00 |
| Material_000–003 | 未完成/无报告 | — |

- 8 个有效分的简单均值约 **28.1**（不是 12 题均值，也不是官方 GPT-5.1 judge；
  不能与 MatOS 19.20/19.46 排名）。其中 Chemistry_002 走 OpenCode Go，其余 7 个
  走官方 DeepSeek，因此这个均值只作记录，不是同模型统计。
- 多个 `_meta.status=failed` 是 wrapper 退出码 1，但 `_agent_result.status=ok`、
  `report/report.md` 和 Gemini 评分都存在；Material_002 是空 response/无报告。
- 剩余 Material_000/001/002/003 未完成；批次在内存约 4.8 GB 时主动停止，
  没有自动重启。
- ZCode 的 provider 现在优先用 OpenCode Go（ZCode 会自动给 `opencode.ai/zen/go/v1`
  加 `x-opencode-session`）。`test_boltzmann` 冒烟 76.9s 通过；OpenCode 路由的
  MatTools 重跑在前 4 题（3 PASS、`test_chgcar_insertion` 无 `<answer>`）后因内存
  停止；Chemistry_002 是 OpenCode 路由下唯一完成的 RCB 结果。因此上面的 21 题
  完整数字仍来自官方 DeepSeek 路由，不能与其他 harness 的 OpenCode 数字严格同模型比较。
- ZCode 的 `-p` 会等待后台任务和排队 turn，因此它比 DSH headless one-shot 更适合
  这种长研究任务；仍需我们的 report checkpoint 和外部超时。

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
| **ZCode（StudyUI MCP + skills）** | 19 | 2 | **0.632** | **0.7581** | **1.000** | **121.4s** |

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
- ZCode 行的模型是官方 `deepseek-flash`（不是其他行的 OpenCode `deepseek-v4.1-flash`），
  所以不能把 0.632 与 Claude 0.632/Codex 0.650 当作严格同模型排名；它说明
  “StudyUI MCP + skills + ZCode harness” 在当前工具链上可以跑通并达到接近 Claude 的水平。
- ZCode 的 2 个 infrastructure 是 `test_interstitial` 和 `test_kumagai`：两者都在 900s
  内没有返回 `<answer>`；其余 19 个 valid run 的函数都可运行。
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
- 样本小：MatTools 84 个 result（78 valid）、ResearchClawBench 仅 4 个有效 run
  （Chemistry_000 的 Codex/Claude/Native + Material_002/Codex）；CI 很宽。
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
- `external-bench/rcb-runs/claude-probe/`（Claude Chemistry_000，18.05，Gemini judge）
- `external-bench/rcb-runs/chem000-2b/`（Codex Chemistry_000 29.85；StudyUI 超时无报告；Codex Material_002 报告 62.90）
- `external-bench/rcb-runs/chem000-native2/`（Native Chemistry_000 13.40，6h 超时但有报告）
- `external-bench/rcb-runs/material002-sn/`（StudyUI/Native Material_002，运行中）
- `materials-quality/src/materials_quality/assets/reference_catalog.json`
- `materials-quality/docs/asset-catalog.md`
- `materials-quality/docs/matos-alignment-benchmark-results.md`（本文件）

## 8. 续跑状态

- MatTools 已完成 83/84 个 run，`summary.json` 已生成；唯一缺口是 Claude
  `test_kumagai` 的 Windows 文件占用错误。
- MatTools 已有 `--resume` 支持：若还要补缺口，只需重跑 6 个 infrastructure
  （含 Claude `test_kumagai`）；其余 78 个 valid run 可直接复用。
- ResearchClawBench 的 judge 已切到 OpenCode `gemini-4-argon` + session header；
  Chemistry_000 已有 Codex/Claude/Native 分数，Material_002 只有 Codex 分数。
  StudyUI/Native/Claude 的 Material_002 都没有报告；StudyUI 在 RCB 上仍无有效分。
  其余 10 题尚未运行。当前单批并发 ≤3，避免内存回收。
- **不会自动重启被内存回收器停止的任务**；需要用户再次确认后才能继续。
