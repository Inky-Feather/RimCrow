# Mod Localization Audit

This document describes RimCrow's built-in **Mod Localization Audit**: it checks the Simplified Chinese status of installed mods based on the current profile's scan results, finds missing Chinese, Traditional-only mods, possibly partial translations, and installed-but-inactive localization packs, and provides workshop candidate search, one-click pack enabling, and report export.

Scope and boundaries:

- The audit is **read-only**: it does not modify mod files or `ModsConfig.xml`. The load order is only saved after you click "Enable pack" and confirm.
- It reuses the current profile's mod scan results, rule resolution, and language pack ownership inference. No extra tools or configuration are required.
- Workshop candidates are search suggestions ranked by name relevance and subscriber count; they are not guaranteed to be the right pack. Open the workshop page before subscribing.

## Entry and Layout

Click the localization audit button (language icon) in the top toolbar to open the panel. The header shows the current game version and active mod count, followed by summary cards, a filter toolbar, and the mod list.

Summary cards also act as filters:

| Card | Meaning |
| --- | --- |
| Active mods | Non-official mods in the current active list |
| Built-in Chinese | Mods with non-empty Simplified Chinese language files |
| Covered by pack | Mods without built-in Chinese that have an installed localization pack |
| Localization pack | Mods detected as language / localization packs themselves |
| Missing Chinese | Has language files, but no Simplified Chinese and no related pack (includes Traditional-only) |
| No text | Code-only, texture-only, or patch-only mods without any language files; excluded from missing counts and candidate search |
| Has candidates | Mods with at least one workshop candidate |
| Needs attention | Mods with any problem hint |
| Disabled | Physically disabled mods (enable "Include disabled" or click this card) |

The toolbar filters by mod name, package ID, workshop ID, or candidate title. The "Include disabled" switch controls whether physically disabled mods are mixed into the list.

## Categories and Problem Hints

Each mod falls into one category:

- **Official**: Core and official DLC, excluded from missing-Chinese checks.
- **Built-in Chinese**: `Languages` contains a non-empty Simplified Chinese language folder (including `.tar` packs).
- **Localization pack**: detected as a language / localization pack (RimCrow type flag, or a pack-like name / package ID with Chinese files).
- **Covered by pack**: no built-in Chinese, but an associated localization pack is installed (enabled or not).
- **Missing Chinese**: none of the above, and the mod has language files (English or another language).
- **No text**: the mod has no language files at all (e.g. code libraries such as Harmony or FSharp.Core, or texture-only / patch-only mods); excluded from missing counts, pack ownership, and candidate searches.

Language scanning follows RimWorld's loading rules for the mod's effective folders: when `LoadFolders.xml` exists, the version block matching the current game version is used and `IfModActive` / `IfModNotActive` conditions are applied; otherwise the root folder and the closest version subfolder (e.g. `1.7/Languages`) are scanned. Stale records whose directory no longer exists are skipped.

Problem hints include:

- Multiple localization packs enabled for the same mod; the last loaded one takes effect.
- Localization pack installed but not enabled: the target has related packs, but none is in the active list.
- Localization pack matches no mod: no dependency info, and name / package ID containment finds no target.
- Traditional Chinese only, no Simplified Chinese.
- Possibly partial translation: a built-in Chinese mod also has an English folder with at least 20 entries, and Chinese entries are less than half of English entries.
- Localization pack may not match the current game version: none of its declared supported versions includes the current major version.

### Relaxed Options

The toolbar provides three relaxed options. They **only suppress the matching problem hints without changing mod categories**, apply to the current audit only, and are not written to global settings:

- Allow outdated: when all declared supported versions of a pack are older than the current major version, stop flagging the version mismatch and mark the note with "Outdated localization (allowed)".
- Allow Traditional only: stop flagging mods that only have Traditional Chinese.
- Allow partial: stop flagging possibly partial translations.

## How Packs Link to Target Mods

1. RimCrow's language pack ownership inference (high / medium confidence) and dependency declarations come first; one pack can target multiple mods.
2. If there is no dependency info or none matches, name / package ID containment is used as a fallback.

## Workshop Candidate Search and Subscription

"Search workshop candidates" tries three queries for each active mod missing Simplified Chinese: "<name> 汉化", "<name> Chinese", and "<name> 中文". Up to 3 candidates are kept per mod. Mods without language files ("No text") or with only generic words in their name (such as a bare `Core`) are skipped without querying.

Candidate matching rules:

- Full mod name in the title → high confidence (leading tags like `[KV]` or `【】` are stripped before comparing).
- Primary name before a colon / dash in the title (e.g. `RimFridge: Now with Shelves!` → `RimFridge`), all significant words in the title, or the full mod name in the description → medium confidence.
- A single word match is not enough, and generic words such as `core`, `mod`, `framework`, or `library` cannot qualify a match on their own (for example, `FSharp.Core` does not match `A Rim Reborn - Core ... 汉化`).
- Candidates are ordered by confidence (high → medium → low), then score and subscribers. After a search completes, the list moves mods with candidates to the top (high confidence first).

- When a Steam Web API Key is configured in settings, RimCrow's existing online workshop search (`QueryFiles`) is used.
- Without an API key, only the local external workshop cache is searched; results may be limited and the UI shows a hint.

Each candidate provides "Open workshop" (opens the page through the Steam client) and "Subscribe" (uses RimCrow's existing Steam subscription flow; RimCrow refreshes automatically after the subscription task completes). Already-installed workshop items are not recommended again.

## Enable Installed but Inactive Packs

Packs that are installed but not enabled (either the pack row itself or a target mod row showing "Localization pack installed but not enabled") get an "Enable pack" button:

1. After confirmation, RimCrow smart-inserts the pack into the active list (usually right after its target mod) and saves `ModsConfig.xml` through the existing load order save mechanism.
2. If `ModsConfig.xml` on disk was changed externally, the existing conflict flow is used instead of silently overwriting it.
3. After success, the main window's active list, version baseline, and enrichment flags are synchronized.

## Exporting Reports

The panel exports Markdown or JSON through a save dialog (defaults to the desktop):

- Markdown: summary table, recommended subscriptions (high / medium confidence), low-confidence candidates, missing-Chinese list, problem hints, and notes.
- JSON: export time, game version, relaxed options, summary, recommendations, and per-mod results for scripts or AI follow-up.

Reports include workshop candidates already queried in this session, so no extra network requests are needed.

## Known Limitations

- Pack-to-mod association is heuristic; unmatched packs are flagged as "matches no mod". You can fix this with RimCrow's rule / language pack ownership override and re-run the audit.
- When multiple packs are enabled, the effective pack is inferred from the last loaded enabled pack in `ModsConfig.xml`; pack contents are not inspected.
- "Built-in Chinese" only means Simplified Chinese files exist; it does not mean the translation is complete.
- The partial-translation hint only compares entry counts and does not judge translation quality.
- Candidate search depends on Steam online search or the local cache; failures are reported per mod and never treated as "no localization exists".
