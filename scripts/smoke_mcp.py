"""RimCrow MCP Server 冒烟测试 — 通过真实 stdio 连接调用工具。

用法:
    python scripts/smoke_mcp.py [工具名] [参数JSON]

示例:
    python scripts/smoke_mcp.py list_mods
    python scripts/smoke_mcp.py list_profiles
    python scripts/smoke_mcp.py scan_mods '{"forced_update": true}'
"""

import asyncio
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


async def main() -> int:
    tool_name = sys.argv[1] if len(sys.argv) > 1 else "list_mods"
    raw_args = sys.argv[2] if len(sys.argv) > 2 else "{}"
    arguments = json.loads(raw_args)

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # 支持环境变量 RIMCROW_MCP_COMMAND 指定可执行文件(如打包后的 rimcrow-mcp.exe)
    exe = __import__("os").environ.get("RIMCROW_MCP_COMMAND")
    if exe:
        params = StdioServerParameters(command=exe, args=[], cwd=str(PROJECT_ROOT))
    else:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "backend.mcp_server"],
            cwd=str(PROJECT_ROOT),
        )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print(f"=== 工具总数: {len(tools.tools)} ===")
            names = {t.name for t in tools.tools}

            if tool_name == "__list__":
                for t in tools.tools:
                    print(f"- {t.name}: {t.description or ''}")
                return 0

            if tool_name not in names:
                print(f"工具不存在: {tool_name}", file=sys.stderr)
                return 2

            result = await session.call_tool(tool_name, arguments)
            text = ""
            for block in result.content:
                text += getattr(block, "text", "") or ""
            print(f"=== {tool_name} 结果 ===")
            print(text[:4000])
            if result.is_error:
                print(f"\n[工具返回错误标志: {result.is_error}]", file=sys.stderr)
                return 1
            return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
