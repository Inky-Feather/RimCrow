"""RimCrow MCP Server 打包入口(PyInstaller)。

入口必须放在 backend/ 之外:PyInstaller 分析子进程会把入口所在目录加入
sys.path,若入口在 backend/ 下,backend/platform/ 包会遮蔽标准库 platform
模块导致打包失败。
"""

from backend.mcp_server import main

if __name__ == "__main__":
    main()
