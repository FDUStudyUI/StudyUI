# 脚本索引

全部从 `materials-quality/` 目录运行：`../.demo-venv/Scripts/python.exe -m scripts.<名称>`。
CI（`.github/workflows/materials-quality.yml`）按固定顺序调用其中一部分；带 `--check` /
`--verify` 的是生成物 drift 守卫，改动 builder 或目录后必须跑。

## 构建与生成（`build_*`）

| 脚本 | 用途 |
|---|---|
| `build_science_components` | 生成原生 Component 源码（`components/`，禁止手改）；`--check` 验证无 drift |
| `build_science_examples` | 重建并执行九份连线科学示例；`--verify` = 重建+执行（会原地覆写） |
| `build_example` | 用原生运行时的图序列化器生成可导入 UI 流程 |
| `build_form_examples` | 浏览器验收用的小型 FORM 图（真实上传） |
| `build_batch_examples` | 批量分析示例与二十文件上传模板 |
| `build_demo_examples` | 五份原生参考图（不改动打包原始数据） |
| `build_mechanics` | 自包含合成拉伸数据审计流程 |
| `build_expansion_examples` | 样本拼接、校准与新分析的课程示例 |
| `build_paper_examples` | 源数据方法、预测与本地修复的绘图示例 |
| `build_reliability_examples` | 候选规则、独立单位与失败案例的合成示例 |
| `build_research_examples` | 八曲线特征/统计与谱带示例 |
| `build_skill_examples` | 三节点 Skill 课程示例 |
| `build_dna_origami_nanogaps` | DNA 折纸纳米间隙论文数据的自包含流程 |
| `build_matos_catalog` | 从只读 MatOS checkout 生成 MatOS 工具目录 |
| `build_requirements_matrix` | 逐条需求与实现/证据的映射表 |

## 评测与基准（`evaluate_*` / `run_*` / `mattools_*`）

无模型/离线评测（CI 调用）：

| 脚本 | 用途 |
|---|---|
| `evaluate_agent_boundaries` | 确定性 agent 边界（无网络、无模型账号） |
| `evaluate_agent_stability` | 材料流程经 Agent 构建并对解析数据执行 |
| `evaluate_demo_references` | 五份参考图的独立原始数据检查 |
| `evaluate_design` | 独立生成的设计仿真与真实统计抽取 |
| `evaluate_material_instruments` | 流程构建、方法契约、冷回放与数值检查分离 |
| `evaluate_materials_suite` | 解耦真实仪器评测套件的 CLI 入口 |
| `evaluate_paper_methods` | 固定判定测试与可选积分参考 |
| `evaluate_reliability` | 冻结的独立解析评测（不覆盖输出目录） |

外部 harness 基准（DeepSeek Flash 路由，见 `docs/matos-alignment-benchmark-results.md`）：

| 脚本 | 用途 |
|---|---|
| `evaluate_harnesses` | 跨 harness 评测主驱动（最大，含各适配层） |
| `evaluate_mattools` | MatTools 基准驱动（`--resume` 支持） |
| `run_mattools_parallel` | MatTools 并行驱动（统一 skill bundle、受限并行） |
| `mattools_score_one` | 单个 MatTools 提交的官方语义评分 |
| `mattools_rescore` | 用当前评分语义对已提取提交重评分 |
| `mattools_report` | MatTools 汇总（任务级 bootstrap CI、配对检验） |
| `mattools_blind_review` | 预注册盲审抽样与 Cohen's κ |
| `run_rcb_bench` | ResearchClawBench 多 harness 驱动（`--resume` 支持） |
| `run_rcb_agent` | 单个 RCB agent 包装器 |
| `prepare_common_skills` | 向各基准工作区安装同一份 skill bundle |
| `merge_harness_runs` | 合并多个 harness-bench 输出目录 |
| `profile_harness_tokens` | 首请求输入构成剖析（无模型调用） |

## 浏览器验收（`ui_*`）

通过真实 Playwright 浏览器驱动 StudyUI UI（慢，需 `ui-test` extra）：

`ui_acceptance`（上传/画布运行/产物复制）、`ui_science_acceptance`（九份科学流程）、
`ui_forms_acceptance`（原生科学表单）、`ui_batch_acceptance`（批量多上传）、
`ui_research_acceptance`（八曲线统计）、`ui_material_task_acceptance`（真实仪器示例）、
`ui_demo_reference_acceptance`（五个演示）、`ui_expansion_acceptance`（扩展课程）、
`ui_paper_acceptance`（证据引导工作流）、`ui_reliability_acceptance`（V2 课程）、
`ui_skill_acceptance`（Skill 控件与报告渲染）。

## 独立工具

| 脚本 | 用途 |
|---|---|
| `run_example` | 重新导入并执行序列化示例（CI 调用） |
| `verify_install` | 校验 wheel 资产、原生发现与内置质量/演示流程 |
| `validate_nasa_battery` | 复现 NASA PCoE B0005 放电容量并独立核查保持率 |
| `render_paper_gallery` | 复现六例独立合成示例与出版级 QA 产物 |
| `qa_paper_gallery` | 审计图值、导出尺寸、字体与灰度校样 |
| `migrate_flow_ui` | 旧 LFX JSON 迁移到原生控件（不覆盖任一文件） |
