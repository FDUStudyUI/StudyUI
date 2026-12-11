# ZCode 内核替换：进度、问题与目标

## 目标

把 StudyUI 的 agent 循环（`dsh-agent-loop` 提供的 `agentLoop` 服务）替换为 ZCode 驱动的循环。DSH 只保留前端、cordis 插件系统、会话记录、工作区、审批和事件流；ZCode 负责执行。

明确不采用"LLM provider 借壳"路线：把 ZCode 注册成模型 provider 会让每轮对话启动一个 ZCode 进程，概念错位，工具执行与审批仍不在 DSH 的治理范围内。

## 当前进度

### 已完成

| 阶段 | 内容 | 验证 |
|---|---|---|
| 1 | 插件骨架：注册 `agentLoop` 服务、ZCode CLI 客户端（解析回复/会话/token 用量、超时终止）、单元测试 | `node --test` 9/9 |
| 2 | 单会话 MVP：`createAgent`/`resume` 准备并发布会话与 agent；`user/message` 事件驱动 ZCode turn，写 `assistant/message` 和 `turn/end` | DSH headless：`turn_start → text "ZCODE_OK" → turn_end completed` |
| 调研 | ZCode `app-server` 协议确认可用：`session/create`、`session/resume`、`session/send`、`session/events`、`session/stop`、`session/setModel`、`session/setThoughtLevel` 等方法齐全，可做事件流映射 | 协议探测 |

### 已否决

- **LLM provider 借壳**（曾尝试 `zcode-llm-adapter`）：官方运行时完整、WebUI 功能正常，但把 ZCode 当模型使用，概念错位；实测还出现 405（旧网关路由）与 `UNSUPPORTED_REASONING_EFFORT` 等适配问题。不作为方向，代码未提交。

## 当前问题（WebUI 功能瘫痪的根因）

在 WSL 实测中，禁用官方 `agent-loop` 并启用 ZCode 插件后，新建工作区等功能失效。逐项原因：

1. **会话投影缺失**：官方循环在 `Service.init` 注册 `modelSelection` 与 `inbox` 投影，插件未注册，模型选择/待处理消息面板无数据。
2. **Agent 对象不完整**：目前只有 `id`、`session`、`followup`、`whenIdle`；官方 Agent 还带 `options`、活动状态、dispatch 等，工作区/会话状态/权限 UI 依赖这些属性。
3. **会话活动标记缺失**：workspace 的会话活动（`turn` 类型）由官方循环在 turn 期间维护，插件未标记。
4. **工作区集成缺失**：workspace 服务依赖 agent/session 生命周期事件，插件只发了最小事件。
5. **审批/权限缺失**：ZCode 以 yolo 模式运行，没有 DSH 的一次性审批卡片与拒绝路径。
6. **工具行与流式输出缺失**：ZCode 内部工具不可见；需要 `app-server` 协议映射为 DSH 的 `tool/call`、`tool/result`、`assistant-stream` 事件。
7. **持久化与恢复**：`resume` 未回放已持久化的历史。
8. **依赖解析**：插件 `import '@deepseek-ai/dsh-*'` 需要 profile 提供合并的依赖树（运行时 `cordis` 在顶层，`dsh-llm` 等在 `dsh-base` 嵌套，当前需手工链接）。

## 目标与验收

ZCode 内核要"彻底可用"，验收标准是 DSH Web 的现有功能逐项恢复：

- 新建工作区、会话列表、模型选择、任务、审批、画布入口正常
- 对话由 ZCode 执行，回复写入会话事件
- 工具调用以 DSH 事件呈现（阶段 3b）
- 未实现项在 UI/文档中明确说明，不假装完成

## 阶段计划

| 阶段 | 内容 |
|---|---|
| 3a | 补齐运行时契约：注册 `modelSelection`/`inbox` 投影；补 `agent.options`、活动标记、dispatch；接入 workspace 生命周期 |
| 3b | 用 ZCode `app-server` 协议映射工具调用、流式增量、会话事件 |
| 3c | 定义审批语义（DSH 审批卡片或明确记录为不支持） |
| 4 | 清理旧 Python 内核的运行时 fallback 与旧 UI 入口 |

## 启用方式（profile）

```yaml
- id: agent-loop
  disabled: true
- insert:
    - id: zcode-agent-loop
      name: zcode-agent-loop
      config:
        bin: <node>
        binArgs: [<zcode.cjs>]
        env: { ... ZCode provider 环境 ... }
        timeoutMs: 300000
        model: deepseek-v4.1-flash
```

回退：删除补丁块，重新启用 `agent-loop`。

## 如何判断当前内核

| 方法 | DSH 内核 | ZCode 内核 |
|---|---|---|
| profile 配置 | 无 `zcode-agent-loop` | 有 `agent-loop disabled` + `zcode-agent-loop` |
| 进程 | 无 `zcode.cjs` | turn 期间有 `zcode.cjs` 子进程 |
| 界面 | 有工具行/审批/流式 | 当前只有最终回复（阶段 3b 前） |

## 风险

- 契约与 DSH 版本绑定，需要跟随升级。
- ZCode `app-server` 协议没有正式文档，事件 schema 需要逆向与实测。
- 工作量按周计，3a 是恢复 WebUI 功能的必要前提。
