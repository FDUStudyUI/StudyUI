# 公开基准预注册（Public benchmark pre-registration）

状态：**v1，冻结于首次测试集运行之前**。任何对协议、划分、指标或排除规则的改动都必须追加到文末「偏差日志」，不得回改上文。

## 1. 目的与边界

本文件预先声明 StudyUI 与其它 harness 在**第三方公开基准**上的对照评测方案，用于回答两个问题：

1. 在公开、外部作者维护的材料/科学任务上，各 harness 的通过率与效率如何？
2. 差距是否来自 StudyUI 的确定性工具，而不是自建题目或 Windows 环境？

本评测**不**回答「StudyUI 在材料科学上普遍更强」。结论只能限定在所选基准、所选子集与所选模型路由上。

## 2. 基准选择与可用性

优先级按「材料领域相关度 + 无需 Docker + 数据可获取」排序。

| 基准 | 许可 | 领域 | 数据位置 | 本机可行性 | 状态 |
|---|---|---|---|---|---|
| **MatTools**（`Grenzlinie/MatTools`）real-world tool-usage | Apache-2.0 | 材料（pymatgen 工具调用） | 仓库内 `src/question_segments`（49 题 / 138 子任务，含官方验证代码） | 需要 Python 3.13 + pymatgen；无 Docker | **主基准** |
| **τ-bench**（`sierra-research/tau-bench`） | MIT | 通用工具-智能体交互（retail/airline） | 仓库内 JSON | 纯 Python，无 Docker | **对照基准（若时间允许）** |
| **SciCode**（`scicode-bench/SciCode`） | Apache-2.0 | 科学计算（含材料） | 数据集在 HuggingFace（直连被墙，镜像 `hf-mirror.com` 可达）；数值测试 `test_data.h5` 在 Google Drive | 需下载两处数据 | **受阻，待取数** |
| **ScienceAgentBench**（`OSU-NLP-Group/ScienceAgentBench`） | MIT | 数据驱动科学发现（102 任务） | 标注表在 HuggingFace；完整 benchmark 在 SharePoint（密码 `scienceagentbench`） | 官方推荐 Docker 评测；无 Docker 时可用 direct 评测，但需每任务 conda 环境 | **受阻，重** |
| **CORE-Bench** | — | 计算可复现性 | Docker 镜像 | 官方仅提供 Docker 运行方式 | **不可行（无 Docker/WSL）** |
| **GAIA** | — | 通用助手 | HuggingFace（gated） | 需 HF 授权且直连被墙 | **不可行** |

已确认的环境约束（2026-11-29）：

- `docker` 不存在；`wsl.exe` 未安装任何发行版 → 本机无 Linux 容器。
- `huggingface.co` 直连超时；`hf-mirror.com` 返回 200。
- 磁盘剩余约 77 GB。
- 远程 Linux 主机 `matos-server` 可用（MatOS 已安装），但四个本地 harness 尚未在其上安装。

## 3. Harness 与模型

| Harness | 调用方式 | 备注 |
|---|---|---|
| StudyUI | `evaluate_harnesses.py` 内置 Python agent | 工具 + Skill |
| Native DSH | `dsh headless` | Linux 原生；本机需 `danger-full-access` |
| Claude Code | `claude -p`，prompt 走 stdin | 避免 Windows `.CMD` 解析 |
| Codex | `codex exec --json -` | prompt 走 stdin |
| MatOS | 远程 SSH `/opt/MatOS/bin/matos run` | 服务器路由 |

- 模型：`deepseek-v4.1-flash`，统一走 OpenCode Go（`https://opencode.ai/zen/go`）。
- 轮次预算：公开基准任务按其官方要求；无官方要求时统一 `--max-turns 32`，并在结果表中注明。
- 超时：以基准官方单任务时限为准；无官方要求时 900 s。

## 4. 划分（预注册）

对每个基准：

- **Dev 集**：仅用于调试 harness 适配层（路径、命令、输出解析）。不得用于挑选模型、提示词或改进 StudyUI。
- **Test 集**：冻结后只运行一次；运行期间不得修改 StudyUI、提示词或适配层逻辑。

MatTools real-world tool-usage：

- 以 `src/question_segments/pymatgen_analysis_defects` 下的 question 目录为抽样单位，共 **49** 个。
- 随机种子 `20261129`，按 question 名称排序后打乱：前 **8 个为 dev**，其余 **41 个为 test**。
- 由于单次运行成本高，主分析使用冻结的 **20 题 test 子集**（同一随机种子从 41 题中无放回抽取 20 题），剩余 21 题作为扩展集，不在主表中报告。
- 冻结清单与 SHA-256 见附录 A；`mattools_split.json` 已写入仓库。

τ-bench：使用其官方 `retail` 测试集的**固定 30 条**子集（按 `task_id` 排序后取前 30），dev 为其余中的前 5 条。若 τ-bench 未执行，在结果中标记为「未运行」。

## 5. 评分（预注册）

- **唯一评分来源**：各基准自带的官方验证代码 / 官方评分脚本。不得使用自建评分、LLM 裁判或人工改判。
- **MatTools 的隔离层替身（已预注册的偏差）**：官方评测在 Docker 沙箱里执行生成函数，本机无 Docker。改为在独立子进程中用 MatTools 固定版本的 Python 环境执行，随后调用**同一个** `new_unit_test.py`。评分语义（执行函数 → 解析字典 → 运行官方单测）不变，仅隔离强度下降。这一点必须写进结果。
- 主指标：**任务通过率**（官方判定为 pass 的比例），按任务等权。
- 次指标：子任务通过率、平均耗时、工具调用数、平均 token（若基准或 harness 提供）。
- 部分分：仅当官方评分提供部分分时报告；否则不报告。

## 6. 执行协议

1. 每个 (harness, task, repetition) 使用全新工作目录，从基准原始数据复制，不共享状态。
2. 重复次数：**2 次**（外部基准；自建 22 题套件仍为 3 次）。任务为统计单位，重复只用于估计任务内稳定性。
3. 记录每次运行的 `status`、错误、耗时、工具调用、最终输出与官方评分结果。
4. **基础设施失败**（超时、连接中断、进程被杀、CLI 崩溃且无有效输出）不计为能力失败；在同一协议下重跑，最多 2 次。若重跑后仍失败，记为「未完成」并在结果中单列，不并入通过率。
5. 任何对 harness 适配层的修改必须在 test 运行前完成；test 运行开始后只允许修复「不改变语义」的崩溃（并在偏差日志记录）。

## 7. 统计（预注册）

- 以**任务**为重采样单位做 bootstrap（20,000 次，种子 `20261129`），报告 95% 置信区间。
- 两两比较：同一任务上的配对差；二值结果用 McNemar 检验，连续结果用配对 bootstrap。
- 多重比较：对同一基准内的 harness 两两比较做 Holm 校正。
- 报告每任务明细，不只报均值。
- 明确标注：n 为任务数，重复仅用于估计任务内稳定性，不当作独立样本。

## 8. 盲审

- 公开基准的任务与评分由**外部作者**提供，本身即外部标准；本评测不再自建评分。
- 对「输出是否满足题目要求」存在歧义的任务，抽取 test 集中 **20%** 的样本做盲审：
  - 输出去除 harness 名称、路径、时间戳，随机重排；
  - 由 **2 个独立评审代理**（独立上下文、仅见题目与输出）判定 pass/fail；
  - 报告评审一致性（Cohen's κ）。
- **诚实声明**：这是「独立代理评审」，**不是人类外部盲审**。人类盲审需要外部评审人，本仓库无法自行提供。

## 9. Windows 特有失败的隔离

- 目标：把「Windows 路径/ACL/`.CMD` 参数解析」导致的失败与能力差距分开。
- 措施：
  1. 所有 prompt 一律通过 stdin 传递（Claude Code、Codex），不经过 `.CMD` 参数解析。
  2. Native DSH 统一 `STUDYUI_BENCH_DSH_PERMISSION_MODE=danger-full-access`，避免 ACL 沙箱。
  3. 适配层在 dev 集上验证：每个 harness 至少有一次成功的工具调用与文件读写。
  4. 结果表单独列出「基础设施失败」计数；这些不计入通过率。
- 未做到的部分（必须在结果中声明）：**没有 Linux 容器复跑**。因此「跨平台一致性」不在本评测的结论范围内。

## 10. 发布内容

- 本文件与偏差日志。
- 每个基准的：冻结任务清单 + SHA-256、每任务每 harness 的原始结果（JSONL）、官方评分输出、汇总表与置信区间。
- 所有脚本与适配层代码。

## 11. 偏差日志（追加，不回改）

- 2026-11-29：v1 建立。环境侦察完成；CORE-Bench、GAIA 判定不可行；SciCode、ScienceAgentBench 待取数。
- 2026-11-29：MatTools 划分冻结（dev 8 / test 41 / 主分析 20），SHA-256 见附录 A。重复次数由 3 降为 2（运行成本），任务为统计单位。
- 2026-11-29：MatTools 评分环境以本机 Python 3.10.22 + `pymatgen==2024.8.9`、`pymatgen-analysis-defects==2024.7.19`、`numpy==1.26.4`、`matplotlib==3.10.0`、`ase==3.23.0` 复现；上游 Dockerfile 为 Python 3.11.8。评分代码不变，运行时版本不同。
- 2026-11-29：MatTools 代理工作区通过 Windows junction 暴露 `tool_source_code/`，不复制 1.5 GB 原始数据；代理对数据目录为只读用途。
- 2026-11-29：本机 Windows ACL 不允许 MatTools 的 conda 解释器写入 `materials-quality/artifacts/`。评分进程改为写入 `external-bench/.tmp/`，再由编排进程拷贝回运行目录；评分输出内容与路径语义不变。
- 2026-11-29：**MatOS 未在 MatTools 上运行**。MatTools 的题面统一引用 `tool_source_code/pymatgen-analysis-defects/tests/test_files/`（约 265 MB），而评测器每次运行都会把整个工作区上传到远端；经检查上传会被 junction 跟随，单次上传不可行。正确做法是在服务器上一次性预置该数据树并按运行建符号链接，本轮未实现，故 MatOS 在该基准记为「未运行」，不计入对比。
- 2026-11-29：MatTools 主分析使用 `test20`（冻结的 20 题子集），`--repeats 2`。
- 2026-11-29：test 运行初期发现评分执行上下文缺 `__file__`（上游是写入 `main.py` 后执行，故该变量存在）。这是评分保真度缺陷，不是能力差异；已修正为 `__name__="__main__"`、`__file__=<solution>`，并**作废并重跑**受影响的运行，之前的 `mattools-test` 结果已删除。
- 2026-11-29：StudyUI 首次 test 运行中有 4/40 次被产品内置的 90 秒单次模型调用预算截断（`模型响应超过总时间预算`），全部集中在 `test_complex`、`test_closest_sc_mat`、`test_lower_envelope`。其它 harness 没有等价的单次调用上限，只有任务级超时。为对齐测量口径，把该预算改为可配置（`STUDYUI_MODEL_CALL_BUDGET_SECONDS`，默认仍为 90），基准运行设为 600 秒，并**整组重跑 StudyUI test20**；这是一次测量配置修改，已在结果中标注。
- 2026-11-29：统一轮次预算 32。Claude Code 有 6/40 次在预算内未产出最终答案（`stop_reason=tool_use`）。按预注册不单独放宽，结果中标注其分数为下界；Codex/Native DSH/StudyUI 无此情况。
- 2026-11-29：**评分环境缺陷（由盲审发现）**：pymatgen 的 Cython 扩展 `find_points_in_spheres` 在 Windows + numpy 1.26 下报 `Buffer dtype mismatch, expected 'const int64_t' but got 'long'`（Windows 的 C 长整型为 32 位）。这使所有依赖 `Structure.get_sites_in_sphere` 的题目（Vacancy/Substitution/超胞匹配等）与 harness 无关地失败。修复：numpy 升级到 2.1.3（Windows 默认整型变为 int64），`Vacancy` 构造恢复。**此前全部 MatTools 结果作废并重跑**。
- 2026-11-29：首轮盲审（32 样本，2 个独立评审）一致把 13/32 的 FAIL 归因于上述环境缺陷；评审间一致率 29/32，Cohen's κ = 0.81。重跑后将用同一流程复查。
- 2026-12-03：test 重跑因主机中断于 2026-11-29 21:50 停止（studyui 40/40、native_dsh 40/40、claude_code 27/40 已完成）。续跑仅补齐未完成运行，未改变代码或划分；claude_code 余下 13 次随后完成。
- 2026-12-03：**Native DSH 首轮重跑整列作废**。逐条检查发现 40/40 运行含 `sandbox-local: windows-acl ... workspace grant failed`，说明续跑进程未启用 §9 的 `danger-full-access`。已在 `evaluate_mattools.py` 中于导入评测器前显式设置 `STUDYUI_BENCH_DSH_PERMISSION_MODE=danger-full-access`，用 dev 题 `test_vacancy_generators` 冒烟验证（19 次工具调用、无 ACL 错误、3/3 通过），随后整列重跑 test20。
- 2026-12-03：**StudyUI 回合预算与 900 s 任务时限不一致**。产品内 `TURN_BUDGET_SECONDS=240` 会在统一任务时限前截断运行；此前只把单次模型调用预算改为 600 s，但 240 s 回合上限先触发。新增 `STUDYUI_TURN_BUDGET_SECONDS` 覆盖（默认仍 240），基准设为 900；`test_closest_sc_mat/rep-1` 在 900 s 下重跑并通过（109.8 s）。
- 2026-12-03：**评分保真度修复**（不改变官方判定逻辑，只让本地替身与上游一致）：
  1. 上游执行 `代码 + print(fn())` 并解析完整 stdout；本地先前漏掉模块级输出。现于同一 stdout 捕获中执行模块并追加 `print(return_value)`，`str()` 语义、异常前 stdout 保留均与上游一致。
  2. 上游 `extract_response` 要求 `<code>```python…```</code>` 与 `<name>` 同时存在；本地已收紧为同一正则，移除文件/无标签回退。对全部 160 份已保存提交比对，提取结果无变化。
  3. `__file__` 现指向 `<src_root>/main.py`（对应上游 `/app/main.py`），使 `Path(__file__).parent/tool_source_code` 可用。
  4. 通过任务的子任务总数改取 `new_unit_test.py` 的 `expected_properties` 数，而非提交返回的键数。
  5. 全部已保存提交用新评分器重评分（`mattools_rescore.py --reextract --write`，无新增模型调用），并重算汇总。
- 2026-12-03：**基础设施失败处理**：`evaluate_mattools.py` 不再丢弃 runner 自报的 `status/error`；timeout/ACL/评分器崩溃记为 `infrastructure`，从通过率与子任务分母中排除；评分子进程超时/崩溃不再中止整批。
- 2026-12-03：**统计口径**：成对二值比较改为 run-paired McNemar 精确检验，并对 6 个 harness 两两比较做 Holm 校正；任务通过率 CI 仍为任务级 bootstrap（20,000 次，seed 20261129）。子任务正确率按上游口径（参考子任务数为分母）。
- 2026-12-03：**盲审修正**：首轮样本包含 `official_verdict` 与失败项，并非真盲审；本轮评审文件仅含 `item_id`、题面属性与提交代码（无题型/任务名/官方判定），官方判定存于独立 key 文件。首轮 κ=0.81 不再作为审计证据。
- 2026-12-03：**32 轮预算未统一执行**：仅 Claude Code 适配层实际传入 `--max-turns 32`；Native DSH/Codex 无等价参数，StudyUI 使用自身轮数上限。未修改各 harness 默认行为；结果中记录工具调用数并披露该差异，Claude 分数按下界解释。
- 2026-12-03：Native DSH 共有 5 次运行触到 900 s 上限，均按 §6.4 单独重试。4 次恢复为有效运行；`test_formation_energy_diagram_shape_fixed/rep-2` 重试 2 次仍超时，记为「未完成」，不计入通过率（Native 有效 39/40，该题以 1 次有效重复计任务均值）。
- 2026-12-03：**900 s 超时未真正生效**：Windows 上被终止的直接子进程仍持有 stdout 管道，`subprocess.run(timeout=900)` 在 codex 的 `test_formation_energy_diagram_shape_fixed/rep-1` 上实际运行 2633 s 才返回。新增 `run_process`（Popen + 超时后 `taskkill /T` 杀进程树，POSIX 用 `killpg`）并加回归测试；该次结果作废并按 900 s 规则重跑。
- 2026-12-03：Native DSH 与 codex 的部分批次并行执行（同一模型路由）。任务判定为确定性官方单测，不受并发影响；平均耗时为次要指标，可能因并发而偏高。
- 2026-12-03：重评分脚本首次运行把相对路径传给以 `MatTools/src` 为工作目录的评分子进程，导致 150 次评分写入失败；模型输出与提取代码完好，修正为绝对路径后全部 160 次重算成功。此过程没有新增模型调用。
- 2026-12-03：本轮真盲审（8 题 × 4 harness = 32 样本；评审仅见题面属性与代码）结果：评审间一致 24/32，Cohen's κ = 0.333；与官方判定一致率分别为 15/32、21/32。9 个样本两位评审都判 PASS 而官方判 FAIL，1 个相反。静态代理评审不足以复核执行型官方评分；官方单测仍是唯一评分来源。首轮 κ=0.81 因标签可见而作废。
- 2026-12-03：最终主结果与逐题/失败分类见 `docs/public-benchmark-results.md`（159/160 有效运行；Native 1 次 900 s 超时按 §6.4 记为未完成）。
- 2026-12-03（后验）：**StudyUI 权限档位对齐**。此前 StudyUI 基准使用 `project_collaboration`（项目目录边界 + 审批），而 Native DSH / Claude Code / Codex 均以 danger-full-access 或跳过审批运行。为排除权限差异，`run_studyui` 现默认使用新增的 `full_access` 档位（映射 `danger-full-access`，可用 `STUDYUI_BENCH_PERMISSION_PRESET` 覆盖），并在运行期间把工作目录切到任务工作区。该变更发生在 test20 主结果之后，不改变已发布的主结果；后续运行必须记录此设置。
- 2026-12-03（后验）：**新增 `studyui_dsh` 架构对比行**。该行由 DSH headless 提供 Agent 循环、shell/Python/文件原生工具与 `danger-full-access` 权限，并通过 DSH MCP client 挂载 StudyUI 的 stdio MCP server（18 个工具）。它与 MatOS 的“DSH + 资产/工具”架构一致；单题冒烟 `test_boltzmann` 已通过。该行不属于原预注册五 harness 结果，不能覆盖或替代旧 `studyui` harness 的 0.250。

## 附录 A：冻结清单

基准：`Grenzlinie/MatTools`，commit `1803a6abfe23a9da56c894076c59117873b758ff`（2025-09-19）。
清单文件：`materials-quality/testfixtures/harness_bench/mattools_split.json`。

- 全部 49 题；seed `20261129`。
- dev（8）：`test_ase_supercells`, `test_dielectric_func`,
  `test_formation_energy_diagram_using_atomic_entries`, `test_formation_from_directory`,
  `test_get_vibronic_matrix_elements`, `test_interstitial_generator`, `test_plane_spacing`,
  `test_vacancy_generators`。
- test（41）：其余 41 题。
- 主分析子集（20）：`test_SRHCapture`, `test_adsorbate`, `test_boltzmann`,
  `test_closest_sc_mat`, `test_complex`, `test_defect_entry`, `test_ensure_stable_bulk`,
  `test_fed_plot`, `test_formation_energy_diagram_shape_fixed`,
  `test_formation_energy_diagram_using_bulk_entry`, `test_freysoldt`, `test_get_avg_chg`,
  `test_get_local_extrema`, `test_group_docs`, `test_lower_envelope`, `test_multi`,
  `test_parsing_and_grouping_NamedDefects`, `test_supercells`, `test_topography_analyzer`,
  `test_wswq_slope`。
- SHA-256（dev+test+subset，sorted keys）：`20062029228db0b81cb02b49a90869bbf041433d3e7411b97a467ac81e9fb311`。
