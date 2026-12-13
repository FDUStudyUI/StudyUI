# Python 材料服务与 MCP

Python 是科学执行服务，ZCode 是智能体内核。材料服务复用现有节点、工作流 JSON、科学方法卡、数据来源记录、检查点和结果复现包，不保存聊天历史或审批规则。

## 服务间协议

Node 为每个 MCP 进程注入 `STUDYUI_KERNEL_SESSION_ID`，并为 Node 与 Python 配置 `STUDYUI_KERNEL_URL`、`STUDYUI_KERNEL_TOKEN`。token 只用于本机服务间认证，不下发给浏览器。

| 请求 | 结果 |
|---|---|
| `GET /studyui/kernel/sessions/{id}/context` | 当前 session_id、project_id、cwd、原生权限模式 |
| `POST /studyui/kernel/authorize` | `allow`、`deny` 或 `approval_required`，可包含 approval_id |
| `POST /studyui/kernel/evaluate` | 原生运行的状态、消息、workflow_ids、tool_calls、usage |

材料服务只接受 loopback 内核地址。涉及文件、工作流或知识变更时，先查询原生上下文并请求授权。客户端 JSON 的 cwd、权限声明以及 `external_data_approved` 不能替代内核决定。会话与文件的授权测试既覆盖拒绝，也覆盖未决审批不会产生副作用。

人工在画布中创建、编辑、复制、导入、删除和恢复工作流时，不再申请一次 AI 审批；这些请求仍检查项目归属和并发版本，其他会话的项目及过期版本不能被覆盖。文件上传、实际运行和智能体调用材料服务仍沿用各自的原生授权流程。

Python `/api` 与 `/canvas` 由 Node 代理并加内部 bearer。浏览器画布入口为 `/studyui/canvas/flow/{id}?studyui_session_id={session_id}`，代理携带 `X-StudyUI-Session`；工作流仍使用原 UUID JSON 文件和版本冲突检测。启动器等待 Node `/studyui/api/health` 同时返回 `status=ok`、`engine=zcode` 后打开界面。

## 主要功能

- 表格预览、列类型、缺失率、前 20 行及数据哈希；上传以内容哈希保存，避免覆盖同名原文件。
- 材料任务参数检查、确定性建流、节点图编辑、真实仪器案例与演示流程。
- 原生 LFX 节点执行、检查点复用、协作取消、结构化结果、图表和可复现运行包。
- 知识补丁与回滚继续执行科学回归检查，应用决定交给 ZCode 审批。

MCP 的 `build_material_workflow` 接受材料方法参数，生成并保存可编辑工作流；`edit_workflow` 接受节点配置和连线动作，经过组件、端口与 DAG 校验后保存。普通使用仍以界面的下拉、勾选和数值输入为主，MCP 参数由智能体填写。

目录查询按实际行为声明只读。文件写入、工作流构建与运行在明确的资源边界请求原生授权；MCP 等待同一条审批完成，不把“等待批准”当作工具失败交给模型重试。取消会话同时结束审批等待。固定的 StudyUI MCP 入口通过 SDK 工具注册适配保留这一个审批边界，其他 MCP 服务沿用 ZCode 的原生策略。

`run_workflow` 在排队前校验会话、项目、工作流版本与源文件并完成授权，队列执行已批准的不可变参数。执行前再次验证工作流版本，避免批准后改图。查询和取消任务必须来自同一会话。返回结果先收集全部节点的状态、指标和产物路径，再截短长表；图表与报告索引不会因为前面的数据表过长而消失。模型读取 `get_workflow` 得到完整拓扑、参数和端口摘要，组件源码和内嵌长表由画布提供。

声明的运行产物在返回前保存到工作流 `.runs` 目录；复现包中已有的图表按哈希复用。`artifacts[].url` 是可直接打开的浏览器链接。下载端点只接受运行 ID 和产物 ID，校验原生会话、项目与生成时的哈希，不接受任意文件路径。临时绘图目录清理后，已交付的图表仍可读取。

节点参数或连线改变后，`studyui_protocol` 标记 `invalidated`，其 `previous` 保存原方法合同。运行提示重新生成方法工作流，不再使用旧参数做方法检查。只移动节点位置不影响合同。临时运行参数也不能绕过合同检查。

## 验证入口

在 WSL 项目目录执行：

```bash
.demo-venv/bin/python -m pytest materials-quality/tests/test_materials_service.py materials-quality/tests/test_material_workbench.py materials-quality/tests/test_mcp_server.py materials-quality/tests/test_workflow_jobs.py -q
```

以上覆盖服务间真实 HTTP 传输、鉴权、未决审批、项目边界、构建和编辑、真实 XRD 执行、回放哈希、队列取消与退出。原生内核事件、聊天、审批 UI、调度和持久化由 Node 测试覆盖，不能用材料单元测试代替。
