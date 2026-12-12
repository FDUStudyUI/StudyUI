# Linux 与 WSL 部署

StudyUI 使用 ZCode 内核和保留的 WebUI，运行目标为 Linux。Windows 主机使用 WSL 2，并在 Windows 浏览器访问页面。

## WSL 与 Windows 浏览器

在 Windows 的 `%UserProfile%\.wslconfig` 中合并以下配置；已有其他配置时保留原内容：

```ini
[wsl2]
networkingMode=mirrored
```

关闭 WSL 中正在运行的任务后，执行 `wsl --shutdown`，再打开 WSL 终端使配置生效。服务与浏览器通过 `http://127.0.0.1:8030` 连接，不需要查找 WSL IP、配置 `portproxy` 或设置手工端口转发。镜像网络要求支持该功能的 Windows 11 和 WSL 版本，参见 [Microsoft WSL 网络文档](https://learn.microsoft.com/windows/wsl/networking#mirrored-mode-networking)。

建议把源码和运行数据放在 WSL 的 Linux 文件系统，如 `~/projects/StudyUI` 和 `~/studyui-data`，避免在 `/mnt/c`、`/mnt/d` 中安装大量 Node/Python 依赖。原有 Windows 项目、环境和会话保留原位；复制研究数据后检查工作流中的绝对路径。

## 一键部署

在普通用户的 WSL/Linux 终端执行：

```sh
mkdir -p ~/projects
cd ~/projects
git clone https://github.com/FDUStudyUI/StudyUI.git
cd StudyUI
chmod +x deploy.sh start_demo.sh
./deploy.sh
```

基础工具需要 `git`、`python3`、`python3-venv`、`tar`、`make`、`g++`、中文绘图字体和可访问的软件源。Ubuntu 可先执行 `sudo apt install git python3-venv build-essential fontconfig fonts-noto-cjk fonts-wqy-zenhei`。部署控制器优先使用已有 Python 3.10；缺少时通过系统 Python 创建私有自举环境，安装固定 uv **0.13.14**，再准备 Python 3.10。`check` 仅检查这些能力，不执行安装。不要用 `sudo` 启动 StudyUI。

部署会创建项目专用 `.demo-venv`，安装材料计算与画布依赖，构建固定版本的 ZCode 内核，启动服务并等待健康检查通过。首次安装需要访问 GitHub、Python 包源、npm 和 nodejs.org。之后访问终端显示的本机地址；需要登录令牌时使用终端给出的完整链接。

部署设置在 `studyui-deploy.conf`：

| 设置 | 默认值 | 用途 |
|---|---|---|
| `state_dir` | `~/studyui-data` | 服务运行数据、日志和内核安装目录 |
| `web_port` | `8030` | 浏览器访问端口 |
| `backend_port` | `0` | 自动选择内部回环端口 |
| `toolchain_dir` | `~/.local/share/studyui/toolchain` | 私有 Node、pnpm 工具链 |
| `npm_registry` | 空 | 可选 npm 镜像 |

`./deploy.sh init` 生成部署配置，`./deploy.sh check` 只读检查，`./deploy.sh doctor` 诊断环境与端口，`--reinstall` 重建私有 Python 环境，`--offline-check` 跳过网络探测。模型密钥单独通过页面模型管理或 `./start_demo.sh --init` 配置，不写入部署配置。

## ZCode 内核安装

内核来源固定为 [zai-org/ZCode](https://github.com/zai-org/ZCode/tree/82a618d43999f50b22115cfba5d602ec2c6b9e8b)，提交 `82a618d43999f50b22115cfba5d602ec2c6b9e8b`。工具链固定为 Linux Node **24.14.0** 和 pnpm **10.33.2**。安装器构建 bootstrap 依赖、原生调度/终端服务及 StudyUI 使用的内核入口，仅执行 `node-pty` 自身的原生编译脚本，不安装 ZCode CLI、桌面客户端或 Web 客户端。

需要单独检查或准备内核时：

```sh
python3 scripts/setup_zcode.py --runtime-root "$HOME/studyui-data"
python3 scripts/setup_zcode.py --runtime-root "$HOME/studyui-data" --check
```

`--check` 验证 manifest、固定版本与内核文件哈希，不下载、不写文件。运行入口记录在 `zcode/kernel-manifest.json`；安装器完成实际 Node 导入、必要接口与 StudyUI 适配版本检查后才写入该文件。宿主启动时也核对适配版本，避免旧内核文件被当作新版使用。上游许可证与第三方声明随构建结果保留。

pnpm 依赖安装阶段限定为一个可用 CPU，以避开 hoisted linker 的[临时目录重命名竞争](https://github.com/pnpm/pnpm/issues/12880)。安装结束后立即恢复原 CPU 范围；后续编译和应用运行保持正常并行能力。

## 更新与停止

先停止当前项目启动的服务，再更新源码并部署：

```sh
./deploy.sh stop
git pull --ff-only
./deploy.sh
```

已有工作流、会话和研究数据按配置目录保留。替换程序目录时沿用原 `state_dir`；不要把运行目录纳入源码发布包。WSL 与 Windows 的 Python/Node 环境独立安装，不能直接复用 Windows 虚拟环境。

控制器记录自己创建的进程组、进程启动时间和项目路径。停止操作核对这些信息后才结束该进程组，避免旧 PID 复用时影响其他程序。启动超时会停止本次启动的服务，日志留在 `state_dir/deploy/`。

## 构建源码发布包

```sh
python3 scripts/build_linux_source.py
cd dist
sha256sum --check StudyUI-linux-source.tar.gz.sha256
tar -xzf StudyUI-linux-source.tar.gz
cd StudyUI-linux-source
./deploy.sh
```

归档包含源码、示例数据、文档和部署脚本；不包含 API 密钥、用户工作流、会话数据库或运行环境。`SOURCE-RELEASE.json` 记录逐文件哈希，旁边的 `.sha256` 校验整个归档。相同源文件生成相同归档内容。该包需要联网安装，不是免安装或离线运行包。

部署流程参考 [MatOS 的部署入口](https://github.com/DingyangLyu/MatOS/blob/main/deploy.sh) 和 [部署控制器](https://github.com/DingyangLyu/MatOS/blob/main/scripts/matos-deploy.py)：程序与数据分离、私有工具链、检查—安装—启动—验证，以及状态、日志和停止命令。StudyUI 在此基础上使用自己的 ZCode manifest 与健康检查契约。
