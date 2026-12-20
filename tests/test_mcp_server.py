"""MCP Server 单元测试:工具注册、schema 生成、结果序列化、事件桥。

沿用项目现有 mock 模式(API.__new__ / 最小假 API),不触发真实数据库初始化。
"""

import asyncio
import inspect
import json
import queue

import pytest

import backend.mcp_server as mcp


class FakeAPI:
    """覆盖工具清单的假 API。返回值模拟 ApiResponse envelope。"""

    def get_initial_data(self):
        return {"status": "success", "data": {"app_version": "0.1.0"}}

    def get_mod_list_core(self):
        return {"status": "success", "data": {"all_mods": [], "groups": []}}

    def load_order_get(self):
        return {"status": "success", "data": {"active_ids": []}}

    def backups_get_all(self, profile_id=None):
        return {"status": "success", "data": []}

    def profiles_get(self):
        return {"status": "success", "data": []}

    def read_log_page(self, log_type: str, filename: str, page: int = 1, page_size: int = 1000, profile_scope: str = "active"):
        return {"status": "success", "data": []}

    def mod_settings_get_overview(self):
        return {"status": "success", "data": {}}

    def groups_get(self):
        return {"status": "success", "data": []}

    def group_create(self, name: str, color: str):
        return {"status": "success", "data": {"group": {"group_id": "g1", "name": name, "color": color}}}

    def group_delete(self, group_id: str):
        return {"status": "success", "data": True}

    def group_update(self, group_id: str, updates: dict):
        return {"status": "success", "data": True}

    def group_add_mods(self, group_id: str, mod_ids: list[str]):
        return {"status": "success", "data": True}

    def group_remove_mods(self, group_id: str, mod_ids: list[str]):
        return {"status": "success", "data": True}

    def group_content_reorder(self, group_id: str, mod_id_list: list[str]):
        return {"status": "success", "data": True}

    def group_reorder(self, group_id_list: list[str]):
        return {"status": "success", "data": True}

    def scan_mods(
        self,
        specific_paths: list[str] | None = None,
        forced_update: bool = False,
        size_check_override: bool | None = None,
        size_check_paths: list[str] | None = None,
    ):
        return {"status": "success", "data": {"started": True}}

    def auto_sort_mods(self, active_ids: list[str]):
        return {"status": "success", "data": {"sorted_ids": active_ids}}

    def load_order_save_with_token(self, active_ids: list[str], is_dirty: bool = True, base_version_token: dict | None = None):
        return {"status": "success", "data": {"version_token": "abc"}}

    def mod_user_data_update(self, package_id: str, data_dict: dict):
        return {"status": "success", "data": {"package_id": package_id}}

    def backup_file_save_as(self, path: str, target_dir: str, profile_id: str | None = None):
        return {"status": "success", "data": {"path": path}}

    def profile_activate(self, pid: str):
        return {"status": "success", "data": {"pid": pid}}

    # 白名单应过滤掉的
    def cleanup(self):
        pass

    def _private_helper(self):
        pass


class ErrorAPI(FakeAPI):
    """一个方法返回 error envelope 的假 API。"""

    def get_mod_list_core(self):
        return {
            "status": "error",
            "message": "加载失败",
            "data": None,
            "code": "MODS.LIST_FAILED",
            "error_id": "abc123",
        }


class BoomAPI(FakeAPI):
    """一个方法直接抛异常的假 API。"""

    def get_mod_list_core(self):
        raise RuntimeError("boom")


def _tool_map(server):
    return {t.name: t for t in asyncio.run(server.list_tools())}


def _input_schema(tool):
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None)
    if schema is None and hasattr(tool, "model_dump"):
        schema = tool.model_dump().get("inputSchema")
    return schema


def _drain_mcp_event_queue():
    while True:
        try:
            mcp._event_queue.get_nowait()
        except queue.Empty:
            break


@pytest.fixture(autouse=True)
def _clean_event_queue():
    """隔离 EventBus 全局状态与 MCP 事件队列，避免前序用例积压事件泄入。"""
    from backend.utils.event_bus import EventBus

    # EventBus 没有丢弃 pending 的公开 API：先快照，再清空后恢复调用方原状态。
    with EventBus._lock:
        saved_event_bus_state = {
            "_window": EventBus._window,
            "_browser_dispatcher": EventBus._browser_dispatcher,
            "_paused": EventBus._paused,
            "_frontend_ready": EventBus._frontend_ready,
            "_pending_events": list(EventBus._pending_events),
            "_dropped_event_count": EventBus._dropped_event_count,
            "_dispatch_error_count": EventBus._dispatch_error_count,
        }
        saved_bridge_installed = mcp._bridge_installed
        EventBus.set_window(None)
        EventBus._pending_events.clear()
        EventBus._dropped_event_count = 0
        EventBus._dispatch_error_count = 0
    mcp._bridge_installed = False
    _drain_mcp_event_queue()
    try:
        yield
    finally:
        _drain_mcp_event_queue()
        mcp._bridge_installed = saved_bridge_installed
        with EventBus._lock:
            for attr, value in saved_event_bus_state.items():
                if attr == "_pending_events":
                    EventBus._pending_events[:] = value
                else:
                    setattr(EventBus, attr, value)


def test_all_expected_tools_registered():
    server = mcp.create_server(FakeAPI(), install_event_bridge=False)
    tools = _tool_map(server)
    expected = {spec["name"] for spec in mcp.TOOL_SPECS} | {"wait_event"}
    assert expected <= set(tools)
    # wait_event 永远在
    assert "wait_event" in tools


def test_blocked_and_private_methods_not_exposed():
    """白名单逻辑:cleanup / 下划线方法不得成为工具。"""
    assert all(spec["method"] not in ("cleanup", "get_window", "set_window") for spec in mcp.TOOL_SPECS)
    available = mcp._get_available_methods(FakeAPI())
    assert "cleanup" not in available
    assert "_private_helper" not in available


def test_missing_method_skipped_others_registered():
    """某个 API 方法缺失时,对应工具被跳过,其余工具照常注册。"""
    specs_without_overview = [s for s in mcp.TOOL_SPECS if s["method"] != "mod_settings_get_overview"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(mcp, "TOOL_SPECS", specs_without_overview)
        server = mcp.create_server(FakeAPI(), install_event_bridge=False)
    tools = _tool_map(server)
    assert "get_settings_overview" not in tools
    assert "list_mods" in tools
    assert "wait_event" in tools


def _is_schema_type(prop_schema, wanted: str) -> bool:
    if prop_schema.get("type") == wanted:
        return True
    return any(
        isinstance(s, dict) and s.get("type") == wanted
        for s in prop_schema.get("anyOf", [])
    )


def test_schema_optional_and_required_params():
    server = mcp.create_server(FakeAPI(), install_event_bridge=False)
    tools = _tool_map(server)

    scan_schema = _input_schema(tools["scan_mods"])
    required = scan_schema.get("required", [])
    assert "specific_paths" not in required  # 有默认值 → 可选
    assert "forced_update" not in required
    props = scan_schema.get("properties", {})
    assert props["forced_update"].get("type") == "boolean"  # 注解需保留,不能退化成 string
    assert _is_schema_type(props["specific_paths"], "array")

    save_schema = _input_schema(tools["save_load_order"])
    assert "active_ids" in save_schema.get("required", [])  # 无默认值 → 必填
    assert "is_dirty" not in save_schema.get("required", [])

    activate_schema = _input_schema(tools["activate_profile"])
    assert "pid" in activate_schema.get("required", [])


def test_group_tools_registered_with_required_params():
    """分组工具全部注册,且关键参数必填。"""
    server = mcp.create_server(FakeAPI(), install_event_bridge=False)
    tools = _tool_map(server)
    for name in (
        "get_groups", "create_group", "update_group", "add_mods_to_group",
        "remove_mods_from_group", "reorder_group_content", "reorder_groups", "delete_group",
    ):
        assert name in tools, f"缺少分组工具: {name}"
    create_schema = _input_schema(tools["create_group"])
    assert "name" in create_schema.get("required", [])
    assert "color" in create_schema.get("required", [])
    delete_schema = _input_schema(tools["delete_group"])
    assert "group_id" in delete_schema.get("required", [])
    add_schema = _input_schema(tools["add_mods_to_group"])
    assert "mod_ids" in add_schema.get("required", [])


def test_wrapper_keeps_original_signature():
    """包装函数必须保留 API 方法签名(含注解与默认值),供 schema 生成。"""
    method = FakeAPI().load_order_save_with_token
    wrapper = mcp._make_wrapper(method)
    assert inspect.signature(wrapper) == inspect.signature(method)
    assert wrapper.__name__ == "load_order_save_with_token"


def test_wrapper_serializes_success_envelope():
    wrapper = mcp._make_wrapper(FakeAPI().get_mod_list_core)
    out = wrapper()
    parsed = json.loads(out)
    assert parsed["status"] == "success"
    assert "all_mods" in parsed["data"]


def test_wrapper_serializes_error_envelope_with_code():
    wrapper = mcp._make_wrapper(ErrorAPI().get_mod_list_core)
    out = json.loads(wrapper())
    assert out["status"] == "error"
    assert out["code"] == "MODS.LIST_FAILED"
    assert out["error_id"] == "abc123"


def test_wrapper_catches_exception():
    wrapper = mcp._make_wrapper(BoomAPI().get_mod_list_core)
    out = json.loads(wrapper())
    assert out["status"] == "error"
    assert "boom" in out["message"]


def test_wrapper_serializes_plain_return():
    """非 envelope 返回值包装成 success。"""
    wrapper = mcp._make_wrapper(lambda: ["a", "b"])
    out = json.loads(wrapper())
    assert out == {"status": "success", "data": ["a", "b"]}


def test_serialize_result_handles_datetime_and_path():
    from datetime import datetime
    from pathlib import Path

    out = mcp._serialize_result({"status": "success", "data": {"t": datetime(2026, 1, 1), "p": Path("x")}})
    parsed = json.loads(out)
    assert parsed["data"]["t"] == "2026-01-01T00:00:00"
    assert parsed["data"]["p"] == "x"


def test_wait_event_hits_matching_event():
    mcp._event_queue.put_nowait({"event": "scan-complete", "data": {"ok": True}})
    out = json.loads(mcp.wait_event("scan-complete", timeout=5))
    assert out["status"] == "success"
    assert out["data"]["event"] == "scan-complete"
    assert out["data"]["data"]["ok"] is True


def test_wait_event_consumes_unrelated_events():
    mcp._event_queue.put_nowait({"event": "other-event", "data": {}})
    out = json.loads(mcp.wait_event("scan-complete", timeout=0.2))
    assert out["status"] == "timeout"


def test_wait_event_timeout():
    out = json.loads(mcp.wait_event("never-comes", timeout=0.1))
    assert out["status"] == "timeout"


def test_event_bridge_forwards_emit_to_queue():
    """事件桥安装后,EventBus.emit 的真实事件应流入 _event_queue。"""
    from backend.utils.event_bus import EventBus

    mcp._bridge_installed = False  # 强制重新安装
    mcp._install_event_bridge()
    try:
        # 隔离后 mark_ready 不应把前序用例的积压事件送进 MCP 队列。
        assert mcp._event_queue.empty()
        EventBus.emit("scan-complete", {"ok": True})
        item = mcp._event_queue.get(timeout=1)
        assert item == {"event": "scan-complete", "data": {"ok": True}}
        assert mcp._event_queue.empty()
    finally:
        # 清理本用例安装的桥与 EventBus 单例状态,避免污染其他测试。
        EventBus.set_window(None)
        mcp._bridge_installed = False
