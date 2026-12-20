from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.managers.mgr_game_logs import GameLogManager, LogCondenser


FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "player_logs"
    / "waylith_1_7_player_sample.txt"
)


def _manager():
    return GameLogManager(SimpleNamespace(user_data_path=""))


def _condense_block(raw_line, level, message, count=1, inferred_type=None):
    return {
        "id": f"test_{raw_line}",
        "raw_lines": [raw_line],
        "timestamp": f"2026-01-02 03:04:{raw_line % 60:02d}.000",
        "level": level,
        "message": message,
        "details": "at ExampleMod.Core.Worker.Tick()",
        "count": count,
        "context": {"inferredType": inferred_type},
    }


def test_fixture_parses_into_structured_waylith_entries():
    manager = _manager()
    blocks = manager._parse_file_to_blocks(str(FIXTURE), keep_all=True)

    assert manager._detect_player_log_format(str(FIXTURE)) == "waylith"
    assert len(blocks) == 8
    assert [block["level"] for block in blocks] == [
        "INFO", "INFO", "ERROR", "WARNING", "WARNING", "ERROR", "INFO", "INFO",
    ]
    assert [block["timestamp"] for block in blocks] == [
        "2026-12-20 15:19:39.060",
        "2026-12-20 15:19:39.731",
        "2026-12-20 15:19:41.235",
        "2026-12-20 15:19:42.929",
        "2026-12-20 15:19:47.278",
        "2026-12-20 15:20:13.084",
        "2026-12-20 15:20:18.035",
        "2026-12-20 15:20:52.796",
    ]
    assert [block["tag"] for block in blocks] == [
        "VulkanStartup", "GpuCrashDiagnostics", "Verse", "Verse",
        "UnityDebug", "Verse", "Verse", "",
    ]
    assert len({block["id"] for block in blocks}) == 8
    assert all(block["count"] == 1 for block in blocks)
    assert all("=== Waylith log ===" not in block["message"] for block in blocks)
    assert all(not block["message"].startswith(("Started:", "Command:", "Framework:")) for block in blocks)

    # 每条都保留单一连续区间，头部 1-8 行不进入任何块。
    expected_ranges = [(9, 13), (14, 28), (29, 47), (48, 66), (67, 84), (85, 99), (100, 117), (118, 118)]
    for block, (first, last) in zip(blocks, expected_ranges):
        assert block["raw_lines"] == list(range(first, last + 1))


def test_fixture_preserves_col0_continuations_and_full_stacks():
    manager = _manager()
    blocks = manager._parse_file_to_blocks(str(FIXTURE), keep_all=True)
    by_line = {block["raw_lines"][0]: block for block in blocks}

    # L29 ERROR 顶格续行（工坊路径）与原完整栈不再拆成 INFO 块。
    package_error = by_line[29]
    assert package_error["level"] == "ERROR"
    assert package_error["message"].startswith("Tried loading mod with the same packageId")
    assert package_error["details"].splitlines()[0] == "<WORKSHOP_DIR>\\932008009"
    assert "at Verse.LongEventHandler" in package_error["details"]
    assert package_error["details"].count("at ") >= 10

    # 3/4 空格混合缩进与前导点动态帧都归属于同一个 KeyNotFound 块。
    vbe_error = by_line[85]
    assert vbe_error["level"] == "ERROR"
    assert vbe_error["message"].startswith("Could not execute post-long-event action.")
    assert "KeyNotFoundException: The given key '-1§Vanilla' was not present in the dictionary." in vbe_error["message"]
    details_lines = vbe_error["details"].splitlines()
    assert details_lines[0] == "   at System.Collections.Generic.Dictionary`2.get_Item(TKey key) in System.Private.CoreLib.dll:token 0x600a357+0x0"
    assert "   at VBE.ModCompat.LoadRimThemesImages() in VBE.dll:token 0x600002d+0x0" in details_lines
    assert "    at Verse.Root_Entry.Update() [0x0]" in details_lines
    assert details_lines[-1] == "    at RimWorldWaylith.Program.Main(String[] args) [0x237]"
    assert len(details_lines) == 14

    # INFO 带栈仍然保持 INFO，保留完整 Waylith 栈，不被关键词误升。
    info_with_stack = by_line[100]
    assert info_with_stack["level"] == "INFO"
    assert "1 failed" in info_with_stack["message"]
    assert "    at Verse.Log.Message(String text) [0x19]" in info_with_stack["details"]
    assert "    at XmlExtensions.XmlExtensions..cctor() [0x3A8]" in info_with_stack["details"]
    assert "    at .InvokeMessageMethod_Verse.Root_Entry.Update(Closure , Object ) [0xFFFFFFFF]" in info_with_stack["details"]
    assert "    at System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(QCallTypeHandle type) [0x0]" in info_with_stack["details"]
    assert info_with_stack["details"].splitlines()[-1] == "    at RimWorldWaylith.Program.Main(String[] args) [0x237]"

    assert by_line[118]["details"] == ""
    assert by_line[118]["raw_lines"] == [118]


def test_level_mapping_tags_and_continuation_state_machine(tmp_path):
    path = tmp_path / "waylith_levels.txt"
    path.write_text("\n".join([
        "=== Waylith log ===",
        "Started: 2026-01-02 03:04:05.000 +08:00",
        "2026-01-02 03:04:05.006  TRACE [Alpha] trace message",
        "    at Waylith.Foo.Bar() in Waylith.dll:token 0x1",
        "[End of stack trace]",
        "",
        "Source file: ExampleMod/Worker.cs",
        "Prefixes: [pre]",
        "---> (inner exception)",
        "2026-01-02 03:04:05.007  DEBUG [Alpha] debug message",
        "2026-01-02 03:04:05.008  INFO plain info without tag",
        "2026-01-02 03:04:05.009  WARN [UnityDebug] warn message",
        "2026-01-02 03:04:05.010  WARNING [Beta] warning message",
        "2026-01-02 03:04:05.011  ERROR [Gamma] error message",
        "    at ExampleMod.Core.Worker.Tick()",
        "2026-01-02 03:04:05.012  FATAL [Gamma] fatal message",
        "2026-01-02 03:04:05.013  CRITICAL [Gamma] critical message",
        "",
    ]), encoding="utf-8")

    manager = _manager()
    blocks = manager._parse_file_to_blocks(str(path), keep_all=True)

    assert [(b["timestamp"], b["level"], b["tag"], b["message"]) for b in blocks] == [
        ("2026-01-02 03:04:05.006", "DEBUG", "Alpha", "trace message"),
        ("2026-01-02 03:04:05.007", "DEBUG", "Alpha", "debug message"),
        ("2026-01-02 03:04:05.008", "INFO", "", "plain info without tag"),
        ("2026-01-02 03:04:05.009", "WARNING", "UnityDebug", "warn message"),
        ("2026-01-02 03:04:05.010", "WARNING", "Beta", "warning message"),
        ("2026-01-02 03:04:05.011", "ERROR", "Gamma", "error message"),
        ("2026-01-02 03:04:05.012", "ERROR", "Gamma", "fatal message"),
        ("2026-01-02 03:04:05.013", "ERROR", "Gamma", "critical message"),
    ]
    assert all(b["count"] == 1 for b in blocks)
    # 空行跳过但不结束块：其后的顶格续行仍归 TRACE 条目。
    assert blocks[0]["details"].splitlines() == [
        "    at Waylith.Foo.Bar() in Waylith.dll:token 0x1",
        "[End of stack trace]",
        "Source file: ExampleMod/Worker.cs",
        "Prefixes: [pre]",
        "---> (inner exception)",
    ]
    # 物理行号 6 是空行：不进入 details，但保留在当前块的连续 raw_lines 区间内。
    assert blocks[0]["raw_lines"] == [3, 4, 5, 6, 7, 8, 9]
    assert len(blocks[0]["details"].splitlines()) == 5
    assert all(
        block["raw_lines"] == list(range(block["raw_lines"][0], block["raw_lines"][-1] + 1))
        for block in blocks
    )
    assert "ExampleMod.Core.Worker.Tick()" in blocks[5]["details"]
    assert blocks[6]["details"] == ""


def test_header_only_and_headerless_waylith_detection(tmp_path):
    manager = _manager()
    header_only = tmp_path / "header_only.txt"
    header_only.write_text("=== Waylith log ===\nStarted: 2026-01-02 03:04:05.000 +08:00\n\n", encoding="utf-8")
    assert manager._detect_player_log_format(str(header_only)) == "waylith"
    assert manager._parse_file_to_blocks(str(header_only), keep_all=True) == []

    headerless = tmp_path / "headerless.txt"
    headerless.write_text(
        "2026-01-02 03:04:05.006  INFO [Tag] first\n"
        "    at Verse.SomeGameMethod()\n"
        "2026-01-02 03:04:05.007  ERROR [Tag] second\n",
        encoding="utf-8",
    )
    assert manager._detect_player_log_format(str(headerless)) == "waylith"
    blocks = manager._parse_file_to_blocks(str(headerless), keep_all=True)
    assert [(b["level"], b["message"], b["raw_lines"]) for b in blocks] == [
        ("INFO", "first", [1, 2]),
        ("ERROR", "second", [3]),
    ]

    legacy = tmp_path / "legacy.txt"
    legacy.write_text("Log file contents:\nXML error: example\n", encoding="utf-8")
    assert manager._detect_player_log_format(str(legacy)) == "legacy"


def test_analyzer_filters_runtime_namespaces_and_handles_leading_dot_frames():
    manager = _manager()
    analyzed = manager.get_all_blocks(str(FIXTURE), full_scan=True)
    by_line = {block["raw_lines"][0]: block for block in analyzed}

    ignored_roots = {"waylith", "rimworldwaylith", "monomod", "brutal", "unitystubs", "unityengine", "system", "mono"}
    for block in analyzed:
        for namespace in (block.get("context") or {}).get("relatedNamespaces", []):
            assert namespace.lower().split(".", 1)[0] not in ignored_roots
            assert "InvokeMessageMethod" not in namespace
            assert "InvokeStub" not in namespace

    vbe_namespaces = by_line[85]["context"]["relatedNamespaces"]
    assert "VBE.ModCompat" in vbe_namespaces
    assert "VBE.VBEMod" in vbe_namespaces
    # 前导点动态包装帧归一后，只暴露真实第三方目标，不暴露合成前缀或运行时噪声。
    assert by_line[67]["context"]["relatedNamespaces"] == ["aRandomKiwi.RimThemes.LoaderGM"]
    assert by_line[48]["context"]["inferredType"] == "AssemblyConflict"
    assert by_line[48]["level"] == "WARNING"


def test_junk_pattern_filters_runtime_and_recorder_frames_only():
    details = "\n".join([
        "at Waylith.UnityCompat.UnityWorld.InvokeMessage(System.Object)",
        "at RimWorldWaylith.Compat.PatchAll()",
        "at Brutal.Company.StringExtensions.Foo()",
        "at MonoMod.Utils.DynamicMethodDefinition.Invoke()",
        "at UnityStubs.UnityEngine.Time.get_deltaTime()",
        "at UnityEngine.Debug:Log (object)",
        "at System.Collections.Generic.Dictionary`2.get_Item(TKey key)",
        "at Mono.Posix.Syscall.foo()",
        "at Microsoft.Win32.Registry.GetValue()",
        "at mscorlib.dll!System.String.Concat()",
        "Verse.Log:Error (object)",
        "at Verse.Log:Warning (object)",
        "at .InvokeMessageMethod_Verse.Root_Entry.Update()",
        "at .InvokeStub_12345()",
        "at .cctor()",
        "    at ExampleMod.Core.Worker.Tick() [0x1]",
        "at Verse.SomeGameMethod() [0x2]",
        "at HarmonyLib.PatchFunctions.UpdateWrapper()",
        "at ThirdParty.Mod.DoWork()",
        "at VBE.ModCompat.LoadRimThemesImages()",
    ])
    cleaned = LogCondenser.clean_stack_trace(details, max_lines=20)
    assert cleaned.splitlines() == [
        "at ExampleMod.Core.Worker.Tick() [0x1]",
        "at Verse.SomeGameMethod() [0x2]",
        "at HarmonyLib.PatchFunctions.UpdateWrapper()",
        "at ThirdParty.Mod.DoWork()",
        "at VBE.ModCompat.LoadRimThemesImages()",
    ]
    for line in cleaned.splitlines():
        assert not LogCondenser.JUNK_STACK_PATTERN.match(line)
    for noise in ("Waylith.", "RimWorldWaylith.", "Brutal.", "MonoMod.", "UnityStubs.", "UnityEngine.", "System.", "mscorlib", "Verse.Log:", ".InvokeMessageMethod_", ".InvokeStub_", ".cctor"):
        assert noise not in cleaned


def test_clean_stack_trace_head_tail_fold_and_preview_keeps_business_tail():
    frames = "\n".join(f"at ExampleMod.Core.Worker.Step{i}()" for i in range(1, 9))
    cleaned = LogCondenser.clean_stack_trace(frames, max_lines=6)
    assert cleaned.splitlines() == [
        "at ExampleMod.Core.Worker.Step1()",
        "at ExampleMod.Core.Worker.Step2()",
        "at ExampleMod.Core.Worker.Step3()",
        "",
        "...[其它调用堆栈已折叠]...",
        "",
        "at ExampleMod.Core.Worker.Step6()",
        "at ExampleMod.Core.Worker.Step7()",
        "at ExampleMod.Core.Worker.Step8()",
    ]
    assert "...[其它调用堆栈已折叠]..." not in LogCondenser.clean_stack_trace(
        "\n".join(f"at ExampleMod.Core.Worker.Step{i}()" for i in range(1, 7)), max_lines=6
    )

    manager = _manager()
    analyzed = manager.get_all_blocks(str(FIXTURE), full_scan=True)
    key_not_found = next(block for block in analyzed if block["raw_lines"][0] == 85)
    preview = LogCondenser._extract_stack_preview(key_not_found["details"], 2)
    assert preview.splitlines() == [
        "at VBE.ModCompat.LoadRimThemesImages() in VBE.dll:token 0x600002d+0x0",
        "at Verse.Root_Entry.Update() [0x0]",
    ]
    assert "VBE." in preview
    for noise in ("System.", "MonoMod.", "Waylith.", "RimWorldWaylith.", "UnityEngine.", "Verse.Log:", ".InvokeMessageMethod_", "mscorlib"):
        assert noise not in preview


def test_condenser_uses_real_levels_and_reports_consistent_counts():
    manager = _manager()
    raw_logs = manager.get_all_blocks(str(FIXTURE), full_scan=True)
    result = LogCondenser.condense_for_ai(raw_logs, token_limit=8000, char_budget_ratio=0.65, stack_preview_lines=2)

    assert result["selected_error_count"] == 4
    assert result["grouped_error_count"] == 4
    assert result["truncated"] is False
    assert result["total_repeat_count"] == result["selected_repeat_count"] == result["all_repeat_count"] == 4
    assert [(item["target_line"], item["level"]) for item in result["errors"]] == [
        (29, "ERROR"), (85, "ERROR"), (48, "WARNING"), (67, "WARNING"),
    ]
    assert all(item["message_preview"] and "Vulkan" not in item["message_preview"] for item in result["errors"])
    for item in result["errors"]:
        for line in item["stack_preview"].splitlines():
            assert not LogCondenser.JUNK_STACK_PATTERN.match(line)

    vbe_item = next(item for item in result["errors"] if item["target_line"] == 85)
    assert "at VBE.ModCompat.LoadRimThemesImages()" in vbe_item["stack_preview"]
    assert "at Verse.Root_Entry.Update()" in vbe_item["stack_preview"]
    assert vbe_item["type"] == "Unknown"
    assert "VBE.ModCompat" in vbe_item["suspect_namespaces"]
    assert not any("Waylith" in ns for ns in vbe_item["suspect_namespaces"])


def test_condenser_ignores_info_with_scary_words_when_diagnostics_exist():
    raw_logs = [
        _condense_block(1, "INFO", "GPU crash diagnostics: failed but INFO"),
        _condense_block(2, "INFO", "XML patch operations: 1 failed but INFO"),
        _condense_block(3, "WARNING", "real warning", count=1, inferred_type="TypeConflict"),
    ]
    result = LogCondenser.condense_for_ai(raw_logs, stack_preview_lines=2)
    assert result["selected_error_count"] == 1
    assert result["all_repeat_count"] == result["total_repeat_count"] == 1
    assert result["errors"][0]["target_line"] == 3
    assert result["errors"][0]["level"] == "WARNING"
    assert all(item["level"] in {"ERROR", "WARNING", "EXCEPTION"} for item in result["errors"])


def test_condenser_returns_no_fake_items_when_only_info_exists():
    raw_logs = [
        _condense_block(1, "INFO", "ERROR-looking text in INFO message"),
        _condense_block(2, "INFO", "failed to show warning but level is INFO"),
    ]
    result = LogCondenser.condense_for_ai(raw_logs, stack_preview_lines=2)
    assert result["errors"] == []
    assert result["selected_error_count"] == 0
    assert result["grouped_error_count"] == 0
    assert result["truncated"] is False
    assert result["total_repeat_count"] == result["selected_repeat_count"] == result["all_repeat_count"] == 0
    assert "未发现" in result["summary"]


def test_condenser_fingerprint_uses_message_body_not_inferred_type_or_tag():
    raw_logs = [
        {
            **_condense_block(10, "ERROR", "KeyNotFoundException at entity 123", count=1, inferred_type="NullReference"),
            "tag": "Verse",
        },
        {
            **_condense_block(20, "ERROR", "KeyNotFoundException at entity 456", count=1, inferred_type="MissingReference"),
            "tag": "UnityDebug",
        },
    ]
    result = LogCondenser.condense_for_ai(raw_logs, stack_preview_lines=2)
    assert result["selected_error_count"] == 1
    assert result["grouped_error_count"] == 1
    assert result["total_repeat_count"] == result["selected_repeat_count"] == result["all_repeat_count"] == 2
    assert result["errors"][0]["repeat_count"] == 2
    assert result["errors"][0]["target_line"] == 10
    assert result["errors"][0]["merged_block_count"] == 2


def test_condenser_truncation_separates_selected_and_all_counts():
    raw_logs = [
        _condense_block(1, "ERROR", "alpha unique problem", count=5),
        _condense_block(2, "WARNING", "beta unique problem", count=3),
        _condense_block(3, "WARNING", "gamma unique problem", count=2),
    ]
    limited = LogCondenser.condense_for_ai(
        raw_logs, token_limit=100, char_budget_ratio=0.65, stack_preview_lines=2
    )
    assert limited["truncated"] is True
    assert limited["selected_error_count"] == 1
    assert limited["grouped_error_count"] == 3
    assert limited["total_repeat_count"] == limited["selected_repeat_count"] == 5
    assert limited["all_repeat_count"] == 10
    assert limited["errors"][0]["message_preview"] == "alpha unique problem"
    assert "当前保留 1 条摘要，覆盖 5 次出现" in limited["summary"]
    assert "尚有 2 组未展示" in limited["summary"]
    assert "10 次" in limited["summary"]

    full = LogCondenser.condense_for_ai(
        raw_logs, token_limit=8000, char_budget_ratio=0.65, stack_preview_lines=2
    )
    assert full["truncated"] is False
    assert full["selected_error_count"] == full["grouped_error_count"] == 3
    assert full["total_repeat_count"] == full["selected_repeat_count"] == full["all_repeat_count"] == 10
    assert "未展示" not in full["summary"]
