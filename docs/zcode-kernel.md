# ZCode 内核替换

## 目标

把 StudyUI 的 DSH agent 循环（`dsh-agent-loop` 提供的 `agentLoop` 服务）替换为 ZCode 驱动的循环，保留 DSH Web 前端和 cordis 插件系统。

## 替换点

DSH profile（`studyui-web`）的 `cordis.patch.yml`：

```yaml
- id: agent-loop
  disabled: true
- insert:
    - id: zcode-agent-loop
      name: 'zcode-agent-loop'
```

`agentLoop` 是单服务名，禁用官方插件后才能由 `zcode-agent-loop` 注册同名服务。

## DSH 契约

`dsh-agent-loop` 的 `AgentLoop` 注册 `agentLoop` 服务，注入 `agents`、`sessions`、`llm`、`tools`、`systemPrompt`、`sessionProjections`。会话事件包括：

| 事件 | 用途 |
|---|---|
| `user/message` | 用户输入 |
| `turn/start`、`turn/end` | 回合边界 |
| `assistant/message` | 最终回复 |
| `assistant/attempt`、`assistant-stream` | 流式增量 |
| `agent/status`、`agent/error` | 状态与错误 |

UI 依赖这些事件渲染消息、工具行和状态。替换插件必须按同一语义写入会话。

## 阶段

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 插件骨架：服务注册、注入、ZCode CLI 客户端、单元测试 | 已完成 |
| 2 | 单会话 MVP：`createAgent` 准备会话并注册 agent；`user/message` 调 ZCode，写 `assistant/message` 与 `turn/end` | 本 PR |
| 3 | 事件映射：用 ZCode `app-server` 协议映射工具调用、流式增量；定义审批策略 | 待做 |
| 4 | 删除旧内核与旧 UI 入口：先移除运行时 fallback，再处理测试依赖 | 待做 |

## 风险

- DSH 的 agent 契约与版本绑定，插件需要跟随 DSH 升级。
- ZCode CLI 只给最终回复；工具调用和中间步骤需要 `app-server` 协议，阶段 3 才能显示。
- ZCode 默认 yolo 模式，没有 DSH 的一次性审批；阶段 3 需要决定审批语义或明确放弃。
- 回退路径：保留官方 `agent-loop` 插件，删除 profile 补丁即可恢复。

## 验收

- 阶段 1：`node --test test/` 通过；插件在 DSH 中加载但不改变默认行为（未启用）。
- 阶段 2：单会话中用户消息得到 ZCode 回复，`assistant/message` 和 `turn/end` 出现在会话事件里。
- 阶段 3：DSH Web 能看到工具行与流式输出，或明确记录不支持的能力。
