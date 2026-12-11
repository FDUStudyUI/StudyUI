# zcode-agent-loop

DSH 的 `agentLoop` 服务骨架，用 ZCode 的 agent 循环替代 `dsh-agent-loop`。当前是阶段 1：服务名、注入和 CLI 客户端已就位，会话契约（turn、工具事件、审批）尚未接入。

## 结构

- `lib/zcode-client.js`：调用 ZCode CLI（`--prompt --json`），解析回复、会话 ID 和 token 用量；支持超时终止。可独立测试。
- `lib/index.js`：cordis 插件。注册 `agentLoop` 服务；未接入的方法抛出 `ZCODE_AGENT_LOOP_NOT_WIRED`。
- `test/zcode-client.test.js`：用假 CLI 测试解析、退出码、超时和参数校验。

## 测试

```sh
cd dsh-plugins/zcode-agent-loop
node --test test/zcode-client.test.js
```

## 启用（仅阶段 2 之后）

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
```

同一时间只能有一个服务提供者，未禁用 `agent-loop` 就启用本插件会冲突。
