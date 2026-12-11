# zcode-agent-loop

DSH 的 `agentLoop` 服务实现，用 ZCode 的 agent 循环替代 `dsh-agent-loop`。当前是阶段 2（单会话 MVP）：工厂会准备 DSH 会话、注册 agent，并把 `user/message` 事件桥接到 ZCode 的一次 turn，回复写成 `assistant/message` 和 `turn/end`。工具调用、流式增量和审批尚未投影（阶段 3）。

## 结构

- `lib/zcode-client.js`：调用 ZCode CLI（`--prompt --json`），解析回复、会话 ID 和 token 用量；支持超时终止。可独立测试。
- `lib/index.js`：cordis 插件，实现 `agentLoop`（`AgentFactory`）：`create` / `createAgent` / `resume`，会话事件桥与 turn 生命周期。
- `test/zcode-client.test.js`：用假 CLI 测试解析、文本提取、退出码、超时和参数校验。

## 限制

- 只有最终回复进入会话；ZCode 内部执行的工具不会出现在 DSH 的工具行里。
- 没有 DSH 的一次性审批；ZCode 以 yolo 模式运行。
- 恢复（`resume`）会准备一个空会话，不回放持久化历史。

## 测试

```sh
cd dsh-plugins/zcode-agent-loop
node --test test/zcode-client.test.js
```

## 启用

在 DSH profile 的 `cordis.patch.yml` 中先禁用官方循环，再插入本插件：

```yaml
- id: agent-loop
  disabled: true
- insert:
    - id: zcode-agent-loop
      name: 'zcode-agent-loop'
      config:
        bin: zcode
        timeoutMs: 900000
        model: deepseek-v4.1-flash
```

同一时间只能有一个服务提供者，未禁用 `agent-loop` 就启用本插件会冲突。回退时删除补丁并重新启用 `agent-loop`。
