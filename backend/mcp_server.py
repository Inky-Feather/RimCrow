"""RimCrow MCP Server — 让 CLI / AI agent 读取数据并在用户确认后操作。

复用 backend.api.API 的既有方法(无 GUI 实例化,同 --browser 模式),
按「只读 / 写 / 高风险」分组暴露 22 个精选工具,通过 Model Context Protocol(stdio)
给 agent 调用。启动方式(在项目根目录):

    uv run python -m backend.mcp_server --dry-run   # 只打印工具清单后退出
    uv run python -m backend.mcp_server             # stdio 传输(默认)

在支持 stdio 的 MCP 客户端中注册:
    command: <项目根>/.venv/Scripts/python.exe
    args:    ["-m", "backend.mcp_server"]
    cwd:     <项目根>

机器可读的工具说明以本文件的 TOOL_SPECS 与函数签名为准；完整人工指南见
doc/MCP接口说明.md，Agent 操作手册见 doc/AI使用说明.md。
"""

import argparse
import asyncio
import functools
import inspect
import json
import os
import queue
import sys
import time
from pathlib import Path
from typing import Any


def _anchor_project_root() -> None:
    """锚定项目根,保证 backend.settings 的 DATA_DIR 等路径正确(与 main.py 同款)。"""
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).resolve().parent
    else:
        root = Path(__file__).resolve().parent.parent
    os.chdir(root)
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


# 必须在 import backend 之前锚定工作目录(settings.HOME_DIR 在 import 期绑定 cwd)
_anchor_project_root()

# --- MCP stdio 协议要求 stdout 只承载 JSON-RPC 消息 ---------------------
# backend 的控制台日志默认写 sys.stdout(logger.py 的 StreamHandler),会污染协议流。
# import 期间先把 stdout 换成缓冲吞掉日志,随后把所有控制台 handler 重定向到 stderr。
import io as _io
import logging as _logging

_real_stdout = sys.stdout
sys.stdout = _io.StringIO()  # 吞掉 import 期日志输出

from backend.utils.event_bus import EventBus  # noqa: E402
from backend.utils.logger import logger  # noqa: E402

for _handler in _logging.getLogger("RimCrow").handlers:
    if isinstance(_handler, _logging.StreamHandler):
        _handler.stream = sys.stderr
sys.stdout = _real_stdout  # 恢复真实 stdout 供 JSON-RPC 传输

# ---------------------------------------------------------------------------
# 工具清单:method 为 backend.api.API 上的方法名,动态映射到 MCP 工具。
# risk 字段用于在描述中标注风险等级,方便 agent 判断操作影响。
# ---------------------------------------------------------------------------

TOOL_SPECS: list[dict[str, Any]] = [
    # ---- 只读 ----
    {
        "method": "get_initial_data",
        "name": "get_initial_data",
        "risk": "只读",
        "desc": (
            "[只读] 获取全量启动数据(设置/模组列表/分组/加载顺序等)。"
            "输出体积较大,首次了解项目状态时使用;之后请用 list_mods / get_load_order 等定向查询。"
        ),
    },
    {
        "method": "get_mod_list_core",
        "name": "list_mods",
        "risk": "只读",
        "desc": (
            "[只读] 获取模组列表核心数据(all_mods / disabled_mods / groups / active_load_order 等)。"
            "扫描完成或状态变更后调用此方法刷新。"
        ),
    },
    {
        "method": "load_order_get",
        "name": "get_load_order",
        "risk": "只读",
        "desc": "[只读] 获取当前档案的加载顺序信息。",
    },
    {
        "method": "backups_get_all",
        "name": "list_backups",
        "risk": "只读",
        "desc": "[只读] 列出所有备份文件(可按 profile_id 过滤)。",
    },
    {
        "method": "profiles_get",
        "name": "list_profiles",
        "risk": "只读",
        "desc": "[只读] 列出所有游戏档案(profile)。",
    },
    {
        "method": "read_log_page",
        "name": "read_logs",
        "risk": "只读",
        "desc": (
            "[只读] 分页读取日志,适合错误排查与 AI 诊断。log_type='app' 读取应用日志"
            "(如 app.log);其他值按游戏日志处理(建议 'game'),支持 Player.log、"
            "Player-prev.log、RimCrow_Realtime.log、RimCrow_Realtime-prev.log。"
            "当前工具集不提供/不要求调用 list_log_files;filename 直接传上述已知文件名。"
            "返回 data.blocks/has_more/total_pages/current_page;默认读取 active 档案。"
        ),
    },
    {
        "method": "mod_settings_get_overview",
        "name": "get_settings_overview",
        "risk": "只读",
        "desc": "[只读] 读取当前环境下官方 ModSettings 配置文件总览。",
    },
    {
        "method": "groups_get",
        "name": "get_groups",
        "risk": "只读",
        "desc": "[只读] 获取全部分组及其模组归属(含 group_id/name/color/sort_index/mod_ids)。",
    },
    # ---- 写 ----
    {
        "method": "scan_mods",
        "name": "scan_mods",
        "risk": "写",
        "desc": (
            "[写] 触发后台模组扫描,立即返回已启动状态;"
            "完成后可用 wait_event(\"scan-complete\") 等待,或轮询 list_mods 确认结果。"
            "specific_paths 为空时使用设置中的默认路径。"
        ),
    },
    {
        "method": "auto_sort_mods",
        "name": "sort_mods",
        "risk": "写",
        "desc": (
            "[写/试算] 对传入的完整激活模组 ID 列表执行自动排序试算,返回 sorted_ids / "
            "auto_activated / warnings;本工具不写盘,需用户确认后另调 save_load_order 才保存。"
        ),
    },
    {
        "method": "load_order_save_with_token",
        "name": "save_load_order",
        "risk": "写",
        "desc": (
            "[写] 保存激活列表到 ModsConfig.xml,带磁盘冲突保护(token 校验)。"
            "active_ids 为完整的目标激活列表;base_version_token 需传此前读取到的版本 token,否则可能冲突。"
        ),
    },
    {
        "method": "mod_user_data_update",
        "name": "update_mod_data",
        "risk": "写",
        "desc": "[写] 更新某个模组的用户自定义数据(别名/标签/备注/颜色等),data_dict 为要合并写入的字段。",
    },
    {
        "method": "group_create",
        "name": "create_group",
        "risk": "写",
        "desc": "[写] 创建模组分组,name 为分组名,color 为颜色(十六进制如 #FF0000)。",
    },
    {
        "method": "group_update",
        "name": "update_group",
        "risk": "写",
        "desc": "[写] 更新分组属性(重命名/改色/折叠),updates 可含 name/color/is_expanded 字段。",
    },
    {
        "method": "group_add_mods",
        "name": "add_mods_to_group",
        "risk": "写",
        "desc": "[写] 把模组 ID 列表加入指定分组(mod_ids 用 package_id)。",
    },
    {
        "method": "group_remove_mods",
        "name": "remove_mods_from_group",
        "risk": "写",
        "desc": "[写] 从指定分组移除模组 ID 列表(mod_ids 用 package_id)。",
    },
    {
        "method": "group_content_reorder",
        "name": "reorder_group_content",
        "risk": "写",
        "desc": "[写] 重排分组内模组的显示顺序,mod_id_list 为该分组完整的目标顺序。",
    },
    {
        "method": "group_reorder",
        "name": "reorder_groups",
        "risk": "写",
        "desc": "[写] 重排分组列表的显示顺序,group_id_list 为完整的目标顺序。",
    },
    # ---- 高风险 ----
    {
        "method": "backup_file_save_as",
        "name": "create_backup",
        "risk": "高风险",
        "desc": (
            "[高风险] 将已有的备份文件另存到已存在的目标目录(复制并自动生成唯一文件名),"
            "不会新建备份。path 必须是 list_backups 返回的已有备份路径;"
            "会写磁盘文件,请确认 target_dir 正确后再调用。"
        ),
    },
    {
        "method": "profile_activate",
        "name": "activate_profile",
        "risk": "高风险",
        "desc": (
            "[高风险] 切换当前游戏档案(profile),会影响后续所有操作的作用域。"
            "失败时会尝试回退 default 并返回错误码;无论成功失败,之后都请用 "
            "list_mods / get_load_order 重新读取状态。"
        ),
    },
    {
        "method": "group_delete",
        "name": "delete_group",
        "risk": "高风险",
        "desc": "[高风险] 删除指定分组(含其模组归属关系),不可恢复,请先 get_groups 确认 group_id。",
    },
]

# 只允许暴露的额外方法(如 wait_event),不在 get_available_methods 白名单里但由本模块实现
_EXTRA_TOOLS = {"wait_event"}


def _get_available_methods(api: Any) -> set[str]:
    """与 backend/browser_runtime.get_available_methods 同款白名单逻辑。"""
    blocked = {"cleanup", "get_window", "set_window"}
    return {
        name
        for name in dir(api)
        if not name.startswith("_") and name not in blocked and callable(getattr(api, name))
    }


# ---------------------------------------------------------------------------
# 结果序列化:统一把 ApiResponse envelope(或裸返回值)转成 JSON 字符串
# ---------------------------------------------------------------------------

def _json_default(value: Any) -> Any:
    if isinstance(value, (Path,)):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _serialize_result(result: Any) -> str:
    if isinstance(result, dict) and "status" in result:
        payload = result
    else:
        payload = {"status": "success", "data": result}
    return json.dumps(payload, ensure_ascii=False, default=_json_default)


# ---------------------------------------------------------------------------
# 事件桥:把 EventBus 事件转进队列,提供 wait_event 工具(用于等待 scan-complete 等)
# ---------------------------------------------------------------------------

_event_queue: queue.Queue = queue.Queue(maxsize=500)
_bridge_installed = False


def _event_dispatcher(event_name: str, data: Any) -> None:
    try:
        _event_queue.put_nowait({"event": event_name, "data": data})
    except queue.Full:
        pass  # 队列满时丢弃新事件,不影响主流程


def _install_event_bridge() -> None:
    global _bridge_installed
    if not _bridge_installed:
        EventBus.set_browser_dispatcher(_event_dispatcher)
        # EventBus.emit 只在 _frontend_ready=True 时派发事件到 dispatcher,
        # 否则一律积压进 _pending_events(上限 100)。MCP 场景没有前端调用
        # monitor_frontend_ready,这里模拟"前端就绪",让事件真正流入队列。
        EventBus.mark_ready()
        _bridge_installed = True


def wait_event(event_name: str, timeout: float = 60.0) -> str:
    """[只读] 等待某个后端事件(如 \"scan-complete\")到达,超时返回 timeout 状态。

    用于 scan_mods 等异步操作完成后的确认。调用时队列中已存在的匹配事件会
    立即命中并返回;等待期间到达的不匹配事件会被消费丢弃;超时返回 timeout。
    """
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            item = _event_queue.get(timeout=remaining)
        except queue.Empty:
            break
        if item["event"] == event_name:
            return _serialize_result({"status": "success", "data": item})
    return _serialize_result({"status": "timeout", "data": {"event": event_name}})


# ---------------------------------------------------------------------------
# 动态工具注册
# ---------------------------------------------------------------------------

def _make_wrapper(method: Any):
    """包一层 API 方法:保持原签名(含注解与默认值),调用后统一序列化返回。"""

    @functools.wraps(method)
    def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            result = method(*args, **kwargs)
        except Exception as exc:  # 兜底:API 方法通常已被 log_api_call 包住,这里双保险
            return _serialize_result(
                {"status": "error", "message": f"{type(exc).__name__}: {exc}", "data": None}
            )
        return _serialize_result(result)

    # functools.wraps 不复制 __annotations__,而 MCP SDK 用 typing.get_type_hints
    # 生成工具 schema,不复制会导致所有参数被推断成 string。
    wrapper.__annotations__ = dict(getattr(method, "__annotations__", {}))

    return wrapper


def create_server(api: Any = None, install_event_bridge: bool = True) -> Any:
    """构造 MCPServer。api 为 None 时真实构造 API(runtime_mode=\"browser\")。"""
    if api is None:
        from backend.api import API

        api = API(runtime_mode="browser")

    if install_event_bridge:
        _install_event_bridge()

    from mcp.server.mcpserver import MCPServer

    server = MCPServer(
        "rimcrow-mcp",
        title="RimCrow MCP Server",
        description=(
            "RimCrow(RimWorld 模组管理器)的外部接口。"
            "工具按风险分级:[只读] 查询;[写] 修改状态;[高风险] 影响磁盘/作用域的操作。"
            "异步操作(scan_mods)完成后可用 wait_event 或轮询 list_mods 确认。"
        ),
    )

    available = _get_available_methods(api)
    registered: list[str] = []
    skipped: list[str] = []
    for spec in TOOL_SPECS:
        method_name = spec["method"]
        if method_name not in available:
            skipped.append(f"{spec['name']}({method_name})")
            continue
        method = getattr(api, method_name)
        wrapper = _make_wrapper(method)
        server.add_tool(wrapper, name=spec["name"], description=spec["desc"])
        registered.append(spec["name"])

    # wait_event 由本模块实现,不属于 API 方法
    server.add_tool(
        wait_event,
        name="wait_event",
        description=(
            "[只读] 等待后端事件(如 scan-complete)到达,超时返回 timeout。"
            "配合 scan_mods 等异步操作使用。"
        ),
    )

    if skipped:
        logger.warning("MCP: 以下工具因 API 方法缺失被跳过: %s", ", ".join(skipped))
    logger.info("MCP: 已注册 %d 个工具: %s", len(registered) + 1, ", ".join(registered) + ", wait_event")
    return server


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

async def _print_tools(server: Any) -> None:
    tools = await server.list_tools()
    for tool in tools:
        print(f"- {tool.name}: {tool.description or ''}")
    print(f"\nTotal tools: {len(tools)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="RimCrow MCP Server(stdio)")
    parser.add_argument("--transport", choices=["stdio"], default="stdio", help="传输方式(当前仅 stdio)")
    parser.add_argument("--dry-run", action="store_true", help="只初始化并打印工具清单后退出,不进入服务循环")
    args = parser.parse_args()

    server = create_server()
    if args.dry_run:
        asyncio.run(_print_tools(server))
        return

    if args.transport == "stdio":
        logger.info("RimCrow MCP Server 启动(stdio)。")
        asyncio.run(server.run_stdio_async())


if __name__ == "__main__":
    main()
