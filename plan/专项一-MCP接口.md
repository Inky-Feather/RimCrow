# 专项一-MCP接口

## 目标
- 提供独立进程的 MCP Server(stdio),agent 可读取 RimCrow 核心数据
- 暴露精选的 14 个工具(13 个映射 API 方法 + wait_event),按「只读/写/高风险」分级
- 复用 backend API 类 391 方法,不重写业务逻辑;全部单元测试通过

## 前置依赖

| 依赖项 | 来源 | 依赖类型 | 影响范围 |
|--------|------|----------|----------|
| backend API 类(391 方法) | RimCrow 现有代码 | SS | 全部工具映射 |
| SQLite WAL 数据库 | RimCrow 现有 runtime.py | SS | 并发读写安全 |
| mcp SDK(>=2.1.1) | PyPI | FS | 工具注册与传输 |

## 任务拆解

| 编号 | 任务 | 描述 | 预估工时 | 状态 | 阻塞原因 | 解除条件 |
|------|------|------|----------|------|----------|----------|
| 1.M1.a.0 | 架构调研 | 探索 backend 数据层/API/前端调用链/无 GUI 运行可行性 | 3h | ✅ 已完成 | — | — |
| 1.M1.a.1 | 添加 mcp 依赖 | uv add mcp>=2.1.1,更新 pyproject + uv.lock | 0.5h | ✅ 已完成 | — | — |
| 1.M1.a.2 | 实现 backend/mcp_server.py | 初始化序列(API(runtime_mode=browser)) + 动态工具注册(inspect 签名→schema) + EventBus 事件桥 + wait_event + stdio 入口 | 4h(3/4/6) | 🔄 进行中 | — | 剩余:收尾测试修复 |
| 1.M1.a.2a | 修复 mcp 2.x 兼容 | FastMCP→MCPServer 改名;title/description 走构造参数 | 0.5h | ✅ 已完成 | — | — |
| 1.M1.a.2b | 修复 schema 注解丢失 | functools.wraps 不复制 __annotations__ → 显式复制,类型不再退化为 string | 0.5h | ✅ 已完成 | — | — |
| 1.M1.a.3 | 确认启动方式 | 项目未打包(build-system),`project.scripts` 不会安装;改用 `python -m backend.mcp_server` 作为唯一入口 | 0.2h | ✅ 已完成 | — | — |
| 1.M1.a.4 | 单元测试 | tests/test_mcp_server.py:工具注册/schema/序列化/异常/事件桥 | 2h(1/2/3) | ✅ 已完成 | — | — |
| 1.M1.b.1 | 使用文档 | doc/MCP接口说明.md:ZCode 注册方式 + 工具清单 + 风险提示 | 1h | ✅ 已完成 | — | — |
| 1.M1.b.2 | 冒烟验证 | 真实 stdio 连接;list_mods/list_profiles 返回真实数据;错误路径 envelope 完整;stdout 无日志污染 | 1h | ✅ 已完成 | — | — |
| 1.M1.c.1 | ZCode 端到端验证 | ZCode 注册 MCP 后,agent 实际调用读/写工具 | 1h | ⬜ 未开始 | — | — |
| 1.M1.c.2 | 验收签批 | 主人确认验收标准 | 0.5h | ⬜ 未开始 | — | — |

## 技术方案
- **关键决策**：复用 `backend/api.py` 的 `API` 类,以 `runtime_mode="browser"` 无窗口实例化(与 main.py --browser 模式同一路径),而非重写数据访问层——391 个方法已统一返回 `ApiResponse` envelope,天然适合工具映射。
- **动态工具注册**：`functools.wraps(method)` 保留原签名(`__wrapped__` 链),显式复制 `__annotations__`(MCP SDK 用 `typing.get_type_hints` 生成 schema),SDK 自动产出带默认值的可选参数 JSON Schema。
- **结果契约**：`ApiResponse` envelope `{status, message, data, code, error_id}` 原样序列化为 JSON 字符串返回;error 时 agent 可凭 `error_id` 查日志。
- **事件桥**：`EventBus.set_browser_dispatcher(队列)` 把 `scan-complete` 等事件推进队列,`wait_event` 工具阻塞等待,解决异步操作(scan_mods)的完成确认。
- **白名单**：照搬 `browser_runtime.get_available_methods` 逻辑,排除 `cleanup/get_window/set_window` 与下划线方法。
- **性能预算**：单次工具调用 ≤ 5s(不含 scan_mods 异步扫描本身);大数据工具文档标注超限风险。

## 资源约束与容量评估

| 角色 | 人数 | 可用工时 | 总需求工时 | 是否冲突 |
|------|------|----------|-----------|----------|
| AI | 1 | 不限(会话内) | 约 12h | 否 |

## 交付物
- [ ] `backend/mcp_server.py` — MCP server 主体(可运行)
- [ ] `pyproject.toml` 依赖更新(`mcp>=2.1.1`)
- [ ] `tests/test_mcp_server.py` — 单元测试全绿
- [ ] `doc/MCP接口说明.md` — 使用文档
- [ ] ZCode 注册配置示例(写在文档中)

## 本专项验收标准
- [ ] **测试全绿**：`pytest tests/test_mcp_server.py` 全部通过,无跳过/失败
- [ ] **工具完整**：14 个工具注册成功,描述含「只读/写/高风险」分级标注
- [ ] **schema 正确**：有注解参数类型正确(bool→boolean、list→array),默认值参数为可选,必填参数在 required
- [ ] **序列化正确**：success/error/异常三条路径均返回合法 JSON,error 保留 error_code/error_id
- [ ] **冒烟通过**：真实启动后 `list_mods` 返回真实模组数据(或明确的 context_healthy=False 状态)
- [ ] **ZCode 可注册**：stdio 配置可被 ZCode 识别,agent 能实际调用工具

## 风险与应对

| 风险 | 概率 | 影响 | 应对 | 负责人 |
|------|------|------|------|--------|
| 大数据输出超限 | 高 | 中 | 文档提示定向查询;必要时加 compact 参数 | AI |
| 并发写库超时 | 中 | 中 | WAL;文档提示;工具描述标注 | AI |
| 锁定模式无数据 | 中 | 中 | envelope 暴露 context_healthy,文档说明需先配档案 | AI |
| mcp SDK 大版本变化 | 低 | 中 | 锁 <2;测试覆盖 | AI |
