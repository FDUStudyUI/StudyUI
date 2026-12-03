# 参考资产目录（数据 / 工具 / 知识）

## 目的

StudyUI 已有六类科研资产图（D/K/T/S/R/W、bundled/user/project scope、DEP/MOUNT/CALL/PART/EVIDENCE/VERIFY）。本目录为其中的 **D（数据）、T（工具/软件）、K（知识）** 增加一批公开、可追溯的参考条目，用来回答：

- 材料计算/实验常用哪些公开数据和软件？
- 它们的许可、访问方式和引用是什么？
- 在当前 StudyUI 里，哪些只是“目录里有”，哪些真的有登记节点/插件？

## 边界

参考目录是**元数据目录**：

- 不下载数据、不缓存数据、不重分发数据。
- 不安装软件、不自动调用外部 API、不执行任意代码。
- 条目的 `executable` 默认是 `false`；`availability` 是 `reference-only`。
- “目录里有”不等于“本机可执行”；“参考数据”不等于“已验证科学结论”。
- 商业/专有软件（如 VASP、ORCA）标注 `commercial: true`，用户需自行取得许可。

## 条目字段

| 字段 | 含义 |
|---|---|
| `id` | 稳定 id，前缀为 `D:` / `T:` / `K:` |
| `type` | `D` 数据、`T` 工具/软件、`K` 知识 |
| `title` / `version` / `domain` | 名称、版本、领域 |
| `provider` | 数据/软件提供方 |
| `license` / `license_url` | 许可声明与链接；无法确认时写 “verify” |
| `access_route` / `access_notes` | API、DOI、下载页或本地知识卡；使用前提 |
| `citation` | 论文/DOI/项目引用 |
| `size` / `format` / `network_required` | 规模、格式、是否需要网络 |
| `executable` / `availability` | 是否由 StudyUI 节点/插件实际执行；默认仅参考 |
| `applicability_scope` / `out_of_scope_cases` / `known_limitations` | 适用范围、不适用场景、已知限制 |
| `links` | 到现有资产图的 `EVIDENCE`/`DEP`/`CALL`/`VERIFY`/`PART` 边 |

## 首批条目

- **D（18 条）**：Materials Project、Alexandria、MPtrj、MatPES、OMat24、OC20、OC22、SSSP、GBRV、NOMAD、AFLOW、OQMD、JARVIS、C2DB、Materials Cloud、Zenodo、Figshare、Dryad。
- **T（15 条）**：pymatgen、ASE、phonopy、spglib、PyBaMM、MACE、CHGNet、MatterSim、LAMMPS、Quantum ESPRESSO、CP2K、ORCA、OpenMM、VASP、RDKit。
- **K（12 条）**：缺陷/表面、声子/热输运、电子输运、电池、催化/电化学、相图/热力学、ML 势、XRD、Raman/FTIR、BET、TG/DSC、FAIR/来源追溯。

目录文件：`materials-quality/src/materials_quality/assets/reference_catalog.json`。
加载/校验：`materials-quality/src/materials_quality/assets/reference_catalog.py`。

## 使用方式

```bash
# 列出数据资产
python -m materials_quality.assets.reference_catalog list --type D

# 搜索
python -m materials_quality.assets.reference_catalog list --query "phonon"

# 查看单条
python -m materials_quality.assets.reference_catalog show T:software.pymatgen

# 校验目录
python -m materials_quality.assets.reference_catalog validate

# 查看资产图摘要
python -m materials_quality.assets.reference_catalog graph
```

DSH/MCP 路径还提供只读工具：

- `list_reference_assets`
- `get_reference_asset`
- `search_reference_assets`
- `reference_asset_summary`

## 如何新增条目

1. 在 `reference_catalog.json` 的 `assets` 中追加对象。
2. 至少填写 `id/type/title/domain/provider/license/access_route/access_notes/applicability_scope/out_of_scope_cases/known_limitations`。
3. 参考条目保持 `executable: false`、`availability: "reference-only"`。
4. 如果要链接现有资产，使用 `links`，`kind` 只能是 `DEP/MOUNT/CALL/PART/EVIDENCE/VERIFY`。
5. 运行 `validate` 和 `pytest tests/test_asset_reference_catalog.py`。

## 已知限制

- 首批是**精选核心**，不是 MatOS 的 3,135 条全量；不宣称规模对等。
- 许可与访问信息会变化；每条都带 `source_date`/`catalog_version`，使用前复核。
- 目录不提供下载、挂载、安装或执行；真正使用数据仍需用户授权、凭据和本地环境。
- 不复制 MatOS 资产文本；MatOS 工具继续通过现有 `T:matos.*` adapter 使用。
