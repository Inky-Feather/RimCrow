from __future__ import annotations

from datetime import datetime
from typing import Any

from .audit import (
    CATEGORY_BUILTIN_ZH,
    CATEGORY_COVERED_BY_PACK,
    CATEGORY_LOCALIZATION_PACK,
    CATEGORY_MISSING_ZH,
    CATEGORY_NO_L10N,
    CATEGORY_OFFICIAL,
    format_problem_zh,
)

CATEGORY_LABELS = {
    CATEGORY_OFFICIAL: "官方",
    CATEGORY_BUILTIN_ZH: "自带中文",
    CATEGORY_COVERED_BY_PACK: "已装汉化包",
    CATEGORY_LOCALIZATION_PACK: "汉化包",
    CATEGORY_MISSING_ZH: "缺失汉化",
    CATEGORY_NO_L10N: "无需汉化",
}

CONFIDENCE_LABELS = {"high": "高", "medium": "中", "low": "低"}


def _escape_cell(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def build_json_payload(result: dict[str, Any]) -> dict[str, Any]:
    items = []
    for item in result.get("items") or []:
        if item.get("disabled") or not item.get("active"):
            continue
        items.append({
            "packageId": item.get("package_id", ""),
            "name": item.get("name", ""),
            "category": item.get("category", ""),
            "active": bool(item.get("active")),
            "official": bool(item.get("official")),
            "hasSimplified": bool(item.get("has_zh")),
            "hasTraditional": bool(item.get("has_traditional")),
            "note": item.get("note", ""),
            "effectivePack": item.get("effective_pack"),
            "packs": item.get("packs") or [],
            "problems": [
                {"type": problem.get("type", ""), "message": format_problem_zh(problem), "params": problem.get("params") or {}}
                for problem in (item.get("problems") or [])
            ],
            "candidates": item.get("candidates") or [],
            "outdatedAllowed": bool(item.get("outdated_allowed")),
            "workshopId": item.get("workshop_id", ""),
        })
    recommended = []
    for item in items:
        candidates = item.get("candidates") or []
        if item.get("category") != CATEGORY_MISSING_ZH or not candidates:
            continue
        top = candidates[0]
        confidence = top.get("confidence")
        if confidence not in ("high", "medium"):
            confidence = "low"
        recommended.append({
            "targetPackageId": item["packageId"],
            "targetName": item["name"],
            "recommended": {
                "workshopId": top.get("workshop_id", ""),
                "title": top.get("title", ""),
                "url": top.get("url", ""),
                "confidence": confidence,
                "confidenceLabel": CONFIDENCE_LABELS[confidence],
                "subscriptions": top.get("subscriptions", 0),
            },
            "alternatives": candidates[1:],
        })
    return {
        "tool": "RimCrow Localization Audit",
        "exportedAt": _now_text(),
        "gameVersion": result.get("game_version", ""),
        "gameMajor": result.get("game_major", ""),
        "options": result.get("options") or {},
        "summary": result.get("summary") or {},
        "recommendations": recommended,
        "items": items,
    }


def build_markdown(result: dict[str, Any]) -> str:
    payload = build_json_payload(result)
    summary = payload["summary"]
    lines: list[str] = []
    lines.append("# 模组汉化体检报告")
    lines.append("")
    lines.append(f"- 导出时间：{payload['exportedAt']}")
    game_version = payload["gameVersion"] or "未检测到"
    lines.append(f"- 游戏版本：{game_version}（主版本 {payload['gameMajor'] or '未知'}）")
    options = payload["options"]
    enabled_options = []
    if options.get("allow_outdated_zh"):
        enabled_options.append("允许过时汉化")
    if options.get("allow_traditional_only"):
        enabled_options.append("允许仅繁中")
    if options.get("allow_partial_zh"):
        enabled_options.append("允许疑似部分汉化")
    lines.append(f"- 宽松判定：{'、'.join(enabled_options) if enabled_options else '全部关闭'}")
    lines.append("")
    lines.append("## 汇总")
    lines.append("")
    lines.append("| 项目 | 数量 |")
    lines.append("| --- | ---: |")
    lines.append(f"| 生效模组总数 | {summary.get('total', 0)} |")
    lines.append(f"| 官方内容 | {summary.get('official', 0)} |")
    lines.append(f"| 自带简体中文 | {summary.get('builtin_zh', 0)} |")
    lines.append(f"| 已装汉化包覆盖 | {summary.get('covered_by_pack', 0)} |")
    lines.append(f"| 汉化包（自身） | {summary.get('localization_pack', 0)} |")
    lines.append(f"| 缺失简体中文 | {summary.get('missing_zh', 0)} |")
    lines.append(f"| 无需汉化（无语言文件） | {summary.get('no_l10n', 0)} |")
    lines.append(f"| 有待处理问题 | {summary.get('with_problems', 0)} |")
    lines.append("")

    items = payload["items"]
    missing = [item for item in items if item["category"] == CATEGORY_MISSING_ZH]
    recommended = [entry for entry in payload["recommendations"] if entry["recommended"]["confidence"] != "low"]
    low_confidence = [entry for entry in payload["recommendations"] if entry["recommended"]["confidence"] == "low"]

    lines.append("## 推荐订阅（置信度 高 / 中）")
    lines.append("")
    if recommended:
        lines.append("| 目标模组 | 推荐汉化包 | 工坊 ID | 置信度 | 订阅数 | 备选 |")
        lines.append("| --- | --- | --- | --- | ---: | --- |")
        for entry in recommended:
            top = entry["recommended"]
            alternatives = "；".join(
                f"[{_escape_cell(alt.get('title'))}]({alt.get('url')})（{CONFIDENCE_LABELS.get(str(alt.get('confidence')), '低')}）"
                for alt in entry.get("alternatives") or []
            )
            lines.append(
                f"| {_escape_cell(entry['targetName'])} | [{_escape_cell(top['title'])}]({top['url']}) | `{top['workshopId']}` | "
                f"{top['confidenceLabel']} | {top['subscriptions']} | {alternatives or '-'} |"
            )
    else:
        lines.append("暂无置信度 高 / 中的推荐候选。")
    lines.append("")

    if low_confidence:
        lines.append("## 低置信度候选（需人工确认）")
        lines.append("")
        lines.append("| 目标模组 | 候选汉化包 | 工坊 ID | 订阅数 |")
        lines.append("| --- | --- | --- | ---: |")
        for entry in low_confidence:
            top = entry["recommended"]
            lines.append(f"| {_escape_cell(entry['targetName'])} | [{_escape_cell(top['title'])}]({top['url']}) | `{top['workshopId']}` | {top['subscriptions']} |")
        lines.append("")

    lines.append("## 缺失汉化清单")
    lines.append("")
    if missing:
        lines.append("| 模组 | 包 ID | 说明 | 工坊候选 |")
        lines.append("| --- | --- | --- | --- |")
        for item in missing:
            candidates = item.get("candidates") or []
            candidate_text = "；".join(
                f"{_escape_cell(candidate.get('title'))}（{CONFIDENCE_LABELS.get(str(candidate.get('confidence')), '低')}）"
                for candidate in candidates
            ) or "未查询或无候选"
            lines.append(f"| {_escape_cell(item['name'])} | `{item['packageId']}` | {_escape_cell(item['note'])} | {candidate_text} |")
    else:
        lines.append("没有缺失简体中文的生效模组。")
    lines.append("")

    problem_items = [item for item in items if item.get("problems")]
    lines.append("## 问题提示")
    lines.append("")
    if problem_items:
        lines.append("| 模组 | 类型 | 提示 |")
        lines.append("| --- | --- | --- |")
        for item in problem_items:
            for problem in item["problems"]:
                lines.append(f"| {_escape_cell(item['name'])} | {_escape_cell(CATEGORY_LABELS.get(item['category'], item['category']))} | {_escape_cell(problem['message'])} |")
    else:
        lines.append("没有待处理问题。")
    lines.append("")

    lines.append("## 说明")
    lines.append("")
    lines.append("- 候选汉化包是工坊搜索后的相关度排序结果，不保证就是你要的那个；订阅前请打开工坊页面确认。")
    lines.append("- 「自带中文」只代表存在简体中文语言文件，不代表翻译 100% 完整。")
    lines.append("- 「无需汉化」指模组没有语言文件（纯代码/贴图/补丁），不参与缺失汉化统计与工坊候选查询。")
    lines.append("- 汉化包与原模组的关联优先看依赖声明，其次按名称 / 包 ID 包含关系兜底。")
    lines.append("")
    return "\n".join(lines)


def default_export_filename(export_format: str, now: datetime | None = None) -> str:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M")
    if str(export_format).lower() == "json":
        return f"汉化体检报告-{stamp}.json"
    return f"汉化体检报告-{stamp}.md"
