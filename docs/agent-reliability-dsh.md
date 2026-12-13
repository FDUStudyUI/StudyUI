# 执行可靠性与内核迁移

当前版本只使用 ZCode 内核。原 DSH SDK、DSH headless 和 Python Harness 的自动选择与回退路径均已删除；旧的 `legacy`、`dsh`、`dsh-sdk` 引擎配置不再是可运行选项。

浏览器保留既有界面，执行状态来自原生 ZCode 事件。会话、消息、权限、审批、上下文、中断和持久化由同一内核管理。Python 材料任务队列只管理确定性科学计算，不另建聊天任务状态机。

材料计算的失败、取消、方法不适用和审批未决分别返回明确状态。任务队列在服务退出时取消未完成作业并释放线程。节点配置发生变化时，旧方法合同失效并保留追溯记录；重新生成方法工作流后才能继续受合同约束的运行。

验证分三层：原生内核及 UI 协议测试、材料 API/工作流计算测试、真实模型与浏览器验收。测试服务器或确定性协议构建通过，只能证明对应接口或数值行为；真实智能体成功率以实际 ZCode 会话运行记录计算。

参见 [当前架构](agent-harness.md)、[材料服务](material-service.md)、[Linux / WSL 部署](linux-deployment.md)与[评测](../materials-quality/docs/harness-evaluation.md)。
