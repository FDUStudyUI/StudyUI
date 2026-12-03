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
  - 使用专用提示词，本轮不提供工具，Skill 预检保持 compact；
  - 要求单个自包含函数、非空 dict、全部键、逐属性 `try/except`、纯 Python 返回类型、
    库原生 `str()`/`Element`/完整化学式、原样复用导入路径；
  - 题目带 `[MASK]` 骨架时保留结构，只替换占位符；不确定 API 用 `getattr` 探测并准备回退；
  - 禁止 `if __name__ == "__main__"`、模块级 `print` 和示例调用。
- **输出清理**：`_sanitize_code_answer` 从最终代码块移除顶层 `__main__` 块和 `print`
  调用，即使模型忽略提示词，评测器也只会看到一个 dict。
- **回归测试**：`tests/test_agent_code_answer.py`（意图识别、清理、无工具、端到端）。

## 3. 后验复跑

同一模型路由、同一评分器、同一 test20 任务；只重跑 StudyUI。原始结果来自
`artifacts/harness-bench/mattools-test/`，新结果在 `artifacts/harness-bench/mattools-optimized*`。

### 3.1 含 `__main__` 失败的 5 题子集（2 次重复）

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
  本轮已在该子集跑完后补充“保留 `[MASK]` 骨架 / 多导入回退 / `getattr` 探测”规则，
  需要用后续复跑确认。

### 3.2 全量 test20（2 次重复）

全量后验复跑输出在 `artifacts/harness-bench/mattools-optimized-full/`，结果待补。
再次强调：这是后验结果，不是预注册的干净留出评估。

## 4. 解释与限制

1. **这不是原基准的替代结果。** 原预注册结果仍是 test20 上的 0.250；本轮修改看过
   失败样本，不能再用 test20 声称“泛化提升”。
2. **代码回答模式没有执行任意 Python。** 它只改进提示词与输出清理，不运行用户代码；
   因此无法发现 `group_defects` 这类运行时 API 错误。要缩小剩余差距，需要安全的
   代码执行/自验证能力（独立低权限沙箱），这属于产品安全决策，未在本轮引入。
3. **干净验证应使用未参与主分析的 21 道扩展题**（`mattools_split.json` 中 `test`
   减去 `test_subset_20`），或重新做一次新的划分。本轮尚未运行该集合。
4. **同一模型、同一路由、同一评分器**；子集对比中的差异主要来自提示词/输出契约，
   但仍包含模型采样方差（每格只有 2 次重复）。
