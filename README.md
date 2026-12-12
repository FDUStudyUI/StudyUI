# StudyUI

材料科学研究用的本地 Agent 工作台。

StudyUI 让研究者用自然语言描述研究目标、检查本地数据、检索学术元数据，并在明确授权后让 Agent 规划、创建、修改和运行科研工作流。对话、工作流画布、科研组件、权限审批和运行审计都在同一个本地服务中完成；模型密钥保存在受限的本地配置文件，项目数据保留在本机。

当前发布版：**`beta-demo`**

[Linux / WSL 部署](docs/linux-deployment.md) · [安装、运行与排障](docs/demo-launcher.md)

> **研究结果需要研究者复核。**节点会报告方法、参数、输入来源、警告和适用范围，但不会自动确认样品身份、实验设计、仪器校准或物相。演示数据不能替代真实实验记录。

## 项目简介

StudyUI 由 Web 界面、ZCode 内核、材料计算服务和科研资产组成。

Web 界面沿用 DSH 的对话、工作区和控制面板，并集成工作流画布。ZCode 内核直接在 Node 进程内运行，负责模型调用、会话历史、工具、权限审批、中断、上下文压缩和持久化。ZCode 不是模型 provider，也不需要安装它的桌面客户端。

Python 服务负责材料数据、方法协议、MCP 工具、工作流存储和 lfx 科学计算，不再运行另一套 Agent 循环。画布工作流保留为可检查、可恢复的 JSON；科学节点输出来源、参数、结果和警告。

资产包括 70 个登记的材料科学节点、45 条参考资产和科研技能包。材料数据可经过导入、质量检查、科学计算、绘图和报告形成完整流程。

### 核心能力

- 模型、执行模式、审批和中断操作连接到原生 ZCode 会话；WebUI 的事件记录用于展示和恢复界面。
- 工作流只执行目录中登记的科学节点；ZCode 的文件和终端工具按原生权限规则执行。
- 科学计算由确定性节点完成；方法是否适用与计算是否可重复分别验证。
- 画布内置演示数据和表单参数，运行已保存的确定性工作流不需要模型密钥。
- 服务在 Linux / WSL 2 中运行；Windows 浏览器通过 localhost 使用界面。

## 功能展示

### 首页与工作流入口

![StudyUI 首页](docs/images/studyui-home.png)

首页提供新会话、插件、工作流画布、材料任务、自动化任务和工作区入口。工作流画布可以复制已有示例作为模板，也可以新建空白工作流；直接运行不消耗模型。

### 工作流画布

![StudyUI 工作流画布](docs/images/studyui-canvas.png)

参考工作流由导入、分析、绘图和报告节点组成。同类操作合并为一个节点并在节点内选择方法（例如“统计”节点可选分组汇总、相关、显著性、回归等）；输出端口折叠为一个下拉，节点正面只保留数据入口、方法选择和核心参数。流程末尾自动接入“结果预览”节点，直接运行后可在运行记录中查看结果表、产物和摘要。

### 原生节点表单

![材料科学节点表单](docs/images/studyui-node-form.png)

科学节点用原生表单配置列映射、单位、拟合区间、分组、阈值和输出格式。高级 JSON 仍然可用，普通使用不要求手写 JSON。

### 质量规则与证据

![质量规则与证据](docs/images/studyui-quality.png)

材料质量工作流把共享规则、发现、严重级别、来源和修复建议分开记录；报告区分数值观察、文献依据和待验证推测。

## 快速开始

当前版本在 **Linux / WSL 2** 运行；Windows 浏览器使用镜像网络访问本机页面，不需要手工 IP 或端口映射。

```sh
git clone https://github.com/FDUStudyUI/StudyUI.git
cd StudyUI
chmod +x deploy.sh start_demo.sh
./deploy.sh
```

首次安装需要联网。部署会准备 Python 3.10 环境、固定版本的 ZCode 内核与 Node 工具链，然后启动并检查健康状态。无模型配置时也可运行已保存的材料工作流；在 Web 设置中添加模型后可使用 Agent 对话。

```sh
./deploy.sh check      # 只读检查
./deploy.sh status     # 查看服务
./deploy.sh logs       # 查看日志
./deploy.sh stop       # 停止本项目启动的服务
./deploy.sh restart    # 重启
```

部署配置是 `studyui-deploy.conf`；默认运行目录 `~/studyui-data`，私有工具链目录 `~/.local/share/studyui/toolchain`。模型密钥单独保存在系统凭据库或权限为 600 的用户配置文件中。

[Linux 与 WSL 部署](docs/linux-deployment.md) 包含镜像网络、数据保留、源码发布包和升级步骤；[安装、运行与排障](docs/demo-launcher.md) 包含启动参数与常见问题。

## 整体架构

```mermaid
flowchart LR
  U[研究者] --> UI[Web 对话与工作流画布]
  UI --> K[原生 ZCode 内核]
  K --> M[StudyUI MCP 工具]
  K --> S[(原生会话与事件存储)]
  UI --> API[Python 材料服务]
  M --> API
  API --> WF[工作流存储与版本]
  API --> C[lfx 科学计算]
  C --> N[登记的材料节点]
  N --> O[表格 / 图件 / 报告 / 证据]
```

创建或修改工作流时，材料服务检查组件、端口、数据类型和项目归属；执行时重新绑定已安装的节点实现。会话权限和工具审批由 ZCode 处理，Python 通过内部鉴权接口取得当前会话上下文。

## 科研技能、内核与计算节点

科研技能提供任务步骤、方法选择和结果解释指引。ZCode 执行对话和工具调用，材料节点执行确定性计算。三者分别更新：调整技能无需重写计算节点，更换绘图参数无需更换内核。

源代码和测试入口见 [ZCode 内核架构](docs/zcode-kernel.md)；材料服务边界见 [材料服务](docs/material-service.md)。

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

完整参数、预期输出和警告见[五个案例操作说明](docs/demo-five-cases.md)。案例输入位于 `demo_datasets/`；包内 `materials_quality/demos/data/` 是逐字节副本，每次读取都会校验 SHA-256。

## 配置 AI 模型

打开“设置 → 模型管理”，填写配置名称、provider、API 地址、模型名、协议和密钥。保存后从会话模型菜单选择模型。API 地址和模型名以服务商提供的配置为准。

主 Agent 的模型配置保存在运行目录 `zcode/models.json`，文件权限为 600。界面读取配置时不返回密钥；编辑现有模型并留空密钥会保留原值。材料 AI 分析节点的配置与主 Agent 配置分别管理。

## 数据与存储

- Web 服务只监听本机回环地址；画布与对话共用浏览器入口。
- `zcode/storage/` 保存原生会话、事件和工具附件；`webui-home/` 保存界面设置及可重建的展示记录。
- 科研工作区与运行状态目录分开。材料工作流、版本和导出文件由 Python 材料服务管理。
- 连接外部模型时，对话及工具返回的上下文会发送到模型服务。原生权限模式控制文件、命令与工具操作。
- Git 只提交源码、测试、文档和演示数据；不提交密钥、运行数据库、用户工作流或本机日志。

## 基准评测

以下是内核迁移前的历史评测，不能代表当前 ZCode 内核的成功率。当前内核需独立实测。

历史版本在 49 道 MatTools 真实工具使用题上，用同一模型（OpenCode Go `deepseek-v4.1-flash`）和同一份技能包对比：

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
| [LFX](https://pypi.org/project/lfx/) | 工作流画布和组件运行时；StudyUI 使用其原生表单、端口和执行模型。 |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) | WebUI 及插件宿主；不加载其 Agent 执行内核。 |
| [ZCode](https://github.com/zai-org/ZCode) | 原生 Agent 内核；固定源码版本构建，保留上游许可。 |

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

```sh
cd materials-quality
python3.10 -m venv .venv
.venv/bin/python -m pip install -e ".[canvas,science,instruments,dev]"
.venv/bin/python -m pytest -q
```

浏览器回归还需要安装 `ui-test` extra 和 Chromium。

构建 Linux 源码发布包：

```sh
python3 scripts/build_linux_source.py
```

输出为 `dist/StudyUI-linux-source.tar.gz` 及 `.sha256`，包含源码、数据、文档和部署脚本；解压后运行 `./deploy.sh` 在线安装，不是离线运行包。

## 项目结构

```text
StudyUI/
├─ deploy.sh / start_demo.sh       # 启动器
├─ scripts/                             # 启动器、源码发布与内核配置
├─ docs/                                # 产品、Harness、安全和演示文档
│  ├─ history/                          # 本地归档，不随仓库发布
│  └─ spikes/                           # 技术预研
├─ demo_datasets/                       # 五个演示的原始数据
├─ materials-quality/
│  ├─ components/                       # 48 个生成的科学组件（70 个登记节点的操作键部分）
│  ├─ src/materials_quality/
│  │  ├─ agent/                         # 材料服务、原生内核接口、MCP 与科学工作流执行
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
- [会话、审批、Skills 与材料服务边界](docs/agent-harness.md)
- [ZCode 内核与可靠性验证](docs/agent-reliability-dsh.md)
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

