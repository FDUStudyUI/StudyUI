# StudyUI 执行架构

StudyUI 运行在 Linux / WSL2。浏览器保留原有聊天和画布交互，所有智能体执行由 ZCode 内核负责。ZCode 以进程内库接入，不注册成模型 provider，也不为每轮聊天启动命令行客户端。

```text
浏览器聊天、设置、材料表单、工作流画布
                  │
         Node UI 协议兼容层
                  │
     ZCode App / Runtime / Session
       │                      │
原生会话、消息、事件、权限    StudyUI MCP
上下文、审批、中断、持久化      │
                         Python 材料服务
                          科学节点与工作流
```

- ZCode 是会话和权限的唯一权威。UI 兼容层将原生事件转换为既有界面消息，并提供项目、按钮和调度接口。
- Python 负责确定性材料计算、数据接入、节点图校验、画布、方法检查、任务队列和复现包。它不处理聊天轮次，不创建第二套会话、审批或模型工具循环。
- 浏览器通过 Node 访问材料侧服务；服务间请求携带内部 token。Python 从 ZCode 查询当前会话的项目和工作目录，文件、工作流、外部数据传输等动作交回原生权限系统决定。
- 科学组件 `AI Analysis` 的单次模型请求保留为节点能力，模型配置与系统凭据读取也保留；它们不承担智能体内核职责。

原 Python `StudyUIAgent`、DSH SDK/headless 引擎、旧会话数据库服务与旧权限库已移除。现有工作流和原运行目录保留；此次切换不将旧聊天记录伪装成新的原生执行记录。

子智能体面板从原生 `readSubagents` 和 `readSubagentTranscript` 重建目录及历史，跟进和中断交给父任务所有者的 `SendMessage` 与取消接口。归档父会话会停止其子任务；归档后的会话不能从跟进按钮重新执行。动态 UI 插件只向原生工具注册表提供定义和处理函数，执行、权限与取消仍由 ZCode 管理。

当前固定版本的子智能体跟进接口只接收文字，图片和仪器文件应发到父会话后由其分派。跟进的排队或即时交付方式由原生子任务状态决定，WebUI 不另建子会话执行器。父会话的图片、文件与历史预览支持原生附件引用。

代码入口：

| 模块 | 职责 |
|---|---|
| `dsh-plugins/zcode-agent-loop/lib/kernel-manager.js` | 原生 ZCode App/会话管理 |
| `dsh-plugins/zcode-agent-loop/lib/host-api.js` | UI HTTP/事件协议与服务间入口 |
| `materials-quality/src/materials_quality/agent/server.py` | 轻量材料 API 和画布 |
| `materials-quality/src/materials_quality/agent/materials_service.py` | 材料文件、方法、工作流服务 |
| `materials-quality/src/materials_quality/agent/mcp_server.py` | 科学工具注册与调用 |

部署见 [Linux / WSL 部署](linux-deployment.md)，材料服务与测试边界见 [材料服务](material-service.md)，内核细节见 [ZCode 内核](zcode-kernel.md)。
