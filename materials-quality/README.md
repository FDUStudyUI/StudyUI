# StudyUI

**StudyUI 是面向材料科学研究的 Agent 工作台和可视化工作流环境。**研究者可以用自然语言描述任务、管理项目与会话、检查数据和学术来源，并让 Agent 规划、创建、修改、运行科研工作流。浏览器通过一个本机地址访问聊天、材料表单与画布；工作流以 JSON 文件保存，科学计算由已登记的 StudyUI 组件执行。

Python 分发包名称为 `studyui-materials-quality`。它提供材料服务、科学节点、示例和测试；会话、模型工具循环、权限审批、中断、上下文和持久化由进程内 ZCode 内核负责。DSH 保留浏览器界面和插件宿主，旧 DSH 执行内核与自研 Python Harness 已移除。ZCode 不作为模型 provider，也不需要安装其客户端。

> **研究结果需要研究者复核。**节点会报告使用的方法、参数、输入来源、警告和适用范围；它们不会自动确认样品身份、实验设计、仪器校准或物相。仓库演示数据不能替代真实实验数据。

## 功能概览

### StudyUI Agent 与项目工作流

**材料任务**入口提供力学、光谱和 XRD 参数表单，内置 9 条真实仪器案例。检查条件后生成原生流程，运行后下载完整结果与复现包；这些操作无需模型。详见[材料任务指南](docs/material-tasks.md)。

- 按工作区组织会话和工作流；支持原生流式消息、工具记录、审批、中断及历史恢复。
- Agent 可检查本地数据结构、推荐方法、搜索受限的学术元数据来源，并依照组件目录规划、校验和运行工作流。
- 左侧工作流面板可按项目浏览和管理工作流；保存修改会保留可恢复的历史版本，删除则移入可恢复目录。
- 聊天和工作流画布共用浏览器入口；运行结果可回到对话，并附带表格、图表和报告的下载链接。
- 材料工作流只执行登记组件。载入流程时会重新绑定安装版本的组件实现；原生 Agent 另有文件、终端和 MCP 工具能力，按 ZCode 权限规则执行。

### 材料科学与数据处理节点

组件以原生表单暴露常用参数，并提供可组合的导入、检查、预处理、分析、统计和导出流程。主要覆盖：

| 组件类别 | 能力范围（举例） |
|---|---|
| `materials_sources` | CSV/文本、Excel、PDF、图像、SQLite/SQLAlchemy/REST、仪器文件和数值数组接入 |
| `materials_extraction` | PDF 文本与表格、OCR、图像表格识别、图表曲线数字化 |
| `materials_preprocessing` | 列筛选与派生、缺失值处理、单位换算、整形、合并和归一化 |
| `materials_quality` | 可追溯的数据质量规则、检查结果与报告 |
| `materials_analysis` | XRD、光谱、热分析、力学、显微图像、电学及相关材料分析 |
| `materials_statistics` | 分组描述、相关、显著性、多重比较、回归、预测和模型评估 |
| `materials_visualization` | 科研图、表格、CSV/Excel、HTML/Markdown 报告及图表导出 |
| `materials_batch` | 多文件、多样品、逐曲线光谱、时序和跨文件批量处理 |
| `materials_literature` | 文献元数据、证据抽取与可追溯的来源信息 |
| `materials_skills` | 固定科研任务的规划、参数检查、分析执行与结果追溯 |

科学计算节点提供可独立测试的 Python 函数；常见数据输入保持为表格或结构化对象。通常应显式确认列映射、单位、独立实验单位、基线、分析区间和统计设计。详细方法边界见各领域手册。

### Skills、学术检索与 AI 分析

- Agent 的技能发现与调用使用 ZCode 原生目录和策略。材料领域的方法卡、参考资产与固定分析节点由 Python 材料服务提供；它们与 Agent 的提示词技能是不同能力。
- 材料文献检索工具查询 Crossref、OpenAlex、Semantic Scholar、Europe PMC、DataCite 和 arXiv 等学术元数据接口。是否能读取全文取决于对应来源与工具能力。
- “AI 分析”节点只负责对经过批准的上游数据做语言模型辅助综合，不会自行联网、读取任意本地文件或执行代码；它不取代科研计算节点。
- 技能中的指令不能替代工具授权。文件、Shell 和 MCP 操作交给原生权限系统；旧 Python Harness 的“预检卡片”和 Docker Skill 沙箱不再是当前执行路径。

## 快速开始

### 环境要求

- Linux 或 WSL 2；Windows 浏览器通过 WSL 镜像网络访问本机页面。
- 使用当前部署脚本选择的 Python 和固定 Node 工具链。包元数据声明 `>=3.10,<3.15`，具体解释器与依赖组合以对应 CI 和验收记录为准。
- 首次安装需要联网下载依赖；连接远程模型时需要网络。无需模型密钥即可启动应用和使用确定性示例工作流。
- 默认端口为 `8030`，仅监听本机回环地址。

### 安装并启动

在 Linux / WSL 终端进入仓库根目录：

```sh
./deploy.sh
```

部署会准备项目专用 `.demo-venv/`、固定版本的原生 ZCode 内核及 WebUI，健康检查通过后显示访问地址。浏览器打开该地址，再从侧栏进入工作流画布。

显式运行 `./start_demo.sh --setup-only` 时，Python 运行依赖按 `requirements.lock` 约束安装，并核验已安装包是否漂移；需要修复时只修改项目专用 `.demo-venv/`。未安装的开发工具不会因此一并安装。普通启动和 `--check` 不重装 Python 依赖，外部 `--python` 环境只读使用。

- StudyUI：<http://127.0.0.1:8030>
- 画布：从侧栏选择工作流，页面链接会携带当前会话信息。

后续使用相同部署入口。端口与运行目录在 `studyui-deploy.conf` 配置：

```sh
./deploy.sh check
./deploy.sh status
./deploy.sh logs
./deploy.sh stop
```

手动管理前台进程可使用 `./start_demo.sh --runtime "$HOME/studyui-data"`，按 `Ctrl+C` 停止。镜像网络、初次安装和更新步骤见 [Linux / WSL 部署](../docs/linux-deployment.md)，参数与排障见[启动说明](../docs/demo-launcher.md)。

### 配置模型（可选）

在 **设置 → 模型管理** 填写 provider、API 地址、模型名、协议和密钥，保存后从会话模型菜单选择模型。所选服务应支持对应协议与工具调用。当前原生模型配置（含密钥）存放在运行目录 `zcode/models.json`，文件权限为 `600`；它不是系统凭据库。启动配置向导仍可读取系统凭据或私有环境文件，但页面保存后的配置由原生 registry 使用。

模型上下文窗口与输出限制是不同参数，按服务商实际支持的数值配置。密钥和运行目录不能加入 Git、工作流 JSON 或发布包。

没有配置模型时仍可打开画布、运行不需要模型的示例工作流和使用确定性科研节点。与外部模型对话会发送用户消息及必要的上下文；AI 分析节点会将其获批的上游数据发送给当前模型服务。请只处理已获授权、可提交给所选模型服务的数据。

## 推荐使用流程

1. 在 StudyUI 中选择工作区、会话与模型，检查当前执行模式。
2. 选择一个演示案例，或在对话中说明研究问题、数据文件和希望得到的结果；对于真实数据，确认单位、样品编号和实验单位含义。
3. 查看 Agent 的计划、工作流节点和审批卡片。确认目标项目、操作范围及可能的数据外发后，再授权需要的操作。
4. 在画布中检查节点参数和连线，运行工作流；查看结果表、图、警告、报告和来源信息。
5. 修改工作流后可通过历史版本恢复；删除操作会移入可恢复目录，而不是直接永久删除。

权限菜单对应 ZCode 的 `build`（逐项确认）、`edit`（项目编辑）、`guarded`（自主执行、危险命令确认）和 `yolo`（自主执行）。计划模式独立切换。具体动作由内核和工具策略决定；材料服务还核对原生会话、项目、资源与工作流版本，不能靠请求参数自行授予权限。详见[执行架构](../docs/agent-harness.md)与[界面控制说明](../docs/zcode-ui-controls.md)。

## 演示案例与科学边界

首页提供五个可直接查看的案例：“打开参考工作流”不需要模型密钥，也不会自动执行；“载入数据，交给 Agent”用于在会话中自然语言探索。

| 案例 | 演示内容 | 重要边界 |
|---|---|---|
| 钛合金拉伸 | 弹性模量、偏移屈服和曲线图 | 演示单位和拟合区间不是实验确认；不能据此推断真实 Ti64 性能 |
| 多通道光谱 | 逐曲线基线、峰位和分组描述 | 曲线条数不等于独立样品数；案例坐标为波长，不能仅凭名称认定为拉曼位移 |
| 组间比较 | 技术重复先按试验单位聚合，再进行比较 | 独立单位按文件字段解释；合成数据中的显著性不是材料实验结论 |
| 3YSZ XRD | 仪器头文本导入和候选峰提取 | 无参考谱库时不鉴定物相，也不做结构精修 |
| 锂电池循环 | 充/放电分支、SOC–电压图和容量核对 | 只有一个循环，不能推断寿命；SOC 和容量数据存在明确限制 |

这些案例的输入由用户提供，但缺少可核验的原始实验记录，项目按合成/演示数据处理。完整参数、预期输出和警告见[五个案例说明](../docs/demo-five-cases.md)。此外，示例目录包含合成材料工作流以及带来源和哈希追溯的公开数据示例。

## 项目结构

```text
StudyUI/
├── deploy.sh / start_demo.sh          # Linux / WSL 部署与启动
├── scripts/start_demo.py             # 隔离安装、环境检查和服务启动
├── dsh-plugins/zcode-agent-loop/       # 原生内核、会话与 WebUI 协议适配
├── docs/                              # 部署、内核、材料服务与研究说明
├── demo_datasets/                     # 五个首页演示数据
├── materials-quality/
│   ├── components/                    # 经登记的科研组件
│   ├── src/materials_quality/
│   │   ├── agent/                     # 材料服务、MCP、工作流与内核授权客户端
│   │   ├── science/                   # 可独立测试的科研计算、节点目录与表单适配
│   │   ├── assets/                    # 参考资产目录与资产图
│   │   ├── skills/                    # 科研任务规划、执行和报告能力
│   │   ├── batch/                     # 多文件和批量分析能力
│   │   ├── evaluation/ / evolution/   # 评测套件与知识演化
│   │   └── demos/                     # 演示数据目录与参考工作流
│   ├── examples/                      # 可导入流程、输入数据和端到端示例
│   ├── scripts/                       # 构建、评测与验收脚本（见 scripts/README.md）
│   ├── testfixtures/                  # 基准与验收夹具
│   ├── docs/                          # 节点、方法、批处理和开发文档
│   ├── tests/                         # 单元、契约、API 和 UI 回归测试
│   └── pyproject.toml                 # 包元数据、依赖组和 pytest 配置
├── workflows/                         # 本机工作流 JSON 与历史/恢复目录
├── workspace.json                     # 本机项目与排序
└── studyui-deploy.conf                # 本机端口与运行目录配置
```

`workflows/`、`workspace.json`、运行目录、虚拟环境和模型凭据都是本机数据，不应提交到代码仓库。安装包的节点源文件来自 `components/`，包构建时会将其一并装入 wheel。

## 本地数据与安全

- StudyUI 默认只绑定 `127.0.0.1`，不是用于直接暴露到公网的服务。画布与 Agent 共用本机端口。
- 工作流以 `workflows/<flow-id>.json` 保存；修改版本在 `workflows/.history/`，删除项进入 `workflows/.trash/`。本机项目与顺序保存在 `workspace.json`。
- 运行目录由 `state_dir` / `--runtime` 指定；原生会话、事件和附件位于 `zcode/storage/`，模型凭据位于 `zcode/models.json`，界面配置与展示缓存位于 `webui-home/`。Python 不再维护 `agent.sqlite3` 聊天库或独立权限库。
- 用户授权后，Agent 可检查明确给出的本地数据路径。外部模型会接收相关对话上下文；经审批的 AI 分析流程还可能发送上游数据。确认数据授权与模型服务条款后再执行。
- 科研节点输出来源、输入哈希、配置和警告。通过材料服务运行时，声明的产物保存到工作流 `.runs` 目录，并提供按会话和项目校验的下载链接。直接执行节点时，使用节点返回的输出路径。
- 更新程序沿用指定运行目录，保留原始工作流和旧环境；旧 Python Harness 聊天数据库不会自动转换成原生 ZCode 历史。

## 开发与测试

在 Linux / WSL 中使用与当前部署/CI 匹配的 Python，创建独立开发环境：

```sh
cd materials-quality
python3 -m venv .venv
.venv/bin/python -m pip install -c requirements.lock -e '.[canvas,science,instruments,dev,ui-test]'
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest -q
```

完整收集测试需安装相应 extras；浏览器测试需要 Playwright 和 Chromium。依赖约束见 `requirements.lock`，支持范围见 `pyproject.toml`。带 `py310` 名称的 requirements 文件是历史验收快照，不能代替当前环境核验。

常用定向检查：

```sh
.venv/bin/python -m pytest tests/test_materials_service.py tests/test_mcp_server.py -q
.venv/bin/python -m pytest tests/test_demo_reference_flows.py -q
.venv/bin/python -m scripts.build_science_examples --verify
```

`scripts/` 下脚本按用途分为构建生成、评测基准、浏览器验收和独立工具，
逐个用途见 [scripts/README.md](scripts/README.md)。

Python 测试覆盖材料计算、数据契约、方法与单位、工作流、MCP 授权和示例。原生会话、工具链、审批、终端、调度和 UI 协议另由 [ZCode 集成测试](../dsh-plugins/zcode-agent-loop/README.md)覆盖；须安装真实内核并设置测试环境变量。真实模型与浏览器交互单独验收。没有运行或跳过的检查不能计入通过数。

## 文档索引

### StudyUI 应用

- [仓库主 README](../README.md)
- [Linux / WSL 部署](../docs/linux-deployment.md)
- [安装、运行与排障](../docs/demo-launcher.md)
- [ZCode 内核与会话存储](../docs/zcode-kernel.md)
- [界面控制与验收](../docs/zcode-ui-controls.md)
- [Python 材料服务](../docs/material-service.md)
- [原生内核评测入口](docs/harness-evaluation.md)
- [五个演示案例](../docs/demo-five-cases.md)
- [证据引导分析](../docs/evidence-guided-analysis.md)

### 节点与示例

- [节点文档索引](docs/README.md)
- [表单操作指南](docs/node-usability.md)
- [数据接入与内容提取](docs/science-io.md)
- [预处理](docs/science-preprocessing.md)
- [材料分析](docs/science-materials.md)
- [统计与建模](docs/science-statistics.md)
- [可视化与导出](docs/science-visualization.md)
- [批量处理](docs/batch-processing.md)
- [科研可靠性指南](docs/research-reliability.md)
- [九份材料科学流程示例](examples/science_flows/README.md)
- [科研技能流程示例](examples/skill_flows/README.md)
- [公开 DNA origami 数据示例及来源](examples/research_flows/03-dna-origami-nanogaps.md)

第三方组件与相关许可信息见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
