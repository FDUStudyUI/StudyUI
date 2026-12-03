# StudyUI MatTools 后验优化记录（2026-12-03）

> **状态：探索性、后验，不属于预注册结果。** 本轮修改是在查看冻结 test20 的 30 次
> StudyUI 失败之后做出的，因此 **test20 对 StudyUI 已不再是干净的留出集**。
> `docs/public-benchmark-results.md` 中的预注册结果保持不变；本文件只记录产品改进、
> 失败诊断和后验复跑，不能替代预注册结论。

## 1. 失败诊断

StudyUI 在 test20 上 40 次运行通过 10 次（0.250）。30 次失败可归为：

| 失败模式 | 次数 | 直接原因 |
|---|---:|---|
| `function output is not a non-empty dict` | 7 | 提交代码带 `if __name__ == "__main__": print(fn())`；上游执行模块并解析完整 stdout，结果被打印两次，`ast.literal_eval` 失败 |
| `ImportError: cannot import name 'Specie' from 'pymatgen.core'` | 3 | 题目同时给出顶层与子模块导入路径，Agent 复制了错误的一条 |
| 类型/格式错误 | 20 | numpy 标量/数组未转成 `float/int/bool/list/set`；站点描述手工拼接而非用库的 `str()`；元素键用字符串而非 `Element`；化学式被手工约化或去空格；不确定 API 只尝试一个名字后整体返回 `None` |

另有权限噪音：Agent 尝试检查工作区里的 `tool_source_code` junction，被产品的
符号链接策略拒绝；这没有直接导致失败，但浪费了工具轮次。

## 2. 修改

全部修改在旧版 Python Agent Harness（公开基准使用的引擎）中，未改变评分口径：

- **代码回答模式**（`StudyUIAgent`）：
  - 识别 `<answer><code>` 契约和“写一个 Python 函数”类请求；
  - 在常规 Harness 系统提示词后追加代码回答契约；保留常规只读工具，Skill 预检保持 compact；
  - 要求单个自包含函数、非空 dict、全部键、逐属性 `try/except`、纯 Python 返回类型、
    库原生 `str()`/`Element`/完整化学式、原样复用导入路径；
  - 题目带 `[MASK]` 骨架时保留结构，只替换占位符；不确定 API 用 `getattr` 探测，
    固定候选失败时遍历包子模块，并准备回退；
  - 禁止 `if __name__ == "__main__"`、模块级 `print` 和示例调用。
- **输出清理**：`_sanitize_code_answer` 从最终代码块移除顶层 `__main__` 块和 `print`
  调用，即使模型忽略提示词，评测器也只会看到一个 dict。
- **回归测试**：`tests/test_agent_code_answer.py`（意图识别、清理、契约、端到端）。
- **基准权限对齐**：`run_studyui` 默认改用新增的 `full_access` 档位
  （映射 `danger-full-access`，可用 `STUDYUI_BENCH_PERMISSION_PRESET` 覆盖），
  并在运行期间把工作目录切到任务工作区。原 0.250 主结果使用的是
  `project_collaboration`，与新运行的权限姿态不同，不能直接比较。

## 3. 后验复跑

同一模型路由、同一评分器、同一 test20 任务；只重跑 StudyUI。原始结果来自
`artifacts/harness-bench/mattools-test/`，新结果在 `artifacts/harness-bench/mattools-optimized*`。

### 3.1 第一版：独立提示词、关闭工具（5 题子集，2 次重复）

| Task | 旧 StudyUI | 新 StudyUI |
|---|---:|---:|
| test_boltzmann | 0/2 | 2/2 |
| test_freysoldt | 1/2 | 2/2 |
| test_group_docs | 1/2 | 0/2 |
| test_supercells | 0/2 | 2/2 |
| test_wswq_slope | 0/2 | 2/2 |
| **合计** | **2/10 = 0.20** | **8/10 = 0.80** |

- 函数可运行率：旧 3/10，新 **10/10**。
- 平均耗时：旧 65.4 s，新 42.2 s。
- 唯一退步是 `test_group_docs`：旧实现运行时探测 `pymatgen.analysis.defects.utils`
  的多个候选 API，新实现直接导入 `group_defects`，导入失败后三个属性都返回 `None`。
- **口径说明**：上表来自第一版实现——代码回答契约作为独立系统提示词，并且本轮关闭工具。
  随后在 `test_adsorbate` 上补测仍为 0/2；全量复跑前 7 次还出现
  `test_closest_sc_mat`（旧 2/2 -> 新 0/2）和 `test_group_docs`（旧 1/2 -> 新 0/2）
  回归。因此全量复跑中止，代码改为混合版本。

### 3.2 第二版：常规提示词 + 只读工具 + 契约（部分验证）

混合版本保留常规 Harness 系统提示词和只读工具，只追加代码回答契约，并保留输出清理。
已验证的单元格：

| Task | 旧 | 第一版 | 混合版 |
|---|---:|---:|---:|
| test_boltzmann | 0/2 | 2/2 | 2/2 |
| test_freysoldt | 1/2 | 2/2 | 1/2（rep-2 未完成） |
| test_closest_sc_mat | 2/2 | 0/2 | 1/2（rep-1 通过，rep-2 未完成） |
| test_adsorbate | 0/2 | 0/2 | 0/2 |
| test_group_docs | 1/2 | 0/2 | 未完成 |
| test_supercells | 0/2 | 2/2 | 未完成 |
| test_wswq_slope | 0/2 | 2/2 | 未完成 |

- 混合版本恢复了 `test_closest_sc_mat` 的旧通过路径，并保持 `test_boltzmann` 的修复。
  早期混合版在 `project_collaboration` 下常命中工作区 `tool_source_code` 符号链接的
  权限错误；改用 `full_access` 后 `list_project_files` 已成功（见 3.3）。
- `test_freysoldt/rep-2` 在模型调用中长时间停滞，复跑被中止；其余任务因此未完成。
  混合版目前只有部分单元格，**不能计算总通过率**。

### 3.3 权限对齐后的验证

`run_studyui` 现默认使用新增的 `full_access` 档位（等价 `danger-full-access`），
并把工作目录切到任务工作区，与 Claude Code / Codex / Native DSH 的权限姿态一致。
在 `test_closest_sc_mat` 上，`list_project_files` 等工具调用已成功，不再出现符号链接
权限错误；复跑结果为 rep-1 1/2（返回值类型错误）、rep-2 2/2（85.3 s）。
这说明权限对齐消除了混杂因素，但不会自动修正代码或 API 错误。

### 3.4 MatOS 式 StudyUI（`studyui_dsh`）

新增基准行 `studyui_dsh`，架构与 MatOS 一致：

- 由 DSH headless 提供 Agent 循环、shell/Python/文件原生工具和
  `danger-full-access` 权限；
- 通过 DSH MCP client 挂载 StudyUI 的 stdio MCP server（18 个工具：科学操作、
  MatOS 资产、工作流、材料任务、演示数据、表格检查）；
- StudyUI 只提供工具与提示词，不重写执行器。

已完成单题冒烟：`test_boltzmann` 1/1 **PASS**，耗时 99.0 s，函数可运行。
`test_closest_sc_mat` 的冒烟在评分阶段长时间不返回，已中止；随后把评分器从
`subprocess.run` 改为评测器已有的 `run_process`（超时杀进程树，300 s），避免
提交死循环时整批判分挂起。该行是后验新增的架构对比，不属于预注册的五 harness 结果。

**21 道扩展题结果（2 次重复，2026-12-03）**：42 次运行，40 次有效；
`test_kumagai` 两次重试仍 900 s 超时，按基础设施排除。

| 指标 | 结果 |
|---|---:|
| 任务通过率（任务等权，20 道有效题） | 13/20 = **0.650** |
| 运行通过率 | 26/40 = 0.650 |
| 子任务正确率 | **0.8219** |
| 函数可运行率 | 39/40 = **0.975** |
| 平均耗时 | **190.5 s** |

- 13 道题两次都通过：`HarmonicDefect`、`charge_interstitial_generator`、
  `cluster_nodes`、`competing_phases`、`defect_entry_grouping`、
  `formation_energy_diagram_numerical`、`generate_all_native_defects`、
  `get_Rad_coef`、`get_SRH_coef`、`get_localized_states`、`pchip_eval`、
  `substitution_generators`、`voronoi_interstitial_generator`。
- 7 道有效题未通过：`antisite_generator`、`chgcar_insertion`、
  `defect_band_raises`、`defect_finder`、`interstitial`（两次 8/11 子任务）、
  `substitution`（两次 17/18）、`vacancy`（两次 9/10）。
- `test_kumagai` 两次重试均 900 s 超时，未产出可评分答案，记为未完成。
- **该结果来自与 test20 不同的 21 题集合，不能直接与预注册主表比较；**
  其它 harness 尚未在同一扩展集上运行。

### 3.5 全量 test20（2 次重复）

两版全量复跑都未完成：第一版 7/40 后因回归中止；混合版未开始全量。
因此本轮**不产生新的 test20 总通过率**。输出目录保留，不作为最终结果。
再次强调：这是后验结果，不是预注册的干净留出评估。

## 4. 解释与限制

1. **这不是原基准的替代结果。** 原预注册结果仍是 test20 上的 0.250；本轮修改看过
   失败样本，不能再用 test20 声称“泛化提升”。
2. **旧 Python harness 不执行任意 Python；`studyui_dsh` 执行。** 代码回答模式只改进
   提示词与输出清理；MatOS 式 `studyui_dsh` 通过 DSH 原生 shell/Python 工具执行代码，
   执行能力与 Native DSH / MatOS 相同，权限与沙箱边界由 DSH 的 `danger-full-access`
   或项目沙箱策略决定。
3. **21 道扩展题上的 `studyui_dsh` 结果已记录（3.4）**：13/20 有效题通过，
   0.650；这是新架构在未参与主分析的题集上的估计，但不是与其它 harness 的同题对照。
4. **同一模型、同一路由、同一评分器**；子集对比中的差异主要来自提示词/输出契约，
   但仍包含模型采样方差（每格只有 2 次重复）。
