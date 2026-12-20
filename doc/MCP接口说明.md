# RimCrow MCP 接口说明

> **分支说明**：本文档属于贡献分支 `feat/rimworld-1.7-mcp`（基于上游 `Inky-Feather/RimCrow` `main`，在 1.7 适配基础上集成内置 MCP Server）。本分支用于向上游提交 PR 评审，不是上游发布版，不随附官方预编译发布包；上游现有发布包也不包含 MCP Server 或 1.7 适配。运行方式见仓库根 [README](../README.md)，助手侧操作手册见 [AI使用说明](./AI使用说明.md)。

RimCrow 内置一个 **MCP Server**(Model Context Protocol,stdio 传输),让 ZCode 这类 CLI agent 不依赖桌面 GUI,直接读取应用数据并替用户执行操作。

- 代码：`backend/mcp_server.py`
- 冒烟脚本：`scripts/smoke_mcp.py`
- 测试：`tests/test_mcp_server.py`
- 依赖：`mcp>=2.1.1`(已加入 pyproject.toml)
- 适用分支：`feat/rimworld-1.7-mcp`（RimWorld 1.7 适配 + MCP Server 统一分支），见下方「1.7 适配与验证范围」

---

## 1.7 适配与验证范围

- 本分支在 1.7 适配基础上集成内置 MCP Server：Waylith 引擎 `Player.log` 解析、版本继承兼容口径（规则判定/导入校验/工坊筛选）、`get_initial_data` 顶层 `data.context_healthy` 健康状态口径修正、版本号 `0.24.20`，并保留 MCP Server 22 个工具与事件桥。
- **已验证平台：Windows**（RimWorld 1.7.5041）。
  - **自动化测试**：`tests/test_mcp_server.py` 15 项通过；`get_initial_data` 的 `context_healthy` 口径回归 3 项通过（与 MCP 套件合计 18 passed）；后端 Waylith `Player.log` 解析与版本继承口径有自动化测试。
  - **MCP 入口与协议**：`scripts/smoke_mcp.py __list__` 返回 22 个工具、`list_profiles` 返回 `success`；stdio JSON-RPC 握手与工具调用通过。
  - **实数据只读验证**：在隔离沙箱中，用真实 1.7 数据副本完成只读工具级验证（`get_initial_data`、`list_mods`、`list_profiles`、`get_load_order`、`list_backups`、`get_groups`、`get_settings_overview`、`read_logs` 等）；健康档案返回 `healthy=true`、`game_version=1.7.5041 rev1065`，`get_initial_data` 顶层 `data.context_healthy` 已与 `list_mods.data.context_healthy` 一致为 `true`；`Player-prev.log` 分页解析时间戳/级别/堆栈正常。写入类工具只在自动化测试与临时副本中验证，未对用户真实档案执行写入。
  - **桌面 GUI 联动**：在隔离副本与新建的独立临时 profile 中，从桌面界面两次启动 RimWorld 1.7.5041 到主菜单（`-savedatafolder` 指向临时 profile），RimCrow 自动进入静默页，点击「查看游戏日志」读取到新生成的 1.7 `Player.log`（含时间戳、级别与堆栈）；未对发布包或用户真实 Default 档案做写入测试。
  - **完整套件参考**：统一分支全量后端套件 `1346 passed / 1 failed / 131 subtests passed`；唯一失败为与本分支无关的既有 `tests/test_pack_pyinstaller.py::TestPackPyInstaller::test_pack_application_uses_macos_onedir_and_skips_windows_options`。目标回归集 18 passed。
- **macOS / Linux：未验证**。尚未取得这两个平台的 RimWorld 1.7 样本，不承诺 1.7 适配。
- **已知限制**：
  - 辅助工具模组的实时日志流（`RimCrow_Realtime.log` 的 JSONL 事件桥）未在 1.7 实机验证：辅助工具模组不随主仓提供，且在本分支的临时 profile 中未启用；`wait_event` / `read_logs` 仅通过自动化测试与隔离副本的 `Player.log` 读取验证。
  - 全新未配置档案的环境处于锁定模式，读取类工具可能返回 `context_healthy=False`（该语义按设计保留，不是缺陷）；1.7 的 `-savedatafolder` 不改变 `Player.log` 的默认写入位置；`-popupwindow` 仅验证可随参启动，窗口外观未做视觉验证。
  - 本分支只通过源码方式验证，未重新生成、签名或验证冻结的发布包。

---

## 工作原理

MCP Server 以独立进程运行,内部以 `runtime_mode="browser"` 无窗口实例化 `backend.api.API`(与 `main.py --browser` 模式同一路径),把精选的 API 方法动态注册成 MCP 工具。工具入参的 JSON Schema 从 API 方法签名自动生成;所有返回统一为 `ApiResponse` envelope 的 JSON 字符串：

```json
{ "status": "success", "message": "", "data": { ... } }
```

失败时带 `code`(如 `SORT.AUTO_SORT_FAILED`)与 `error_id`(10 位短码,可据此在系统日志中定位)。

与桌面应用**共享同一个 SQLite 数据库**(WAL 模式),桌面没开也能查询;两者同时写库时有 30s busy-timeout 兜底。

---

## 在 ZCode 中注册

在 ZCode 的 MCP server 配置中新增(stdio):

| 配置项 | 值 |
|--------|-----|
| 类型 | stdio |
| command | `<项目根>\.venv\Scripts\python.exe`（或 `uv run python`） |
| args | `-m backend.mcp_server` |
| cwd | `<项目根>`（必须为项目根,数据目录依赖它；替换为本机实际绝对路径） |

命令行手动启动(调试):

```bash
cd <项目根>
uv run python -m backend.mcp_server            # 进入服务
uv run python -m backend.mcp_server --dry-run  # 只打印工具清单后退出
```

> 注意:启动时 backend 会创建 `data/` 目录、`file_mgr` 会占用一个随机本地端口,均为预期行为。

---

## 工具清单

共 22 个工具,按风险分级:

### 只读

| 工具 | 参数 | 说明 |
|------|------|------|
| `get_initial_data` | 无 | 全量启动数据(设置/模组/分组/顺序)。**输出较大**,首次使用 |
| `list_mods` | 无 | 模组列表核心数据(all_mods / disabled_mods / groups / active_load_order) |
| `get_load_order` | 无 | 当前档案加载顺序 |
| `list_backups` | `profile_id?` | 备份列表 |
| `list_profiles` | 无 | 游戏档案列表 |
| `read_logs` | `log_type, filename, page?, page_size?, profile_scope?` | 系统日志分页读取(JSONL) |
| `get_settings_overview` | 无 | 模组设置概览 |
| `get_groups` | 无 | 全部分组及其模组归属(group_id/name/color/mod_ids) |
| `wait_event` | `event_name, timeout?` | 等待后端事件(如 `scan-complete`),超时返回 timeout |

### 写(修改应用状态)

| 工具 | 参数 | 说明 |
|------|------|------|
| `scan_mods` | `specific_paths?, forced_update?, size_check_override?, size_check_paths?` | 后台扫描模组,**立即返回已启动**;完成后用 `wait_event("scan-complete")` 或轮询 `list_mods` |
| `sort_mods` | `active_ids` | 自动排序,返回 sorted_ids / warnings(试算不落盘) |
| `save_load_order` | `active_ids, is_dirty?, base_version_token?` | 保存激活列表到 ModsConfig.xml(带磁盘冲突保护) |
| `update_mod_data` | `package_id, data_dict` | 更新模组自定义数据(别名/标签/备注/颜色) |
| `create_group` | `name, color` | 创建分组(color 为十六进制如 `#FF0000`) |
| `update_group` | `group_id, updates` | 更新分组属性(重命名/改色/折叠,updates 含 name/color/is_expanded) |
| `add_mods_to_group` | `group_id, mod_ids` | 把模组(package_id)加入分组 |
| `remove_mods_from_group` | `group_id, mod_ids` | 从分组移除模组 |
| `reorder_group_content` | `group_id, mod_id_list` | 重排分组内模组顺序 |
| `reorder_groups` | `group_id_list` | 重排分组列表顺序 |

### 高风险(影响磁盘或作用域)

| 工具 | 参数 | 说明 |
|------|------|------|
| `create_backup` | `path, target_dir, profile_id?` | 备份加载顺序为文件到指定目录,会写磁盘 |
| `activate_profile` | `pid` | 切换游戏档案,影响后续所有操作作用域 |
| `delete_group` | `group_id` | 删除分组(含模组归属关系),不可恢复 |

---

## 使用要点

- **先读后写**：执行写操作前先 `list_profiles` / `list_mods` 确认目标档案与模组 ID。
- **保存顺序**：`save_load_order` 的 `active_ids` 是**完整目标列表**;若拿到过 `base_version_token`(磁盘版本令牌)请带上,否则磁盘上若有更新会返回冲突。
- **异步扫描**：`scan_mods` 立即返回,不要立即读 `list_mods`;用 `wait_event("scan-complete", timeout=120)` 等完成再刷新。
- **大数据**：`get_initial_data` 可能超过单条输出限制,优先用 `list_mods` 等定向工具。
- **锁定模式**：全新环境未配置游戏档案时,读取类工具会返回 `context_healthy=False` 而非数据;先在桌面应用里完成档案配置。
- **并发**：桌面应用正在执行写操作时,MCP 写库可能等待(最多 30s);避免同时写。

---

## 开发与测试

```bash
uv run --frozen python -m pytest tests/test_mcp_server.py -q   # 单元测试（15 项）
uv run --frozen python scripts/smoke_mcp.py __list__            # 冒烟：只列出 22 个工具
uv run --frozen python scripts/smoke_mcp.py list_profiles       # 冒烟：调用只读工具
```

> 冒烟脚本会实例化无窗口后端，在仓库根目录生成 `data/` 等运行目录（已在 `.gitignore` 中），并占用一个随机本地端口；退出后进程释放端口。

新增工具步骤：
1. 在 `backend/mcp_server.py` 的 `TOOL_SPECS` 增加一条(方法名须在 `get_available_methods` 白名单内);
2. 在 `tests/test_mcp_server.py` 的 `FakeAPI` 补对应方法;
3. 跑测试 + `--dry-run` 确认注册。

已知限制：未加类型注解的 API 参数在 schema 中显示为 `string`(MCP SDK 默认行为);`mcp` SDK 若升级大版本,`MCPServer` API 可能变化,测试会兜住。
