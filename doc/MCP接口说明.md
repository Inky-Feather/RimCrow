# RimCrow MCP 接口与使用说明（人工指南）

> **适用范围**：本分支 `feat/rimworld-1.7-mcp` 在 RimWorld 1.7（Waylith）适配的基础上内置了 MCP Server。这是面向评审与自建使用的贡献分支，**不是上游发布版**，不随附官方预编译包；上游现有发布包也不包含 1.7 适配或 MCP Server。
>
> 本文面向**接入 MCP 的人类用户、客户端配置者和二次开发者**，重点讲清楚“怎么接、能做什么、怎么验证”。给 AI Agent 直接照做的操作手册见 [AI 使用说明](./AI使用说明.md)。

## 1. 这是什么

RimCrow MCP Server 把 RimCrow 已有的后端能力以 [Model Context Protocol](https://modelcontextprotocol.io/) 工具的形式提供给外部 CLI 或 AI Agent。客户端启动一个本地 MCP 子进程，双方通过 **stdio** 上的 JSON-RPC 通信；它不监听 HTTP 端口，也不是 SSE 服务。

```text
AI 客户端 / CLI
      │  MCP（stdio）
      ▼
RimCrow MCP Server（backend/mcp_server.py）
      │  复用 backend.api.API（browser 运行模式，无 GUI 实例化）
      ▼
RimCrow 配置的数据目录：档案 / 模组数据库 / 分组 / 日志 / ModsConfig.xml
```

- 传输：仅 `stdio`。`--transport` 当前只接受 `stdio`。
- 规模：**22 个工具** = 9 个只读（含 `wait_event`）+ 10 个写入 + 3 个高风险。
- 工具回传 JSON 文本；写入工具会真正修改当前配置的数据，使用前请先读 [安全与使用边界](#9-安全与使用边界)。

## 2. 环境与前置条件

| 项目 | 要求 |
| --- | --- |
| 已验证平台 | Windows + RimWorld 1.7.5041 |
| 未验证平台 | macOS / Linux（无 1.7 真实样本，不能假定可用） |
| Python | 3.11（项目 `.venv`；依赖由 `uv sync` 安装，含 `mcp>=2.1.1`） |
| 数据准备 | 先在 RimCrow 桌面端配置好游戏路径与至少一个档案；全新环境处于锁定模式，读取工具会返回 `context_healthy=false` 而不是数据 |
| 客户端 | 支持 stdio MCP Server 的客户端；不同客户端的外层配置格式不同 |

> 只想诊断或只读工具时可以只装后端依赖；如果还要启动桌面界面，按 [README](../README.md) 的“分支开发与本地运行”另行构建前端。

## 3. 五分钟上手

以下命令都在 RimCrow 仓库根目录执行（PowerShell 示例）：

```powershell
# 1) 安装 Python 依赖（首次）
uv sync

# 2) 不进入服务循环，只初始化并列出工具（应显示 Total tools: 22）
uv run python -m backend.mcp_server --dry-run

# 3) 用真实 stdio 连接做一次冒烟：可选 __list__ 或某个只读工具
uv run python scripts/smoke_mcp.py __list__
uv run python scripts/smoke_mcp.py list_mods
```

说明：

- 直接启动服务：`uv run python -m backend.mcp_server`（默认 stdio，会一直等待客户端消息，不适合手动在终端里看输出）。
- `scripts/smoke_mcp.py` 会以无窗口 `browser` 运行模式实例化后端，并在仓库根目录创建被 `.gitignore` 忽略的 `data/` 等运行目录、占用一个随机本地端口（退出后释放）。**不要把它指向真实用户档案做写入测试**；写入类测试请用隔离副本或临时数据目录。
- 若使用自行打包的 `rimcrow-mcp.exe`（本分支不随附，详见第 10 节），可设置 `RIMCROW_MCP_COMMAND` 指向 exe，再用同一个冒烟脚本验证：

```powershell
$env:RIMCROW_MCP_COMMAND = 'D:\RimCrow\rimcrow-mcp.exe'
uv run python scripts/smoke_mcp.py __list__
```

## 4. 在 MCP 客户端中注册

### 4.1 从源码运行（推荐用于评审）

通用 stdio 配置字段示意（`mcpServers` 是常见写法，但**不同客户端的外层键名可能不同**，例如某些客户端用 `servers` 或要求用客户端自己的 `mcp add` 命令；请以你的客户端文档为准）：

```json
{
  "mcpServers": {
    "rimcrow": {
      "command": "C:\\path\\to\\RimCrow\\.venv\\Scripts\\python.exe",
      "args": ["-m", "backend.mcp_server"],
      "cwd": "C:\\path\\to\\RimCrow"
    }
  }
}
```

关键点：

- `command` 用**绝对路径**指向仓库 `.venv` 里的 Python（Linux/macOS 为 `.venv/bin/python`，但这些平台未验证）。
- `args` 为 `["-m", "backend.mcp_server"]`；入口会在导入后端之前把项目根设为工作目录，所以 `cwd` 应指向仓库根，保证能找到 `backend` 与数据目录。
- 不需要配置 URL、端口或 API Key。本服务不读取任何内置凭据。

### 4.2 使用自行构建的 exe

```json
{
  "mcpServers": {
    "rimcrow": {
      "command": "D:\\RimCrow\\rimcrow-mcp.exe",
      "args": [],
      "cwd": "D:\\RimCrow"
    }
  }
}
```

冻结后的程序以 **exe 所在目录**作为项目根与数据根：`data/`、配置和日志都相对它解析。因此请把 exe 放在 RimCrow 安装目录（或完整解压后的发布目录）中运行，不要把单独一个 exe 拖到别处后期待它自动找到原安装的数据。exe 必须自行构建，本分支不包含它。

### 4.3 注册后检查

1. 重启客户端或新开会话（工具列表在会话启动时加载）。
2. 调用只读的 `list_mods` 或 `list_profiles`。
3. 若工具未出现，先在终端执行第 3 节的 `--dry-run` 确认服务能启动，再检查客户端的 `command` / `args` / `cwd` 与 stdio 传输配置。

> 客户端可能把工具展示为 `mcp__rimcrow__list_mods` 一类带前缀的名字；前缀和命名转换由客户端决定。本仓库文档统一使用短名（如 `list_mods`）。

## 5. 工具总览

风险标签来自工具描述：**只读**不修改业务状态；**写**会改变数据库、内存态或磁盘；**高风险**影响磁盘导出、作用域或不可恢复的数据。AI 助手操作手册（[AI 使用说明](./AI使用说明.md)）给出每个工具的详细语义、参数约定与确认策略。

### 5.1 只读工具（9）

| 工具 | 参数 | 用途与注意 |
| --- | --- | --- |
| `get_initial_data` | 无 | 全量启动数据（应用信息、设置、模组、分组、加载顺序、健康状态等）。输出很大，适合首次全量同步，之后优先用定向工具 |
| `list_mods` | 无 | 模组核心列表：`all_mods`、`disabled_mods`、`groups`、`active_load_order`、`context_healthy`、健康报告、加载顺序版本令牌等；扫描或写入后用它刷新 |
| `get_load_order` | 无 | 当前档案的磁盘加载顺序详情，返回 `data.version_token`（保存时作为 `base_version_token` 的依据） |
| `list_backups` | `profile_id?` | 列出备份；可按档案 ID 过滤。返回分组的备份条目与档案信息 |
| `list_profiles` | 无 | 列出全部配置档案；`activate_profile` 的 `pid` 从这里取 |
| `read_logs` | `log_type, filename, page?, page_size?, profile_scope?` | 分页读取 RimCrow 应用日志或游戏日志；详见 5.4 |
| `get_settings_overview` | 无 | 读取当前环境下官方 ModSettings 配置文件总览（只读；失败可能返回 `MOD_SETTINGS.OVERVIEW_FAILED`） |
| `get_groups` | 无 | 全部分组：`group_id`、`name`、`color`、`sort_index`、`mod_ids` 等 |
| `wait_event` | `event_name, timeout?` | 等待后端事件（如 `scan-complete`），配合 `scan_mods`；返回 `status=timeout` 不是错误 |

### 5.2 写入工具（10）

| 工具 | 参数 | 用途与注意 |
| --- | --- | --- |
| `scan_mods` | `specific_paths?, forced_update?, size_check_override?, size_check_paths?` | 触发**后台异步**扫描，立即返回 `started` + `task_id`；完成后需 `wait_event("scan-complete")` 或轮询 `list_mods` |
| `sort_mods` | `active_ids` | 对给定激活列表做**试算**，返回 `sorted_ids`、`auto_activated`、`warnings`；**本身不保存** |
| `save_load_order` | `active_ids, is_dirty?, base_version_token?` | 将完整目标激活列表保存到 `ModsConfig.xml`，带磁盘版本令牌冲突保护；写前必须重新读取最新令牌 |
| `update_mod_data` | `package_id, data_dict` | 合并更新单个模组的用户自定义数据（别名/标签/备注/颜色等，键以 `list_mods` 现有数据为准） |
| `create_group` | `name, color` | 新建分组；颜色用十六进制，如 `#FF8800` |
| `update_group` | `group_id, updates` | 更新分组属性；`updates` 可含 `name`、`color`、`is_expanded` |
| `add_mods_to_group` | `group_id, mod_ids` | 把模组加入分组；`mod_ids` 为 `package_id` 列表 |
| `remove_mods_from_group` | `group_id, mod_ids` | 把模组移出分组；`mod_ids` 为 `package_id` 列表 |
| `reorder_group_content` | `group_id, mod_id_list` | 重排分组内模组显示顺序；`mod_id_list` 必须是该分组**完整目标顺序** |
| `reorder_groups` | `group_id_list` | 重排分组列表显示顺序；`group_id_list` 是**完整目标顺序** |

### 5.3 高风险工具（3）

| 工具 | 参数 | 用途与注意 |
| --- | --- | --- |
| `create_backup` | `path, target_dir, profile_id?` | **把已有备份另存到指定目录**（复制并自动生成唯一文件名），不是“新建备份”；`target_dir` 必须已存在。会写磁盘 |
| `activate_profile` | `pid` | 切换当前档案，影响后续所有工具的作用域；失败时会尝试回退到 `default` 并返回错误码；切换后必须重新读取模组与加载顺序 |
| `delete_group` | `group_id` | 删除分组及其成员归属关系，不可恢复；请先 `get_groups` 核对 `group_id` 并取得用户明确确认 |

### 5.4 读日志：`read_logs`

- `log_type = "app"`：读取 RimCrow 自己的应用日志（`data/logs/app.log*`）。
- 其他 `log_type`（建议 `"game"`）：读取 RimWorld/RimCrow 游戏日志。当前支持的文件名固定为：
  `RimCrow_Realtime.log`、`RimCrow_Realtime-prev.log`、`Player.log`、`Player-prev.log`。
- 当前 MCP 工具集**没有** `list_log_files`（旧版工具描述中若仍出现该名字，是历史残留，不要调用）。
- `RimCrow_Realtime*.log` 来自辅助工具模组的实时事件流（Companion/JSONL 桥），在 1.7 上**尚未完成实机验证**；未启用 Companion 时它可能为空或不存在。普通 `Player.log` 的 1.7 Waylith 解析已实测可用。
- 1.7 的 `Player.log` 位于 RimWorld 默认用户数据目录；用 `-savedatafolder` 启动只改变存档目录，不会把 `Player.log` 移过去。
- 分页从 `page=1` 开始，`page_size` 默认 1000；返回 `data.status`、`data.blocks`、`data.has_more`、`data.total_pages`、`data.current_page`。文件不存在/读取失败返回错误信封，典型 `error_code` 为 `LOG.PAGE_READ_FAILED` 或 `LOG.PAGE_READ_EXCEPTION`；“游戏环境未就绪”可能是 warning 而不是 error。

## 6. 返回格式与错误处理

工具调用结果是一个 JSON 文本（不是结构化对象），典型信封：

```json
{
  "status": "success",
  "message": "…可选的人类可读消息…",
  "data": {}
}
```

- `status` 可能为 `success`、`warning`、`error`；`wait_event` 超时返回 `{"status":"timeout","data":{"event":"scan-complete"}}`。
- 错误/警告信封常见字段：`message`、`user_message`、`error_code`、`error_type`、`error_id`、`detail`、`data`。**真实后端的错误码字段是 `error_code`**，不是 `code`；测试替身或旧示例中的 `code` 不要当作契约。
- 包装层捕获到未预期异常时可能只返回 `{status:"error", message:"ExceptionType: …", data:null}`，没有 `error_code`。
- 磁盘加载顺序冲突、备份失败等可能以 `warning` 返回并带冲突/错误码；不要把 `status=success` 当作“业务操作一定完全成功”，要检查 `status` 与 `data`（例如 `saved`）。
- 写入前先读取；写入失败后先重新读取状态，不要用旧令牌/旧 ID 盲目重试。

## 7. 典型使用场景

### 7.1 只读诊断（不修改任何东西）

1. `list_mods()`：确认 `status` 为 success 且 `data.context_healthy` 为 true，读取 `health_report` 与模组概况。
2. `get_load_order()`：查看加载顺序、警告/错误与 `data.version_token`。
3. `read_logs(log_type="game", filename="Player.log", page=1, page_size=50)`：查看 1.7 Waylith 日志分块；必要时翻页或改看 `Player-prev.log`、`app.log`。
4. 输出问题摘要、证据与建议；未经确认不调用写入工具。

### 7.2 自动排序并保存（有前置确认）

1. 读取当前激活列表（来自 `get_load_order().data.active_ids` 或 `list_mods().data.active_load_order`），确保是完整列表。
2. `sort_mods(active_ids=当前完整激活列表)` 得到 `data.sorted_ids`、`data.auto_activated`、`data.warnings`；这是试算，未写盘。
3. 向用户展示拟变更摘要，取得明确同意。
4. 保存前重新 `get_load_order()`，取最新的 `data.version_token`。
5. `save_load_order(active_ids=已确认的完整激活列表, base_version_token=最新令牌)`；检查 `data.saved`。
6. 重新读取 `get_load_order()` / `list_mods()` 核实保存结果。若返回冲突 warning，重新读取并把新差异交给用户决定，不要拿旧令牌重试。

### 7.3 后台扫描后刷新

```text
scan_mods()  → status=started / data.task_id
wait_event("scan-complete", timeout=40)  → 等完成事件
list_mods()  → 刷新模组列表
```

- `wait_event` 消费事件队列：**队列里已存在的匹配事件会立即命中**；等待过程中到达的不相关事件会被消费丢弃；超时只说明本次未等到，不代表扫描失败，可能只是还没完成。稍后重读 `list_mods` 或再次等待。
- 部分 MCP 客户端单次工具调用约 60 秒超时，建议显式 `timeout` 不超过 50 秒。

### 7.4 分组维护

`get_groups()` → 确认 `group_id` / `package_id` → `create_group` / `update_group` / `add_mods_to_group` / `remove_mods_from_group` / `reorder_*` → 重新 `get_groups()` 验证。删除分组前必须让用户明确确认具体分组，因为 `delete_group` 不可恢复。

### 7.5 另存已有备份

`create_backup` 的实际行为是**复制一份已经存在的备份文件到另一个目录**：先 `list_backups()` 取得已有备份的 `path`，确认 `target_dir` 是已存在目录，再调用 `create_backup(path=已有备份路径, target_dir=目标目录)`。当前 MCP 工具集未暴露“新建备份”或“恢复备份”的工具。

### 7.6 切换游戏档案

`list_profiles()` → 确认要切换的档案 ID → `activate_profile(pid)`。成功后读取返回的 `data.profile/context/settings`，并立即重新调用 `list_mods()` 与 `get_load_order()`；失败时后端会尝试回退到 `default`，返回 `error_code=PROFILE.ACTIVATE_FAILED` 或 `PROFILE.ACTIVATE_FALLBACK_FAILED`，此时后续操作可能已经落在 `default` 档案上，必须重新读取当前上下文。

## 8. 人工接入自查与常见问题

| 现象 | 检查 |
| --- | --- |
| 客户端里看不到工具 | 先跑 `uv run python -m backend.mcp_server --dry-run`；确认客户端配置的是 stdio 的 `command/args/cwd`，不是 HTTP URL；修改后重启客户端或新开会话 |
| 工具返回 `context_healthy=false` 或列表为空 | 全新/路径失效的环境处于锁定模式。先在桌面端配置游戏路径与档案，再用 `list_profiles` / `activate_profile`；切换后重读 |
| `read_logs` 报文件不存在 | 确认 `filename` 在固定支持列表内；`RimCrow_Realtime.log` 为空通常是没有启用 Companion 实时桥；可改读 `Player.log`、`Player-prev.log` 或 `log_type="app"` 的 `app.log` |
| `save_load_order` 返回冲突警告 | 磁盘加载顺序在读取后被外部修改。重新 `get_load_order()` 获取最新 `version_token`，重新比较并向用户确认；不要复用旧令牌 |
| `create_backup` 没有生成新备份 | 它的真实语义是另存已有备份；要新建备份请使用桌面端功能（MCP 当前未暴露） |
| 保存返回成功但结果不符 | 写入后用 `get_load_order` / `list_mods` / `get_groups` 重新读取确认；不要把工具调用发出当作成功 |
| Windows 上跑测试提示临时目录权限错误 | 这是环境问题；用可写的 `--basetemp` 或修正 `TEMP/TMP` 后重跑，不要修改测试断言绕过 |

## 9. 安全与使用边界

- 本服务以当前进程用户权限读写 RimCrow 配置的数据；只在可信的本机客户端中启用，不要把工具输出中的本地路径/日志发到不可信位置。
- **只读工具**适合随时诊断；**写入工具**会改数据库或文件；**高风险工具**可能写磁盘、切换作用域或不可恢复。对 AI Agent，要求其先展示方案并获得确认再写入；人类用户也应先备份/核实目标再操作。
- 桌面端与 MCP 进程不要同时修改同一档案：先完成一边的保存/扫描，再在另一边重新读取状态。
- 模组安装/卸载、新建或恢复备份、创建/删除档案等没有对应的 MCP 工具，应使用桌面端或人工流程，不要臆造工具名或直接手改 `ModsConfig.xml`。
- 自动化测试请使用隔离副本、临时 profile 或临时数据目录，不要拿真实档案做写入试验。

## 10. 自建打包说明（可选）

本分支不随附官方预编译包，上游发布包也不含 MCP Server。`pack_pyinstaller.py` / `pack_nuitka.py` 是上游沿用/本地自建发布包的参考脚本；`scripts/mcp_entry.py` 是 MCP Server 的打包入口（必须放在 `backend/` 外，避免 `backend/platform` 遮蔽标准库 `platform`）。自行构建的 `rimcrow-mcp.exe` 可放在 RimCrow 安装目录中，通过第 4.2 节方式注册。冻结/打包产物的实机验证范围以你的实际构建和测试记录为准，不要在评审中把自建包称作官方发布。

## 11. 验证状态（截至本分支整理时）

验证环境：Windows + RimWorld 1.7.5041。以下为仓库内已有验证证据的汇总，不代表 macOS / Linux 或其他游戏版本：

| 项目 | 结果 |
| --- | --- |
| MCP 工具注册 | 22 个工具（9 只读含 `wait_event` + 10 写 + 3 高风险）；stdio 握手与 `--dry-run` 通过 |
| 后端目标测试 | `tests/test_mcp_server.py` + `tests/test_profile_and_scanner.py`：**188 passed, 12 subtests passed** |
| 后端全量测试 | **1346 passed, 1 failed, 131 subtests passed**；唯一失败为既有 macOS 打包模拟用例 `tests/test_pack_pyinstaller.py::TestPackPyInstaller::test_pack_application_uses_macos_onedir_and_skips_windows_options`，与 MCP/1.7 改动无关，未通过放宽断言掩盖 |
| 前端版本兼容 | `versionCompat` 测试 **50 passed**（命令：`node --test --experimental-loader ./tests/esm-loader.mjs tests/versionCompat.test.mjs`） |
| 真实 1.7 数据只读 MCP | 隔离沙箱副本上 stdio 正常、22 工具可列出；`get_initial_data` / `list_mods` 的 `context_healthy` 一致为 true，`game_version=1.7.5041 rev1065`；`Player-prev.log`（18 页/360 块，ERROR 116 / WARN 74 / INFO 170，时间戳正常、含栈样本 359）与 `Player.log`（首页 20 块，总页数 501，时间戳正常 20）分页解析通过 |
| 桌面 GUI 冒烟 | 隔离副本 + 独立临时 profile，从 GUI 启动 RimWorld 1.7.5041 到主菜单；静默页正常进入，日志页可读取新生成的 `Player.log` 并展开 Waylith 堆栈 |
| 写入类工具 | 仅自动化测试与临时副本验证，未在真实用户档案或发布包上执行写入测试 |
| 未验证项 | macOS / Linux 1.7 适配；辅助工具模组的 1.7 Companion/JSONL 实时事件桥实机验证；打包 exe 不属于本分支交付，需自行按实际构建验证 |

> 全量测试中的唯一失败和上述未验证项是**已知限制**，不应在报告或 PR 中写成“全部通过”。

## 12. 开发与测试入口

```powershell
# MCP 目标回归
uv run pytest tests/test_mcp_server.py tests/test_profile_and_scanner.py -q

# 全量后端测试（如 Windows 临时目录受限，加 --basetemp <可写目录>）
uv run pytest tests -q

# MCP 冒烟
uv run python scripts/smoke_mcp.py __list__
uv run python scripts/smoke_mcp.py list_mods

# 前端版本兼容测试（在 frontend/ 目录）
node --test --experimental-loader ./tests/esm-loader.mjs tests/versionCompat.test.mjs
```

更多分支运行、前端构建、上游差异与 1.7 适配状态见 [README](../README.md) 与 [README_EN](../README_EN.md)。

---

*本文档面向人类；AI Agent 请继续阅读 [AI 使用说明](./AI使用说明.md)。*
