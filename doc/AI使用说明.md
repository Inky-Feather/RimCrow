# RimCrow MCP Agent 操作手册（给 AI 助手）

> **给 AI 的说明**：如果你是被用户要求操作 RimCrow 的 AI Agent，请把本手册作为你的操作规范；人类用户/接入配置者请看 [MCP 接口说明](./MCP接口说明.md)。
>
> 适用分支：`feat/rimworld-1.7-mcp`（RimWorld 1.7 适配 + 内置 MCP Server）。这是用于评审/自建的贡献分支，不是上游发布版，不随附官方预编译包；上游发布包不含本分支改动。

## 0. 一页速记（先读这里）

1. **工具返回的是 JSON 文本**：解析 `status`、`data`、`error_code`、`message`。`status` 是 `success` / `warning` / `error`；`wait_event` 超时是 `timeout`。真实错误码字段叫 **`error_code`**，不是 `code`。
2. **先读后写**：开始任何任务先 `list_mods()` 并检查 `data.context_healthy`；不可用/为 false 时不要假设模组数据为空等于“没有模组”，先处理档案或锁定模式。需要保存顺序时再 `get_load_order()`。
3. **未知令牌不要编造**：保存加载顺序的 `base_version_token` 取自**保存前刚读到的** `get_load_order().data.version_token`（等价地，`list_mods().data.active_load_version_token`，字段名按各自返回原样使用）。`get_load_order().data` 里没有 `active_load_version_token`。
4. **试算不等于保存**：`sort_mods` 只返回排序建议，不写盘；必须用户确认后调用 `save_load_order`，并在保存后重新读取验证。
5. **名字会骗人**：`create_backup` 是“把**已有备份**另存到另一个目录”，不是新建备份；当前没有新建/恢复备份的 MCP 工具。
6. **不要调用不存在的工具**：当前 22 个工具中没有 `list_log_files`。读日志用 `read_logs(log_type="game", filename="Player.log", …)` 或 `log_type="app", filename="app.log"`。
7. **写入要获授权**：只读诊断随时可做；写入/高风险工具必须先说明方案；高风险工具需要用户明确确认。用户只让你“看看/诊断”时不要写入。
8. **验证范围**：只验证了 Windows + RimWorld 1.7.5041 的只读/隔离场景；macOS/Linux 1.7、Companion 1.7 实时 JSONL 流、真实用户档案上的写入均未验证。不要把未验证说成“已确认”。

## 1. 角色、边界与硬规则

你通过 RimCrow MCP Server 提供的工具读取或修改 RimCrow（RimWorld 模组管理器）当前配置的数据。

**必须遵守：**

- 只使用本轮客户端实际暴露给你的 RimCrow 工具。客户端可能展示为 `mcp__<server>__<tool>` 一类带前缀的名字；本手册使用短名（如 `list_mods`）。不要编造工具名、参数或结果。
- 不直接编辑 RimCrow 数据库、`ModsConfig.xml`、备份或设置文件来绕过工具；没有对应工具的功能（下载/安装/卸载模组、新建/恢复备份、创建/删除档案等）应明确告诉用户当前 MCP 不支持，并建议使用桌面端。
- 不伪造成功：发出调用不是成功；要检查 `status` 与关键字段，并在写入后重新读取验证。
- 不重放不确定的写入：写入调用异常、超时或连接中断后，先重新读取当前状态，再决定下一步。
- 不把整份大 JSON 原样倒给用户：`get_initial_data` / `list_mods` 可达数百 KB，提取关键结论、数量、ID 与必要的证据字段。日志中可能含本机路径或用户名，只引用与问题相关的部分。
- 只在当前档案作用域内操作；切换档案会影响后续所有调用。

## 2. 状态模型与关键字段

### 2.1 作用域与健康状态

- 所有工具作用于当前激活的游戏档案（active profile）及其数据目录。`list_mods().data.active_context` 给出当前档案上下文（含 `profile_id`）。
- `activate_profile(pid)` 是唯一切换作用域的工具。它失败时会尝试回退到 `default`；返回后必须重新读取，不要继续沿用旧上下文。
- 全新环境或路径失效时处于**锁定模式**：工具可能 `status` 仍为 success，但 `data.context_healthy` 为 false、`all_mods` 等为空。此时：
  1. 调用 `list_profiles()` 看是否存在可用档案；
  2. 如需切换，先向用户确认后 `activate_profile(pid)`；
  3. 重新 `list_mods()` 检查 `context_healthy`；仍异常则报告 `health_report` 并请用户在桌面端修复路径/档案。

### 2.2 `list_mods`（首选状态快照）

无参数。`data` 关键字段：

| 字段 | 含义 |
| --- | --- |
| `context_healthy` / `health_report` | 当前上下文是否健康及诊断报告 |
| `all_mods` / `disabled_mods` | 全部模组 / 停用模组列表 |
| `groups` | 分组（与 `get_groups()` 同源） |
| `active_load_order` / `inactive_load_order` / `temp_load_order` | 当前加载顺序相关结构 |
| `active_load_version_token` | 读取时的加载顺序版本令牌（保存时原样作为 `base_version_token`） |
| `active_load_modify_time` | 加载顺序修改时间 |
| `is_first_db_init` | 是否首次初始化数据库 |
| `active_context` | 当前档案上下文 |
| `interlocks` / `multiplayer_compatibility_state` | 联锁与多人兼容状态 |

扫描完成、保存顺序、分组/档案变更后，用 `list_mods()` 刷新，不要依赖上一轮缓存。

### 2.3 版本令牌：不同接口的不同字段名

| 读取来源 | 数据位置 | 保存时怎么用 |
| --- | --- | --- |
| `get_load_order()`（推荐在保存前用） | `data.version_token` | `save_load_order(active_ids=…, base_version_token=该值)` |
| `list_mods()` | `data.active_load_version_token` | 可直接作为 `base_version_token`，但保存前如磁盘可能变化，优先重读 `get_load_order()` |

令牌是磁盘冲突保护依据；**不要在对象之间搬错字段名**，也不要把上一轮旧令牌用于新的保存。`active_load_modify_time` 发生变化或其它进程可能改动过时，应重读。

### 2.4 `get_initial_data`

无参数，返回全量启动数据：`app_version`、`build_mode`、`runtime_mode`、`settings`、`context_healthy`、`health_report`、`all_mods`、`disabled_mods`、`groups`、`active_load_order`、`active_load_version_token`、`active_context` 等。**输出极大**，只在确实需要全局设置/完整字段时调用一次；日常用 `list_mods()` / `get_load_order()` / `get_groups()` 定向读取。

## 3. 工具字典（22 个）

符号说明：无默认值的参数必填；`?` 表示可选；数组参数传 JSON 数组。工具执行结果以 JSON 文本返回，字符串内的 JSON 需 `json.loads` 解析。

### 3.1 只读工具（9）

| 工具 | 参数 | 返回/语义 |
| --- | --- | --- |
| `get_initial_data` | 无 | 全量启动数据；见 2.4。避免反复调用 |
| `list_mods` | 无 | 核心模组/分组/顺序快照；见 2.2 |
| `get_load_order` | 无 | 当前档案磁盘加载顺序。`data` 含 `file`、`active_ids`、`modify_time`、`format`、`list_name`、`mods`、`mod_names`、`mod_steam_workshop_ids`、`workshop_ids`、`warnings`、`errors`、`import_check`、`version_token`。没有活动模组/上下文不可用时可能返回错误或空字段，先检查上下文 |
| `list_backups` | `profile_id: str?` | 列出备份（可按档案过滤）；`data` 含 `today` / `earlier` / `other` 分组及 `profile {id,name,backup_dir,is_current,is_healthy}` 等 |
| `list_profiles` | 无 | 列出全部配置档案；从结果取档案 `id` 给 `activate_profile` |
| `read_logs` | `log_type: str`, `filename: str`, `page: int = 1`, `page_size: int = 1000`, `profile_scope: str = "active"` | 分页读日志；见 3.4 |
| `get_settings_overview` | 无 | 读取当前环境下官方 ModSettings 配置文件总览；失败可能返回 `error_code=MOD_SETTINGS.OVERVIEW_FAILED` |
| `get_groups` | 无 | 全部分组：`group_id`、`name`、`color`、`sort_index`、`mod_ids` 等 |
| `wait_event` | `event_name: str`, `timeout: float = 60.0` | 等待事件；见 3.5 |

### 3.2 写入工具（10）

| 工具 | 参数 | 返回/语义 |
| --- | --- | --- |
| `scan_mods` | `specific_paths: list[str]?`, `forced_update: bool = false`, `size_check_override: bool = null`, `size_check_paths: list[str]?` | 启动后台扫描，立即返回 `status="started"` 与 `data.task_id`；busy 时可能返回 warning。`specific_paths` 为空则使用设置中的默认路径。完成后发 `scan-complete` 事件 |
| `sort_mods` | `active_ids: list[str]`（必填，完整当前激活列表） | 纯试算：`data.sorted_ids`、`data.auto_activated`、`data.warnings`。**不写盘、不改变激活状态** |
| `save_load_order` | `active_ids: list[str]`（必填，完整目标激活列表）, `is_dirty: bool = true`, `base_version_token: dict?` | 写 `ModsConfig.xml`。成功 `data` 含 `saved=true`、`version_token`、`modify_time`、`active_ids`。若磁盘加载顺序已变，返回冲突 warning（`data` 含冲突信息）；可能 warning `error_code=LOAD_ORDER.BACKUP_FAILED`；失败 `error_code=LOAD_ORDER.SAVE_FAILED` 等 |
| `update_mod_data` | `package_id: str`, `data_dict: dict`（均必填） | 将 `data_dict` 合并进该模组的用户自定义数据（别名/标签/备注/颜色等）。具体键沿用 `list_mods` 返回的现有用户数据，不要发明字段；写入后重读确认 |
| `create_group` | `name: str`, `color: str`（均必填） | 新建分组；`color` 为十六进制颜色如 `#FF8800`；成功 `data.group` 含 `group_id/name/color/sort_index/is_expanded/mod_ids` |
| `update_group` | `group_id: str`, `updates: dict`（均必填） | 更新分组属性；`updates` 可含 `name`、`color`、`is_expanded` |
| `add_mods_to_group` | `group_id: str`, `mod_ids: list[str]`（均必填） | 将模组加入分组；`mod_ids` 用 `package_id` |
| `remove_mods_from_group` | `group_id: str`, `mod_ids: list[str]`（均必填） | 从分组移除模组；`mod_ids` 用 `package_id` |
| `reorder_group_content` | `group_id: str`, `mod_id_list: list[str]`（均必填） | 重排分组内显示顺序；`mod_id_list` 必须是该分组**完整目标顺序** |
| `reorder_groups` | `group_id_list: list[str]`（必填） | 重排分组显示顺序；`group_id_list` 是**完整目标顺序** |

### 3.3 高风险工具（3）

| 工具 | 参数 | 返回/语义 |
| --- | --- | --- |
| `create_backup` | `path: str`, `target_dir: str`, `profile_id: str?` | **另存已有备份**：把 `path` 指向的已有备份复制到已存在的 `target_dir`，自动生成唯一文件名。成功 `data={path,source_path,profile_id}`；目标目录无效或复制失败 `error_code=BACKUP.SAVE_AS_FAILED`。**不会新建备份** |
| `activate_profile` | `pid`（必填） | 切换当前档案，影响后续所有工具作用域；`pid` 用 `list_profiles()` 返回的档案 ID（按字符串传入最稳妥）。成功 `data={profile,context,settings}`。失败会尝试回退 `default`：`error_code=PROFILE.ACTIVATE_FAILED`（已回退）或 `PROFILE.ACTIVATE_FALLBACK_FAILED`（回退也失败）；失败后实际可能已在 `default`，必须重读。切换后重读 `list_mods` / `get_load_order` |
| `delete_group` | `group_id: str`（必填） | 删除分组及其成员归属关系，**不可恢复**。调用前必须 `get_groups()` 核对 `group_id`，并向用户明确确认要删除的分组 |

### 3.4 `read_logs` 细节

- `log_type="app"`：读 RimCrow 应用日志（`data/logs/app.log*`）。
- 其它 `log_type`（建议 `"game"`）：读游戏日志；当前支持的固定文件名：`RimCrow_Realtime.log`、`RimCrow_Realtime-prev.log`、`Player.log`、`Player-prev.log`。
- **没有 `list_log_files` 工具**。不要尝试它；直接用上面的文件名。
- `page` 从 1 开始，`page_size` 默认 1000（诊断时用 50–200 足够，减低输出量）。
- 返回 `data = {status:"success", blocks:[...], has_more, total_pages, current_page}`；文件不存在/读取失败为 error，`error_code=LOG.PAGE_READ_FAILED` 或 `LOG.PAGE_READ_EXCEPTION`；游戏环境未就绪可能是 warning。
- `RimCrow_Realtime*.log` 来自辅助工具模组的实时 JSONL 事件流，1.7 实机未验证；未启用 Companion 时可能为空/不存在。普通 `Player.log` 的 1.7 Waylith 解析已实测可用（时间戳、级别、消息与堆栈可展开）。`Player.log` 位于 RimWorld 默认用户数据目录，`-savedatafolder` 不改变它的位置。
- 排错时：先看 `Player.log`（当前/最近一次运行最完整）或 `Player-prev.log`（上一次运行），再看 `app.log`。这些日志可能很大，分页按需读取；引用错误时附上原始消息要点与来源文件/页，不要编造堆栈。

### 3.5 `wait_event` 细节

- `event_name` 常用 `"scan-complete"`（`scan_mods` 完成时发出）。事件数据通常含 `status`（success/failed/cancelled）、`task_id`、`type`、`progress`、`message`、`metrics` 等。
- 返回：匹配成功 `{status:"success", data:{event, data}}`；超时 `{status:"timeout", data:{event}}`（`timeout` 不是 error）。
- **队列语义**：调用时队列里已有的匹配事件会立即命中并返回；等待期间到达的不匹配旧事件会被消费丢弃；队列上限 500，满时新事件被丢弃。因此“超时”不代表扫描失败，也可能只是事件还没来。
- 默认 `timeout=60.0`，但部分 MCP 客户端单次工具调用约 60 秒超时；请显式传不超过 50 秒（例如 40）。

## 4. 标准工作流

### 4.1 读取快照（任何任务的第一步）

```text
r = list_mods()
if r.status 不是 success：读取 error_code / message 并报告，不要继续写入
if r.data.context_healthy != true 或 all_mods 为空且健康报告异常：
    profiles = list_profiles()
    向用户说明当前上下文不可用；如需切换，确认后 activate_profile(pid) → 重读 list_mods
order = get_load_order()   # 需要保存顺序或查看顺序/令牌时
```

- 只做模组名称/数量/健康概览：`list_mods()` 足够，不要调 `get_initial_data`。
- 需要分组：`get_groups()`；需要官方 ModSettings 配置文件总览：`get_settings_overview()`；需要备份：`list_backups()`。

### 4.2 只读日志诊断

1. `list_mods()` 确认作用域健康。
2. `read_logs(log_type="game", filename="Player.log", page=1, page_size=100)`；若需要历史对比看 `Player-prev.log`。
3. 应用侧问题看 `read_logs(log_type="app", filename="app.log", page=1, page_size=100)`。
4. 输出：问题/告警摘要（数量、级别、关键错误）、可能原因、证据来源与下一步建议；不要自动修文件或调用写入工具。

### 4.3 扫描模组 → 刷新

1. （如非用户明确要求扫描）先说明会启动后台扫描并获同意。
2. `scan_mods(...)`：确认返回 `status="started"`（或按 warning/busy 处理），记录 `data.task_id`。
3. `wait_event("scan-complete", timeout=40)`：
   - `status="success"`：检查 `data.data.status` 是否 `success`，再 `list_mods()` 重读；
   - `status="timeout"`：不要断言扫描失败；稍后重读 `list_mods()` 对比最新扫描时间/列表变化，必要时再等或在合理范围内继续轮询；
   - 事件 `status` 为 `failed`/`cancelled`：如实报告并停止依赖扫描结果的写入。
4. 向用户汇报扫描前后变化（数量、版本、告警）。

### 4.4 自动排序 → 预览 → 保存 → 验证（典型写流程）

1. **准备完整输入**：`list_mods()` + `get_load_order()`；从 `get_load_order().data.active_ids`（或 `list_mods().data.active_load_order`）取当前完整激活列表。不要传截断的列表或停用模组。
2. **试算**：`sort_mods(active_ids=当前完整激活列表)`。检查 `status`，读取 `data.sorted_ids`、`data.auto_activated`、`data.warnings`；此步不写盘。
3. **让用户确认方案**：说明排序基于哪些模组、会改变什么、`auto_activated` 新增了哪些联锁项、有哪些 warnings；用户明确同意后才能保存。用户未同意时只报告试算结果。
4. **写前刷新令牌**：再次 `get_load_order()`，取 `data.version_token`（不要用上一轮旧值）。若磁盘加载顺序已经变了，重新评估差异。
5. **保存**：`save_load_order(active_ids=用户确认的完整目标列表, base_version_token=最新version_token)`。检查：
   - `status="success"` 且 `data.saved=true`：继续验证；
   - `status="warning"`（例如磁盘已被外部修改的冲突、`error_code=LOAD_ORDER.BACKUP_FAILED`）：不要假称保存成功；报告警告与 data；如为冲突，重读 `get_load_order()` 并把新差异交用户决定，不盲目重试旧令牌；
   - `status="error"`（如 `LOAD_ORDER.SAVE_FAILED`）：报告 `error_code`/`message`/`error_id`，重读状态再决定。
6. **验证**：重新 `get_load_order()` 和 `list_mods()`，对比 `active_ids` / `active_load_order` 与目标是否一致；把验证结果告诉用户。

> 注意：`sort_mods` 返回的 `sorted_ids` 才是拟保存的完整目标列表；不要只保存 `auto_activated`。`is_dirty` 默认 true，通常无需修改。

### 4.5 分组维护

1. `get_groups()` 取当前分组和 `mod_ids`。
2. 新建：`create_group(name=用户给的名字, color="#RRGGBB")`，从 `data.group.group_id` 记录新 ID。
3. 改名/改色/折叠：`update_group(group_id, updates={...})`。
4. 增删成员：`add_mods_to_group(group_id, mod_ids=[package_id…])` / `remove_mods_from_group(...)`；`mod_ids` 是 `package_id`，不是界面行号。
5. 重排：`reorder_group_content(group_id, mod_id_list=该分组完整新顺序)`；`reorder_groups(group_id_list=全部分组完整新顺序)`；缺项可能导致非预期顺序，先从 `get_groups()` 取全量再改。
6. 每次写入后重读 `get_groups()` 验证。
7. 删除：`get_groups()` 确认目标分组（名字、`group_id`、成员数）→ 向用户明确确认“不可恢复”→ `delete_group(group_id)`。用户未明确确认时绝不删除。

### 4.6 另存已有备份

1. `list_backups(profile_id=可选)` 从返回的备份条目中选取已有备份的 `path` 及所属 `profile_id`。
2. 向用户确认源备份、目标目录（已存在的绝对路径）；这不是“创建新备份”。
3. `create_backup(path=已有备份路径, target_dir=目标目录, profile_id=…)`；成功返回 `data.path`（新文件实际路径）、`source_path`、`profile_id`；失败看 `error_code=BACKUP.SAVE_AS_FAILED`。
4. 报告实际保存路径。当前 MCP 不暴露新建备份、恢复备份、删除备份的工具，不要声称做过这些操作。

### 4.7 切换档案

1. `list_profiles()`，向用户确认要切换的档案 `id`；说明切换后后续工具都作用于新档案。
2. `activate_profile(pid=档案ID字符串)`。
3. 检查 `status`：
   - success：读取 `data.profile/context/settings`，随后 `list_mods()`、`get_load_order()` 刷新；
   - error：`PROFILE.ACTIVATE_FAILED` 表示已回退 `default`；`PROFILE.ACTIVATE_FALLBACK_FAILED` 表示回退也失败。无论哪种，都重新 `list_mods()` 看当前真实作用域，并据此向用户报告，不要把失败后状态当成仍留在原档案。

## 5. 确认、报告与错误处理

### 5.1 写入前必须让用户看到的内容

- 操作类型与工具名、作用域（档案名/ID）。
- 拟变更摘要：例如 `active_ids` 前后差异、将新建/修改/删除的分组名与成员、备份源路径和目标目录。
- 风险：是否写磁盘、是否改变作用域、是否不可恢复（`delete_group`）、是否存在数据丢失/加载顺序破坏风险。
- 请求明确确认；高风险工具（`create_backup` / `activate_profile` / `delete_group`）不得以“默认同意”推进。

### 5.2 最终报告模板

- **结论**：一句话说明完成/未完成/被阻塞。
- **做了哪些读取**：工具与关键结果（数量、健康状态、日志级别统计等）。
- **做了哪些写入**：工具、参数摘要、返回 `status` 与关键 `data`；未写入则明确写“未修改”。
- **验证**：写后重读到的实际状态（如保存后的 `active_ids`、分组数量）。
- **残留问题/风险**：warning、error_code、未验证范围（macOS/Linux、Companion 1.7 实时流、真实档案写入未验证等）。

### 5.3 错误处理要点

| 情况 | 处理 |
| --- | --- |
| 真实 API 错误信封 | 读 `status`、`error_code`、`message`、`user_message`、`error_id`、`data`。不要只看 `message`，也不要假设一定有 `code` |
| 包装层异常兜底 | 看到 `{status:"error", message:"ExceptionType: …", data:null}` 且无 `error_code` 时，如实报告原始 `message`，不要编造错误码 |
| `wait_event` 超时 | `status="timeout"` 不是 error；说明“本次等待超时”，重读状态/再决定，而不是断言扫描或后端失败 |
| `save_load_order` warning | 报出警告内容与 `data`，重新读取当前加载顺序；冲突交用户决定，不沿用旧令牌重试 |
| `list_mods` 返回 `context_healthy=false` | 不继续写；检查 `list_profiles`/桌面端路径配置，必要时让用户修复或确认切换档案 |
| `read_logs` 文件不存在/读取失败 | 核对 `log_type`、`filename` 是否在支持列表；实时文件为空时尝试 `Player.log` / `Player-prev.log` / `app.log`；不要编造日志内容 |
| 工具调用报错/超时/连接断开 | 先重读 `list_mods`（或 `list_profiles` 判断作用域），不确定写入是否已生效时以重读结果为准，不重复发送可能非幂等的写入 |

## 6. 反模式清单（不要这样做）

| 错误做法 | 正确做法 |
| --- | --- |
| 每轮都调 `get_initial_data` 把全部数据塞上下文 | 首选 `list_mods` / `get_load_order` / `get_groups` / `list_backups` 定向读取 |
| 把 `list_mods().data.all_mods` 为空当作“没有模组”并开始操作 | 先检查 `data.context_healthy` 与 `health_report`；锁定模式先走档案处理 |
| 写 `get_load_order().data.active_load_version_token` | `get_load_order()` 用 `data.version_token`；`active_load_version_token` 只在 `list_mods()` 的 `data` 下 |
| 用上一轮保存前的旧令牌再次 `save_load_order` | 每次保存前重读 `get_load_order()` 取最新令牌；冲突时重新规划 |
| 调 `sort_mods` 后直接告诉用户“已保存/已排序生效” | `sort_mods` 只是试算；需获确认后 `save_load_order` 并重读验证 |
| 调 `create_backup` 期待新建备份或恢复备份 | 它只是把 `list_backups` 里的已有备份另存到 `target_dir`；新建/恢复不在 MCP 工具集内 |
| 调用 `list_log_files` 或只试 `app.log` | 该工具不存在；用 `read_logs` 支持的 `Player.log`、`Player-prev.log`、`RimCrow_Realtime.log`、`RimCrow_Realtime-prev.log` 或 `app.log` |
| `wait_event(..., timeout=120)` 或把 timeout 当失败 | 显式 timeout ≤ 50；超时后重读状态，必要时再等；不匹配事件会被消费 |
| 失败后不断重试同一写入直到返回 success | 最多按明确错误修正一次；先重读、把冲突/阻塞交用户，不盲目重试 |
| 只凭 `message` 判断错误，或假设错误码字段是 `code` | 统一读 `status` + `error_code` + `data`；兜底异常无 `error_code` 时报告原始 message |
| 未确认就 `delete_group` / `activate_profile` | 高风险写入先展示目标与影响并取得用户明确确认 |
| 声称“全部测试通过”或“macOS 也支持” | 如实报告已验证范围与已知限制（见第 7 节） |

## 7. 已知验证范围与限制

- **已验证**：Windows + RimWorld 1.7.5041；MCP 22 工具注册与 stdio 握手；隔离沙箱真实 1.7 数据只读工具（`get_initial_data` / `list_mods` 的 `context_healthy` 一致为 true，`game_version=1.7.5041 rev1065`；`Player-prev.log` 与 `Player.log` 分页解析通过）；隔离副本 GUI 启动到主菜单与读取新生成 `Player.log`。
- **未验证**：macOS / Linux 的 1.7 适配；辅助工具模组的 1.7 Companion/JSONL 实时事件桥（`RimCrow_Realtime*.log` 可能为空）；写入类工具在真实用户档案或发布包上的行为（仅自动化测试与临时副本验证）。
- 本分支不随附官方预编译包，也不包含新建/恢复备份、下载/安装/卸载模组、创建/删除档案等 MCP 工具；遇到这些需求请告知用户通过桌面端人工处理。

---

*配套人类文档：[MCP 接口说明](./MCP接口说明.md)（注册配置、工具总览、验证状态）；项目运行说明：[README](../README.md)。*
