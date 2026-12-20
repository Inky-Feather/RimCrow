import re
from typing import Any, Iterable


def parse_version_tuple(value: Any) -> tuple[int, int] | None:
    """解析主/次版本号；'1.7.5041 rev1065' -> (1, 7)，'v1.10' -> (1, 10)，无效返回 None。"""
    if value is None:
        return None
    match = re.search(r"(\d+)(?:\.(\d+))?", str(value).strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2) or 0))


def select_effective_version(
    current_version: Any,
    requirements: Any,
    *,
    unknown_current_compatible: bool = True,
) -> str | None:
    """返回生效版本口径：'all' | 规范化的 'major.minor' | None（不兼容）。"""
    if requirements is None:
        return None
    raw_items = requirements if isinstance(requirements, (list, tuple, set)) else [requirements]
    tokens = [str(item).strip() for item in raw_items if str(item or "").strip()]
    if not tokens or any(token.lower() == "all" for token in tokens):
        return "all"

    current_tuple = parse_version_tuple(current_version)
    if current_tuple is None:
        return "all" if unknown_current_compatible else None

    candidates = [
        (tuple_value, f"{tuple_value[0]}.{tuple_value[1]}")
        for token in tokens
        for tuple_value in [parse_version_tuple(token)]
        if tuple_value is not None
    ]
    if not candidates:
        return None
    if any(tuple_value == current_tuple for tuple_value, _ in candidates):
        return f"{current_tuple[0]}.{current_tuple[1]}"
    lower = [(tuple_value, key) for tuple_value, key in candidates if tuple_value <= current_tuple]
    if not lower:
        return None
    return max(lower, key=lambda item: item[0])[1]


def is_version_requirement_compatible(
    current_version: Any,
    requirements: Any,
    *,
    unknown_current_compatible: bool = True,
) -> bool:
    return select_effective_version(
        current_version,
        requirements,
        unknown_current_compatible=unknown_current_compatible,
    ) is not None


def filter_native_rules_by_version(current_version: Any, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """原生规则字段级过滤：unconditional 恒留，versioned 只留精确或最近较低生效版本。"""
    if not rules:
        return []
    # 旧口径：当前版本缺失/空串时放行全部；非空但不可解析时只保留 all/空声明条目。
    if current_version is None or not str(current_version).strip():
        return list(rules)
    current_tuple = parse_version_tuple(current_version)

    unconditional: list[dict[str, Any]] = []
    versioned: list[tuple[dict[str, Any], list[tuple[int, int]]]] = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        raw_requirement = rule.get("version_requirement")
        if raw_requirement is None:
            # 旧 _is_version_compatible(None) -> False，缺失声明不生效。
            continue
        raw_items = raw_requirement if isinstance(raw_requirement, (list, tuple, set)) else [raw_requirement]
        tokens = [str(item).strip() for item in raw_items if str(item or "").strip()]
        if not tokens or any(token.lower() == "all" for token in tokens):
            unconditional.append(rule)
            continue
        parsed = [tuple_value for token in tokens for tuple_value in [parse_version_tuple(token)] if tuple_value is not None]
        if parsed:
            versioned.append((rule, parsed))

    if current_tuple is None:
        return [rule for rule in rules if any(rule is item for item in unconditional)]

    versioned_keys = {tuple_value for _, keys in versioned for tuple_value in keys}
    if current_tuple in versioned_keys:
        target = current_tuple
    else:
        lower = [tuple_value for tuple_value in versioned_keys if tuple_value <= current_tuple]
        target = max(lower) if lower else None
    selected_versioned = [rule for rule, keys in versioned if target is not None and target in keys]
    return [rule for rule in rules if any(rule is item for item in unconditional) or any(rule is item for item in selected_versioned)]


def extract_major_game_version(version: str) -> str:
    """
    提取主版本号。

    示例：
    - 1.5.4069 rev95 -> 1.5
    - 1.6 -> 1.6
    - 1 -> 1
    """
    text = str(version or "").strip()
    if not text: return ""
    match = re.search(r"(\d+)(?:\.(\d+))?", text)
    if not match: return ""
    major = match.group(1)
    minor = match.group(2)
    return f"{major}.{minor}" if minor is not None else major


def matches_major_game_version(current_version: str, candidate_version: str) -> bool:
    current_major = extract_major_game_version(current_version)
    candidate_major = extract_major_game_version(candidate_version)
    if not current_major or not candidate_major: return False
    return current_major == candidate_major


def _version_tuple(version: str) -> tuple[int, int]:
    major = extract_major_game_version(version)
    if not major: return (-1, -1)
    parts = major.split(".")
    head = int(parts[0]) if parts and parts[0].isdigit() else -1
    tail = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    return (head, tail)


def version_preference_key(current_version: str, candidate_versions: Iterable[str] | None) -> tuple[int, int, int, int]:
    """
    版本优先级排序键。

    排序优先级（四档）：3 精确当前 > 2 继承较低版本 > 1 仅支持更高版本 > 0 其它；
    同档再比较可支持的最高版本，再比较支持范围数量。
    """
    values = [extract_major_game_version(str(v or "").strip()) for v in (candidate_versions or [])]
    values = [value for value in values if value]
    if not values: return (1, -1, -1, 0)

    unique_values = sorted({_version_tuple(value) for value in values})
    current_tuple = _version_tuple(current_version)
    current_valid = current_tuple != (-1, -1)
    supports_current = current_valid and current_tuple in unique_values
    max_tuple = unique_values[-1] if unique_values else (-1, -1)
    has_lower = current_valid and any(value < current_tuple for value in unique_values)
    supports_higher = current_valid and max_tuple > current_tuple
    tier = 3 if supports_current else 2 if has_lower else 1 if supports_higher else 0
    return (tier, max_tuple[0], max_tuple[1], len(unique_values))


def score_version_support(current_version: str, candidate_versions: Iterable[str] | None) -> int:
    """
    旧精确打分（仅保留兼容导出）：空 -> 1、精确 -> 2、否则 -> 0。
    兼容性/继承判定请使用 is_version_requirement_compatible / select_effective_version。
    """
    values = [str(v or "").strip() for v in (candidate_versions or []) if str(v or "").strip()]
    if not values: return 1
    return 2 if any(matches_major_game_version(current_version, value) for value in values) else 0
