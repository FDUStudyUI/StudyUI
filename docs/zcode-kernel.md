# ZCode 内核与 WebUI

StudyUI 使用 ZCode 原生内核运行 Agent，保留 DSH 的浏览器界面和 Cordis 插件宿主。材料计算由 Python 和 lfx 执行。ZCode 直接在 Node 进程内运行，不需要它的客户端，也不作为模型 provider。

## 职责与数据

| 内容 | 权威来源 |
|---|---|
| 会话、消息、模型轮次、工具执行 | 原生 ZCodeApp 与 SQLite 存储 |
| 权限、审批、中断、上下文压缩 | 原生内核和 permission broker |
| 消息卡片、模型菜单、工具行、用量 | 原生事件的 WebUI 投影 |
| 文件变化、终端、后台任务、定时任务 | 原生服务与 UI 适配层 |
| 材料方法、工作流、科学节点 | Python 材料服务与 lfx |
| 模型配置 | 原生 registry，运行目录 zcode/models.json（权限 600） |

`zcode/storage/` 保存原生会话、事件与附件；`webui-home/` 保存界面配置和展示缓存。科研工作区与运行状态分开。Python 通过内部鉴权接口读取原生会话与项目归属，不再维护聊天循环或独立审批队列。

## 代码入口

- `dsh-plugins/zcode-agent-loop/lib/kernel-manager.js`：原生应用、会话、事件与工具入口。
- `ui-agent.js`、`ui-projection.js`、`ui-persistence.js`：消息、流式显示、历史和恢复。
- `ui-controls.js`、`ui-user-questions.js`：模型、模式、审批、用户问题与上下文控制。
- `ui-terminal.js`、`ui-jobs.js`、`ui-schedule.js`：终端、后台和定时任务。
- `ui-workspace.js`、`ui-mcp.js`：工作目录、文件变化和 MCP 管理。
- `host-api.js`：健康检查、模型配置、内部会话接口。
- `materials-quality/src/materials_quality/agent/dsh_web.py`：装配 UI 插件及原生内核。
- `materials_service.py`、`mcp_server.py`：材料业务与科学工具。

文件名中的 dsh 表示界面集成。运行配置不加载旧 DSH Agent 循环、工具执行器、权限执行器或 Python Harness。

## 部署

支持 Linux / WSL 2。Windows 浏览器通过 WSL 镜像网络访问 localhost，无需手工映射。见 [部署说明](linux-deployment.md)。

```sh
./deploy.sh
./deploy.sh check
```

安装固定 ZCode 源码 revision 和 Node 工具链，构建可导入模块。`kernel-manifest.json` 记录源码 SHA、模块 SHA-256 和工具链版本。正常启动复用健康的安装。

WebUI 固定版本由 `scripts/patch_webui_async.mjs` 精确适配异步控制器；版本或目标片段不匹配时安装失败，升级时重新检查接口。

## 验证方法

1. 材料计算测试检查数值、方法约束、单位、来源和工作流结果，不代表 Agent 建流成功率。
2. 原生内核集成测试加载真实 ZCode 模块，通过可控 HTTP 模型响应检查工具、审批、取消、恢复及 UI 契约。
3. 真实模型和浏览器验收实际点击控件、执行材料任务，记录模型、输入与结果；模拟响应不能替代这层验证。

内核测试需设置 `STUDYUI_ZCODE_MANIFEST`、`STUDYUI_UI_MODULE_ROOT`，定时测试另需 `STUDYUI_ZCODE_ROOT`。没有提供真实内核而跳过的测试不能计为通过。

```sh
node --test --test-concurrency=2 dsh-plugins/zcode-agent-loop/test/*.test.js
cd materials-quality
python -m pytest -q
```

## 兼容性

升级不要求删除旧工作流和运行目录。原 Python Harness 聊天数据库保留原样；新会话使用原生 ZCode 存储，不把旧聊天伪装成原生历史。工作流作为独立资产继续使用。

材料工作流只能执行登记节点；原生 Agent 另有文件与终端能力，受 ZCode 权限模式控制。适配层仅提供原生内核支持的模式和操作。历史评测成绩不能作为迁移后的成绩。
