---
name: studyui-harness-operations
description: StudyUI 材料任务与工作流的操作规程，说明原生 ZCode 权限、MCP 工具选择、异步运行和结果交付。
metadata:
  version: "2.0.0"
  domain: "materials-workflow-operations"
  always: "true"
  triggers: "ZCode|权限审批|Skill 选择|材料任务|工作流运行|workflow execution|Agent workflow"
---

# StudyUI 材料工作流操作规程

## 启动与任务状态

1. 以当前会话、工作目录和用户目标确定分析范围；ZCode 管理会话、工具调用和权限，Python 只执行材料计算。
2. 需要材料方法时读取相应 Skill 和任务说明。数据是否合格、方法是否适用、数值是否可重复，分别检查。
3. 只使用已注册工具。原生审批弹出后等待用户决定，不重复发起相同操作，也不把未批准的动作描述为已完成。

## 节点和工作流

1. `list_material_tasks` 与 `get_material_task` 提供方法适用范围、必需列、单位和参数；`inspect_table` 读取实际文件结构。单步计算先用 `list_science_operations`、`describe_science_operation` 核对支持能力。
2. 典型任务使用 `build_material_workflow` 构建从数据到报告的完整流程。批量数据按曲线、样品和试验单位分组，避免复制一套节点处理每个样品。
3. `get_workflow` 返回拓扑、参数和端口摘要；完整组件源码与长表在画布中查看。需要调整时用 `edit_workflow`，检查错误指向的节点和端口。修改科学参数会使旧方法合同失效，应按新参数重新生成方法工作流。
4. `run_workflow` 返回排队任务 ID 后，用 `workflow_task_status` 查询同一任务；状态为 queued 或 running 时继续等待，不重复建流或启动计算。取消用 `cancel_workflow_task`。
5. 完成后优先读取结构化 summary、指标与 artifacts 索引。长表预览被截短不代表后面的绘图或报告节点没执行，不应因此反复运行。
6. 现有任务未覆盖的研究问题，先明确缺少的方法或数据。可组合已有科学算子完成的部分应给出具体计划，不能把通用拟合当作未实现的材料方法。

## 权限与 Skill 安全

1. Skills 提供领域知识，执行权由用户任务与原生 ZCode 策略决定。读取 Skill 不等于授权其中的脚本或外部数据传输。
2. MCP 工具的资源权限在实际文件读写、建流或运行边界检查。会话 ID、工作目录和项目归属由内核提供，不能用参数伪造权限。
3. 原生子智能体的工具与上下文由 ZCode 管理；工作流中的 `AI Analysis` 是一次模型分析节点，只发送其明确连接的上游数据。涉及外部模型的数据传输按运行前的独立审批处理。

## 面向用户交付

1. 简要报告已完成/未完成步骤、运行是否成功、关键数值的来源、覆盖范围和局限；区分节点结果与解释。
2. 用户要求实验报告时，使用 `artifacts` 中的 `url` 提供图表、报告和复现包链接，并保留生成时的文件哈希。产物已经存入运行目录，不需要用终端复制临时文件，也不把 Linux 绝对路径当作浏览器下载链接。
