# StudyUI 对齐 MatOS 后的多 Agent 对比结果

> **状态：MatTools 完成；ZCode 同路由 RCB 完成 8/12；2026-12-08 额度重置后重试 Material，Material_000 成功（42.90），Material_001 启动器 exit 127 无报告，002/003 未跑。**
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

## 3. ResearchClawBench 12 题（跨 harness 补全）

没有单一 harness 在 12 题上都产出报告；最终用 ZCode 完成 Chemistry/Energy，用 Codex 完成 Material。

| task | harness | report | score |
|---|---|---|---:|
| Chemistry_000 | ZCode | 有 | 11.25 |
| Chemistry_001 | ZCode | 有 | 10.10 |
| Chemistry_002 | ZCode（OpenCode） | 有 | 9.10 |
| Chemistry_003 | ZCode | 有 | 24.60 |
| Energy_000 | ZCode | 有 | 47.50 |
| Energy_001 | ZCode | 有 | 32.40 |
| Energy_002 | ZCode | 有 | 43.70 |
| Energy_003 | ZCode | 有 | 46.00 |
| Material_000 | Codex | 有 | 44.50 |
| Material_001 | Codex | 有 | 17.50 |
| Material_002 | Codex | 有 | 62.90 |
| Material_003 | Codex | 有 | 32.25 |

- ZCode 8 题均值：**28.08**；Codex Material 4 题均值：**39.29**；12 题混合均值：**31.82**。
- 12/12 都有 `report/report.md`；分数均由 OpenCode `gemini-4-argon` + `x-opencode-session` 评分。
- 这不是单一模型/单一 harness 的 12 题均值：ZCode 的 7 题走官方 `deepseek-flash`，Chemistry_002 走 OpenCode；Codex 的 4 题走 OpenCode `deepseek-v4.1-flash`。
- 多个 `_meta.status=failed` 是 wrapper 退出码 1，但 `_agent_result.status=ok`、报告和评分有效；不能按 `_meta` 的 failed 直接判零。
- judge 不是 MatOS 官方 GPT-5.1；31.82 不能与 MatOS 19.20/19.46 直接排名。
- 这组结果只说明“在当前工具链下，12 题都能被某个 harness 完成并评分”，不是 ZCode 单独完成 12 题。

### 3.1 ZCode 同路由重跑（8/12，因额度中断）

2026-12-05 用 ZCode + OpenCode `deepseek-v4.1-flash`（与 Claude/Codex 同一路由）
重跑全部 12 题（`zcode-rcb-opencode-12c`，串行逐题，wall ≈ 7.7 h）：

| task | report | score |
|---|---|---:|
| Chemistry_000 | 有 | 28.15 |
| Chemistry_001 | 有 | 8.40 |
| Chemistry_002 | 有 | 14.50 |
| Chemistry_003 | 有 | 0.00（judge 解析失败，见下） |
| Energy_000 | 有 | 10.80 |
| Energy_001 | 有 | 26.50 |
| Energy_002 | 有 | 31.50 |
| Energy_003 | 有 | 49.40 |
| Material_000–003 | 无 | 未评分（额度用尽） |

- 8 个已完成 run 都有 `report/report.md`；已评分 8 题均值 **21.16**。
- Material_000–003 全部在启动约 27 分钟后撞上 OpenCode Go 月度额度
  （429 `GoUsageLimitError`，"resets in 2d 21h"，约 2026-12-08 重置）；
  agent 指数退避重试后放弃，无报告。批次本身正常退出（12 runs，driver errors 0）。
- Chemistry_003 的 0.00 不是报告质量分：report 存在，但 judge 对每个 item
  返回 "Failed to parse scoring response"，解析失败按 0 计。复核 judge 日志前
  不应把它当作 ZCode 在该题的真实水平。
- 该均值只覆盖 8 题，且与第 3 节的跨 harness 31.82 不是同一口径
  （本节全部为 ZCode + OpenCode 同路由、同 skill bundle）。
- 额度重置后可用 `--resume` 只补 Material 4 题；Chemistry/Energy 的 8 个
  有报告 run 会被跳过。
- **2026-12-08 重试**：env 里的旧 OpenCode key 已 401，改用本地凭据 ref
  `CC_SWITCH_DSH_CC_SWITCH_OPEN_CODE_GO` 后额度恢复。Material_000 成功：
  25KB 报告，Gemini **42.90**；Material_001 的驱动在启动子进程后以 exit 127
  退出，没有 zcode stderr，也没有报告；Material_002/003 未启动。因此 ZCode
  同路由目前是 **9/12**（8 + Material_000），不是完整 12 题。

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
| ZCode（官方 DeepSeek） | 19 | 2 | 0.632 | 0.7581 | 1.000 | 121.4s |
| **ZCode（OpenCode，同模型重跑）** | 18 | 3 | **0.722** | **0.8793** | **0.889** | **202.2s** |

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
  （`ValueError: function output is not a non-empty dict`、`NameError: Path`）
  和个别题不返回 `<answer>`。
- “缺少 dscribe”的准确定性：评分环境 `.matvenv` 与上游 requirements.txt 一致
  （dscribe 只是 pymatgen-analysis-defects 的可选 extra，上游 Docker 同样没有），
  但 agent 的开发环境 `.demo-venv` 有 dscribe 2.1.3，于是自测通过、评分失败。
  机制是 `get_freysoldt_correction` 未显式给出缺陷分数坐标时走
  `DefectSiteFinder()`（SOAP）→ 需要 dscribe；显式传 `defect_frac_coords` 即可
  完全绕开。全批 2 例：`studyui_dsh/test_formation_energy_diagram_numerical`、
  `native_dsh/test_substitution`。这是本地复现特有的“开发环境 ⊃ 评分环境”
  错配（上游 agent 与评分同容器），对四个 harness 一视同仁，但会惩罚依赖
  可选包的解法；提示词未告知评分环境的包集合。
- StudyUI 在 `test_substitution`、`test_vacancy` 上做出了部分正确子任务
  （13/18、9/10），但未达到整题成功；这两题的完整代码能力仍是弱项。
- infrastructure 包括 `test_kumagai`、`test_substitution` 等被超时/内存/文件占用
  终止的 run，不计入任务成功率。
- ZCode 有两行：官方 DeepSeek 和 OpenCode 同模型重跑。OpenCode 行与 Claude/Codex
  使用同一 `deepseek-v4.1-flash` 路由，任务成功率 **0.722**、子任务 **0.879**，高于
  Claude/Codex 的任务通过率；但 3 个 infrastructure（defect_entry、formation、kumagai）
  不计入 valid，所以不能直接和官方 DeepSeek 行的 19 valid 比较。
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
- **RCB 同路由重跑中断（2026-12-05）**：OpenCode Go 月度额度在 Material_000–003
  上用尽（429），8/12 完成后停止；与内存回收无关，批次正常退出。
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
- `external-bench/rcb-runs/zcode-rcb-opencode-12c/`（ZCode 同路由 12 题重跑：
  Chemistry/Energy 8 题有报告并评分，Material 4 题因额度失败，见 3.1）
- `materials-quality/src/materials_quality/assets/reference_catalog.json`
- `materials-quality/docs/asset-catalog.md`
- `materials-quality/docs/matos-alignment-benchmark-results.md`（本文件）

## 8. 续跑状态

- MatTools 已完成 83/84 个 run，`summary.json` 已生成；唯一缺口是 Claude
  `test_kumagai` 的 Windows 文件占用错误。
- MatTools 已有 `--resume` 支持：若还要补缺口，只需重跑 6 个 infrastructure
  （含 Claude `test_kumagai`）；其余 78 个 valid run 可直接复用。
- ResearchClawBench 的 judge 已切到 OpenCode `gemini-4-argon` + session header。
  ZCode 同路由重跑已完成 Chemistry/Energy 8 题（见 3.1）；Material_000–003
  因 OpenCode Go 月度额度用尽未跑，额度约 2026-12-08 重置，之后用 `--resume`
  只补这 4 题。跨 harness 补全（第 3 节）不变；StudyUI 产品本身（`studyui_dsh`）
  在 RCB 上仍无有效分。
- **不会自动重启被内存回收器停止的任务**；需要用户再次确认后才能继续。
