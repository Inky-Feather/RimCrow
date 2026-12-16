from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
import re
from typing import Any, Callable, Iterable

from .audit import CATEGORY_MISSING_ZH


LOC_KEYWORDS = (
    "汉化", "漢化", "中文", "简体", "简中", "繁中", "繁體", "中文化", "chinese",
    "localization", "localisation", "本地化", "翻译", "翻譯", "语言包", "語言包",
    "language pack", "zh-cn", "zh_cn",
)
# 名称里的虚词：不影响「是否需要查询」，也不作为候选匹配的必需词。
REQUIRED_IGNORE = {
    "the", "and", "for", "with", "now", "from", "this", "that", "your", "you",
    "continued",
}
# 过于通用的词：不能单独作为命中依据（例如 FSharp.Core 的 core 不能匹配到别的模组）。
GENERIC_TOKENS = {
    "mod", "mods", "core", "lib", "library", "framework", "api", "common",
    "base", "util", "utils", "tool", "tools", "patch", "patches", "addon",
    "module", "plugin", "pack", "data", "asset", "assets", "texture",
    "textures", "sound", "sounds", "audio", "version", "edition", "beta",
    "alpha", "test", "demo", "fix", "fixes", "tweak", "tweaks", "new",
    "update", "updated", "add",
}
LEADING_BRACKETS_RE = re.compile(r"^\s*(?:\[[^\]]*\]|【[^】]*】|\([^)]*\)|（[^）]*）)\s*")
TOKEN_RE = re.compile(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}")
WORD_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")
PRIMARY_SPLIT_RE = re.compile(r"\s*[:：]\s*|\s+[-–—]\s+")
CONFIDENCE_RANK = {"high": 0, "medium": 1, "low": 2}


def clean_name(name: Any) -> str:
    """去掉开头的 [KV]、【xxx】、(xxx) 之类前缀标签。"""
    text = str(name or "").strip()
    if not text:
        return ""
    while True:
        match = LEADING_BRACKETS_RE.match(text)
        if not match or not match.group(0):
            break
        text = text[match.end():].strip()
    return text or str(name or "").strip()


def build_queries(name: Any) -> list[str]:
    cleaned = clean_name(name) or str(name or "").strip()
    if not cleaned:
        return []
    return [f"{cleaned} 汉化", f"{cleaned} Chinese", f"{cleaned} 中文"]


def normalize_text(value: Any) -> str:
    return "".join(ch.lower() for ch in str(value or "") if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _word_tokens(value: Any) -> list[str]:
    return WORD_RE.findall(str(value or "").lower())


def tokens(name: Any) -> list[str]:
    result: list[str] = []
    for match in TOKEN_RE.finditer(str(name or "").lower()):
        token = match.group(0)
        if token not in result:
            result.append(token)
    return result


def required_tokens(name: Any) -> list[str]:
    """候选标题中必须出现的有效词（去掉虚词）。"""
    return [token for token in tokens(clean_name(name)) if token not in REQUIRED_IGNORE]


def distinctive_tokens(name: Any) -> list[str]:
    """去掉通用词后的特征词；没有特征词说明名字太泛，不适合自动查工坊。"""
    return [token for token in required_tokens(name) if token not in GENERIC_TOKENS]


def is_queryable_name(name: Any) -> bool:
    return bool(distinctive_tokens(name))


def primary_name(name: Any) -> str:
    """取冒号/短横线前的主标题（如 "RimFridge: Now with Shelves!" → "RimFridge"）。"""
    cleaned = clean_name(name)
    parts = PRIMARY_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(parts) < 2:
        return ""
    primary = parts[0].strip()
    primary_norm = normalize_text(primary)
    if len(primary_norm) < 5 or primary_norm == normalize_text(cleaned):
        return ""
    if not is_queryable_name(primary):
        return ""
    return primary


def _is_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _token_in_text(token: Any, text_raw: Any, text_norm: str) -> bool:
    token_text = str(token or "").strip().lower()
    token_norm = normalize_text(token_text)
    if not token_norm or not text_norm:
        return False
    if _is_cjk(token_text):
        return token_norm in text_norm
    if token_norm not in text_norm:
        return False
    # 英文/数字词按词边界匹配，避免 core 命中 score、mod 命中 modification。
    return re.search(rf"(?<![a-z0-9]){re.escape(token_norm)}(?![a-z0-9])", str(text_raw or "").lower()) is not None


def _phrase_in_text(phrase_raw: Any, phrase_norm: str, text_raw: Any, text_norm: str) -> bool:
    if not phrase_norm or not text_norm:
        return False
    phrase_words = _word_tokens(phrase_raw)
    text_words = _word_tokens(text_raw)
    if phrase_words and len(phrase_words) <= len(text_words):
        for index in range(len(text_words) - len(phrase_words) + 1):
            if text_words[index:index + len(phrase_words)] == phrase_words:
                return True
    if len(phrase_words) == 1:
        return _token_in_text(phrase_words[0], text_raw, text_norm)
    # 标题把名称连写（如 BigMod）时，连写整体仍须满足词边界。
    if len(phrase_norm) >= 5 and phrase_norm in text_norm:
        return _token_in_text(phrase_norm, text_raw, text_norm)
    return False


def looks_like_localization(item: dict[str, Any]) -> bool:
    text = f"{item.get('title') or item.get('name') or ''} {item.get('short_description') or item.get('description') or ''}".lower()
    return any(keyword in text for keyword in LOC_KEYWORDS)


def item_subscriptions(item: dict[str, Any]) -> int:
    stats = item.get("stats")
    if isinstance(stats, dict) and stats.get("subscriptions") is not None:
        try:
            return int(stats.get("subscriptions") or 0)
        except (TypeError, ValueError):
            return 0
    try:
        return int(item.get("subscriptions") or 0)
    except (TypeError, ValueError):
        return 0


def normalize_candidate(item: dict[str, Any]) -> dict[str, Any]:
    workshop_id = str(item.get("workshop_id") or item.get("id") or item.get("publishedfileid") or "").strip()
    title = str(item.get("title") or item.get("name") or "").strip()
    author = str(item.get("author") or item.get("author_name") or "").strip()
    return {
        "workshop_id": workshop_id,
        "title": title,
        "author": author,
        "short_description": str(item.get("short_description") or item.get("description") or "").strip(),
        "subscriptions": item_subscriptions(item),
        "url": f"https://steamcommunity.com/sharedfiles/filedetails/?id={workshop_id}" if workshop_id else "",
    }


def _match_level(mod_name: Any, item: dict[str, Any]) -> tuple[str, str]:
    """
    返回 (level, confidence)：
    - full：完整名称出现在标题（高）
    - primary：冒号/短横线前的主名称出现在标题（中）
    - tokens：所有有效词都出现在标题（中）
    - desc：完整名称出现在简介（中）
    - none：不匹配
    """
    clean_raw = clean_name(mod_name)
    clean_norm = normalize_text(clean_raw)
    if not clean_norm:
        return "none", "low"
    title_raw = str(item.get("title") or item.get("name") or "")
    title_norm = normalize_text(title_raw)
    desc_norm = normalize_text(item.get("short_description") or item.get("description"))
    if _phrase_in_text(clean_raw, clean_norm, title_raw, title_norm):
        return "full", "high"
    primary = primary_name(clean_raw)
    if primary and _phrase_in_text(primary, normalize_text(primary), title_raw, title_norm):
        return "primary", "medium"
    required = required_tokens(clean_raw)
    if required and all(_token_in_text(token, title_raw, title_norm) for token in required):
        return "tokens", "medium"
    if len(clean_norm) >= 6 and _phrase_in_text(clean_raw, clean_norm, item.get("short_description") or item.get("description"), desc_norm):
        return "desc", "medium"
    return "none", "low"


def score_candidate(mod_name: Any, mod_workshop_id: Any, item: dict[str, Any]) -> float:
    """返回候选分数；<= 0 表示不像该模组的汉化，直接淘汰。"""
    if not isinstance(item, dict):
        return -1
    candidate_id = str(item.get("workshop_id") or item.get("id") or item.get("publishedfileid") or "").strip()
    if not candidate_id:
        return -1
    if mod_workshop_id and candidate_id == str(mod_workshop_id).strip():
        return -1
    if not looks_like_localization(item):
        return -1
    clean_raw = clean_name(mod_name)
    clean_norm = normalize_text(clean_raw)
    title_norm = normalize_text(item.get("title") or item.get("name"))
    if not clean_norm or not title_norm:
        return -1
    if not distinctive_tokens(clean_raw):
        return -1
    level, _confidence = _match_level(mod_name, item)
    if level == "none":
        return -1
    score = {"full": 6.0, "primary": 4.0, "tokens": 3.0, "desc": 2.5}[level]
    title_raw = str(item.get("title") or item.get("name") or "")
    title_lower = title_raw.lower()
    if title_norm.startswith(clean_norm):
        score += 1
    subscriptions = item_subscriptions(item)
    if subscriptions > 0:
        score += min(3.0, math.log10(subscriptions + 1))
    if any(keyword in title_lower for keyword in ("汉化", "漢化", "中文", "chinese")):
        score += 1
    return score


def candidate_confidence(mod_name: Any, item: dict[str, Any]) -> str:
    """完整名称命中标题 = high；主名称/全部有效词/简介命中 = medium；否则 low。"""
    if not isinstance(item, dict):
        return "low"
    _level, confidence = _match_level(mod_name, item)
    return confidence


def rank_candidates(
    mod_name: Any,
    mod_workshop_id: Any,
    items: Iterable[dict[str, Any]],
    max_count: int = 3,
    exclude_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    exclude_ids = exclude_ids or set()
    seen: set[str] = set()
    scored: list[dict[str, Any]] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        candidate = normalize_candidate(raw)
        candidate_id = candidate["workshop_id"]
        if not candidate_id or candidate_id in seen or candidate_id in exclude_ids:
            continue
        score = score_candidate(mod_name, mod_workshop_id, candidate)
        if score <= 0:
            continue
        seen.add(candidate_id)
        candidate["score"] = score
        candidate["confidence"] = candidate_confidence(mod_name, candidate)
        scored.append(candidate)
    # 先按置信度（高 → 中 → 低），再按分数、订阅数与工坊 ID。
    scored.sort(key=lambda item: (
        CONFIDENCE_RANK.get(item["confidence"], 2),
        -item["score"],
        -item["subscriptions"],
        item["workshop_id"],
    ))
    for item in scored:
        item["score"] = round(item["score"], 4)
    return scored[: max(0, max_count)]


def query_candidates_for_items(
    items: list[dict[str, Any]],
    search_fn: Callable[[str, int], list[dict[str, Any]]],
    *,
    max_per_mod: int = 3,
    concurrency: int = 4,
    exclude_ids: set[str] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, dict[str, Any]]:
    """
    为缺失汉化的生效模组查询工坊候选。

    search_fn(query, limit) 返回工坊条目列表（RimCrow 的工坊搜索或缓存搜索）；
    每个模组按「名称 汉化 → 名称 Chinese → 名称 中文」依次查询，命中候选即停止。
    没有语言文件（无需汉化）或名称过于通用的模组会直接跳过。
    """
    installed_ids = set(exclude_ids or ()) | {
        str(item.get("workshop_id") or "").strip()
        for item in items
        if str(item.get("workshop_id") or "").strip()
    }
    targets = [
        item for item in items
        if item.get("category") == CATEGORY_MISSING_ZH
        and item.get("active")
        and not item.get("disabled")
        and item.get("needs_localization", True)
        and is_queryable_name(item.get("name"))
    ]

    def query_one(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        package_id = item["package_id"]
        result: dict[str, Any] = {"candidates": [], "error": "", "queried": False}
        try:
            for query in build_queries(item.get("name")):
                if cancelled and cancelled():
                    break
                raw_items = search_fn(query, max(20, max_per_mod * 4)) or []
                ranked = rank_candidates(
                    item.get("name"),
                    item.get("workshop_id"),
                    raw_items,
                    max_count=max_per_mod,
                    exclude_ids=installed_ids,
                )
                if ranked:
                    result["candidates"] = ranked
                    result["queried"] = True
                    break
                result["queried"] = True
        except Exception as exc:  # 单个模组查询失败不阻断其它模组
            result["error"] = str(exc)
        return package_id, result

    if not targets:
        return {}
    workers = max(1, min(int(concurrency or 1), len(targets)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        return dict(executor.map(query_one, targets))
