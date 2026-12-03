# 公开基准结果（Public benchmark results）

> **状态：最终（2026-12-03）。** 对应预注册：`docs/public-benchmark-preregistration.md`（v1）。
> 本文件只报告结果，不改预注册；所有执行、评分与统计偏差按时间顺序记在预注册的「偏差日志」。
> 首轮（2026-11-29）结果因 Windows Cython ABI 缺陷与评分保真度缺陷整体作废；**本文件的数字来自修复后的整组重跑与重评分，与首轮不可比**。
>
> **后验优化（2026-12-03）**：在查看本结果后对 StudyUI 的代码回答契约做了修改，并做了后验
> 子集复跑；因此 **test20 对 StudyUI 已不再是干净留出集**。详见
> `docs/studyui-mattools-optimization.md`。本文件中的预注册数字不变。
> 另有一个后验新增的架构对比行 `studyui_dsh`（DSH 原生执行 + StudyUI MCP），
> 不属于本文件的预注册结果；它在 21 道扩展题上 13/20 有效题通过（0.650），
> 未与其它 harness 做同题对照。

## 1. 实际运行的基准

| 项 | 值 |
|---|---|
| 基准 | MatTools real-world tool-usage（`Grenzlinie/MatTools`） |
| 版本 | commit `1803a6abfe23a9da56c894076c59117873b758ff` |
| 许可 | Apache-2.0 |
| 划分 | dev 8 / test 41 / **主分析 test20（20 题）**，seed `20261129`，SHA-256 `2006202…fb311` |
| 重复 | 2 |
| 通过标准 | 题目自带的 `new_unit_test.py` 返回 `ok`（全部属性正确） |
| 模型 | `deepseek-v4.1-flash`，OpenCode Go |
| 运行日期 | 2026-11-29 起；2026-12-03 完成中断续跑、Native 整列重跑与全量重评分 |
| 评分环境 | Windows 11（10.0.26300），Python 3.10.22；`numpy 2.1.3`、`pymatgen 2024.8.9`、`pymatgen-analysis-defects 2024.7.19`、`matplotlib 3.10.0`、`ase 3.23.0`、`scipy 1.15.3`、`spglib 2.7.0` |
| 有效运行 | **159/160**；Native DSH 1 次在 900 s 上限处超时，重试 2 次仍超时，记为「未完成」，不计入通过率 |

上游 Docker 使用 Python 3.11.8；本机无 Docker，改在独立子进程中用上述固定环境执行同一份评分代码（预注册已记录的偏差）。

## 2. 主结果

20 题 × 2 次 = 40 次运行/harness（Native 39 次有效）。均值为**任务等权**；95% CI 为任务级 bootstrap（20,000 次，seed `20261129`）。子任务正确率按上游口径：正确子任务数 / 参考子任务数（未进入官方单测的运行计 0 个正确，但不缩小分母）。函数可运行率与子任务正确率同样按任务等权汇总（Native 的 0.975 = 19.5/20 个任务均值；池化运行比例为 38/39 = 0.974）。

| Harness | 有效运行 | 任务通过率 | 95% CI | 子任务正确率 | 函数可运行率 | 平均耗时 |
|---|---:|---:|---|---:|---:|---:|
| **Codex** | 40 | **0.750** | [0.550, 0.950] | 0.787 | 1.000 | 201 s |
| Claude Code | 40 | 0.650 | [0.450, 0.850] | 0.596 | 0.875 | 248 s |
| Native DSH | 39 | 0.475 | [0.300, 0.675] | 0.609 | 0.975 | 240 s |
| StudyUI | 40 | 0.250 | [0.100, 0.425] | 0.404 | 0.750 | 80 s |

- **Codex 的任务通过率最高**；StudyUI 最低，且函数可运行率也最低（0.750）。
- StudyUI 的平均耗时最低（80 s），但这是「更快地给出错误答案」，不能当作优势。
- Native DSH 与 codex 的部分批次并行执行；任务判定不受影响，耗时可能因并发而偏高。

## 3. 配对比较与显著性

任务级配对差（bootstrap 95% CI）；二值结果用 **run-paired McNemar 精确检验**，并对 6 个 harness 两两比较做 **Holm 校正**（预注册 §7）。

| 比较 | Δ 任务通过率 | 95% CI | A 更好的题数 | B 更好的题数 | McNemar p | Holm p | 显著(α=0.05) |
|---|---:|---|---:|---:|---:|---:|---|
| Claude Code − Codex | −0.100 | [−0.225, +0.000] | 0 | 3 | 0.1250 | 0.1250 | 否 |
| Claude Code − Native DSH | +0.175 | [+0.025, +0.325] | 7 | 1 | 0.0391 | 0.0781 | 否 |
| Claude Code − StudyUI | +0.400 | [+0.225, +0.600] | 10 | 0 | 0.0001 | 0.0007 | **是** |
| Codex − Native DSH | +0.275 | [+0.125, +0.450] | 8 | 0 | 0.0020 | 0.0078 | **是** |
| Codex − StudyUI | +0.500 | [+0.300, +0.700] | 12 | 0 | <0.0001 | <0.0001 | **是** |
| Native DSH − StudyUI | +0.225 | [+0.075, +0.400] | 8 | 1 | 0.0117 | 0.0352 | **是** |

可读结论：

- **StudyUI 显著低于 Codex、Claude Code 与 Native DSH**（Holm 校正后仍显著）。
- **Codex 显著高于 Native DSH**；Codex 与 Claude Code 的差距不显著。
- Claude Code 与 Native DSH 的原始 McNemar p=0.039，但 Holm 校正后为 0.078，**不能宣称显著**。
- 6 个比较中 4 个在 Holm 校正后显著；这与首轮仅凭未校正 CI 宣布「显著」的做法不同。

## 4. 逐题结果（2 次重复的成功率）

| Task | Claude Code | Codex | Native DSH | StudyUI |
|---|---:|---:|---:|---:|
| test_SRHCapture | 1.00 | 1.00 | 1.00 | 0.50 |
| test_adsorbate | 1.00 | 1.00 | 1.00 | 0.00 |
| test_boltzmann | 1.00 | 1.00 | 0.50 | 0.00 |
| test_closest_sc_mat | 1.00 | 1.00 | 1.00 | 1.00 |
| test_complex | 0.50 | 1.00 | 0.00 | 0.00 |
| test_defect_entry | 0.00 | 0.00 | 0.00 | 0.00 |
| test_ensure_stable_bulk | 1.00 | 1.00 | 1.00 | 1.00 |
| test_fed_plot | 0.00 | 0.00 | 0.00 | 0.00 |
| test_formation_energy_diagram_shape_fixed | 0.00 | 1.00 | 0.00 | 0.00 |
| test_formation_energy_diagram_using_bulk_entry | 0.00 | 0.00 | 0.00 | 0.00 |
| test_freysoldt | 1.00 | 1.00 | 1.00 | 0.50 |
| test_get_avg_chg | 1.00 | 1.00 | 0.50 | 0.50 |
| test_get_local_extrema | 1.00 | 1.00 | 0.50 | 1.00 |
| test_group_docs | 0.50 | 1.00 | 1.00 | 0.50 |
| test_lower_envelope | 1.00 | 1.00 | 0.50 | 0.00 |
| test_multi | 0.00 | 0.00 | 0.00 | 0.00 |
| test_parsing_and_grouping_NamedDefects | 1.00 | 1.00 | 0.50 | 0.00 |
| test_supercells | 1.00 | 1.00 | 1.00 | 0.00 |
| test_topography_analyzer | 0.00 | 0.00 | 0.00 | 0.00 |
| test_wswq_slope | 1.00 | 1.00 | 0.00 | 0.00 |

**20 题中有 5 题所有 harness 都失败**（`defect_entry`、`fed_plot`、
`formation_energy_diagram_using_bulk_entry`、`multi`、`topography_analyzer`）。
**只有 Codex 通过**的题：`formation_energy_diagram_shape_fixed`（`complex` 上 Claude Code 也通过 1/2 次）。
也就是说，总分差主要来自约 10 道题，**不要读成「全面能力差」**。

## 5. 失败分类（有效运行）

| Harness | 通过 | 数值/字符串错误 | 未产出可评分答案 | 导入错误 | 其它运行错误 | 语法错误 | 基础设施失败 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Claude Code | 26 | 9 | 1 | 1 | 3 | 0 | 0 |
| Codex | 30 | 10 | 0 | 0 | 0 | 0 | 0 |
| Native DSH | 19 | 19 | 0 | 0 | 1 | 0 | 1 |
| StudyUI | 10 | 20 | 0 | 3 | 7 | 0 | 0 |

- Codex 的函数可运行率为 1.000：所有提交都能执行并返回非空字典，失败几乎全是结果不对。
- StudyUI 的失败以**结果错误**为主（20），另有 3 次导入错误、7 次函数输出无法被上游 `ComplexDictParser` 解析为非空字典（`function output is not a non-empty dict`）。
- Claude Code 有 1 次在 32 轮预算内未产出可评分答案；其 0.650 应按**下界**解释。
- Native DSH 的 1 次基础设施失败是 900 s 超时，已从通过率与子任务分母中排除。

## 6. 盲审（评分合理性审计）

- 抽样：8 道题 × 4 harness × 1 次重复 = **32 次（每 harness 8/40 = 20%）**，seed `20261129`。
- 匿名：评审文件**仅含** `item_id`、题面属性要求与提交代码这三个字段；不含 harness、任务名、路径、时间戳或官方判定等元数据。提交代码本身未做字符串脱敏，可能包含作者写下的文件路径或题名。官方判定保存在独立 key 文件。
- 评审：**2 个独立上下文**的评审代理，仅静态阅读，不执行代码；不知道彼此结果。
- 评审间一致：**24/32（75%）**，**Cohen's κ = 0.333**（"fair"）。
- 与官方判定一致率：评审 A **15/32（46.9%）**，评审 B **21/32（65.6%）**。
- 双方都判 PASS、但官方判 FAIL 的样本 **9 个**，集中在 `defect_entry`（4）、`topography_analyzer`（3）、`formation_energy_diagram_shape_fixed`（2）。
- 双方都判 FAIL、但官方判 PASS 的样本 **1 个**（`studyui/test_closest_sc_mat`）。

**结论与限制**：静态代理评审的评审间一致性只有 "fair"（κ=0.333），与执行型官方判定的差距也很大；它**不能**用来证明或推翻官方评分，只能说明「仅读代码」难以判断这些任务在真实 pymatgen 环境中的行为。官方单测仍是唯一评分来源。**这不是人类外部盲审。**首轮 κ=0.81 的样本包含官方判定，属于标签可见的复述，不再作为证据。

## 7. 未运行的基准与原因

| 基准 | 状态 | 原因 |
|---|---|---|
| MatOS on MatTools | 未运行 | 题面统一引用约 265 MB 的共享测试数据树；评测器每次运行上传整个工作区（junction 被跟随），单次上传不可行。需在服务器一次性预置数据并建符号链接。 |
| SciCode | 未运行 | 数据集在 HuggingFace（本机直连被墙），数值测试 `test_data.h5` 在 Google Drive；本轮未取数。 |
| ScienceAgentBench | 未运行 | 标注表在 HuggingFace，完整 benchmark 在 SharePoint；官方推荐 Docker 评测，本机无 Docker。 |
| CORE-Bench | 不可行 | 官方仅提供 Docker 运行方式，本机无 Docker/WSL。 |
| GAIA | 不可行 | HuggingFace gated 且直连被墙。 |
| τ-bench | 未运行 | 需要为每个 harness 写通用工具交互适配层；本轮未实现。 |

## 8. 解释与限制

1. **这是与自建 22 题套件相反的结果。** 自建套件上 StudyUI 1.000、其它 0.79–0.96；MatTools 上 StudyUI 0.250、排最后。两者不矛盾：自建套件的题目、评分与迭代围绕 StudyUI 的工具设计；MatTools 由外部作者围绕 **pymatgen 通用 API** 设计，考的是库知识与通用编码，而不是 StudyUI 的确定性材料操作。
2. **评分保真度修复后，数字与首轮不可比。** 本地评分器现在镜像上游：执行 `代码 + print(fn())` 并解析完整 stdout（包括模块级输出）、要求官方 `<code>```python…```</code>` 与 `<name>` 标签、`__file__` 指向 `main.py`、通过任务按参考子任务数计分。这些修复改变了若干 PASS/FAIL；首轮的 0.300/0.400/0.500/0.550 不得引用。
3. **样本小。** n=20 题，CI 宽度约 ±0.2；Holm 校正后只有 4 组差异可区分。
4. **MatOS 缺席**，因此不能声称「StudyUI 不如所有 harness」。
5. **Windows 隔离只做到协议层**：stdin 传参、无沙箱、基础设施失败单列、900 s 上限杀进程树；**没有 Linux 容器复跑**，跨平台一致性不在结论范围内。
6. **评分隔离弱于官方**：官方在 Docker 中执行生成函数，本机在子进程中执行；评分代码与判定逻辑相同，但隔离强度不同。
7. **回合预算不完全一致**：只有 Claude Code 实际执行 `--max-turns 32`；Native DSH/Codex 无等价参数，StudyUI 使用自身轮数上限。记录的工具调用中位数为 5（StudyUI）、12（Claude/Codex）、15（Native），因此 Claude 的分数按下界解释，其余比较不应被理解为「完全相同预算下的能力差」。
8. **并发只影响耗时**：Native DSH 与 codex 的部分批次并行；任务是官方单测的确定性判定，不因并发改变，但平均耗时可能偏高。
9. **StudyUI 的一次运行（`test_closest_sc_mat/rep-1`）** 在 240 s 产品回合预算下被截断后，按 900 s 重跑并通过；这是测量口径修正，不是能力变化。
10. **不能外推**到「材料科学能力」整体结论；只能说「在这 20 道外部 pymatgen 任务上」。

## 9. 复现

```bash
# 环境（一次性；注意 numpy 必须是 2.1.3，1.26 在 Windows 上有 Cython ABI 缺陷）
python -m venv external-bench/.matvenv
external-bench/.matvenv/Scripts/python.exe -m pip install \
  --index-url https://pypi.tuna.tsinghua.edu.cn/simple --prefer-binary \
  numpy==2.1.3 pymatgen==2024.8.9 pymatgen-analysis-defects==2024.7.19 \
  matplotlib==3.10.0 ase==3.23.0

# 运行（DSH 的 danger-full-access 由脚本显式设置）
set -a; . materials-quality/artifacts/harness-bench/opencode-bench.env; set +a
export STUDYUI_MODEL_CALL_BUDGET_SECONDS=600
export STUDYUI_TURN_BUDGET_SECONDS=900
.demo-venv/Scripts/python.exe materials-quality/scripts/evaluate_mattools.py \
  --split test20 --harnesses studyui,claude_code,codex,native_dsh \
  --repeats 2 --max-turns 32 \
  --output materials-quality/artifacts/harness-bench/mattools-test

# 评分层修复后重评分（无模型调用）
.demo-venv/Scripts/python.exe materials-quality/scripts/mattools_rescore.py \
  --base materials-quality/artifacts/harness-bench/mattools-test --reextract --write

# 汇总（任务级 CI、McNemar + Holm、失败分类、逐题表）
.demo-venv/Scripts/python.exe materials-quality/scripts/mattools_report.py \
  --base materials-quality/artifacts/harness-bench/mattools-test --details

# 盲审（抽样 + 两位独立评审 + κ）
.demo-venv/Scripts/python.exe materials-quality/scripts/mattools_blind_review.py sample \
  --base materials-quality/artifacts/harness-bench/mattools-test \
  --output /tmp/mattools-review/items.json
# 评审后将两个 verdict 文件交给 score 子命令
.demo-venv/Scripts/python.exe materials-quality/scripts/mattools_blind_review.py score \
  --key /tmp/mattools-review/items.key.json \
  --reviewer /tmp/mattools-review/reviewer-a.json \
  --reviewer /tmp/mattools-review/reviewer-b.json
```
