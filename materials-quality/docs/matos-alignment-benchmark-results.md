# StudyUI 对齐 MatOS 后的多 Agent 对比结果

> **状态：第二次续跑也被宿主内存回收器停止（2026-12-03）。**
> 全量测试已通过；MatTools 取得 68/84 个 run 的部分结果；
> ResearchClawBench 只有 1 个 Claude Code run 完成，但模型路由报
> `unrecognized_model`，没有报告和有效评分。下文明确区分“已完成”“部分完成”
> “未完成”，不把部分数据当作最终排名。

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

## 3. ResearchClawBench 12 题（无有效评分）

- 第一次 `main-12` 运行：Codex 在 `Chemistry_000` 上用 12.2s 失败，原因是多个
  Codex 进程共用 `CODEX_HOME/tmp`，Windows ACL 无法清理 stale arg0 目录。
  已改为每个 run 独立 `codex-home`，只复制静态配置，不复制 `tmp`/`auth`。
- 第二次 `main-chem2` 运行：
  - Claude Code 的 `Chemistry_000` 在 1708s 后完成，但 `_agent_result.json` 的
    `status=error`，错误为
    `[claude-code:unrecognized_model] {"model":"deepseek-v4.1-flash","query_source":"sdk"}`；
    没有生成 `report/report.md`，`score=None`。
  - Native DSH、StudyUI-DSH、Codex 的 `Chemistry_000` 在批次被内存回收器停止时
    仍是 `running`，没有 `result.json`/报告。
- 因此本轮 **没有可报告的 ResearchClawBench 分数**；不能与 MatOS 官方的
  19.20（V4-Flash）/19.46（GPT-5.4）做同题对比。
- judge 通路已验证：用 `Material_002` 的 dummy 报告调用官方 `score_workspace`
  得到 3 个 rubric item、`total_score=0.0`、无 API 错误；judge 为
  `https://api.deepseek.com/v1` + `deepseek-flash`。
- Claude Code 的 `unrecognized_model` 需要单独处理：可能是 OpenCode Anthropic
  兼容路由的模型 id/白名单问题，或 Claude Code 缓存了旧的模型列表；下一轮应先用
  一个短 prompt 探测可接受的模型 id，再跑 12 题。

## 4. MatTools 21 题（部分完成，68/84 个 run）

- 第一轮：8 并行，被内存回收器停止时写出 54 个 `result.json`。
- 续跑：`--resume --parallel 4`，跳过已有 `status=ok` 的 run，补缺失和
  infrastructure 失败；补到 68 个 `result.json` 后再次被内存回收器停止。
- 每个 harness 完成 17 个题（共 17/21 题），但各 harness 的 valid/infrastructure
  数不同；不是同一任务集上的完全配对比较。

| harness | run 文件 | valid | infrastructure | 通过题数/valid | 子任务正确率 | 函数可运行率 |
|---|---:|---:|---:|---:|---:|---:|
| StudyUI-DSH | 17 | 16 | 1 | 8/16 = 0.500 | 21/32 = 0.656 | 0.812 |
| Native DSH | 17 | 15 | 2 | 6/15 = 0.400 | 11/25 = 0.440 | 0.867 |
| Claude Code | 17 | 15 | 2 | 9/15 = 0.600 | 17/26 = 0.654 | 0.867 |
| Codex | 17 | 16 | 1 | 9/16 = 0.562 | 17/30 = 0.567 | 1.000 |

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
| test_get_localized_states | PASS 2/2 | infra | PASS 2/2 | PASS 2/2 |
| test_interstitial | FAIL 8/11 | FAIL 0/0 | infra | infra |
| test_kumagai | infra | FAIL 0/2 | infra | FAIL 0/2 |
| test_pchip_eval | PASS 1/1 | PASS 1/1 | PASS 1/1 | PASS 1/1 |

- StudyUI-DSH 在已完成的 16 个 valid run 上通过 8 题，子任务正确率 0.656，
  与 Claude 的 0.654 基本持平；任务通过率 0.500 低于 Claude 的 0.600，
  但高于 Native DSH 的 0.400。
- StudyUI-DSH 的函数可运行率 0.812，低于 Native/Claude/Codex；主要失败是生成函数
  报错（`ValueError: function output is not a non-empty dict`、`NameError`、
  缺少 `dscribe`）和个别题不返回 `<answer>`。
- Native DSH 的 2 个 infrastructure 和 StudyUI 的 1 个、Claude 的 2 个、Codex 的
  1 个是进程/工作区被内存回收器停止，不是模型能力失败。
- 这些数字覆盖 17/21 题；`test_substitution`、`test_substitution_generators`、
  `test_vacancy`、`test_voronoi_interstitial_generator` 尚未运行。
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
- 样本小：MatTools 68 个 run、ResearchClawBench 0 个有效 run；CI 很宽。
- 不同 harness 完成任务集不同；0.500 vs 0.600 不能当作最终排序。
- LLM judge 有方差；本轮 RCB judge 通路已验证，但没有产出有效报告。
- skill 文本注入不等于 agent 真正调用 skill；不同 harness 的工具集不同。
- MatOS 官方 MatTools 48/49、134/138 和 ResearchClawBench 19.20/19.46 来自不同
  任务集/judge/模型组合，不能直接对齐。

## 7. 产物

- `materials-quality/artifacts/harness-bench/mattools-skills-21-8/runs/**/result.json`
  （68 个部分结果；`summary.json` 未生成）
- `external-bench/rcb-runs/main-12/`（Codex 共享 CODEX_HOME 失败样本）
- `external-bench/rcb-runs/main-chem/`（4 个 failed workspace）
- `external-bench/rcb-runs/main-chem2/`（Claude unrecognized_model；其余 running）
- `materials-quality/src/materials_quality/assets/reference_catalog.json`
- `materials-quality/docs/asset-catalog.md`
- `materials-quality/docs/matos-alignment-benchmark-results.md`（本文件）

## 8. 续跑状态

- 已按用户要求续跑两次；两次都被宿主内存回收器停止。
- MatTools 已有 `--resume` 支持：下一轮可跳过 68 个 `status=ok` 的 run，只补
  `test_substitution`、`test_substitution_generators`、`test_vacancy`、
  `test_voronoi_interstitial_generator` 及 infrastructure 失败的 run。
- ResearchClawBench 下一步应先解决 Claude Code 的 `unrecognized_model`：
  用短 prompt 探测 OpenCode Anthropic 路由接受的模型 id，再跑 Chemistry 4 题；
  建议单批并发 ≤4。
- **不会自动重启被内存回收器停止的任务**；需要用户再次确认后才能继续。
