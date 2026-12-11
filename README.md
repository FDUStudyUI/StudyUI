# StudyUI

**面向材料科学研究的本地 Agent 工作台、可视化工作流环境和可追溯科研节点库。**

StudyUI 让研究者用自然语言描述研究目标、检查本地数据、检索学术元数据，并在明确授权后让 Agent 规划、创建、修改和运行科研工作流。对话、工作流画布、科研组件、权限审批和运行审计都在同一个本地服务中完成；模型密钥存入系统凭据库，项目数据保留在本机。

当前发布版：**`beta-demo`**

[下载 Windows x64 免安装便携版](https://github.com/FDUStudyUI/StudyUI/releases/download/beta-demo/StudyUI-beta-demo-windows-x64-portable.zip) · [Release 说明](https://github.com/FDUStudyUI/StudyUI/releases/tag/beta-demo) · [SHA-256](https://github.com/FDUStudyUI/StudyUI/releases/download/beta-demo/StudyUI-beta-demo-windows-x64-portable.zip.sha256)

> **研究结果需要研究者复核。**节点会报告方法、参数、输入来源、警告和适用范围，但不会自动确认样品身份、实验设计、仪器校准或物相。演示数据不能替代真实实验记录。

## 项目简介

StudyUI 由四部分组成。

界面是 DSH Web 对话和工作流画布。画布展示节点的真实端口和连线，工作流保存为可恢复的 JSON。

主体是一个只监听回环地址的本地 Python 服务。它负责 Agent 会话、任务、权限档位、一次性审批、调用审计、MCP 工具，以及工作流的存储和版本管理。

执行分两路。Agent 循环默认由 DeepSeek Harness（DSH）官方 Python SDK 执行，DSH 不可用时回退到内置 harness，也可以换成其他循环；同一份技能包已经实测驱动过 DSH、Claude Code、Codex 和 ZCode。工作流由 lfx 运行时执行，节点代码来自仓库登记的 StudyUI 组件。

科研资产包括 70 个登记的材料科学节点、45 条参考资产和按任务自动选择的科研技能包。

它面向“从原始数据到可复核结果”的完整链路：导入数据，检查单位、缺失值、重复和异常，执行确定性科学计算，生成图件与报告，并保留来源、哈希、参数和运行记录。

### 核心能力

- **本地优先**：只监听回环地址；工作流、会话、审批和审计数据保存在项目目录，模型密钥不写入 Git 或工作流 JSON。
- **Agent 可操作画布**：Agent 只能使用组件目录中登记的节点、端口和配置；未知组件或自定义代码不会执行。
- **可追溯运行**：每个节点保留配置、输入来源、警告、结果和附件；工作流修改有历史版本，删除进入可恢复目录。
- **科学计算与语言模型分离**：统计和数值计算由确定性节点完成；AI 分析节点只综合获批的上游数据，不自行联网、读文件或执行代码。
- **无模型也能使用**：工作流画布内置演示数据和参考流程，可在表单中调整参数并直接运行，不需要模型密钥。
- **可审计的权限**：默认“项目协作”，可切换只读、逐项审批和审核后沙箱 Skill；跨项目、删除、权限提升和模型数据外发需要审批。

## 功能展示

### 首页与工作流入口

![StudyUI 首页](docs/images/studyui-home.png)

首页提供新会话、插件、工作流画布、材料任务、自动化任务和工作区入口。工作流画布可以复制已有示例作为模板，也可以新建空白工作流；直接运行不消耗模型。

### 工作流画布

![StudyUI 工作流画布](docs/images/studyui-canvas.png)

参考工作流由已登记的导入、分析、绘图和报告节点组成。画布展示真实端口、节点参数和连线；运行结果附带表格、图件和报告。

### 原生节点表单

![材料科学节点表单](docs/images/studyui-node-form.png)

科学节点以原生表单暴露列映射、单位、拟合区间、分组、阈值和输出格式等参数。高级 JSON 仍然可用，但普通使用不要求手写 JSON。

### 质量规则与证据

![质量规则与证据](docs/images/studyui-quality.png)

材料质量工作流把共享规则、发现、严重级别、来源和修复建议分开记录；报告区分数值观察、文献依据和待验证推测。

## 快速开始

### Windows x64 免安装便携版

便携包已内置 Python 3.10.22、全部运行依赖、科研组件、演示数据、示例流程和文档。解压后直接启动，不需要安装 Python、pip 或任何依赖，也不需要执行 `--setup`。

1. 下载 `StudyUI-beta-demo-windows-x64-portable.zip`。
2. 解压到可写目录，进入 `StudyUI-beta-demo/`。
3. 双击 `start_demo.bat`，或在终端运行：

   ```powershell
   .\start_demo.bat
   ```

4. 打开 <http://127.0.0.1:8030>；工作流画布位于 <http://127.0.0.1:8030/canvas/>。

启动器只会在便携目录内创建 `.demo-runtime/` 和 `workflows/`。首次启动不需要联网安装依赖；配置远端模型、在线学术检索或 AI 分析节点调用模型时需要网络。默认端口 `8030`，如被占用可使用 `--port 8036`。

当前免安装包仅提供 **Windows x64**。Linux/macOS 推荐直接从源码一键部署：

```sh
git clone https://github.com/FDUStudyUI/StudyUI.git
cd StudyUI
chmod +x deploy.sh
./deploy.sh
```

`deploy.sh` 会检查系统；缺少 Python 3.10 时可以用 uv 自动准备到用户目录，然后安装依赖、运行配置引导并启动。Linux x64 预构建包仍由 GitHub Actions 工作流 **Build Linux portable** 生成，但不是必需路径。

首次运行会生成 `studyui-deploy.conf`（端口、数据目录、镜像等，不含密钥）。默认数据目录是 `~/studyui-data`，工具链是 `~/.local/share/studyui/toolchain`，升级或重装程序不会碰它们；要自包含时把 `state_dir` 改成 `./runtime`。常用命令：

```sh
./deploy.sh check      # 只检查
./deploy.sh status     # 查看服务
./deploy.sh logs       # 查看日志
./deploy.sh stop       # 停止
./deploy.sh restart    # 重启
```

### 从源码运行

Linux/macOS 推荐一键部署；首次安装依赖需要联网：

```sh
git clone https://github.com/FDUStudyUI/StudyUI.git
cd StudyUI
chmod +x deploy.sh
./deploy.sh
```

`./deploy.sh init` 只写配置，`./deploy.sh check` 做只读检查。没有 Python 3.10 时脚本会自动用 uv 准备；不会使用 sudo。配置文件和运行时数据都不进入 Git。

手动方式（需要 Python 3.10）：

```powershell
git clone https://github.com/FDUStudyUI/StudyUI.git
cd StudyUI
.\start_demo.bat --setup
```

macOS/Linux：

```sh
git clone https://github.com/FDUStudyUI/StudyUI.git
cd StudyUI
sh ./start_demo.sh --setup
```

Linux 需要 Python 3.10；Ubuntu 22.04 可 `sudo apt install python3.10 python3.10-venv`，24.04+ 可用 `uv python install 3.10` 并设置 `STUDYUI_PYTHON`。不要用 `sudo` 运行启动器，`.demo-venv` 应属于运行 StudyUI 的用户。详见[安装、运行与排障](docs/demo-launcher.md)。

后续启动省略 `--setup`。首次运行建议先执行交互式配置，选择模型、端口、工作区和权限档位；API Key 优先保存到系统凭据库；无桌面 WSL 没有 SecretService 时写入权限 600 的 `~/.config/studyui/studyui.env`：

```powershell
.\start_demo.bat --init
```

macOS/Linux 使用 `sh ./start_demo.sh --init`。配置写入 `.demo-runtime/studyui-settings.json` 和 `.demo-runtime/studyui-demo.json`，后者不含密钥。

环境检查可使用 `--check`，不会安装、启动或修改数据：

```powershell
.\start_demo.bat --check
```

更详细的启动参数、日志位置和故障排除见[安装、运行与排障](docs/demo-launcher.md)。

## 整体架构

```mermaid
flowchart LR
  U[研究者] --> UI[DSH Web 对话与画布]
  UI --> API[本地 Python 服务]
  API --> H[Agent Harness]
  API --> M[StudyUI MCP 工具]
  API --> WF[工作流存储与版本]
  API --> C[lfx 画布执行器]
  H --> C
  H --> S[科研技能包]
  C --> N[70 个登记节点]
  API --> D[(SQLite / JSON / 审计)]
  N --> O[表格 / 图件 / 报告 / 证据]
```

Agent 在创建或修改工作流前会检查组件目录、端口、数据类型、项目归属和权限。工作流执行时，节点代码重新绑定到已安装版本，用户参数保留；未知节点、自定义代码和未登记操作不会执行。

## 与 Skills 和 Harness 插件的差别

给 agent 装一套 Skills，或者写一个 Harness 插件，是两种常见的做法。StudyUI 和它们的差别如下。

Skills 是提示词，告诉 agent 该怎么做。它没有执行体，也不留下可复核的记录，一切取决于宿主 agent 和它的环境。

Harness 插件把技能和工具接到一个外部 agent 上，比如 Claude Code、Codex 或 ZCode。agent 获得了领域能力，但权限和数据边界按宿主的规则来，也没有本地运行时和产品界面。基准评测里的 studyui_zcode 就是这一类，用来在相同技能包下比较不同循环的能力。

StudyUI 同样有技能包和可替换的 agent 循环，但多出四样东西：登记节点之外的代码不会执行；权限档位和一次性审批；每个节点保留来源、参数和运行记录；科学计算由确定性节点完成，不依赖 agent。更换 agent 循环不影响这四样。

## 节点类型与完整清单

节点覆盖 10 个类别，共 **70 个登记组件**。科学计算节点使用操作 key 标识（如 `materials.xrd`）；质量、批量、Skills 等原生组件使用组件类名标识（如 `MaterialUnitCheck`）。

| 类别 | 数量 | 主要能力 |
|---|---:|---|
| 数据接入 | 7 | 表格、文本、PDF、图像、仪器文件、数据库、内置数据包 |
| 内容提取 | 6 | PDF 文本/表格、OCR、图像表格、图表数字化、格式转换 |
| 预处理 | 6 | 筛选、缺失值、单位换算、整形、合并、归一化 |
| 数据质量 | 8 | 模式、缺失、类型、单位、重复、异常和报告汇总 |
| 材料分析 | 8 | XRD、光谱、热分析、力学、SEM/EDS、显微结构、电学 |
| 统计与建模 | 8 | 分组统计、分布、相关、显著性、回归、预测、模型评估 |
| 可视化与导出 | 6 | 科研图、CSV/Excel、HTML/Markdown 报告 |
| 批量处理 | 10 | 多文件、多样品、逐曲线光谱、时序和跨文件比较 |
| 文献与证据 | 8 | 检索、元数据、证据抽取、比较、来源登记 |
| Skills 与 AI | 3 | 科研技能规划/执行、AI 分析子代理 |

<details>
<summary><strong>展开完整节点清单（70 个）</strong></summary>

### 数据接入（7）

表格、文本、PDF、图像、仪器文件、数据库和内置数据包。

| 节点 | 类型标识 |
|---|---|
| 数据库接入 | `io.database_import` |
| 图片文件导入 | `io.image_import` |
| 仪器文件导入 | `io.instrument_import` |
| PDF 文件导入 | `io.pdf_import` |
| 表格文件导入 | `io.table_import` |
| 文本文件导入 | `io.text_import` |
| 内嵌数据包 | `ScienceFixtureBundle` |

### 内容提取（6）

PDF 文本/表格、OCR、图像表格和图表数字化。

| 节点 | 类型标识 |
|---|---|
| 图表数据提取 | `extract.chart_digitize` |
| 文件格式转换 | `extract.convert_file` |
| 图片文字识别 | `extract.image_ocr` |
| 图片表格提取 | `extract.image_tables` |
| PDF 表格提取 | `extract.pdf_tables` |
| PDF 文本提取 | `extract.pdf_text` |

### 预处理（6）

筛选、缺失值、单位、整形、合并和归一化。

| 节点 | 类型标识 |
|---|---|
| 行列筛选 | `preprocess.filter` |
| 多表合并 | `preprocess.merge` |
| 缺失值处理 | `preprocess.missing` |
| 数据归一化 | `preprocess.normalize` |
| 格式转换 | `preprocess.reshape` |
| 单位换算 | `preprocess.units` |

### 数据质量（8）

模式、缺失、类型、单位、重复和异常检查。

| 节点 | 类型标识 |
|---|---|
| 重复记录检查 | `MaterialDuplicateCheck` |
| 缺失检查 | `MaterialMissingCheck` |
| 异常值标记 | `MaterialOutlierCheck` |
| 共享规则与追溯 | `MaterialQualityContext` |
| 检查报告汇总 | `MaterialQualitySummary` |
| 结构检查 | `MaterialSchemaCheck` |
| 类型格式检查 | `MaterialTypeCheck` |
| 单位检查 | `MaterialUnitCheck` |

### 材料分析（8）

XRD、光谱、热分析、力学、SEM/EDS、显微结构和电学。

| 节点 | 类型标识 |
|---|---|
| 分步分析与局部重算 | `materials.analysis_plan` |
| PCA/PLS 化学计量学 | `materials.chemometrics` |
| 应力—应变分析 | `materials.mechanics` |
| 显微结构图像分析 | `materials.microstructure` |
| SEM/EDS 分析 | `materials.sem_eds` |
| FTIR/Raman 数据处理 | `materials.spectra` |
| TG/DSC 热分析 | `materials.thermal` |
| XRD 数据处理 | `materials.xrd` |

### 统计与建模（8）

分组统计、分布、相关、显著性、回归、预测和评估。

| 节点 | 类型标识 |
|---|---|
| 相关性分析 | `stats.correlation` |
| 分布检查 | `stats.distribution` |
| 模型评估 | `stats.evaluate` |
| 分组统计 | `stats.grouped` |
| 多重比较 | `stats.multiple` |
| 预测模型 | `stats.predict` |
| 回归分析 | `stats.regression` |
| 显著性检验 | `stats.significance` |

### 可视化与导出（6）

科研图、CSV/Excel、HTML/Markdown 报告。

| 节点 | 类型标识 |
|---|---|
| 分析报告生成 | `export.report` |
| 结果表导出 | `export.table` |
| 应力—应变图 | `viz.mechanics` |
| 性能对比图 | `viz.performance` |
| 光谱或衍射图 | `viz.spectra` |
| 统计图表 | `viz.statistics` |

### 批量处理（10）

多文件、多样品、光谱曲线、时序和跨文件比较。

| 节点 | 类型标识 |
|---|---|
| 显微图像分析 | `BatchImageAnalyzer` |
| 共享质量检查 | `MaterialBatchQuality` |
| 文件与样品入口 | `MaterialBatchInput` |
| 逐曲线光谱分析 | `BatchSpectrumAnalyzer` |
| 结果汇总 | `MaterialBatchSummary` |
| 电池循环与容量保持率 | `BatteryCycles` |
| 实验组对照研究 | `ContrastStudy` |
| I–V 与光响应分析 | `ElectricalAnalysis` |
| 多模型评估 | `MaterialModelComparison` |
| 时间序列动态分析 | `SeriesDynamics` |

### 文献与证据（8）

检索、元数据、证据抽取、比较和来源登记。

| 节点 | 类型标识 |
|---|---|
| 多篇文献对比 | `lit.compare` |
| 材料与性能信息提取 | `lit.extract` |
| 文献元数据提取 | `lit.metadata` |
| 有依据的方法建议 | `lit.method_recommend` |
| 结果与文献证据 | `lit.result_evidence` |
| 文献搜索 | `lit.search` |
| 引文与来源记录 | `lit.sources` |
| 文献综述摘要 | `lit.summary` |

### Skills 与 AI（3）

科研技能规划/执行和 AI 分析子代理。

| 节点 | 类型标识 |
|---|---|
| AI 分析 | `StudyUIAIAnalysis` |
| 分析执行 | `ResearchSkillExecutor` |
| 任务规划 | `ResearchSkillPlanner` |

</details>

## 五个演示案例

| 案例 | 演示内容 | 重要边界 |
|---|---|---|
| 钛合金拉伸 | 弹性模量和 0.2% 偏移屈服，应力—应变图 | 演示单位和拟合区间不是实验确认 |
| 多通道光谱 | 逐曲线基线、候选峰和分组描述 | 曲线数量不等于独立样品数 |
| 组间比较 | 技术重复聚合后的组间统计 | 合成数据中的显著性不是材料结论 |
| 3YSZ XRD | 仪器头文本导入和候选峰提取 | 无参考谱库时不鉴定物相 |
| 锂电池循环 | 充/放电分支、SOC—电压图和容量核对 | 单循环不能推断寿命或容量保持率 |

完整参数、预期输出和警告见[五个案例操作说明](docs/demo-five-cases.md)。案例输入位于 `demo_datasets/`，包内 `materials_quality/demos/data/` 是逐字节副本；每次读取都校验 SHA-256。

## 配置 AI 模型

在 StudyUI 右上角打开设置，进入模型管理，填写配置名称、API 地址、模型名和密钥，保存后可测试连接并切换多个配置。DeepSeek 默认地址为 `https://api.deepseek.com`，模型名可填写 `deepseek-flash`。

密钥保存在 Windows Credential Manager 或系统凭据库，不进入工作流 JSON、会话数据库或 Git。远端 API 必须使用 HTTPS；HTTP 仅允许本机回环服务。主 Agent 需要兼容 OpenAI Chat Completions 工具调用接口。思考等级可选跟随服务默认、关闭、低、高、最高；更高等级可能增加耗时和费用。

模型配置中的“最大输出 token”控制单次回答的生成上限，默认 32,768，不是上下文窗口。不同服务商和模型的实际输出上限不同；设置过高会被服务端拒绝，应先查阅模型说明。

## 数据与安全

- 服务只监听本机回环地址，不是公网服务；画布与 Agent 共用同一端口。
- 会话、任务、审批和调用审计保存在 `.demo-runtime/agent.sqlite3`；非密钥设置和权限在 `.demo-runtime/studyui-settings.json`；Skills 在 `.demo-runtime/skills/`。
- 用户授权后，Agent 可检查明确给出的本地数据路径。连接外部模型时，相关对话上下文会发送到模型服务；经审批的 AI 分析节点还可能发送上游数据。
- 上传文件、生成报告和导出结果位于 `uploads/`、项目目录或 `StudyUI_outputs/`。分享便携目录前应删除这些本机数据。
- 发布到 Git 的内容只包含源代码、测试、文档和经确认的演示数据；虚拟环境、运行数据库、工作流、密钥、日志和本机输出不纳入提交。

## 基准评测

在 49 道 MatTools 真实工具使用题上，用同一模型（OpenCode Go `deepseek-v4.1-flash`）和同一份技能包对比：

![MatTools 49 题基准](docs/images/bench-mattools49.png)

| Harness | 任务成功率 |
|---|---:|
| StudyUI | 87.8% |
| MatOS | 81.6% |
| Claude Code | 72.3% |
| Codex | 71.4% |
| DeepSeek Harness | 49.0% |
| Antigravity | 48.0% |

完整方法、评分口径、子任务正确率与逐题结果见[基准评测结果](materials-quality/docs/matos-alignment-benchmark-results.md)。

## 参考的其他项目

### 上游与同类项目

| 项目 | 关系 |
|---|---|
| [LFX](https://pypi.org/project/lfx/) | 工作流画布和组件运行时；StudyUI 复用其原生表单、端口和执行模型。 |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) | 对话呈现参考：紧凑工具行、逐轮 token 用量、上下文占用和增量渲染；许可见第三方说明。 |

### 核心依赖

| 领域 | 项目 |
|---|---|
| 本地服务与 API | [FastAPI](https://github.com/fastapi/fastapi)、[Uvicorn](https://github.com/encode/uvicorn) |
| 数据与科学计算 | [pandas](https://github.com/pandas-dev/pandas)、[NumPy](https://github.com/numpy/numpy)、[SciPy](https://github.com/scipy/scipy)、[scikit-learn](https://github.com/scikit-learn/scikit-learn)、[statsmodels](https://github.com/statsmodels/statsmodels)、[matplotlib](https://github.com/matplotlib/matplotlib)、[Pint](https://github.com/hgrecco/pint) |
| 文档、图像与 OCR | [PyMuPDF](https://github.com/pymupdf/PyMuPDF)、[pdfplumber](https://github.com/jsvine/pdfplumber)、[RapidOCR](https://github.com/RapidAI/RapidOCR)、[Pillow](https://github.com/python-pillow/Pillow) |
| 前端渲染 | [Markdown-It](https://github.com/markdown-it/markdown-it)、[KaTeX](https://github.com/KaTeX/KaTeX)、[DOMPurify](https://github.com/cure53/DOMPurify) |
| 测试与工程 | [pytest](https://github.com/pytest-dev/pytest)、[Ruff](https://github.com/astral-sh/ruff)、[Playwright](https://github.com/microsoft/playwright) |

学术检索连接到 Crossref、OpenAlex、Semantic Scholar、Europe PMC、DataCite 和 arXiv 的元数据接口；这些服务提供检索数据，不构成对论文全文或实验结论的获取。完整第三方许可见 [`THIRD_PARTY_NOTICES.md`](materials-quality/THIRD_PARTY_NOTICES.md)。

## 开发与验证

代码格式、检查命令和生成文件约定见[代码风格指南](docs/code-style.md)。

```powershell
cd materials-quality
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[canvas,science,instruments,dev]"
.\.venv\Scripts\python.exe -m pytest -q
```

Linux/macOS 将最后两行替换为 `.venv/bin/python -m pip ...` 和 `.venv/bin/python -m pytest -q`。浏览器回归测试还需要安装 `ui-test` extra 和 Chromium。

重建免安装便携包（Windows，需要本机已验收的 `.demo-venv`）：

```powershell
python scripts/build_portable.py
```

输出位于 `dist/StudyUI-beta-demo-windows-x64-portable.zip`，并生成 `.sha256` 文件。构建源码包使用 `python scripts/build_portable.py --source-only`。

## 项目结构

```text
StudyUI/
├─ start_demo.bat / start_demo.sh       # 启动器
├─ scripts/                             # 启动器、便携包构建和 DSH 配置
├─ docs/                                # 产品、Harness、安全和演示文档
│  ├─ history/                          # 历史计划与修复日志
│  └─ spikes/                           # 技术预研
├─ demo_datasets/                       # 五个演示的原始数据
├─ materials-quality/
│  ├─ components/                       # 48 个生成的科学组件（70 个登记节点的操作键部分）
│  ├─ src/materials_quality/
│  │  ├─ agent/                         # Agent 循环、权限审批、任务、MCP 与画布服务
│  │  ├─ science/                       # 科学计算、节点目录与表单适配
│  │  ├─ assets/                        # 参考资产目录与资产图
│  │  ├─ skills/                        # 科研技能包与确定性选择
│  │  ├─ batch/                         # 批量处理
│  │  ├─ evaluation/ / evolution/       # 评测套件与知识演化
│  │  └─ demos/                         # 演示清单、数据和参考流程
│  ├─ examples/                         # 可导入示例流程
│  ├─ scripts/                          # 构建、评测与验收脚本（见 scripts/README.md）
│  ├─ testfixtures/                     # 基准与验收夹具
│  ├─ docs/                             # 节点、方法和验收文档
│  └─ tests/                            # 单元、契约、API 和 UI 回归
└─ README.md
```

## 文档

- [安装、运行与排障](docs/demo-launcher.md)
- [Agent Harness：权限、审批、Skills 与数据边界](docs/agent-harness.md)
- [Agent 引擎：DeepSeek Harness 与可靠性设计](docs/agent-reliability-dsh.md)
- [Agent 可靠性与任务恢复](docs/agent-reliability.md)
- [五个演示案例](docs/demo-five-cases.md)
- [证据引导分析](docs/evidence-guided-analysis.md)
- [基准评测：多 Agent 对比结果](materials-quality/docs/matos-alignment-benchmark-results.md)
- [材料节点包说明](materials-quality/README.md)
- [科学节点输入输出](materials-quality/docs/science-io.md)
- [科研可靠性指南](materials-quality/docs/research-reliability.md)
- [示例工作流索引](materials-quality/examples/science_flows/README.md)

## 许可证

StudyUI 自有代码与文档采用 [PolyForm Noncommercial License 1.0.0](LICENSE)：允许个人研究、教学与非商业组织使用，**禁止商业使用**。商业授权请联系项目维护者。

第三方组件保留各自许可（lfx、DeepSeek Harness 等），详见 [`THIRD_PARTY_NOTICES.md`](materials-quality/THIRD_PARTY_NOTICES.md)。

> 说明：`beta-demo` 及更早的发布版本按发布时的 MIT 许可分发，已获得的副本继续适用 MIT；本次变更适用于本仓库当前及后续版本。

