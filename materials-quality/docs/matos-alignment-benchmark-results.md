# StudyUI 对齐 MatOS 后的多 Agent 对比结果

> **状态：2026-12-03 运行被宿主内存压力中断。**
> 全量测试已通过；MatTools 取得了 54/84 个 run 的部分结果；
> ResearchClawBench 尚无有效评分。下文明确区分“已完成”“部分完成”“未完成”，
> 不把部分数据当作最终排名。

## 1. 目的与范围

比较提升后的 StudyUI 与 Native DSH、Claude Code、Codex 在统一条件下的表现：

- 同一模型路由：OpenCode Go `deepseek-v4.1-flash`。
- 同一 skill bundle：StudyUI 的确定性 skill 选择器选出同一份 skill 文本；
  native 安装（`.claude/skills`、`.codex/skills`、`.studyui-skills`）并同时注入 prompt。
- 同一权限姿态：`danger-full-access`/等价无沙箱。
- 同一任务集：
  - ResearchClawBench：Chemistry/Energy/Material 各 4 题，共 12 题（MatOS 官方同题）。
  - MatTools：21 道扩展题（未参与主分析 test20）。
- 计划每个任务 1 次重复；实际运行受内存限制，MatTools 用 8 并行，
  ResearchClawBench 用 4 并行，总量控制在 12 个 agent。

## 2. 提升内容

- 参考资产目录：45 条 D/T/K 元数据（18 数据、15 工具、12 知识），接入六类资产图。
- StudyUI MCP 新增只读资产工具：`list_reference_assets`、`get_reference_asset`、
  `search_reference_assets`、`reference_asset_summary`。
- StudyUI-DSH 继续使用 DSH 原生执行 + StudyUI MCP + StudyUI persona。
- 统一 skill bundle：同一 task 的四个 harness 使用完全相同的 skill 文本和 SHA-256。
- 基准驱动：MatTools 并行驱动、ResearchClawBench 并行驱动、每 run 独立 Codex home、
  内存下限保护。

## 3. ResearchClawBench 12 题（未完成，无有效评分）

- 第一次 `main-12` 运行：Codex 在 `Chemistry_000` 上用 12.2s 失败，原因是多个 Codex
  进程共用 `CODEX_HOME/tmp`，Windows ACL 无法清理 stale arg0 目录。已改为每个 run
  独立 `codex-home`，只复制静态配置，不复制 `tmp`/`auth`。
- 第二次 `main-chem` 运行：4 个 harness 的 `Chemistry_000` agent 在约 1264s 被宿主
  内存回收器终止，`_meta.json` 标记 `failed`，没有生成 `report/report.md`，
  没有 `_score.json`。
- 因此本轮 **没有可报告的 ResearchClawBench 分数**；不能与 MatOS 官方的
  19.20（V4-Flash）/19.46（GPT-5.4）做同题对比。
- 已确认 judge 通路可用：用 `Material_002` 的 dummy 报告调用官方 `score_workspace`
  得到 3 个 rubric item、`total_score=0.0`、无 API 错误；judge 为
  `https://api.deepseek.com/v1` + `deepseek-flash`。
- 续跑建议：先单独跑 4 个 Chemistry agent，确认 `report/report.md` 后，再按
  Energy/Material 分批；总并发不超过 4–8，避免与 MatTools 同时抢内存。

## 4. MatTools 21 题（部分完成，54/84 个 run）

- 运行方式：8 并行、每 harness 最多 2、free RAM < 8 GB 暂停新 run。
- 被宿主内存回收器终止时，已写出 54 个 `result.json`，但未写出最终 `summary.json`。
- 每个 harness 完成的任务数不同（见下表），所以任务通过率不是同一任务集上的
  完全配对比较；只能作方向性参考。

| harness | run 文件 | valid | infrastructure | 通过题数/valid | 子任务正确率 | 函数可运行率 | 平均耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|
| StudyUI-DSH | 14 | 14 | 0 | 7/14 = 0.500 | 12/20 = 0.600 | 0.786 | 332.8s |
| Native DSH | 14 | 9 | 5 | 3/9 = 0.333 | 5/17 = 0.294 | 1.000 | 88.0s |
| Claude Code | 13 | 13 | 0 | 7/13 = 0.538 | 14/23 = 0.609 | 0.846 | 198.4s |
| Codex | 13 | 13 | 0 | 7/13 = 0.538 | 14/25 = 0.560 | 1.000 | 163.6s |

逐题结果（`PASS/FAIL` 后的数字为 `子任务正确/总数`；`infra` 表示基础设施失败，
`-` 表示该 harness 未跑到该题）：

| task | StudyUI-DSH | Native DSH | Claude Code | Codex |
|---|---|---|---|---|
| test_HarmonicDefect | FAIL 0/0 | infra | PASS 4/4 | PASS 4/4 |
| test_antisite_generator | FAIL 0/1 | FAIL 0/1 | FAIL 0/0 | FAIL 0/1 |
| test_charge_interstitial_generator | PASS 3/3 | FAIL 0/3 | PASS 3/3 | PASS 3/3 |
| test_chgcar_insertion | FAIL 1/2 | FAIL 1/2 | FAIL 1/2 | FAIL 1/2 |
| test_cluster_nodes | PASS 1/1 | PASS 1/1 | PASS 1/1 | PASS 1/1 |
| test_defect_band_raises | FAIL 0/2 | FAIL 0/2 | FAIL 0/2 | FAIL 0/2 |
| test_defect_entry_grouping | PASS 1/1 | FAIL 0/1 | PASS 1/1 | PASS 1/1 |
| test_defect_finder | FAIL 0/4 | FAIL 0/4 | FAIL 0/4 | FAIL 0/4 |
| test_generate_all_native_defects | PASS 2/2 | PASS 2/2 | PASS 2/2 | PASS 2/2 |
| test_get_Rad_coef | PASS 1/1 | PASS 1/1 | FAIL 0/0 | PASS 1/1 |
| test_get_SRH_coef | PASS 1/1 | infra | PASS 1/1 | PASS 1/1 |

- StudyUI-DSH 在已完成的 14 题上通过 7 题，和 Claude/Codex 的 7/13 接近；
  子任务正确率 0.600，不低于 Claude 的 0.609。它的主要弱点是部分题的生成函数
  报错（`ValueError: function output is not a non-empty dict`、`NameError`）和
  个别题不返回 `<answer>`。
- Native DSH 的 5 个 infrastructure 主要是 `workspace grant failed`/进程被回收，
  不是模型能力失败；其余 valid run 的函数都可运行，但子任务正确率最低。
- 这些数字覆盖的题不同；StudyUI 多了 `test_get_localized_states`（PASS 2/2），
  Native 多了 `test_interstitial`（infra）；不能直接用 0.500 与 0.538 排名。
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

- **中断原因**：宿主可用内存过低，后台 shell 被系统内存回收器停止；MatTools
  84-run 批次和 ResearchClawBench Chemistry 批次同时被停止，不是代码或评分错误。
- 12 并行曾触发 `MemoryError`/`DLL load failed`；已降级到 8 并行 + 8 GB free-RAM
  下限，并把评分环境错误标为 infrastructure。
- 样本小：MatTools 54 个 run、ResearchClawBench 0 个有效 run；CI 很宽。
- 不同 harness 完成任务集不同；MatTools 的 0.500 vs 0.538 不能当作排序。
- LLM judge 有方差；本轮 RCB judge 通路已验证，但没有产出有效报告。
- skill 文本注入不等于 agent 真正调用 skill；不同 harness 的工具集不同。
- MatOS 官方 MatTools 48/49、134/138 和 ResearchClawBench 19.20/19.46 来自不同
  任务集/judge/模型组合，不能直接对齐。

## 7. 产物

- `materials-quality/artifacts/harness-bench/mattools-skills-21-8/runs/**/result.json`
  （54 个部分结果；`summary.json` 未生成）
- `external-bench/rcb-runs/main-12/`（Codex 失败样本）
- `external-bench/rcb-runs/main-chem/`（4 个 failed workspace，无有效报告）
- `materials-quality/src/materials_quality/assets/reference_catalog.json`
- `materials-quality/docs/asset-catalog.md`
- `materials-quality/docs/matos-alignment-benchmark-results.md`（本文件）

## 8. 续跑建议（未自动执行）

- 等用户明确要求后再续跑；不要自动重启被内存回收器停止的任务。
- MatTools：只补未完成的 30 个 run（7 题 × 4 harness 左右），用 `--parallel 4`
  和 `--min-free-ram-gb 8`；或对已有 54 个 run 不重跑，补缺题。
- ResearchClawBench：先单 harness 跑 `Chemistry_000` 验证报告落盘，再按
  Chemistry/Energy/Material 三批，每批并发 ≤ 4。
- 若要同时跑两个基准，建议总并发 ≤ 8，并给 MatTools/RCB 各自的输出目录。
