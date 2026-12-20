# RimCrow

> **Translation notice:** This English documentation was generated with AI assistance from the Chinese source docs. Some descriptions may be inaccurate or not fully aligned with the current UI. The [Chinese README](./README.md) is the primary source of truth. Corrections and improvement suggestions are welcome.

[中文](./README.md)

<img src="./doc/assets/Preview.png" style="width:50%;" />

RimCrow, formerly RimModManager, is a desktop mod manager for **RimWorld**. It brings mod scanning, load order management, backups, Workshop tools, Git-based mod sources, log troubleshooting, texture optimization, and AI-assisted diagnosis into one app.

![Main interface](./doc/assets/主界面.png)

## Branch Submission Notice

> This repository is currently submitted as a **feature branch, `feat/rimworld-1.7-mcp`**, for upstream review. It integrates a built-in MCP Server on top of RimWorld 1.7 (Waylith) adaptation. It is **not** an upstream release and does **not** ship an official prebuilt package.

- **Base:** upstream `Inky-Feather/RimCrow` `main` (`9074060`). This branch integrates RimWorld 1.7 (Waylith) adaptation with a built-in MCP Server.
- **What this branch contains:**
  - RimWorld 1.7 (Waylith) adaptation: parsing the Waylith `Player.log` format, unifying version-compatibility inheritance, fixing the `get_initial_data` health field, and version `0.24.20`.
  - A built-in MCP Server (`backend/mcp_server.py`, stdio transport, 22 tools with read-only / write / high-risk tiers), plus the [MCP Interface Reference](./doc/MCP接口说明.md) and [AI Usage Guide](./doc/AI使用说明.md) (both Chinese).
- **Scope:** 1.7 adaptation and the built-in MCP Server, with their tests and documentation. It does not include packaged release artifacts, the helper tool mod, cross-platform 1.7 adaptation, or a major version bump.
- **Verification:** Automated tests, an isolated-copy launch, and a desktop GUI smoke test were performed on Windows with RimWorld 1.7.5041. On the MCP side, the 22-tool listing, stdio smoke test, and read-only tools against an isolated sandbox copy of real 1.7 data passed. The helper tool mod's real-time event bridge was not live-tested on 1.7, and macOS / Linux are unverified. See the [MCP Interface Reference](./doc/MCP接口说明.md) and [RimWorld 1.7 (Waylith) Status](#rimworld-17-waylith-status) for details.
- **Try it:** run this branch from source as described in [Development on This Branch](#development-on-this-branch); for CLI / AI Agent integration see the [MCP Interface Reference](./doc/MCP接口说明.md) and [AI Usage Guide](./doc/AI使用说明.md) (both Chinese). For normal use, use the [Upstream Releases and Upgrades](#upstream-releases-and-upgrades) instead; upstream release packages do **not** contain this branch's changes.
- **Submit it:** push this branch to a contributor fork and open a Pull Request against upstream `main`. Do not push directly to upstream `main` or `dev`.

## Documentation

Chinese docs are the primary source of truth. English docs are maintained as paired user-facing guides for the main workflows.

- MCP / AI agents: see the [MCP Interface Reference](./doc/MCP接口说明.md) (tool catalogue, stdio registration, verification scope) and the [AI Usage Guide](./doc/AI使用说明.md) (operator handbook). Both are in Chinese.
- First run: see [Quick Start](./doc/en/01-quick-start.md).
- Paths and launch: see [Profiles and Paths](./doc/en/02-environment-and-paths.md).
- Mod lists and load order: see [Mod List and Load Order](./doc/en/04-mod-list-and-load-order.md).
- Auto sort and rules: see [Auto Sort and Rules](./doc/en/05-auto-sort-and-rules.md).
- Workshop and download sources: see [Workshop and Download Sources](./doc/en/03-workshop-and-download-sources.md).
- Backup, import, and export: see [Backup, Import, and Export](./doc/en/06-backup-import-export.md).
- Logs and AI diagnosis: see [Logs and AI Diagnosis](./doc/en/08-logs-and-ai-diagnosis.md).
- Texture optimization: see [Texture Optimization](./doc/en/07-texture-optimization.md).

## Platform Status

| Platform | Status | Notes |
| --- | --- | --- |
| Windows | Primary platform | Desktop mode, packaging, and full workflows are mainly verified on Windows. WebView2 Runtime is required. |
| macOS | Basic path support | Basic path detection for RimWorld, Steam, user data, Player.log, and Steam launch paths is available. Packaging quality is not promised yet. |
| Linux | In progress | Some Steam path detection has been added, but desktop runtime, Steamworks, and packaging are not guaranteed yet. |

### RimWorld 1.7 (Waylith) Status

- **Windows: verified with RimWorld 1.7.5041.**
  - Backend: locates and parses the new Waylith `Player.log` format (metadata header, timestamps, levels, stack traces, error grouping); rule checks, import validation, and Workshop filtering now share the "exact match first, otherwise nearest lower version" inheritance rule so mods that only declare support for 1.6 are not wrongly treated as incompatible on 1.7.
  - Live / GUI smoke test: in an isolated copy, a new temporary profile was created from the desktop UI and RimWorld 1.7.5041 was launched to the main menu; the manager entered its quiet idle page, and the game log entry read the newly generated 1.7 `Player.log` (timestamps, levels, and stack traces). The top-level `data.context_healthy` of `get_initial_data` now follows the active profile's health state.
  - Verification channel: isolated copy with a temporary profile and temporary data. MCP read-only tools were verified against an isolated sandbox copy of real 1.7 data; write tools were exercised only by automated tests and temporary copies, never against a release build or the user's real profiles. See the [MCP Interface Reference](./doc/MCP接口说明.md) (Chinese) for MCP-side evidence.
- **macOS / Linux: unverified.** No RimWorld 1.7 samples were available on these platforms, so the 1.7 paths and log handling are not verified there.
- **Known limitations:**
  - The helper tool mod's real-time log stream (JSONL event bridge for `RimCrow_Realtime.log`) was not live-tested on 1.7 because the helper tool mod is not shipped in the main repository. What was verified is reading and parsing the newly generated `Player.log` in the log page, plus protocol-level MCP tests for `wait_event` / `read_logs`.
  - `-savedatafolder`: on 1.7.5041 it redirects `Config`, `HardwareProfile`, `ShaderCache`, and `Saves` (leaving the default save folder untouched), but Waylith still writes `Player.log` to the default `AppData/LocalLow/Ludeon Studios/RimWorld by Ludeon Studios/Logs/Player.log`; log collection must keep reading the default log location.
  - `-popupwindow`: launching 1.7.5041 with this argument and producing a log works, but window borders / fullscreen appearance were not visually verified; this branch does not claim native borderless support on 1.7.
  - This branch ships no official prebuilt release package. The upstream packaging scripts remain available for local self-builds only; locally built artifacts are for review and testing and must not be presented as official upstream releases.

## Main Features

- Scan RimWorld mods from local folders, Workshop folders, and the manager library.
- Enable, disable, group, tag, color, annotate, and batch-edit mods.
- Manage load order with drag-and-drop, auto sort, rules, dependencies, interlocked mods, and issue hints.
- Maintain multiple RimWorld profiles with separate paths, user data, backups, rules, and launch settings.
- Back up, restore, compare, import, and export load orders.
- Search and manage Steam Workshop items, collections, SteamCMD downloads, and Steam client subscriptions.
- Track GitHub, GitLab, GitGud, zip, and other direct mod sources.
- Detect missing items, duplicate package IDs, coexisting versions, removed mods, and leftover records.
- View game logs, group common errors, search file contents, and use AI-assisted log diagnosis.
- Optimize textures with DDS generation, scaling options, fallback handling, and cleanup tools.
- Export mod recommendation lists in several formats.
- Use the multi-language UI and external translation workflow.
- Built-in MCP Server (added by this branch; stdio transport, 22 tools): lets external CLI tools / AI agents read profiles, mods, load order, backups, groups, logs, and settings, and perform scan, sort, save, and group-maintenance actions after confirmation. Tools are tiered as read-only / write / high-risk; see the [MCP Interface Reference](./doc/MCP接口说明.md) and [AI Usage Guide](./doc/AI使用说明.md) (both Chinese).

## Upstream Releases and Upgrades

The download channels and release packages below belong to upstream `Inky-Feather/RimCrow` and are useful for normal use or as a baseline. **This branch, `feat/rimworld-1.7-mcp`, does not publish its own official installer, and existing upstream packages do not include this branch's 1.7 adaptation or MCP Server.** To try this branch, run from source as described in [Development on This Branch](#development-on-this-branch) or build it yourself.

If you only want to use RimCrow, download an upstream release build instead of running from source.

- Lanzou Cloud: https://wwbns.lanzouu.com/b00mq4tqgf
  Password: `aite`
- GitHub Releases: https://github.com/Inky-Feather/RimCrow/releases

## Quick Start

1. Prepare the RimWorld installation and the mod environment you want to manage.
2. For normal use, download and extract an upstream release package. To try this branch, start it from source as described in [Development on This Branch](#development-on-this-branch) (upstream packages do not include the 1.7 adaptation or MCP Server). For external tool integration, see the [MCP Interface Reference](./doc/MCP接口说明.md).
3. Start RimCrow and confirm the RimWorld game folder, user data folder, Workshop folder, and manager library folder.
4. Scan mods.
5. Enable the mods you want.
6. Run auto sort.
7. Check red errors and yellow warnings.
8. Save the load order, then launch the game.

## Common Troubleshooting

- Blank window or frontend timeout: install or repair Microsoft Edge WebView2 Runtime. Browser mode can help isolate desktop shell issues.
- Wrong game or data path: reselect the RimWorld game folder, user data folder, and Workshop folder, then scan again.
- SteamCMD download failure: check SteamCMD setup, proxy settings, network access, disk space, and whether the Workshop item is still available.
- AI request failure: check protocol, Base URL, API key, model name, proxy, quota, and provider status.
- Update failure (upstream release): download the full package from another release channel and overwrite the old installation. This does not apply to feature-branch builds, which are run from source.

## Development on This Branch

### Branches

| Branch | Purpose |
| --- | --- |
| `feat/rimworld-1.7-mcp` (this branch) | Contribution branch integrating a built-in MCP Server on top of RimWorld 1.7 (Waylith) adaptation, based on upstream `main` at `9074060`, intended for an upstream Pull Request. |
| upstream `main` | Stable baseline following upstream releases; it does not contain this branch's changes. |
| upstream `dev` | Upstream active development branch. Use it only as a reference when resolving conflicts; do not merge into upstream branches from here. |

- The review entry point is [Branch Submission Notice](#branch-submission-notice). Before submitting, make sure `git status` is clean, the backend tests, frontend version-compatibility tests, and MCP smoke tests pass.
- This branch has no official prebuilt package. Running from source or building locally is only for reviewing and trying the 1.7 adaptation and MCP Server.
- This branch contains the 1.7 adaptation and the built-in MCP Server (`backend/mcp_server.py`, `scripts/smoke_mcp.py`, `tests/test_mcp_server.py`, and the MCP / AI docs). It does not include helper tool mods or cross-platform 1.7 adaptation. Do not mix other branches or uncommitted local changes into the PR.

### Get the Source

Before the branch is merged upstream, it lives in the contributor's fork as `feat/rimworld-1.7-mcp`. Replace `<fork-url>` with the fork that hosts the Pull Request:

```powershell
git clone --recurse-submodules <fork-url>
cd RimCrow
git fetch origin feat/rimworld-1.7-mcp
git switch feat/rimworld-1.7-mcp
```

If you cloned without `--recurse-submodules`, run the following inside the repository:

```powershell
git submodule update --init --recursive
```

Basic setup:

```powershell
uv sync
cd frontend
npm install
cd ..
```

Run in development mode:

```powershell
cd frontend
npm run dev
cd ..
uv run python main.py
```

Or build the frontend and run the local build:

```powershell
cd frontend
npm run build
cd ..
uv run python main.py
```

### Run the MCP Server (Added by This Branch)

The MCP Server is a separate windowless process that shares the same SQLite data as the desktop app. External CLI tools / AI agents connect over stdio, so the desktop GUI does not need to be open. Run these commands from the project root:

```powershell
uv run python -m backend.mcp_server            # start the MCP server (stdio; launched by the host)
uv run python -m backend.mcp_server --dry-run  # print the tool list and exit
```

Complete profile setup in the desktop app first. A brand-new environment without a configured profile is in locked mode, and read tools return `context_healthy=False` instead of data. See the [MCP Interface Reference](./doc/MCP接口说明.md) for host configuration (stdio command / args / cwd), the 22 tools with their parameters and risk tiers, and read/write caveats; see the [AI Usage Guide](./doc/AI使用说明.md) for the assistant-side handbook (both Chinese).

Run tests:

```powershell
uv run pytest -q tests
```

Key regression checks for this branch (Windows / RimWorld 1.7.5041):

```powershell
# Backend: Waylith log parsing, version inheritance, import checks, Workshop selection, context_healthy
uv run pytest -q tests/test_game_logs_waylith.py tests/test_version_compat.py tests/test_import_check.py tests/test_workshop_selection.py tests/test_profile_and_scanner.py

# Frontend: version compatibility / effective version selection
cd frontend
node --test --experimental-loader ./tests/esm-loader.mjs tests/versionCompat.test.mjs
```

If the full suite has an unrelated pre-existing failure (for example a packaging/platform-specific case), disclose it in the PR instead of weakening assertions to make it green.

MCP checks (run from the project root):

```powershell
# Protocol and tool registration unit tests (15 tests)
uv run --frozen python -m pytest tests/test_mcp_server.py -q

# List MCP tools (should print 22 tools)
uv run --frozen python scripts/smoke_mcp.py __list__

# Call a read-only tool as a smoke test
uv run --frozen python scripts/smoke_mcp.py list_profiles
```

`smoke_mcp.py` instantiates the backend in windowless `browser` runtime mode; it creates ignored runtime directories such as `data/` under the project root and binds a random local port (released on exit). Do not point it at real user profiles for write tests. MCP read-only tools were verified on an isolated sandbox copy of real 1.7 data; write tools were exercised only by automated tests and temporary copies. See the [MCP Interface Reference](./doc/MCP接口说明.md) (Chinese) for the full verification scope and known limitations.

### Packaging (Self-Build Only)

This branch ships no official prebuilt release package. The upstream packaging scripts (`pack_pyinstaller.py`, `pack_nuitka.py`) remain available for local self-builds only; locally built artifacts are for review and testing and must not be presented as official upstream releases.

## Translation

The UI currently includes:

- Simplified Chinese: `zh-CN`
- Traditional Chinese: `zh-TW`
- English: `en`
- German: `de`
- Korean: `ko`
- Russian: `ru`

Chinese source text in code is the default reference for built-in locales. After changing source UI text, run the locale sync scripts described in the Chinese README.

## Privacy And Safety

RimCrow mainly works with local RimWorld files, mod folders, configuration, logs, and its own database.

Sensitive fields such as AI API keys, Steam Web API keys, and proxy credentials are stored through the system credential store when possible. Logs and API parameters are masked where supported, but you should still review logs, configs, and exported packages before sharing them.

Features that use AI providers, Steam, GitHub, Lanzou Cloud, community rules, or external databases may send requests to those third-party services. Local list management, sorting, and backup workflows can still be used without network-dependent features.

## License

MIT
