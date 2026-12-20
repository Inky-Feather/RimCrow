# RimCrow MCP 助手 — AI 操作手册

> **分支与验证范围**：本文档属于贡献分支 `feat/rimworld-1.7-mcp`（在 RimWorld 1.7 适配基础上集成内置 MCP Server；用于向上游 `Inky-Feather/RimCrow` 提交 PR 评审，不是上游发布版，不随附官方预编译包）。分支内置 MCP Server（22 个工具，stdio 传输）；已在 Windows + RimWorld 1.7.5041 上验证 stdio 冒烟与隔离副本的只读工具调用，写入类仅自动化测试/临时副本验证；辅助工具模组的实时事件桥未在 1.7 实机验证，macOS / Linux 未验证。详见 [MCP 接口说明](./MCP接口说明.md)。
>
> **用法**:把本文档内容完整发给你的 AI 助手。如果助手支持 MCP 工具调用(MCP 客户端),它会自动获得 `mcp__rimcrow__*` 工具,按本文档规则帮你管理 RimWorld 模组。
>
> 适用对象:RimCrow(RimWorld 模组管理器,已配置 MCP Server)的使用者。

---

## 0. 环境与安装(先做这一步)

RimCrow 的 MCP 服务是一个独立的小程序(MCP Server)。**要让 AI 助手"意识到"它能操作 RimCrow,必须先把服务注册到你的 AI 客户端里。**注册一次即可,以后每次启动 AI 都会自动连上。

### 0.1 确认服务程序存在

- **源码版（本分支推荐，唯一实际验证的方式）**：在仓库根目录完成依赖安装（`uv sync` 或等价方式）后，服务入口是 `backend/mcp_server.py`，用 `python -m backend.mcp_server` 启动；下文 `<项目根>` 指你本机的仓库根目录绝对路径。
- **自行构建的打包版（本分支不随附）**：本分支不发布官方预编译包，也未验证冻结产物。如果你自行构建的打包产物中包含 `rimcrow-mcp.exe`（例如位于 `<安装目录>\rimcrow-mcp.exe`），可按同样方式注册；若没有该文件，请改用上面的源码版命令，不要从上游发布包中寻找 MCP 入口（上游发布包不含 MCP Server）。

### 0.2 在 AI 客户端里注册(通用步骤)

打开 AI 客户端的 **设置 → MCP / 模型上下文协议 / 扩展 / 插件** 页面,添加一个 **stdio(命令行)** 类型的服务器,填以下内容:

| 配置项 | 源码版（本分支推荐） | 自行构建的打包版（若有，未验证） |
|--------|----------------------|--------------------------------|
| 名称(Name) | `RimCrow` | `RimCrow` |
| 类型(Type) | `stdio` / `command` | `stdio` / `command` |
| 命令(Command) | `<项目根>\.venv\Scripts\python.exe`（或 `uv run python`） | `<安装目录>\rimcrow-mcp.exe` |
| 参数(Args) | `-m backend.mcp_server` | *(留空)* |
| 工作目录(CWD) | `<项目根>`（替换为本机实际绝对路径） | `<安装目录>` |

如果客户端支持直接粘贴 JSON 配置,格式如下(以源码版为例;请把 `C:\\work\\RimCrow` 替换为你本机的 `<项目根>` 绝对路径):

```json
{
  "mcp": {
    "servers": {
      "rimcrow": {
        "type": "stdio",
        "command": "C:\\work\\RimCrow\\.venv\\Scripts\\python.exe",
        "args": ["-m", "backend.mcp_server"],
        "cwd": "C:\\work\\RimCrow",
        "timeoutMs": 60000
      }
    }
  }
}
```

> 要点:命令必须是**绝对路径**（或确认客户端能找到 `uv`）；`cwd` 必须是仓库根目录。源码版与自行构建的打包版**不要混用**(数据目录跟随服务程序所在位置)。如果你的 Python 环境不是 `.venv`，把 command 换成对应解释器的绝对路径，或使用 `uv run python` 作为启动命令。

### 0.3 重启 AI 客户端

保存配置后,**重启 AI 客户端(或新开一个对话)**。MCP 工具在会话启动时加载,不重启看不到。

### 0.4 验证是否连上

- ✅ 成功:AI 的工具列表里出现 `mcp__rimcrow__*` 开头的 22 个工具;你可以直接问 AI "你能操作 RimCrow 吗?"
- ❌ 失败:检查 ①命令与 `cwd` 是否正确（仓库根目录绝对路径） ②客户端已重启 ③服务程序能独立运行：源码版在仓库根目录执行 `uv run python -m backend.mcp_server --dry-run` 会打印工具列表（自行构建的 `rimcrow-mcp.exe --dry-run` 同理，但本分支不随附该文件）。仍不行,把报错发给 RimCrow 作者。

---

## 1. 这是什么

RimCrow 是一个 RimWorld 模组管理器(桌面应用)。它内置了一个 **MCP Server**(Model Context Protocol),通过 22 个工具暴露核心功能。AI 助手拿到这些工具后,可以**读取模组数据**并**替用户执行操作**(扫描、排序、保存加载顺序、分组、改备注等),不需要用户手动在软件里点。

**数据来源**:MCP Server 读取 RimCrow 的本地数据库和游戏配置(ModsConfig.xml)。所有操作与桌面应用实时一致。

## 2. 可用工具清单(22 个)

> 工具名以 `mcp__rimcrow__` 为前缀(如 `mcp__rimcrow__list_mods`)。调用失败时返回统一错误信封(见第 3 节)。

### 2.1 只读(9 个)——查询数据

| 工具 | 参数 | 作用 |
|------|------|------|
| `list_mods` | 无 | 模组列表核心数据:全部模组、禁用模组、分组、当前激活顺序(active_load_order) |
| `list_profiles` | 无 | 游戏档案列表(每个档案的游戏路径/版本/健康状态) |
| `get_load_order` | 无 | 当前档案加载顺序 + 磁盘版本 token |
| `list_backups` | `profile_id?` | 备份列表(按时间分类) |
| `read_logs` | `log_type, filename, page?, page_size?, profile_scope?` | 系统日志分页读取,适合排错 |
| `get_settings_overview` | 无 | 模组设置概览 |
| `get_groups` | 无 | 全部分组及其模组归属 |
| `get_initial_data` | 无 | 全量启动数据(设置/模组/分组/顺序),**输出极大**,仅首次了解用 |
| `wait_event` | `event_name, timeout?` | 等待后端事件(如 `scan-complete`),配合异步操作 |

### 2.2 写(10 个)——修改应用状态

| 工具 | 参数 | 作用 |
|------|------|------|
| `scan_mods` | `specific_paths?, forced_update?, size_check_override?, size_check_paths?` | 后台扫描模组,**立即返回 started + task_id**,完成后发 `scan-complete` 事件 |
| `sort_mods` | `active_ids` | 对模组列表自动排序,返回 sorted_ids/warnings(**试算,不落盘**) |
| `save_load_order` | `active_ids, is_dirty?, base_version_token?` | 保存激活列表到 ModsConfig.xml(带磁盘冲突保护) |
| `update_mod_data` | `package_id, data_dict` | 更新模组自定义数据(别名/备注/标签/颜色) |
| `create_group` | `name, color` | 创建分组(颜色如 `#FF0000`) |
| `update_group` | `group_id, updates` | 更新分组属性(重命名/改色/折叠) |
| `add_mods_to_group` | `group_id, mod_ids` | 把模组(package_id)加入分组 |
| `remove_mods_from_group` | `group_id, mod_ids` | 从分组移除模组 |
| `reorder_group_content` | `group_id, mod_id_list` | 重排分组内模组顺序(传完整目标顺序) |
| `reorder_groups` | `group_id_list` | 重排分组列表顺序(传完整目标顺序) |

### 2.3 高风险(3 个)——影响磁盘/作用域

| 工具 | 参数 | 作用 |
|------|------|------|
| `create_backup` | `path, target_dir, profile_id?` | 把**已有备份**另存到指定目录(写磁盘)。注意:不是"新建备份" |
| `activate_profile` | `pid` | 切换游戏档案(影响后续所有操作作用域) |
| `delete_group` | `group_id` | 删除分组及其模组归属,**不可恢复** |

## 3. 调用约定与返回格式

所有工具返回统一 JSON 信封:

```json
{"status": "success|warning|error", "message": "...", "data": {...},
 "error_code": "SORT.AUTO_SORT_FAILED", "error_id": "abc123", "user_message": "给用户看的中文提示"}
```

- **成功**:`status == "success"`,结果在 `data`
- **部分成功**:`status == "warning"`(如磁盘冲突、扫描进行中)
- **失败**:`status == "error"`,凭 `error_code` 定位类型、`error_id` 可在日志中检索
- **模组 ID**:一律用 `package_id` 字段(如 `unlimitedhugs.hugslib`),不是显示名

## 4. 推荐工作流

### 4.1 先读后写(任何操作的第一步)
```
list_profiles  → 确认档案与健康状态
list_mods      → 确认模组列表,取 package_id / active_load_order
```
写操作(sort/save/分组/改数据)前**必须先读**,拿准 ID 和当前状态。

### 4.2 上下文过期 → 用 activate_profile 刷新
**现象**:`list_profiles` 显示档案健康,但 `list_mods` 返回 `context_healthy: false`。
**原因**:MCP Server 常驻,用户后来在桌面应用改了档案,上下文没刷新。
**解决**:调用 `activate_profile(pid=<档案id>)`(切到当前档案是安全的),再重新 `list_mods`。

### 4.3 异步扫描(scan_mods 是异步的)
```
scan_mods                                → 立即返回 {status: started, task_id}
wait_event("scan-complete", timeout=50)  → 等完成(返回 task_id 对应的统计)
list_mods                                → 刷新后的数据
```
- `wait_event` 的 timeout **不要超过 50**(MCP 客户端单次调用约 60 秒上限)。
- 事件是一次性的:错过就轮询 `list_mods` 看 `last_scanned_at` 是否更新。

### 4.4 保存加载顺序(带 token 防冲突)
```
get_load_order             → 拿 active_load_version_token
save_load_order(active_ids, base_version_token=<上面拿到的>)
```
- `active_ids` 是**完整目标列表**(用之前读到的 active_load_order)。
- 不带 token 且磁盘有更新时会返回 conflict(warning),此时重新读取再决定。

### 4.5 分组管理
```
get_groups              → 拿 group_id 和现有分组
create_group(name, color) + add_mods_to_group(group_id, mod_ids)
```
- 删除分组前先 `get_groups` 确认 group_id,`delete_group` 不可恢复。

## 5. 注意事项(重要)

1. **大数据输出**:`get_initial_data`/`list_mods` 输出可达数百 KB。优先用定向读取,需要摘要时自己提取关键字段(package_id/name/state),不要整段复述。
2. **锁定模式**:档案没配置游戏路径时,`list_mods` 返回 `context_healthy: false`,部分读取工具报"管理器未初始化"。先 `list_profiles` 确认;根因是档案未配置,需用户在桌面应用里配置。
3. **并发写**:与正在运行的桌面应用同时写库可能等待最多 30 秒。写操作前确认桌面没在跑。
4. **不要绕过工具**:一律用 `mcp__rimcrow__*` 工具,不要尝试直接读数据库文件。
5. **写操作需谨慎**:保存加载顺序、切档案、删分组会改变用户的实际配置,执行前向用户说明将发生什么。

## 6. 常见任务示例

### "看看我装了什么模组"
1. `list_profiles` 确认档案
2. `list_mods` 拿数据 → 汇总:总数、激活数、分类摘要

### "整理一个中世纪整合包,不要魔法"
1. `list_mods` 拿 active_load_order 和模组信息
2. 按名称/描述识别主题,筛出中世纪模组,排除魔法/现代军事类
3. `sort_mods` 试算排序(不落盘)
4. **先给用户看方案**,确认后再 `save_load_order`(高风险,必须确认)

### "游戏报错了,帮我查日志"
1. `read_logs(log_type="app", filename="app.log", page=1, page_size=50)`
2. 归纳 error/warning 块,提取 error_code,给用户可读的结论

### "给某几个模组分个组"
1. `get_groups` 看现有分组
2. `create_group` 建组 → `add_mods_to_group` 加模组(可用 `list_mods` 确认 package_id)

---

*本文档由 RimCrow 项目提供,配套用户说明见《用户使用说明》；MCP 工具清单、stdio 配置与验证范围见 [MCP 接口说明](./MCP接口说明.md)，仓库分支与运行说明见 [README](../README.md)。*
