# ZCode 内核适配

这个插件在进程内加载固定版本的原生 ZCode 内核，并连接现有 WebUI。会话、模型、工具、审批、取消、上下文和持久化由 ZCode 负责。

不调用 ZCode CLI，不安装 ZCode 客户端，不把 ZCode 作为模型 provider。DSH 包只提供界面、事件展示契约和插件宿主。

## 入口

- `lib/index.js`：内核服务、模型目录、Agent 工厂和会话标题。
- `lib/kernel-manager.js`：原生生命周期和执行控制。
- `lib/ui-*.js`：会话、消息、终端、审批、任务和工作区界面适配。
- `lib/host-api.js`：内部材料服务桥和模型设置。

## 测试

在 Linux / WSL 完成项目部署后设置运行环境：

```sh
export STUDYUI_ZCODE_MANIFEST="$HOME/studyui-data/zcode/kernel-manifest.json"
export STUDYUI_ZCODE_ROOT="$HOME/studyui-data/zcode/source"
export STUDYUI_UI_MODULE_ROOT="$HOME/studyui-data/webui/node_modules"
node --test --test-concurrency=2 dsh-plugins/zcode-agent-loop/test/*.test.js
```

使用 manifest 中记录的 Node 版本。项目根目录需能解析部署后的 WebUI 依赖。集成测试使用真实内核和本地 HTTP 模型响应，不消耗外部模型额度；实际模型与浏览器验收另行记录。

完整架构见 [内核文档](../../docs/zcode-kernel.md)，部署见 [Linux / WSL 部署](../../docs/linux-deployment.md)。
