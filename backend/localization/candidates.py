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
STOP_WORDS = {
    "the", "and", "for", "with", "now", "from", "this", "that", "your", "you",
    "new", "add", "more", "mod", "mods", "update", "updated",
}
LEADING_BRACKETS_RE = re.compile(r"^\s*(?:\[[^\]]*\]|【[^】]*】|\([^)]*\)|（[^）]*）)\s*")
TOKEN_RE = re.compile(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}")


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


def tokens(name: Any) -> list[str]:
    result: list[str] = []
    for match in TOKEN_RE.finditer(str(name or "").lower()):
        token = match.group(0)
        if token in STOP_WORDS or token in result:
            continue
        result.append(token)
    return result


def looks_like_localization(item: dict[str, Any]) -> bool:
    text = f"{item.get('title') or item.get('name') or ''} {item.get('short_description') or ''}".lower()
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


def score_candidate(mod_name: Any, mod_workshop_id: Any, item: dict[str, Any]) -> float:
    """返回候选分数；<= 0 表示不像该模组的汉化，直接淘汰。"""
    if not isinstance(item, dict):
        return -1
    candidate_id = str(item.get("workshop_id") or item.get("id") or "").strip()
    if not candidate_id:
        return -1
    if mod_workshop_id and candidate_id == str(mod_workshop_id).strip():
        return -1
    if not looks_like_localization(item):
        return -1
    title = normalize_text(item.get("title") or item.get("name"))
    desc = normalize_text(item.get("short_description") or item.get("description"))
    clean_raw = clean_name(mod_name)
    clean = normalize_text(clean_raw)
    if not clean or not title:
        return -1

    if clean in title or (len(clean) >= 6 and clean in desc):
        score = 6.0
    else:
        # 搜索词已由工坊搜索做过文本匹配；这里只要求至少一个有效词命中标题。
        words = tokens(clean_raw)
        if not words:
            return -1
        in_title = sum(1 for token in words if normalize_text(token) in title)
        in_desc = sum(1 for token in words if normalize_text(token) in desc)
        if not (in_title + in_desc >= 1 if len(words) == 1 else in_title >= 1):
            return -1
        score = 2.0 + in_title + 0.5 * in_desc

    if title.startswith(clean):
        score += 1
    subscriptions = item_subscriptions(item)
    if subscriptions > 0:
        score += min(3.0, math.log10(subscriptions + 1))
    lower_title = str(item.get("title") or item.get("name") or "").lower()
    if any(keyword in lower_title for keyword in ("汉化", "漢化", "中文", "chinese")):
        score += 1
    return score


def candidate_confidence(mod_name: Any, item: dict[str, Any]) -> str:
    """标题含完整模组名 = high；至少一半有效词命中标题 = medium；否则 low。"""
    if not isinstance(item, dict):
        return "low"
    clean_raw = clean_name(mod_name)
    title = normalize_text(item.get("title") or item.get("name"))
    clean = normalize_text(clean_raw)
    if clean and clean in title:
        return "high"
    words = tokens(clean_raw)
    in_title = sum(1 for token in words if normalize_text(token) in title)
    if words and in_title >= max(1, math.ceil(len(words) / 2.0)):
        return "medium"
    return "low"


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
        seen.add(candidate_id)
        score = score_candidate(mod_name, mod_workshop_id, raw)
        if score <= 0:
            continue
        candidate["score"] = round(score, 4)
        candidate["confidence"] = candidate_confidence(mod_name, raw)
        scored.append(candidate)
    scored.sort(key=lambda item: (-item["score"], -item["subscriptions"], item["workshop_id"]))
    return scored[: max(0, max_count)]


def query_candidates_for_items(
    items: list[dict[str, Any]],
    search_fn: Callable[[str, int], list[dict[str, Any]]],
    *,
    max_per_mod: int = 3,
    concurrency: int = 4,
) -> dict[str, dict[str, Any]]:
    """
    为缺失汉化的生效模组查询工坊候选。

    search_fn(query, limit) 返回工坊条目列表（RimCrow 的工坊搜索或缓存搜索）；
    每个模组按「名称 汉化 → 名称 Chinese → 名称 中文」依次查询，命中候选即停止。
    """
    installed_ids = {
        str(item.get("workshop_id") or "").strip()
        for item in items
        if str(item.get("workshop_id") or "").strip()
    }
    targets = [
        item for item in items
        if item.get("category") == CATEGORY_MISSING_ZH and item.get("active") and not item.get("disabled")
    ]

    def query_one(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        package_id = item["package_id"]
        result: dict[str, Any] = {"candidates": [], "error": "", "queried": False}
        try:
            for query in build_queries(item.get("name")):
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
