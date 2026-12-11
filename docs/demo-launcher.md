# 安装、运行与排障

StudyUI 在 Linux 或 WSL 2 中运行，Windows 浏览器连接本机页面。完整部署步骤、镜像网络配置、数据位置和升级方法见 [Linux 与 WSL 部署](linux-deployment.md)。

## 常用命令

在项目目录执行：

```sh
./deploy.sh           # 安装环境并启动
./deploy.sh check     # 只读检查
./deploy.sh status    # 服务状态
./deploy.sh logs      # 服务日志
./deploy.sh stop      # 停止本项目启动的服务
./deploy.sh restart   # 重启
```

第一次安装需要联网。源码发布包与 Git checkout 使用相同部署方式，不包含离线 Python、Node 或 ZCode 运行时。

## 直接使用启动器

需要自行管理进程或使用现有 Python 3.10 环境时：

```sh
./start_demo.sh --setup-only
./start_demo.sh --init
./start_demo.sh --check
./start_demo.sh --runtime "$HOME/studyui-data" --port 8030
```

`--setup-only` 只安装依赖；`--init` 配置模型、端口、工作区和权限；`--check` 只读；正常启动后按 `Ctrl+C` 停止。使用 `deploy.sh` 管理后台服务时，请用 `deploy.sh stop` 停止。

已有依赖齐全的解释器可通过 `--python /path/to/bin/python` 使用，该参数不能与安装参数同时使用。所有参数以 `./start_demo.sh --help` 为准。

## 模型配置

在页面的“设置 → 模型管理”添加 API 地址、模型名和密钥，保存后测试连接。也可执行 `./start_demo.sh --init` 使用终端向导。没有模型配置时，可运行已保存的确定性材料工作流；Agent 对话需要可用模型。

密钥优先存系统凭据库；无 SecretService 的 WSL 使用权限为 `600` 的 `~/.config/studyui/studyui.env`。密钥不进入工作流 JSON、源码发布包或 Git。远程 API 地址使用 HTTPS，本机模型服务可使用回环 HTTP 地址。

## 常见问题

| 现象 | 处理方式 |
|---|---|
| Windows 直接运行失败 | 在 WSL 终端运行部署命令；浏览器仍使用 Windows 上的浏览器。 |
| 找不到 Python 3.10 | `./deploy.sh` 可用系统 Python 和 `python3-venv` 自举安装；已有解释器时设置 `STUDYUI_PYTHON`。 |
| ZCode 安装未完成 | 查看数据目录 `deploy/setup.log`，确认 GitHub、npm 和 nodejs.org 可访问，再次运行 `./deploy.sh`。 |
| 指定 Node 被拒绝 | 内核使用 Linux Node 24.14.0；不能使用 WSL PATH 中的 Windows `node.exe`。 |
| 8030 已占用 | 在 `studyui-deploy.conf` 中选择其他 `web_port`，再次启动。 |
| 页面可打开但对话失败 | 在模型管理中检查地址、模型名和密钥，并测试连接。 |
| 健康检查失败 | 查看 `deploy/service.log`。只有 `/studyui/api/health` 返回 `status=ok, engine=zcode` 才算就绪；普通 HTML 页面不能证明内核正常。 |
| 工作流引用不到原始文件 | 核对数据所在工作区和文件路径；Windows 旧绝对路径需要在复制后的工作流中改成 Linux 路径。 |
| `stop` 提示记录与进程不匹配 | 记录已过期或来自其他项目。核对服务来源；控制器不会根据旧 PID 结束其他程序。 |

升级程序不会自动移动、转换或删除原有工作流、会话数据库和运行环境。迁移旧安装时先备份并明确指定新运行目录，保留原始数据供核对。
