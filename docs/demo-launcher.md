# 安装、运行与排障

`beta-demo` Windows x64 便携包已内置 Python 和全部依赖，解压后直接运行 `start_demo.bat`，无需 `--setup`。本文的 `--setup` 步骤适用于从源码运行。

## 环境要求

当前启动器以 Python 3.10 验收。Windows 需要 Python Launcher (`py`) 或 `python` 命令；macOS/Linux 需要 `python3.10`，或恰好为 3.10 的 `python3`。依赖安装使用专用 `.demo-venv`，首次安装需联网下载 LFX、画布资源和科学计算包。

Linux 安装 Python 3.10：

- Ubuntu 22.04：`sudo apt update && sudo apt install python3.10 python3.10-venv`
- Ubuntu 24.04+：默认源没有 3.10，可用 `uv python install 3.10`，然后 `export STUDYUI_PYTHON="$(uv python find 3.10)"`；或使用 deadsnakes/pyenv
- Fedora/RHEL：`sudo dnf install python3.10`
- 通用：`pyenv install 3.10.22 && pyenv local 3.10.22`

不要把启动器本身用 `sudo` 运行：`.demo-venv` 会变成 root 所有，之后普通用户无法更新。若没有权限写 `/opt`，请把仓库放到用户可写目录，或先修正目录所有者。

环境配置随源码维护：仓库根目录 `.python-version` 记录本机验收版本 3.10.22；组件包的 `pyproject.toml` 声明依赖范围，`requirements.lock` 保存跨平台解析结果，`requirements-tested-py310.txt` 和 `requirements-ui-tested-py310.txt` 保存 Python 3.10 验收快照。后者包含完整画布和科学计算环境。启动器仍根据 `pyproject.toml` 在专用 `.demo-venv` 中安装，锁文件用于复现已验收依赖与审查升级差异。更新依赖时应同步刷新相应锁文件并运行测试。

服务只监听本机回环地址：StudyUI 主界面默认 `http://127.0.0.1:8030`，工作流画布通过同一服务的 `/canvas/` 提供。只需确保一个端口空闲。

## 一键部署（Linux/macOS 推荐）

从源码运行不需要先手动安装 Python 3.10：

```sh
git clone https://github.com/FDUStudyUI/StudyUI.git
cd StudyUI
chmod +x deploy.sh
./deploy.sh
```

`deploy.sh` 按 MatOS 的部署方式工作：读取 `studyui-deploy.conf`，检查机器，缺少 Python 3.10 时用 uv 准备到用户目录，创建 `.demo-venv`、安装依赖、运行配置引导，然后启动并检查健康状态。不会使用 sudo，也不需要下载预构建的大包。

```sh
./deploy.sh init       # 只写配置
./deploy.sh check      # 只读检查
./deploy.sh            # 安装/配置（如需要），然后启动
./deploy.sh status     # 运行状态
./deploy.sh logs       # 日志
./deploy.sh stop       # 停止
./deploy.sh restart    # 重启
```

`studyui-deploy.conf` 保存数据目录、端口、工具链目录和 npm 镜像，不保存 API Key。按 MatOS 的做法，默认数据目录是 `~/studyui-data`，工具链是 `~/.local/share/studyui/toolchain`，升级或重装程序不会动它们；需要完全自包含时把 `state_dir` 改成 `./runtime`，但删除程序目录会一起丢数据。部署日志在数据目录的 `deploy/` 下。

## 首次安装

Windows，在仓库根目录：

```powershell
.\start_demo.bat --setup
```

macOS/Linux：

```sh
sh ./start_demo.sh --setup
```

启动器只向仓库的 `.demo-venv` 安装 `materials-quality[canvas,science,instruments,dsh-sdk]`。没有安装成功时，检查终端中的错误信息，修复网络或系统依赖后重试；服务启动失败时查看 `.demo-runtime/logs/studyui-server.log`。画布前端（workbench-ui）在首次启动时准备：安装了 langflow-base 时从其前端资源重新拷贝并打 StudyUI 补丁，否则复用已有的 runtime 拷贝。补丁包括工作流运行桥和画布交互策略（`scripts/assets/canvas_policy.html`）。画布的单节点运行由前端直接调用 `/api/v2/workflows`，由 StudyUI 校验实时画布并执行；交互策略只移除不适用本地的 lfx 入口（Freeze、云分享项）和导出对话框中的 API 密钥选项。

## 首次配置

安装完成后，先运行一次交互式配置：

Windows：

```powershell
.\start_demo.bat --init
```

macOS/Linux：

```sh
sh ./start_demo.sh --init
```

向导会依次询问：

- 模型配置名称
- API 地址（远程必须是 HTTPS；默认 `https://api.deepseek.com`）
- 模型名（默认 `deepseek-flash`）
- API Key（输入不显示；优先保存到系统凭据库；没有 SecretService 时写入权限 600 的 `~/.config/studyui/studyui.env`，不写入配置文件）
- Agent 工作区目录
- DSH Web 端口和内部后端端口
- 权限档位（默认 `project_collaboration`；`full_access` 仅用于受控基准）

权限档位写入 StudyUI 设置，供旧界面/画布与插件权限判断使用；DSH Web 的会话权限仍可在 Web 界面内单独切换。

配置结果：

- `.demo-runtime/studyui-settings.json`：模型配置、活动模型和权限档位
- `.demo-runtime/studyui-demo.json`：端口、工作区和权限档位（不含密钥）
- 系统凭据库：API Key；没有 SecretService 时使用权限 600 的 `~/.config/studyui/studyui.env`

`--init` 只写配置，不启动服务。之后再运行 `start_demo.bat` / `start_demo.sh`，启动器会读取 `studyui-demo.json` 中的端口和工作区，并让 DSH Web 使用刚保存的模型。若已有密钥，API Key 提示处直接回车即可保留。

## 正常启动与停止

Windows：

```powershell
.\start_demo.bat
```

macOS/Linux：

```sh
sh ./start_demo.sh
```

浏览器打开 `http://127.0.0.1:8030`，在 StudyUI 左侧进入“工作流画布”。启动终端显示 `StudyUI and workflow canvas ready` 后，保持终端开启；在该窗口按 `Ctrl+C` 停止服务。启动器只停止自己创建的进程，不接管同端口的既有服务。

## 检查环境

Windows：

```powershell
.\start_demo.bat --check
```

macOS/Linux：

```sh
sh ./start_demo.sh --check
```

检查模式只读取 Python 版本、依赖和端口，不建目录、不安装包、不启动服务、不导入或修改工作流。`required_missing` 表示启动阻断项；`optional_missing` 表示 h5py、netCDF4 或 zarr 等可选仪器数据能力缺少依赖。

## 配置模型

启动后，在 StudyUI 右上角进入“设置 → 模型管理”，填写名称、API 地址、模型名和密钥，点击“保存模型”，再点“测试连接”。DeepSeek 可使用 `https://api.deepseek.com` 和 `deepseek-flash`。API 密钥保存到 Windows Credential Manager 或系统凭据库，不写入工作流文件、SQLite 会话库或 Git；可以留空以继续使用该配置中已保存的密钥。对外部模型服务的聊天和经过审批的 AI 分析会把相应消息/数据发送给该服务。

可保存多个配置并切换。远程模型地址必须使用 HTTPS；HTTP 仅允许 `localhost`、`127.0.0.1` 或 `::1`。

## 数据位置

- 根目录 `workflows/`：每个项目工作流一个 JSON 文件；版本快照在 `.history/`，删除流程进入 `.trash/`。
- 根目录 `workspace.json`：项目和排序信息。
- `.demo-runtime/agent.sqlite3`：StudyUI 会话、审批与调用审计。
- `.demo-runtime/studyui-settings.json`：非密钥模型配置和权限设置。
- 系统凭据库：模型 API 密钥。
- `.demo-runtime/skills/`：用户导入的 Skills、哈希信任状态与旧版本副本。

启动器只会在 `workflows/` 没有 JSON 工作流时初始化仓库示例，不覆盖现有流程。当前示例 DNA Origami 工作流从论文公开的 Figure 3 CSV 源数据生成，保留逐文件 SHA-256 校验。根目录本机工作流和工作区均为运行数据，默认不会提交。

## 常见问题

| 现象 | 处理方式 |
|---|---|
| 找不到 Python 3.10 | 安装 Python 3.10，并确认 `py -3.10`（Windows）或 `python3.10`（macOS/Linux）可用。 |
| `required_missing` 非空 | 在仓库根目录执行 `--setup`；若依赖安装中断，处理网络或编译依赖后重试。 |
| `optional_missing` 非空 | 仅在需要相应仪器数组格式时执行 `--setup` 更新环境；普通科研示例不受影响。 |
| 8030 已占用 | 选择空闲端口，例如 `--port 7886`。启动器不会复用或终止该端口现有服务。 |
| StudyUI 界面打开但模型不可用 | 检查设置中的 API 地址、模型名与凭据，然后使用“测试连接”；远端地址必须 HTTPS。 |
| 含脚本 Skill 无法运行 | 选择“审核后沙箱 Skill”，对当前版本进行信任审批，并确保 Docker 已安装、镜像已预拉取。无 Docker 时会拒绝执行。 |
| 内部画布打不开或工作流报错 | 查看 `.demo-runtime/logs/studyui-server.log`；确认工作流节点都来自已安装 StudyUI 组件，并检查项目归属与输入文件路径。 |

## 其他启动选项

启动器默认目录均按仓库路径解析。可以更换运行目录和端口：

```powershell
.\start_demo.bat --runtime "D:\StudyUI运行数据" --port 7886
```

已有依赖齐全的 Python 3.10 环境可只读运行：

```powershell
.\start_demo.bat --python "D:\Python310\python.exe"
```

此模式不会向外部解释器安装依赖；不能与 `--setup` 同时使用。启动参数和检查退出码见 `scripts/start_demo.py --help`。
