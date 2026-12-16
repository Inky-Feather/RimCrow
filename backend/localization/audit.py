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
CATEGORY_NO_L10N = "no_l10n"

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
    other_files: int = 0
    has_language_files: bool = False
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


_VERSION_DIR_RE = re.compile(r"^v?(\d+)\.(\d+)$", re.IGNORECASE)


def _version_dir_key(name: Any) -> tuple[int, int] | None:
    match = _VERSION_DIR_RE.match(str(name or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _game_version_key(game_version: Any) -> tuple[int, int] | None:
    match = re.match(r"^(\d+)\.(\d+)$", game_major_version(game_version))
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _choose_best_version(
    versions: Iterable[tuple[int, int]],
    current: tuple[int, int] | None,
) -> tuple[int, int] | None:
    candidates = sorted(set(versions))
    if not candidates:
        return None
    if current is None:
        return candidates[-1]
    not_newer = [version for version in candidates if version <= current]
    if not_newer:
        return not_newer[-1]
    return candidates[0]


def _normalize_mod_relative_path(raw: Any) -> str | None:
    text = str(raw or "").strip().replace("\\", "/")
    if text in {"", ".", "./", "/"}:
        return ""
    while "//" in text:
        text = text.replace("//", "/")
    parts = [part for part in text.strip("/").split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _loadfolders_entries(loadfolders_path: Path) -> dict[tuple[int, int], list[dict[str, Any]]]:
    try:
        root = ET.parse(loadfolders_path).getroot()
    except Exception:
        return {}
    blocks: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for child in list(root):
        version_key = _version_dir_key(child.tag.split("}", 1)[-1])
        if version_key is None:
            continue
        entries: list[dict[str, Any]] = []
        for entry in child.findall("li"):
            rel_path = _normalize_mod_relative_path(entry.text)
            if rel_path is None:
                continue
            attrs = {
                str(name or "").strip().lower(): str(value or "").strip()
                for name, value in entry.attrib.items()
            }
            entries.append({"path": rel_path, "attrs": attrs})
        if entries:
            blocks[version_key] = entries
    return blocks


def _split_condition_ids(value: Any) -> list[str]:
    return [
        normalized
        for raw in str(value or "").split(",")
        if (normalized := normalize_package_id(raw))
    ]


def _loadfolder_entry_allowed(attrs: dict[str, str], active_ids: set[str] | None) -> bool:
    if active_ids is None:
        return True
    active_values = _split_condition_ids(attrs.get("ifmodactive"))
    if active_values and not any(value in active_ids for value in active_values):
        return False
    not_active_values = _split_condition_ids(attrs.get("ifmodnotactive"))
    if not_active_values and not any(value not in active_ids for value in not_active_values):
        return False
    all_values = _split_condition_ids(attrs.get("ifmodactiveall"))
    if all_values and not all(value in active_ids for value in all_values):
        return False
    return True


def _dedupe_folders(folders: Iterable[Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for folder in folders:
        try:
            key = str(folder.resolve()).lower()
        except OSError:
            key = str(folder).lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(folder)
    return result


def resolve_active_mod_folders(
    mod_path: Any,
    game_version: Any = "",
    active_ids: Iterable[Any] | None = None,
) -> list[Path]:
    """
    按 RimWorld 的加载规则解析模组实际生效的目录：
    - 有 LoadFolders.xml 时取当前游戏版本对应的版本块（含 IfModActive 等条件），只扫描列出的目录；
    - 没有时使用根目录 + 与当前游戏版本最接近的版本子目录（如 1.7）。
    """
    path = Path(str(mod_path or "").strip()) if str(mod_path or "").strip() else None
    if path is None or not path.is_dir():
        return []
    current = _game_version_key(game_version)
    active_set = (
        {normalize_package_id(token) for token in active_ids if normalize_package_id(token)}
        if active_ids is not None
        else None
    )
    loadfolders = path / "LoadFolders.xml"
    if not loadfolders.is_file():
        alt = path / "loadfolders.xml"
        if alt.is_file():
            loadfolders = alt
    if loadfolders.is_file():
        blocks = _loadfolders_entries(loadfolders)
        selected = _choose_best_version(blocks.keys(), current)
        if selected is not None:
            folders: list[Path] = []
            for entry in blocks[selected]:
                if not _loadfolder_entry_allowed(entry["attrs"], active_set):
                    continue
                folder = path / entry["path"] if entry["path"] else path
                if folder.is_dir():
                    folders.append(folder)
            return _dedupe_folders(folders)
    folders = [path]
    version_dirs: dict[tuple[int, int], Path] = {}
    try:
        for child in path.iterdir():
            if child.is_dir():
                key = _version_dir_key(child.name)
                if key is not None:
                    version_dirs[key] = child
    except OSError:
        pass
    selected = _choose_best_version(version_dirs.keys(), current)
    if selected is not None:
        folders.append(version_dirs[selected])
    return _dedupe_folders(folders)


def _scan_language_folder(lang_dir: Path, result: LanguageScan) -> None:
    try:
        entries = list(lang_dir.iterdir())
    except OSError:
        return
    for entry in entries:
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
                    result.has_language_files = True
            elif _is_traditional_folder(lower):
                count = 0
                for file_path in entry.rglob("*.xml"):
                    if not file_path.is_file() or file_path.stat().st_size == 0:
                        continue
                    count += 1
                if count > 0:
                    result.has_traditional = True
                    result.has_language_files = True
            elif _is_english_folder(lower):
                file_count = 0
                for file_path in entry.rglob("*.xml"):
                    if not file_path.is_file() or file_path.stat().st_size == 0:
                        continue
                    file_count += 1
                    result.en_entries += count_language_entries(file_path)
                if file_count > 0:
                    result.has_english = True
                    result.has_language_files = True
            else:
                # 其它语言目录（俄语、日语等）有非空 xml 也说明存在可翻译文本。
                count = 0
                for file_path in entry.rglob("*.xml"):
                    if not file_path.is_file() or file_path.stat().st_size == 0:
                        continue
                    count += 1
                if count > 0:
                    result.other_files += count
                    result.has_language_files = True
        elif lower.endswith(".tar"):
            result.has_language_files = True
            base_name = lower[:-4].strip()
            if _is_simplified_folder(base_name):
                result.has_zh = True
                result.zh_packaged = True
                result.zh_files += 1
            elif _is_traditional_folder(base_name):
                result.has_traditional = True
            elif not _is_english_folder(base_name):
                result.other_files += 1


@lru_cache(maxsize=512)
def _scan_languages_cached(folders_key: tuple[str, ...], mtime_key: tuple[tuple[str, int], ...]) -> LanguageScan:
    # mtime_key 仅用于让缓存随目录变化失效，本身不参与扫描逻辑。
    result = LanguageScan()
    for folder_text in folders_key:
        lang_dir = Path(folder_text) / "Languages"
        if lang_dir.is_dir():
            _scan_language_folder(lang_dir, result)
    return result


def scan_languages(
    mod_path: Any,
    game_version: Any = "",
    active_ids: Iterable[Any] | None = None,
) -> LanguageScan:
    text = str(mod_path or "").strip()
    if not text:
        return LanguageScan()
    path = Path(text)
    if not path.is_dir():
        return LanguageScan()
    try:
        folders = resolve_active_mod_folders(path, game_version, active_ids)
        folders_key = tuple(str(folder) for folder in folders)
        mtime_entries: list[tuple[str, int]] = []
        for folder in folders:
            lang_dir = folder / "Languages"
            if not lang_dir.is_dir():
                continue
            for entry in sorted(lang_dir.iterdir(), key=lambda item: item.name.lower()):
                try:
                    mtime_entries.append((f"{folder}|{entry.name.lower()}", int(entry.stat().st_mtime)))
                except OSError:
                    continue
        return _scan_languages_cached(folders_key, tuple(mtime_entries))
    except Exception:
        return LanguageScan()


def _language_scan_from_metadata(mod: dict[str, Any]) -> LanguageScan:
    """磁盘路径不可用时，退回到 RimCrow 扫描出的 supported_languages 元数据。"""
    languages = {str(item or "").strip().lower() for item in (mod.get("supported_languages") or [])}
    has_zh = bool({"zh-cn", "zh_cn", "zhcn", "chinese", "chs"} & languages)
    has_traditional = bool({"zh-tw", "zh_tw", "zhtw", "cht"} & languages)
    has_english = "en" in languages or "english" in languages
    return LanguageScan(
        has_zh=has_zh,
        has_traditional=has_traditional,
        has_english=has_english,
        has_language_files=bool(languages),
    )


def _mod_language_scan(
    mod: dict[str, Any],
    game_version: Any = "",
    active_ids: Iterable[Any] | None = None,
) -> LanguageScan:
    path = str(mod.get("path") or "").strip()
    if path and os.path.isdir(path):
        return scan_languages(path, game_version, active_ids)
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
    if category == CATEGORY_NO_L10N:
        return "未发现语言文件 · 无需汉化"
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
        mod_path = str(mod.get("path") or "").strip()
        if mod_path and not os.path.isdir(mod_path):
            # 目录已不存在的残留记录（已卸载/移动）不纳入体检。
            continue
        raw_mod_by_id[package_id] = mod
        lang = _mod_language_scan(mod, game_version, active_tokens)
        official = is_official_package(package_id, mod.get("store"))
        is_pack = False if official else _is_language_pack_mod(mod, lang)
        active = (package_id in active_set) and not is_disabled
        if official:
            category = CATEGORY_OFFICIAL
        elif lang.has_zh and is_pack:
            category = CATEGORY_LOCALIZATION_PACK
        elif lang.has_zh:
            category = CATEGORY_BUILTIN_ZH
        elif not lang.has_language_files:
            category = CATEGORY_NO_L10N  # 纯代码/贴图/补丁模组，没有可翻译的语言文件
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
            "path": mod_path,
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
            "has_language_files": bool(lang.has_language_files),
            "needs_localization": bool(lang.has_language_files),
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
            # 没有语言文件的模组（如 Harmony / FSharp.Core 等库）不接收汉化包归属。
            if target["category"] == CATEGORY_NO_L10N:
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
            if target["category"] == CATEGORY_NO_L10N:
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
        "no_l10n": 0,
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
