from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from typing import Any, Iterable


# 官方内容（Core 与 DLC）不参与汉化缺失判定。
OFFICIAL_PACKAGE_IDS = {
    "ludeon.rimworld",
    "ludeon.rimworld.royalty",
    "ludeon.rimworld.ideology",
    "ludeon.rimworld.biotech",
    "ludeon.rimworld.anomaly",
    "ludeon.rimworld.odyssey",
}

PROBLEM_MULTI_PACK = "multi_pack"
PROBLEM_PACK_DISABLED = "pack_disabled"
PROBLEM_PACK_UNMATCHED = "pack_unmatched"
PROBLEM_TRADITIONAL_ONLY = "traditional_only"
PROBLEM_PARTIAL_ZH = "partial_zh"
PROBLEM_PACK_VERSION_MISMATCH = "pack_version_mismatch"

CATEGORY_OFFICIAL = "official"
CATEGORY_BUILTIN_ZH = "builtin_zh"
CATEGORY_LOCALIZATION_PACK = "localization_pack"
CATEGORY_COVERED_BY_PACK = "covered_by_pack"
CATEGORY_MISSING_ZH = "missing_zh"

LOC_NAME_KEYWORDS = (
    "汉化", "漢化", "简体", "简中", "繁中", "繁體", "中文化", "中文", "chinese",
    "localization", "localisation", "本地化", "翻译", "翻譯", "语言包", "語言包",
    "language pack", "zh-cn", "zh_cn",
)
LOC_ID_MARKERS = {
    "zh", "cn", "chs", "cht", "zhcn", "zhtw", "zh-cn", "zh_cn", "chinese",
    "hanhua", "l10n", "localization", "translation",
}


@dataclass
class AuditOptions:
    """宽松判定开关：只取消对应的问题提示，不改变模组的汉化状态。"""

    allow_outdated_zh: bool = False
    allow_traditional_only: bool = False
    allow_partial_zh: bool = False

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "AuditOptions":
        payload = payload or {}
        return cls(
            allow_outdated_zh=bool(payload.get("allow_outdated_zh") or payload.get("allowOutdatedZh")),
            allow_traditional_only=bool(payload.get("allow_traditional_only") or payload.get("allowTraditionalOnly")),
            allow_partial_zh=bool(payload.get("allow_partial_zh") or payload.get("allowPartialZh")),
        )


@dataclass
class LanguageScan:
    has_zh: bool = False
    has_traditional: bool = False
    has_english: bool = False
    zh_files: int = 0
    zh_entries: int = 0
    en_entries: int = 0
    zh_packaged: bool = False


def normalize_package_id(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.endswith("_steam"):
        return text[:-6]
    if text.endswith("_local"):
        return text[:-6]
    return text


def is_official_package(package_id: Any, store: Any = "") -> bool:
    normalized = normalize_package_id(package_id)
    if normalized in OFFICIAL_PACKAGE_IDS or normalized.startswith("ludeon.rimworld."):
        return True
    return str(store or "").strip().lower() == "dlc"


def normalize_key(value: Any) -> str:
    text = str(value or "")
    return "".join(ch.lower() for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def is_localization_name(name: Any) -> bool:
    lower = str(name or "").lower()
    return any(keyword in lower for keyword in LOC_NAME_KEYWORDS)


def is_localization_id(package_id: Any) -> bool:
    normalized = normalize_package_id(package_id)
    if not normalized:
        return False
    segments = [segment for segment in normalized.split(".") if segment]
    if not segments:
        return False
    if segments[0] in LOC_ID_MARKERS or segments[-1] in LOC_ID_MARKERS:
        return True
    if len(segments[0]) >= 3 and segments[0].endswith("zh"):
        return True
    return any(marker in segment for segment in segments for marker in ("chinesepack", "hanhua", "zhongwen"))


def game_major_version(game_version: Any) -> str:
    """从 "1.7.5028 rev893" 这类版本串取主版本 "1.7"。"""
    text = str(game_version or "").strip()
    if not text:
        return ""
    first = text.split()[0]
    parts = first.split(".")
    if len(parts) >= 2:
        return f"{parts[0]}.{parts[1]}"
    return first


def parse_version(value: Any) -> list[int] | None:
    text = str(value or "").strip()
    if not text:
        return None
    first = text.split()[0]
    numbers: list[int] = []
    for part in first.split("."):
        digits = ""
        for char in part:
            if char.isdigit():
                digits += char
            else:
                break
        if not digits:
            break
        numbers.append(int(digits))
    return numbers or None


def compare_versions(left: list[int], right: list[int]) -> int:
    length = max(len(left), len(right))
    for index in range(length):
        x = left[index] if index < len(left) else 0
        y = right[index] if index < len(right) else 0
        if x != y:
            return -1 if x < y else 1
    return 0


def is_outdated_version(supported: Iterable[Any] | None, game_major: str) -> bool:
    """汉化包标注支持的所有版本是否都低于当前游戏主版本。"""
    versions = [str(item or "").strip() for item in (supported or []) if str(item or "").strip()]
    game_major = str(game_major or "").strip()
    if not versions or not game_major:
        return False
    if any(version == "*" for version in versions):
        return False
    if any(version.lower() == game_major.lower() for version in versions):
        return False
    current = parse_version(game_major)
    if current is None:
        return False
    parsed_any = False
    for version in versions:
        parsed = parse_version(version)
        if parsed is None:
            return False
        parsed_any = True
        if compare_versions(parsed, current) >= 0:
            return False
    return parsed_any


def _is_simplified_folder(lower: str) -> bool:
    if lower.startswith("chinesesimplified"):
        return True
    if lower.startswith("chinese ("):
        return any(token in lower for token in ("simplified", "简体", "简中", "簡體"))
    return lower in {"chinese", "chinese_simplified", "zh-cn", "zh_cn", "zhcn", "chs", "sc"}


def _is_traditional_folder(lower: str) -> bool:
    if lower.startswith("chinesetraditional"):
        return True
    if lower.startswith("chinese ("):
        return any(token in lower for token in ("traditional", "繁體", "繁体", "繁中"))
    return lower in {"zh-tw", "zh_tw", "zhtw", "cht", "tc"}


def _is_english_folder(lower: str) -> bool:
    return lower in {"english", "en"} or lower.startswith("english (") or lower.startswith("english(")


def count_language_entries(xml_path: Path) -> int:
    """统计语言 xml 根节点（LanguageData）的直接子元素个数。"""
    try:
        if not xml_path.is_file() or xml_path.stat().st_size == 0:
            return 0
        root = ET.parse(xml_path).getroot()
        return len(list(root)) if root is not None else 0
    except Exception:
        return 0


@lru_cache(maxsize=512)
def _scan_languages_cached(path_text: str, mtime_key: tuple[tuple[str, int], ...]) -> LanguageScan:
    # mtime_key 仅用于让缓存随目录变化失效，本身不参与扫描逻辑。
    result = LanguageScan()
    lang_dir = Path(path_text) / "Languages"
    if not lang_dir.is_dir():
        return result
    try:
        for entry in lang_dir.iterdir():
            lower = entry.name.lower()
            if entry.is_dir():
                if _is_simplified_folder(lower):
                    count = 0
                    for file_path in entry.rglob("*.xml"):
                        if not file_path.is_file() or file_path.stat().st_size == 0:
                            continue
                        count += 1
                        result.zh_entries += count_language_entries(file_path)
                    if count > 0:
                        result.has_zh = True
                        result.zh_files += count
                elif _is_traditional_folder(lower):
                    result.has_traditional = True
                elif _is_english_folder(lower):
                    result.has_english = True
                    for file_path in entry.rglob("*.xml"):
                        if not file_path.is_file() or file_path.stat().st_size == 0:
                            continue
                        result.en_entries += count_language_entries(file_path)
            elif lower.endswith(".tar"):
                base_name = lower[:-4].strip()
                if _is_simplified_folder(base_name):
                    result.has_zh = True
                    result.zh_packaged = True
                    result.zh_files += 1
                elif _is_traditional_folder(base_name):
                    result.has_traditional = True
    except Exception:
        return result
    return result


def scan_languages(mod_path: Any) -> LanguageScan:
    text = str(mod_path or "").strip()
    if not text:
        return LanguageScan()
    path = Path(text)
    if not path.is_dir():
        return LanguageScan()
    try:
        lang_dir = path / "Languages"
        mtime_key: tuple[tuple[str, int], ...] = ()
        if lang_dir.is_dir():
            entries = []
            for entry in sorted(lang_dir.iterdir(), key=lambda item: item.name.lower()):
                try:
                    entries.append((entry.name.lower(), int(entry.stat().st_mtime)))
                except OSError:
                    continue
            mtime_key = tuple(entries)
        return _scan_languages_cached(str(path), mtime_key)
    except Exception:
        return LanguageScan()


def _language_scan_from_metadata(mod: dict[str, Any]) -> LanguageScan:
    """磁盘路径不可用时，退回到 RimCrow 扫描出的 supported_languages 元数据。"""
    languages = {str(item or "").strip().lower() for item in (mod.get("supported_languages") or [])}
    has_zh = bool({"zh-cn", "zh_cn", "zhcn", "chinese", "chs"} & languages)
    has_traditional = bool({"zh-tw", "zh_tw", "zhtw", "cht"} & languages)
    has_english = "en" in languages or "english" in languages
    return LanguageScan(has_zh=has_zh, has_traditional=has_traditional, has_english=has_english)


def _mod_language_scan(mod: dict[str, Any]) -> LanguageScan:
    path = str(mod.get("path") or "").strip()
    if path and os.path.isdir(path):
        return scan_languages(path)
    return _language_scan_from_metadata(mod)


def _extract_rule_package_ids(rules: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    if isinstance(rules, dict):
        # 生效规则里 dependencies / load_after 等以 {target_id: rule} 字典保存。
        for key in rules.keys():
            package_id = normalize_package_id(key)
            if package_id and package_id not in seen:
                seen.add(package_id)
                result.append(package_id)
        return result
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        package_id = normalize_package_id(rule.get("package_id") or rule.get("target_id") or rule.get("id"))
        if package_id and package_id not in seen:
            seen.add(package_id)
            result.append(package_id)
    return result


def _pack_dependency_ids(pack: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()

    def add(values: Iterable[str]) -> None:
        for value in values:
            if value and value not in seen:
                seen.add(value)
                ids.append(value)

    owner_result = pack.get("language_pack_owner_result")
    if isinstance(owner_result, dict) and str(owner_result.get("summary_confidence") or "").lower() in {"high", "medium"}:
        owners = owner_result.get("owners")
        if isinstance(owners, list):
            add(normalize_package_id(owner.get("package_id") if isinstance(owner, dict) else owner) for owner in owners)
    rules = pack.get("rules")
    if isinstance(rules, dict):
        add(_extract_rule_package_ids(rules.get("dependencies")))
    add(_extract_rule_package_ids(pack.get("dependencies_mods")))
    return ids


def _is_language_pack_mod(mod: dict[str, Any], lang: LanguageScan) -> bool:
    if mod.get("is_language_pack") is True:
        return True
    if str(mod.get("user_mod_type") or "").strip() == "LanguagePack":
        return True
    if str(mod.get("mod_type") or "").strip() == "LanguagePack":
        return True
    return lang.has_zh and (is_localization_name(mod.get("name")) or is_localization_id(mod.get("package_id")))


def _strip_author(package_id: str) -> str:
    index = package_id.find(".")
    return package_id[index + 1:] if 0 <= index < len(package_id) - 1 else package_id


def _problem(kind: str, **params: Any) -> dict[str, Any]:
    return {"type": kind, "params": params}


def format_problem_zh(problem: dict[str, Any]) -> str:
    """把结构化问题转成中文文本（报告导出与测试用）。"""
    kind = str(problem.get("type") or "")
    params = problem.get("params") or {}
    if kind == PROBLEM_MULTI_PACK:
        return f"多汉化包并存：{params.get('count', 0)} 个已启用（生效：{params.get('effective', '')}）"
    if kind == PROBLEM_PACK_DISABLED:
        return f"汉化包已安装但未启用：{params.get('packs', '')}"
    if kind == PROBLEM_PACK_UNMATCHED:
        return "汉化包未匹配到原模组"
    if kind == PROBLEM_TRADITIONAL_ONLY:
        return "仅有繁体中文，无简体"
    if kind == PROBLEM_PARTIAL_ZH:
        return f"疑似部分汉化：中文条目 {params.get('zh_entries', 0)} / 英文条目 {params.get('en_entries', 0)}（相对英文语言包 {params.get('percent', 0)}%）"
    if kind == PROBLEM_PACK_VERSION_MISMATCH:
        return f"汉化包可能不适用于当前游戏版本 {params.get('game_major', '')}（标注支持 {'、'.join(params.get('supported') or [])}）"
    return kind


def _join_names(items: list[dict[str, Any]], max_count: int = 3) -> str:
    names = [str(item.get("name") or item.get("package_id") or "") for item in items]
    if len(names) <= max_count:
        return "、".join(names)
    return "、".join(names[:max_count]) + f" 等 {len(names)} 个"


def _format_zh_percent(zh_entries: int, en_entries: int) -> int | None:
    if en_entries <= 0:
        return None
    return int(round(100.0 * zh_entries / en_entries))


def build_note(item: dict[str, Any]) -> str:
    category = item["category"]
    if category == CATEGORY_OFFICIAL:
        return "官方内容 · 内置简体中文"
    if category == CATEGORY_BUILTIN_ZH:
        note = f"内置简体中文 · {item['zh_files']} 个文件 · 条目 {item['zh_entries']}"
        if item["has_english"] and item["en_entries"] > 0:
            note += f"/{item['en_entries']}（{item['zh_percent']}%）"
        if item["has_traditional"]:
            note += " · 另有繁中"
        return note
    if category == CATEGORY_LOCALIZATION_PACK:
        targets = item.get("targets") or []
        note = "语言包 · 未匹配到原模组" if not targets else "语言包 → " + _join_names(targets, 3)
        if item.get("outdated_allowed"):
            note += " · 过时汉化（已允许）"
        return note
    if category == CATEGORY_COVERED_BY_PACK:
        effective = item.get("effective_pack")
        if effective:
            enabled_count = len([pack for pack in item.get("packs") or [] if pack.get("active")])
            disabled_count = len([pack for pack in item.get("packs") or [] if not pack.get("active")])
            note = f"汉化来自：{effective.get('name', '')}（生效）"
            if enabled_count > 1:
                note += f" · 另有 {enabled_count - 1} 个启用"
            if disabled_count > 0:
                note += f" · {disabled_count} 个已安装未启用"
            return note
        packs = item.get("packs") or []
        if packs:
            return "汉化包已安装但未启用：" + _join_names(packs, 2)
        return "缺失简体中文"
    return "缺失简体中文"


def audit_mods(
    mods: list[dict[str, Any]],
    active_ids: Iterable[Any] | None = None,
    game_version: str = "",
    options: AuditOptions | None = None,
    disabled_mods: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """对当前环境的模组做汉化体检，返回 items 与 summary。"""
    options = options or AuditOptions()
    game_major = game_major_version(game_version)

    active_tokens = [str(token or "").strip() for token in (active_ids or []) if str(token or "").strip()]
    active_set = {normalize_package_id(token) for token in active_tokens if normalize_package_id(token)}
    load_index: dict[str, int] = {}
    for index, token in enumerate(active_tokens):
        canonical = normalize_package_id(token)
        if canonical and canonical not in load_index:
            load_index[canonical] = index

    entries: list[tuple[dict[str, Any], bool]] = [(mod, False) for mod in (mods or []) if isinstance(mod, dict)]
    for mod in (disabled_mods or []):
        if isinstance(mod, dict):
            entries.append((mod, True))

    items: list[dict[str, Any]] = []
    item_by_id: dict[str, dict[str, Any]] = {}
    raw_mod_by_id: dict[str, dict[str, Any]] = {}

    for mod, is_disabled in entries:
        package_id = normalize_package_id(mod.get("package_id"))
        if not package_id:
            continue
        # 同一包名同时出现在可见列表与禁用列表时，只保留先出现（未禁用）的记录。
        if package_id in item_by_id:
            continue
        raw_mod_by_id[package_id] = mod
        lang = _mod_language_scan(mod)
        official = is_official_package(package_id, mod.get("store"))
        is_pack = False if official else _is_language_pack_mod(mod, lang)
        active = (package_id in active_set) and not is_disabled
        if official:
            category = CATEGORY_OFFICIAL
        elif lang.has_zh and is_pack:
            category = CATEGORY_LOCALIZATION_PACK
        elif lang.has_zh:
            category = CATEGORY_BUILTIN_ZH
        else:
            category = CATEGORY_MISSING_ZH  # 稍后根据关联的汉化包升级为 covered_by_pack
        zh_percent = _format_zh_percent(lang.zh_entries, lang.en_entries) if lang.has_english else None
        author = mod.get("author")
        if isinstance(author, list):
            author = "、".join(str(item) for item in author if str(item).strip())
        item: dict[str, Any] = {
            "package_id": package_id,
            "name": str(mod.get("name") or mod.get("alias_name") or package_id),
            "author": str(author or ""),
            "path": str(mod.get("path") or ""),
            "store": str(mod.get("store") or ""),
            "workshop_id": str(mod.get("workshop_id") or "").strip(),
            "active": active,
            "disabled": bool(is_disabled or mod.get("disabled")),
            "official": official,
            "is_language_pack": bool(is_pack),
            "category": category,
            "has_zh": bool(lang.has_zh),
            "has_traditional": bool(lang.has_traditional),
            "has_english": bool(lang.has_english),
            "zh_files": int(lang.zh_files),
            "zh_entries": int(lang.zh_entries),
            "en_entries": int(lang.en_entries),
            "zh_percent": zh_percent,
            "packs": [],
            "effective_pack": None,
            "targets": [],
            "outdated_allowed": False,
            "supported_versions": [str(v) for v in (mod.get("supported_versions") or [])],
            "problems": [],
            "candidates": [],
            "_disabled": bool(is_disabled),
        }
        items.append(item)
        item_by_id[package_id] = item

    # 1) 汉化包 → 目标模组关联：依赖 / 归属结果优先，一包可关联多个模组。
    packs = [item for item in items if item["is_language_pack"]]
    for pack in packs:
        raw_mod = raw_mod_by_id.get(pack["package_id"]) or {}
        dependency_ids = _pack_dependency_ids(raw_mod)
        for target_id in dependency_ids:
            target = item_by_id.get(target_id)
            if target is None or target is pack or target["is_language_pack"] or target["official"]:
                continue
            if target["package_id"] not in {existing["package_id"] for existing in pack["targets"]}:
                pack["targets"].append({"package_id": target["package_id"], "name": target["name"]})

    # 2) 没有依赖信息或依赖未命中时，用名称 / 包 ID 包含关系兜底。
    for pack in packs:
        if pack["targets"]:
            continue
        pack_name_key = normalize_key(pack["name"])
        pack_id_key = normalize_key(pack["package_id"])
        best: dict[str, Any] | None = None
        best_len = 0
        for target in items:
            if target is pack or target["is_language_pack"] or target["official"] or target["has_zh"]:
                continue
            if target["disabled"]:
                continue
            candidates = (
                (normalize_key(target["package_id"]), 8),
                (normalize_key(_strip_author(target["package_id"])), 6),
                (normalize_key(target["name"]), 5),
            )
            for key, minimum_length in candidates:
                if len(key) < minimum_length:
                    continue
                if (key in pack_name_key or key in pack_id_key) and len(key) > best_len:
                    best_len = len(key)
                    best = target
        if best is not None:
            pack["targets"].append({"package_id": best["package_id"], "name": best["name"]})

    # 3) 目标模组反向记录汉化包，确定状态与生效包。
    for pack in packs:
        for target_ref in pack["targets"]:
            target = item_by_id.get(target_ref["package_id"])
            if target is None:
                continue
            target["packs"].append({
                "package_id": pack["package_id"],
                "name": pack["name"],
                "active": bool(pack["active"]),
                "load_index": load_index.get(pack["package_id"], 10**9),
            })

    for item in items:
        if item["category"] == CATEGORY_MISSING_ZH and item["packs"]:
            item["category"] = CATEGORY_COVERED_BY_PACK
            enabled = sorted([pack for pack in item["packs"] if pack["active"]], key=lambda pack: pack["load_index"])
            if enabled:
                item["effective_pack"] = {"package_id": enabled[-1]["package_id"], "name": enabled[-1]["name"]}
        # 对展示用的 packs 去掉内部排序字段。
        for pack in item["packs"]:
            pack.pop("load_index", None)

    # 4) 问题提示。
    for item in items:
        problems: list[dict[str, Any]] = item["problems"]
        if item["category"] == CATEGORY_COVERED_BY_PACK:
            enabled = [pack for pack in item["packs"] if pack["active"]]
            if enabled:
                effective = item["effective_pack"] or {}
                if len(enabled) > 1:
                    problems.append(_problem(PROBLEM_MULTI_PACK, count=len(enabled), effective=effective.get("name", "")))
            else:
                problems.append(_problem(PROBLEM_PACK_DISABLED, packs=_join_names(item["packs"], 2)))

        if item["is_language_pack"] and not item["targets"]:
            problems.append(_problem(PROBLEM_PACK_UNMATCHED))

        supported = item["supported_versions"]
        if item["is_language_pack"] and supported and game_major and game_major not in supported and "*" not in supported:
            if options.allow_outdated_zh and is_outdated_version(supported, game_major):
                item["outdated_allowed"] = True
            else:
                problems.append(_problem(PROBLEM_PACK_VERSION_MISMATCH, game_major=game_major, supported=supported))

        if item["category"] == CATEGORY_MISSING_ZH and item["has_traditional"] and not options.allow_traditional_only:
            problems.append(_problem(PROBLEM_TRADITIONAL_ONLY))

        if (
            not options.allow_partial_zh
            and item["category"] == CATEGORY_BUILTIN_ZH
            and not item["disabled"]
            and item["has_english"]
            and item["en_entries"] >= 20
            and item["zh_entries"] * 2 < item["en_entries"]
        ):
            problems.append(_problem(
                PROBLEM_PARTIAL_ZH,
                zh_entries=item["zh_entries"],
                en_entries=item["en_entries"],
                percent=item["zh_percent"] or 0,
            ))

    for item in items:
        item["note"] = build_note(item)

    summary = build_summary(items)
    return {
        "game_version": str(game_version or ""),
        "game_major": game_major,
        "options": {
            "allow_outdated_zh": options.allow_outdated_zh,
            "allow_traditional_only": options.allow_traditional_only,
            "allow_partial_zh": options.allow_partial_zh,
        },
        "summary": summary,
        "items": items,
    }


def build_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    active_items = [item for item in items if item["active"] and not item["disabled"]]
    disabled_items = [item for item in items if item["disabled"]]
    counts = {
        "total": len(active_items),
        "official": 0,
        "builtin_zh": 0,
        "localization_pack": 0,
        "covered_by_pack": 0,
        "missing_zh": 0,
        "with_problems": 0,
        "missing_zh_with_traditional": 0,
        "has_candidates": 0,
        "disabled": len(disabled_items),
    }
    problem_counts = {
        PROBLEM_MULTI_PACK: 0,
        PROBLEM_PACK_DISABLED: 0,
        PROBLEM_PACK_UNMATCHED: 0,
        PROBLEM_TRADITIONAL_ONLY: 0,
        PROBLEM_PARTIAL_ZH: 0,
        PROBLEM_PACK_VERSION_MISMATCH: 0,
    }
    for item in active_items:
        category = item["category"]
        if category in counts:
            counts[category] += 1
        if category == CATEGORY_MISSING_ZH and item["has_traditional"]:
            counts["missing_zh_with_traditional"] += 1
        if item["candidates"]:
            counts["has_candidates"] += 1
        if item["problems"]:
            counts["with_problems"] += 1
        for problem in item["problems"]:
            kind = problem["type"]
            problem_counts[kind] = problem_counts.get(kind, 0) + 1
    counts["problem_counts"] = problem_counts
    return counts


def missing_items(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item for item in result.get("items") or []
        if item.get("category") == CATEGORY_MISSING_ZH and item.get("active") and not item.get("disabled")
    ]
