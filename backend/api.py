import asyncio
import base64
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import gc
import json
import os
import re
import shutil
import sys
import threading
import time
import functools
import uuid
import webbrowser
import webview
import tempfile
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from dataclasses import dataclass, asdict, fields, is_dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Dict, List, cast
from peewee import Model, JOIN
from playhouse.shortcuts import model_to_dict

if TYPE_CHECKING:
    from backend.ai.ai_service import AIManager

# --- 模块测试准备 ---
if __name__ == "__main__":
    import sys
    from pathlib import Path
    # Path(__file__).resolve() 获取当前文件的绝对路径
    # .parents[2] 表示向上跳 3 级 (文件->scanner->backend->项目根目录)
    project_root = Path(__file__).resolve().parents[1]
    # 调试打印，确保路径正确
    print(f"Project Root: {project_root}")
    # sys.path 需要字符串类型，所以要用 str() 转换一下
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

# 1. 引入配置管理
from backend.managers.mgr_steamcmd_core import SteamCMDController
from backend.settings import DATA_DIR, HOME_DIR, TOOL_MODS_DIR, settings, RULES_DIR
from backend.utils.event_bus import EventBus
from backend._version import __version__, __build__, get_all_changelogs
from backend.utils.redaction import redact_sensitive_data
from backend.utils.tools import normalize_companion_package_ids, normalize_package_id, normalize_path_for_compare, normalize_path_for_storage, normalize_workshop_id
from backend.utils.tools import open_system_uri as open_uri_with_system_handler
from backend.utils.tools import current_ms, generate_path_hash
from backend.utils.constants import RIMWORLD_DLC_OPTIONS, RIMWORLD_STEAM_APP_ID_STR, get_steam_elanguage_options
from backend.i18n.language_registry import get_language_options, normalize_language_code
from backend.i18n.messages import DEFAULT_LOCALE, create_user_locale, delete_user_locale_message, list_user_locale_options, load_user_locale, localized_key, localized_params, save_user_locale_message, save_user_locale_messages, tr
from backend.utils.error_contract import ErrorEnvelope, build_error_payload, build_stack_detail, classify_exception, coerce_error_envelope
from backend.utils.logger import logger, app_log_reader
from backend.utils.shortcuts import get_desktop_directory
from backend.managers.mgr_network import network_mgr
from backend.platform.runtime import is_windows, open_uri
from backend.paths.game_locations import normalize_steam_root, resolve_steam_executable_path


TECHNICAL_ERROR_PATTERNS = (
    re.compile(r"\b[A-Za-z]+Error\b"),
    re.compile(r"\b(Traceback|WinError|Errno|ENOENT|EACCES|ECONNREFUSED|ETIMEDOUT)\b", re.IGNORECASE),
    re.compile(r"\b(HTTPConnectionPool|HTTPSConnectionPool|ConnectionError|ReadTimeout|Timeout|timeout)\b", re.IGNORECASE),
    re.compile(r"\b(Bridge request failed|Request failed|Failed to fetch|status code|response status)\b", re.IGNORECASE),
)


def _looks_like_technical_error(message: Any) -> bool:
    """判断文本是否更像底层异常，避免把技术细节直接展示给用户。"""
    text = str(message or "").strip()
    if not text:
        return False
    if any(pattern.search(text) for pattern in TECHNICAL_ERROR_PATTERNS):
        return True
    ascii_count = sum(1 for char in text if ord(char) < 128)
    chinese_count = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
    return len(text) >= 18 and chinese_count == 0 and ascii_count / max(len(text), 1) > 0.85


def _default_user_error_message(message: Any = "") -> str:
    """把未分类异常收口为用户能理解的中文说明。"""
    text = str(message or "").strip()
    if text and not _looks_like_technical_error(text):
        return text
    return tr("api.errors.operation_unfinished", "操作未完成。可能是网络连接、路径权限、配置或运行环境暂时不可用。")


def _new_error_id() -> str:
    """生成给前端定位系统日志用的短错误标识。"""
    return uuid.uuid4().hex[:10]


def _localized_message_payload(message: Any) -> dict[str, Any]:
    """把启动期提示收口成前端可翻译 payload；普通字符串保持旧显示方式。"""
    payload: dict[str, Any] = {"message": str(message or "")}
    key = localized_key(message)
    params = localized_params(message)
    if key:
        payload["message_key"] = key
    if params:
        payload["message_params"] = params
    return payload


def _api_message_key_from_code(namespace: str, code: str = "") -> str:
    """按稳定错误码生成前端可翻译 key，避免每个 API 调用点都重复声明 message_key。"""
    normalized = re.sub(r"[^a-z0-9.]+", "_", str(code or "").strip().lower()).strip("._")
    if not normalized or normalized in {"app.unknown_error", "app.warning"}:
        return ""
    return f"api.{namespace}.{normalized}"

# 2. 引入数据库层
from backend.database.models import MOD_ASSET_STATE_DELETED, MOD_ASSET_STATE_MISSING, MOD_ASSET_STATE_PRESENT, ModAsset, ModInterlock, UserModData, GithubModRecord, GithubTimeline, db
from backend.database.dao import CollectionDAO, GroupDAO, ModDAO, ModInterlockDAO, ModMaintenanceDAO
from backend.database.dao_ext import ExtDAO
from backend.database.models_ext import WorkshopOnlineCache, ext_db
from backend.database.runtime import close_db, clear_db, ensure_minimum_startup_data, init_db
from backend.database.repair import (
    _cleanup_database_sidecars,
    _cleanup_repair_artifacts,
    _remove_file_with_retry,
    prepare_database_for_startup,
    prepare_manual_database_repair,
)

# 3. 引入业务逻辑管理器
from backend.scanner.parser_dlc import DLCParser
from backend.scanner.mod_scanner import ModScanner
from backend.managers.mgr_game import GameManager
from backend.managers.mgr_game_install import GameInstallInspector
from backend.managers.mgr_load_order import LoadOrderManager
from backend.managers.mgr_files import LinkSyncResult, FileManager, file_mgr, PathChecker
from backend.managers.mgr_game_logs import GameLogManager, LogCondenser
from backend.managers.mgr_sorter import OrderSorter
from backend.managers.mgr_download import DownloadManager, TaskStatus
from backend.managers.mgr_steam import SteamManager
from backend.managers.mgr_sub_browser import SubBrowserManager
from backend.managers.mgr_workshop_db import WorkshopDBManager
# from backend.managers.mgr_workshop_db_old import WorkshopDBManager
from backend.managers.mgr_update import UpdateManager, UpdateInfo
from backend.managers.mgr_game_monitor import GameMonitor
from backend.managers.mgr_profile import ProfileContext, ProfileManager
from backend.managers.mgr_mod_settings import ModSettingsManager
from backend.managers.mgr_mod_residue import ModResidueManager
from backend.utils.profile_runtime import resolve_profile_runtime_capabilities
from backend.managers.mgr_steam_api import SteamWebAPI
from backend.translation import DEFAULT_TRANSLATION_PROVIDER, TranslationManager
from backend.translation.contracts import TranslationDocument
from backend.managers.mgr_github import GithubManager, GitSelectionRequired
from backend.managers.mgr_maintenance import MaintenanceManager
from backend.managers.mgr_data_bundle import DataBundleManager
from backend.managers.mgr_mod_package import ModPackageManager
from backend.managers.mgr_rules import RuleManager, resolve_mod_rules
from backend.utils.json_io import write_json_atomic
from backend.managers.mgr_texture_opt import TextureOptimizationManager
from backend.managers.mgr_recommendation_export import RecommendationExportManager
from backend.managers.mgr_multiplayer_compat import MultiplayerCompatibilityManager
from backend.load_order.language_pack_ownership import is_language_pack_mod, resolve_language_pack_ownership_for_mods
from backend.load_order.package_tokens import build_steam_package_token, parse_package_token, select_mod_instance
from backend.localization.audit import AuditOptions, CATEGORY_MISSING_ZH, audit_mods, build_summary, missing_items
from backend.localization.candidates import is_queryable_name, query_candidates_for_items
from backend.localization.report import build_json_payload, build_markdown, default_export_filename
from backend.browser_runtime import build_sub_browser_target_url
from backend.utils.restart import launch_new_application
from backend.migrations.app_upgrade import normalize_duplicate_group_names_on_load, run_app_upgrade_migrations
from backend.migrations.app_relocation import apply_database_relocation, write_relocation_marker
from backend.migrations.path_normalization import run_path_normalization_migration
from backend.text_search.manager import FileSearchManager
from backend.startup import StartupCoordinator
from backend.theme_store import ThemeStore

GITHUB_SUBS_REFRESH_MIN_INTERVAL_MS = 3 * 60 * 1000
IMAGE_SAVE_MIME_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}
IMAGE_SAVE_FILE_TYPES = (
    "Image Files (*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp)",
    "PNG Files (*.png)",
    "JPEG Files (*.jpg;*.jpeg)",
    "WebP Files (*.webp)",
    "GIF Files (*.gif)",
    "BMP Files (*.bmp)",
    "All Files (*.*)",
)


def _resolve_github_local_path(local_folder: str = "") -> str:
    folder = str(local_folder or "").strip()
    if not folder:
        return ""
    if os.path.isabs(folder):
        return normalize_path_for_storage(folder)
    return normalize_path_for_storage(Path(str(settings.config.self_mods_path or "")) / folder)


def _ensure_bundle_filename_extension(filename: str, preferred_extension: str, accepted_extensions: list[str] | tuple[str, ...]) -> str:
    normalized = str(filename or "").strip()
    lowered = normalized.lower()
    for extension in accepted_extensions:
        if lowered.endswith(str(extension or "").lower()):
            return normalized
    return f"{normalized}{preferred_extension}"


def _build_dialog_file_type_label(label: str, extensions: list[str] | tuple[str, ...]) -> str:
    normalized_extensions = [
        f"*{str(extension or '').strip()}"
        for extension in extensions
        if str(extension or "").strip()
    ]
    return f"{label} ({';'.join(normalized_extensions)})" if normalized_extensions else f"{label} (*.*)"


def _log_startup_perf(scope: str, stage: str, start_at: float, **fields):
    """启动性能埋点，统一前缀便于在日志中筛选。"""
    elapsed_ms = (time.perf_counter() - start_at) * 1000
    extras = " ".join(f"{key}={value}" for key, value in fields.items())
    suffix = f" {extras}" if extras else ""
    logger.debug("[StartupPerf] %s：stage=%s elapsed_ms=%.2f%s", scope, stage, elapsed_ms, suffix)


def log_api_call(func):
    """
    装饰器：记录 API 调用、参数及耗时 
    仅在 DEBUG 模式或发生错误时记录详细信息
    """
    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        start_time = time.time()
        func_name = func.__name__
        if hasattr(self, "_mark_api_call_started"):
            self._mark_api_call_started()
        safe_args = []
        try:
            # 先递归脱敏，再截断过长内容，避免 API Key 等凭据写入调试日志。
            for arg in args:
                text = str(redact_sensitive_data(arg))
                safe_args.append(text[:50] + "..." if len(text) > 50 else text)
            EventBus.resume() # 在执行操作前恢复事件总线
            # 执行原函数
            result = func(self, *args, **kwargs)
            duration = (time.time() - start_time) * 1000
            # 只有慢请求或显式 Debug 才记录 INFO，否则记录 DEBUG 避免刷屏
            if duration > 500: 
                logger.warning(f"API 调用耗时较长: name={func_name}, duration_ms={duration:.2f}", stacklevel=2)
            else:
                logger.debug(f"API 调用完成: name={func_name}, args={safe_args}, duration_ms={duration:.2f}", stacklevel=2)
            return result
        except Exception as e:
            duration = (time.time() - start_time) * 1000
            logger.error(
                "API 调用失败：%s，耗时 %.2fms",
                func_name,
                duration,
                exc_info=True,
                extra={
                    "error_code": "API.CALL.UNHANDLED_EXCEPTION",
                    "extra_context": {"api": func_name, "duration_ms": round(duration, 2)},
                },
            )
            # 这里的异常通常需要返回给前端一个标准格式
            return ApiResponse.error(
                "API 调用发生未处理异常",
                code="API.CALL.UNHANDLED_EXCEPTION",
                detail=e,
                context={"api": func_name, "duration_ms": round(duration, 2)},
                user_message=tr("api.errors.internal_api_failed", "操作未完成。软件内部接口执行异常，请稍后重试或重启软件。"),
            )
        finally:
            if hasattr(self, "_mark_api_call_finished"):
                self._mark_api_call_finished()
            
    return wrapper



@dataclass
class ApiResponse:
    """
    统一 API 响应格式
    """
    status: str = "success"  # "success" | "error"
    message: str = ""        # 提示信息 (用于前端 Toast)
    data: Any = None         # 数据载体 (可以是 dict, list, None)

    @classmethod
    def _message_meta(cls, message: Any, *, message_key: str = "", message_params: dict[str, Any] | None = None) -> tuple[str, str, dict[str, Any]]:
        text = str(message or "")
        key = str(message_key or localized_key(message) or "").strip()
        params = dict(message_params or localized_params(message))
        return text, key, params

    @classmethod
    def _attach_message_meta(cls, payload: dict[str, Any], message_key: str, message_params: dict[str, Any]) -> dict[str, Any]:
        # 只在调用方声明了 key 时写入，避免全量 API 响应突然多出空字段。
        if message_key:
            payload["message_key"] = message_key
        if message_params:
            payload["message_params"] = cls.serialize_data(message_params)
        return payload

    @classmethod
    def _resolve_message_text(cls, message: Any, user_message: Any = "") -> str:
        source = user_message or message
        if isinstance(source, dict):
            source = source.get("user_message") or source.get("message") or source.get("message_key") or ""
        return str(source or "").strip()

    @classmethod
    def _resolve_public_error_text(cls, message: Any, user_message: Any = "") -> str:
        text = cls._resolve_message_text(message, user_message)
        if text and not _looks_like_technical_error(text):
            return text
        fallback_source = message if not isinstance(message, dict) else message.get("message") or message.get("user_message") or ""
        return _default_user_error_message(fallback_source)

    @classmethod
    def _build_error_envelope(cls, message: Any, data=None, *, status: str, code: str, detail=None, user_message=None, context=None, message_key: str = "", message_params: dict[str, Any] | None = None) -> ErrorEnvelope:
        display_source = user_message or message
        _, declared_key, declared_params = cls._message_meta(display_source, message_key=message_key, message_params=message_params)
        key = declared_key
        params = declared_params
        has_declared_message_meta = bool(declared_key or declared_params)
        if not key:
            key = _api_message_key_from_code("errors" if status == "error" else "warnings", code)
        log_message = cls._resolve_message_text(message)
        if not log_message or _looks_like_technical_error(log_message):
            log_message = _default_user_error_message(message)
        public_message = cls._resolve_public_error_text(message, user_message)
        primary_source = detail if isinstance(detail, BaseException) else message
        has_exception_detail = isinstance(detail, BaseException)
        explicit_user_message = cls._resolve_message_text(user_message) if user_message else ""
        envelope = coerce_error_envelope(
            primary_source,
            code=code,
            user_message=explicit_user_message,
            message=log_message,
            context=context,
            detail=detail if not isinstance(detail, BaseException) else None,
            message_key=key if has_declared_message_meta else "",
            message_params=params if has_declared_message_meta else None,
            status=status,
            data=cls.serialize_data(data),
        )
        operation_code = str(code or "").strip()
        classified = has_exception_detail and envelope.error_code not in {"", "SYSTEM.UNKNOWN", "APP.UNKNOWN"}
        if not classified:
            envelope.error_code = str(operation_code or envelope.error_code or "").strip() or envelope.error_code
            envelope.error_type = str(envelope.error_code or "APP").split(".", 1)[0] or "APP"
            envelope.message_key = key
            envelope.message_params = params
        envelope.error_id = _new_error_id()
        if isinstance(detail, BaseException):
            envelope.detail = build_stack_detail(detail, context=context, error_id=envelope.error_id)
        envelope.user_message = envelope.user_message or public_message
        envelope.message = envelope.message or log_message or envelope.message_key or envelope.error_code
        envelope.message = envelope.message or envelope.user_message or envelope.message_key or envelope.error_code
        return envelope

    @classmethod
    def success(cls, data=None, message="", *, message_key: str = "", message_params: dict[str, Any] | None = None):
        # logger.debug(f"API Success: {message}, data={cls.serialize_data(data)}")
        public_message, key, params = cls._message_meta(message, message_key=message_key, message_params=message_params)
        payload = asdict(cls(status="success", data=cls.serialize_data(data), message=public_message))
        return cls._attach_message_meta(payload, key, params)

    @classmethod
    def error(cls, message, data=None, *, code="APP.UNKNOWN_ERROR", detail=None, user_message=None, context=None, message_key: str = "", message_params: dict[str, Any] | None = None):
        has_exc = sys.exc_info()[0] is not None
        envelope = cls._build_error_envelope(message, data, status="error", code=code, detail=detail, user_message=user_message, context=context, message_key=message_key, message_params=message_params)
        log_context = {"context": context} if context else None
        logger.error(
            "API 返回错误：%s",
            str(envelope.message),
            exc_info=has_exc,
            stacklevel=2,
            extra={
                "error_type": envelope.error_type,
                "error_code": envelope.error_code,
                "error_id": envelope.error_id,
                "message_key": envelope.message_key,
                "message_params": envelope.message_params,
                "user_message": envelope.user_message,
                "extra_context": log_context,
            },
        )
        return build_error_payload(envelope, status="error")
    
    @classmethod
    def warning(cls, message, data=None, *, code="APP.WARNING", detail=None, user_message=None, context=None, message_key: str = "", message_params: dict[str, Any] | None = None):
        fallback_message = user_message or message or tr("api.warnings.partial_success", "操作已完成，但有部分情况需要确认。")
        envelope = cls._build_error_envelope(fallback_message, data, status="warning", code=code, detail=detail, user_message=user_message, context=context, message_key=message_key, message_params=message_params)
        log_context = {"context": context} if context else None
        logger.warning(
            "API 返回警告：%s",
            str(envelope.message),
            stacklevel=2,
            extra={
                "error_type": envelope.error_type,
                "error_code": envelope.error_code,
                "error_id": envelope.error_id,
                "message_key": envelope.message_key,
                "message_params": envelope.message_params,
                "user_message": envelope.user_message,
                "extra_context": log_context,
            },
        )
        return build_error_payload(envelope, status="warning")

    @classmethod
    def serialize_data(cls, obj):
        if obj is None: return None
        """递归将模型和日期转换为 JSON 可接受的类型"""
        # LocalizedText 是 str 子类，直接进入 dataclasses.asdict 会被 deepcopy 重建失败；API 数据只需要普通字符串。
        if isinstance(obj, str): return str(obj)
        # 1. 检查对象是否自带 to_dict 方法 (这会覆盖 dataclass 的默认行为)
        if hasattr(obj, 'to_dict') and callable(getattr(obj, 'to_dict')):
            return cls.serialize_data(obj.to_dict())
        # 2. 如果是 dataclass 但没有 to_dict，浅取字段后继续递归，避免 asdict deepcopy 特殊 str 子类
        if is_dataclass(obj):
            return {field.name: cls.serialize_data(getattr(obj, field.name)) for field in fields(obj)}
        # 1. 处理 Peewee 模型对象
        if isinstance(obj, Model):
            # recurse=True 自动处理关联表，但通常建议只转单表
            return cls.serialize_data(model_to_dict(obj))
        # 2. 处理日期和时间
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()  # 转为 "2023-10-27T10:00:00" 这种前端好处理的格式
        # 3. 处理集合、元组 (转为 List)
        if isinstance(obj, (set, tuple, frozenset)):
            return [cls.serialize_data(i) for i in obj]
        # 4. 处理列表 (递归转换列表内部的元素)
        if isinstance(obj, list):
            return [cls.serialize_data(i) for i in obj]
        # 5. 处理字典 (递归转换 Key 和 Value)
        if isinstance(obj, dict):
            # 注意：JSON 的 Key 必须是字符串
            return {str(k): cls.serialize_data(v) for k, v in obj.items()}
        # 6. 处理其他常用类型
        if isinstance(obj, uuid.UUID):
            return str(obj)
        if isinstance(obj, Decimal):
            return float(obj) # 或者 str(obj) 取决于精度要求
        if isinstance(obj, Enum):
            return obj.value
        # 7. 基本类型 (int, float, str, bool, None) 直接返回
        return obj


class LaunchWarningAction(Enum):
    CONTINUE = "continue"
    WAIT_STEAM_EXIT = "wait_steam_exit"
    RETRY_STEAM_CLIENT = "retry_steam_client"
    RETRY_STEAM_URL = "retry_steam_url"
    CANCEL = "cancel"


class LaunchPreparationError(RuntimeError):
    """启动前链接同步失败时中止后续启动。"""


def _attach_effective_rules_to_mod_instances(mods: list[dict[str, Any]], rule_mgr: Any) -> None:
    if not rule_mgr:
        for mod in mods or []:
            mod["rules"] = {}
            if isinstance(mod.get("coexist_workshop_variant"), dict):
                mod["coexist_workshop_variant"]["rules"] = {}
        return

    def resolve_rules(package_token: str, mod: dict[str, Any]) -> dict[str, Any]:
        return resolve_mod_rules(rule_mgr, package_token, mod)[1]

    for mod in mods or []:
        package_id = parse_package_token(mod.get("package_id")).canonical_package_id
        # 原生规则来自具体文件实例；社区、用户、动态和工坊外置规则仍按同一个包名合并。
        mod["rules"] = resolve_rules(package_id, mod)
        workshop_variant = mod.get("coexist_workshop_variant")
        if isinstance(workshop_variant, dict):
            workshop_variant["rules"] = resolve_rules(build_steam_package_token(package_id), mod)


def _attach_language_pack_ownership_to_mod_instances(
    mods: list[dict[str, Any]],
    owner_map: dict[str, dict[str, Any]],
) -> None:
    empty_result = {
        "owners": [],
        "analyzed_owners": [],
        "relation_type": "unknown",
        "summary_confidence": "unknown",
        "analyzed_relation_type": "unknown",
        "analyzed_summary_confidence": "unknown",
    }
    for mod in mods or []:
        package_id = parse_package_token(mod.get("package_id")).canonical_package_id
        if not package_id:
            continue
        mod["language_pack_owner_result"] = owner_map.get(package_id, dict(empty_result))
        workshop_variant = mod.get("coexist_workshop_variant")
        if isinstance(workshop_variant, dict):
            workshop_variant["language_pack_owner_result"] = owner_map.get(
                build_steam_package_token(package_id),
                dict(empty_result),
            )


def _attach_language_pack_type_flags(mods: list[dict[str, Any]]) -> None:
    for mod in mods or []:
        mod["is_language_pack"] = is_language_pack_mod(mod)
        workshop_variant = mod.get("coexist_workshop_variant")
        if isinstance(workshop_variant, dict):
            workshop_variant["is_language_pack"] = is_language_pack_mod(workshop_variant)


def _build_mod_map_for_load_order_tokens(mods: list[dict[str, Any]], preferred_tokens: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    mod_map: dict[str, dict[str, Any]] = {}
    for mod in mods or []:
        canonical = parse_package_token(mod.get("package_id")).canonical_package_id
        if canonical:
            mod_map[canonical] = mod

    for canonical, token in (preferred_tokens or {}).items():
        canonical_id = parse_package_token(canonical).canonical_package_id
        token_info = parse_package_token(token)
        if not canonical_id or token_info.source_preference != "steam":
            continue
        mod = mod_map.get(canonical_id)
        if isinstance(mod, dict) and isinstance(mod.get("coexist_workshop_variant"), dict):
            # 智能插入内部仍用裸包名算位置，但规则数据要跟随用户当前选中的来源实例。
            mod_map[canonical_id] = select_mod_instance(mod, token)

    return mod_map


class _LazyAIManager:
    """延迟创建 AIManager，避免启动时导入 LiteLLM/OpenAI 全家桶。"""

    def __init__(self):
        self._instance = None
        self._lock = threading.Lock()

    def _get(self):
        if self._instance is None:
            with self._lock:
                if self._instance is None:
                    from backend.ai.ai_service import AIManager
                    self._instance = AIManager()
        return self._instance

    def __getattr__(self, name: str):
        return getattr(self._get(), name)


class API:
    """
    暴露给 pywebview 前端的统一接口类。
    所有前端调用的 window.pywebview.api.xxx 方法都在这里定义。
    """
    _runtime_context_lock = threading.RLock()
    _external_check_lock = threading.Lock()
    _external_check_run_lock = threading.Lock()
    _external_checks: dict[str, threading.Event] = {}

    def __dir__(self):
        """pywebview 通过 dir() 生成 JS API；这里只暴露 API 类方法，避免递归扫描内部管理器。"""
        names = []
        for cls in type(self).mro():
            for name, value in cls.__dict__.items():
                if not name.startswith('_') and callable(value):
                    names.append(name)
        return sorted(set(names))

    def __init__(self, runtime_mode: str = "desktop"):
        init_start_at = time.perf_counter()
        logger.info("API 层开始初始化。")
        self._window = None  # 私有属性
        self._runtime_mode = str(runtime_mode or "desktop").strip().lower() or "desktop"
        self._upgrade_context = {
            "version_changed": False,
            "old_version": "0.0.0",
            "new_version": __version__,
            "actions_taken": [],      # 记录后端已经静默完成的操作
            "pending_actions": [],    # 记录需要前端配合的操作 (如 'show_news', 'force_scan')
            "messages": []            # 具体的提示文本
        }
        # 1. 初始化数据库
        # 数据库文件放在当前工作目录的 data 目录下。
        # 启动前先跑一遍数据库预处理：应用待切换修复库、尝试被动热修复、必要时降级为空库继续启动。
        db_path = str(DATA_DIR / 'mod_manager.db')
        startup_repair_result = prepare_database_for_startup(db_path)
        self.is_first_db_init = bool(startup_repair_result.get('created_clean_database')) or (not os.path.exists(db_path))
        init_ok = init_db(db_path)
        if not init_ok:
            self._upgrade_context["messages"].append(tr("startup.message.database_load_failed", "数据库加载失败，部分功能可能暂时不可用。"))
        self._upgrade_context["actions_taken"].extend(startup_repair_result.get("actions_taken", []))
        self._upgrade_context["messages"].extend(startup_repair_result.get("messages", []))
        self._handle_app_relocation()
        _log_startup_perf(
            "API 初始化",
            "database_ready",
            init_start_at,
            init_ok=init_ok,
            first_db=self.is_first_db_init,
        )
        self._native_drop_bound = False
        self._native_drop_selector = '#main-workspace'
        self._native_drop_element = None
        self._native_drop_handler = None
        self._browser_base_url = ""
        self._browser_import_files: set[str] = set()
        self._api_call_lock = threading.Lock()
        self._api_call_threads: dict[int, int] = {}
        self._db_maintenance_lock = threading.Lock()
        self._db_background_task_lock = threading.Lock()
        self._db_background_tasks: dict[str, threading.Event] = {}
        self._db_maintenance_requested = threading.Event()
        self._github_subs_refresh_lock = threading.Lock()
        self._github_subs_refresh_running = False
        self._github_subs_refresh_started_at = 0
        self._theme_store = ThemeStore()
        # 应用层升级迁移必须早于外置缓存库管理器初始化。
        # 否则像 workshop_cache.db 这类需要“删库重建”的迁移，
        # 会在 Windows 上撞到已打开文件句柄导致无法删除。
        self._handle_app_version_upgrade()
        path_normalization = run_path_normalization_migration()
        if path_normalization.messages:
            self._upgrade_context["messages"].extend(path_normalization.messages)
        renamed_groups = normalize_duplicate_group_names_on_load()
        if renamed_groups:
            self._upgrade_context["messages"].append(tr("startup.message.duplicate_groups_renamed", "检测到重名分组，已自动重命名 {count} 项。", count=len(renamed_groups)))
            logger.warning(
                "启动时发现重名分组，已自动规范化: %s",
                ", ".join(f"{old_name!r}->{new_name!r}" for _, old_name, new_name in renamed_groups),
            )
        _log_startup_perf(
            "API 初始化",
            "migration_ready",
            init_start_at,
            path_messages=len(path_normalization.messages or []),
            renamed_groups=len(renamed_groups or []),
        )
        # 2. 实例化各个管理器
        self.workshop_db_mgr = WorkshopDBManager()
        self.game_mgr = GameManager()
        self.profile_mgr = ProfileManager()
        self.active_context = None
        self.load_order_mgr = None
        self.game_log_mgr = None
        self.scanner = None
        self.sorter = None
        # 3. 启动时激活上下文
        self._bootstrap_context(settings.config.current_profile_id)
        _log_startup_perf(
            "API 初始化",
            "context_ready",
            init_start_at,
            profile_id=settings.config.current_profile_id,
            healthy=bool(self.active_context and self.active_context.is_healthy),
        )
        self.game_monitor = GameMonitor(self)
        self.download_mgr = DownloadManager()
        self.github_mgr = GithubManager()
        self.github_mgr.recover_pending_installs()
        self.github_mgr.migrate_subscription_records()
        self.file_mgr = file_mgr
        self.steam_mgr = SteamManager()
        _log_startup_perf("API 初始化", "core_managers_ready", init_start_at)
        self.ai_mgr = cast("AIManager", _LazyAIManager())
        self.translation_mgr = TranslationManager(self.ai_mgr)
        self.data_bundle_mgr = DataBundleManager(
            self.profile_mgr,
            self.ai_mgr,
            rule_mgr_provider=lambda: self.sorter.rule_mgr if self.sorter else None,
        )
        self.mod_package_mgr = ModPackageManager(
            self.profile_mgr,
            data_bundle_mgr=self.data_bundle_mgr,
            load_order_mgr_provider=lambda: self.load_order_mgr,
            rule_mgr_provider=lambda: self.sorter.rule_mgr if self.sorter else None,
        )
        # 推荐导出只负责生成分享内容，和模组包导出保持独立，避免两类导出互相影响。
        self.recommendation_export_mgr = RecommendationExportManager()
        self.multiplayer_compat_mgr = MultiplayerCompatibilityManager()
        self.browser_window = SubBrowserManager(self)
        self.update_mgr = UpdateManager()
        self.texture_mgr = TextureOptimizationManager()
        self.file_search_mgr = FileSearchManager(self)
        self.maintenance_mgr = MaintenanceManager(
            self.steam_mgr,
            self.texture_mgr,
            self.workshop_db_mgr,
            rule_mgr_provider=lambda: self.sorter.rule_mgr if self.sorter else None,
        )
        _log_startup_perf("API 初始化", "feature_managers_ready", init_start_at)
        # 启动期后台动作交给协调器，API 只注入依赖，避免 __init__ 继续膨胀。
        self.startup_coordinator = StartupCoordinator(
            self.workshop_db_mgr,
            rule_mgr_provider=lambda: self.sorter.rule_mgr if self.sorter else None,
            dlc_cache_warmup=lambda: self._warm_current_language_dlc_cache(),
            append_messages=lambda messages: self._upgrade_context["messages"].extend(messages),
        )
        
        # 每次启动 API 时，强制检查并修复 SteamCMD 的软链接！
        if settings.config.self_mods_path and settings.config.steamcmd_mods_path:
            result = settings.ensure_steamcmd_storage()
            if not result.ok or result.message:
                EventBus.send_toast(result.message, type="warning", duration=8000)
        # 打包版每次启动都校验 Browser mode 快捷方式，缺失或过期就自动修复。
        if self._runtime_mode == "desktop" and os.name == "nt":
            self._ensure_browser_mode_shortcut()
        _log_startup_perf("API 初始化", "startup_checks_ready", init_start_at)

        logger.info("API 层初始化完成。")

    def _handle_app_relocation(self):
        relocation = getattr(settings, "last_relocation", None)
        if not relocation or not getattr(relocation, "old_home", ""):
            return
        try:
            db_result = apply_database_relocation(relocation.old_home, relocation.new_home)
            relocation.profile_updates = db_result.profile_updates
            relocation.asset_updates = db_result.asset_updates
            relocation.messages.extend(db_result.messages)
            if relocation.messages:
                self._upgrade_context["messages"].extend(relocation.messages)
            write_relocation_marker(relocation, DATA_DIR)
        except Exception as e:
            logger.warning(f"管理器目录迁移处理失败: {e}", exc_info=True)
            self._upgrade_context["messages"].append(tr("startup.message.relocation_partial_failed", "检测到管理器目录变化，但部分内部路径迁移失败，请检查路径设置。"))
        
    @staticmethod
    def _normalize_str_items(items: List[str] | str) -> list[str]:
        if isinstance(items, str):
            value = items.strip()
            return [value] if value else []
        return [str(item or '').strip() for item in items if str(item or '').strip()]

    def _get_runtime_session_data(self) -> dict[str, Any]:
        game_monitor = getattr(self, "game_monitor", None)
        if not game_monitor:
            return {}
        if hasattr(game_monitor, "get_runtime_session_data"):
            return game_monitor.get_runtime_session_data()
        if hasattr(game_monitor, "get_runtime_session"):
            session = game_monitor.get_runtime_session()
            if hasattr(session, "to_dict"):
                return session.to_dict()
            return session or {}
        return {}

    def _list_user_themes_safe(self) -> list[dict[str, Any]]:
        try:
            theme_store = getattr(self, "_theme_store", None)
            if theme_store is None:
                theme_store = ThemeStore()
                self._theme_store = theme_store
            return theme_store.list_user_themes()
        except Exception as e:
            logger.error("启动时读取用户主题失败: %s", e, exc_info=True)
            return []

    def _settings_payload(self) -> dict[str, Any]:
        payload = settings.to_public_dict()
        network_payload = payload.get("network")
        if isinstance(network_payload, dict):
            # 运行时映射只用于只读展示，不写回配置文件。
            network_payload["effective_hosts"] = network_mgr.get_effective_hosts()
        if payload.get("_secret_storage_warning_key") == "toast.settings.secret_storage_warning":
            payload["_secret_storage_warning"] = str(tr("toast.settings.secret_storage_warning", "部分密钥暂时无法写入本机安全存储，已临时保留在配置文件中。请检查系统凭据服务后重新保存密钥。"))
        return payload

    @log_api_call
    def network_refresh_github_hosts(self, network_override: dict | None = None):
        """后台获取表单中的动态 Hosts 来源，不保存设置；关闭表单开关时取消待提交结果。"""
        return ApiResponse.success(network_mgr.refresh_github_hosts(network_override))

    @log_api_call
    def network_github_hosts_status(self):
        """读取任务进度和当前映射，不等待网络请求。"""
        return ApiResponse.success(network_mgr.get_github_hosts_status())

    @log_api_call
    def network_apply_system_hosts(self):
        """仅重试已保存的系统映射目标，不下载来源，也不采用未保存的表单值。"""
        return ApiResponse.success(network_mgr.retry_system_hosts())

    @log_api_call
    def network_check_access(self, settings_override: dict | None = None):
        """检测常用网络服务；传入设置页表单值时只临时用于本次检测，不保存。"""
        override = dict(settings_override) if isinstance(settings_override, dict) else {}
        plan_only = bool(override.pop("_network_check_plan_only", False))
        target_ids = override.pop("_network_check_target_ids", None)
        if not isinstance(target_ids, list):
            target_ids = None
        return ApiResponse.success(network_mgr.check_network_access(override, target_ids=target_ids, plan_only=plan_only))

    def _localized_settings_warning(self, warning: Any) -> Any:
        text = str(warning or "").strip()
        if text == "self_mods_path_reset":
            return tr("toast.settings.self_mods_path_reset", "管理器下载模组路径不能与创意工坊目录相同，已自动恢复为默认目录。")
        return warning

    @staticmethod
    def _changed_settings_keys(before_state: dict[str, Any], after_state: dict[str, Any], keys) -> set[str]:
        return {key for key in keys if before_state.get(key) != after_state.get(key)}

    def _refresh_runtime_after_settings_change(self, changed_global_keys: set[str], *, env_changed: bool = False, profile_id: str = "", import_result: dict[str, Any] | None = None, allow_system_hosts_elevation: bool = False) -> bool:
        """按真实变化刷新运行态，避免仅保存同值时重载管理器。"""
        if "network" in changed_global_keys:
            network_mgr.apply(allow_system_hosts_elevation=allow_system_hosts_elevation)

        current_reloaded = False
        target_profile_id = str(profile_id or settings.config.current_profile_id or "").strip()
        runtime_path_changed = any(key in changed_global_keys for key in ["steam_path", "steamcmd_path", "workshop_mods_path", "self_mods_path"])
        if (env_changed or runtime_path_changed) and target_profile_id:
            logger.info("检测到核心路径变动，正在重新装配执行引擎...")
            self._bootstrap_context(target_profile_id)
            current_reloaded = True
        elif import_result is not None:
            current_reloaded = self._reload_current_profile_after_import(import_result)

        sorter = getattr(self, "sorter", None)
        rule_paths_changed = "user_rules_path" in changed_global_keys or "community_rules_path" in changed_global_keys
        if not current_reloaded and rule_paths_changed and sorter and sorter.rule_mgr:
            # 规则文件路径切换后必须立即重载，否则本次会话仍会持有旧文件内容。
            logger.info("检测到规则文件路径变动，正在重载规则缓存...")
            sorter.rule_mgr.load_all()

        steam_mgr = getattr(self, "steam_mgr", None)
        if steam_mgr and any(key in changed_global_keys for key in ["steam_path", "steamcmd_path"]):
            steam_mgr.reload_paths_from_settings()
        return current_reloaded

    def _resolve_ai_request_config(self, config_data: dict | None) -> dict:
        resolved = dict(config_data or {})
        if not str(resolved.get("api_key") or "").strip():
            ai_cfg = settings.config.ai
            resolved["api_key"] = str(getattr(ai_cfg, "api_key", "") or "").strip()
        return resolved

    def _get_runtime_session_manager(self):
        """
        统一拿运行态会话管理对象。

        正常运行时直接复用 GameMonitor；
        单测里如果通过 API.__new__ 绕过初始化，则退回最小假对象，
        保证启动流程仍能返回稳定的 runtime_session 结构。
        """
        game_monitor = getattr(self, "game_monitor", None)
        if (
            game_monitor
            and not str(type(game_monitor).__module__ or "").startswith("unittest.mock")
            and callable(getattr(game_monitor, "begin_launch", None))
            and callable(getattr(game_monitor, "mark_launch_failed", None))
        ):
            return game_monitor
        return SimpleNamespace(
            begin_launch=lambda *args, **kwargs: {
                "profile_id": str(args[0] if args else "").strip(),
                "state": "launching",
                "launch_mode": str(kwargs.get("launch_mode") or (args[1] if len(args) > 1 else "unknown")).strip() or "unknown",
                "message": str(kwargs.get("message") or "").strip(),
            },
            mark_launch_failed=lambda reason, message="": {
                "profile_id": "",
                "state": "idle",
                "failure_reason": str(reason or "").strip(),
                "message": str(message or "").strip(),
            },
        )

    @staticmethod
    def _log_maintenance_check(event: str, check_id: str, **fields):
        """统一检测日志格式。

        前后端都使用 [RimCrow][maintenance-check] 前缀，排查启动检测时可以按 id/event 快速过滤。
        """
        parts = [f"event={event}", f"id={check_id}"]
        for key, value in fields.items():
            parts.append(f"{key}={value}")
        logger.info("[RimCrow][maintenance-check] 维护状态检查：%s", " ".join(parts))

    @staticmethod
    def _build_delete_response(target_name: str, total: int, result: dict, success_message: str = ""):
        success_count = int(result.get('success_count', 0) or 0)
        errors = [str(item) for item in (result.get('errors') or []) if str(item).strip()]

        if total <= 0:
                return ApiResponse.warning(
                    tr("api.delete.no_target", "未提供需要删除的{target}", target=target_name),
                    data=result,
                )
        if success_count <= 0 and errors:
            return ApiResponse.error("\n".join(errors), data=result)
        if success_count != total:
            return ApiResponse.warning(
                tr("api.delete.partial_failed", "部分{target}删除失败：{count} 项未成功删除", target=target_name, count=total - success_count),
                data=result,
            )
        return ApiResponse.success(data=result, message=success_message)

    def _delete_paths(self, paths: List[str] | str, force: bool = False) -> dict:
        normalized_paths = self._normalize_str_items(paths)
        success_count, error_list = file_mgr.delete_paths(normalized_paths, force=force)
        return {
            'success_count': success_count,
            'errors': error_list,
            'force': bool(force),
            'paths': normalized_paths,
        }

    def _resolve_profile_runtime_caps_from_profile(self, profile) -> dict[str, Any]:
        # API 经常只拿到数据库 Profile，而不是完整 ProfileContext。
        # 这里单独补一层轻量解析，把持久化的 `is_steam` 和动态的
        # `is_steam_managed` 拼成统一事实，再交给运行能力解析层。
        install_facts = GameInstallInspector().quick_inspect(getattr(profile, 'game_install_path', ''))
        profile_state = SimpleNamespace(
            is_steam=bool(getattr(profile, 'is_steam', False)),
            is_steam_managed=bool(getattr(profile, 'is_steam_managed', install_facts.is_steam_managed)),
            prefer_steam_launch=getattr(profile, 'prefer_steam_launch', False),
            use_workshop_mods=getattr(profile, 'use_workshop_mods', False),
        )
        return resolve_profile_runtime_capabilities(profile_state)

    @staticmethod
    def _collect_overwritten_profile_ids(import_result: dict[str, Any] | None) -> set[str]:
        return {
            str(profile.get("profile_id") or "").strip()
            for profile in ((import_result or {}).get("profiles") or [])
            if str(profile.get("mode") or "").strip().lower() == "overwrite"
        }

    def _reload_current_profile_after_import(self, import_result: dict[str, Any] | None) -> bool:
        current_profile_id = str(settings.config.current_profile_id or "").strip()
        if not current_profile_id:
            return False
        if current_profile_id not in self._collect_overwritten_profile_ids(import_result):
            return False
        self._bootstrap_context(current_profile_id)
        return True
    
    
    def _bootstrap_context(self, profile_id: str, *, allow_fallback: bool = True):
        """装载当前环境，并重建所有业务引擎。"""
        # 在重建前，先停止旧的监视器
        if self.game_log_mgr: self.game_log_mgr.stop_realtime_monitor()
        old_scanner = getattr(self, 'scanner', None)
        if old_scanner:
            old_scanner.stop_scan()
            if not old_scanner.wait_until_idle(timeout=2.0):
                logger.warning("旧扫描器未在切换环境前及时退出，继续重建上下文。")
        
        with FileManager.storage_lock, self._runtime_context_lock:
            try:
                # 获取上下文
                self.active_context = self.profile_mgr.activate_profile(profile_id)
            except Exception as e:
                if not allow_fallback: raise
                # 兜底：如果报错，强制退回 default
                logger.error("装配环境上下文失败: profile_id=%s", profile_id, exc_info=True)
                self.active_context = self.profile_mgr.activate_profile('default')
        
            self._runtime_generation = object()
            # 【拦截分流】如果环境不健康，不再实例化底层的业务引擎！
            if not self.active_context.is_healthy:
                active_profile_id = str(getattr(self.active_context, "profile_id", "") or profile_id)
                logger.warning("环境 %s 路径失效，进入锁定模式；请求环境: %s", active_profile_id, profile_id)
                self.load_order_mgr = None
                self.scanner = None
                self.game_log_mgr = None
                self.sorter = None
                return # 提早退出，阻止系统继续加载 Mod 数据

            # 确保 self_mods_path 目录存在
            self_mods_path = str(settings.config.self_mods_path or "").strip()
            if self_mods_path:
                if os.path.exists(self_mods_path) and not os.path.isdir(self_mods_path):
                    logger.error("管理器 Mod 路径已存在但不是目录，跳过创建: %s", self_mods_path)
                    self.load_order_mgr = None
                    self.scanner = None
                    self.game_log_mgr = None
                    self.sorter = None
                    return
                else:
                    os.makedirs(self_mods_path, exist_ok=True)
            else:
                logger.warning("self_mods_path 为空，跳过管理器 Mod 目录创建。")
        
            # 依赖注入：将上下文发给所有的 Manager
            self.scanner = ModScanner(
                self.active_context,
                runtime_link_sync_handler=lambda scanned_id, generation=self._runtime_generation: self._sync_runtime_links_after_scan(scanned_id, generation),
            )
            self.load_order_mgr = LoadOrderManager(self.active_context, rotate_backups=True)
            self.game_log_mgr = GameLogManager(self.active_context)
            self.sorter = OrderSorter(self.active_context)
            # 启动新的实时监视器
            if self.game_log_mgr: self.game_log_mgr.start_realtime_monitor()

    def _ensure_browser_mode_shortcut(self):
        """仅在打包桌面模式下确保 Browser mode 快捷方式存在。"""
        try:
            import sys
            if not getattr(sys, 'frozen', False): return

            result = FileManager.ensure_browser_mode_shortcut(sys.executable)
            action = "已创建" if result.get('changed') else "已存在"
            shortcut_path = result.get('shortcut', {}).get('shortcut_path', '')
            logger.info(f"Browser mode 快捷方式{action}: {shortcut_path}")
        except Exception as e:
            # 快捷方式自修复失败不应阻塞主程序启动，只记录日志即可。
            logger.warning(f"Browser mode 快捷方式校验失败: {e}", exc_info=True)

    def _resolve_load_order_scope(self, profile_id: str | None = None):
        """
        解析读取排序/备份时应使用的上下文。
        仅当读取当前激活环境时复用现有 manager；查看其它环境备份时只构造临时只读 manager。
        """
        target_profile_id = str(profile_id or "").strip()
        if not target_profile_id:
            target_profile_id = self.active_context.profile_id if self.active_context else settings.config.current_profile_id

        if self.active_context and self.load_order_mgr and target_profile_id == self.active_context.profile_id:
            profile = self.profile_mgr.get_current_profile()
            return self.active_context, profile

        context = self.profile_mgr.build_profile_context(target_profile_id)
        profile = self.profile_mgr.get_profile(target_profile_id)
        return context, profile

    @staticmethod
    def _path_inside(root: Path, path: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    @staticmethod
    def _build_unique_copy_path(target_dir: Path, filename: str) -> Path:
        candidate = target_dir / filename
        if not candidate.exists():
            return candidate

        stem = candidate.stem
        suffix = candidate.suffix
        index = 1
        while True:
            next_candidate = target_dir / f"{stem}-{index}{suffix}"
            if not next_candidate.exists():
                return next_candidate
            index += 1

    @staticmethod
    def _sanitize_backup_filename(name: str) -> tuple[str, bool]:
        normalized = str(name or '').strip()
        invalid_chars = set('\\/:*?"<>|')
        sanitized = ''.join('_' if char in invalid_chars else char for char in normalized)
        sanitized = sanitized.strip().strip('.')
        return sanitized, sanitized != normalized

    def _resolve_profile_backup_file(self, path: str, profile_id: str | None = None) -> tuple[Path, Path, ProfileContext]:
        context, _ = self._resolve_load_order_scope(profile_id)
        source_path = Path(path or '').resolve()
        backup_root = Path(context.backup_dir).resolve()

        if not source_path.is_file():
            raise FileNotFoundError(f"备份文件不存在：{path}")
        if not self._path_inside(backup_root, source_path):
            raise ValueError("只能操作当前环境的备份文件")
        if source_path.suffix.lower() not in {'.xml', '.rml'}:
            raise ValueError("仅支持处理 XML 或 RML 备份文件")
        return source_path, backup_root, context

    def _handle_app_version_upgrade(self):
        """实例初始化时运行的升级逻辑"""
        from backend.database.models import SystemInfo
        last_ver_record = SystemInfo.get_or_none(SystemInfo.key == 'app_version')
        current_version = __version__
        if not last_ver_record:
            # 新库、重置库或修复后缺失元数据的库，不应被误判成跨版本升级。
            SystemInfo.insert(key='app_version', value=current_version).on_conflict_replace().execute()
            return

        last_version = str(last_ver_record.value or '').strip() or current_version
        if last_version == current_version: return

        # 标记版本已变动
        self._upgrade_context["version_changed"] = True
        self._upgrade_context["old_version"] = last_version
        self._upgrade_context["changelog"] = get_all_changelogs()

        # --- 执行具体的升级任务 ---
        try:
            migration_result = run_app_upgrade_migrations(
                last_version=last_version,
                current_version=current_version,
            )
            self._upgrade_context["pending_actions"].extend(migration_result.pending_actions)
            self._upgrade_context["messages"].extend(migration_result.messages)
            # --- 升级任务执行完毕，持久化新版本号 ---
            SystemInfo.insert(key='app_version', value=current_version).on_conflict_replace().execute()
            logger.info(f"应用升级处理完成: {last_version} -> {current_version}")

        except Exception as e:
            logger.error("应用升级处理失败: %s", e, exc_info=True)
    
    @log_api_call
    def get_changelog(self):
        """主动获取全量更新日志数据"""
        from backend._version import get_all_changelogs
        return ApiResponse.success(get_all_changelogs())
    
    def cleanup(self):
        """关闭数据库清理资源"""
        for temp_path in list(self._browser_import_files):
            try:
                Path(temp_path).unlink(missing_ok=True)
            except Exception:
                logger.debug("清理浏览器临时导入文件失败: %s", temp_path, exc_info=True)
            finally:
                self._browser_import_files.discard(temp_path)
        # 停止后台扫描任务 (如果有)
        if hasattr(self, 'scanner') and self.scanner: self.scanner.stop_scan() 
        # 停止游戏日志监视器
        if self.game_log_mgr: self.game_log_mgr.stop_realtime_monitor()
        # 停止游戏监控
        if self.game_monitor: self.game_monitor.running = False
        # 暂停所有事件发送
        EventBus.pause()
        if self.steam_mgr:
            self.steam_mgr.cleanup_runtime()
        logger.info("正在关闭数据库连接...")
        close_db()
        # SteamCMD 的生命周期已统一收敛到 SteamManager 内部，避免旧控制器残留双重管理。
        
    
    def set_window(self, window: webview.Window):
        """设置主窗口"""
        self._window  = window
        # 绑定 loaded 事件，确保窗口完全就绪后再启动监视器
        window.events.loaded += self._on_app_loaded
    
    def get_window(self):
        """获取主窗口"""
        return self._window

    def is_browser_runtime(self) -> bool:
        return self._runtime_mode == 'browser'

    def _mark_api_call_started(self):
        thread_id = threading.get_ident()
        if not hasattr(self, "_api_call_lock"):
            self._api_call_lock = threading.Lock()
        if not hasattr(self, "_api_call_threads"):
            self._api_call_threads = {}
        with self._api_call_lock:
            self._api_call_threads[thread_id] = self._api_call_threads.get(thread_id, 0) + 1

    def _mark_api_call_finished(self):
        thread_id = threading.get_ident()
        if not hasattr(self, "_api_call_lock"):
            self._api_call_lock = threading.Lock()
        if not hasattr(self, "_api_call_threads"):
            self._api_call_threads = {}
        with self._api_call_lock:
            count = self._api_call_threads.get(thread_id, 0) - 1
            if count > 0:
                self._api_call_threads[thread_id] = count
            else:
                self._api_call_threads.pop(thread_id, None)

    def wait_for_api_idle(self, timeout: float = 2.0, *, exclude_current_thread: bool = True) -> bool:
        """等待桌面 API 返回给前端后再切页，避免 pywebview 回调对象被页面重载清掉。"""
        deadline = time.time() + max(0.0, float(timeout or 0))
        current_thread = threading.get_ident()
        if not hasattr(self, "_api_call_lock"):
            self._api_call_lock = threading.Lock()
        if not hasattr(self, "_api_call_threads"):
            self._api_call_threads = {}
        while True:
            with self._api_call_lock:
                active = sum(
                    count for thread_id, count in self._api_call_threads.items()
                    if not exclude_current_thread or thread_id != current_thread
                )
            if active <= 0:
                return True
            if time.time() >= deadline:
                logger.debug("[Monitor] 等待 API 空闲超时，继续切换静默页面: active_calls=%s", active)
                return False
            time.sleep(0.05)

    def set_browser_base_url(self, base_url: str):
        self._browser_base_url = str(base_url or "").rstrip("/")

    def _build_load_order_result(
        self,
        file_path: str,
        res: dict | None = None,
        source_profile_id: str = "",
        source_profile_name: str = "",
        list_name_override: str = "",
    ):
        payload = dict(res or {})
        list_name = str(list_name_override or payload.get('list_name') or '').strip()
        return {
            "file": file_path,
            "active_ids": payload.get('active_mods', []),
            "modify_time": payload.get('modify_time', 0),
            "format": payload.get('format', 'modsconfig'),
            "list_name": list_name,
            "mods": payload.get('mods', []),
            "mod_names": payload.get('mod_names', []),
            "mod_steam_workshop_ids": payload.get('mod_steam_workshop_ids', []),
            "source_urls": payload.get('source_urls', []),
            "workshop_ids": payload.get('workshop_ids', []),
            "warnings": payload.get('warnings', []),
            "errors": payload.get('errors', []),
            "import_check": payload.get('import_check', {"summary": {}, "items": []}),
            "version_token": payload.get('version_token', {}),
            "source_profile_id": source_profile_id,
            "source_profile_name": source_profile_name if source_profile_id else '',
        }

    def _write_browser_import_temp_file(self, filename: str, content: bytes) -> str:
        suffix = Path(str(filename or "").strip() or "import.txt").suffix or ".txt"
        with tempfile.NamedTemporaryFile(
            mode="wb",
            suffix=suffix,
            prefix="load-order-import-",
            delete=False,
        ) as temp_file:
            temp_file.write(content or b"")
            temp_path = temp_file.name
        self._browser_import_files.add(temp_path)
        return temp_path

    def _decode_browser_import_payload(self, payload: Any):
        if isinstance(payload, dict):
            filename = str(payload.get("filename") or "import.txt").strip() or "import.txt"
            if payload.get("content_base64"):
                return filename, base64.b64decode(str(payload.get("content_base64") or ""))
            text_content = str(payload.get("content") or "")
            encoding = str(payload.get("encoding") or "utf-8") or "utf-8"
            return filename, text_content.encode(encoding, errors="replace")
        filename = "import.txt"
        return filename, str(payload or "").encode("utf-8")

    def _build_save_conflict_payload(self, disk_result: dict, editing_ids: list[str]):
        return {
            "status": "conflict",
            "disk_order": self._build_load_order_result(
                disk_result.get("source_path") or (self.active_context.mods_config_file if self.active_context else ""),
                disk_result,
            ),
            "editing_order": {
                "active_ids": self._normalize_load_order_tokens(editing_ids),
            },
        }

    @staticmethod
    def _normalize_load_order_token(package_id: str) -> str:
        token_info = parse_package_token(package_id)
        if not token_info.canonical_package_id:
            return ""
        return token_info.normalized_token if token_info.source_preference == "steam" else token_info.canonical_package_id

    @classmethod
    def _normalize_load_order_tokens(cls, package_ids: list[str] | None) -> list[str]:
        normalized_ids: list[str] = []
        seen_ids: set[str] = set()
        for package_id in package_ids or []:
            normalized = cls._normalize_load_order_token(str(package_id or ""))
            if not normalized or normalized in seen_ids:
                continue
            seen_ids.add(normalized)
            normalized_ids.append(normalized)
        return normalized_ids

    @classmethod
    def _canonicalize_load_order_ids(cls, package_ids: list[str] | None):
        canonical_ids: list[str] = []
        preferred_tokens: dict[str, str] = {}
        seen_ids: set[str] = set()
        for package_id in package_ids or []:
            token_info = parse_package_token(package_id)
            canonical = token_info.canonical_package_id
            if not canonical:
                continue
            normalized_token = cls._normalize_load_order_token(str(package_id or ""))
            preferred_tokens[canonical] = normalized_token or canonical
            if canonical in seen_ids:
                continue
            seen_ids.add(canonical)
            canonical_ids.append(canonical)
        return canonical_ids, preferred_tokens

    @staticmethod
    def _restore_load_order_tokens(package_ids: list[str], preferred_tokens: dict[str, str] | None = None) -> list[str]:
        result: list[str] = []
        seen_ids: set[str] = set()
        token_map = preferred_tokens or {}
        for package_id in package_ids or []:
            canonical = normalize_package_id(package_id)
            if not canonical:
                continue
            restored = str(token_map.get(canonical) or canonical).strip().lower()
            if not restored or restored in seen_ids:
                continue
            seen_ids.add(restored)
            result.append(restored)
        return result

    @staticmethod
    def _normalize_existing_dir(path_value: str | None) -> str:
        """
        统一把候选目录规整成文件选择器可用的初始目录。
        - 文件路径取其父目录
        - 不存在的路径返回空串，让上层继续走回退链
        """
        value = str(path_value or "").strip()
        if not value: return ""
        candidate = Path(value)
        # 保存对话框返回的目标文件在成功写入前通常还不存在，这里根据后缀推断父目录。
        if candidate.is_file() or candidate.suffix:
            candidate = candidate.parent
        return str(candidate) if candidate.exists() and candidate.is_dir() else ""

    @staticmethod
    def _ensure_directory(path_value: str | None) -> str:
        """
        确保目录存在并返回规范化后的目录字符串。
        若创建失败则返回空串，由上层继续走兜底逻辑。
        """
        value = str(path_value or "").strip()
        if not value: return ""
        try:
            candidate = Path(value)
            candidate.mkdir(parents=True, exist_ok=True)
            return str(candidate) if candidate.exists() and candidate.is_dir() else ""
        except Exception:
            logger.warning(f"无法创建目录: {value}", exc_info=True)
            return ""

    def _get_default_import_dir(self, context: ProfileContext | None) -> str:
        """
        默认导入目录固定指向当前环境用户数据下的 ModLists。
        该目录是用户显式要求的导入入口，目录缺失时自动创建。
        """
        if not context: return ""
        base_dir = str(Path(context.user_data_path) / "ModLists")
        return self._ensure_directory(base_dir)

    def _get_default_export_dir(self) -> str:
        """
        默认导出目录保持现有行为，继续使用当前环境备份区下的 other 目录。
        """
        if self.load_order_mgr and getattr(self.load_order_mgr, "other_dir", ""):
            return self._ensure_directory(self.load_order_mgr.other_dir)
        if self.active_context:
            return self._ensure_directory(str(Path(self.active_context.backup_dir) / "other"))
        return ""

    def _get_default_desktop_dir(self) -> str:
        try:
            return self._normalize_existing_dir(get_desktop_directory())
        except Exception:
            logger.warning("无法解析桌面目录，将交给系统选择窗口决定初始位置", exc_info=True)
            return ""

    def _get_default_backup_save_as_dir(self) -> str:
        """
        备份文件“另存为”的默认入口使用桌面，更符合把文件拿出去使用的预期。
        """
        return self._get_default_desktop_dir()

    def _resolve_dialog_initial_dir(
        self,
        default_dir: str,
        mode: str,
        custom_dir: str,
        last_dir: str,
    ) -> str:
        """
        解析文件选择器初始目录。
        回退链：
        1. 模式对应目录（custom / remember / default）
        2. 默认目录
        3. 上次记忆目录
        4. 空串（交给系统对话框决定）
        """
        normalized_default = self._normalize_existing_dir(default_dir)
        normalized_last = self._normalize_existing_dir(last_dir)
        normalized_custom = self._normalize_existing_dir(custom_dir)
        normalized_mode = str(mode or "default").strip().lower() or "default"

        if normalized_mode == "custom":
            return normalized_custom or normalized_default or normalized_last or ""
        if normalized_mode == "remember":
            return normalized_last or normalized_default or ""
        return normalized_default or normalized_last or ""

    def _remember_load_order_dialog_dir(self, kind: str, path_value: str | None):
        """
        仅在通过文件选择器且操作成功后调用，更新对应的全局“上次目录”。
        """
        normalized_dir = self._normalize_existing_dir(path_value)
        if not normalized_dir: return
        if kind == "import":
            settings.set("load_order_import_last_path", normalized_dir)
            return
        if kind == "export":
            settings.set("load_order_export_last_path", normalized_dir)

    def _on_app_loaded(self):
        """
        主窗口加载完毕回调。

        设计原则：
        `loaded` 只说明 WebView 页面加载完成，不代表首屏核心数据已经显示。
        这里仅绑定原生交互，不主动启动缓存预热，避免与首屏列表读取和扫描竞争数据库/磁盘。
        """
        self._bind_native_drag_drop()

    def _start_startup_warmup(self):
        """
        启动阶段后台预热。

        社区工坊库 / 替代库缓存重建属于“有则更好”的能力，只能由前端在首屏和扫描之后排队触发。
        """
        return self.startup_coordinator.start_background_warmup()

    def _warm_current_language_dlc_cache(self):
        """后台同步当前界面语言的 DLC 翻译缓存，避免首屏和扫描冷启动解包全部语言。"""
        if not self.active_context or not self.active_context.is_healthy:
            return
        DLCParser(self.active_context.game_dlc_path, current_language_code=settings.config.language)

    def _normalize_native_drop_selector(self, selector: str | None = None) -> str:
        """把前端传入的 id / selector 统一成 pywebview 可直接查询的 CSS 选择器。"""
        normalized = str(selector or self._native_drop_selector or '').strip() or '#main-workspace'
        if normalized.startswith(('#', '.', '[')): return normalized
        return f'#{normalized}'

    def _bind_native_drag_drop(self, selector: str | None = None):
        """把原生 drop 事件绑定到前端提供的全局拖放区域。"""
        if not self._window: return False

        normalized_selector = self._normalize_native_drop_selector(selector)

        try:
            from webview.dom import DOMEventHandler

            element = self._window.dom.get_element(normalized_selector)
            if not element:
                logger.debug(f"pywebview 原生 drop 区域暂未挂载: {normalized_selector}")
                return False

            if (
                self._native_drop_bound and
                normalized_selector == self._native_drop_selector and
                self._native_drop_element == element
            ): return True

            if self._native_drop_element and self._native_drop_handler:
                try:
                    self._native_drop_element.off('drop', self._native_drop_handler)
                except Exception:
                    # 旧节点已被 Vue 重建时，这里直接忽略即可。
                    pass

            callback = self._on_native_drop_event
            handler = DOMEventHandler(callback, True, True)
            element.on('drop', handler)
            self._native_drop_element = element
            self._native_drop_handler = callback
            self._native_drop_selector = normalized_selector
            self._native_drop_bound = True
            logger.info(f"已绑定 pywebview 原生 drop 事件: {normalized_selector}")
            return True
        except Exception as e:
            logger.warning(f"绑定 pywebview 原生 drop 事件失败: {e}")
            return False

    def _dispatch_native_drop_paths(self, full_paths: List[str]):
        """
        直接把文件路径送回前端的全局处理器，避免再经过事件总线序列化一层。
        """
        if not self._window or not full_paths: return

        try:
            payload = json.dumps(full_paths, ensure_ascii=False)
            self._window.evaluate_js(
                "window.setTimeout(function () {"
                f"  if (window.__handleNativeFileDrop) window.__handleNativeFileDrop({payload});"
                "}, 0);"
            )
        except Exception as e:
            logger.warning(f"回调前端原生拖放结果失败: {e}")

    def _on_native_drop_event(self, event):
        """
        只做一件事：取出 pywebview 注入的完整本地路径，并立即异步交回前端。
        """
        try:
            data_transfer = event.get('dataTransfer') or event.get('domTransfer') or {}
            files = data_transfer.get('files', [])
            full_paths = []
            for file_info in files:
                full_path = str(file_info.get('pywebviewFullPath') or '').strip()
                if full_path:
                    full_paths.append(full_path)
            if not full_paths: return
            threading.Thread(target=self._dispatch_native_drop_paths, args=(full_paths,), daemon=True).start()
        except Exception as e:
            logger.warning(f"处理原生拖放事件失败: {e}")

    @log_api_call
    def bind_global_file_drop_zone(self, selector: str = 'main-workspace'):
        """由前端在全局拖放区域挂载后调用，绑定到当前真实存在的 DOM 节点。"""
        normalized_selector = self._normalize_native_drop_selector(selector)
        if self.is_browser_runtime():
            return ApiResponse.success({"selector": normalized_selector, "native": False})
        if not self._window:
                return ApiResponse.error(tr("api.native_drag.main_window_not_ready", "主窗口尚未就绪"))

        if self._bind_native_drag_drop(normalized_selector):
            return ApiResponse.success({"selector": normalized_selector})
        return ApiResponse.warning(tr("api.native_drag.drop_zone_not_ready", "拖放区域尚未挂载，稍后会重试"), {"selector": normalized_selector})
    
    @log_api_call
    def monitor_force_wake(self):
        """强制唤醒主界面 (当游戏运行时)"""
        if self.game_monitor:
            self.game_monitor.force_wake()
        return ApiResponse.success()

    @log_api_call
    def monitor_force_sleep(self):
        """手动返回静默模式"""
        if self.game_monitor:
            self.game_monitor.force_sleep()
        return ApiResponse.success()

    @log_api_call
    def monitor_open_silent_logs(self):
        """静默模式下打开游戏日志页"""
        if self.game_monitor:
            self.game_monitor.open_idle_logs()
        return ApiResponse.success()

    @log_api_call
    def monitor_open_silent_home(self):
        """静默模式下返回主页"""
        if self.game_monitor:
            self.game_monitor.open_idle_home()
        return ApiResponse.success()
    
    @log_api_call
    def monitor_frontend_ready(self):
        """前端 Vue 挂载完毕后，主动调用此接口通知后端"""
        EventBus.resume()
        EventBus.mark_ready() # 激活 EventBus
        if self.game_monitor and not self.game_monitor.running:
            logger.info("前端已就绪，启动游戏监视器...")
            self.game_monitor.start()
        if self.game_monitor:
            # 告诉前端当前的游戏状态
            EventBus.emit('game-status-changed', {'running': self.game_monitor.is_game_running, 'runtime_session': self._get_runtime_session_data()})
        logger.info("[EventBus] 收到前端就绪信号，事件总线已恢复")
        return ApiResponse.success()

    @log_api_call
    def locale_load_user_messages(self, language: str = DEFAULT_LOCALE):
        """读取用户覆盖语言包。内置默认语言包由前端打包，后端只返回 data/locales 下的增量覆盖。"""
        locale = normalize_language_code(language, default=DEFAULT_LOCALE) or DEFAULT_LOCALE
        try:
            payload = load_user_locale(locale)
            meta = payload.get("_meta") if isinstance(payload.get("_meta"), dict) else {}
            messages = {key: value for key, value in payload.items() if key != "_meta"}
            return ApiResponse.success({"language": locale, "meta": meta, "messages": messages})
        except Exception as e:
            return ApiResponse.error(
                "读取用户语言文件失败",
                code="I18N.LOCALE_LOAD_FAILED",
                detail=e,
                context={"language": locale},
                user_message=tr(
                    "errors.i18n.user_locale_load_failed",
                    "读取用户语言文件失败。请检查 data/locales 下的语言文件格式。",
                ),
            )

    @log_api_call
    def locale_get_language_options(self):
        """获取界面语言相关选项：完整语言映射 + 实际存在的用户语言包。"""
        try:
            return ApiResponse.success({
                "registry_options": get_language_options(include_follow=False),
                "user_locale_options": list_user_locale_options(),
            })
        except Exception as e:
            return ApiResponse.error(
                "读取界面语言选项失败",
                code="I18N.LANGUAGE_OPTIONS_FAILED",
                detail=e,
                user_message=tr("api.i18n.language_options_failed", "读取界面语言选项失败。请检查语言文件格式。"),
            )

    @log_api_call
    def locale_create_user_language(self, language: str, label: str = ""):
        """创建用户语言包元数据文件；翻译正文仍按 key 增量写入。"""
        try:
            result = create_user_locale(language, label)
            return ApiResponse.success(
                result,
                tr("api.i18n.user_locale_created", "已创建语言包：{label}", {"label": result.get("label") or result.get("language")}),
            )
        except ValueError as e:
            return ApiResponse.warning(
                "创建用户语言包失败",
                code="I18N.USER_LOCALE_CREATE_INVALID",
                detail=e,
                context={"language": language, "label": label},
                user_message=tr("api.i18n.user_locale_create_invalid", "创建语言包失败。请确认语言代码有效。"),
            )
        except Exception as e:
            return ApiResponse.error(
                "创建用户语言包失败",
                code="I18N.USER_LOCALE_CREATE_FAILED",
                detail=e,
                context={"language": language, "label": label},
                user_message=tr("api.i18n.user_locale_create_failed", "创建语言包失败。请检查 data/locales 目录是否可写。"),
            )

    @log_api_call
    def locale_save_user_message(self, language: str, key: str, value: str):
        """保存单条用户语言覆盖，供前端翻译模式即时更新界面文本。"""
        locale = normalize_language_code(language, default=DEFAULT_LOCALE) or DEFAULT_LOCALE
        try:
            return ApiResponse.success(
                save_user_locale_message(locale, key, value),
                tr("api.i18n.user_locale_message_saved", "已保存翻译：{key}", {"key": key}),
            )
        except ValueError as e:
            return ApiResponse.warning(
                "保存用户语言文本失败",
                code="I18N.LOCALE_MESSAGE_INVALID",
                detail=e,
                context={"language": locale, "key": key},
                user_message=tr("api.i18n.user_locale_message_invalid", "保存用户语言文本失败。请确认文本 key 有效。"),
            )
        except Exception as e:
            return ApiResponse.error(
                "保存用户语言文本失败",
                code="I18N.LOCALE_MESSAGE_SAVE_FAILED",
                detail=e,
                context={"language": locale, "key": key},
                user_message=tr(
                    "api.i18n.user_locale_message_save_failed",
                    "保存用户语言文本失败。请检查 data/locales 目录是否可写。",
                ),
            )

    @log_api_call
    def locale_delete_user_message(self, language: str, key: str):
        """删除单条用户语言覆盖，让文本回到内置语言包。"""
        locale = normalize_language_code(language, default=DEFAULT_LOCALE) or DEFAULT_LOCALE
        try:
            result = delete_user_locale_message(locale, key)
            return ApiResponse.success(
                result,
                tr("api.i18n.user_locale_message_deleted", "已重置翻译：{key}", {"key": key}),
            )
        except ValueError as e:
            return ApiResponse.warning(
                "重置用户语言文本失败",
                code="I18N.LOCALE_MESSAGE_DELETE_INVALID",
                detail=e,
                context={"language": locale, "key": key},
                user_message=tr("api.i18n.user_locale_message_delete_invalid", "重置用户语言文本失败。请确认文本 key 有效。"),
            )
        except Exception as e:
            return ApiResponse.error(
                "重置用户语言文本失败",
                code="I18N.LOCALE_MESSAGE_DELETE_FAILED",
                detail=e,
                context={"language": locale, "key": key},
                user_message=tr(
                    "api.i18n.user_locale_message_delete_failed",
                    "重置用户语言文本失败。请检查 data/locales 目录是否可写。",
                ),
            )

    @log_api_call
    def locale_save_user_messages(self, language: str, messages: dict | None):
        """批量保存用户语言覆盖，供翻译管理一键写入多个文本。"""
        locale = normalize_language_code(language, default=DEFAULT_LOCALE) or DEFAULT_LOCALE
        try:
            payload = messages if isinstance(messages, dict) else {}
            result = save_user_locale_messages(locale, payload)
            return ApiResponse.success(
                result,
                tr("api.i18n.user_locale_messages_saved", "已保存 {count} 条翻译", count=result.get("count", 0)),
            )
        except ValueError as e:
            return ApiResponse.warning(
                "批量保存用户语言文本失败",
                code="I18N.LOCALE_MESSAGES_INVALID",
                detail=e,
                context={"language": locale},
                user_message=tr("api.i18n.user_locale_messages_invalid", "批量保存用户语言文本失败。请确认文本 key 和译文有效。"),
            )
        except Exception as e:
            return ApiResponse.error(
                "批量保存用户语言文本失败",
                code="I18N.LOCALE_MESSAGES_SAVE_FAILED",
                detail=e,
                context={"language": locale},
                user_message=tr(
                    "api.i18n.user_locale_messages_save_failed",
                    "批量保存用户语言文本失败。请检查 data/locales 目录是否可写。",
                ),
            )

    @log_api_call
    def locale_export_workfile(self, language: str, payload: dict | None, default_filename: str = ""):
        """导出待翻译文件；默认打开 data/locales，方便用户外部翻译后再导入。"""
        try:
            locales_dir = DATA_DIR / "locales"
            locales_dir.mkdir(parents=True, exist_ok=True)
            language_code = normalize_language_code(language, default=DEFAULT_LOCALE) or DEFAULT_LOCALE
            messages = payload.get("messages") if isinstance(payload, dict) and isinstance(payload.get("messages"), dict) else (payload or {})
            workfile = {
                "_meta": {
                    "type": "translation_workfile",
                    "language": language_code,
                    "source": DEFAULT_LOCALE,
                    "exported_at": datetime.now().isoformat(),
                    "usage": f"Translate each messages.*.target value. Keep keys unchanged. Blank target values are ignored when importing. Imported translations are saved to data/locales/{language_code}.json.",
                },
                "messages": messages,
            }
            filename = Path(str(default_filename or "")).name or f"rimcrow-locale-{language_code}.work.json"
            target = file_mgr.save_file_dialog(
                initial_dir=str(locales_dir),
                default_filename=filename,
                file_types=("JSON Files (*.json)", "All Files (*.*)"),
            )
            if not target:
                return ApiResponse.warning(tr("api.file.no_file_selected", "未选择文件"))
            target_path = Path(target)
            if not target_path.suffix:
                target_path = target_path.with_suffix(".json")
            target_path.write_text(json.dumps(workfile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return ApiResponse.success({"path": normalize_path_for_storage(str(target_path))}, tr("api.i18n.workfile_exported", "翻译文件已导出"))
        except Exception as e:
            return ApiResponse.error(
                "导出翻译文件失败",
                code="I18N.WORKFILE_EXPORT_FAILED",
                detail=e,
                user_message=tr("api.i18n.workfile_export_failed", "导出翻译文件失败。请检查目标目录权限后重试。"),
            )

    @log_api_call
    def locale_import_workfile(self):
        """从 data/locales 打开翻译文件并返回 JSON 内容，实际写入仍由前端确认后走批量保存。"""
        try:
            locales_dir = DATA_DIR / "locales"
            locales_dir.mkdir(parents=True, exist_ok=True)
            source = file_mgr.select_file_dialog(
                initial_dir=str(locales_dir),
                file_types=("JSON Files (*.json)", "All Files (*.*)"),
            )
            if not source:
                return ApiResponse.warning(tr("api.file.no_file_selected", "未选择文件"))
            with Path(source).open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if not isinstance(payload, dict):
                raise ValueError("翻译文件内容不是 JSON 对象")
            raw_meta = payload.get("_meta")
            meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
            messages = payload.get("messages") if isinstance(payload.get("messages"), dict) else {key: value for key, value in payload.items() if key != "_meta"}
            return ApiResponse.success({
                "path": normalize_path_for_storage(source),
                "language": normalize_language_code(meta.get("language"), default=""),
                "messages": messages,
            })
        except Exception as e:
            return ApiResponse.error(
                "导入翻译文件失败",
                code="I18N.WORKFILE_IMPORT_FAILED",
                detail=e,
                user_message=tr("api.i18n.workfile_import_failed", "导入翻译文件失败。请确认文件格式正确后重试。"),
            )
    
    
    # =========================================================================
    #  1. 初始化与全局数据 (Initialization)
    # =========================================================================

    def _get_startup_base_payload(self, *, include_upgrade_context: bool = True) -> dict[str, Any]:
        """构造启动首屏需要的轻量全局数据，不触发 Mod 规则、兼容性和工作区检查。"""
        user_themes = self._list_user_themes_safe()
        return {
            "app_version": __version__,
            "build_mode": __build__,
            "runtime_mode": self._runtime_mode,
            "settings": self._settings_payload(),
            "asset_port": self.file_mgr.get_port(),
            # 网络图片缓存目录可能有数千文件；首屏只需要字段形状，真实统计由前端后台补齐。
            "remote_image_cache": {"file_count": 0, "total_bytes": 0},
            "context_healthy": bool(self.active_context and self.active_context.is_healthy),
            "health_report": {},
            "is_first_db_init": self.is_first_db_init,
            "active_context": self.active_context if self.active_context else None,
            "upgrade_context": self._upgrade_context_payload() if include_upgrade_context else {},
            "runtime_session": self._get_runtime_session_data(),
            "user_themes": user_themes,
        }

    def _get_empty_mod_list_payload(self) -> dict[str, Any]:
        return {
            "context_healthy": bool(self.active_context and self.active_context.is_healthy),
            "health_report": {},
            "all_mods": [],
            "disabled_mods": [],
            "groups": [],
            "interlocks": {},
            "active_load_order": [],
            "inactive_load_order": [],
            "temp_load_order": [],
            "active_load_modify_time": 0,
            "active_load_version_token": {},
            "is_first_db_init": self.is_first_db_init,
            "active_context": self.active_context if self.active_context else None,
            "multiplayer_compatibility_state": {},
        }

    def _read_mod_list_core_payload(self, perf_scope: str = "get_mod_list_core") -> dict[str, Any]:
        """读取首屏列表核心数据；规则会影响主列表问题标记，必须随核心列表返回。"""
        perf_start_at = time.perf_counter()
        result = self._get_empty_mod_list_payload()
        if not self.active_context or not self.active_context.is_healthy:
            _log_startup_perf(perf_scope, "early_return_unhealthy_context", perf_start_at)
            return result

        context_mods = ModDAO.get_profile_mods(self.active_context)
        disabled_mods = ModDAO.get_profile_disabled_mods(self.active_context)
        _log_startup_perf(perf_scope, "mods_loaded", perf_start_at, active=len(context_mods or []), disabled=len(disabled_mods or []))

        current_assets_ids = [m["package_id"] for m in context_mods]
        all_groups = GroupDAO.get_groups_structured_by_mod_ids(current_assets_ids)
        active_load_order = self.load_order_mgr.read_active_mods() if self.load_order_mgr else {"active_mods": [], "modify_time": 0}
        inactive_mods_order = self.active_context.inactive_mods_order if getattr(self.active_context, "inactive_mods_order", []) else []
        temp_mods_order = self.active_context.temp_mods_order if getattr(self.active_context, "temp_mods_order", []) else []
        _log_startup_perf(
            perf_scope,
            "core_metadata_ready",
            perf_start_at,
            groups=len(all_groups or []),
            active_order=len(active_load_order.get("active_mods", []) if isinstance(active_load_order, dict) else []),
        )

        dlc_parser = DLCParser(self.active_context.game_dlc_path, sync_translations=False, current_language_code=settings.config.language) if (context_mods or disabled_mods) else None
        for mod in context_mods:
            if dlc_parser:
                dlc_parser.translate_record(mod, settings.config.language)
        for mod in disabled_mods:
            if dlc_parser:
                dlc_parser.translate_record(mod, settings.config.language)
        _attach_language_pack_type_flags(context_mods)
        _attach_language_pack_type_flags(disabled_mods)
        _log_startup_perf(perf_scope, "translations_ready", perf_start_at)

        rule_mgr = self.sorter.rule_mgr if (self.sorter and self.sorter.rule_mgr) else None
        _attach_effective_rules_to_mod_instances(context_mods, rule_mgr)
        language_pack_owner_map = resolve_language_pack_ownership_for_mods(
            context_mods,
            user_mod_rules=(rule_mgr.user_mod_rules if rule_mgr else {}),
        )
        _attach_language_pack_ownership_to_mod_instances(context_mods, language_pack_owner_map)
        _log_startup_perf(perf_scope, "rules_ready", perf_start_at, active=len(context_mods or []))

        result.update({
            "context_healthy": True,
            "all_mods": context_mods,
            "disabled_mods": disabled_mods,
            "groups": all_groups,
            "active_load_order": active_load_order.get("active_mods", []),
            "inactive_load_order": inactive_mods_order,
            "temp_load_order": temp_mods_order,
            "active_load_modify_time": active_load_order.get("modify_time", 0),
            "active_load_version_token": active_load_order.get("version_token", {}),
        })
        if context_mods:
            self.is_first_db_init = False
        _log_startup_perf(perf_scope, "result_ready", perf_start_at, active=len(context_mods or []), disabled=len(disabled_mods or []))
        return result

    def _build_mod_list_enrichment_payload(self) -> dict[str, Any]:
        """补齐主列表非核心标记：语言包归属、替代版本、联机兼容和联锁映射。"""
        perf_start_at = time.perf_counter()
        result = {
            "mods": {},
            "disabled_mods": {},
            "interlocks": {},
            "multiplayer_compatibility_state": {},
        }
        if not self.active_context or not self.active_context.is_healthy:
            _log_startup_perf("get_mod_list_enrichment", "early_return_unhealthy_context", perf_start_at)
            return result

        context_mods = ModDAO.get_profile_mods(self.active_context)
        disabled_mods = ModDAO.get_profile_disabled_mods(self.active_context)
        replacements_map = {r["old_workshop_id"]: r for r in self.workshop_db_mgr.get_replacements()}
        rule_mgr = self.sorter.rule_mgr if (self.sorter and self.sorter.rule_mgr) else None
        interlocks = list(ModInterlock.select().dicts())
        interlock_map = {i["id"]: i["chain"] for i in interlocks}
        _log_startup_perf(
            "get_mod_list_enrichment",
            "metadata_ready",
            perf_start_at,
            active=len(context_mods or []),
            disabled=len(disabled_mods or []),
            replacements=len(replacements_map),
            interlocks=len(interlocks or []),
        )

        _attach_language_pack_type_flags(context_mods)
        _attach_language_pack_type_flags(disabled_mods)
        _attach_effective_rules_to_mod_instances(context_mods, rule_mgr)
        language_pack_owner_map = resolve_language_pack_ownership_for_mods(
            context_mods,
            user_mod_rules=(rule_mgr.user_mod_rules if rule_mgr else {}),
        )
        _log_startup_perf("get_mod_list_enrichment", "language_owner_ready", perf_start_at, computed=True)

        _attach_language_pack_ownership_to_mod_instances(context_mods, language_pack_owner_map)
        for mod in context_mods:
            mod["replacement"] = replacements_map.get(mod.get("workshop_id")) if mod.get("workshop_id") else None
        for mod in disabled_mods:
            mod["replacement"] = replacements_map.get(mod.get("workshop_id")) if mod.get("workshop_id") else None

        multiplayer_check_enabled = bool(getattr(settings.config, "enable_multiplayer_compatibility_check", False))
        active_ids_for_compat = []
        if multiplayer_check_enabled:
            active_load_order = self.load_order_mgr.read_active_mods() if self.load_order_mgr else {"active_mods": []}
            active_ids_for_compat = active_load_order.get("active_mods", []) if isinstance(active_load_order, dict) else []
            result["multiplayer_compatibility_state"] = self.multiplayer_compat_mgr.enrich_mods(
                [*context_mods, *disabled_mods],
                active_ids_for_compat,
            )
        _log_startup_perf(
            "get_mod_list_enrichment",
            "compatibility_ready",
            perf_start_at,
            enabled=multiplayer_check_enabled,
            active_ids=len(active_ids_for_compat or []),
        )

        result["mods"] = {
            str(mod.get("package_id") or "").strip().lower(): {
                "is_language_pack": mod.get("is_language_pack"),
                "language_pack_owner_result": mod.get("language_pack_owner_result"),
                "replacement": mod.get("replacement"),
                "multiplayer_compat": mod.get("multiplayer_compat"),
                **(
                    {
                        "coexist_workshop_variant": {
                            "is_language_pack": mod["coexist_workshop_variant"].get("is_language_pack"),
                            "language_pack_owner_result": mod["coexist_workshop_variant"].get("language_pack_owner_result"),
                        }
                    }
                    if isinstance(mod.get("coexist_workshop_variant"), dict)
                    else {}
                ),
            }
            for mod in context_mods
            if str(mod.get("package_id") or "").strip()
        }
        result["disabled_mods"] = {
            str(mod.get("path_hash") or "").strip(): {
                "is_language_pack": mod.get("is_language_pack"),
                "replacement": mod.get("replacement"),
                "multiplayer_compat": mod.get("multiplayer_compat"),
            }
            for mod in disabled_mods
            if str(mod.get("path_hash") or "").strip()
        }
        result["interlocks"] = interlock_map
        _log_startup_perf("get_mod_list_enrichment", "result_ready", perf_start_at, mods=len(result["mods"]))
        return result

    @log_api_call
    def get_startup_bootstrap(self):
        """启动首屏全局数据。旧 get_initial_data 保持兼容，新启动流优先使用本接口。"""
        perf_start_at = time.perf_counter()
        payload = self._get_startup_base_payload(include_upgrade_context=True)
        _log_startup_perf("get_startup_bootstrap", "result_ready", perf_start_at)
        return ApiResponse.success(payload)

    @log_api_call
    def get_mod_list_core(self):
        """启动和扫描完成后的列表核心数据，不包含可后台补齐的展示标记。"""
        payload = self._read_mod_list_core_payload("get_mod_list_core")
        if payload.get("context_healthy"):
            self._reset_upgrade_context()
        return ApiResponse.success(payload)

    @log_api_call
    def get_mod_list_enrichment(self):
        """后台补齐列表 badge、问题提示、替代版本和联锁等展示数据。"""
        return ApiResponse.success(self._build_mod_list_enrichment_payload())

    @log_api_call
    def startup_warm_auxiliary_data(self):
        """首屏和扫描之后再排队的辅助缓存预热。"""
        started = self._start_startup_warmup()
        return ApiResponse.success({"started": started})

    @log_api_call
    def get_initial_data(self):
        """
        前端启动时调用，一次性获取所有必要数据。
        后续将逐步迁移到 get_startup_bootstrap + get_mod_list_core + get_mod_list_enrichment；
        当前接口保持旧行为不变，兼容非启动场景和旧调用方。
        """
        perf_start_at = time.perf_counter()
        user_themes = self._list_user_themes_safe()
        result = {
            "app_version": __version__,
            "build_mode": __build__,
            "runtime_mode": self._runtime_mode,
            "settings": self._settings_payload(), # 转为字典发给前端，密钥只返回保存状态。
            "asset_port": self.file_mgr.get_port(),
            "remote_image_cache": self.file_mgr.get_remote_cache_stats(),
            "context_healthy": False, 
            "health_report": {},
            "all_mods": [],  # 返回过滤后的列表
            "disabled_mods": [],
            "groups": [],
            "active_load_order": [],
            "active_load_modify_time": 0,
            "active_load_version_token": {},
            "is_first_db_init": self.is_first_db_init,
            "active_context": self.active_context if self.active_context else None,
            "upgrade_context": self._upgrade_context_payload(),
            "runtime_session": self._get_runtime_session_data(),
            "user_themes": user_themes,
            "multiplayer_compatibility_state": {},
        }
        _log_startup_perf("get_initial_data", "base_payload_ready", perf_start_at, user_themes=len(user_themes or []))
        if not self.active_context or not self.active_context.is_healthy:
            _log_startup_perf("get_initial_data", "early_return_unhealthy_context", perf_start_at)
            return ApiResponse.success(result)
        
        # 2. 获取当前环境的 Mod 数据 (包含用户自定义数据), 并排除缺失的 Mod
        # 传入 None 让 DAO 自动读取 settings.current_profile_id
        # DAO 内部会自动处理：
        #   - 过滤掉非当前 Local 目录的 Mod
        #   - 过滤掉未启用 Workshop 环境下的 Workshop Mod
        #   - 执行 "Local 覆盖 Workshop" 的遮蔽策略
        context_mods = ModDAO.get_profile_mods(self.active_context)
        disabled_mods = ModDAO.get_profile_disabled_mods(self.active_context)
        _log_startup_perf(
            "get_initial_data",
            "mods_loaded",
            perf_start_at,
            active=len(context_mods or []),
            disabled=len(disabled_mods or []),
        )
        # 3. 获取所有分组数据 (结构化)
        # 传入当前的 assets 列表 ID，用于过滤掉分组中存在但当前环境下不可见的 Mod
        current_assets_ids = [m['package_id'] for m in context_mods]
        all_groups = GroupDAO.get_groups_structured_by_mod_ids(current_assets_ids)
        # 4. 获取当前激活的加载顺序
        active_load_order = self.load_order_mgr.read_active_mods() if self.load_order_mgr else {'active_mods': [], 'modify_time': 0}
        inactive_mods_order = self.active_context.inactive_mods_order if getattr(self.active_context, 'inactive_mods_order', []) else []
        temp_mods_order = self.active_context.temp_mods_order if getattr(self.active_context, 'temp_mods_order', []) else []
        
        replacements = self.workshop_db_mgr.get_replacements()
        replacements_map = {r['old_workshop_id']: r for r in replacements}
        
        dlc_parser = DLCParser(self.active_context.game_dlc_path, current_language_code=settings.config.language)
        rule_mgr = self.sorter.rule_mgr if (self.sorter and self.sorter.rule_mgr) else None
        current_version = self.active_context.game_version[:3]
        
        # 新增：提取所有联锁组并做映射
        interlocks = list(ModInterlock.select().dicts())
        interlock_map = {i['id']: i['chain'] for i in interlocks}
        _log_startup_perf(
            "get_initial_data",
            "metadata_loaded",
            perf_start_at,
            groups=len(all_groups or []),
            replacements=len(replacements or []),
            interlocks=len(interlocks or []),
            active_order=len(active_load_order.get('active_mods', []) if isinstance(active_load_order, dict) else []),
        )
        
        # 5. 数据加工：先注入翻译和生效规则，再统一计算语言包归属
        for mod in context_mods:
            # 翻译注入, 传入当前语言，Parser 内部会查找缓存
            if dlc_parser: dlc_parser.translate_record(mod, settings.config.language)
        _attach_effective_rules_to_mod_instances(context_mods, rule_mgr)
        language_pack_owner_map = resolve_language_pack_ownership_for_mods(
            context_mods,
            user_mod_rules=(rule_mgr.user_mod_rules if rule_mgr else {}),
        )
        _log_startup_perf("get_initial_data", "rules_and_language_owner_ready", perf_start_at)
        _attach_language_pack_ownership_to_mod_instances(context_mods, language_pack_owner_map)
        for mod in context_mods:
            if mod['workshop_id'] and  mod['workshop_id'] in replacements_map:
                mod['replacement'] = replacements_map[mod['workshop_id']]
            else:
                mod['replacement'] = None
        for mod in disabled_mods:
            if dlc_parser:
                dlc_parser.translate_record(mod, settings.config.language)
            if mod['workshop_id'] and mod['workshop_id'] in replacements_map:
                mod['replacement'] = replacements_map[mod['workshop_id']]
            else:
                mod['replacement'] = None

        active_ids_for_compat = active_load_order.get("active_mods", []) if isinstance(active_load_order, dict) else []
        result["multiplayer_compatibility_state"] = self.multiplayer_compat_mgr.enrich_mods(
            [*context_mods, *disabled_mods],
            active_ids_for_compat,
        )
        _log_startup_perf(
            "get_initial_data",
            "compatibility_ready",
            perf_start_at,
            active_ids=len(active_ids_for_compat or []),
        )
        
        
        result.update({
            "all_mods": context_mods,  # 返回过滤后的列表
            "disabled_mods": disabled_mods,
            "groups": all_groups,
            "interlocks": interlock_map,
            "active_load_order": active_load_order.get('active_mods', []),
            "inactive_load_order": inactive_mods_order,
            "temp_load_order": temp_mods_order,
            "active_load_modify_time": active_load_order.get('modify_time', 0),
            "active_load_version_token": active_load_order.get('version_token', {}),
        })
        
        self._reset_upgrade_context()
        if self.active_context.is_healthy and context_mods: 
            self.is_first_db_init = False   # 标记数据库已初始化
        _log_startup_perf(
            "get_initial_data",
            "result_ready",
            perf_start_at,
            active=len(context_mods or []),
            disabled=len(disabled_mods or []),
        )
        
        return ApiResponse.success(result)
    
    def _upgrade_context_payload(self) -> dict[str, Any]:
        payload = self._upgrade_context.copy()
        payload["messages"] = [_localized_message_payload(message) for message in self._upgrade_context.get("messages", [])]
        return payload

    def _reset_upgrade_context(self):
        """重置升级上下文，确保信息只在启动后下发一次"""
        self._upgrade_context = {
            "version_changed": False,
            "old_version": __version__,
            "new_version": __version__,
            "actions_taken": [],
            "pending_actions": [],
            "messages": []
        }

    def _start_tracked_main_db_task(self, task_name: str, target, *args) -> bool:
        """
        启动一个会触碰主库的后台线程，并在结束时主动关闭该线程的 SQLite 连接。
        """
        if self._db_maintenance_requested.is_set():
            logger.info("数据库维护中，跳过后台主库任务: %s", task_name)
            return False

        task_key = f"{task_name}:{uuid.uuid4().hex[:8]}"
        done_event = threading.Event()
        with self._db_background_task_lock:
            self._db_background_tasks[task_key] = done_event

        def runner():
            try:
                target(*args)
            finally:
                try:
                    if not db.is_closed():
                        db.close()
                except Exception:
                    logger.debug("后台主库任务关闭线程连接失败: %s", task_key, exc_info=True)
                done_event.set()
                with self._db_background_task_lock:
                    self._db_background_tasks.pop(task_key, None)

        threading.Thread(
            target=runner,
            daemon=True,
            name=f"DbTask-{task_name[:20]}",
        ).start()
        return True

    def _wait_for_tracked_main_db_tasks_idle(self, timeout: float = 10.0, poll_interval: float = 0.1) -> bool:
        """等待所有已登记的主库后台线程结束。"""
        deadline = time.time() + max(0.1, timeout)
        while time.time() < deadline:
            with self._db_background_task_lock:
                pending = list(self._db_background_tasks.keys())
            if not pending:
                return True
            time.sleep(min(poll_interval, max(0.01, deadline - time.time())))

        with self._db_background_task_lock:
            pending = list(self._db_background_tasks.keys())
        if pending:
            logger.warning("数据库维护前仍有后台主库任务未结束: %s", pending)
        return not pending

    def _finish_database_maintenance(self):
        """结束数据库维护窗口，允许后台数据库任务重新启动。"""
        self._db_maintenance_requested.clear()
    
    def _prepare_database_maintenance(self, timeout: float = 12.0):
        """
        在重置/修复数据库前，先停止会持有 SQLite 连接的后台任务。
        """
        deadline = time.time() + max(1.0, timeout)
        self._db_maintenance_requested.set()

        if self.scanner and self.scanner.is_scanning:
            logger.warning("数据库维护前检测到扫描任务仍在运行，准备中止并等待释放连接")
            self.scanner.stop_scan()

        if self.texture_mgr:
            active_analysis_tasks = self.texture_mgr.cancel_all_analysis_tasks()
            if active_analysis_tasks:
                logger.warning("数据库维护前取消贴图分析任务: %s", active_analysis_tasks)

        remaining = max(0.1, deadline - time.time())
        if self.scanner and not self.scanner.wait_until_idle(timeout=remaining):
            return False, tr("api.database.scan_busy", "当前有扫描任务正在运行，请稍后再试。")

        remaining = max(0.1, deadline - time.time())
        if self.texture_mgr and not self.texture_mgr.wait_for_analysis_idle(timeout=remaining):
            return False, tr("api.database.texture_busy", "当前有贴图任务正在运行，请稍后再试。")

        remaining = max(0.1, deadline - time.time())
        if not self._wait_for_tracked_main_db_tasks_idle(timeout=remaining):
            return False, tr("api.database.background_busy", "当前仍有后台数据库刷新任务在运行，请稍后再试。")

        return True, ""

    def _close_database_for_maintenance(self):
        """
        在数据库维护前主动关闭连接并释放文件句柄。
        原因：Windows 下 SQLite 文件切换、删除、重命名对句柄占用非常敏感。
        """
        try:
            close_db()
        except Exception:
            logger.warning("数据库维护前关闭连接失败", exc_info=True)
        gc.collect()
        time.sleep(0.5)

    def _restart_application(self, delay_seconds: float = 1.0):
        """
        延迟重启当前应用实例，确保 API 响应先返回给前端。
        """
        def worker():
            time.sleep(max(0.1, delay_seconds))
            try:
                self.cleanup()
            except Exception:
                logger.warning("重启前清理资源失败", exc_info=True)

            try:
                launch_new_application()
                logger.info("数据库修复完成，已拉起新实例，当前进程准备退出。")
            except Exception:
                logger.error("重启应用失败", exc_info=True)
                return

            os._exit(0)

        threading.Thread(target=worker, daemon=True, name="RestartAfterDbRepair").start()

    @log_api_call
    def reset_database(self):
        """
        重置数据库：强制关闭连接，删除文件，重建。
        """
        if not self._db_maintenance_lock.acquire(blocking=False):
            return ApiResponse.warning(tr("api.database.maintenance_busy", "当前正在处理数据库操作，请稍后再试。"))
        try:
            ready, reason = self._prepare_database_maintenance()
            if not ready: return ApiResponse.warning(reason)
            self._close_database_for_maintenance()

            # 清理修复残留，避免重置后下次启动又应用旧的修复候选库。
            db_path = str(DATA_DIR / 'mod_manager.db')
            _cleanup_repair_artifacts(db_path, keep_failed_source=False)

            # 先尽量物理删除整库；删除失败时再回退到 clear_db，避免因为偶发占用直接整次失败。
            delete_error = None
            try:
                _remove_file_with_retry(db_path, retries=5, delay=0.4)
                _cleanup_database_sidecars(db_path)
            except Exception as e:
                delete_error = e
                logger.warning("主库物理删除失败，准备回退到逻辑清库: %s", e, exc_info=True)

            if os.path.exists(db_path):
                result = clear_db()
                if not result: return ApiResponse.error(tr("api.database.reset_close_busy", "重置失败，请关闭相关操作后重试。"))
                self._close_database_for_maintenance()
            elif delete_error:
                logger.warning("主库已删除，但删除阶段存在告警: %s", delete_error)

            self.is_first_db_init = True
            init_ok = init_db(db_path)
            if not init_ok: return ApiResponse.error(tr("api.database.reset_recreate_failed", "重置失败，数据库无法重新创建。"))
            # 物理删库和逻辑清库都走同一套最小启动数据补齐，避免两条路径重置结果不一致。
            ensure_minimum_startup_data(db.connection())
            # 重置会清空所有环境记录，当前进程必须立即回退到 default 并重建上下文，
            # 否则内存里仍可能挂着已被删除的旧 profile manager / context。
            self._bootstrap_context('default')
            
            return ApiResponse.success({"message": str(tr("api.database.reset_done", "数据库已重置。"))}, message=tr("api.database.reset_done", "数据库已重置。"))
        except Exception as e:
            logger.error("重置数据库失败。", exc_info=True)
            return ApiResponse.error(
                "重置数据库失败",
                code="DATABASE.RESET_FAILED",
                detail=e,
                user_message=tr("api.database.reset_failed", "重置数据库失败。请关闭正在占用数据文件的操作后重试。"),
            )
        finally:
            self._finish_database_maintenance()
            self._db_maintenance_lock.release()

    @log_api_call
    def repair_database(self):
        """
        主动触发数据库修复：离线生成并校验候选库，成功后仅提示前端可重启切换。
        """
        if not self._db_maintenance_lock.acquire(blocking=False):
            return ApiResponse.warning(tr("api.database.maintenance_busy", "当前正在处理数据库操作，请稍后再试。"))
        try:
            ready, reason = self._prepare_database_maintenance()
            if not ready: return ApiResponse.warning(reason)
            db_path = str(DATA_DIR / 'mod_manager.db')
            result = prepare_manual_database_repair(db_path)
            if not result: return ApiResponse.error(tr("api.database.repair_failed_retry", "修复失败，请稍后重试。"))
            if result.get("initialized"):
                self.is_first_db_init = True
                return ApiResponse.success({
                    "message": str(tr("api.database.recreated_missing", "未找到本地数据库，已为你重新创建。")),
                    "restart_required": False,
                    "initialized": True,
                }, message=tr("api.database.recreated_missing", "未找到本地数据库，已为你重新创建。"))
            if not result.get("restart_required"):
                return ApiResponse.error(tr("api.database.repair_failed_retry", "修复失败，请稍后重试。"))
            return ApiResponse.success({
                "message": str(tr("api.database.repair_done_restart", "修复已完成，重启软件后生效。")),
                "restart_required": True,
            }, message=tr("api.database.repair_done_restart", "修复已完成，重启软件后生效。"))
        except Exception as e:
            logger.error("修复数据库失败。", exc_info=True)
            return ApiResponse.error(
                "修复数据库失败",
                code="DATABASE.REPAIR_FAILED",
                detail=e,
                user_message=tr("api.database.repair_failed", "修复数据库失败。请检查数据库文件权限和磁盘空间。"),
            )
        finally:
            self._finish_database_maintenance()
            self._db_maintenance_lock.release()

    @log_api_call
    def restart_application(self):
        """
        主动重启应用。
        用途：手动修复准备完成后，由前端在用户确认后触发重启，不再在后端静默自动重启。
        """
        ready, reason = self._prepare_database_maintenance(timeout=15.0)
        if not ready:
            self._finish_database_maintenance()
            return ApiResponse.warning(reason)
        self._restart_application()
        return ApiResponse.success({"restarting": True}, message=tr("api.database.restarting", "软件即将重启。"))
    
    @log_api_call
    def perform_database_cleanup(self):
        """手动触发：清理无效的 UserModData、GroupMod 和 ModAsset"""
        try:
            # 1. 清理文件已不存在的 ModAsset
            ws_map = self.steam_mgr.workshop_merged_data()
            subscribed_workshop_ids = [wid for wid, data in ws_map.items() if data.get("is_subscribed")]
            ModMaintenanceDAO.find_missing_mods(delete=True, subscribed_workshop_ids=subscribed_workshop_ids)
            # 2. 清理孤立的用户数据和分组关联
            ModMaintenanceDAO.clean_orphaned_data()
            return ApiResponse.success(message=tr("api.database.cleanup_done", "数据库清理完成"))
        except Exception as e:
            return ApiResponse.error(
                "数据库清理失败",
                code="DATABASE.CLEANUP_FAILED",
                detail=e,
                user_message=tr("api.database.cleanup_failed", "数据库清理失败。请关闭正在占用数据文件的程序后重试。"),
            )
    
    
    # =========================================================================
    #  2. 设置与路径 (Settings & Paths)
    # =========================================================================
    @log_api_call
    def auto_detect_paths(self, update_config: bool = True):
        """自动检测游戏路径"""
        result = self.game_mgr.auto_detect_paths()
        steam_path = self.steam_mgr.get_steam_path()
        if not result: return ApiResponse.error(tr("api.paths.auto_detect_failed", "无法自动检测到游戏路径，请手动设置！"))
        result['steam_path'] = steam_path or ''
        if update_config:   # 仅当请求时更新配置
            settings.update_from_dict(result)
        # 如果检测到了安装路径，自动更新设置
        if result.get('game_install_path'):
            return ApiResponse.success({"paths": result})
        return ApiResponse.warning(tr("api.paths.auto_detect_partial", "仅检测到部分路径，请手动设置！"), {"paths": result})

    @log_api_call
    def get_default_external_paths(self):
        """获取外部依赖页相关路径的默认值。"""
        default_paths = settings.get_default_external_paths()
        return ApiResponse.success({"paths": default_paths})

    @log_api_call
    def save_setting(self, key: str, value: Any):
        """保存单个设置项"""
        return self.save_all_settings({key: value})

    @log_api_call
    def settings_reveal_secret(self, secret_key: str):
        """读取一项已保存密钥；前端只在用户进入密钥输入框时调用。"""
        try:
            value = settings.reveal_secret(secret_key)
            return ApiResponse.success({
                "key": secret_key,
                "value": value,
                "status": settings.get_secret_status().get(secret_key),
            })
        except Exception as e:
            logger.warning("读取已保存密钥失败: secret_key=%s", secret_key, exc_info=True)
            return ApiResponse.error(
                "读取已保存密钥失败",
                code="SETTINGS.SECRET.REVEAL_FAILED",
                detail=e,
                context={"secret_key": secret_key},
                user_message=tr("api.settings.secret_reveal_failed", "无法读取已保存密钥。请确认本机安全存储可用后重试。"),
            )

    @log_api_call
    def settings_clear_secret(self, secret_key: str):
        """删除一项已保存密钥。"""
        try:
            settings.clear_secret(secret_key)
            return ApiResponse.success({
                "key": secret_key,
                "settings": self._settings_payload(),
            }, message=tr("api.settings.secret_cleared", "密钥已清除"))
        except Exception as e:
            logger.warning("清除已保存密钥失败: secret_key=%s", secret_key, exc_info=True)
            return ApiResponse.error(
                "清除已保存密钥失败",
                code="SETTINGS.SECRET.CLEAR_FAILED",
                detail=e,
                context={"secret_key": secret_key},
                user_message=tr("api.settings.secret_clear_failed", "无法删除已保存密钥。请确认本机安全存储可用后重试。"),
            )

    @log_api_call
    def save_all_settings(self, settings_obj: dict):
        """
        保存所有设置 (前端设置面板保存时调用)
        自动分流
        1. 识别环境字段 -> 更新 DB -> 重建 Context
        2. 识别全局字段 -> 更新 settings.config -> 保存 JSON
        """
        started_at = time.perf_counter()
        logger.debug("[SettingsSave] stage=started")
        try:
            def _to_plain(value):
                if is_dataclass(value) and not isinstance(value, type):
                    return asdict(value)
                return value

            def _profile_value_changed(profile, key: str, value: Any) -> bool:
                current_value = getattr(profile, key, None)
                if key in {"game_install_path", "user_data_path"}:
                    return normalize_path_for_compare(value) != normalize_path_for_compare(current_value)
                return _to_plain(current_value) != _to_plain(value)

            profile_data = {}
            global_data = {}
            changed_keys_marker = settings_obj.get("_changed_keys") if isinstance(settings_obj, dict) else None
            changed_keys = None
            if isinstance(changed_keys_marker, (list, tuple, set)):
                # 设置页可能同时提交表单上下文；只处理明确声明过的实际修改字段。
                changed_keys = {str(key or "").strip() for key in changed_keys_marker if str(key or "").strip()}
            requested_profile_id = str(settings_obj.get("_profile_id") or "").strip() if isinstance(settings_obj, dict) else ""
            # 这里的 PROFILE_KEYS 来自 ProfileManager 的定义
            profile_keys = self.profile_mgr.PROFILE_KEYS
            pid = self.active_context.profile_id if self.active_context else settings.config.current_profile_id
            pid = str(pid or "").strip()
            can_write_profile = bool(changed_keys is not None and requested_profile_id and requested_profile_id == pid)
            ignored_profile_keys = []
            # 批量更新
            for k, v in settings_obj.items():
                if k == "_clear_secret_keys":
                    # 这是密钥操作元数据，由 SettingsManager 消费，不能写入普通配置。
                    global_data[k] = v
                    continue
                if k in {"_changed_keys", "_profile_id"}:
                    continue
                if changed_keys is not None and k not in changed_keys:
                    continue
                # 如果修改的是核心路径，同步到当前环境
                if k in profile_keys:
                    if not can_write_profile:
                        ignored_profile_keys.append(k)
                        continue
                    profile_data[k] = v
                else:
                    # 只有 AppConfig 里定义的字段才进全局配置（过滤掉冗余的 UI 状态）
                    if hasattr(settings.config, k):
                        global_data[k] = v
            if ignored_profile_keys:
                logger.warning(
                    "忽略缺少明确目标环境的设置页环境字段写入: requested_profile_id=%s, active_profile_id=%s, keys=%s",
                    requested_profile_id,
                    pid,
                    sorted(set(ignored_profile_keys)),
                )
            env_changed = False
            
            # A. 处理环境数据
            if profile_data:
                profile_id = pid
                changed_profile_data = dict(profile_data)
                current_profile = None
                if hasattr(self.profile_mgr, "get_profile"):
                    current_profile = self.profile_mgr.get_profile(profile_id)
                    changed_profile_data = {
                        key: value
                        for key, value in profile_data.items()
                        if _profile_value_changed(current_profile, key, value)
                    }
                if changed_profile_data:
                    logger.info(
                        "设置页写入环境字段: profile_id=%s, keys=%s, before_user_data_path=%s, requested_user_data_path=%s",
                        profile_id,
                        sorted(changed_profile_data.keys()),
                        getattr(current_profile, "user_data_path", ""),
                        changed_profile_data.get("user_data_path", ""),
                    )
                    self.profile_mgr.update_profile(profile_id, changed_profile_data)
                    # 只有会进入 ProfileContext 的字段变化才需要重建管理器；名称、描述等元信息不触发重装。
                    env_changed = any(key not in {"name", "description", "last_played_time"} for key in changed_profile_data)
            # B. 处理全局设置数据
            if global_data:
                before_state = asdict(settings.config)
                normalization_warnings = settings.update_from_dict(global_data)  # recursive_update 批量更新
                after_state = asdict(settings.config)
                changed_global_keys = self._changed_settings_keys(before_state, after_state, global_data)
            else:
                normalization_warnings = []
                changed_global_keys = set()
            logger.debug("[SettingsSave] stage=persisted elapsed_ms=%.2f changed_keys=%s env_changed=%s",
                         (time.perf_counter() - started_at) * 1000, sorted(changed_global_keys), env_changed)
            hosts_keys = ("hosts", "github_hosts_enabled", "hosts_sources", "write_to_system_hosts")
            allow_hosts_elevation = "network" in changed_global_keys and any(
                before_state["network"].get(key) != after_state["network"].get(key) for key in hosts_keys
            )
            self._refresh_runtime_after_settings_change(changed_global_keys, env_changed=env_changed, profile_id=pid,
                                                        allow_system_hosts_elevation=allow_hosts_elevation)
            logger.debug("[SettingsSave] stage=runtime_applied elapsed_ms=%.2f network_changed=%s",
                         (time.perf_counter() - started_at) * 1000, "network" in changed_global_keys)
            if normalization_warnings:
                localized_warnings = [self._localized_settings_warning(item) for item in normalization_warnings]
                message = localized_warnings[0] if len(localized_warnings) == 1 else "\n".join(str(item) for item in localized_warnings)
                EventBus.send_toast(message, type="warning", duration=5000)

            return ApiResponse.success({
                "settings": self._settings_payload(),
                "active_context": self.active_context # 这里的 serialize_data 会自动调用 to_dict
            }, message=tr("api.settings.save_done", "配置保存成功"))
            
        except Exception as e:
            logger.error("保存全局设置失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "保存全局设置失败",
                code="SETTINGS.SAVE_FAILED",
                detail=e,
                user_message=tr("api.settings.save_failed", "保存设置失败。请检查配置内容、路径权限和配置文件是否可写。"),
            )

    @log_api_call
    def theme_list_user(self):
        """读取用户自定义主题；内置主题由前端只读资源提供。"""
        try:
            return ApiResponse.success({"themes": self._theme_store.list_user_themes()})
        except Exception as e:
            logger.error("读取用户主题失败: %s", e, exc_info=True)
            return ApiResponse.error("读取用户主题失败", code="THEME.USER.LOAD_FAILED", detail=e, user_message=tr("api.theme.load_failed", "读取用户主题失败。请检查主题文件是否可访问。"))

    @log_api_call
    def theme_save_user(self, theme: dict):
        """新增或覆盖用户自定义主题。"""
        try:
            saved_theme = self._theme_store.save_user_theme(theme)
            return ApiResponse.success({"theme": saved_theme}, message=tr("api.theme.saved", "主题已保存"))
        except Exception as e:
            logger.error("保存用户主题失败: %s", e, exc_info=True)
            return ApiResponse.error("保存用户主题失败", code="THEME.USER.SAVE_FAILED", detail=e, user_message=tr("api.theme.save_failed", "保存用户主题失败。请检查主题内容和文件写入权限。"))

    @log_api_call
    def theme_delete_user(self, theme_id: str):
        """删除用户自定义主题。"""
        try:
            deleted = self._theme_store.delete_user_theme(theme_id)
            return ApiResponse.success({"deleted": deleted}, message=tr("api.theme.deleted", "主题已删除") if deleted else tr("api.theme.not_found", "主题不存在"))
        except Exception as e:
            logger.error("删除用户主题失败: theme_id=%s 错误=%s", theme_id, e, exc_info=True)
            return ApiResponse.error("删除用户主题失败", code="THEME.USER.DELETE_FAILED", detail=e, context={"theme_id": theme_id}, user_message=tr("api.theme.delete_failed", "删除用户主题失败。请检查主题文件是否被占用或无权限删除。"))

    @log_api_call
    def get_remote_image_cache_stats(self):
        """获取网络图片缓存统计。"""
        return ApiResponse.success(self.file_mgr.get_remote_cache_stats(force=True))

    @log_api_call
    def clear_remote_image_cache(self):
        """清空网络图片缓存。"""
        cleared_stats = self.file_mgr.clear_remote_cache()
        return ApiResponse.success({
            "cleared": cleared_stats,
            "current": self.file_mgr.get_remote_cache_stats(force=True),
        }, message=tr("api.cache.remote_images_cleared", "网络图片缓存已清空"))

    @log_api_call
    def data_bundle_get_schema(self):
        """获取统一导入导出模块定义与环境清单。"""
        try:
            return ApiResponse.success(self.data_bundle_mgr.get_schema())
        except Exception as e:
            return ApiResponse.error("读取数据包配置失败", code="DATA_BUNDLE.SCHEMA_FAILED", detail=e, user_message=tr("api.data_bundle.schema_failed", "读取数据包配置失败。请检查软件数据目录是否可访问。"))

    @log_api_call
    def data_bundle_inspect(self, bundle_path: str):
        """读取数据包摘要，供前端在导入前展示确认信息。"""
        try:
            return ApiResponse.success(self.data_bundle_mgr.inspect_bundle(bundle_path))
        except Exception as e:
            return ApiResponse.error("读取数据包摘要失败", code="DATA_BUNDLE.INSPECT_FAILED", detail=e, context={"bundle_path": bundle_path}, user_message=tr("api.data_bundle.inspect_failed", "读取数据包摘要失败。请确认文件存在、格式正确且未被其它程序占用。"))

    @log_api_call
    def data_bundle_export(self, payload: dict | None = None):
        """导出统一软件数据包。"""
        payload = payload or {}
        try:
            module_keys = list(payload.get("module_keys") or [])
            profile_ids = list(payload.get("profile_ids") or [])
            preset = str(payload.get("preset") or "custom").strip() or "custom"
            dynamic_rule_ids = payload.get("dynamic_rule_ids")
            suggested_name = str(payload.get("filename") or "").strip()
            if not suggested_name:
                if preset == "rules":
                    suggested_name = f"RimCrow_Rules_{datetime.now().strftime('%Y%m%d')}{DataBundleManager.FILE_EXTENSION}"
                else:
                    suggested_name = f"RimCrow_Data_{datetime.now().strftime('%Y%m%d')}{DataBundleManager.FILE_EXTENSION}"
            suggested_name = _ensure_bundle_filename_extension(
                suggested_name,
                DataBundleManager.FILE_EXTENSION,
                [DataBundleManager.FILE_EXTENSION],
            )

            target_path = file_mgr.save_file_dialog(
                initial_dir=str(DATA_DIR),
                default_filename=suggested_name,
                file_types=(
                    _build_dialog_file_type_label(
                        'RimCrow Data Package',
                        [DataBundleManager.FILE_EXTENSION],
                    ),
                ),
            )
            if not target_path: return ApiResponse.warning(tr("api.common.cancelled", "已取消"))
            target_path = _ensure_bundle_filename_extension(target_path, DataBundleManager.FILE_EXTENSION, [DataBundleManager.FILE_EXTENSION])

            export_result = self.data_bundle_mgr.write_bundle(
                target_path=target_path,
                module_keys=module_keys,
                profile_ids=profile_ids,
                preset=preset,
                dynamic_rule_ids=dynamic_rule_ids,
            )
            return ApiResponse.success(export_result, message=tr("api.data_bundle.export_done", "导出成功"))
        except Exception as e:
            logger.error("导出数据包失败: %s", e, exc_info=True)
            return ApiResponse.error("导出数据包失败", code="DATA_BUNDLE.EXPORT_FAILED", detail=e, user_message=tr("api.data_bundle.export_failed", "导出数据包失败。请检查目标目录权限、磁盘空间和所选数据模块状态。"))

    @log_api_call
    def data_bundle_import(self, bundle_path: str, payload: dict | None = None):
        """导入统一软件数据包。"""
        payload = payload or {}
        maintenance_lock = getattr(self, "_db_maintenance_lock", None)
        if maintenance_lock and not maintenance_lock.acquire(blocking=False):
            return ApiResponse.warning(tr("api.database.maintenance_busy", "当前正在处理数据库操作，请稍后再试。"))
        try:
            if maintenance_lock:
                ready, reason = self._prepare_database_maintenance()
                if not ready:
                    return ApiResponse.warning(reason)
            before_settings = asdict(settings.config)
            module_keys = payload.get("module_keys")
            default_profile_mode = str(payload.get("default_profile_mode") or "clone").strip().lower() or "clone"
            profile_import_plan = payload.get("profile_import_plan")
            import_result = self.data_bundle_mgr.import_bundle(
                bundle_path,
                module_keys=module_keys,
                default_profile_mode=default_profile_mode,
                profile_import_plan=profile_import_plan,
            )

            after_settings = asdict(settings.config)
            changed_global_keys = self._changed_settings_keys(before_settings, after_settings, after_settings.keys())
            self._refresh_runtime_after_settings_change(changed_global_keys, import_result=import_result)

            response_data = {
                "result": import_result,
                "settings": self._settings_payload(),
                "active_context": self.active_context,
            }
            message = tr("api.data_bundle.import_done", "导入成功")
            if import_result.get("warnings"):
                message = tr("api.data_bundle.import_done_with_warnings", "导入完成，附带 {count} 条提示", {"count": len(import_result["warnings"])})
            return ApiResponse.success(response_data, message=message)
        except Exception as e:
            logger.error("导入数据包失败: bundle_path=%s 错误=%s", bundle_path, e, exc_info=True)
            return ApiResponse.error("导入数据包失败", code="DATA_BUNDLE.IMPORT_FAILED", detail=e, context={"bundle_path": bundle_path}, user_message=tr("api.data_bundle.import_failed", "导入数据包失败。请确认文件完整、格式正确，并检查目标目录权限。"))
        finally:
            if maintenance_lock:
                self._finish_database_maintenance()
                maintenance_lock.release()

    @log_api_call
    def mod_package_get_schema(self):
        """获取环境/模组打包所需的导入导出基础配置。"""
        try:
            return ApiResponse.success(self.mod_package_mgr.get_schema())
        except Exception as e:
            return ApiResponse.error("读取模组包配置失败", code="MOD_PACKAGE.SCHEMA_FAILED", detail=e, user_message=tr("api.mod_package.schema_failed", "读取模组包配置失败。请检查当前环境和软件数据目录是否可访问。"))

    @log_api_call
    def mod_package_prepare_import(self, bundle_path: str, payload: dict | None = None):
        """预检模组包导入冲突。"""
        try:
            return ApiResponse.success(self.mod_package_mgr.prepare_import(bundle_path, payload or {}))
        except Exception as e:
            return ApiResponse.error("预检模组包失败", code="MOD_PACKAGE.PREPARE_IMPORT_FAILED", detail=e, context={"bundle_path": bundle_path}, user_message=tr("api.mod_package.prepare_import_failed", "预检模组包失败。请确认文件完整、格式正确且未被其它程序占用。"))

    @log_api_call
    def mod_package_export(self, payload: dict | None = None):
        """导出模组实体包。"""
        payload = payload or {}
        try:
            suggested_name = str(payload.get("filename") or "").strip() or f"RimCrow_Mods_{datetime.now().strftime('%Y%m%d')}{self.mod_package_mgr.FILE_EXTENSION}"
            suggested_name = _ensure_bundle_filename_extension(
                suggested_name,
                self.mod_package_mgr.FILE_EXTENSION,
                [self.mod_package_mgr.FILE_EXTENSION],
            )
            target_path = file_mgr.save_file_dialog(
                initial_dir=str(DATA_DIR),
                default_filename=suggested_name,
                file_types=(
                    _build_dialog_file_type_label(
                        'RimCrow Mod Package',
                        [self.mod_package_mgr.FILE_EXTENSION],
                    ),
                ),
            )
            if not target_path:
                return ApiResponse.warning(tr("api.common.cancelled", "已取消"))
            target_path = _ensure_bundle_filename_extension(target_path, self.mod_package_mgr.FILE_EXTENSION, [self.mod_package_mgr.FILE_EXTENSION])
            task_id = self.mod_package_mgr.start_export_task(target_path, payload)
            return ApiResponse.success({"task_id": task_id, "target_path": target_path}, message=tr("api.mod_package.export_started", "导出任务已启动"))
        except Exception as e:
            logger.error("导出模组包失败: %s", e, exc_info=True)
            return ApiResponse.error("导出模组包失败", code="MOD_PACKAGE.EXPORT_FAILED", detail=e, user_message=tr("api.mod_package.export_failed", "导出模组包失败。请检查目标目录权限、磁盘空间和待导出模组文件状态。"))

    @log_api_call
    def mod_package_get_profile_summary(self, profile_id: str):
        """读取指定环境的导出统计。"""
        try:
            return ApiResponse.success(self.mod_package_mgr.get_profile_export_summary(profile_id))
        except Exception as e:
            return ApiResponse.error("读取环境导出统计失败", code="MOD_PACKAGE.PROFILE_SUMMARY_FAILED", detail=e, context={"profile_id": profile_id}, user_message=tr("api.mod_package.profile_summary_failed", "读取环境导出统计失败。请确认环境仍存在且路径可访问。"))

    @log_api_call
    def mod_package_import(self, bundle_path: str, payload: dict | None = None):
        """启动模组包导入任务。"""
        try:
            normalized_payload = dict(payload or {})
            normalized_payload["current_profile_id"] = str(settings.config.current_profile_id or "").strip()
            normalized_payload["current_local_mods_path"] = getattr(self.active_context, "local_mods_path", "") if self.active_context else ""
            task_id = self.mod_package_mgr.start_import_task(bundle_path, normalized_payload)
            return ApiResponse.success({"task_id": task_id}, message=tr("api.mod_package.import_started", "导入任务已启动"))
        except Exception as e:
            logger.error("导入模组包失败: bundle_path=%s 错误=%s", bundle_path, e, exc_info=True)
            return ApiResponse.error("导入模组包失败", code="MOD_PACKAGE.IMPORT_FAILED", detail=e, context={"bundle_path": bundle_path}, user_message=tr("api.mod_package.import_failed", "导入模组包失败。请确认文件完整、目标目录可写且磁盘空间充足。"))
    
    @log_api_call
    def guide_mark_as_done(self, guide_key: str):
        """
        将指定的引导标记为已完成
        """
        try:
            # 使用 settings 管理器来安全地修改配置
            current_guides = dict(settings.config.completed_guides or {})
            current_guides[guide_key] = "done"
            settings.set('completed_guides', current_guides) # 这会自动触发保存
            return ApiResponse.success()
        except Exception as e:
            return ApiResponse.error("保存引导状态失败", code="GUIDE.MARK_DONE_FAILED", detail=e, context={"guide_key": guide_key}, user_message=tr("api.guide.mark_done_failed", "保存引导状态失败。请检查配置文件是否可写。"))

    @log_api_call
    def guide_reset_all(self):
        """
        重置所有引导状态
        """
        try:
            settings.set('completed_guides', {})
            return ApiResponse.success()
        except Exception as e:
            return ApiResponse.error("重置引导状态失败", code="GUIDE.RESET_FAILED", detail=e, user_message=tr("api.guide.reset_failed", "重置引导状态失败。请检查配置文件是否可写。"))

    # =========================================================================
    #  3. Mod 扫描与管理 (Scanning & Mods)
    # =========================================================================
    @log_api_call
    def scan_mods(self, specific_paths: List[str]|None = None, forced_update: bool = False, size_check_override: bool | None = None, size_check_paths: List[str]|None = None):
        """
        触发后台模组扫描。
        扫描完成后，Scanner 会回调当前环境的运行态收敛入口。
        立即返回状态，前端通过统一任务流和 `scan-complete` 事件获取更新。
        :param specific_paths: 可选，指定要扫描的路径列表。如果为空，则使用设置中的默认路径。
        :param forced_update: 可选，是否强制更新所有 Mod 的数据。默认 False。
        :param size_check_override: 可选，临时覆盖目录大小检测开关。
        :param size_check_paths: 可选，只对指定 Mod 路径强制计算目录大小。
        """
        try:
            paths_to_scan = []
            if specific_paths: paths_to_scan = specific_paths
            else:
                cfg = settings.config
                # 确保当前 Profile 已激活
                if not self.active_context:
                    self._bootstrap_context(settings.config.current_profile_id)
                
                if self.active_context:
                    # 1. DLC (Data 目录)
                    if os.path.exists(self.active_context.game_dlc_path):
                        paths_to_scan.append(self.active_context.game_dlc_path)
                    # 2. Local Mods (当前环境的 Mods 目录)
                    if os.path.exists(self.active_context.local_mods_path):
                        paths_to_scan.append(self.active_context.local_mods_path)
                    # 3. Self Mods (管理器的 Mods 目录)
                    if os.path.exists(cfg.self_mods_path):
                        self_path = Path(cfg.self_mods_path).resolve()
                        if (
                            (not self.active_context.local_mods_path or self_path != Path(self.active_context.local_mods_path).resolve())
                            and (not cfg.workshop_mods_path or self_path != Path(cfg.workshop_mods_path).resolve())
                        ):
                            paths_to_scan.append(cfg.self_mods_path)
                    # 4. Workshop Mods (公共工坊目录)
                    # 注意：库存扫描始终同步所有已配置域。
                    # use_workshop_mods / use_self_mods 只影响后续运行态冲突分析与链接部署，
                    # 不能影响数据库事实同步，否则工作区三库和缺失/更新状态会陈旧。
                    if os.path.exists(cfg.workshop_mods_path):
                        paths_to_scan.append(cfg.workshop_mods_path)
                    # 5. Tool Mods (工具模组目录)
                    if os.path.exists(str(TOOL_MODS_DIR)) and cfg.enable_tool_mods:
                        paths_to_scan.append(str(TOOL_MODS_DIR))
                else:
                    return ApiResponse.error(tr("api.mods.no_active_profile", "当前环境未激活，无法扫描 Mods"))
            if not paths_to_scan: return ApiResponse.error(tr("api.mods.no_scan_paths", "没有配置有效的扫描路径"))
            # 调用异步扫描
            # 后台执行异常由扫描器通过任务事件返回；线程池提交异常由本方法转换为 API 错误。
            # 1. 扫描所有路径入库
            # 2. 识别 Local vs Workshop 冲突
            # 3. 触发当前环境的运行态收敛回调（若仍是当前环境）
            if not self.scanner: return ApiResponse.error(tr("api.mods.scanner_not_ready", "扫描器未初始化"))
            is_full_scan = not specific_paths
            result = self.scanner.scan_paths_async(
                paths_to_scan,
                forced_update=forced_update,
                size_check_override=size_check_override,
                size_check_paths=size_check_paths,
                residue_scan_enabled=is_full_scan and bool(getattr(settings.config, "enable_mod_residue_scan", True)),
            )
        except Exception as e:
            logger.error("扫描模组失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "扫描模组失败",
                code="MODS.SCAN_FAILED",
                detail=e,
                context={"specific_paths": specific_paths, "forced_update": forced_update},
                user_message=tr("api.mods.scan_failed", "扫描模组失败。请检查游戏、工坊和本地 Mod 路径是否存在且可访问。"),
            )
        if isinstance(result, dict) and result.get("status") == "busy":
            return ApiResponse.warning(result.get("message") or tr("api.mods.scan_busy", "扫描已在进行中"), {"details": result})
        return ApiResponse.success({ "details": result }, tr("api.mods.scan_started", "后台扫描已启动"))
    
    @log_api_call
    def scan_conflicts_resolve(self, operations: List[Dict], force: bool = False):
        """
        处理扫描发现的冲突。
        operations: List[Dict]
        [
            { 'action': 'disable', 'target_path': '...', 'keep_id': '...' },
            { 'action': 'delete', 'target_path': '...' }
        ]
        """
        results = []
        try:
            for op in operations:
                action = op.get('action')
                path = op.get('target_path')
                path_hash = str(op.get('target_path_hash') or '').strip()
                keep_hash = op.get('keep_path_hash')
                if not path:
                    continue

                success = False
                msg = ""
                try:
                    if action == 'disable':
                        # 1. 执行物理与数据库禁用
                        success, msg = ModMaintenanceDAO.set_mod_disabled_status(path, disable=True)
                        # 2. 如果提供了保留项的 Hash，记录阴影路径
                        if success and keep_hash:
                            ModMaintenanceDAO.add_shadow_path(keep_hash, path)
                    elif action == 'delete':
                        if not path_hash:
                            msg = tr("api.mods.conflict_missing_target_hash", "缺少 target_path_hash，无法删除该副本")
                        else:
                            op_force = bool(op.get('force_delete', force))
                            res = ModMaintenanceDAO.delete_mods_physically([path_hash], force=op_force)
                            success = res['success_count'] > 0
                            if not success:
                                msg = res['errors'][0] if res['errors'] else tr("api.mods.conflict_no_deletable_record", "未找到可删除的模组记录")
                    else:
                        msg = tr("api.mods.conflict_unsupported_action", "不支持的操作类型：{action}", action=action)
                except Exception as op_error:
                    logger.warning(
                        "处理扫描冲突项失败: action=%s path=%s",
                        action,
                        path,
                        exc_info=True,
                        extra={
                            "error_code": "MODS.CONFLICT_RESOLVE_ITEM_FAILED",
                            "extra_context": {"action": action, "path": path},
                        },
                    )
                    msg = tr("api.mods.conflict_item_failed", "处理该项时出错")

                results.append({
                    'path': path,
                    'action': action,
                    'status': 'success' if success else 'error',
                    'msg': msg if not success else ''
                })

            success_count = sum(1 for item in results if item['status'] == 'success')
            error_items = [item for item in results if item['status'] != 'success']
            stats = {
                'total': len(results),
                'success_count': success_count,
                'error_count': len(error_items),
            }
            payload = {
                'results': results,
                'stats': stats,
                'failed_paths': [item['path'] for item in error_items]
            }

            if success_count == len(results):
                return ApiResponse.success(payload, tr("api.mods.conflict_resolved", "冲突处理完成"))
            if success_count == 0:
                first_error = error_items[0]['msg'] if error_items else tr("api.mods.conflict_no_operation", "没有可执行的操作")
                return ApiResponse.error(
                    "扫描冲突处理失败",
                    payload,
                    code="MODS.CONFLICT_RESOLVE_FAILED",
                    user_message=tr(
                        "errors.mods.conflict_resolve_failed_with_reason",
                        "扫描冲突处理失败：{reason}。请检查相关 Mod 文件是否仍存在，或稍后刷新后重试。",
                        reason=first_error,
                    ),
                )
            return ApiResponse.warning(
                tr("api.mods.conflict_resolve_partial_failed", "部分操作失败：{count} 项未处理成功，其余操作已应用。", count=len(error_items)),
                payload,
            )
        except Exception as e:
            return ApiResponse.error(
                "扫描冲突处理异常",
                code="MODS.CONFLICT_RESOLVE_EXCEPTION",
                detail=e,
                context={"operation_count": len(operations or [])},
                user_message=tr("errors.mods.conflict_resolve_failed", "扫描冲突处理失败。请刷新模组列表后重试。"),
            )
    
    @log_api_call
    def mods_delete(self, path_hashes: List[str]|str, force: bool = False, delete_files: bool = True):
        """
        批量删除 Mod 库存记录；默认同时删除物理文件。
        :param paths: 绝对路径列表
        """
        try:
            normalized_hashes = self._normalize_str_items(path_hashes)
            res = (
                ModMaintenanceDAO.delete_mods_physically(normalized_hashes, force=force)
                if delete_files
                else ModMaintenanceDAO.delete_mod_records(normalized_hashes)
            )
            res['force'] = bool(force)
            res['delete_files'] = bool(delete_files)
            return self._build_delete_response("Mod", len(normalized_hashes), res)
        except Exception as e:
            return ApiResponse.error(
                "删除 Mod 失败",
                code="MODS.DELETE_FAILED",
                detail=e,
                context={"path_hashes": path_hashes, "force": force, "delete_files": delete_files},
                user_message=tr("errors.mods.delete_failed", "删除 Mod 失败。请检查文件是否被占用、路径权限是否正常。"),
            )
    
    @log_api_call
    def mods_disable(self, path_hashes: List[str], disabled: bool = True):
        """
        禁用或启用指定 Mod。
        :param path_hashes: Mod 的 path_hash 列表
        :param disabled: 是否禁用 (True) 或启用 (False)
        """
        try:
            success_items = []
            failed_items = []
            for path_hash in path_hashes:
                # 1. 校验 path_hash 是否存在
                mod = ModAsset.get_or_none(ModAsset.path_hash == path_hash)
                if not mod:
                    failed_items.append({"path_hash": path_hash, "message": tr("api.mods.record_not_found", "未找到 Mod 记录")})
                    continue
                # 2. 执行禁用/启用操作
                success, message = ModMaintenanceDAO.set_mod_disabled_status(mod.path, disabled)
                item = {
                    "path_hash": path_hash,
                    "package_id": mod.package_id,
                    "name": mod.name,
                    "message": message,
                }
                if success:
                    success_items.append(item)
                else:
                    failed_items.append(item)
            if not success_items and failed_items:
                reason = _default_user_error_message(failed_items[0].get('message'))
                failed_message = tr("api.mods.deactivate_failed", "Mod 禁用失败：{reason}", reason=reason) if disabled else tr("api.mods.activate_failed", "Mod 启用失败：{reason}", reason=reason)
                return ApiResponse.error(failed_message, {
                    "success_count": 0,
                    "error_count": len(failed_items),
                    "errors": failed_items,
                })
            if failed_items:
                success_message = (
                    tr("api.mods.deactivate_done_with_failed", "Mod 已禁用 {success_count} 项，失败 {failed_count} 项", success_count=len(success_items), failed_count=len(failed_items))
                    if disabled
                    else tr("api.mods.activate_done_with_failed", "Mod 已启用 {success_count} 项，失败 {failed_count} 项", success_count=len(success_items), failed_count=len(failed_items))
                )
            else:
                success_message = tr("api.mods.deactivate_done", "Mod 已禁用 {count} 项", count=len(success_items)) if disabled else tr("api.mods.activate_done", "Mod 已启用 {count} 项", count=len(success_items))
            return ApiResponse.success({
                "success_count": len(success_items),
                "error_count": len(failed_items),
                "success_items": success_items,
                "errors": failed_items,
            }, message=success_message)
        except Exception as e:
            return ApiResponse.error(
                "批量启停 Mod 失败",
                code="MODS.ENABLE_DISABLE_FAILED",
                detail=e,
                context={"path_hashes": path_hashes, "disabled": disabled},
                user_message=tr("errors.mods.enable_disable_failed", "批量启停 Mod 失败。已尽量保留当前列表状态，请稍后刷新后重试。"),
            )
    
    @log_api_call
    def mod_time_update(self, mods_data_list: List[Dict[str, Any]]):
        """
        更新指定 Mod 列表 的 最后操作时间
        """
        try:
            # 净化数据只保留必要字段
            valid_fields = ['path_hash', 'last_active_time', 'last_moved_time']
            mods_data_list = [{k: v for k, v in mod.items() if k in valid_fields} for mod in mods_data_list]
            # print(f"更新Mod最后操作时间:{mods_data_list}")
            ModDAO.batch_update_mods(mods_data_list)
            return ApiResponse.success(message=tr("api.mods.time_updated", "最后操作时间已更新"))
        except Exception as e:
            return ApiResponse.error(
                "更新 Mod 最后操作时间失败",
                code="MODS.TIME_UPDATE_FAILED",
                detail=e,
                context={"mod_count": len(mods_data_list or [])},
                user_message=tr("errors.mods.time_update_failed", "更新 Mod 最后操作时间失败。请检查数据库状态后重试。"),
            )
    
    @log_api_call
    def mod_user_data_update(self, package_id: str, data_dict: dict):
        """
        即时保存用户对 Mod 的修改 (标签, 备注, 颜色等)
        """
        try:
            ModDAO.update_user_data(package_id, data_dict)
            return ApiResponse.success()
        except Exception as e:
            return ApiResponse.error(
                "更新 Mod 用户数据失败",
                code="MODS.USER_DATA_UPDATE_FAILED",
                detail=e,
                user_message=tr("errors.mods.user_data_update_failed", "更新 Mod 用户数据失败。请稍后刷新列表后重试。"),
            )
    
    @log_api_call
    def mods_user_data_update(self, user_data_list: List[Dict[str, Any]]):
        """
        通用批量更新用户自定义数据 (别名、备注、标签等)
        user_data_list 结构示例: [{'mod_id': 'xxx', 'alias_name': 'yyy', 'notes': 'zzz'}]
        """
        try:
            # 过滤掉没有 mod_id 的非法数据
            valid_list = [d for d in user_data_list if 'mod_id' in d]
            if valid_list:
                ModDAO.batch_upsert_user_data(valid_list)
            return ApiResponse.success(message=tr("api.mods.user_data_applied", "已成功应用 {count} 项数据", count=len(valid_list)))
        except Exception as e:
            return ApiResponse.error(
                "更新 Mod 用户数据失败",
                code="MODS.USER_DATA_BATCH_UPDATE_FAILED",
                detail=e,
                user_message=tr("errors.mods.user_data_batch_update_failed", "批量更新 Mod 用户数据失败。请稍后刷新列表后重试。"),
            )
    
    @log_api_call
    def mods_ignore_issues_update(self, mods_data_list: List[Dict[str, Any]]):
        """
        批量更新用户对 Mod 的修改
        """
        try:
            # 净化数据只保留必要字段
            valid_fields = ['mod_id', 'ignored_issues']
            mods_data_list = [{k: v for k, v in mod.items() if k in valid_fields} for mod in mods_data_list]
            ModDAO.batch_upsert_user_data(mods_data_list)
            return ApiResponse.success(message=tr("api.mods.user_data_updated", "用户数据已更新"))
        except Exception as e:
            return ApiResponse.error(
                "更新问题忽略状态失败",
                code="MODS.ISSUE_IGNORE_UPDATE_FAILED",
                detail=e,
                user_message=tr("errors.mods.issue_ignore_update_failed", "更新问题忽略状态失败。请稍后刷新列表后重试。"),
            )
    
    @log_api_call
    def mods_sign_color_update(self, mod_ids: List[str], color: str):
        """批量设置 Mod 颜色"""
        try:
            ModDAO.set_mods_color(mod_ids, color)
            return ApiResponse.success(message=tr("api.mods.color_updated", "颜色已设置"))
        except Exception as e:
            return ApiResponse.error(
                "设置 Mod 颜色失败",
                code="MODS.COLOR_UPDATE_FAILED",
                detail=e,
                context={"mod_ids": mod_ids, "color": color},
                user_message=tr("errors.mods.color_update_failed", "设置 Mod 颜色失败。已保留原状态，请稍后重试。"),
            )
    
    @log_api_call
    def mods_user_mod_type_update(self, mod_ids: List[str], new_type: str):
        """批量设置用户自定义 Mod 类型"""
        try:
            ModDAO.set_user_mods_type(mod_ids, new_type)
            return ApiResponse.success(message=tr("api.mods.type_updated", "类型已设置"))
        except Exception as e:
            return ApiResponse.error(
                "设置 Mod 类型失败",
                code="MODS.TYPE_UPDATE_FAILED",
                detail=e,
                context={"mod_ids": mod_ids, "new_type": new_type},
                user_message=tr("errors.mods.type_update_failed", "设置 Mod 类型失败。已保留原状态，请稍后重试。"),
            )

    @log_api_call
    def mods_link(self, mod_ids: List[str]):
        """批量设置 Mod 联锁"""
        try:
            result = ModInterlockDAO.link_mods(mod_ids)
            return ApiResponse.success(data=result)
        except Exception as e:
            return ApiResponse.error(
                "创建 Mod 联锁失败",
                code="MODS.INTERLOCK_LINK_FAILED",
                detail=e,
                context={"mod_ids": mod_ids},
                user_message=tr("errors.mods.interlock_link_failed", "创建 Mod 联锁失败。请确认所选 Mod 仍在当前列表中，稍后重试。"),
            )
        
    @log_api_call
    def mods_unlink(self, mod_ids: List[str]):
        """批量解除 Mod 联锁"""
        try:
            result = ModInterlockDAO.unlink_mods(mod_ids)
            return ApiResponse.success(data=result)
        except Exception as e:
            return ApiResponse.error(
                "解除 Mod 联锁失败",
                code="MODS.INTERLOCK_UNLINK_FAILED",
                detail=e,
                context={"mod_ids": mod_ids},
                user_message=tr("errors.mods.interlock_unlink_failed", "解除 Mod 联锁失败。请确认所选 Mod 仍在当前列表中，稍后重试。"),
            )
    
    @log_api_call
    def mods_interlock_heal(self, interlock_id: str):
        """修复断裂的联锁组（剔除本地缺失项）"""
        try:
            result = ModInterlockDAO.heal_interlock(interlock_id)
            return ApiResponse.success(data=result, message=tr("api.mods.interlock_healed", "联锁修复完成"))
        except Exception as e:
            return ApiResponse.error(
                "修复 Mod 联锁失败",
                code="MODS.INTERLOCK_HEAL_FAILED",
                detail=e,
                context={"interlock_id": interlock_id},
                user_message=tr("errors.mods.interlock_heal_failed", "修复 Mod 联锁失败。请刷新列表后重试。"),
            )
            
    @log_api_call
    def mods_interlock_missing_get(self, interlock_id: str):
        """获取联锁组中缺失的项，供前端引导订阅"""
        try:
            missing_mods = ModInterlockDAO.get_interlock_missing_mods(interlock_id)
            return ApiResponse.success(data=missing_mods)
        except Exception as e:
            return ApiResponse.error(
                "读取联锁缺失项失败",
                code="MODS.INTERLOCK_MISSING_LOAD_FAILED",
                detail=e,
                context={"interlock_id": interlock_id},
                user_message=tr("errors.mods.interlock_missing_load_failed", "读取联锁缺失项失败。请刷新列表后重试。"),
            )
    
    
    @log_api_call
    def mods_add_tags(self, mod_ids: List[str], tags: List[str]):
        """批量添加标签"""
        try:
            ModDAO.add_tags_to_mods(mod_ids, tags)
            return ApiResponse.success(message=tr("api.mods.tags_added", "标签已添加"))
        except Exception as e:
            return ApiResponse.error(
                "添加 Mod 标签失败",
                code="MODS.TAGS_ADD_FAILED",
                detail=e,
                context={"mod_ids": mod_ids, "tags": tags},
                user_message=tr("errors.mods.tags_add_failed", "添加 Mod 标签失败。已保留原状态，请稍后重试。"),
            )
    
    @log_api_call
    def mods_remove_tags(self, mod_ids: List[str], tags: List[str]):
        """批量移除标签"""
        try:
            ModDAO.remove_tags_from_mods(mod_ids, tags)
            return ApiResponse.success(message=tr("api.mods.tags_removed", "标签已移除"))
        except Exception as e:
            return ApiResponse.error(
                "移除 Mod 标签失败",
                code="MODS.TAGS_REMOVE_FAILED",
                detail=e,
                context={"mod_ids": mod_ids, "tags": tags},
                user_message=tr("errors.mods.tags_remove_failed", "移除 Mod 标签失败。已保留原状态，请稍后重试。"),
            )
        
    
    # =========================================================================
    #  4. 分组管理 (Groups) - 即时保存
    # =========================================================================

    @log_api_call
    def groups_get(self):
        context_mods = ModDAO.get_profile_mods(self.active_context) 
        # 传入当前的 assets 列表 ID，用于过滤掉分组中存在但当前环境下不可见的 Mod
        current_assets_ids = [m['package_id'] for m in context_mods]
        return ApiResponse.success(GroupDAO.get_groups_structured_by_mod_ids(current_assets_ids))

    @log_api_call
    def group_create(self, name: str, color: str):
        try:
            # 后端生成 UUID 并入库
            new_group = GroupDAO.create_group(name, color)
            data = {
                "group": {
                    "group_id": new_group.group_id,
                    "name": new_group.name,
                    "color": new_group.color,
                    "sort_index": new_group.sort_index,
                    "is_expanded": new_group.is_expanded,
                    "mod_ids": []
                }
            }
            # 返回完整对象供前端渲染
            return ApiResponse.success(data)
        except Exception as e:
            return ApiResponse.error(
                "创建分组失败",
                code="GROUP.CREATE_FAILED",
                detail=e,
                context={"name": name},
                user_message=tr("errors.group.create_failed", "创建分组失败。请检查分组名称是否有效，稍后重试。"),
            )

    @log_api_call
    def group_delete(self, group_id: str):
        return ApiResponse.success(GroupDAO.delete_group(group_id))

    @log_api_call
    def group_update(self, group_id: str, updates: dict):
        """更新分组属性 (重命名、改色、折叠)"""
        # print(f"更新分组 {group_id} 为 {updates}")
        return ApiResponse.success(GroupDAO.update_group_info(group_id, **updates))

    @log_api_call
    def group_add_mods(self, group_id: str, mod_ids: List[str]):
        """拖拽 Mod 进分组"""
        return ApiResponse.success(GroupDAO.add_mods_to_group(group_id, mod_ids))

    @log_api_call
    def group_remove_mods(self, group_id: str, mod_ids: List[str]):
        """从分组移除 Mod"""
        return ApiResponse.success(GroupDAO.remove_mods_from_group(group_id, mod_ids))
    
    @log_api_call
    def groups_expansion_all(self, is_expanded: bool):
        """一次性展开或折叠所有分组"""
        GroupDAO.update_all_expansion_state(is_expanded)
        return ApiResponse.success()
    
    @log_api_call
    def group_reorder(self, group_id_list: List[str]):
        """分组排序"""
        return ApiResponse.success(GroupDAO.reorder_groups(group_id_list))
    
    @log_api_call
    def group_content_reorder(self, group_id: str, mod_id_list: List[str]):
        """分组内 Mod 排序"""
        return ApiResponse.success(GroupDAO.reorder_mods_in_group(group_id, mod_id_list))


    # =========================================================================
    #  5. 加载顺序与游戏启动 (Load Order & Launch)
    # =========================================================================
    
    @log_api_call
    def load_order_get(self):
        """
        获取当前的加载顺序
        :param mods_config_file_path: 排序文件路径
        :return: [package_id, package_id, ...]
        """
        try:
            if not self.load_order_mgr: 
                return ApiResponse.error(tr("api.load_order.manager_not_initialized", "加载顺序管理器未初始化"))
            res = self.load_order_mgr.read_active_mods()
            if not res or not res.get('active_mods', []):
                return ApiResponse.error(tr("api.load_order.active_mods_empty", "已启用的 Mod 为空，或文件读取失败。"))
        except Exception as e:
            return ApiResponse.error(
                "读取加载顺序失败",
                code="LOAD_ORDER.READ_FAILED",
                detail=e,
                user_message=tr("errors.load_order.read_failed", "读取加载顺序失败。请确认游戏配置文件存在且可访问。"),
            )
        return ApiResponse.success({
            "file": self.active_context.mods_config_file if self.active_context else "",
            "active_ids": res.get('active_mods', []),
            "modify_time": res.get('modify_time', 0),
            # 统一把格式和结构化模组明细一起返回，方便前端直接显示名称并处理订阅。
            "format": res.get('format', 'modsconfig'),
            "list_name": res.get('list_name', ''),
            "mods": res.get('mods', []),
            "mod_names": res.get('mod_names', []),
            "mod_steam_workshop_ids": res.get('mod_steam_workshop_ids', []),
            "workshop_ids": res.get('workshop_ids', []),
            "warnings": res.get('warnings', []),
            "errors": res.get('errors', []),
            "import_check": res.get('import_check', {"summary": {}, "items": []}),
            "version_token": res.get('version_token', {}),
        })

    @log_api_call
    def mod_settings_get_overview(self):
        """读取当前环境下官方 ModSettings 配置文件总览。"""
        if not self.active_context:
            return ApiResponse.error(tr("api.profile.context_not_initialized", "当前环境未初始化"))
        try:
            overview = ModSettingsManager.get_overview(self.active_context, self._read_active_mod_tokens())
            return ApiResponse.success(overview)
        except Exception as e:
            return ApiResponse.error(
                "读取模组设置总览失败",
                code="MOD_SETTINGS.OVERVIEW_FAILED",
                detail=e,
                user_message=tr("errors.mod_settings.overview_failed", "读取模组设置总览失败。请确认游戏用户数据目录可访问，并检查当前环境路径配置。"),
            )

    @log_api_call
    def mod_settings_sync(self, source_path: str, target_path: str):
        """在同一 package_id 分组内手动覆盖同步配置文件。"""
        if not self.active_context:
            return ApiResponse.error(tr("api.profile.context_not_initialized", "当前环境未初始化"))
        try:
            result = ModSettingsManager.sync_group_instance(
                self.active_context,
                self._read_active_mod_tokens(),
                source_path,
                target_path,
            )
            return ApiResponse.success(result, message=tr("api.mod_settings.sync_done", "已完成配置覆盖"))
        except Exception as e:
            return ApiResponse.error(
                "覆盖模组设置失败",
                code="MOD_SETTINGS.SYNC_FAILED",
                detail=e,
                context={"source_path": source_path, "target_path": target_path},
                user_message=tr("errors.mod_settings.sync_failed", "覆盖模组设置失败。请检查目标文件是否被游戏占用、路径权限是否允许写入。"),
            )

    def _read_active_mod_tokens(self) -> list[str]:
        """读取当前启用列表 token；配置文件识别只需要这个轻量输入。"""
        if not getattr(self, "load_order_mgr", None):
            return []
        return list((self.load_order_mgr.read_active_mods() or {}).get("active_mods", []) or []) # type: ignore

    @log_api_call
    def mod_settings_workshop_details(self, workshop_ids: List[str]):
        """批量补全模组配置残留文件里猜测出的工坊信息。"""
        try:
            return ApiResponse.success(SteamWebAPI.get_workshop_details(workshop_ids or [], trace_label="mod-config"))
        except Exception as e:
            logger.warning("获取模组配置关联工坊信息失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "获取工坊信息失败",
                code="MOD_SETTINGS.WORKSHOP_DETAIL_FAILED",
                detail=e,
                context={"workshop_ids": workshop_ids},
                user_message=tr("errors.mod_settings.workshop_detail_failed", "获取工坊信息失败。请检查网络连接、Steam 服务状态或稍后重试。"),
            )

    @log_api_call
    def mod_residue_get_overview(self):
        """读取当前扫描范围内的卸载残留目录与关联设置文件。"""
        if not self.active_context:
            return ApiResponse.error(tr("api.profile.context_not_initialized", "当前环境未初始化"))
        try:
            paths_to_scan = self._build_scan_paths_for_profile(self.active_context)
            overview = ModResidueManager.get_overview(paths_to_scan, self.active_context, self._read_active_mod_tokens())
            return ApiResponse.success(overview)
        except Exception as e:
            logger.warning("读取卸载残留总览失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "读取卸载残留列表失败",
                code="MOD_RESIDUE.OVERVIEW_FAILED",
                detail=e,
                user_message=tr("errors.mod_residue.overview_failed", "读取卸载残留列表失败。请检查当前环境路径和文件权限。"),
            )

    @log_api_call
    def mod_residue_whitelist_add(self, paths: List[str] | str):
        """把残留路径加入白名单，之后扫描直接跳过。"""
        if not self.active_context:
            return ApiResponse.error(tr("api.profile.context_not_initialized", "当前环境未初始化"))
        try:
            result = ModResidueManager.add_whitelist_paths(paths)
            paths_to_scan = self._build_scan_paths_for_profile(self.active_context)
            result["overview"] = ModResidueManager.get_overview(paths_to_scan, self.active_context, self._read_active_mod_tokens())
            return ApiResponse.success(result, message=tr("api.mod_residue.whitelist_added", "已加入白名单，之后扫描会跳过它"))
        except Exception as e:
            logger.warning("加入卸载残留清理白名单失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "加入白名单失败",
                code="MOD_RESIDUE.WHITELIST_ADD_FAILED",
                detail=e,
                context={"paths": paths},
                user_message=tr("errors.mod_residue.whitelist_add_failed", "加入白名单失败。请检查配置文件权限后重试。"),
            )

    @log_api_call
    def mod_residue_whitelist_remove(self, paths: List[str] | str):
        """从白名单移除残留路径。"""
        if not self.active_context:
            return ApiResponse.error(tr("api.profile.context_not_initialized", "当前环境未初始化"))
        try:
            result = ModResidueManager.remove_whitelist_paths(paths)
            paths_to_scan = self._build_scan_paths_for_profile(self.active_context)
            result["overview"] = ModResidueManager.get_overview(paths_to_scan, self.active_context, self._read_active_mod_tokens())
            return ApiResponse.success(result, message=tr("api.mod_residue.whitelist_removed", "已移出白名单，之后扫描会再次提示它"))
        except Exception as e:
            logger.warning("移出卸载残留清理白名单失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "移出白名单失败",
                code="MOD_RESIDUE.WHITELIST_REMOVE_FAILED",
                detail=e,
                context={"paths": paths},
                user_message=tr("errors.mod_residue.whitelist_remove_failed", "移出白名单失败。请检查配置文件权限后重试。"),
            )

    @log_api_call
    def load_order_file_open(self, mods_config_file_path: str|None = None, profile_id: str | None = None):
        """
        打开任意支持的排序文件
        """
        from backend.managers.mgr_load_order import LOAD_ORDER_OPEN_FILE_TYPES
        context, profile = self._resolve_load_order_scope(profile_id)
        source_profile_id = str(profile_id or "").strip()
        file = ''
        from_dialog = False
        # 默认路径为 ModsConfig.xml 所在目录
        if not mods_config_file_path:
            mods_config_file_path = self._resolve_dialog_initial_dir(
                self._get_default_import_dir(context),
                settings.config.load_order_import_dir_mode,
                settings.config.load_order_import_custom_path,
                settings.config.load_order_import_last_path,
            )
        # 解析逻辑已经支持 xml / json / txt / rws 等多种格式。
        # 这里不再按扩展名硬编码拦截，只要是实际存在的文件就允许继续解析。
        if os.path.isfile(mods_config_file_path):
            file = mods_config_file_path
        elif os.path.isdir(mods_config_file_path) :
            from_dialog = True
            file = file_mgr.select_file_dialog(
                initial_dir=mods_config_file_path,
                file_types=LOAD_ORDER_OPEN_FILE_TYPES,
            )
        else:
            from_dialog = True
            file = file_mgr.select_file_dialog(
                initial_dir=self._resolve_dialog_initial_dir(
                    self._get_default_import_dir(context),
                    settings.config.load_order_import_dir_mode,
                    settings.config.load_order_import_custom_path,
                    settings.config.load_order_import_last_path,
                ),
                file_types=LOAD_ORDER_OPEN_FILE_TYPES,
            )
        if not file: return ApiResponse.warning(tr("api.file.no_file_selected", "未选择文件"))
        res = self.load_order_mgr.read_active_mods(file) if self.load_order_mgr else {}
        result = self._build_load_order_result(
            file,
            res,
            source_profile_id=source_profile_id,
            source_profile_name=profile.name if profile else "",
        )
        # 对于 workshop id 列表这类文件，可能没有 package_id，但仍然是有效输入。
        if res.get("errors"):
            return ApiResponse.error(tr("api.file.parse_failed", "解析文件出错。"))
        # 解析过程没报错但没有任何可导入列表时，给用户警告而不是当成系统错误。
        if not result["active_ids"] and not result["workshop_ids"]:
            return ApiResponse.warning(
                tr("api.file.empty_load_order", "文件已读取，但没有识别到可导入的排序列表。"),
                result,
            )
        if from_dialog:
            self._remember_load_order_dialog_dir("import", file)
        return ApiResponse.success(result)

    @log_api_call
    def load_order_file_import_payload(self, payload: Any, profile_id: str | None = None):
        """
        浏览器模式下导入拖放的文件内容。
        标准浏览器不会暴露本地绝对路径，因此这里先落临时文件，再复用现有解析流程。
        """
        normalized_name, raw_bytes = self._decode_browser_import_payload(payload)
        source_profile_id = str(profile_id or "").strip()
        _context, profile = self._resolve_load_order_scope(profile_id)
        temp_path = self._write_browser_import_temp_file(normalized_name, raw_bytes)
        res = self.load_order_mgr.read_active_mods(temp_path) if self.load_order_mgr else {}
        result = self._build_load_order_result(
            temp_path,
            res,
            source_profile_id=source_profile_id,
            source_profile_name=profile.name if profile else "",
            list_name_override=Path(normalized_name).stem,
        )
        if res.get("errors"):
            return ApiResponse.error(tr("api.file.parse_failed", "解析文件出错。"))
        # 浏览器拖入也保持同样语义：解析错误是 error，空列表是 warning。
        if not result["active_ids"] and not result["workshop_ids"]:
            return ApiResponse.warning(
                tr("api.file.empty_load_order", "文件已读取，但没有识别到可导入的排序列表。"),
                result,
            )
        return ApiResponse.success(result)
    
    @log_api_call
    def load_order_inactive_save(self, inactive_ids: List[str], temp_ids: List[str] | None = None):
        """
        保存用户自定义的停用列表顺序，按设置决定是否单独保存临时列表。
        """
        if not self.active_context: return ApiResponse.error(tr("api.profile.context_missing", "环境配置上下文缺失"))
        try:
            normalized_inactive_ids = normalize_companion_package_ids(inactive_ids)
            normalized_temp_ids = normalize_companion_package_ids(temp_ids) if temp_ids is not None else None
            payload = {"inactive_mods_order": normalized_inactive_ids}
            if normalized_temp_ids is not None:
                payload["temp_mods_order"] = normalized_temp_ids
            result = self.profile_mgr.update_profile(self.active_context.profile_id, payload)
            if result:
                object.__setattr__(self.active_context, "inactive_mods_order", normalized_inactive_ids)
                if normalized_temp_ids is not None:
                    object.__setattr__(self.active_context, "temp_mods_order", normalized_temp_ids)
                return ApiResponse.success()
            return ApiResponse.error(tr("api.settings.update_failed", "更新配置失败"))
        except Exception as e:
            return ApiResponse.error(
                "保存停用列表顺序失败",
                code="LOAD_ORDER.INACTIVE_SAVE_FAILED",
                detail=e,
                user_message=tr("errors.load_order.inactive_save_failed", "保存停用列表顺序失败。请检查环境配置文件是否可写。"),
            )
    
    @log_api_call
    def load_order_save(self, active_ids: List[str], is_dirty: bool=True):
        """
        保存当前激活列表到 ModsConfig.xml
        :param active_ids: 激活的 Mod 列表
        """
        return self.load_order_save_with_token(active_ids, is_dirty=is_dirty, base_version_token=None)

    @log_api_call
    def load_order_save_with_token(self, active_ids: List[str], is_dirty: bool=True, base_version_token: dict | None = None):
        """
        保存当前激活列表到 ModsConfig.xml，并阻止对过期磁盘版本的静默覆盖。
        """
        if not self.active_context: return ApiResponse.error(tr("api.profile.context_missing", "环境配置上下文缺失"))
        if not self.active_context.game_config_path or not os.path.exists(self.active_context.game_config_path):
            return ApiResponse.error(tr("api.load_order.game_config_missing", "未指定游戏配置路径"))
        try:
            if self.load_order_mgr:
                is_stale, current_token = self.load_order_mgr.is_version_token_stale(base_version_token)
                if is_stale:
                    disk_result = self.load_order_mgr.read_active_mods()
                    return ApiResponse.warning(
                        tr("api.load_order.disk_changed", "磁盘加载顺序已被外部修改，请先处理冲突。"),
                        self._build_save_conflict_payload(disk_result, active_ids),
                    )
            success = self.load_order_mgr.save_active_mods(active_ids, is_dirty=is_dirty) if self.load_order_mgr else False
            if success:
                latest = self.load_order_mgr.read_active_mods() if self.load_order_mgr else {}
                payload = {
                    "saved": True,
                    "version_token": latest.get("version_token", current_token if self.load_order_mgr else {}),
                    "modify_time": latest.get("modify_time", 0),
                    "active_ids": latest.get("active_mods", []),
                }
                backup_error = str(getattr(self.load_order_mgr, "last_backup_error", "") or "").strip()
                if backup_error:
                    # 主排序文件已保存成功，备份问题单独提示，避免用户误以为排序保存失败。
                    return ApiResponse.warning(
                        tr("api.load_order.saved_with_backup_error", "排序文件已保存，但自动备份未完成。"),
                        payload,
                        code="LOAD_ORDER.BACKUP_FAILED",
                    )
                return ApiResponse.success(payload)
            return ApiResponse.warning(tr("api.common.save_cancelled", "取消保存"))
        except Exception as e:
            return ApiResponse.error(
                "保存 ModsConfig.xml 失败",
                code="LOAD_ORDER.SAVE_FAILED",
                detail=e,
                user_message=tr("errors.load_order.save_failed", "保存加载顺序失败。请确认游戏未占用配置文件，并检查目录写入权限。"),
            )
    
    @log_api_call
    def load_order_export(self, active_ids: List[str], target_path: str|None = None, trigger_dialog: bool = True, export_format: str = 'modsconfig', list_name: str | None = None, remember_dialog_dir: bool = False, use_raw_package_ids: bool | None = None):
        """
        导出当前加载顺序到指定格式
        :param active_ids: 激活的 Mod 列表
        :param target_path: 导出路径
        """
        try:
            if not target_path and not trigger_dialog: trigger_dialog = True
            # 导出格式和列表名都透传给 LoadOrderManager，
            # 由底层统一决定生成 ModsConfig.xml 还是 ModList.xml。
            use_raw_value = (
                getattr(settings.config, "load_order_export_use_raw_package_ids", False)
                if use_raw_package_ids is None else use_raw_package_ids
            )
            if isinstance(use_raw_value, str):
                use_raw_value = use_raw_value.strip().lower() in {"1", "true", "yes", "on"}
            preserve_package_tokens = not bool(use_raw_value)
            success = self.load_order_mgr.save_active_mods(
                active_ids,
                target_path,
                trigger_dialog,
                export_format=export_format,
                list_name=list_name,
                preserve_package_tokens=preserve_package_tokens,
            ) if self.load_order_mgr else False
            if success:
                if remember_dialog_dir:
                    self._remember_load_order_dialog_dir("export", target_path)
                return ApiResponse.success()
            return ApiResponse.warning(tr("api.common.save_cancelled", "取消保存"))
        except Exception as e:
            return ApiResponse.error(
                "导出加载顺序失败",
                code="LOAD_ORDER.EXPORT_FAILED",
                detail=e,
                context={"target_path": target_path, "export_format": export_format},
                user_message=tr("errors.load_order.export_failed", "导出加载顺序失败。请检查目标目录权限、磁盘空间和当前启用列表状态。"),
            )

    @log_api_call
    def load_order_export_pick_path(self, export_format: str = 'modsconfig'):
        if not self.load_order_mgr:
            return ApiResponse.error(tr("api.load_order.manager_not_initialized", "加载顺序管理器未初始化"))
        try:
            export_format = str(export_format or 'modsconfig').strip().lower() or 'modsconfig'
            default_name = self.load_order_mgr._default_export_name(export_format)
            file_types = self.load_order_mgr._get_save_file_types(export_format)
            initial_dir = self._resolve_dialog_initial_dir(
                self._get_default_export_dir(),
                settings.config.load_order_export_dir_mode,
                settings.config.load_order_export_custom_path,
                settings.config.load_order_export_last_path,
            )
            selected = FileManager.save_file_dialog(
                initial_dir=initial_dir,
                default_filename=default_name,
                file_types=file_types,
            )
            if not selected:
                return ApiResponse.warning(tr("api.file.no_export_path_selected", "未选择导出路径"))
            return ApiResponse.success({"path": selected})
        except Exception as e:
            return ApiResponse.error(
                "选择导出路径失败",
                code="LOAD_ORDER.EXPORT_PICK_PATH_FAILED",
                detail=e,
                user_message=tr("errors.load_order.export_pick_path_failed", "选择导出路径失败。请稍后重试。"),
            )

    @log_api_call
    def load_order_share_export(self, active_ids: List[str], list_name: str | None = None):
        """
        把当前加载顺序导出为分享码。
        """
        if not self.load_order_mgr:
            return ApiResponse.error(tr("api.load_order.manager_not_initialized", "加载顺序管理器未初始化"))
        try:
            share_code = self.load_order_mgr.export_share_code(
                active_ids,
                list_name=list_name,
            )
            return ApiResponse.success({
                "share_code": share_code,
                "format": "share_code",
                "count": len(active_ids or []),
            })
        except Exception as e:
            return ApiResponse.error(
                "生成分享码失败",
                code="LOAD_ORDER.SHARE_EXPORT_FAILED",
                detail=e,
                user_message=tr("errors.load_order.share_export_failed", "生成分享码失败。请检查当前启用列表是否有效，或稍后重试。"),
            )

    @log_api_call
    def load_order_share_import(self, share_code: str, profile_id: str | None = None):
        """
        解析分享码并返回与文件导入相同的数据结构。
        """
        try:
            if not self.load_order_mgr:
                return ApiResponse.error(tr("api.load_order.manager_not_initialized", "加载顺序管理器未初始化"))
            res = self.load_order_mgr.read_share_code(share_code)
            return ApiResponse.success({
                "file": res.get("share_code_ref", "share://RC"),
                "active_ids": res.get('active_mods', []),
                "modify_time": res.get('modify_time', 0),
                "format": res.get('format', 'share_code'),
                "list_name": res.get('list_name', ''),
                "mods": res.get('mods', []),
                "mod_names": res.get('mod_names', []),
                "mod_steam_workshop_ids": res.get('mod_steam_workshop_ids', []),
                "workshop_ids": res.get('workshop_ids', []),
                "warnings": res.get('warnings', []),
                "errors": res.get('errors', []),
                "import_check": res.get('import_check', {"summary": {}, "items": []}),
                "share_code": res.get("share_code", ""),
                "share_code_ref": res.get("share_code_ref", ""),
                "source_profile_id": str(profile_id or "").strip(),
            })
        except Exception as e:
            return ApiResponse.error(
                "解析分享码失败",
                code="LOAD_ORDER.SHARE_IMPORT_FAILED",
                detail=e,
                user_message=tr("errors.load_order.share_import_failed", "解析分享码失败。请确认分享码完整且格式正确。"),
            )

    @log_api_call
    def backups_get_all(self, profile_id: str | None = None):
        """获取所有备份文件路径"""
        try:
            context, profile = self._resolve_load_order_scope(profile_id)
            load_order_mgr = LoadOrderManager(context, rotate_backups=False)
            backups = load_order_mgr.get_all_backups() if load_order_mgr else {"today": [], "earlier": [], "other": []}
            return ApiResponse.success({
                **backups,
                "profile": {
                    "id": context.profile_id,
                    "name": profile.name,
                    "backup_dir": context.backup_dir,
                    "is_current": bool(self.active_context and context.profile_id == self.active_context.profile_id),
                    "is_healthy": context.is_healthy,
                }
            })
        except Exception as e:
            return ApiResponse.error(
                "获取备份文件失败",
                code="BACKUP.LIST_FAILED",
                detail=e,
                context={"profile_id": profile_id},
                user_message=tr("errors.backup.list_failed", "获取备份文件失败。请检查备份目录是否可访问。"),
            )

    @log_api_call
    def backup_file_save_as_pick_dir(self):
        """选择备份另存为目录，默认走桌面，非默认模式跟随导出起始目录设置。"""
        try:
            initial_dir = self._resolve_dialog_initial_dir(
                self._get_default_backup_save_as_dir(),
                settings.config.load_order_export_dir_mode,
                settings.config.load_order_export_custom_path,
                settings.config.load_order_export_last_path,
            )
            selected = FileManager.select_folder_dialog(initial_dir)
            if not selected:
                return ApiResponse.warning(tr("api.file.no_save_dir_selected", "未选择保存目录"))
            return ApiResponse.success({"path": selected})
        except Exception as e:
            return ApiResponse.error(
                "选择保存目录失败",
                code="BACKUP.PICK_SAVE_DIR_FAILED",
                detail=e,
                user_message=tr("errors.backup.pick_save_dir_failed", "选择保存目录失败。请稍后重试。"),
            )

    @log_api_call
    def backup_file_save_as(self, path: str, target_dir: str, profile_id: str | None = None):
        """把指定备份另存到用户选择的目录。"""
        try:
            source_path, _, context = self._resolve_profile_backup_file(path, profile_id)
            export_dir = Path(target_dir or '').resolve()
            if not export_dir.is_dir():
                return ApiResponse.error(tr("api.file.invalid_save_dir", "请选择有效的保存目录"))

            target_path = self._build_unique_copy_path(export_dir, source_path.name)
            shutil.copy2(source_path, target_path)
            self._remember_load_order_dialog_dir("export", str(target_path))
            return ApiResponse.success({
                "path": str(target_path),
                "source_path": str(source_path),
                "profile_id": context.profile_id,
            })
        except Exception as e:
            logger.error(f"另存备份时出错: {e}", exc_info=True)
            return ApiResponse.error(
                "另存备份失败",
                code="BACKUP.SAVE_AS_FAILED",
                detail=e,
                context={"path": path, "target_dir": target_dir, "profile_id": profile_id},
                user_message=tr("errors.backup.save_as_failed", "另存备份失败。请检查目标目录权限和磁盘空间。"),
            )

    @log_api_call
    def backup_manual_rename(self, path: str, new_name: str, profile_id: str | None = None):
        """重命名手动备份；自动备份由轮换规则管理，不允许改名。"""
        try:
            source_path, backup_root, context = self._resolve_profile_backup_file(path, profile_id)
            manual_dir = (backup_root / "other").resolve()
            if source_path.parent.resolve() != manual_dir:
                return ApiResponse.error(tr("api.backup.rename_manual_only", "只有手动备份可以重命名"))

            sanitized_name, sanitized = self._sanitize_backup_filename(new_name)
            if not sanitized_name:
                return ApiResponse.error(tr("api.backup.rename_name_required", "请输入新的备份名称"))

            source_suffix = source_path.suffix
            requested_path = Path(sanitized_name)
            next_name = requested_path.name
            if Path(next_name).suffix.lower() != source_suffix.lower():
                next_name = f"{Path(next_name).stem}{source_suffix}"

            target_path = (manual_dir / next_name).resolve()
            if target_path == source_path:
                return ApiResponse.success({
                    "path": str(source_path),
                    "name": source_path.name,
                    "sanitized": sanitized,
                    "profile_id": context.profile_id,
                })
            if not self._path_inside(manual_dir, target_path):
                return ApiResponse.error(tr("api.backup.rename_invalid_name", "备份名称无效"))
            if target_path.exists():
                return ApiResponse.error(tr("api.backup.rename_duplicate_name", "已有同名备份，请换一个名称"))

            source_path.rename(target_path)
            return ApiResponse.success({
                "path": str(target_path),
                "old_path": str(source_path),
                "name": target_path.name,
                "sanitized": sanitized,
                "profile_id": context.profile_id,
            })
        except Exception as e:
            logger.error(f"重命名备份时出错: {e}", exc_info=True)
            return ApiResponse.error(
                "重命名备份失败",
                code="BACKUP.RENAME_FAILED",
                detail=e,
                context={"path": path, "new_name": new_name, "profile_id": profile_id},
                user_message=tr("errors.backup.rename_failed", "重命名备份失败。请检查备份名称、文件占用状态和目录权限。"),
            )

    @log_api_call
    def game_launch(self, profile_id: str):
        """启动游戏"""
        try:
            if not profile_id: profile_id = self.profile_mgr.current_profile.id
            if not profile_id: return ApiResponse.error(tr("api.profile.id_missing", "未指定 Profile ID"))
            profile = self.profile_mgr.get_profile(profile_id)
            extra_args = self.profile_mgr.get_launch_args(profile_id, include_executable=False)
            runtime_caps = self._resolve_profile_runtime_caps_from_profile(profile)
            prefer_steam_launch = bool(runtime_caps.get('steam_launch_enabled'))
            is_steam_managed = bool(runtime_caps.get('is_steam_managed'))
            runtime_session_mgr = self._get_runtime_session_manager()

            if prefer_steam_launch and is_steam_managed and settings.config.steam_path:
                settings.config.steam_path = normalize_steam_root(settings.config.steam_path)
            if prefer_steam_launch and is_steam_managed and not settings.config.steam_path:
                settings.config.steam_path = self.steam_mgr.get_steam_path() or ''
            if prefer_steam_launch and is_steam_managed and settings.config.steam_path:
                self.steam_mgr.steam_dir = settings.config.steam_path
                self.steam_mgr.steam_exe = resolve_steam_executable_path(settings.config.steam_path)
            logger.debug(
                "启动游戏参数：profile_id=%s, prefer_steam=%s, args_count=%s, is_steam=%s, is_steam_managed=%s",
                profile_id,
                prefer_steam_launch,
                len(extra_args or []),
                profile.is_steam,
                is_steam_managed,
            )

            if prefer_steam_launch and is_steam_managed:
                return self._launch_steam_managed_profile(profile_id, extra_args, runtime_session_mgr)

            if prefer_steam_launch:
                # 非 Steam 管理安装直启本体；Steamworks 探针只用于需要其 API 的操作，不能阻断游戏启动。
                launch_message = tr("api.game.direct_launch_started", "已发起游戏启动，等待游戏进程确认。")
                session = runtime_session_mgr.begin_launch(profile_id, "direct", message=launch_message)
                self._launch_profile_with_runtime_links(profile_id, profile.game_install_path, extra_args, include_workshop=False)
                return ApiResponse.success(data={"runtime_session": session}, message=launch_message)

            # 这里只处理“当前环境启用了创意工坊模组链接，且 Steam 已运行”时的冲突提示。
            # 管理器模组不参与 Steam 删链/避让判断；没有启用工坊链接部署时，也不在这里额外弹窗。
            if bool(runtime_caps.get('is_steam')) and bool(runtime_caps.get('workshop_deploy_enabled')) and self.steam_mgr.is_steam_running():
                return self._build_direct_launch_confirmation(
                    profile_id=profile_id,
                    steam_running=True,
                    reason="steam_running_workshop_conflict",
                    message=tr("api.game.steam_running_workshop_conflict", "检测到 Steam 已在运行，需要先确认工坊链接冲突后再继续启动。"),
                    steam_status={"running": True, "source": "process"},
                )

            # 不使用 Steam 启动时，运行时链接是否带 Workshop 只由目标运行模式决定。
            include_workshop = bool(runtime_caps.get('workshop_deploy_enabled'))
            direct_launch_message = tr("api.game.direct_launch_started", "已发起游戏启动，等待游戏进程确认。")
            session = runtime_session_mgr.begin_launch(profile_id, "direct", message=direct_launch_message)
            self._launch_profile_with_runtime_links(profile_id, profile.game_install_path, extra_args, include_workshop=include_workshop)

            return ApiResponse.success( data={"runtime_session": session}, message=direct_launch_message )
        except LaunchPreparationError as e:
            return self._build_launch_prepare_failure(profile_id, str(e))
        except Exception as e:
            logger.error("启动游戏失败: %s", e, exc_info=True)
            failed_session = self._get_runtime_session_manager().mark_launch_failed("launch_exception", str(tr("errors.game.launch_failed", "启动游戏失败。请检查游戏路径、启动参数和当前环境链接状态。")))
            return ApiResponse.error(
                "启动游戏失败",
                data={"runtime_session": failed_session, "failure_reason": "launch_exception"},
                code="GAME.LAUNCH.FAILED",
                detail=e,
                user_message=tr("errors.game.launch_failed", "启动游戏失败。请检查游戏路径、启动参数和当前环境链接状态。"),
            )

    def _sync_runtime_links_for_profile(self, profile_id: str, include_workshop: bool) -> LinkSyncResult:
        """上下文、部署计划和磁盘写入共用物理目录锁；结果只属于本次调用。"""
        with FileManager.storage_lock, self._runtime_context_lock:
            try:
                context = self.profile_mgr.build_profile_context(profile_id)
                if context is None or not context.local_mods_path:
                    return LinkSyncResult(False, "failed", "目标环境没有有效的游戏模组目录。")
                with FileManager.link_lock(context.local_mods_path):
                    runtime_caps = resolve_profile_runtime_capabilities(context)
                    analysis = ModDAO.get_profile_conflict_analysis(
                        context,
                        include_workshop_in_detection=bool(runtime_caps.get('workshop_detection_enabled')),
                        include_workshop_in_deploy=bool(include_workshop and runtime_caps.get('workshop_deploy_enabled')),
                    )
                    return self.file_mgr.sync_managed_links(context.local_mods_path, analysis['deploy_paths'])
            except (OSError, ValueError) as exc:
                logger.error("生成模组部署计划失败：profile=%s reason=%s", profile_id, exc)
                return LinkSyncResult(False, "failed", f"无法准备模组链接：{exc}", [str(exc)])

    def _sync_runtime_links_after_scan(self, scanned_profile_id: str, generation: object) -> LinkSyncResult:
        """持锁检查扫描代次，同一个环境切走再切回也不能接纳旧任务。"""
        with FileManager.storage_lock, self._runtime_context_lock:
            active_id = str(getattr(getattr(self, 'active_context', None), 'profile_id', '') or '')
            if active_id != scanned_profile_id or generation is not self._runtime_generation:
                return LinkSyncResult(True, "skipped")
            return self._sync_runtime_links_for_profile(scanned_profile_id, include_workshop=True)

    def _build_scan_paths_for_profile(self, context: ProfileContext | None) -> list[str]:
        paths_to_scan: list[str] = []
        if not context: return paths_to_scan
        cfg = settings.config
        if os.path.exists(context.game_dlc_path):
            paths_to_scan.append(context.game_dlc_path)
        if os.path.exists(context.local_mods_path):
            paths_to_scan.append(context.local_mods_path)
        if os.path.exists(cfg.self_mods_path):
            self_path = Path(cfg.self_mods_path).resolve()
            if (
                (not context.local_mods_path or self_path != Path(context.local_mods_path).resolve())
                and (not cfg.workshop_mods_path or self_path != Path(cfg.workshop_mods_path).resolve())
            ):
                paths_to_scan.append(cfg.self_mods_path)
        if os.path.exists(cfg.workshop_mods_path):
            paths_to_scan.append(cfg.workshop_mods_path)
        if os.path.exists(str(TOOL_MODS_DIR)) and cfg.enable_tool_mods:
            paths_to_scan.append(str(TOOL_MODS_DIR))
        return paths_to_scan

    def _prepare_profile_launch(self, profile_id: str, include_workshop: bool) -> dict[str, Any]:
        """非活动环境先检查扫描结果；任何扫描或部署失败都禁止继续启动。"""
        normalized_id = str(profile_id or "").strip()
        active_id = str(getattr(getattr(self, "active_context", None), "profile_id", "") or "").strip()
        if not normalized_id:
            return {"ok": False, "message": tr("api.profile.id_missing", "未指定 Profile ID")}
        mode = "active-profile" if normalized_id == active_id else "cached-links"
        if normalized_id != active_id:
            context = self.profile_mgr.build_profile_context(normalized_id)
            if context is None:
                return {"ok": False, "mode": "missing-context", "message": tr("api.game.launch_prepare_missing_context", "无法构建目标环境上下文，请检查环境是否存在。")}
            if not context.is_healthy:
                return {"ok": False, "mode": "unhealthy", "message": tr("api.game.launch_prepare_unhealthy_context", "目标环境路径不可用，请先完成路径设置。")}
            if bool(getattr(settings.config, "enable_launch_profile_quick_scan", getattr(settings.config, "enable_auto_scan", False))):
                paths = self._build_scan_paths_for_profile(context)
                if not paths:
                    return {"ok": False, "mode": "missing-scan-paths", "message": tr("api.game.launch_prepare_missing_scan_paths", "目标环境没有可用于启动前检查同步的模组路径。")}
                scanner = ModScanner(context, runtime_link_sync_handler=None)
                try:
                    scan_result = scanner._scan_paths_task("launch-prepare", paths, forced_update=True, size_check_override=False, emit_events=False, residue_scan_enabled=False)
                finally:
                    scanner.executor.shutdown(wait=True, cancel_futures=True)
                if scan_result["status"] != "success":
                    return {"ok": False, "mode": "scan-failed", "message": scan_result.get("message") or tr("api.game.launch_prepare_scan_failed", "启动前扫描未完成，已停止启动游戏。")}
                mode = "scan-sync"
        result = self._sync_runtime_links_for_profile(normalized_id, include_workshop=include_workshop)
        return {"ok": result.ok, "mode": mode, "message": result.message, "runtime_sync": result.to_dict()}

    def _build_launch_prepare_failure(self, profile_id: str, message: str):
        """链接同步失败时终止启动，并让前端显示明确提示。"""
        raw_detail = str(message or "")
        public_message = tr("api.game.launch_prepare_failed", "启动前准备失败。请检查当前环境路径、文件权限和模组链接状态。")
        logger.error("启动前链接同步失败: profile_id=%s detail=%s", profile_id, raw_detail)
        failed_session = self._get_runtime_session_manager().mark_launch_failed("launch_prepare_failed", str(public_message))
        return ApiResponse.warning(
            public_message,
            data={
                "action": "launch_prepare_failed",
                "profile_id": profile_id,
                "runtime_session": failed_session,
                "failure_reason": "launch_prepare_failed",
            },
        )

    def _launch_steam_managed_profile(self, profile_id: str, extra_args: list[str], runtime_session_mgr, launch_method: str | None = None):
        """同步目标环境链接后，按指定方式提交 Steam 官方安装启动请求。"""
        with FileManager.storage_lock, self._runtime_context_lock:
            prepare_result = self._prepare_profile_launch(profile_id, include_workshop=False)
            if not prepare_result.get("ok"):
                return self._build_launch_prepare_failure(profile_id, str(prepare_result.get("message") or ""))

            args = list(extra_args or [])
            method = str(launch_method or "").strip().lower()
            if method not in {"steam_client", "steam_url"}:
                method = "steam_url" if not args and bool(getattr(settings.config, "prefer_steam_url_for_no_args", False)) else "steam_client"
            url_ignores_args = bool(args and method == "steam_url")
            launch_message = tr(
                "api.game.launch_steam_url_started" if method == "steam_url" else "api.game.launch_steam_started",
                "已发起 Steam URL 启动，等待游戏进程确认。" if method == "steam_url" else "已发起 Steam 启动，等待游戏进程确认。",
            )
            logger.info("提交 Steam 游戏启动: profile_id=%s, method=%s, args_count=%s, url_ignores_args=%s", profile_id, method, len(args), url_ignores_args)
            session = runtime_session_mgr.begin_launch(profile_id, method, message=launch_message, has_launch_args=bool(args))
            launch_result = self.steam_mgr.launch_via_steam_url() if method == "steam_url" else self.steam_mgr.launch_via_steam_client(extra_args=args)
            if not isinstance(launch_result, dict):
                launch_result = {"ok": bool(launch_result), "method": method}
            if launch_result.get("ok"):
                return ApiResponse.success(
                    data={"runtime_session": session, "launch_method": method, "url_ignores_args": url_ignores_args},
                    message=launch_message,
                )

            error = str(launch_result.get("error") or "unknown")
            logger.error("Steam 游戏启动未提交: profile_id=%s, method=%s, error=%s, result=%s", profile_id, method, error, launch_result)
            failed_session = runtime_session_mgr.mark_launch_failed("steam_launch_failed", error)
            return ApiResponse.warning(
                tr("api.game.steam_launch_failed", "无法提交 Steam 启动请求。"),
                data={
                    "action": "resolve_steam_launch_failure",
                    "profile_id": profile_id,
                    "runtime_session": failed_session,
                    "failure_reason": "steam_launch_failed",
                    "launch_method": method,
                    "has_launch_args": bool(args),
                    "url_ignores_args": url_ignores_args,
                },
            )

    @staticmethod
    def _profile_update_requires_rebootstrap(data: Dict[str, Any] | None) -> bool:
        changed_keys = {
            str(key or "").strip()
            for key in ((data or {}).keys())
            if str(key or "").strip()
        }
        return bool(changed_keys & {"game_install_path", "user_data_path"})

    def _refresh_active_profile_context_after_update(self, profile_id: str, data: Dict[str, Any] | None = None) -> str:
        """
        当前激活环境更新后的后端收口。

        - 路径类变更：继续走完整 `_bootstrap_context()`，因为 scanner / load order / 日志路径都可能变化；
        - 运行态/元数据变更：只刷新当前 ProfileContext 与相关 manager 的 context，避免重建整套对象。
        """
        normalized_profile_id = str(profile_id or "").strip()
        if not normalized_profile_id:
            return "noop"
        if self._profile_update_requires_rebootstrap(data):
            self._bootstrap_context(normalized_profile_id)
            return "rebootstrap"

        with FileManager.storage_lock, self._runtime_context_lock:
            refreshed_context = self.profile_mgr.activate_profile(normalized_profile_id)
            self.active_context = refreshed_context

            if self.scanner:
                self.scanner.context = refreshed_context
            if self.load_order_mgr:
                self.load_order_mgr.context = refreshed_context
            if self.game_log_mgr:
                self.game_log_mgr.context = refreshed_context
            if self.sorter:
                self.sorter.context = refreshed_context
                if getattr(self.sorter, "rule_mgr", None):
                    self.sorter.rule_mgr.context = refreshed_context

            return "light"

    def _launch_profile_with_runtime_links(
        self,
        profile_id: str,
        game_install_path: str,
        extra_args: list[str] | None = None,
        include_workshop: bool = True,
    ):
        """
        直启相关分支的统一入口。
        作用：
        1. 先把本地 Mods 链接收敛到当前环境需要的状态。
        2. 再启动游戏，并由游戏监视器在确认进程出现后记录最后启动时间。
        这样可以避免多个启动分支重复维护同一段流程。
        """
        with FileManager.storage_lock, self._runtime_context_lock:
            prepare_result = self._prepare_profile_launch(profile_id, include_workshop=include_workshop)
            if not prepare_result.get("ok"):
                raise LaunchPreparationError(str(prepare_result.get("message") or tr("api.game.launch_prepare_sync_failed", "启动前同步失败")))
            self.game_mgr.launch_game(game_install_path=game_install_path, custom_args=extra_args or [])

    def _build_direct_launch_confirmation(
        self,
        profile_id: str,
        steam_running: bool,
        reason: str,
        message: str,
        requires_fallback_confirm: bool = False,
        steam_status: dict | None = None,
    ):
        """统一构造“改为游戏本体直启”的确认响应。"""
        return ApiResponse.warning(
            message,
            data={
                "action": "confirm_direct_launch",
                "profile_id": profile_id,
                "steam_running": bool(steam_running),
                "reason": str(reason or "").strip(),
                "requires_fallback_confirm": bool(requires_fallback_confirm),
                "steam_status": steam_status or {},
            },
        )

    def _attach_steam_user_hint(self, steam_status: dict | None, waiting: bool = False) -> dict:
        """
        给 Steam 状态补上统一的人类可读提示。
        多个 API 都会直接把这个结构透传给前端，因此统一在这里处理更易维护。
        """
        status = dict(steam_status or {})
        status["user_hint"] = self._describe_steam_status(status, waiting=waiting)
        return status

    def _ensure_steam_ready(self, timeout_seconds: float = 60.0):
        """
        确保 Steam 已启动并进入已登录可用状态。
        返回: (ok, status, message)
        """
        try:
            steam_status = self.steam_mgr.get_steam_client_status()
            if steam_status.get("ready"):
                ready_status = self._attach_steam_user_hint(steam_status)
                ready_status["reason"] = "ready"
                return True, ready_status, ""

            start_result = self.steam_mgr.start_steam()
            if not start_result.get("ok"):
                failed_status = self._attach_steam_user_hint(steam_status)
                failed_status["reason"] = "steam_start_failed"
                failed_status["start_result"] = start_result
                return False, failed_status, tr("api.steam.auto_start_failed", "无法自动启动 Steam 客户端，请检查 Steam 路径配置或系统协议关联。")

            deadline = time.time() + max(1.0, float(timeout_seconds or 0))
            while time.time() < deadline:
                steam_status = self.steam_mgr.get_steam_client_status()
                if steam_status.get("ready"):
                    ready_status = self._attach_steam_user_hint(steam_status)
                    ready_status["reason"] = "ready"
                    ready_status["start_result"] = start_result
                    return True, ready_status, ""
                time.sleep(1.0)

            steam_status = self.steam_mgr.get_steam_client_status()
            timeout_status = self._attach_steam_user_hint(steam_status, waiting=True)
            timeout_status["reason"] = "steam_ready_timeout"
            timeout_status["start_result"] = start_result
            return False, timeout_status, tr("api.steam.ready_timeout", "Steam 已尝试自动启动，但未能在限定时间内进入已登录可用状态。")
        except Exception as e:
            logger.error("确认 Steam 可用状态失败: %s", e, exc_info=True)
            failed_message = tr("api.steam.status_probe_failed", "检测 Steam 状态失败。请检查 Steam 客户端、登录状态和路径配置。")
            failed_status = {
                "running": False,
                "logged_in": False,
                "ready": False,
                "reason": "steam_status_probe_failed",
                "detail": str(failed_message),
            }
            return False, self._attach_steam_user_hint(failed_status), failed_message

    @staticmethod
    def _describe_steam_status(steam_status: dict | None, waiting: bool = False) -> dict:
        """
        将 Steam 状态转换为统一的人类可读描述，供多个入口复用。
        """
        status = steam_status or {}
        running = bool(status.get("running"))
        logged_in = bool(status.get("logged_in"))
        ready = bool(status.get("ready"))
        detail = str(status.get("detail") or "")

        if ready:
            return {
                "state": "ready",
                "title": tr("api.steam.status.ready_title", "Steam 已就绪"),
                "message": tr("api.steam.status.ready_message", "Steam 客户端已启动并完成登录，可以继续执行当前操作。"),
            }

        if not running or detail in {"steamworks_not_running", "process_only"}:
            return {
                "state": "not_running",
                "title": tr("api.steam.status.not_running_title", "Steam 未运行"),
                "message": tr("api.steam.status.not_running_message", "未检测到 Steam 客户端运行，请检查 Steam 路径配置或手动启动 Steam。"),
            }

        if running and not logged_in:
            return {
                "state": "not_logged_in",
                "title": tr("api.steam.status.not_logged_in_title", "Steam 未登录"),
                "message": tr("api.steam.status.not_logged_in_message", "Steam 客户端已启动，但尚未完成登录。请先在 Steam 中登录账号后再继续。"),
            }

        if waiting:
            return {
                "state": "waiting_ready",
                "title": tr("api.steam.status.waiting_ready_title", "等待 Steam 就绪"),
                "message": tr("api.steam.status.waiting_ready_message", "Steam 已启动，正在等待客户端进入可用状态。若长时间无响应，请确认 Steam 是否卡在登录或初始化界面。"),
            }

        return {
            "state": "unknown",
            "title": tr("api.steam.status.unknown_title", "Steam 状态未知"),
            "message": tr("api.steam.status.unknown_message", "Steam 当前状态无法准确判定，请稍后重试；若问题持续，可检查 Steam 登录状态和客户端完整性。"),
        }

    @log_api_call
    def game_launch_resolve_warning(self, profile_id: str, action: str):
        """
        处理游戏启动前的用户确认。
        """
        try:
            if not profile_id:
                return ApiResponse.error(tr("api.profile.id_missing", "未指定 Profile ID"))
            normalized_action = str(action or '').strip().lower()
            if normalized_action not in {item.value for item in LaunchWarningAction}:
                return ApiResponse.error(tr("api.game.invalid_launch_warning_action", "无效的启动确认动作"))
            if normalized_action == LaunchWarningAction.CANCEL.value:
                return ApiResponse.warning(tr("api.game.launch_cancelled", "已取消启动"))

            profile = self.profile_mgr.get_profile(profile_id)
            extra_args = self.profile_mgr.get_launch_args(profile_id, include_executable=False)
            runtime_caps = self._resolve_profile_runtime_caps_from_profile(profile)
            include_workshop = bool(runtime_caps.get('workshop_deploy_enabled'))
            runtime_session_mgr = self._get_runtime_session_manager()

            if normalized_action in {LaunchWarningAction.RETRY_STEAM_CLIENT.value, LaunchWarningAction.RETRY_STEAM_URL.value}:
                if not bool(runtime_caps.get('is_steam_managed')):
                    return ApiResponse.error(tr("api.game.invalid_launch_warning_action", "无效的启动确认动作"))
                method = "steam_client" if normalized_action == LaunchWarningAction.RETRY_STEAM_CLIENT.value else "steam_url"
                return self._launch_steam_managed_profile(profile_id, extra_args, runtime_session_mgr, launch_method=method)

            if normalized_action == LaunchWarningAction.WAIT_STEAM_EXIT.value:
                steam_running = self.steam_mgr.is_steam_running()
                if steam_running:
                    return ApiResponse.warning(
                        tr("api.game.steam_still_running", "Steam 仍在运行，继续等待其退出。"),
                        data={
                            "action": LaunchWarningAction.WAIT_STEAM_EXIT.value,
                            "profile_id": profile_id,
                            "steam_running": True,
                        },
                    )
                launch_message = tr("api.game.launch_after_steam_exit", "Steam 已退出，已发起游戏启动，等待游戏进程确认。")
                session = runtime_session_mgr.begin_launch(profile_id, "direct", message=launch_message)
                self._launch_profile_with_runtime_links(
                    profile_id,
                    profile.game_install_path,
                    extra_args,
                    include_workshop=include_workshop,
                )
                return ApiResponse.success(
                    data={"runtime_session": session},
                    message=launch_message,
                )

            steam_running = self.steam_mgr.is_steam_running()
            if not steam_running:
                launch_message = tr("api.game.direct_launch_started", "已发起游戏启动，等待游戏进程确认。")
                session = runtime_session_mgr.begin_launch(
                    profile_id,
                    "direct",
                    message=launch_message,
                )
                self._launch_profile_with_runtime_links(
                    profile_id,
                    profile.game_install_path,
                    extra_args,
                    include_workshop=include_workshop,
                )
                return ApiResponse.success( data={"runtime_session": session}, message=launch_message )

            launch_message = tr("api.game.direct_launch_started", "已发起游戏启动，等待游戏进程确认。")
            session = runtime_session_mgr.begin_launch(profile_id, "direct", message=launch_message)
            self._launch_profile_with_runtime_links(
                profile_id,
                profile.game_install_path,
                extra_args,
                include_workshop=include_workshop,
            )
            return ApiResponse.success( data={"runtime_session": session}, message=launch_message )
        except LaunchPreparationError as e:
            return self._build_launch_prepare_failure(profile_id, str(e))
        except Exception as e:
            logger.error("处理启动确认失败: %s", e, exc_info=True)
            failed_session = self._get_runtime_session_manager().mark_launch_failed("launch_warning_resolve_failed", str(tr("errors.game.launch_warning_resolve_failed", "处理启动确认失败。请重新尝试启动，或刷新当前环境状态后再试。")))
            return ApiResponse.error(
                "处理启动确认失败",
                data={"runtime_session": failed_session, "failure_reason": "launch_warning_resolve_failed"},
                code="GAME.LAUNCH.WARNING_RESOLVE_FAILED",
                detail=e,
                user_message=tr("errors.game.launch_warning_resolve_failed", "处理启动确认失败。请重新尝试启动，或刷新当前环境状态后再试。"),
            )

    @log_api_call
    def steam_process_status(self):
        """仅返回 Steam 进程状态，供等待 Steam 完全退出时轮询。"""
        try:
            running = bool(self.steam_mgr.is_steam_running())
            return ApiResponse.success({"running": running})
        except Exception as e:
            logger.error("获取 Steam 进程状态失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "获取 Steam 进程状态失败",
                code="STEAM.PROCESS_STATUS_FAILED",
                detail=e,
                user_message=tr("errors.steam.process_status_failed", "获取 Steam 进程状态失败。请稍后重试。"),
            )

    @log_api_call
    def steam_client_status(self):
        """获取 Steam 客户端当前状态。"""
        try:
            return ApiResponse.success(self._attach_steam_user_hint(self.steam_mgr.get_steam_client_status()))
        except Exception as e:
            logger.error("获取 Steam 客户端状态失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "获取 Steam 状态失败",
                code="STEAM.CLIENT_STATUS_FAILED",
                detail=e,
                user_message=tr("errors.steam.client_status_failed", "获取 Steam 状态失败。请确认 Steam 客户端可正常启动。"),
            )

    @log_api_call
    def profile_create_desktop_shortcut(self, profile_id: str):
        """为指定环境创建桌面快捷方式。"""
        try:
            if not profile_id: return ApiResponse.error(tr("api.profile.id_missing", "未指定 Profile ID"))

            profile = self.profile_mgr.get_profile(profile_id)
            check_install = PathChecker.check_install_path(profile.game_install_path)
            check_data = PathChecker.check_normal_path(profile.user_data_path)
            if not check_install.get('pass') or not check_data.get('pass'):
                msg = f"{check_install.get('msg', '')}\n{check_data.get('msg', '')}".strip()
                return ApiResponse.error(msg or tr("api.profile.shortcut_invalid_paths", "环境路径无效，无法创建快捷方式"))

            runtime_caps = self._resolve_profile_runtime_caps_from_profile(profile)
            prefer_steam_launch = bool(runtime_caps.get('steam_launch_enabled'))
            default_profile = self.profile_mgr.get_profile('default')
            same_install_as_default = os.path.normcase(os.path.normpath(profile.game_install_path)) == os.path.normcase(os.path.normpath(default_profile.game_install_path))
            steam_path_valid = bool(
                settings.config.steam_path
                and PathChecker.check_steam_path(settings.config.steam_path).get('pass', False)
            )
            effective_steam_shortcut = bool(prefer_steam_launch and steam_path_valid)
            if effective_steam_shortcut:
                extra_args = self.profile_mgr.get_launch_args(profile_id, include_executable=False)
                if same_install_as_default and bool(runtime_caps.get('is_steam_managed')):
                    shortcut = self.file_mgr.create_profile_desktop_shortcut(
                        profile=profile,
                        extra_args=extra_args,
                        prefer_steam_launch=True,
                        steam_exe_path=self.steam_mgr.steam_exe,
                        steam_app_id=RIMWORLD_STEAM_APP_ID_STR,
                    )
                    self.file_mgr.remove_existing_shortcut_variants(shortcut.get("shortcut_path", ""))
                    launch_mode = "steam_appid"
                    return ApiResponse.success(
                        data={
                            "profile_id": profile_id,
                            "shortcut_path": shortcut.get("shortcut_path"),
                            "target_path": shortcut.get("target_path"),
                            "arguments": shortcut.get("arguments", ""),
                            "launch_mode": launch_mode,
                            "launch_mode_label": str(tr("api.profile.launch_mode.steam_appid", "Steam 官方 AppID")),
                            "steam_path_valid": steam_path_valid,
                            "shortcut_kind": shortcut.get("shortcut_kind", "lnk"),
                        },
                        message=tr("api.profile.shortcut_created_steam_appid", "已在桌面创建环境快捷方式（Steam 官方 AppID）"),
                    )
                return ApiResponse.warning(
                    tr("api.profile.steam_shortcut_flow_required", "当前环境需要先注册 Steam 非 Steam 游戏条目，再由前端按流程等待 Steam 退出、写入配置并在 Steam 启动后确认稳定快捷方式 ID。"),
                    data={
                        "profile_id": profile_id,
                        "launch_mode": "Steam VDF",
                        "steam_path_valid": steam_path_valid,
                        "shortcut_kind": "steam_vdf_flow_required",
                    },
                )

            shortcut = self.file_mgr.create_profile_desktop_shortcut(
                profile=profile,
                extra_args=self.profile_mgr.get_launch_args(profile_id, include_executable=False),
                prefer_steam_launch=False,
                steam_exe_path=self.steam_mgr.steam_exe,
                steam_app_id=RIMWORLD_STEAM_APP_ID_STR,
            )
            self.file_mgr.remove_existing_shortcut_variants(shortcut.get("shortcut_path", ""))
            launch_mode = "game_executable"
            return ApiResponse.success(
                data={
                    "profile_id": profile_id,
                    "shortcut_path": shortcut.get("shortcut_path"),
                    "target_path": shortcut.get("target_path"),
                    "arguments": shortcut.get("arguments", ""),
                    "launch_mode": launch_mode,
                    "launch_mode_label": str(tr("api.profile.launch_mode.game_executable", "游戏本体")),
                    "steam_path_valid": steam_path_valid,
                    "shortcut_kind": shortcut.get("shortcut_kind", "lnk"),
                },
                message=(
                    tr("api.profile.shortcut_created_after_steam_fallback_game_executable", "当前未检测到有效 Steam 路径，已回退为环境快捷方式（游戏本体）")
                    if prefer_steam_launch and not steam_path_valid
                    else tr("api.profile.shortcut_created_game_executable", "已在桌面创建环境快捷方式（游戏本体）")
                ),
            )
        except Exception as e:
            logger.error("创建环境快捷方式失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "创建环境快捷方式失败",
                code="PROFILE.SHORTCUT_CREATE_FAILED",
                detail=e,
                context={"profile_id": profile_id},
                user_message=tr("errors.profile.shortcut_create_failed", "创建环境快捷方式失败。请检查桌面目录权限和环境路径配置。"),
            )

    @log_api_call
    def profile_register_steam_shortcut(self, profile_id: str):
        """为异路径 Steam 环境写入/更新 shortcuts.vdf 条目。"""
        try:
            if not profile_id:
                return ApiResponse.error(tr("api.profile.id_missing", "未指定 Profile ID"))
            if not is_windows():
                return ApiResponse.warning(
                    tr("api.profile.steam_shortcut_unsupported_platform", "当前平台暂不支持自动写入 Steam 非 Steam 快捷方式，请改用普通桌面快捷方式或手动在 Steam 中添加。"),
                    data={"action": "unsupported", "shortcut_kind": "unsupported_manual_only"},
                )

            profile = self.profile_mgr.get_profile(profile_id)
            runtime_caps = self._resolve_profile_runtime_caps_from_profile(profile)
            prefer_steam_launch = bool(runtime_caps.get('steam_launch_enabled'))
            if not prefer_steam_launch:
                return ApiResponse.error(tr("api.profile.steam_shortcut_not_enabled", "当前环境未启用 Steam 启动，无需注册 Steam 快捷方式"))

            default_profile = self.profile_mgr.get_profile('default')
            same_install_as_default = os.path.normcase(os.path.normpath(profile.game_install_path)) == os.path.normcase(os.path.normpath(default_profile.game_install_path))
            if same_install_as_default and bool(runtime_caps.get('is_steam_managed')):
                return ApiResponse.error(tr("api.profile.steam_shortcut_same_install", "当前环境与默认环境使用同一游戏本体，无需注册 Steam 非 Steam 快捷方式"))

            log_probe = self.steam_mgr.get_shortcut_log_probe(
                profile=profile,
                extra_args=self.profile_mgr.get_launch_args(profile_id, include_executable=False),
            )
            result = self.steam_mgr.register_profile_non_steam_shortcut(
                profile=profile,
                extra_args=self.profile_mgr.get_launch_args(profile_id, include_executable=False),
            )
            result["log_probe"] = log_probe
            return ApiResponse.success(result, message=tr("api.profile.steam_shortcut_registered", "已写入 Steam 快捷方式配置"))
        except Exception as e:
            logger.error("写入 Steam 快捷方式配置失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "写入 Steam 快捷方式配置失败",
                code="STEAM.SHORTCUT_REGISTER_FAILED",
                detail=e,
                context={"profile_id": profile_id},
                user_message=tr("errors.steam.shortcut_register_failed", "写入 Steam 快捷方式配置失败。请确认 Steam 已关闭或配置文件未被占用，并检查文件权限。"),
            )

    @log_api_call
    def profile_finalize_steam_shortcut(self, profile_id: str, log_probe: dict | None = None):
        """
        在 Steam 完全启动后静默等待稳定 ID，并创建桌面 `.url` 快捷方式。
        设计原则：
        1. “Steam 已启动但尚未产生日志中的 shortcut appid”属于正常处理中间态，不应反复抛 warning。
        2. 由后端内部负责等待与轮询，前端只展示步骤状态，避免 toast/日志刷屏。
        3. 仅在最终超时后才向前端返回 warning。
        """
        try:
            if not profile_id:
                return ApiResponse.error(tr("api.profile.id_missing", "未指定 Profile ID"))

            profile = self.profile_mgr.get_profile(profile_id)
            timeout_seconds = 60.0
            poll_interval_seconds = 1.0
            deadline = time.time() + timeout_seconds
            shortcut_status = {}
            launch_url = ''

            while time.time() < deadline:
                shortcut_status = self.steam_mgr.get_registered_profile_non_steam_shortcut(profile, log_probe=log_probe)
                launch_url = str(shortcut_status.get("launch_url") or '').strip()
                if launch_url:
                    break
                logger.debug(
                    "等待 Steam 生成稳定快捷方式 ID: profile=%s, user=%s, index=%s, appid=%s, source=%s",
                    profile_id,
                    shortcut_status.get("user_id"),
                    shortcut_status.get("entry_index"),
                    shortcut_status.get("appid"),
                    shortcut_status.get("source"),
                )
                time.sleep(poll_interval_seconds)

            if not launch_url:
                return ApiResponse.warning(
                    tr("api.profile.steam_shortcut_finalize_timeout", "Steam 已启动，但在限定时间内仍未生成可用的快捷方式 ID。可稍后重试，或检查 Steam 自定义游戏列表手动生成桌面快捷方式。"),
                    data={
                        **shortcut_status,
                        "timeout_seconds": timeout_seconds,
                    },
                )

            game_exe = GameManager.detect_executable(profile.game_install_path) or ""
            shortcut = self.file_mgr.create_profile_desktop_url_shortcut(
                profile=profile,
                launch_url=launch_url,
                icon_location=game_exe,
            )
            self.file_mgr.remove_existing_shortcut_variants(shortcut.get("shortcut_path", ""))
            return ApiResponse.success(
                data={
                    **shortcut_status,
                    "profile_id": profile_id,
                    "shortcut_path": shortcut.get("shortcut_path"),
                    "url": launch_url,
                    "shortcut_kind": shortcut.get("shortcut_kind", "url"),
                },
                message=tr("api.profile.steam_desktop_shortcut_created", "已创建 Steam 桌面快捷方式"),
            )
        except Exception as e:
            logger.error("确认 Steam 快捷方式失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "确认 Steam 快捷方式失败",
                code="STEAM.SHORTCUT_FINALIZE_FAILED",
                detail=e,
                context={"profile_id": profile_id},
                user_message=tr("errors.steam.shortcut_finalize_failed", "确认 Steam 快捷方式失败。请确认 Steam 已启动并完成登录，稍后重试。"),
            )
    

    # =========================================================================
    #  6. 文件与资源操作 (Files & Assets)
    # =========================================================================

    @log_api_call
    def path_check(self, path_type, path, force: bool = False):
        """
        检查指定路径类型是否正确
        :param path_type: 路径类型（game_install_path, game_config_path, workshop_mods_path, steam_path）
        :param path: 路径字符串
        """
        if not path_type or not path:
            return ApiResponse.error(tr("api.path.type_or_path_missing", "未指定路径类型或路径"))
        try:
            path = normalize_path_for_storage(path)
            if path_type == "game_install_path":
                res = PathChecker.check_install_path(path, force_steam_inspect=bool(force))
            elif path_type == "game_config_path":
                res = PathChecker.check_mods_config(path)
            elif path_type == "workshop_mods_path":
                res = PathChecker.check_workshop_path(path)
            elif path_type == "user_data_path":
                res = PathChecker.check_user_data_path(path)
            elif path_type == "steam_path":
                res = PathChecker.check_steam_path(path)
            elif path_type == "steamcmd_path":
                res = PathChecker.check_steamcmd_path(path)
            elif path_type == "texture_tools_path":
                res = PathChecker.check_texture_tools_path(path)
            else:
                res = PathChecker.check_normal_path(path)
            if isinstance(res, dict):
                data = res.get("data")
                if isinstance(data, dict):
                    data.setdefault("normalized_path", path)
                
        except Exception as e:
            return ApiResponse.error(
                "检查路径失败",
                code="PATH.CHECK_FAILED",
                detail=e,
                context={"path_type": path_type, "path": path},
                user_message=tr("errors.path.check_failed", "检查路径失败。请确认路径存在、权限可访问，并稍后重试。"),
            )
        
        return ApiResponse.success(res)
        
    @log_api_call
    def paths_check(self, paths_data: dict):
        """
        检查多个路径是否正确
        :param paths_data: 包含路径类型和路径字符串的字典
        """
        if not paths_data:
            return ApiResponse.error(tr("api.path.no_paths", "未指定任何路径信息"))
        info = {}
        try:
            normalized_data = {
                key: normalize_path_for_storage(value)
                for key, value in paths_data.items()
            }
            info = PathChecker.paths_check(normalized_data)
            for key, res in info.items():
                if isinstance(res, dict):
                    data = res.get("data")
                    normalized_path = normalized_data.get(key, "")
                    if isinstance(data, dict):
                        data.setdefault("normalized_path", normalized_path)
            return ApiResponse.success(info)
        except Exception as e:
            logger.error("批量检查路径失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "批量检查路径失败",
                code="PATH.BATCH_CHECK_FAILED",
                detail=e,
                user_message=tr("errors.path.batch_check_failed", "批量检查路径失败。请确认路径存在、权限可访问，并稍后重试。"),
            )
    
    @log_api_call
    def path_open(self, path: str):
        try:
            file_mgr.open_in_explorer(path)
            logger.info(f"打开路径: {path}")
            return ApiResponse.success()
        except Exception as e:
            logger.error(f"打开路径时出错: {e}", exc_info=True)
            return ApiResponse.error(
                "打开路径失败",
                code="PATH.OPEN_FAILED",
                detail=e,
                context={"path": path},
                user_message=tr("errors.path.open_failed", "打开路径失败。请确认路径存在且当前系统允许访问。"),
            )

    @log_api_call
    def path_open_file(self, path: str):
        try:
            file_mgr.open_file(path)
            logger.info(f"打开文件: {path}")
            return ApiResponse.success()
        except Exception as e:
            logger.error(f"打开文件时出错: {e}", exc_info=True)
            return ApiResponse.error(
                "打开文件失败",
                code="PATH.OPEN_FILE_FAILED",
                detail=e,
                context={"path": path},
                user_message=tr("errors.path.open_file_failed", "打开文件失败。请确认文件存在且有默认打开程序。"),
            )

    @log_api_call
    def path_read_text_file(self, path: str, max_bytes: int = 2 * 1024 * 1024):
        try:
            data = file_mgr.read_text_file(path, max_bytes=max_bytes)
            return ApiResponse.success(data)
        except Exception as e:
            logger.error(f"读取文本文件时出错: {e}", exc_info=True)
            return ApiResponse.error(
                "读取文本文件失败",
                code="PATH.READ_TEXT_FAILED",
                detail=e,
                context={"path": path},
                user_message=tr("errors.path.read_text_failed", "读取文本文件失败。请确认文件存在、编码可读取且未超过大小限制。"),
            )
    
    @log_api_call
    def path_delete(self, path: str, force: bool = False):
        """删除文件/文件夹"""
        try:
            res = self._delete_paths(path, force=force)
            if res['paths'] and res['success_count'] <= 0 and not res['errors']:
                return ApiResponse.warning(tr("api.path.not_found_or_not_deletable", "路径不存在或无法删除"), data=res)
            return self._build_delete_response(tr("api.path.target_name", "路径"), 1 if res['paths'] else 0, res)
        except Exception as e:
            return ApiResponse.error(
                "删除路径失败",
                code="PATH.DELETE_FAILED",
                detail=e,
                context={"path": path, "force": force},
                user_message=tr("errors.path.delete_failed", "删除路径失败。请检查文件是否被占用、路径权限和回收站状态。"),
            )
    
    @log_api_call
    def paths_delete(self, paths: List[str], force: bool = False):
        """批量删除文件/文件夹"""
        try:
            res = self._delete_paths(paths, force=force)
            return self._build_delete_response(tr("api.path.target_name", "路径"), len(res['paths']), res)
        except Exception as e:
            return ApiResponse.error(
                "批量删除路径失败",
                code="PATH.BATCH_DELETE_FAILED",
                detail=e,
                context={"force": force},
                user_message=tr("errors.path.batch_delete_failed", "批量删除路径失败。请检查文件是否被占用、路径权限和回收站状态。"),
            )
    
    @log_api_call
    def folder_select_dialog(self, initial_dir: str = ''):
        """
        打开系统原生的文件夹选择框
        """
        try:
            folder = file_mgr.select_folder_dialog(initial_dir)
            if folder: return ApiResponse.success(normalize_path_for_storage(folder))
        except Exception as e:
            return ApiResponse.error(
                "选择文件夹失败",
                code="DIALOG.FOLDER_SELECT_FAILED",
                detail=e,
                user_message=tr("errors.dialog.folder_select_failed", "选择文件夹失败。请稍后重试。"),
            )
        return ApiResponse.warning(tr("api.file.no_folder_selected", "未选择文件夹"))
    
    @log_api_call
    def file_select_dialog(
        self,
        initial_dir: str = '',
        file_types = (
            'Load Order Files (*.xml;*.rws;*.rml;*.json;*.txt;*.list)',
            'All Files (*.*)',
        ),
    ):
        """
        打开系统原生的文件选择框
        """
        try:
            file = file_mgr.select_file_dialog(initial_dir, file_types)
            if file: return ApiResponse.success(normalize_path_for_storage(file))
        except Exception as e:
            return ApiResponse.error(
                "选择文件失败",
                code="DIALOG.FILE_SELECT_FAILED",
                detail=e,
                user_message=tr("errors.dialog.file_select_failed", "选择文件失败。请稍后重试。"),
            )
        return ApiResponse.warning(tr("api.file.no_file_selected", "未选择文件"))

    @log_api_call
    def file_save_dialog( self, initial_dir: str = '',  default_filename: str = 'output.xml', file_types = ('XML Files (*.xml)', 'RML Files (*.rml)', 'All Files (*.*)')):
        """
        打开系统原生的文件保存框
        """
        try:
            file = file_mgr.save_file_dialog(initial_dir, default_filename, file_types)
            if file: return ApiResponse.success(normalize_path_for_storage(file))
        except Exception as e:
            return ApiResponse.error(
                "选择保存文件失败",
                code="DIALOG.FILE_SAVE_FAILED",
                detail=e,
                user_message=tr("errors.dialog.file_save_failed", "选择保存文件失败。请稍后重试。"),
            )
        return ApiResponse.warning(tr("api.file.no_file_selected", "未选择文件"))

    def _default_image_save_filename(self, filename: str = "", mime_type: str = "") -> str:
        raw_name = str(filename or "").strip()
        suffix = Path(raw_name).suffix.lower()
        default_suffix = IMAGE_SAVE_MIME_EXTENSIONS.get(str(mime_type or "").split(";")[0].lower(), ".png")
        stem = FileManager.sanitize_filename(Path(raw_name).stem or "image").strip() or "image"
        if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
            suffix = default_suffix
        return f"{stem}{suffix}"

    def _ensure_image_save_extension(self, target_path: str, default_filename: str) -> str:
        path = Path(str(target_path or "").strip())
        if path.suffix:
            return str(path)
        default_suffix = Path(default_filename).suffix or ".png"
        return str(path.with_suffix(default_suffix))

    @log_api_call
    def image_save_as(self, payload: dict | None = None):
        """保存前端当前预览的图片内容。"""
        payload = payload or {}
        try:
            content_base64 = str(payload.get("content_base64") or "")
            if not content_base64:
                return ApiResponse.warning(tr("api.image.no_content_to_save", "没有可保存的图片内容"))
            image_bytes = base64.b64decode(content_base64)
            if not image_bytes:
                return ApiResponse.warning(tr("api.image.content_empty", "图片内容为空"))

            default_filename = self._default_image_save_filename(
                payload.get("filename") or "",
                payload.get("mime_type") or "",
            )
            target_path = file_mgr.save_file_dialog(
                initial_dir=str(DATA_DIR),
                default_filename=default_filename,
                file_types=IMAGE_SAVE_FILE_TYPES,
            )
            if not target_path:
                return ApiResponse.warning(tr("api.common.cancelled", "已取消"))

            target = Path(self._ensure_image_save_extension(target_path, default_filename))
            target.parent.mkdir(parents=True, exist_ok=True)
            # 图片字节来自前端已经加载成功的预览图，后端只负责落盘，不再重新请求网络资源。
            target.write_bytes(image_bytes)
            return ApiResponse.success({
                "path": normalize_path_for_storage(str(target)),
                "size": len(image_bytes),
            }, message=tr("api.image.saved", "图片已保存"))
        except Exception as e:
            logger.error("图片另存为失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "图片另存为失败",
                code="IMAGE.SAVE_AS_FAILED",
                detail=e,
                user_message=tr("errors.image.save_as_failed", "图片另存为失败。请检查目标目录权限、磁盘空间或文件名是否有效。"),
            )

    @log_api_call
    def recommendation_export(self, payload: dict | None = None):
        """导出选中模组推荐介绍。"""
        payload = payload or {}
        try:
            export_format = str(payload.get("format") or "txt").strip().lower()
            if export_format in {"clipboard"}:
                # 剪贴板内容返回给前端写入，避免后端直接操作系统剪贴板带来权限差异。
                return ApiResponse.success(self.recommendation_export_mgr.export(payload), message=tr("api.recommendation.text_generated", "已生成推荐文本"))

            if export_format in {"markdown", "image"}:
                # Markdown 需要同级 img 目录，纯图片会生成多个文件，所以这里选择目标文件夹。
                target_dir = file_mgr.select_folder_dialog(self._get_default_desktop_dir())
                if not target_dir:
                    return ApiResponse.warning(tr("api.common.cancelled", "已取消"))
                result = self.recommendation_export_mgr.export(payload, target_dir=target_dir)
                return ApiResponse.success(result, message=tr("api.export.done", "导出成功"))

            # TXT/DOCX/PDF 都是单文件导出，先用后端生成默认文件名和文件类型过滤器。
            default_filename = self.recommendation_export_mgr.default_filename(payload)
            file_types = self.recommendation_export_mgr.file_types_for_format(export_format)
            target_path = file_mgr.save_file_dialog(
                initial_dir=self._get_default_desktop_dir(),
                default_filename=default_filename,
                file_types=file_types,
            )
            if not target_path:
                return ApiResponse.warning(tr("api.common.cancelled", "已取消"))
            # 保存对话框可能被用户手动删掉扩展名，导出前统一补齐，避免生成未知类型文件。
            target_path = self.recommendation_export_mgr.ensure_extension(target_path, export_format)
            result = self.recommendation_export_mgr.export(payload, target_path=target_path)
            return ApiResponse.success(result, message=tr("api.export.done", "导出成功"))
        except Exception as e:
            logger.error("推荐导出失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "推荐导出失败",
                code="RECOMMENDATION.EXPORT_FAILED",
                detail=e,
                user_message=tr("errors.recommendation.export_failed", "推荐导出失败。请检查目标目录权限、磁盘空间和所选模组数据状态。"),
            )
    
    @log_api_call
    def localize_workshop_mods(self, path_hashes: List[str], store: str = 'workshop', conflict_action: str = ''):
        """
        将指定副本本地化或同步为本地共存模组，并推送实时进度。
        这里使用 path_hash 精确定位副本，避免共存场景下 workshop_id/package_id 指向不唯一。
        """
        cfg = settings.config
        local_root = self.active_context.local_mods_path if self.active_context else ""
        if not local_root: return ApiResponse.error(tr("api.workspace.local_mods_path_missing", "未指定本地模组路径"))

        normalized_hashes = [str(item or "").strip() for item in path_hashes if str(item or "").strip()]
        if not normalized_hashes:
            return ApiResponse.warning(tr("api.workspace.no_localizable_mods", "没有可同步的 {store} 模组", store=store))

        # 使用 path_hash 锁定当前副本，并在 DAO 内按当前 Profile 路径范围二次约束。
        query = ModDAO.get_localizable_assets(self.active_context, normalized_hashes, store)
        try:
            res = file_mgr.localize_workshop_mods(query, local_root, cfg.coexist_mod_folder_name_type, conflict_action)
            if not res: return ApiResponse.warning(tr("api.workspace.no_localizable_mods", "没有可同步的 {store} 模组", store=store))
            if isinstance(res, dict) and res.get("requires_conflict_action"):
                return ApiResponse.success(res, message=tr("api.workspace.localize_conflict_found", "有同名目录需要确认"))
        except Exception as e:
            logger.error("启动本地共存任务失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "本地共存任务失败",
                code="WORKSPACE.LOCALIZE_FAILED",
                detail=e,
                context={"store": store},
                user_message=tr("errors.workspace.localize_failed", "本地共存任务启动失败。请检查目标库路径、文件权限和磁盘空间。"),
            )
        
        return ApiResponse.success({"task_id": res}, message=tr("api.workspace.localize_started", "本地共存任务已在后台启动"))
    
    @log_api_call
    def workspace_transfer_mods(self, path_hashes: list, target_store: str, mode: str = 'copy'):
        """
        跨库转移模组 (复制 / 移动)
        :param target_store: 'local' 或 'self'
        :param mode: 'copy' 或 'move'
        """
        if not self.active_context: return ApiResponse.error(tr("api.profile.context_not_specified", "未指定环境"))
        # 1. 拦截非法目标
        # if target_store == 'workshop':
        #     return ApiResponse.error("为了保证 Steam 同步机制不被破坏，禁止手动向创意工坊目录导入文件。")
        # 2. 确定目标根目录
        target_root = ""
        if target_store == 'local':
            target_root = self.active_context.local_mods_path
        elif target_store == 'self':
            target_root = settings.config.self_mods_path
        elif target_store == 'workshop':
            target_root = settings.config.workshop_mods_path
        if not target_root or not os.path.exists(target_root):
            return ApiResponse.error(
                "目标目录未配置或不存在",
                code="WORKSPACE.TRANSFER_TARGET_MISSING",
                context={"target_store": target_store},
                user_message=tr("errors.workspace.transfer_target_missing", "目标目录未配置或不存在。请先在设置中确认本地模组目录或管理器模组目录可用。"),
            )
        # 3. 查出源文件信息
        source_mods = ModAsset.select(ModAsset.path_hash, ModAsset.path, ModAsset.package_id, ModAsset.store, ModAsset.name).where(ModAsset.path_hash.in_(path_hashes)).dicts() # type: ignore
        source_mods = list(source_mods)
        if not source_mods: return ApiResponse.error(tr("api.workspace.transfer_source_missing", "未找到指定的源文件"))
        # 4. 执行物理操作
        import shutil
        task_id = uuid.uuid4().hex
        action_title = tr("api.workspace.transfer_action_move", "移动模组") if mode == 'move' else tr("api.workspace.transfer_action_copy", "复制模组")
        EventBus.resume()
        EventBus.emit_progress(
            task_id,
            "file-transfer",
            status="pending",
            progress=0,
            message=tr("api.workspace.transfer_preparing", "准备{action}...", action=action_title),
            metrics={"title": action_title, "current": 0, "total": len(source_mods), "mode": mode, "target_store": target_store},
        )
        success_count = 0
        errors = []
        moved_records = []
        total_mods = max(len(source_mods), 1)
        for index, mod in enumerate(source_mods, start=1):
            src_path = mod['path']
            EventBus.emit_progress(
                task_id,
                "file-transfer",
                status="running",
                progress=min(95, int((index - 1) / total_mods * 90) + 5),
                message=tr("api.workspace.transfer_running", "正在{action}: {name}", action=action_title, name=mod.get('name') or os.path.basename(src_path)),
                metrics={"title": action_title, "current": index, "total": len(source_mods), "mode": mode, "target_store": target_store},
            )
            # 防御：禁止对工坊项目执行 Move 操作
            current_mode = mode
            if mod['store'] == 'workshop' and mode == 'move':
                current_mode = 'copy' # 强制降级为复制
            # 生成目标文件夹名称
            # 策略：如果是去 Local，遵循命名设置；如果是去 Self，且有 workshop_id，最好以 ID 命名
            if target_store == 'self' and mod.get('workshop_id'):
                folder_name = mod['workshop_id']
            else:
                # 简单处理：使用原始文件夹名。如果你想更智能，可以调用 file_mgr.generate_folder_name
                folder_name = os.path.basename(src_path)
            dst_path = os.path.join(target_root, folder_name)
            # 防止重名覆盖
            counter = 1
            while os.path.exists(dst_path):
                dst_path = os.path.join(target_root, f"{folder_name}_{counter}")
                counter += 1
            try:
                if current_mode == 'move':
                    shutil.move(src_path, dst_path)
                    moved_records.append({
                        "old_path_hash": mod['path_hash'],
                        "new_path": dst_path,
                        "target_store": target_store,
                    })
                else:
                    shutil.copytree(src_path, dst_path)
                success_count += 1
            except Exception as e:
                logger.error("转移模组文件失败: name=%s path=%s error=%s", mod.get("name"), src_path, e, exc_info=True)
                item_message = tr("api.workspace.transfer_item_failed", "处理失败，请检查源目录、目标目录和文件权限。")
                errors.append(f"{mod['name']}: {item_message}")
        
        # 物理操作完成后，同步更新数据库记录，避免前端全量扫描
        with db.atomic():
            for record in moved_records:
                if mode == 'move':
                    # 如果是移动，更新 path 和 store
                    # 注意：path_hash 也要按实际落地路径重新生成，避免重名避让后数据库指向旧目录名。
                    new_path = normalize_path_for_storage(record["new_path"])
                    new_hash = generate_path_hash(new_path)
                    ModAsset.update(
                        path=new_path,
                        path_hash=new_hash,
                        store=record["target_store"]
                    ).where(ModAsset.path_hash == record["old_path_hash"]).execute()

        msg = tr("api.workspace.transfer_done", "成功转移 {count} 个模组。", count=success_count)
        if errors:
            msg += tr("api.workspace.transfer_failed_suffix", " {count} 个失败。", count=len(errors))
            EventBus.emit_progress(
                task_id,
                "file-transfer",
                status="failed" if success_count <= 0 else "success",
                progress=100,
                message=msg,
                metrics={"title": action_title, "current": len(source_mods), "total": len(source_mods), "success_count": success_count, "error_count": len(errors)},
            )
            return ApiResponse.warning(msg, data={"errors": errors})
        
        EventBus.emit_progress(
            task_id,
            "file-transfer",
            status="success",
            progress=100,
            message=msg,
            metrics={"title": action_title, "current": len(source_mods), "total": len(source_mods), "success_count": success_count, "error_count": 0},
        )
        return ApiResponse.success(message=msg)
    
    
    # =========================================================================
    #  7. 排序与管理 (Sort & Rule Management)
    # =========================================================================

    @log_api_call
    def auto_sort_mods(self, active_ids: List[str]):
        """
        前端点击“自动排序”时调用
        """
        try:
            canonical_active_ids, preferred_tokens = self._canonicalize_load_order_ids(active_ids)
            result = self.sorter.sort(canonical_active_ids, preferred_tokens=preferred_tokens) if self.sorter else {}
            if not result: return ApiResponse.error(tr("api.sort.engine_not_initialized", "排序失败，排序引擎未初始化"))
            result["sorted_ids"] = self._restore_load_order_tokens(result.get("sorted_ids", []), preferred_tokens)
            result["auto_activated"] = self._restore_load_order_tokens(result.get("auto_activated", []), preferred_tokens)
            # result 包含: sorted_ids, auto_activated, warnings
            msg = tr("api.sort.done", "排序完成")
            if result.get('auto_activated'):
                msg += tr("api.sort.auto_activated_suffix", "（自动激活了 {count} 个联锁项）", count=len(result['auto_activated']))
            
            return ApiResponse.success(result, msg)
        except Exception as e:
            logger.error("自动排序失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "自动排序失败",
                code="SORT.AUTO_SORT_FAILED",
                detail=e,
                context={"active_count": len(active_ids or [])},
                user_message=tr("errors.sort.auto_sort_failed", "自动排序失败。请检查规则配置和当前激活列表状态。"),
            )
    
    @log_api_call
    def smart_insert_mod_in_actives(self, package_ids: List[str], current_active_ids: List[str]):
        """
        智能插入模组到激活列表中
        前端点击“智能插入”时调用
        """
        if not package_ids or current_active_ids is None:
            return ApiResponse.error(tr("api.sort.smart_insert_missing_input", "请输入模组 ID 或当前激活列表"))
        if not self.sorter:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            canonical_target_ids, target_token_map = self._canonicalize_load_order_ids(package_ids)
            canonical_current_ids, current_token_map = self._canonicalize_load_order_ids(current_active_ids)
            context_mods = ModDAO.get_profile_mods(self.active_context)
            mod_map = _build_mod_map_for_load_order_tokens(context_mods, {**current_token_map, **target_token_map})
            final_ids = self.sorter.smart_insert_mods(canonical_target_ids, canonical_current_ids, mod_map)
            final_ids = self._restore_load_order_tokens(final_ids, {**current_token_map, **target_token_map})
            return ApiResponse.success(data=final_ids) if final_ids else ApiResponse.error(tr("api.sort.smart_insert_failed", "插入失败"))
        except Exception as e:
            return ApiResponse.error(
                "智能插入失败",
                code="SORT.SMART_INSERT_FAILED",
                detail=e,
                context={"package_ids": package_ids, "current_active_count": len(current_active_ids or [])},
                user_message=tr("errors.sort.smart_insert_failed", "智能插入失败。请检查目标 Mod ID、当前激活列表和规则配置。"),
            )
    
    @log_api_call
    def rules_get_all(self):
        """
        获取所有规则（用于规则管理界面显示）
        前端需要完整数据来支持搜索和查看
        """
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        return ApiResponse.success({
            "community_rules": self.sorter.rule_mgr.community_rules, # 返回完整字典
            "community_rules_update_time": self.sorter.rule_mgr.community_rules_update_time,
            "workshop_rules": self.sorter.rule_mgr.get_workshop_rules(),
            "workshop_rules_update_time": self.workshop_db_mgr.get_workshopdb_update_time() if self.workshop_db_mgr else 0,
            "user_mod_rules": self.sorter.rule_mgr.user_mod_rules,
            "user_dynamic_rules": self.sorter.rule_mgr.user_dynamic_rules,
            "settings": self.sorter.rule_mgr.settings,
        })

    @log_api_call
    def rule_update_user_mod(self, package_id: str, rule_content: dict):
        """保存单个规则"""
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.update_user_mod_rule(package_id, rule_content)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.save_failed", "保存失败"))
        except Exception as e:
            return ApiResponse.error(
                "保存用户规则失败",
                code="RULE.USER_MOD_SAVE_FAILED",
                detail=e,
                context={"package_id": package_id},
                user_message=tr("errors.rule.user_mod_save_failed", "保存用户规则失败。请检查规则内容和规则文件权限。"),
            )
    
    @log_api_call
    def rule_set_user_mod_absolute_position(self, package_id: str, position: str, comment: str = ""):
        """ position: 'top', 'bottom', 或 'none' """
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.set_user_mod_absolute_position(package_id, position, comment)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.save_failed", "保存失败"))
        except Exception as e:
            return ApiResponse.error(
                "保存固定位置规则失败",
                code="RULE.USER_MOD_POSITION_FAILED",
                detail=e,
                context={"package_id": package_id, "position": position},
                user_message=tr("errors.rule.user_mod_position_failed", "保存固定位置规则失败。请检查规则配置文件是否可写。"),
            )
    
    @log_api_call
    def rule_delete_user_mod(self, package_id: str):
        """删除单个规则"""
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.delete_user_mod_rule(package_id)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.delete_failed", "删除失败"))
        except Exception as e:
            return ApiResponse.error(
                "删除用户规则失败",
                code="RULE.USER_MOD_DELETE_FAILED",
                detail=e,
                context={"package_id": package_id},
                user_message=tr("errors.rule.user_mod_delete_failed", "删除用户规则失败。请检查规则配置文件是否可写。"),
            )

    @log_api_call
    def rule_set_language_pack_owner_override(self, package_id: str, owner_ids: list[str], replace: bool = False):
        """设置语言包归属手动覆盖。"""
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.set_language_pack_owner_override(package_id, owner_ids, replace)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.save_failed", "保存失败"))
        except Exception as e:
            return ApiResponse.error(
                "保存语言包归属规则失败",
                code="RULE.LANGUAGE_PACK_OWNER_FAILED",
                detail=e,
                context={"package_id": package_id, "owner_ids": owner_ids, "replace": replace},
                user_message=tr("errors.rule.language_pack_owner_failed", "保存语言包归属规则失败。请检查规则配置文件是否可写。"),
            )
    
    @log_api_call
    def rule_get_settings(self):
        """获取规则系统的全局设置 (开关状态、黑名单等)"""
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        return ApiResponse.success(self.sorter.rule_mgr.settings)

    def change_rule_source_priority(self, rules_sources: List[str]):
        """
        改变规则来源的优先级
        rules_sources: 按优先级排序的规则来源列表
        """
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.change_rule_source_priority(rules_sources)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.setting_failed", "设置失败"))
        except Exception as e:
            return ApiResponse.error(
                "保存规则来源优先级失败",
                code="RULE.SOURCE_PRIORITY_FAILED",
                detail=e,
                context={"rules_sources": rules_sources},
                user_message=tr("errors.rule.source_priority_failed", "保存规则来源优先级失败。请检查规则配置文件是否可写。"),
            )
    
    @log_api_call
    def rule_global_enable(self, key: str, enabled: bool):
        """
        设置全局开关
        key: 'community_mod_rules_enabled' | 'user_mod_rules_enabled' | 'dynamic_rules_enabled'
        """
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.set_global_setting(key, enabled)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.setting_failed_invalid_key", "设置失败：无效的 Key"))
        except Exception as e:
            return ApiResponse.error(
                "保存规则全局开关失败",
                code="RULE.GLOBAL_ENABLE_FAILED",
                detail=e,
                context={"key": key, "enabled": enabled},
                user_message=tr("errors.rule.global_enable_failed", "保存规则开关失败。请检查规则配置文件是否可写。"),
            )

    @log_api_call
    def rule_toggle_mod(self, rule_type: str, package_id: str, exclude: bool):
        """
        针对单个 Mod 禁用/启用用户自定义单项规则 (黑名单操作)
        """
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            if (rule_type == 'user'):
                success = self.sorter.rule_mgr.toggle_user_mod_rule_exclusion(package_id, exclude)
            elif (rule_type == 'community'):
                success = self.sorter.rule_mgr.toggle_community_mod_exclusion(package_id, exclude)
            elif (rule_type == 'workshop'):
                success = self.sorter.rule_mgr.toggle_workshop_mod_exclusion(package_id, exclude)
            else:
                return ApiResponse.error(tr("api.rule.invalid_rule_type", "操作失败：无效的 Rule Type"))
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.operation_failed", "操作失败"))
        except Exception as e:
            logger.error("切换 Mod 规则状态失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "切换 Mod 规则状态失败",
                code="RULE.MOD_TOGGLE_FAILED",
                detail=e,
                context={"rule_type": rule_type, "package_id": package_id, "exclude": exclude},
                user_message=tr("errors.rule.mod_toggle_failed", "切换 Mod 规则状态失败。请检查规则配置文件是否可写。"),
            )
    
    @log_api_call
    def rule_toggle_dynamic(self, rule_id: str, enabled: bool):
        """切换动态规则的启用状态"""
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.toggle_dynamic_rule(rule_id, enabled)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.toggle_failed", "切换失败"))
        except Exception as e:
            return ApiResponse.error(
                "切换动态规则失败",
                code="RULE.DYNAMIC_TOGGLE_FAILED",
                detail=e,
                context={"rule_id": rule_id, "enabled": enabled},
                user_message=tr("errors.rule.dynamic_toggle_failed", "切换动态规则失败。请检查规则配置文件是否可写。"),
            )
    
    @log_api_call
    def rule_update_dynamic(self, rule_obj: dict):
        """保存动态规则"""
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.upsert_dynamic_rule(rule_obj)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.save_failed", "保存失败"))
        except Exception as e:
            return ApiResponse.error(
                "保存动态规则失败",
                code="RULE.DYNAMIC_SAVE_FAILED",
                detail=e,
                context={"rule_id": (rule_obj or {}).get("id") if isinstance(rule_obj, dict) else None},
                user_message=tr("errors.rule.dynamic_save_failed", "保存动态规则失败。请检查规则内容和规则文件权限。"),
            )

    @log_api_call
    def rule_delete_dynamic(self, rule_id: str):
        """删除动态规则"""
        if not self.sorter or not self.sorter.rule_mgr:
            return ApiResponse.error(tr("api.rule.engine_not_initialized", "规则引擎未初始化"))
        try:
            success = self.sorter.rule_mgr.delete_dynamic_rule(rule_id)
            return ApiResponse.success() if success else ApiResponse.error(tr("api.common.delete_failed", "删除失败"))
        except Exception as e:
            return ApiResponse.error(
                "删除动态规则失败",
                code="RULE.DYNAMIC_DELETE_FAILED",
                detail=e,
                context={"rule_id": rule_id},
                user_message=tr("errors.rule.dynamic_delete_failed", "删除动态规则失败。请检查规则配置文件是否可写。"),
            )

    @log_api_call
    def rule_export_bundle(self, dynamic_rule_ids: List[str], initial_dir: str = ''):
        """
        规则中心导出入口。
        界面保持不变，底层改为统一数据包的规则预设。
        """
        return self.data_bundle_export({
            "preset": "rules",
            "module_keys": list(DataBundleManager.RULE_PRESET),
            "dynamic_rule_ids": list(dynamic_rule_ids or []),
            "filename": f"RimCrow_Rules_{datetime.now().strftime('%Y%m%d')}{DataBundleManager.FILE_EXTENSION}",
        })

    @log_api_call
    def rule_import_bundle(self):
        """规则中心导入入口，同时兼容旧版 JSON 规则包。"""
        try:
            path = file_mgr.select_file_dialog(str(DATA_DIR), file_types=(
                _build_dialog_file_type_label(
                    'RimCrow Data Package',
                    [DataBundleManager.FILE_EXTENSION, *DataBundleManager.LEGACY_FILE_EXTENSIONS, '.json'],
                ),
                'All Files (*.*)',
            ))
            if path:
                import_result = self.data_bundle_mgr.import_bundle(
                    path,
                    module_keys=list(DataBundleManager.RULE_PRESET),
                    default_profile_mode="clone",
                )
                warnings = import_result.get("warnings", [])
                message = tr("api.rule.import_done", "规则包导入成功")
                if warnings:
                    message = tr("api.rule.import_done_with_warnings", "规则包导入成功，附带 {count} 条提示。", count=len(warnings))
                return ApiResponse.success(data=import_result, message=message)
            return ApiResponse.warning(tr("api.common.cancelled", "已取消"))
        except Exception as e:
            logger.error("导入规则包失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "导入规则包失败",
                code="RULE.IMPORT_FAILED",
                detail=e,
                user_message=tr("errors.rule.import_failed", "导入规则包失败。请确认文件完整、格式正确。"),
            )
    
    @log_api_call
    def update_community_rule(self):
        """兼容旧入口：统一转发到外置数据更新管线。"""
        return self.update_external_db("community_rules")

    
    # =========================================================================
    #  8. 日志管理 (Log Management)
    # =========================================================================

    def _resolve_game_log_scope(self, profile_scope: str = "active") -> tuple[GameLogManager | None, str, bool, str | None]:
        if not self.game_log_mgr:
            return None, "", False, None
        normalized_scope = str(profile_scope or "active").strip().lower() or "active"
        if normalized_scope != "runtime":
            active_root = str(getattr(getattr(self, "active_context", None), "user_data_path", "") or "").strip()
            return self.game_log_mgr, active_root, False, None

        game_monitor = getattr(self, "game_monitor", None)
        runtime_session = game_monitor.get_runtime_session() if game_monitor and hasattr(game_monitor, "get_runtime_session") else None
        if runtime_session is None:
            return self.game_log_mgr, str(getattr(getattr(self, "active_context", None), "user_data_path", "") or "").strip(), False, None
        runtime_profile_id = str(getattr(runtime_session, "profile_id", "") or "").strip() or "default"
        player_only = bool(
            getattr(runtime_session, "source", "") == "external"
            and runtime_profile_id == "default"
            and not str(getattr(getattr(self, "active_context", None), "user_data_path", "") or "").strip()
        )
        try:
            runtime_context = self.profile_mgr.build_profile_context(runtime_profile_id)
            runtime_root = str(getattr(runtime_context, "user_data_path", "") or "").strip()
            runtime_version = str(getattr(runtime_context, "game_version", "") or "").strip()
        except Exception:
            runtime_root = ""
            runtime_version = ""
        return self.game_log_mgr, runtime_root, player_only, runtime_version

    def get_log_files(self, log_type='game', profile_scope: str = "active"):
        """ 获取指定类型的日志文件列表 ('app' 或 'game') """
        try:
            if log_type == 'app':
                files = app_log_reader.get_log_files()
            else:
                manager, user_data_root, player_only, game_version = self._resolve_game_log_scope(profile_scope=profile_scope)
                if not manager:
                    return ApiResponse.warning(tr("api.log.game_not_ready_for_files", "游戏环境未就绪，无法获取游戏日志"))
                files = manager.get_log_files_for_root(user_data_root=user_data_root, player_only=player_only, game_version=game_version)
                
            return ApiResponse.success(files)
        except Exception as e:
            logger.error("获取日志文件列表失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "获取日志文件列表失败",
                code="LOG.FILES_LOAD_FAILED",
                detail=e,
                context={"log_type": log_type, "profile_scope": profile_scope},
                user_message=tr("errors.log.files_load_failed", "获取日志文件列表失败。请确认日志目录可访问。"),
            )

    def read_log_page(self, log_type: str, filename: str, page: int = 1, page_size: int = 1000, profile_scope: str = "active"):
        """ 分页读取日志 """
        try:
            if log_type == 'app':
                result = app_log_reader.read_log_page(filename, page, page_size)
            else:
                manager, user_data_root, _player_only, game_version = self._resolve_game_log_scope(profile_scope=profile_scope)
                if not manager:
                    return ApiResponse.warning(tr("api.log.game_not_ready_for_read", "游戏环境未就绪，无法读取游戏日志"))
                result = manager.read_log_page_for_root(filename, user_data_root=user_data_root, page=page, page_size=page_size, game_version=game_version)
                
            if 'error' in result:
                return ApiResponse.error(
                    "读取日志分页失败",
                    code="LOG.PAGE_READ_FAILED",
                    context={"log_type": log_type, "filename": filename},
                    user_message=_default_user_error_message(result["error"]),
                )
            return ApiResponse.success(result)
        except Exception as e:
            logger.error("读取日志分页失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "读取日志失败",
                code="LOG.PAGE_READ_EXCEPTION",
                detail=e,
                context={"log_type": log_type, "filename": filename},
                user_message=tr("errors.log.page_read_failed", "读取日志失败。文件可能已被清理、移动或暂时无法访问，请刷新日志列表后重试。"),
            )
    
    
    # =========================================================================
    #  9. 网络与下载管理 (Download Management)
    # =========================================================================
    
    @log_api_call
    def download_file(self, url: str, target_dir = None, filename = None):
        """
        通用文件下载接口
        :param url: 下载链接 (支持 GitHub blob)
        :param target_dir: 目标目录 (如果不传，默认下载到 Downloads 或 Temp)
        :param filename: 重命名文件名
        """
        if not target_dir:
            # 默认下载到应用目录下的 Downloads
            target_dir = str(HOME_DIR / 'Downloads')
            os.makedirs(target_dir, exist_ok=True)

        candidates = self.github_mgr._github_download_candidates(url)
        if not candidates:
            return ApiResponse.error(tr("errors.network.request_invalid", "请求参数无效。请检查输入内容或配置后重试。"))
        capability = self.github_mgr.github_url_capability(url) or "raw"
        url, *fallback_urls = candidates
        task_id = self.download_mgr.add_task(
            url, target_dir, filename, fallback_urls=fallback_urls,
            on_source_result=lambda source, success: self.github_mgr.record_mirror_result(source, success=success, capability=capability),
        )
        return ApiResponse.success({"task_id": task_id}, tr("api.download.task_added", "下载任务已添加"))

    @log_api_call
    def open_sub_browser(self, url='', title = 'RimCrow'):
        """打开或更新 浏览器子窗口"""
        if self.is_browser_runtime() or not self._window:
            target_url = build_sub_browser_target_url(self._browser_base_url, url, title) if self.is_browser_runtime() else str(url or "")
            if target_url:
                webbrowser.open(target_url)
            return ApiResponse.success({"url": target_url or str(url or "")})
        if not self.browser_window: 
            self.browser_window = SubBrowserManager(self)
        self.browser_window.open(url, title)
        return ApiResponse.success()

    @log_api_call
    def open_external_url(self, url=''):
        """强制在系统默认浏览器中打开链接。"""
        target_url = str(url or "").strip()
        if not target_url:
            return ApiResponse.error(tr("api.uri.no_url_to_open", "没有可打开的网址。"))
        webbrowser.open(target_url)
        return ApiResponse.success({"url": target_url})

    @log_api_call
    def open_system_uri(self, uri=''):
        """通过系统分发 URI，供 Steam 等自定义协议统一复用。"""
        target_uri = str(uri or "").strip()
        if not target_uri:
            return ApiResponse.error(tr("api.uri.no_link_to_open", "没有可打开的链接。"))
        try:
            open_uri(target_uri)
            return ApiResponse.success({"uri": target_uri})
        except Exception as e:
            logger.warning("通过系统打开 URI 失败: uri=%s 错误=%s", target_uri, e, exc_info=True)
            return ApiResponse.error(
                "无法通过系统打开当前链接",
                code="URI.OPEN_FAILED",
                detail=e,
                context={"uri": target_uri},
                user_message=tr("errors.uri.open_failed", "无法通过系统打开当前链接。请确认系统协议关联正常或稍后重试。"),
            )

    @log_api_call
    def workshop_browser_action(self, action: str, workshop_id: str = "", target_url: str = ""):
        normalized_action = str(action or "").strip().lower()
        normalized_workshop_id = str(workshop_id or "").strip()
        normalized_target_url = str(target_url or "").strip()

        if normalized_action == "open_in_steam":
            if normalized_workshop_id:
                return self.steam_open_workshop_page(normalized_workshop_id)
            return ApiResponse.error(tr("api.workshop.id_unrecognized", "无法识别当前页面的 Workshop ID"))

        if not normalized_workshop_id:
            return ApiResponse.error(tr("api.workshop.id_unrecognized", "无法识别当前页面的 Workshop ID"))

        if normalized_action == "subscribe":
            return self.steam_subscribe([normalized_workshop_id])
        if normalized_action == "unsubscribe":
            return self.steam_unsubscribe([normalized_workshop_id])
        if normalized_action == "download":
            return self.steamcmd_download([normalized_workshop_id])
        if normalized_action == "open_original":
            if normalized_target_url:
                webbrowser.open(normalized_target_url)
                return ApiResponse.success(message=tr("api.uri.opened_original_in_browser", "已在系统浏览器打开原网页"))
            return ApiResponse.error(tr("api.uri.target_url_missing", "未提供目标网页地址"))

        return ApiResponse.error(tr("api.common.unknown_action", "未知操作：{action}", action=normalized_action))

    
    # ==========================================
    #  10. 任务管理 (Tasks Management)
    # ==========================================
    
    @log_api_call
    def cancel_progress_task(self, task_id: str, task_type: str):
        """统一取消入口，供前端全局任务栏按任务类型路由控制。"""
        normalized_task_id = str(task_id or "").strip()
        normalized_type = str(task_type or "").strip().lower()

        if normalized_type in {"download", "update"}:
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            self.download_mgr.cancel_task(normalized_task_id)
            return ApiResponse.success(message=tr("api.task.cancel_download_requested", "已请求取消下载任务"))

        if normalized_type == "localize":
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            ok = file_mgr.cancel_localize_task(normalized_task_id)
            return ApiResponse.success(message=tr("api.task.cancel_localize_requested", "已请求取消本地共存任务")) if ok else ApiResponse.error(tr("api.task.no_localize_task_to_cancel", "当前没有可取消的本地共存任务"))

        if normalized_type == "scan":
            if not self.scanner:
                return ApiResponse.error(tr("api.scan.scanner_not_initialized", "扫描器未初始化"))
            ok = self.scanner.stop_scan(normalized_task_id or None)
            return ApiResponse.success(message=tr("api.task.cancel_scan_requested", "已请求取消扫描任务")) if ok else ApiResponse.error(tr("api.task.no_scan_task_to_cancel", "当前没有可取消的扫描任务"))

        if normalized_type in {"steamcmd-download", "steamcmd-workshop-repair", "steamcmd-init"}:
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            ok = self.steam_mgr.cancel_steamcmd_task(normalized_task_id)
            return ApiResponse.success(message=tr("api.task.cancel_steamcmd_requested", "已请求取消 SteamCMD 任务")) if ok else ApiResponse.error(tr("api.task.no_steamcmd_task_to_cancel", "当前没有可取消的 SteamCMD 任务"))

        if normalized_type in {"steam-subscribe", "steam-unsubscribe", "steam-workshop-download"}:
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            ok = self.steam_mgr.abort_monitor_task(normalized_task_id)
            return ApiResponse.success(message=tr("api.task.cancel_steam_requested", "已请求取消 Steam 任务")) if ok else ApiResponse.error(tr("api.task.no_steam_task_to_cancel", "当前没有可取消的 Steam 任务"))

        if normalized_type in {"texture-opt", "texture-opt-analyze"}:
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            try:
                res = self.texture_mgr.cancel_task(normalized_task_id)
                return ApiResponse.success(res, message=tr("api.task.cancel_texture_requested", "已请求取消贴图任务"))
            except Exception as e:
                return ApiResponse.error(
                    "取消贴图任务失败",
                    code="TASK.TEXTURE_CANCEL_FAILED",
                    detail=e,
                    context={"task_id": normalized_task_id},
                    user_message=tr("errors.task.texture_cancel_failed", "取消贴图任务失败。任务可能已经结束，请稍后刷新状态。"),
                )

        if normalized_type == "file-search":
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            ok = self.file_search_mgr.cancel_task(normalized_task_id) if self.file_search_mgr else False
            return ApiResponse.success(message=tr("api.task.cancel_file_search_requested", "已请求取消文件搜索任务")) if ok else ApiResponse.error(tr("api.task.no_file_search_task_to_cancel", "当前没有可取消的文件搜索任务"))

        if normalized_type == "ai-task":
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            ok = self.ai_mgr.cancel_task(normalized_task_id)
            return ApiResponse.success(message=tr("api.task.cancel_ai_requested", "已请求取消 AI 任务")) if ok else ApiResponse.error(tr("api.task.no_ai_task_to_cancel", "当前没有可取消的 AI 任务"))

        if normalized_type == "mod-export":
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            ok = self.mod_package_mgr.cancel_export_task(normalized_task_id)
            return ApiResponse.success(message=tr("api.task.cancel_mod_export_requested", "已请求取消模组导出任务")) if ok else ApiResponse.error(tr("api.task.no_mod_export_task_to_cancel", "当前没有可取消的模组导出任务"))

        if normalized_type == "mod-import":
            if not normalized_task_id:
                return ApiResponse.error(tr("api.task.id_missing", "缺少任务 ID"))
            ok = self.mod_package_mgr.cancel_import_task(normalized_task_id)
            return ApiResponse.success(message=tr("api.task.cancel_mod_import_requested", "已请求取消模组导入任务")) if ok else ApiResponse.error(tr("api.task.no_mod_import_task_to_cancel", "当前没有可取消的模组导入任务"))

        return ApiResponse.error(tr("api.task.cancel_type_unsupported", "该任务类型暂不支持取消：{type}", type=normalized_type or 'unknown'))

    @log_api_call
    def get_active_downloads(self):
        """获取所有任务状态 (用于 UI 恢复)"""
        return ApiResponse.success(self.download_mgr.get_tasks_info())
    
    # ==========================================
    #  10. 更新管理 (Updates)
    # ==========================================
    
    @log_api_call
    def update_check(self, manual=True):
        """
        检查版本更新
        :param manual: 是否为用户手动触发
        """
        try:
            # 1. 让管理器去聚合检查（含本地缓存检查）
            info = self.update_mgr.check_all()
            # 记录检查时间
            settings.set('last_update_check_time', current_ms())
            self._log_maintenance_check("api_result", "app-update", status="success", has_update=bool(info.has_update), version=info.version or "", local_status=info.local_status or "", manual=bool(manual))
            # 2. 自动忽略逻辑
            # 如果不是手动检查，且版本是被用户标记忽略的，且本地没有已经下载好的包
            # (如果本地已经下好了，即使是忽略版本也应该提示安装，避免浪费空间)
            ignored_ver = settings.config.ignored_update_version
            if not manual and info.version == ignored_ver and info.local_status != 'ready':
                return ApiResponse.success({**info.to_dict(), "is_ignored": True})
            # 3. 返回给前端
            # info.to_dict() 包含了 local_status ('remote'|'downloading'|'ready')
            return ApiResponse.success(info.to_dict())
        except Exception as e:
            logger.error("检查软件更新失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "检查更新失败",
                code="UPDATE.CHECK_FAILED",
                detail=e,
                user_message=tr("errors.update.check_failed", "检查更新失败。请检查网络连接、代理设置和更新源状态，稍后重试。"),
            )

    @log_api_call
    def update_trigger_action(self, target_version: str = "", install_confirmed: bool = False, source_url: str = "") -> Dict[str, Any]:
        """
        [统一入口] 触发更新操作
        下载请求不得因包已就绪而直接安装，安装必须携带前端确认结果。
        """
        try:
            # 获取当前缓存的更新信息
            info = self.update_mgr.current_update_info
            if not info or not info.has_update:
                return ApiResponse.error(tr("api.update.no_available_info", "当前没有可用的更新信息，请先检查更新"))
            if target_version and target_version != info.version:
                return ApiResponse.error(tr("api.update.result_changed", "更新信息已变化，请重新查看更新。"))
            # A. 如果本地已就绪 -> 执行安装
            if info.local_status == "ready":
                if install_confirmed is not True:
                    return ApiResponse.success({"status": "ready", "path": info.local_file_path, "version": info.version})
                self.update_mgr.execute_hot_swap() # 这会重启程序
                return ApiResponse.success(message=tr("api.update.installing_restart", "正在重启并安装更新。"))
            # B. 否则 -> 开始下载
            else:
                if install_confirmed:
                    return ApiResponse.error(tr("api.update.result_changed", "更新信息已变化，请重新查看更新。"))
                result = self.update_mgr.perform_update_download(target_version, source_url)
                # result 格式: {"status": "downloading", "task_id": "..."}
                return ApiResponse.success(result, message=tr("api.update.download_started", "开始下载更新包"))
                
        except Exception as e:
            logger.error("执行更新动作失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "执行更新动作失败",
                code="UPDATE.ACTION_FAILED",
                detail=e,
                user_message=tr("errors.update.action_failed", "执行更新动作失败。请检查网络连接、磁盘空间和安装目录权限。"),
            )

    @log_api_call
    def update_ignore_version(self, version_str):
        """跳过当前版本"""
        settings.set('ignored_update_version', version_str)
        return ApiResponse.success()

    @log_api_call
    def maintenance_check_tools(self, overrides: dict | None = None):
        """检查外部工具环境状态，不自动下载。"""
        try:
            check_overrides = overrides if isinstance(overrides, dict) else None
            checked = self.maintenance_mgr.check_tools(check_overrides)
            checked_at = int(checked.get("checked_at") or current_ms())
            if not check_overrides:
                settings.set("last_tool_check_time", checked_at)
            self._log_maintenance_check("api_result", "tools", status="success", checked_at=checked_at, issues=len(checked.get("issues") or []), total=len(checked.get("items") or []))
            return ApiResponse.success(checked)
        except Exception as e:
            logger.error("检查工具环境失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "检查工具环境失败",
                code="MAINTENANCE.TOOLS_CHECK_FAILED",
                detail=e,
                user_message=tr("errors.maintenance.tools_check_failed", "检查工具环境失败。请检查工具目录权限和网络连接。"),
            )

    @log_api_call
    def maintenance_check_external_data(self, overrides: dict | None = None) -> dict[str, Any]:
        """检查社区规则/数据库等外部文件是否需要更新。"""
        try:
            check_overrides = dict(overrides) if isinstance(overrides, dict) else None
            check_id = str((check_overrides or {}).pop("check_id", "") or "")
            stop = threading.Event()
            fixed_overrides = dict(check_overrides or {})
            request_network = None
            deadline = time.monotonic() + 30
            if check_id:
                keys = {key for spec in MaintenanceManager.EXTERNAL_DATASETS for key in (spec["path_key"], spec["url_key"])}
                keys.add("git_provider_catalog_url")
                fixed_overrides = {key: getattr(settings.config, key, "") for key in keys}
                fixed_overrides.update(check_overrides or {})
                request_network = network_mgr.snapshot_config()
                request_network["api_mirrors"] = deepcopy(GithubManager.get_effective_mirrors(capability="api"))
                with self._external_check_lock:
                    stop = self._external_checks.get(check_id, stop)
                    for active_id, active in self._external_checks.items():
                        if active_id != check_id:
                            active.set()
                    self._external_checks[check_id] = stop
            try:
                with self._external_check_run_lock:
                    checked = self.maintenance_mgr.check_external_data(fixed_overrides, cancel_event=stop, network_override=request_network, deadline=deadline) if check_id else self.maintenance_mgr.check_external_data(check_overrides)
            finally:
                if check_id:
                    with self._external_check_lock:
                        if self._external_checks.get(check_id) is stop:
                            self._external_checks.pop(check_id, None)
            checked_at = int(checked.get("checked_at") or current_ms())
            items = checked.get("items") if isinstance(checked, dict) else []
            failed = checked.get("failed") if isinstance(checked, dict) else []
            items = items if isinstance(items, list) else []
            failed = failed if isinstance(failed, list) else []
            # 整轮远端状态都没拿到时，不刷新“上次成功检查时间”，避免自动检查被失败结果错误限流。
            if not check_overrides and not checked.get("cancelled") and (not items or len(failed) < len(items)):
                settings.set("last_external_data_update_check_time", checked_at)
            self._log_maintenance_check("api_result", "external-data", status="success", checked_at=checked_at, updates=len(checked.get("updates") or []), failed=len(failed), total=len(items))
            return ApiResponse.success(checked)
        except Exception as e:
            logger.error("检查外部库更新失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "检查外部库更新失败",
                code="MAINTENANCE.EXTERNAL_DATA_CHECK_FAILED",
                detail=e,
                user_message=tr("errors.maintenance.external_data_check_failed", "检查外部库更新失败。请检查网络连接、代理设置和外部数据源状态。"),
            )

    def maintenance_cancel_external_data_check(self, check_id: str) -> dict[str, Any]:
        check_id = str(check_id).strip()
        if not check_id or len(check_id) > 128:
            return ApiResponse.success(data={"cancel_requested": False})
        with self._external_check_lock:
            stop = self._external_checks.get(check_id)
            if stop is None:
                # pywebview 调用可能先到取消再登记；只保留少量尚未登记的取消请求。
                if len(self._external_checks) >= 32:
                    return ApiResponse.success(data={"cancel_requested": False})
                stop = self._external_checks.setdefault(check_id, threading.Event())
            stop.set()
        return ApiResponse.success(data={"cancel_requested": True})

    @log_api_call
    def maintenance_check_steamcmd_mod_updates(self):
        """仅检查 SteamCMD 管理目录中的工坊模组更新。"""
        try:
            checked = self.maintenance_mgr.check_steamcmd_mod_updates()
            checked_at = int(checked.get("checked_at") or current_ms())
            settings.set("last_steamcmd_mod_update_check_time", checked_at)
            self._log_maintenance_check("api_result", "steamcmd-mods", status="success", checked_at=checked_at, updates=len(checked.get("updates") or []))
            return ApiResponse.success(checked)
        except Exception as e:
            logger.error("检查 SteamCMD 模组更新失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "检查 SteamCMD 模组更新失败",
                code="MAINTENANCE.STEAMCMD_MOD_CHECK_FAILED",
                detail=e,
                user_message=tr("errors.maintenance.steamcmd_mod_check_failed", "检查 SteamCMD 模组更新失败。请检查网络连接、SteamCMD 状态和管理器模组目录。"),
            )

    @log_api_call
    def maintenance_check_managed_mod_updates(self):
        """统一检查管理器负责的模组更新，包括 SteamCMD 工坊模组和 GitHub 订阅模组。"""
        try:
            checked = self.maintenance_mgr.check_managed_mod_updates()
            checked_at = int(checked.get("checked_at") or current_ms())
            settings.set("last_steamcmd_mod_update_check_time", checked_at)
            self._log_maintenance_check("api_result", "managed-mods", status="success", checked_at=checked_at, updates=len(checked.get("updates") or []), steamcmd=checked.get("steamcmd_count", 0), github=checked.get("github_count", 0))
            return ApiResponse.success(checked)
        except Exception as e:
            logger.error("检查管理器模组更新失败: %s", e, exc_info=True)
            return ApiResponse.error(
                "检查管理器模组更新失败",
                code="MAINTENANCE.MANAGED_MOD_CHECK_FAILED",
                detail=e,
                user_message=tr("errors.maintenance.managed_mod_check_failed", "检查管理器模组更新失败。请检查网络连接、Git/Steam 服务状态和本地目录权限。"),
            )
    
    
    # =========================================================================
    #  11. Steam 集成 (Steam Integration)
    # =========================================================================

    @log_api_call
    def check_steam_tools(self):
        """
        兼容旧接口：仅返回 SteamCMD 当前状态，不再自动触发下载。
        """
        return ApiResponse.success({
            "steamcmd_ready": self.steam_mgr.steamcmd_ready,
            "pending_tasks": [],
            "status": self.maintenance_mgr.check_tools(),
        })

    @log_api_call
    def steam_tools_install(self):
        """用户确认后调用：按需下载并初始化 SteamCMD。"""
        tasks = self.steam_mgr.ensure_tools(self.download_mgr)
        if tasks:
            threading.Thread(target=self._monitor_setup_tasks, args=(tasks,), daemon=True).start()
        return ApiResponse.success({
            "steamcmd_ready": self.steam_mgr.steamcmd_ready,
            "pending_tasks": tasks,
        })

    def _monitor_setup_tasks(self, tasks):
        """(内部) 监控工具下载任务，完成后只负责执行解压/部署。"""
        import time
        from backend.managers.mgr_download import TaskStatus
        
        pending = list(tasks)
        while pending:
            time.sleep(1)
            for item in pending[:]:
                task_id = item['id']
                task_type = item['type']
                
                # 从 DownloadManager 获取状态
                task = self.download_mgr.tasks.get(task_id)
                if not task: continue
                
                if task.status == TaskStatus.COMPLETED:
                    # 执行解压或移动
                    self.steam_mgr.post_download_setup(task_type, task.dest_path)
                    pending.remove(item)
                elif task.status == TaskStatus.ERROR:
                    logger.error(f"工具部署任务失败: task_id={task_id}", exc_info=True)
                    pending.remove(item)

    @log_api_call
    def steam_subscribe(self, workshop_ids: str|list[str]):
        """调用 Steam 客户端订阅"""
        try:
            ok, steam_status, message = self._ensure_steam_ready(timeout_seconds=45)
            if not ok:
                return ApiResponse.warning(message, data={"action": "steam_not_ready", "steam_status": steam_status})
            task_id = self.steam_mgr.subscribe_items(workshop_ids)
            if task_id:
                normalized_ids = [str(workshop_ids)] if isinstance(workshop_ids, (int, str)) else [str(i) for i in workshop_ids]
                return ApiResponse.success({
                    "task_id": task_id,
                    "workshop_ids": [item.strip() for item in normalized_ids if item.strip()],
                }, message=tr("api.steam.subscribe_submitted", "已向 Steam 提交订阅请求。"))
            else:
                return ApiResponse.error(
                    "Steam API 未就绪",
                    code="STEAM.SUBSCRIBE.API_NOT_READY",
                    user_message=tr("errors.steam.subscribe_api_not_ready", "订阅请求未发送。请确认 Steam 已启动并完成登录后重试。"),
                )
        except Exception as e:
            return ApiResponse.error(
                "Steam 订阅请求失败",
                code="STEAM.SUBSCRIBE.FAILED",
                detail=e,
                user_message=tr("errors.steam.subscribe_failed", "Steam 订阅请求失败。请确认 Steam 已登录、网络可用，且工坊项目仍可访问。"),
            )

    @log_api_call
    def steam_unsubscribe(self, workshop_ids: str|list[str]):
        """调用 Steam 客户端取消订阅"""
        try:
            ok, steam_status, message = self._ensure_steam_ready(timeout_seconds=45)
            if not ok:
                return ApiResponse.warning(message, data={"action": "steam_not_ready", "steam_status": steam_status})
            task_id = self.steam_mgr.unsubscribe_items(workshop_ids)
            if task_id:
                normalized_ids = [str(workshop_ids)] if isinstance(workshop_ids, (int, str)) else [str(i) for i in workshop_ids]
                return ApiResponse.success({
                    "task_id": task_id,
                    "workshop_ids": [item.strip() for item in normalized_ids if item.strip()],
                }, message=tr("api.steam.unsubscribe_submitted", "已向 Steam 提交取消订阅"))
            else:
                return ApiResponse.error(
                    "Steam API 未就绪",
                    code="STEAM.UNSUBSCRIBE.API_NOT_READY",
                    user_message=tr("errors.steam.unsubscribe_api_not_ready", "取消订阅请求未发送。请确认 Steam 已启动并完成登录后重试。"),
                )
        except Exception as e:
            return ApiResponse.error(
                "Steam 取消订阅请求失败",
                code="STEAM.UNSUBSCRIBE.FAILED",
                detail=e,
                user_message=tr("errors.steam.unsubscribe_failed", "Steam 取消订阅请求失败。请确认 Steam 已登录、网络可用，稍后重试。"),
            )
    
    @log_api_call
    def steam_launch_client(self):
        """前端主动调用唤醒 Steam"""
        ok, steam_status, message = self._ensure_steam_ready(timeout_seconds=45)
        if ok:
            return ApiResponse.success(data=steam_status, message=tr("api.steam.client_ready", "Steam 客户端已启动并进入可用状态。"))
        return ApiResponse.warning(message, data={"action": "steam_not_ready", "steam_status": steam_status})

    @log_api_call
    def steam_open_workshop_page(self, workshop_id: str):
        """在 Steam 客户端中打开指定工坊页面"""
        normalized_id = str(workshop_id or "").strip()
        if not normalized_id:
            return ApiResponse.error(tr("api.workshop.id_missing", "未提供有效的 Workshop ID"))
        steam_url = f"steam://url/CommunityFilePage/{normalized_id}"
        response = self.open_system_uri(steam_url)
        if response.get("status") == "success":
            response["message"] = str(tr("api.steam.open_workshop_page_requested", "已尝试在 Steam 客户端打开当前页面"))
        return response
    
    @log_api_call
    def steam_check_status(self, workshop_id: str):
        """
        检查 Mod 是否已在 Steam 客户端完成安装
        """
        try:
            wid = int(workshop_id)
            is_installed = self.steam_mgr.is_subscribed(wid)
            return ApiResponse.success({"is_installed": is_installed})
        except Exception as e:
            return ApiResponse.error(
                "检查 Steam 工坊安装状态失败",
                code="STEAM.WORKSHOP_STATUS_FAILED",
                detail=e,
                context={"workshop_id": workshop_id},
                user_message=tr("errors.steam.workshop_status_failed", "检查 Steam 工坊安装状态失败。请确认 Steam 已启动并完成登录，稍后重试。"),
            )

    @log_api_call
    def steamcmd_download(self, workshop_ids: list):
        """
        使用 SteamCMD 下载/更新 Mod
        """
        try:
            if not self.steam_mgr.steamcmd_ready:
                return ApiResponse.error(
                    "SteamCMD 未就绪",
                    code="STEAMCMD.NOT_READY",
                    user_message=tr("errors.steamcmd.not_ready", "SteamCMD 尚未就绪。请先在工具环境检查中完成安装或修复，然后重试下载。"),
                )
            
            # 启动后台下载
            task_id = self.steam_mgr.download_workshop_items(workshop_ids, on_success=lambda: self.scan_mods())
            return ApiResponse.success({"task_id": task_id}, message=tr("api.steamcmd.download_started", "SteamCMD 下载任务已启动"))
        except Exception as e:
            return ApiResponse.error(
                "启动 SteamCMD 下载失败",
                code="STEAMCMD.DOWNLOAD_START_FAILED",
                detail=e,
                context={"workshop_ids": workshop_ids},
                user_message=tr("errors.steamcmd.download_start_failed", "启动 SteamCMD 下载失败。请检查网络连接、代理设置、SteamCMD 状态和目标目录权限。"),
            )

    @log_api_call
    def steamcmd_workshop_repair_download(self, workshop_ids: list):
        """
        通过 SteamCMD 补救 Steam 工坊库：下载、覆盖文件、同步 ACF 记录。
        """
        try:
            if not self.steam_mgr.steamcmd_ready:
                return ApiResponse.error(
                    "SteamCMD 未就绪",
                    code="STEAMCMD.NOT_READY",
                    user_message=tr("errors.steamcmd.not_ready", "SteamCMD 尚未就绪。请先在工具环境检查中完成安装或修复，然后重试下载。"),
                )
            if self.steam_mgr.is_steam_running():
                return ApiResponse.warning(
                    "Steam 正在运行",
                    code="STEAMCMD.REPAIR_STEAM_RUNNING",
                    data={"action": "close_steam_required"},
                    user_message=tr("errors.steamcmd.workshop_repair_steam_running", "补救下载需要先完全退出 Steam。请关闭 Steam 后重试，避免 Steam 覆盖或锁定工坊记录。"),
                )

            task_id = self.steam_mgr.repair_workshop_items_via_steamcmd(workshop_ids, on_success=lambda: self.scan_mods())
            return ApiResponse.success({"task_id": task_id}, message=tr("api.steamcmd.workshop_repair_started", "SteamCMD 补救下载任务已启动"))
        except Exception as e:
            return ApiResponse.error(
                "启动 SteamCMD 补救下载失败",
                code="STEAMCMD.WORKSHOP_REPAIR_START_FAILED",
                detail=e,
                context={"workshop_ids": workshop_ids},
                user_message=tr("errors.steamcmd.workshop_repair_start_failed", "启动补救下载失败。请检查 SteamCMD 状态、工坊目录、Steam 工坊记录文件权限和磁盘空间。"),
            )

    @log_api_call
    def steam_workshop_download(self, workshop_ids: list, high_priority: bool = True, wait_seconds: float = 30.0):
        """
        通过 Steam 客户端触发工坊项目下载或修复。
        """
        try:
            ok, steam_status, message = self._ensure_steam_ready(timeout_seconds=45)
            if not ok:
                return ApiResponse.warning(message, data={"action": "steam_not_ready", "steam_status": steam_status})
            task_id = self.steam_mgr.download_items_via_steamworks_task(
                workshop_ids,
                high_priority=high_priority,
            )
            if task_id:
                normalized_ids = [str(workshop_ids)] if isinstance(workshop_ids, (int, str)) else [str(i) for i in workshop_ids]
                return ApiResponse.success({
                    "task_id": task_id,
                    "workshop_ids": [item.strip() for item in normalized_ids if item.strip()],
                }, message=tr("api.steam.workshop_download_submitted", "已向 Steam 提交工坊下载请求"))
            return ApiResponse.error(
                "Steam 未接受工坊下载请求",
                code="STEAM.WORKSHOP_DOWNLOAD_REJECTED",
                user_message=tr("errors.steam.workshop_download_rejected", "Steam 未接受工坊下载请求。请确认 Steam 已登录、网络可用，且目标工坊项目仍可访问。"),
            )
        except Exception as e:
            return ApiResponse.error(
                "Steam 工坊下载请求失败",
                code="STEAM.WORKSHOP_DOWNLOAD_FAILED",
                detail=e,
                context={"workshop_ids": workshop_ids},
                user_message=tr("errors.steam.workshop_download_failed", "Steam 工坊下载请求失败。请确认 Steam 已登录、网络可用，稍后重试。"),
            )

    @log_api_call
    def steam_workshop_details(self, workshop_ids: list, wait_seconds: float = 20.0):
        """
        通过 Steamworks 查询工坊项目详情。
        """
        try:
            ok, steam_status, message = self._ensure_steam_ready(timeout_seconds=45)
            if not ok:
                return ApiResponse.warning(message, data={"action": "steam_not_ready", "steam_status": steam_status})
            result = self.steam_mgr.query_workshop_item_details(workshop_ids, wait_seconds=wait_seconds)
            if not result.get("ready"):
                return ApiResponse.warning(tr("api.steam.workshop_details_not_ready", "Steam 客户端暂时无法查询工坊详情"), data=result)
            return ApiResponse.success(result, message=tr("api.steam.workshop_details_loaded", "已获取工坊详情"))
        except Exception as e:
            return ApiResponse.error(
                "查询 Steam 工坊详情失败",
                code="STEAM.WORKSHOP_DETAILS_FAILED",
                detail=e,
                context={"workshop_ids": workshop_ids},
                user_message=tr("errors.steam.workshop_details_failed", "查询 Steam 工坊详情失败。请确认 Steam 已登录、网络可用，稍后重试。"),
            )
    
    # =========================================================================
    #  12. AI 功能 (AI Features)
    # =========================================================================

    
    @log_api_call
    def ai_get_config(self):
        """获取当前 AI 配置和模板列表"""
        from backend.settings import AIConfig
        ai_cfg = settings.config.ai
        # 如果是字典，先转成对象，方便统一调用 asdict
        if isinstance(ai_cfg, dict):
            ai_cfg = AIConfig(**ai_cfg)
        config_payload = asdict(ai_cfg)
        config_payload["api_key"] = ""
        config_payload["_secret_status"] = settings.get_secret_status().get("ai.api_key", {})
        config_payload["resolved_token_budget"] = {
            "profile": ai_cfg.model_token_budget(),
            "context_window_tokens": ai_cfg.resolved_context_window_tokens(),
            "max_input_tokens": ai_cfg.resolved_max_input_tokens(),
            "max_output_tokens": ai_cfg.resolved_max_output_tokens(),
        }
        return ApiResponse.success({
            "config": config_payload,
            "prompts": self.ai_mgr.prompts,
            "assistants": self.ai_mgr.assistants,
            "tasks": self.ai_mgr.tasks,
            "definition_editor_meta": self.ai_mgr.definition_editor_meta,
            "providers": self.ai_mgr.get_providers(),
            "model_capability_meta": self.ai_mgr.get_model_capability_meta(),
        })

    @log_api_call
    def ai_save_config(self, config_data: dict):
        """保存 AI 配置"""
        try:
            current_ai = settings.config.ai
            config_data = dict(config_data or {})
            clear_secret_keys = config_data.pop("_clear_secret_keys", [])
            secret_inputs = {"ai": config_data}
            if clear_secret_keys:
                secret_inputs["_clear_secret_keys"] = clear_secret_keys
            settings.apply_secret_inputs(secret_inputs, save=False)
            editable_keys = {
                "enabled",
                "provider",
                "endpoint_mode",
                "base_url",
                "model",
                "temperature",
                "max_output_tokens",
                "max_input_tokens",
                "context_window_tokens",
                "max_concurrency",
            }
            for k, v in config_data.items():
                if k not in editable_keys or not hasattr(current_ai, k):
                    continue
                setattr(current_ai, k, v)

            settings.save()
            return ApiResponse.success(message=tr("api.ai.config_saved", "AI 配置已保存"))
        except Exception as e:
            return ApiResponse.error(
                "保存 AI 配置失败",
                code="AI.CONFIG.SAVE_FAILED",
                detail=e,
                user_message=tr("errors.ai.config_save_failed", "保存 AI 配置失败。请检查配置内容、密钥存储状态和配置文件写入权限。"),
            )

    @log_api_call
    def ai_check_enable(self):
        """检查 AI 功能是否启用"""
        return self._ai_check_enable_with_config()

    def _ai_check_enable_with_config(self, override_config: dict | None = None):
        """检查 AI 功能是否启用，并支持用临时配置覆盖当前设置。"""
        from backend.settings import AIConfig

        ai_cfg = settings.config.ai
        if isinstance(ai_cfg, dict):
            ai_cfg = AIConfig(**ai_cfg)

        if override_config:
            override_config = self._resolve_ai_request_config(override_config)
            merged = asdict(ai_cfg)
            for key, value in override_config.items():
                if key in merged:
                    merged[key] = value
            ai_cfg = AIConfig(**merged)

        if not ai_cfg.enabled:
            return ApiResponse.error(
                "AI 功能未启用",
                code="AI.CONFIG.DISABLED",
                user_message=tr("errors.ai.disabled", "AI 功能未启用。请先在设置中开启 AI 功能，并完成模型配置。"),
            )

        from backend.ai.ai_gateway import validate_ai_connection_config
        ok, message = validate_ai_connection_config(ai_cfg)
        if not ok:
            return ApiResponse.error(
                "AI 配置校验未通过",
                code="AI.CONFIG.INVALID",
                user_message=_default_user_error_message(message),
            )

        return ApiResponse.success()

    @log_api_call
    def ai_get_providers(self):
        """获取厂商或代理协议列表"""
        try:
            providers = self.ai_mgr.get_providers()
            return ApiResponse.success(providers)
        except Exception as e:
            return ApiResponse.error(
                "获取 AI 协议列表失败",
                code="AI.PROVIDERS.LOAD_FAILED",
                detail=e,
                user_message=tr("errors.ai.providers_load_failed", "获取 AI 协议列表失败。可能是本地配置或 AI 定义文件暂时不可用。"),
            )

    @log_api_call
    def ai_get_models(self, temp_config: dict):
        """
        获取模型列表
        自带缓存机制，极速响应。
        :param temp_config: 前端表单中的临时配置 {provider, base_url, api_key}
        """
        try:
            models = self.ai_mgr.get_models(self._resolve_ai_request_config(temp_config))
            return ApiResponse.success(models)
        except Exception as e:
            return ApiResponse.error(
                "获取 AI 模型列表失败",
                code="AI.MODELS.LOAD_FAILED",
                detail=e,
                user_message=tr("errors.ai.models_load_failed", "获取 AI 模型列表失败。请确认模型服务已启动、Base URL 可访问、API Key 有效，并检查代理设置。"),
            )

    @log_api_call
    def ai_get_model_capabilities(self, temp_config: dict):
        """获取当前临时 AI 配置对应的模型能力摘要。"""
        try:
            capabilities = self.ai_mgr.get_model_capabilities(temp_config or {})
            return ApiResponse.success(capabilities)
        except Exception as e:
            return ApiResponse.error(
                "获取 AI 模型能力失败",
                code="AI.MODEL_CAPABILITY.LOAD_FAILED",
                detail=e,
                user_message=tr("errors.ai.model_capability_load_failed", "获取 AI 模型能力失败。当前模型仍可手动配置，但推理模式和接口兼容性可能需要自行确认。"),
            )

    @log_api_call
    def ai_chat(self, message: str, config_data: dict={}):
        """测试对话"""
        config_data = self._resolve_ai_request_config(config_data)
        result = self._ai_check_enable_with_config(config_data)
        if not result['status'] == 'success': return result
        try:
            result = self.ai_mgr.test_chat(message, config_data)
            return ApiResponse.success(result)
        except Exception as e:
            return ApiResponse.error(
                "AI 测试请求失败",
                code="AI.TEST_CHAT.FAILED",
                detail=e,
                context={"module": "ai", "action": "test_chat"},
            )

    @log_api_call
    def cancel_ai_session(self, session_id: str):
        """取消 AI 助手会话"""
        ok = self.ai_mgr.cancel_assistant_request(session_id)
        return ApiResponse.success() if ok else ApiResponse.error(tr("api.ai.cancel_failed", "取消失败，可能请求已完成或不存在"))

    def _resolve_assistant_log_request(self, assistant_context: dict, request_payload: dict) -> tuple[str, str]:
        """解析助手会话中的日志来源信息。

        运行时唯一可信来源应当是 assistant_context.request_payload；
        如果调用方只给了 diagnosis_context 附件，则从附件 source 中兜底提取。
        """

        source_type = str(
            request_payload.get("source_type")
            or request_payload.get("log_source_type")
            or ""
        ).strip()
        filename = str(request_payload.get("filename") or "").strip()

        attachments = request_payload.get("attachments", []) or []
        if isinstance(attachments, list):
            for attachment in attachments:
                if not isinstance(attachment, dict):
                    continue
                if str(attachment.get("kind") or "").strip() != "diagnosis_context":
                    continue
                source = dict(attachment.get("source") or {})
                source_type = source_type or str(source.get("source_type") or "").strip()
                filename = filename or str(source.get("filename") or "").strip()
                if source_type and filename:
                    break

        return source_type, filename

    def _normalize_assistant_session_payload(self, payload: dict) -> dict:
        """把前端 canonical assistant 请求整理成后端统一执行载荷。"""

        normalized_payload = dict(payload or {})
        assistant_context = dict(normalized_payload.get("assistant_context") or {})
        if not assistant_context:
            raise ValueError("assistant_context is required")

        request_payload = dict(assistant_context.get("request_payload") or {})
        question = str(
            assistant_context.get("question")
            or request_payload.get("question")
            or normalized_payload.get("question")
            or ""
        ).strip()
        attachments = list(request_payload.get("attachments", []) or normalized_payload.get("attachments", []) or [])
        enabled_tools = list(request_payload.get("enabled_tools", []) or normalized_payload.get("enabled_tools", []) or [])
        override_config = dict(
            request_payload.get("ai_override_config")
            or assistant_context.get("override_config")
            or normalized_payload.get("ai_override_config")
            or {}
        )
        source_type, filename = self._resolve_assistant_log_request(assistant_context, request_payload)

        request_payload.update({
            "question": question,
            "attachments": attachments,
            "enabled_tools": enabled_tools,
            "ai_override_config": override_config,
        })
        if source_type:
            request_payload["source_type"] = source_type
            request_payload["log_source_type"] = source_type
        if filename:
            request_payload["filename"] = filename

        assistant_context.update({
            "question": question,
            "override_config": override_config,
            "request_payload": request_payload,
        })

        normalized_payload.update({
            "assistant_context": assistant_context,
            "question": question,
            "attachments": attachments,
            "enabled_tools": enabled_tools,
            "ai_override_config": override_config,
        })
        if source_type:
            normalized_payload["log_source_type"] = source_type
        if filename:
            normalized_payload["filename"] = filename
        return normalized_payload

    def _resolve_assistant_request_runtime(self, payload: dict) -> tuple[dict, dict, dict, str, str, Any]:
        """统一解析助手请求执行所需的运行时上下文。"""
        normalized_payload = self._normalize_assistant_session_payload(payload)
        assistant_context = dict(normalized_payload.get("assistant_context") or {})
        request_payload = dict(assistant_context.get("request_payload") or {})
        source_type, filename = self._resolve_assistant_log_request(assistant_context, request_payload)
        reader = None
        if source_type:
            if source_type == 'app' and not settings.config.debug_mode:
                raise ValueError(str(tr("api.ai.app_log_requires_debug", "软件日志分析仅在 Debug 模式下可用。")))
            reader = self.game_log_mgr if source_type == 'game' else app_log_reader
            if not reader:
                raise ValueError(str(tr("api.log.reader_not_initialized", "日志读取器未初始化")))
        return normalized_payload, assistant_context, request_payload, source_type, filename, reader
    
    @log_api_call
    def ai_start_task(self, task_key: str, payload: dict | None = None):
        """统一启动异步 AI 任务。"""
        result = self.ai_check_enable()
        if not result['status'] == 'success': return result
        payload = dict(payload or {})
        task_id = str(uuid.uuid4())
        task_definition = (self.ai_mgr.tasks or {}).get(task_key) if hasattr(self.ai_mgr, "tasks") else {}
        task_title = str((task_definition or {}).get("name") or tr("api.ai.default_task_title", "AI 任务")).strip() or str(tr("api.ai.default_task_title", "AI 任务"))

        def background_worker():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                results = loop.run_until_complete(
                    self.ai_mgr.execute_task_async(task_key, payload, task_id)
                )
                EventBus.emit("ai-task-complete", {
                    'task_id': task_id,
                    'status': 'cancelled' if results.get('cancelled') else str(results.get('status') or 'success'),
                    'data': results
                })
            except Exception as e:
                error_id = _new_error_id()
                classified = classify_exception(e, module="ai", action=task_key, context={"task_id": task_id, "task_key": task_key})
                failed_title = tr("api.ai.task_failed_title", "AI 任务执行失败")
                user_message = classified.user_message or failed_title
                logger.error(
                    "后台 AI 任务执行失败。task_id=%s task=%s",
                    task_id,
                    task_key,
                    extra={"error_code": classified.error_code or "AI.TASK.BACKGROUND_FAILED", "extra_context": {"task_id": task_id, "task_key": task_key, "error_id": error_id}},
                    exc_info=True,
                )
                EventBus.emit_progress(
                    task_id,
                    "ai-task",
                    status="failed",
                    progress=0,
                    message=failed_title,
                    user_message=user_message,
                    message_key="api.ai.task_failed_title",
                    message_params={},
                    metrics={
                        "task_id": task_id,
                        "task_key": task_key,
                        "title": task_title,
                    },
                    error_type=classified.error_type,
                    error_code=classified.error_code or "AI.TASK.BACKGROUND_FAILED",
                    error_id=error_id,
                )
                EventBus.emit("ai-task-complete", {
                    'task_id': task_id,
                    'status': 'error',
                    'message': failed_title,
                    'user_message': user_message,
                    'message_key': 'api.ai.task_failed_title',
                    'message_params': {},
                    'error_type': classified.error_type,
                    'error_code': classified.error_code or "AI.TASK.BACKGROUND_FAILED",
                    'error_id': error_id,
                    'detail': build_stack_detail(e, context={"task_id": task_id, "task_key": task_key}, error_id=error_id),
                })
            finally:
                try:
                    pending_tasks = [
                        task for task in asyncio.all_tasks(loop)
                        if not task.done()
                    ]
                    for pending_task in pending_tasks:
                        pending_task.cancel()
                    if pending_tasks:
                        loop.run_until_complete(
                            asyncio.gather(*pending_tasks, return_exceptions=True)
                        )
                except Exception as cleanup_error:
                    logger.warning(
                        "后台 AI 任务清理未完成任务失败。",
                        extra={"error_code": "AI.TASK.CLEANUP_PENDING_FAILED", "extra_context": {"task_id": task_id}},
                        exc_info=True,
                    )
                try:
                    loop.run_until_complete(loop.shutdown_asyncgens())
                except Exception as cleanup_error:
                    logger.warning(
                        "后台 AI 任务清理异步生成器失败。",
                        extra={"error_code": "AI.TASK.CLEANUP_ASYNCGEN_FAILED", "extra_context": {"task_id": task_id}},
                        exc_info=True,
                    )
                try:
                    loop.run_until_complete(loop.shutdown_default_executor())
                except Exception as cleanup_error:
                    logger.warning(
                        "后台 AI 任务关闭默认执行器失败。",
                        extra={"error_code": "AI.TASK.CLEANUP_EXECUTOR_FAILED", "extra_context": {"task_id": task_id}},
                        exc_info=True,
                    )
                try:
                    asyncio.set_event_loop(None)
                except Exception:
                    pass
                loop.close()

        EventBus.emit_progress(
            task_id,
            "ai-task",
            status="pending",
            progress=0,
            message=tr("tasks.message.queued", "任务已加入后台队列"),
            metrics={
                "task_id": task_id,
                "task_key": task_key,
                "title": task_title,
            },
        )
        threading.Thread(target=background_worker, daemon=True).start()
        return ApiResponse.success({
            "task_id": task_id,
            "task_type": "ai-task",
            "task_key": task_key,
            "accepted": True,
            "status": "pending",
        }, message=tr("api.ai.task_started", "AI 任务已在后台启动"))
    
    @log_api_call
    def ai_prepare_diagnosis(self, payload: dict):
        """
        诊断预检接口：接收行号，提取日志内容，压缩并计算 Token。
        """
        raw_lines = payload.get("raw_lines", [])
        filename = payload.get("filename", "")
        source_type = payload.get("log_source_type", "game")
        if not raw_lines or not filename:
            return ApiResponse.warning(
                "日志诊断预检未执行：缺少日志行号或文件名",
                code="LOG.SELECTION_INVALID",
                user_message=tr("api.ai.invalid_analysis_request", "当前没有可分析的日志内容。请重新选择日志行后再试。"),
            )
        reader = self.game_log_mgr if source_type == 'game' else app_log_reader
        if not reader:
            return ApiResponse.error(
                "日志诊断预检失败：日志读取器不可用",
                code="LOG.READER_UNAVAILABLE",
                user_message=tr("api.log.reader_not_initialized", "日志读取器暂时不可用。请刷新日志页面或重启软件后重试。"),
            )
        
        if source_type == 'game':
            filepath = self.game_log_mgr.resolve_log_file_path(filename) if self.game_log_mgr else ""
        else:
            filepath = os.path.join(DATA_DIR, 'logs', filename)
        full_logs = reader.get_raw_logs_by_lines(filepath, raw_lines)
        if not full_logs:
            return ApiResponse.warning(
                "日志诊断预检未执行：所选日志内容不可用",
                code="LOG.SELECTION_UNAVAILABLE",
                user_message=tr("api.ai.selected_log_unavailable", "所选日志内容已经不可用，可能已被刷新或清理。请刷新日志页面后重新选择。"),
            )
        token_limit = settings.config.ai.resolved_max_input_tokens()
        from backend.managers.mgr_game_logs import LogCondenser
        condensed_data = LogCondenser.condense_for_ai( full_logs, token_limit=token_limit, stack_preview_lines=2 )
        from litellm import token_counter
        text_to_estimate = json.dumps(condensed_data, ensure_ascii=False)
        estimated_tokens = token_counter(model=settings.config.ai.model, text=text_to_estimate)
        logger.debug(
            f"[AI预检] source={source_type} filename={filename} raw_line_count={len(raw_lines)} "
            f"log_blocks={len(full_logs)} toc_items={len(condensed_data.get('error_table_of_contents', [])) if isinstance(condensed_data, dict) else 0} "
            f"estimated_tokens={estimated_tokens}"
        )
        # 【核心修改】无论是否超限，都返回统一数据结构给前端
        return ApiResponse.success({
            "is_over_limit": estimated_tokens > token_limit,
            "estimated_tokens": estimated_tokens,
            "token_limit": token_limit,
            "condensed_data": condensed_data
        })


    @log_api_call
    def ai_execute_assistant_session(self, payload: dict):
        """处理前端的通用助手会话请求。"""
        result = self.ai_check_enable()
        if not result['status'] == 'success': return result
        try:
            normalized_payload, assistant_context, request_payload, source_type, filename, reader = self._resolve_assistant_request_runtime(payload)
            session_id = str(normalized_payload.get("session_id") or "").strip()
            assistant_id = str(assistant_context.get("assistant_id") or "").strip()

            logger.debug(
                f"[AI会话API] 收到请求 session_id={session_id} "
                f"assistant_id={assistant_id} "
                f"source_type={source_type or '<empty>'} "
                f"filename={filename or '<empty>'} "
                f"history={len(request_payload.get('history', []) or [])} "
                f"attachments={len(request_payload.get('attachments', []) or [])}"
            )
            
            result = self.ai_mgr.run_assistant_session(normalized_payload, self.active_context, reader=reader)
            logger.debug(
                f"[AI会话API] 请求完成 session_id={session_id} "
                f"analysis_chars={len(result.get('analysis', '')) if isinstance(result, dict) else 0} "
                f"total_tokens≈{result.get('token_usage', {}).get('estimated_total_tokens', 0) if isinstance(result, dict) else 0}"
            )
            return ApiResponse.success(result)
        except Exception as e:
            return ApiResponse.error(
                "AI 助手会话异常",
                code="AI.ASSISTANT_SESSION.FAILED",
                detail=e,
                user_message=tr("api.ai.assistant_session_failed", "AI 助手会话没有完成。请检查模型配置、网络连接、代理设置和 API Key 是否可用。"),
            )

    @log_api_call
    def ai_estimate_assistant_session_request(self, payload: dict):
        """按真实助手请求结构预估本轮主对话输入消耗。"""
        result = self.ai_check_enable()
        if not result['status'] == 'success': return result
        try:
            normalized_payload, assistant_context, request_payload, source_type, filename, reader = self._resolve_assistant_request_runtime(payload)

            logger.debug(
                f"[AI会话预估] session_id={normalized_payload.get('session_id', '')} "
                f"assistant_id={assistant_context.get('assistant_id', '')} "
                f"source_type={source_type or '<empty>'} "
                f"filename={filename or '<empty>'}"
            )
            result = self.ai_mgr.estimate_assistant_session_request(
                normalized_payload,
                self.active_context,
                reader=reader,
            )
            return ApiResponse.success(result)
        except Exception as e:
            logger.error(
                "AI 助手请求预估异常。",
                extra={"error_code": "AI.ASSISTANT_ESTIMATE.FAILED", "extra_context": {}},
                exc_info=True,
            )
            return ApiResponse.error(
                "AI 助手请求预估失败",
                code="AI.ASSISTANT_ESTIMATE.FAILED",
                detail=e,
                user_message=tr("api.ai.assistant_estimate_failed", "AI 请求预估失败。可能是日志内容、附件或模型配置暂时无法处理。"),
            )

    # 供“一键排错”使用的全局扫描接口
    @log_api_call
    def ai_scan_global_errors(self, payload: dict):
        """
        直接读取完整日志块并生成全局错误摘要。
        """
        result = self.ai_check_enable()
        if not result['status'] == 'success': return result
        filename = payload.get("filename", "")
        source_type = payload.get("log_source_type", "game")
        logger.debug(f"[AI全局扫描] 开始 source={source_type} filename={filename}")
        if not filename:
            return ApiResponse.error(tr("api.log.filename_required", "缺少文件名"))
        reader = self.game_log_mgr if source_type == 'game' else app_log_reader
        if not reader: return ApiResponse.error(tr("api.log.reader_not_initialized", "日志读取器未初始化"))
        import os
        from backend.settings import DATA_DIR
        if source_type == 'game':
            filepath = self.game_log_mgr.resolve_log_file_path(filename) if self.game_log_mgr else ""
        else:
            filepath = os.path.join(DATA_DIR, 'logs', filename)
        if not os.path.exists(filepath):
            return ApiResponse.error(tr("api.log.file_not_found", "找不到日志文件"))
        if not hasattr(reader, "get_all_blocks"):
            return ApiResponse.error(tr("api.log.global_scan_not_supported", "当前日志读取器不支持全局扫描"))
        # 直接复用读取器已经合并好的结构化日志块，保证和普通多选分析一致。
        try:
            raw_logs = reader.get_all_blocks(filepath, full_scan=True)
        except Exception as e:
            logger.error(
                "[AI全局扫描] 读取完整日志块失败。filename=%s",
                filename,
                extra={"error_code": "AI.GLOBAL_SCAN.LOG_READ_FAILED", "extra_context": {"filename": filename, "source_type": source_type}},
                exc_info=True,
            )
            return ApiResponse.error(
                "读取日志失败",
                code="AI.GLOBAL_SCAN.LOG_READ_FAILED",
                detail=e,
                context={"filename": filename, "source_type": source_type},
                user_message=tr("api.log.read_failed_refresh", "读取日志失败。文件可能已被清理、移动或暂时无法访问，请刷新日志列表后重试。"),
            )
        if not raw_logs:
            return ApiResponse.warning(tr("api.log.no_analyzable_content", "当前日志文件中没有可分析的内容。"))
        # 全局扫描默认额外保留 2 行堆栈预览，并使用更保守的预算比例，
        # 这样前端能更快看到结果，也能让后续 AI 调用留出足够余量。
        token_limit = settings.config.ai.resolved_max_input_tokens()
        diagnosis_context = LogCondenser.condense_for_ai( raw_logs, token_limit=token_limit, char_budget_ratio=0.65, stack_preview_lines=2)
        # 压缩完成后再计算实际 Token 占用，前端顶部记忆计数直接使用这个结果。
        text_to_estimate = json.dumps(diagnosis_context, ensure_ascii=False)
        from litellm import token_counter
        estimated_tokens = token_counter(model=settings.config.ai.model, text=text_to_estimate)
        stats = diagnosis_context.get('stats', {}) if isinstance(diagnosis_context, dict) else {}
        compression_notice = (
            diagnosis_context.get('compression_notice')
            if isinstance(diagnosis_context, dict)
            else ""
        )

        logger.debug(
            f"[AI全局扫描] 完成 source={source_type} filename={filename} "
            f"log_blocks={len(raw_logs)} error_blocks={stats.get('error_block_count', 0)} "
            f"grouped_items={stats.get('grouped_error_count', 0)} toc_items={stats.get('output_item_count', 0)} "
            f"estimated_tokens={estimated_tokens}"
        )

        return ApiResponse.success({
            "is_over_limit": estimated_tokens > token_limit,
            "estimated_tokens": estimated_tokens,
            "token_limit": token_limit,
            "condensed_data": diagnosis_context,
            "compression_notice": compression_notice
        })
    
    @log_api_call
    def ai_save_prompt(self, prompt_id: str, prompt_data: dict):
        """保存提示词"""
        try:
            res = self.ai_mgr.save_prompt(prompt_id, prompt_data)
            return ApiResponse.success(res)
        except Exception as e:
            return ApiResponse.error("保存 AI 提示词失败", code="AI.DEFINITION.PROMPT_SAVE_FAILED", detail=e, context={"prompt_id": prompt_id}, user_message=tr("api.ai.definition_prompt_save_failed", "保存 AI 提示词失败。请检查内容格式是否正确。"))

    @log_api_call
    def ai_delete_prompt(self, prompt_id: str):
        """删除提示词"""
        try:
            res = self.ai_mgr.delete_prompt(prompt_id)
            return ApiResponse.success(res)
        except Exception as e:
            return ApiResponse.error("删除 AI 提示词失败", code="AI.DEFINITION.PROMPT_DELETE_FAILED", detail=e, context={"prompt_id": prompt_id}, user_message=tr("api.ai.definition_prompt_delete_failed", "删除 AI 提示词失败。请确认该提示词仍存在。"))

    @log_api_call
    def ai_save_assistant(self, assistant_id: str, assistant_data: dict):
        """保存助手定义"""
        try:
            res = self.ai_mgr.save_assistant(assistant_id, assistant_data)
            return ApiResponse.success(res)
        except Exception as e:
            return ApiResponse.error("保存 AI 助手失败", code="AI.DEFINITION.ASSISTANT_SAVE_FAILED", detail=e, context={"assistant_id": assistant_id}, user_message=tr("api.ai.definition_assistant_save_failed", "保存 AI 助手失败。请检查工具、提示词和输出格式配置是否完整。"))

    @log_api_call
    def ai_save_task(self, task_id: str, task_data: dict):
        """保存任务定义"""
        try:
            res = self.ai_mgr.save_task(task_id, task_data)
            return ApiResponse.success(res)
        except Exception as e:
            return ApiResponse.error("保存 AI 任务失败", code="AI.DEFINITION.TASK_SAVE_FAILED", detail=e, context={"task_id": task_id}, user_message=tr("api.ai.definition_task_save_failed", "保存 AI 任务失败。请检查任务输入、提示词和输出格式配置是否完整。"))

    @log_api_call
    def ai_get_trace_records(self, session_id: str = ""):
        """获取运行期 AI 请求链记录。

        当前返回的是“按会话归档”的链路数据：
        - 不传 `session_id` 时返回所有会话摘要
        - 传入后返回单个会话的完整链路
        """
        try:
            normalized_session_id = str(session_id or "").strip()
            return ApiResponse.success(self.ai_mgr.get_trace_records(normalized_session_id or None))
        except Exception as e:
            return ApiResponse.error("读取 AI 请求链记录失败", code="AI.TRACE.LOAD_FAILED", detail=e, context={"session_id": session_id}, user_message=tr("api.ai.trace_load_failed", "读取 AI 请求链记录失败。请稍后重试。"))
    
    
    # ==========================================
    #  13. 用户配置环境管理 (Profiles)
    # ==========================================
    @log_api_call
    def profiles_get(self):
        '''获取所有环境配置'''
        return ApiResponse.success(self.profile_mgr.get_all_profiles())

    @log_api_call
    def profile_get_current(self):
        '''获取当前环境配置'''
        return ApiResponse.success(self.profile_mgr.get_current_profile())
    
    @log_api_call
    def profile_create(self, data: Dict[str, Any], copy_current_data: bool = False):
        try:
            profile = self.profile_mgr.create_profile(data, copy_current_data)
            return ApiResponse.success(model_to_dict(profile), message=tr("api.profile.created", "环境创建成功"))
        except Exception as e:
            return ApiResponse.error("创建环境失败", code="PROFILE.CREATE_FAILED", detail=e, user_message=tr("api.profile.create_failed", "创建环境失败。请检查环境名称、路径配置和文件权限。"))

    @log_api_call
    def profile_update(self, pid: str, data: Dict[str, Any]):
        try:
            self.profile_mgr.update_profile(pid, data)
            if pid == settings.config.current_profile_id:
                refresh_mode = self._refresh_active_profile_context_after_update(pid, data)
                return ApiResponse.success(
                    message=tr("api.profile.updated", "配置已更新"),
                    data={"refresh_mode": refresh_mode, "active_context": self.active_context},
                )
            return ApiResponse.success(message=tr("api.profile.updated", "配置已更新"))
        except Exception as e:
            return ApiResponse.error("更新环境失败", code="PROFILE.UPDATE_FAILED", detail=e, context={"profile_id": pid}, user_message=tr("api.profile.update_failed", "更新环境失败。请检查路径配置和文件权限。"))
        
    @log_api_call
    def profile_delete(self, pid, force: bool = False):
        try:
            self.profile_mgr.delete_profile(pid, force=force)
            return ApiResponse.success(message=tr("api.profile.deleted", "环境已删除"))
        except Exception as e:
            return ApiResponse.error("删除环境失败", code="PROFILE.DELETE_FAILED", detail=e, context={"profile_id": pid, "force": force}, user_message=tr("api.profile.delete_failed", "删除环境失败。请确认该环境没有正在运行的任务。"))
    
    @log_api_call
    def profile_activate(self, pid):
        """
        切换环境。
        前端调用此方法后，应该紧接着调用 get_initial_data 刷新界面。
        """
        try:
            self._bootstrap_context(pid, allow_fallback=False)
            # 切换成功后，前端通常会调用 get_initial_data 刷新全界面，所以这里只需返回成功
            res = {
                "profile": self.profile_mgr.get_current_profile().__dict__,
                "context": self.active_context.__dict__,
                "settings": self._settings_payload()
            }
            return ApiResponse.success(message=tr("api.profile.activated", "已切换到环境: {profile_id}", profile_id=pid), data=res)
        except Exception as e:
            fallback_profile_id = ""
            fallback_context = None
            fallback_failed = False
            try:
                self._bootstrap_context('default', allow_fallback=False)
                fallback_profile_id = str(getattr(getattr(self, 'active_context', None), 'profile_id', '') or '').strip()
                fallback_context = self.active_context.__dict__ if self.active_context else None
            except Exception:
                fallback_failed = True

            message = tr("api.profile.activate_failed_fallback", "切换到环境 {profile_id} 失败，已回退 default。", profile_id=pid)
            if fallback_failed:
                message = tr(
                    "api.profile.activate_failed_fallback_failed",
                    "切换到环境 {profile_id} 失败，且回退 default 也失败。请检查环境路径和配置文件权限。",
                    profile_id=pid,
                )
            return ApiResponse.error(
                message,
                data={
                    "requested_profile_id": str(pid or "").strip(),
                    "fallback_profile_id": fallback_profile_id,
                    "active_profile_id": fallback_profile_id,
                    "context": fallback_context,
                    "settings": self._settings_payload(),
                },
                code="PROFILE.ACTIVATE_FALLBACK_FAILED" if fallback_failed else "PROFILE.ACTIVATE_FAILED",
                detail=e,
                context={
                    "requested_profile_id": str(pid or "").strip(),
                    "fallback_profile_id": fallback_profile_id,
                    "fallback_failed": fallback_failed,
                },
            )
    
    @log_api_call
    def profiles_scan_orphaned(self):
        """扫描可恢复的配置"""
        orphans = self.profile_mgr.scan_orphaned_profiles()
        return ApiResponse.success(orphans)

    @log_api_call
    def profile_import_orphaned(self, profile_data):
        """导入选定的配置"""
        success, msg = self.profile_mgr.import_profile_from_disk(profile_data)
        if success:
            return ApiResponse.success(message=msg)
        else:
            return ApiResponse.error(msg)

    # ==========================================
    #  14. 外置数据管理 (External Data)
    # ==========================================
    def _commit_external_data(self, task, data_type: str, target: Path, prepared: dict[str, Any]) -> None:
        """只在短提交段替换正式文件；任何加载失败都恢复文件、数据库和规则内存。"""
        if task._cancel_event.is_set():
            raise InterruptedError("Task cancelled by user")
        rule_mgr = self.sorter.rule_mgr if self.sorter else None
        if data_type == "community_rules" and rule_mgr is None:
            raise RuntimeError("规则引擎未初始化，无法加载社区规则")
        snapshot = {}
        if rule_mgr and data_type in {"community_rules", "workshop_db"}:
            names = ("community_rules", "community_rules_update_time") if data_type == "community_rules" else ("workshop_rules_cache",)
            snapshot = {name: getattr(rule_mgr, name) for name in names}
        backup = target.with_name(f".{target.name}.{task.task_id}.previous")
        had_previous = target.exists()
        is_database = data_type in {"workshop_db", "instead_db"}
        transaction = self.workshop_db_mgr.dataset_transaction(data_type) if is_database else nullcontext()
        replaced = False
        recovery_failed = False
        try:
            if had_previous:
                shutil.copy2(target, backup)
            # 提交开始后只做本地操作；取消在此之前生效，此后必须先完成提交或恢复。
            if task._cancel_event.is_set():
                raise InterruptedError("Task cancelled by user")
            self.download_mgr._set_task_phase(task, "committing")
            self.download_mgr._emit_progress(task)
            with transaction:
                os.replace(Path(task.metadata["staged_path"]), target)
                replaced = True
                if is_database:
                    self.workshop_db_mgr.import_prepared_dataset(data_type, target, prepared)
                    if data_type == "workshop_db" and rule_mgr:
                        rule_mgr.build_workshop_rules(raise_errors=True)
                elif data_type == "community_rules":
                    rule_mgr.community_rules = prepared["rules"]
                    rule_mgr.community_rules_update_time = rule_mgr._parse_community_rules_timestamp(prepared)
        except BaseException:
            for name, value in snapshot.items():
                setattr(rule_mgr, name, value)
            if replaced:
                try:
                    if had_previous:
                        os.replace(backup, target)
                    else:
                        os.replace(target, task.metadata["staged_path"])
                except OSError:
                    # 恢复失败时保留完整备份，任务清理不得把唯一旧副本一起删掉。
                    recovery_failed = True
                    task.metadata.pop("temporary_dir", None)
                    logger.error("外部数据恢复失败，保留恢复目录: target=%s backup=%s", target, backup, exc_info=True)
                    raise
            raise
        finally:
            if not recovery_failed and backup.exists():
                try:
                    backup.unlink()
                except OSError:
                    logger.warning("外部数据旧文件备份暂未清理: path=%s", backup, exc_info=True)
        task.dest_path = str(target)

    @log_api_call
    def update_external_db(self, data_type: str) -> dict[str, Any]:
        """
        更新外置数据。

        下载、结构验证和加载提交属于同一个任务；MP 适配缓存由源码包生成。
        """
        try:
            dataset_specs = {
                "community_rules": {
                    "path": settings.config.community_rules_path,
                    "url": settings.config.community_rules_url,
                    "success_message": tr("api.external_data.community_rules_done", "社区规则库更新完毕！"),
                    "error_message": tr("api.external_data.community_rules_failed", "社区规则库更新失败！"),
                    "start_message": tr("api.external_data.community_rules_started", "社区规则库开始更新"),
                },
                "workshop_db": {
                    "path": settings.config.community_workshop_db_path,
                    "url": settings.config.community_workshop_db_url,
                    "success_message": tr("api.external_data.workshop_db_done", "社区工坊数据库更新完毕！"),
                    "error_message": tr("api.external_data.workshop_db_failed", "社区工坊数据库更新失败！"),
                    "start_message": tr("api.external_data.workshop_db_started", "社区工坊数据库开始更新"),
                },
                "instead_db": {
                    "path": settings.config.community_instead_db_path,
                    "url": settings.config.community_instead_db_url,
                    "success_message": tr("api.external_data.instead_db_done", "替代 Mod 数据库更新完毕！"),
                    "error_message": tr("api.external_data.instead_db_failed", "替代 Mod 数据库更新失败！"),
                    "start_message": tr("api.external_data.instead_db_started", "替代 Mod 数据库开始更新"),
                },
                "multiplayer_compatibility": {
                    "path": settings.config.multiplayer_compatibility_path,
                    "url": settings.config.multiplayer_compatibility_url,
                    "success_message": tr("api.external_data.multiplayer_compatibility_done", "Multiplayer 兼容表更新完毕！"),
                    "error_message": tr("api.external_data.multiplayer_compatibility_failed", "Multiplayer 兼容表更新失败！"),
                    "start_message": tr("api.external_data.multiplayer_compatibility_started", "Multiplayer 兼容表开始更新"),
                },
                "mp_compat_package_ids": {
                    "path": settings.config.mp_compat_package_ids_path,
                    "url": settings.config.mp_compat_package_ids_url,
                    "success_message": tr("api.external_data.mp_compat_package_ids_done", "Multiplayer Compatibility 适配缓存生成完毕！"),
                    "error_message": tr("api.external_data.mp_compat_package_ids_failed", "Multiplayer Compatibility 适配缓存生成失败！"),
                    "start_message": tr("api.external_data.mp_compat_package_ids_started", "Multiplayer Compatibility 适配缓存开始生成"),
                },
            }
            spec = dataset_specs.get(data_type)
            if not spec:
                return ApiResponse.error(
                    "无效的外部数据类型",
                    code="EXTERNAL_DATA.INVALID_TYPE",
                    context={"data_type": data_type},
                    user_message=tr("api.external_data.invalid_type", "无法更新外部数据：数据类型无效。请刷新界面后重试。"),
                )

            full_path = str(spec["path"] or "")
            url = str(spec["url"] or "")
            if not full_path or not url:
                return ApiResponse.error(tr("api.external_data.path_or_url_missing", "更新地址或目标路径未配置"))
            full_path = str(Path(full_path).resolve())
            source_url = url

            file_folder = os.path.dirname(full_path)
            file_name = os.path.basename(full_path)
            if not os.path.exists(file_folder):
                os.makedirs(file_folder, exist_ok=True)

            logger.info("开始更新外部数据。type=%s url=%s target=%s", data_type, url, full_path)

            prepared_holder: dict[str, Any] = {}

            def prepare(path: str, cancel_check=None):
                if cancel_check:
                    cancel_check()
                if data_type == "community_rules":
                    prepared = RuleManager.prepare_community_rules(Path(path))
                elif data_type in {"workshop_db", "instead_db"}:
                    prepared = self.workshop_db_mgr.prepare_dataset(data_type, Path(path))
                elif data_type == "multiplayer_compatibility":
                    prepared = {"payload": self.multiplayer_compat_mgr.prepare_official_compatibility(Path(path))}
                elif data_type == "mp_compat_package_ids":
                    prepared = {"payload": self.multiplayer_compat_mgr.prepare_mp_compat_cache(Path(path), source_url, cancel_check=cancel_check)}
                else:
                    return True
                if cancel_check:
                    cancel_check()
                prepared_holder["value"] = prepared
                return True

            def on_db_ready(task):
                EventBus.send_toast(spec["success_message"], type="success")

            def commit(task):
                prepared = prepared_holder["value"]
                if data_type in {"multiplayer_compatibility", "mp_compat_package_ids"}:
                    write_json_atomic(task.metadata["staged_path"], prepared["payload"], indent=2)
                self._commit_external_data(task, data_type, Path(full_path), prepared)

            if data_type == "mp_compat_package_ids":
                url = self.multiplayer_compat_mgr._normalize_source_archive_url(url)
            capability = self.github_mgr.github_url_capability(url) or "raw"
            candidates = self.github_mgr._github_download_candidates(url)
            url, *fallback_urls = candidates
            task_id = self.download_mgr.add_task(
                url=url,
                dest_dir=file_folder,
                filename=file_name,
                fallback_urls=fallback_urls,
                validate_download_with_cancel=prepare,
                on_post_download=commit,
                on_source_result=lambda source, success: self.github_mgr.record_mirror_result(source, success=success, capability=capability),
                on_complete=on_db_ready,
                title=spec["start_message"],
                metadata={"external_data_type": data_type, "defer_replace": True},
                network_override=network_mgr.snapshot_config(), destination_key="external-data:" + normalize_path_for_compare(full_path),
            )

            return ApiResponse.success(data={"task_id": task_id}, message=spec["start_message"])
        except Exception as e:
            return ApiResponse.error(
                "启动外部数据更新失败",
                code="EXTERNAL_DATA.UPDATE_START_FAILED",
                detail=e,
                context={"data_type": data_type},
                user_message=tr("api.external_data.update_start_failed", "启动外部数据更新失败。请检查更新地址、网络连接、代理设置和目标目录写入权限。"),
            )
    
    @log_api_call
    def lifecycle_check_updates(self):
        """
        生命周期核心：同时检查 workshop 域与 self 域的已安装模组更新状态。

        - workshop 域：优先使用 Steamworks 试验适配层读取 Steam 客户端本机状态；
        - self 域：继续使用 Steam Web API 在线时间与本地安装时间做比对。
        """
        perf_start_at = time.perf_counter()
        workshop_local_data = self.steam_mgr.workshop_merged_data()
        manager_local_data = self.steam_mgr.steamcmd_merged_data()

        workshop_installed_wids = {
            str(item.get("workshop_id") or "").strip()
            for item in workshop_local_data.values()
            if item.get("is_installed") and str(item.get("workshop_id") or "").strip().isdigit()
        }
        self_installed_wids = {
            str(item.get("workshop_id") or "").strip()
            for item in manager_local_data.values()
            if item.get("is_installed") and str(item.get("workshop_id") or "").strip().isdigit()
        }

        logger.debug(
            "生命周期更新检查：workshop 合并数据 %s 条，已安装 %s 条；self 合并数据 %s 条，已安装 %s 条",
            len(workshop_local_data),
            len(workshop_installed_wids),
            len(manager_local_data),
            len(self_installed_wids),
        )
        _log_startup_perf(
            "lifecycle_check_updates",
            "merged_data_ready",
            perf_start_at,
            workshop_total=len(workshop_local_data),
            workshop_installed=len(workshop_installed_wids),
            self_total=len(manager_local_data),
            self_installed=len(self_installed_wids),
        )

        updates_available = []

        if workshop_installed_wids:
            steam_running = bool(self.steam_mgr.is_steam_running())
            if not steam_running:
                logger.debug(
                    "生命周期更新检查[workshop]：Steam 未运行，跳过 Steamworks 检查（待检 %s 条）",
                    len(workshop_installed_wids),
                )
            else:
                workshop_state_result = self.steam_mgr.query_workshop_item_states(
                    list(workshop_installed_wids),
                    timeout_seconds=12.0,
                )
                workshop_states = workshop_state_result.get("states") if isinstance(workshop_state_result, dict) else {}
                workshop_states = workshop_states if isinstance(workshop_states, dict) else {}
                _log_startup_perf(
                    "lifecycle_check_updates",
                    "workshop_states_ready",
                    perf_start_at,
                    checked=len(workshop_installed_wids),
                    hits=len(workshop_states),
                    ready=bool(workshop_state_result.get("ready")) if isinstance(workshop_state_result, dict) else False,
                )
                logger.debug(
                    "生命周期更新检查[workshop]：Steamworks 可用 %s，ready %s，检查 %s 条，命中状态 %s 条，detail=%s",
                    bool(workshop_state_result.get("available")) if isinstance(workshop_state_result, dict) else False,
                    bool(workshop_state_result.get("ready")) if isinstance(workshop_state_result, dict) else False,
                    len(workshop_installed_wids),
                    len(workshop_states),
                    str((workshop_state_result or {}).get("detail") or ""),
                )
                for local_item in workshop_local_data.values():
                    if not local_item.get("is_installed"):
                        continue
                    wid = str(local_item.get("workshop_id") or "").strip()
                    state_info = workshop_states.get(wid) or {}
                    if not state_info or not state_info.get("needs_update"):
                        continue
                    updates_available.append({
                        "workshop_id": wid,
                        "title": wid,
                        "source": "workshop",
                        "local_time": int(local_item.get("time_downloaded") or local_item.get("installed_version_time") or 0),
                        "online_time": int(local_item.get("latest_version_time") or 0),
                        "preview_url": "",
                    })

        if self_installed_wids:
            online_details, _ = SteamWebAPI.fetch_item_details(
                list(self_installed_wids),
                trace_label="lifecycle_check_updates:self",
            )
            _log_startup_perf(
                "lifecycle_check_updates",
                "self_details_ready",
                perf_start_at,
                checked=len(self_installed_wids),
                hits=len(online_details or {}),
            )
            for local_item in manager_local_data.values():
                if not local_item.get('is_installed'):
                    continue
                wid = str(local_item.get('workshop_id') or '').strip()
                online_info = online_details.get(wid)
                if not online_info:
                    continue
                local_time = int(local_item.get('time_downloaded') or local_item.get('installed_version_time') or 0)
                online_time = int(online_info.get('time_updated') or 0)
                if online_time <= local_time + 3600 * 1000:
                    continue
                updates_available.append({
                    "workshop_id": wid,
                    "title": online_info.get("title") or wid,
                    "source": "self",
                    "local_time": local_time,
                    "online_time": online_time,
                    "preview_url": online_info.get("preview_url") or "",
                })
        else:
            logger.debug("生命周期更新检查[self]：没有可检查的已安装 self 模组")

        _log_startup_perf(
            "lifecycle_check_updates",
            "result_ready",
            perf_start_at,
            updates=len(updates_available),
        )
        return ApiResponse.success({"updates": updates_available})

    @log_api_call
    def get_replacement_suggestion(self, package_id: str):
        """
        获取 Mod 替换建议：根据当前启用的 Mod，查询是否有更好的替代版本
        """
        # 1. 从数据库查询当前启用的 Mod 信息
        game_version = self.active_context.game_version if self.active_context else ''
        ext_mod = ExtDAO.get_replacement_suggestion(package_id, game_version)
        if not ext_mod: return ApiResponse.warning(tr("api.workshop.no_replacement_suggestion", "Mod {package_id} 没有替换建议", package_id=package_id))
        return ApiResponse.success({"replacement": ext_mod})
        
    @log_api_call
    def lifecycle_resolve_dependencies(self, active_package_ids: list):
        """
        一键检测前置依赖：扫描当前启用的包，找出缺失的依赖，并直接转换为可下载的工坊 ID
        """
        # 1. 搜集当前启用的所有 Mod 数据
        installed_mods = ModDAO.get_profile_mods(self.active_context)
        installed_map = {
            parse_package_token(mod.get("package_id")).canonical_package_id: mod
            for mod in installed_mods
            if parse_package_token(mod.get("package_id")).canonical_package_id
        }
        installed_pids = set(installed_map)
        rule_mgr = self.sorter.rule_mgr if (self.sorter and self.sorter.rule_mgr) else None
        missing_dependencies = {} # { "workshop_id": "name" }
        # 2. 遍历启用的 Mod，提取依赖要求
        for raw_pid in active_package_ids:
            token_info = parse_package_token(raw_pid)
            pid = token_info.canonical_package_id
            if not pid:
                continue
            mod_data = installed_map.get(pid)
            selected_mod = select_mod_instance(mod_data, raw_pid)

            if selected_mod:
                if rule_mgr:
                    _, effective_rules = resolve_mod_rules(rule_mgr, raw_pid, mod_data)
                    dependency_rules = effective_rules.get("dependencies", [])
                else:
                    dependency_rules = selected_mod.get("dependencies_mods", [])
                for raw_dep in dependency_rules:
                    # 兼容旧缓存中直接保存包名字符串的依赖格式。
                    dep = raw_dep if isinstance(raw_dep, dict) else {"package_id": raw_dep}
                    target_pid = normalize_package_id(dep.get("target_id") or dep.get("package_id"))
                    if not target_pid or target_pid in installed_pids:
                        continue
                    alternatives = [normalize_package_id(item) for item in dep.get("alternatives", [])]
                    if any(item in installed_pids for item in alternatives if item):
                        continue
                    wid = ExtDAO.get_workshop_id_by_package(target_pid)
                    if wid:
                        missing_dependencies[wid] = target_pid

            # 没有规则管理器时保留旧的外置库兜底；正常运行时外置规则已包含在 effective_rules 中，
            # 不再额外按单一工坊包名重复判定，避免和 workshop_rules_as_dependency 开关不一致。
            if rule_mgr:
                continue
            self_wid = ExtDAO.get_workshop_id_by_package(pid)
            if self_wid:
                meta = ExtDAO.get_manifest_by_workshop_id(self_wid)
                if meta and meta.dependencies_mods:
                    dep_manifest_map = ExtDAO.get_manifests_by_workshop_ids(list(meta.dependencies_mods.keys()))
                    for dep_wid, dep_name in meta.dependencies_mods.items():
                        dep_meta = dep_manifest_map.get(str(dep_wid))
                        dep_pid = normalize_package_id(dep_meta.package_id if dep_meta else "")
                        if dep_pid and dep_pid not in installed_pids:
                            missing_dependencies[dep_wid] = dep_name
        if not missing_dependencies:
            return ApiResponse.success({"missing": []}, message=tr("api.dependencies.complete", "前置依赖完整，无需补充。"))
        # 3. 补充线上详情供 UI 渲染 (名称、封面)
        details, ids_to_fetch = SteamWebAPI.fetch_item_details(list(missing_dependencies.keys()))
        result = []
        for wid, fallback_name in missing_dependencies.items():
            info = details.get(wid, {})
            result.append({
                "workshop_id": wid,
                "name": info.get("title", fallback_name),
                "preview_url": info.get("preview_url", "")
            })
        return ApiResponse.success({"missing": result})
    
    @log_api_call
    def get_mod_workshop_detail(self, workshop_id: str, force_refresh: bool = False):
        """
        获取单个 Mod 的完整工坊详情（含截图、长介绍、在线状态）
        """
        if not workshop_id: return ApiResponse.error(tr("api.workshop.invalid_workshop_id", "无效的工坊 ID"))
        # 1. 调度：从缓存或网络获取
        details, ids_to_fetch = SteamWebAPI.fetch_item_details([workshop_id], force_refresh=force_refresh)
        info = details.get(str(workshop_id))
        if not info: return ApiResponse.error(tr("api.workshop.steam_detail_unavailable", "无法从 Steam 获取该模组详情"))
        
        # 需要先查出这个工坊 ID 对应的 PackageID, 才能查询替代建议
        meta = ExtDAO.get_merged_meta_by_workshop_id(str(workshop_id))
        replacement = None
        game_version = self.active_context.game_version if self.active_context else ''
        if meta and meta.get("package_id"):
            replacement = self.workshop_db_mgr.check_replacement(str(meta.get("package_id")), game_version)
        # 3. 组合最终对象
        return ApiResponse.success({
            "workshop_id": workshop_id,
            "title": info["title"],
            "description": info["description"],
            "screenshots": info.get("screenshots", []),
            "preview_url": info["preview_url"],
            "online_time": info["time_updated"],
            "replacement": replacement # 如果有替代品，这里会包含 new_id 和 new_name
        })
    
    @log_api_call
    def get_workshop_ids_by_package_ids_map(self, package_ids: list[str]):
        """
        根据 PackageID 获取对应的 WorkshopID 映射
        """
        if not package_ids: return ApiResponse.error(tr("api.workshop.invalid_package_id", "无效的 PackageID"))
        current_game_version = self.active_context.game_version if self.active_context else ""
        details = ExtDAO.get_workshop_details_by_package_ids(package_ids, current_game_version=current_game_version)
        if not details:
            return ApiResponse.error(tr("api.workshop.workshop_id_not_found", "未找到对应的 WorkshopID"))
        return ApiResponse.success({
            package_id: (((detail or {}).get("display") or {}).get("selected") or {}).get("workshop_id")
            for package_id, detail in details.items()
            if (((detail or {}).get("display") or {}).get("selected") or {}).get("workshop_id")
        })
    
    @log_api_call
    def get_workshop_details_by_package_ids(self, package_ids: list):
        """
        批量获取包名对应的缓存信息（完全离线，无网络请求）
        """
        try:
            current_game_version = self.active_context.game_version if self.active_context else ""
            res = ExtDAO.get_workshop_details_by_package_ids(package_ids, current_game_version=current_game_version)
            return ApiResponse.success(res)
        except Exception as e:
            logger.error("按 PackageID 读取工坊详情失败: %s", e, exc_info=True)
            return ApiResponse.error("读取工坊映射详情失败", code="WORKSHOP.PACKAGE_DETAIL_MAP_FAILED", detail=e, user_message=tr("api.workshop.package_detail_map_failed", "读取工坊映射详情失败。请检查外置工坊数据库是否完整。"))

    @log_api_call
    def get_install_sources_by_package_ids(self, package_ids: list):
        """
        批量获取 package_id 的原版安装来源与替代安装来源。
        """
        try:
            current_game_version = self.active_context.game_version if self.active_context else ""
            res = ExtDAO.get_install_sources_by_package_ids(package_ids, current_game_version=current_game_version)
            return ApiResponse.success(res)
        except Exception as e:
            logger.error("按 PackageID 读取安装来源失败: %s", e, exc_info=True)
            return ApiResponse.error("读取安装来源失败", code="WORKSHOP.INSTALL_SOURCE_MAP_FAILED", detail=e, user_message=tr("api.workshop.install_source_map_failed", "读取安装来源失败。请检查外置工坊数据库是否完整。"))
    
    @log_api_call
    def workspace_get_startup_inventory_summary(self):
        """
        启动库存轻量摘要，只返回自动扫描和提示需要的异常事件。
        不触发 workspace_get_all_domains 的全量矩阵、在线预热和生命周期更新检查。
        """
        perf_start_at = time.perf_counter()
        if not self.active_context or not self.active_context.is_healthy:
            _log_startup_perf("workspace_get_startup_inventory_summary", "early_return_unhealthy_context", perf_start_at)
            return ApiResponse.success({"events": [], "counts": {"changed": 0, "missing": 0, "deleted": 0, "update": 0}})

        workshop_map = self.steam_mgr.workshop_merged_data()
        subscribed_workshop_ids = [wid for wid, data in workshop_map.items() if data.get("is_subscribed")]
        ModMaintenanceDAO.find_missing_mods(False, subscribed_workshop_ids)
        matrix = ModDAO.get_triple_domain_assets(self.active_context)
        events: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        def normalize_timestamp(value: Any) -> int:
            try:
                return int(value or 0)
            except (TypeError, ValueError):
                return 0

        def push_event(event: dict[str, Any]):
            key = "|".join([
                str(event.get("status") or ""),
                str(event.get("store") or ""),
                str(event.get("workshopId") or ""),
                str(event.get("pathHash") or ""),
                normalize_path_for_compare(event.get("path")),
                str(event.get("downloadTime") or 0),
                str(event.get("latestTime") or 0),
                str(event.get("remoteManifest") or ""),
            ])
            if key in seen_keys:
                return
            seen_keys.add(key)
            events.append(event)

        for mod in [*(matrix.get("workshop") or []), *(matrix.get("self") or []), *(matrix.get("local") or [])]:
            state = str(mod.get("state") or MOD_ASSET_STATE_PRESENT).strip().lower()
            is_deleted = state == MOD_ASSET_STATE_DELETED
            is_missing = state == MOD_ASSET_STATE_MISSING or (not is_deleted and not str(mod.get("path") or "").strip())
            status = "deleted" if is_deleted else ("missing" if is_missing else "")
            base_event = {
                "store": str(mod.get("store") or "").strip() or "workshop",
                "workshopId": normalize_workshop_id(mod.get("workshop_id")),
                "pathHash": str(mod.get("path_hash") or "").strip(),
                "path": str(mod.get("path") or "").strip(),
                "name": str(mod.get("name") or mod.get("package_id") or mod.get("workshop_id") or "").strip(),
                "downloadTime": 0,
                "scannedTime": normalize_timestamp(mod.get("last_scanned_at")),
            }
            if status:
                push_event({**base_event, "status": status})

            if str(mod.get("store") or "").strip().lower() != "workshop":
                continue
            workshop_id = normalize_workshop_id(mod.get("workshop_id"))
            steam_status = workshop_map.get(workshop_id) if workshop_id else None
            has_update_event = not status and steam_status and steam_status.get("needs_update")
            if has_update_event:
                push_event({
                    **base_event,
                    "status": "update",
                    "localTime": normalize_timestamp(steam_status.get("time_downloaded") or steam_status.get("installed_version_time")),
                    "latestTime": normalize_timestamp(steam_status.get("latest_version_time")),
                    "localManifest": str(steam_status.get("local_manifest") or ""),
                    "remoteManifest": str(steam_status.get("remote_manifest") or ""),
                })
            download_time = normalize_timestamp((steam_status or {}).get("time_last_sync"))
            scanned_time = normalize_timestamp(mod.get("last_scanned_at"))
            if not has_update_event and base_event["path"] and download_time and download_time > scanned_time:
                push_event({**base_event, "status": "changed", "downloadTime": download_time, "scannedTime": scanned_time})

        counts = {
            "changed": sum(1 for event in events if event.get("status") == "changed"),
            "missing": sum(1 for event in events if event.get("status") == "missing"),
            "deleted": sum(1 for event in events if event.get("status") == "deleted"),
            "update": sum(1 for event in events if event.get("status") == "update"),
        }
        _log_startup_perf(
            "workspace_get_startup_inventory_summary",
            "result_ready",
            perf_start_at,
            events=len(events),
            changed=counts["changed"],
            missing=counts["missing"],
            deleted=counts["deleted"],
            update=counts["update"],
        )
        return ApiResponse.success({"events": events, "counts": counts})

    def workspace_get_all_domains(self):
        """
        三域数据全量获取 (统合 DB、ACF、Log 数据)
        """
        perf_start_at = time.perf_counter()
        # 1. 获取 Steam 状态数据 (ACF/Log)，只使用本地记录做缺失判定。
        ws_map = self.steam_mgr.workshop_merged_data()
        mg_map = self.steam_mgr.steamcmd_merged_data()
        subscribed_workshop_ids = [wid for wid, data in ws_map.items() if data.get("is_subscribed")]
        _log_startup_perf(
            "workspace_get_all_domains",
            "steam_maps_ready",
            perf_start_at,
            workshop=len(ws_map),
            steamcmd=len(mg_map),
            subscribed=len(subscribed_workshop_ids),
        )
        ModMaintenanceDAO.find_missing_mods(False, subscribed_workshop_ids)
        # 2. 获取数据库基础数据 (含有 URL)
        matrix = ModDAO.get_triple_domain_assets(self.active_context)
        replacements_map = {
            str(r['old_workshop_id']): r
            for r in self.workshop_db_mgr.get_replacements()
            if r.get('old_workshop_id')
        }
        _log_startup_perf(
            "workspace_get_all_domains",
            "matrix_ready",
            perf_start_at,
            workshop=len(matrix.get('workshop') or []),
            self_count=len(matrix.get('self') or []),
            local=len(matrix.get('local') or []),
            replacements=len(replacements_map),
        )
        github_download_map = {}
        if matrix.get('self'):
            github_records = list(GithubModRecord.select(
                GithubModRecord.repo_url,
                GithubModRecord.local_folder,
                GithubModRecord.installed_version,
            ).where(GithubModRecord.local_folder.is_null(False)).dicts())
            github_urls = [str(record.get("repo_url") or "").strip() for record in github_records if str(record.get("repo_url") or "").strip()]
            latest_success_time = {}
            if github_urls:
                success_logs = (
                    GithubTimeline
                    .select(GithubTimeline.repo_url, GithubTimeline.time)
                    .where((GithubTimeline.repo_url.in_(github_urls)) & (GithubTimeline.action == "success"))
                    .order_by(GithubTimeline.repo_url, GithubTimeline.time.desc())
                )
                for log in success_logs:
                    latest_success_time.setdefault(str(log.repo_url), int(log.time or 0))

            github_download_map = {
                normalize_path_for_compare(_resolve_github_local_path(record.get("local_folder"))): {
                    "repo_url": str(record.get("repo_url") or "").strip(),
                    "download_time": latest_success_time.get(str(record.get("repo_url") or "").strip(), 0),
                    "source": "github_timeline_success",
                    "installed_version": str(record.get("installed_version") or "").strip(),
                }
                for record in github_records
                if _resolve_github_local_path(record.get("local_folder")) and latest_success_time.get(str(record.get("repo_url") or "").strip(), 0)
            }
        _log_startup_perf(
            "workspace_get_all_domains",
            "github_status_ready",
            perf_start_at,
            github_records=len(github_download_map),
        )
        
        known_workshop_ids = set()
        # install_self_ids = set()
        
        def build_steam_download_status(steam_status: dict | None):
            status = steam_status or {}
            try:
                download_time = int(status.get("time_last_sync") or 0)
            except (TypeError, ValueError):
                download_time = 0
            if download_time <= 0: return None
            return {"download_time": download_time, "source": "steam_sync_log"}

        def inject_workspace_fields(mod: dict, steam_map: dict | None = None):
            wid = str(mod.get('workshop_id') or '')
            if steam_map and wid and wid in steam_map:
                mod['steam_status'] = steam_map[wid]
                download_status = build_steam_download_status(mod['steam_status'])
                if download_status:
                    mod['download_status'] = download_status
            if str(mod.get('source') or '').strip().lower() == 'github':
                download_status = github_download_map.get(normalize_path_for_compare(mod.get('path')))
                if download_status:
                    mod['download_status'] = download_status
            mod['replacement'] = replacements_map.get(wid)
            state = str(mod.get('state') or MOD_ASSET_STATE_PRESENT).strip().lower()
            if state not in {MOD_ASSET_STATE_PRESENT, MOD_ASSET_STATE_MISSING, MOD_ASSET_STATE_DELETED}:
                state = MOD_ASSET_STATE_PRESENT
            is_deleted = state == MOD_ASSET_STATE_DELETED
            is_missing = state == MOD_ASSET_STATE_MISSING or (not is_deleted and not str(mod.get('path') or '').strip())
            mod['state'] = state
            mod['is_missing'] = is_missing
            mod['is_deleted'] = is_deleted
            mod['is_unavailable'] = is_missing or is_deleted
            if is_missing and wid and str(mod.get('store') or '').lower() == 'workshop':
                is_subscribed = (mod.get('steam_status') or {}).get('is_subscribed') is True
                mod['workshop_missing_status'] = 'subscribed_missing' if is_subscribed else 'not_subscribed_missing'
                mod['workshop_missing_can_unsubscribe'] = is_subscribed
            return wid

        # 3. 为已有的物理模组注入 Steam 状态
        for mod in matrix['workshop']:
            wid = inject_workspace_fields(mod, ws_map)
            if wid:
                known_workshop_ids.add(wid)
        
        # 为 self (管理器) 域注入数据
        for mod in matrix['self']:
            inject_workspace_fields(mod, mg_map)
            # if mod.get('path'): install_self_ids.add(wid)
        
        for mod in matrix['local']:
            inject_workspace_fields(mod)
        _log_startup_perf(
            "workspace_get_all_domains",
            "workspace_fields_injected",
            perf_start_at,
            known_workshop=len(known_workshop_ids),
        )
        
        # 4. 核心逻辑：找出“已订阅但物理丢失”的模组 (Ghost Mods)
        # ACF 中仍标记订阅、但 DB 没有对应工坊资产的条目，仍然属于“工坊列表”视图。
        ghost_ws_ids = set([wid for wid, data in ws_map.items() if data.get('is_subscribed')]) - known_workshop_ids
        # ghost_self_ids = set([wid for wid, data in mg_map.items() if data.get('is_subscribed')]) - install_self_ids
        
        # 5. 从 ExtDB (外置社区库) 中获取这些幽灵模组的信息，使其在 UI 上能显示名字和图片
        all_ghost_ids = list(ghost_ws_ids)
        ghost_meta_map = {}
        if all_ghost_ids:
            ghost_meta_map = ExtDAO.get_workshop_details_by_workshop_ids(all_ghost_ids)
        _log_startup_perf(
            "workspace_get_all_domains",
            "ghosts_ready",
            perf_start_at,
            ghost_count=len(all_ghost_ids),
            ghost_meta=len(ghost_meta_map),
        )

        # 构造幽灵模组对象并塞回对应列表
        def create_ghost(wid, store_type, steam_status):
            meta = ghost_meta_map.get(wid, {})
            return {
                "workshop_id": wid,
                "package_id": f"ghost.{wid}", # 临时包名防止前端 key 报错
                "name": meta.get('name') or "",
                "preview_url": meta.get('preview_url'),
                "path": "", # 路径为空
                "path_hash": f"ghost_{store_type}_{wid}", # 临时唯一哈希
                "store": store_type,
                "source": "workshop",
                "state": MOD_ASSET_STATE_MISSING,
                "is_missing": True,
                "is_deleted": False,
                "is_unavailable": True,
                "steam_status": steam_status,
                "replacement": replacements_map.get(wid),
                "workshop_missing_status": "subscribed_missing",
                "workshop_missing_can_unsubscribe": True,
            }
        for wid in ghost_ws_ids:
            matrix['workshop'].append(create_ghost(wid, 'workshop', ws_map.get(wid)))
            
        res = {
            "workshop": matrix['workshop'],
            "self": matrix['self'],
            "local": matrix['local'],
        }
        
        missing_workshop_ids = list({
            str(mod.get("workshop_id") or "").strip()
            for mod in matrix["workshop"]
            if mod.get("is_missing") and str(mod.get("workshop_id") or "").strip().isdigit()
        })
        if missing_workshop_ids:
            import threading
            threading.Thread(target=self._bg_probe_missing_workshop_items, args=(missing_workshop_ids,), daemon=True).start()

        # 6. 后台触发在线比对，统一只针对 self / SteamCMD 域做在线状态预热与更新标记。
        all_wids = list({
            str(item.get("workshop_id") or "").strip()
            for item in mg_map.values()
            if item.get("is_installed") and str(item.get("workshop_id") or "").strip().isdigit()
        })
        logger.debug(
            "工作区在线预热[self]：workshop 总数 %s / 已安装 %s，steamcmd 总数 %s / 已安装 %s，实际预热 %s",
            len(ws_map),
            sum(1 for item in ws_map.values() if item.get("is_installed")),
            len(mg_map),
            sum(1 for item in mg_map.values() if item.get("is_installed")),
            len(all_wids),
        )
        if all_wids:
            import threading
            threading.Thread(target=self._bg_check_online_updates, args=(all_wids,), daemon=True).start()

        _log_startup_perf(
            "workspace_get_all_domains",
            "result_ready",
            perf_start_at,
            workshop=len(matrix["workshop"]),
            self_count=len(matrix["self"]),
            local=len(matrix["local"]),
            missing=len(missing_workshop_ids),
            preheat=len(all_wids),
        )
        return ApiResponse.success(res)

    def _bg_probe_missing_workshop_items(self, workshop_ids: list[str]):
        """后台探查缺失工坊项目是否仍可从 Steam 获取详情，用于给 UI 标记疑似下架。"""
        probe_result = SteamWebAPI.probe_item_availability(workshop_ids)
        from backend.utils.event_bus import EventBus
        EventBus.emit('workspace-missing-workshop-probe', probe_result)
    
    def _bg_check_online_updates(self, all_wids: list):
        """后台静默检测，完成后通过 EventBus 推送"""
        online_info, ids_to_fetch = SteamWebAPI.fetch_item_details(
            all_wids,
            only_cache=True,
            trace_label="workspace_preheat:self",
        )
        logger.debug(
            "工作区在线预热[self]：缓存预热完成，命中 %s 条，待联网 %s 条（本阶段不发起在线请求）",
            len(online_info),
            len(ids_to_fetch),
        )
        # 把算好的 online_info 推给前端，前端进行响应式合并
        from backend.utils.event_bus import EventBus
        EventBus.emit('workspace-online-update', online_info)
        
        # matrix['need_refresh'] = ids_to_fetch
        # def mark_update(mod_list):
        #     for mod in mod_list:
        #         wid = str(mod.get('workshop_id'))
        #         if wid in online_info and 'steam_status' in mod:
        #             local_time = mod['steam_status'].get('time_downloaded') or \
        #                         mod['steam_status'].get('installed_version_time') or 0
        #             online_time = online_info[wid].get('time_updated', 0)
        #             # 注入更新标记, 云端更新时间大于本地下载时间 + 1h 则认为有更新
        #             mod['has_update'] = online_time > (local_time + 3600 * 1000)
        #             mod['online_info'] = online_info[wid] # 顺便存一份云端简介和标题
        # mark_update(matrix['workshop'])
        # mark_update(matrix['self'])
        # return ApiResponse.success(matrix)
    
    @log_api_call
    def workspace_trigger_online_refresh(self, workshop_ids: list):
        """
        第二阶段：异步网络请求，通过 EventBus 分批推送最新状态
        """
        normalized_ids = []
        seen_ids = set()
        for workshop_id in workshop_ids or []:
            normalized_id = str(workshop_id or "").strip()
            if not normalized_id or not normalized_id.isdigit() or normalized_id in seen_ids:
                continue
            seen_ids.add(normalized_id)
            normalized_ids.append(normalized_id)

        logger.debug("工作区强制在线刷新：收到 %s 个请求 ID，规范化后 %s 个", len(workshop_ids or []), len(normalized_ids))
        if not normalized_ids:
            return ApiResponse.success(message=tr("api.workspace.no_refreshable_workshop_items", "没有可刷新的工坊项目"))

        def worker():
            from backend.managers.mgr_steam_api import SteamWebAPI
            from backend.utils.event_bus import EventBus
            
            # 100 个一组分批请求，防止 URL 过长或单次请求过久
            for i in range(0, len(normalized_ids), 100):
                batch = normalized_ids[i:i+100]
                # 这里调用真实的联网请求
                online_data, _ = SteamWebAPI.fetch_item_details(
                    batch,
                    force_refresh=True,
                    trace_label="workspace_force_refresh:self",
                )
                
                # 每完成一批，立即推送
                EventBus.emit('workspace-online-update', online_data)
                
        import threading
        threading.Thread(target=worker, daemon=True).start()
        return ApiResponse.success(message=tr("api.workspace.online_refresh_started", "后台更新检查已启动"))

    def _normalize_workshop_id_batch(self, workshop_ids: list, limit: int = 300) -> list[str]:
        """把前端传入的工坊 ID 收束为去重后的数字列表，避免后台预热收到脏输入。"""
        normalized_ids = []
        seen_ids = set()
        for workshop_id in workshop_ids or []:
            normalized_id = normalize_workshop_id(workshop_id, digits_only=True, min_length=6, max_length=20)
            if not normalized_id or normalized_id in seen_ids:
                continue
            seen_ids.add(normalized_id)
            normalized_ids.append(normalized_id)
            if len(normalized_ids) >= limit:
                break
        return normalized_ids

    def _emit_workshop_public_details_async(self, workshop_ids: list[str], *, force_refresh: bool = False, trace_label: str = "workshop_public_preheat"):
        """
        后台批量获取公开工坊详情，并复用 workspace-online-update 推给前端。

        这条链路只走公开 GetPublishedFileDetails 与在线缓存，不读取 Steam Web API Key。
        """
        normalized_ids = self._normalize_workshop_id_batch(workshop_ids)
        if not normalized_ids:
            return 0

        def worker():
            for i in range(0, len(normalized_ids), 100):
                batch = normalized_ids[i:i + 100]
                online_data, _ = SteamWebAPI.fetch_item_details(
                    batch,
                    force_refresh=force_refresh,
                    trace_label=trace_label,
                )
                if online_data:
                    patched_items = self._attach_workshop_translation_meta_to_items(list(online_data.values()))
                    online_data = {str(item.get("workshop_id") or ""): item for item in patched_items if isinstance(item, dict)}
                    EventBus.emit('workspace-online-update', online_data)

        threading.Thread(target=worker, daemon=True).start()
        return len(normalized_ids)

    def _emit_workshop_screenshots_async(self, workshop_id: str):
        """后台补当前详情项截图，完成后仍走统一公开详情推送事件。"""
        normalized_id = normalize_workshop_id(workshop_id, digits_only=True, min_length=6, max_length=20)
        if not normalized_id:
            return False

        def worker():
            screenshot_data = SteamWebAPI.fetch_and_cache_screenshots(normalized_id)
            if screenshot_data.get("screenshots"):
                EventBus.emit('workspace-online-update', {normalized_id: screenshot_data})

        threading.Thread(target=worker, daemon=True).start()
        return True
    
    @log_api_call
    def workspace_get_mod_timeline(self, workshop_id: str, is_steamcmd: bool = False):
        """获取 Mod 变动轨迹"""
        return ApiResponse.success(self.steam_mgr.get_item_timeline(workshop_id, is_steamcmd))
    
    @log_api_call
    def workshop_search(self, query: str, page: int = 1, filters: dict | None = None):
        """基础渠道：先返回外置缓存库，再后台预热当前页公开详情。"""
        data = ExtDAO.search_workshop(query, page, page_size=100, filters=filters)
        self._attach_workshop_translation_meta_to_result(data)
        # 普通模式不读 API Key。这里后台获取的是公开详情，用于让当前页 100 项逐步补封面、简介、更新时间等字段。
        self._emit_workshop_public_details_async(
            [item.get("workshop_id") for item in data.get("items", [])],
            trace_label="workshop_search:normal_page",
        )
        return ApiResponse.success(data)

    @log_api_call
    def workshop_search_enhanced(self, query: str, cursor: str = "*", page_size: int = 25, sort: str = "relevance", filters: dict | None = None):
        """增强渠道：搜索普通工坊物品，并补全当页详情。"""
        try:
            data = SteamWebAPI.search_workshop_items_enhanced(query, cursor=cursor, page_size=page_size, sort=sort, filters=filters)
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except ValueError as exc:
            return ApiResponse.warning("工坊搜索条件无效", code="WORKSHOP.SEARCH_ENHANCED_INVALID", detail=exc, context={"query": query, "cursor": cursor, "page_size": page_size, "sort": sort}, user_message=tr("api.workshop.search_invalid", "工坊搜索条件无效。请检查关键词、筛选条件或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("工坊搜索失败", code="WORKSHOP.SEARCH_ENHANCED_FAILED", detail=exc, context={"query": query}, user_message=tr("api.workshop.search_failed", "工坊搜索失败。请检查网络连接、Steam 服务状态和筛选条件后重试。"))

    @log_api_call
    def workshop_search_collections_enhanced(self, query: str, cursor: str = "*", page_size: int = 100, sort: str = "relevance", filters: dict | None = None):
        """增强渠道：搜索 Steam 合集。"""
        try:
            data = SteamWebAPI.search_workshop_collections_enhanced(query, cursor=cursor, page_size=page_size, sort=sort, filters=filters)
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except ValueError as exc:
            return ApiResponse.warning("合集搜索条件无效", code="WORKSHOP.COLLECTION_SEARCH_INVALID", detail=exc, context={"query": query, "cursor": cursor, "page_size": page_size, "sort": sort}, user_message=tr("api.workshop.collection_search_invalid", "合集搜索条件无效。请检查关键词、筛选条件或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("合集搜索失败", code="WORKSHOP.COLLECTION_SEARCH_ENHANCED_FAILED", detail=exc, context={"query": query}, user_message=tr("api.workshop.collection_search_failed", "合集搜索失败。请检查网络连接、Steam 服务状态和筛选条件后重试。"))

    @log_api_call
    def workshop_get_language_options(self):
        """获取 Steam 在线接口可用语言。"""
        return ApiResponse.success(get_steam_elanguage_options())

    @log_api_call
    def translation_get_providers(self):
        """获取当前可用翻译器。"""
        return ApiResponse.success(self.translation_mgr.list_providers())

    @log_api_call
    def translation_translate_document(self, document: dict | None, target_language: str, provider: str = DEFAULT_TRANSLATION_PROVIDER):
        """通用翻译入口：只处理文本段，不绑定具体业务缓存。"""
        if self.translation_mgr.provider_requires_ai(provider):
            ai_ready = self._ai_check_enable_with_config()
            if ai_ready.get("status") != "success":
                return ai_ready
        try:
            raw_document = document if isinstance(document, dict) else {}
            translation_document = TranslationDocument.from_segments(
                raw_document.get("segments", []) if isinstance(raw_document.get("segments"), list) else [],
                format=raw_document.get("format") or "plain_text",
                context=raw_document.get("context") or "",
                glossary=raw_document.get("glossary") if isinstance(raw_document.get("glossary"), list) else [],
            )
            result = self.translation_mgr.translate_document(translation_document, target_language, provider_id=provider)
            return ApiResponse.success(result.to_dict())
        except ValueError as exc:
            return ApiResponse.warning("翻译请求内容无效", code="TRANSLATION.DOCUMENT_INVALID", detail=exc, context={"provider": provider, "target_language": target_language}, user_message=tr("api.translation.document_invalid", "翻译请求内容无效。请检查要翻译的文本、目标语言和翻译服务配置。"))
        except Exception as exc:
            logger.error("通用翻译请求失败: %s", exc, exc_info=True)
            return ApiResponse.error("翻译失败", code="TRANSLATION.DOCUMENT_FAILED", detail=exc, context={"provider": provider, "target_language": target_language}, user_message=tr("api.translation.document_failed", "翻译失败。请检查翻译服务配置、网络连接和目标语言设置。"))

    def _build_workshop_translation_document(self, workshop_id: str, current_detail: dict[str, Any] | None = None) -> TranslationDocument:
        """把工坊详情整理成通用翻译文档；翻译系统本身不理解工坊字段。"""
        current_detail = current_detail or {}
        meta = ExtDAO.get_merged_meta_by_workshop_id(workshop_id) if workshop_id else None
        meta = meta or {}
        source_title = str(
            current_detail.get("original_title")
            or meta.get("title")
            or current_detail.get("title")
            or current_detail.get("name")
            or ""
        ).strip()
        source_description = str(
            current_detail.get("original_description")
            or meta.get("description")
            or current_detail.get("description")
            or current_detail.get("short_description")
            or ""
        ).strip()
        return TranslationDocument.from_segments(
            [
                {"key": "title", "role": "title", "text": source_title},
                {"key": "description", "role": "body", "text": source_description},
            ],
            format="steam_rich_text",
            context="Steam Workshop item detail",
        )

    def _attach_workshop_translation_meta(self, detail: dict[str, Any] | None, cached_translations: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if not isinstance(detail, dict):
            return detail
        # translations 只能来自本地缓存。Steam 返回或前端回传的 detail.translations
        # 属于展示态数据，不能反向参与缓存合并。
        translations = dict(cached_translations) if isinstance(cached_translations, dict) else None
        if translations is None:
            workshop_id = normalize_workshop_id(detail.get("workshop_id") or "", digits_only=True, min_length=6, max_length=20)
            row = WorkshopOnlineCache.get_or_none(WorkshopOnlineCache.workshop_id == workshop_id) if workshop_id else None
            translations = dict((row.translations if row else {}) or {})
        detail["translations"] = translations if isinstance(translations, dict) else {}
        detail["translation_source_hash"] = self.translation_mgr.build_source_hash(
            self._build_workshop_translation_document("", detail)
        )
        return detail

    def _attach_workshop_translation_meta_to_items(self, items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        """工坊数据出口统一附带翻译缓存；前端只选择显示，不负责再请求翻译缓存。"""
        if not isinstance(items, list) or not items:
            return items or []
        workshop_ids = [
            normalized_id
            for item in items
            if isinstance(item, dict)
            if (normalized_id := normalize_workshop_id(item.get("workshop_id") or "", digits_only=True, min_length=6, max_length=20))
        ]
        translation_map: dict[str, dict[str, Any]] = {}
        if workshop_ids:
            rows = (
                WorkshopOnlineCache
                .select(WorkshopOnlineCache.workshop_id, WorkshopOnlineCache.translations)
                .where(WorkshopOnlineCache.workshop_id.in_(list(dict.fromkeys(workshop_ids))))
            )
            translation_map = {str(row.workshop_id): dict(row.translations or {}) for row in rows}
        for item in items:
            if not isinstance(item, dict):
                continue
            workshop_id = normalize_workshop_id(item.get("workshop_id") or "", digits_only=True, min_length=6, max_length=20)
            self._attach_workshop_translation_meta(item, translation_map.get(workshop_id))
        return items

    def _attach_workshop_translation_meta_to_result(self, data: dict[str, Any] | None) -> dict[str, Any] | None:
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            data["items"] = self._attach_workshop_translation_meta_to_items(data["items"])
        return data

    def _save_workshop_translation_result(self, workshop_id: str, language: str, translation: dict[str, Any]) -> dict[str, Any]:
        with ext_db.atomic():
            row, _created = WorkshopOnlineCache.get_or_create(workshop_id=workshop_id)
            translations = dict((row.translations if row else {}) or {})
            translations[language] = translation
            row.translations = translations
            row.save(only=[WorkshopOnlineCache.translations])
            return translations

    @log_api_call
    def workshop_get_dlc_options(self):
        """获取 RimWorld / DLC 的 Steam AppID 选项。"""
        return ApiResponse.success(RIMWORLD_DLC_OPTIONS)

    @log_api_call
    def workshop_get_details(self, workshop_id: str):
        """基础渠道详情：缓存信息 + 旧版详情补全。"""
        details = SteamWebAPI.get_or_fetch_details(workshop_id)
        if details:
            self._attach_workshop_translation_meta(details)
            # 详情先用已有字段即时展示；截图抓取放后台增量推送，避免点击详情被网页抓图阻塞。
            self._emit_workshop_screenshots_async(workshop_id)
            return ApiResponse.success(details)
        return ApiResponse.error(tr("api.workshop.detail_not_found", "未找到模组详情"))

    @log_api_call
    def workshop_get_dependencies(self, workshop_id: str):
        """基础渠道：从外置缓存库读取依赖项目。"""
        try:
            data = ExtDAO.get_workshop_dependencies(workshop_id)
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except Exception as exc:
            return ApiResponse.error("获取依赖项目失败", code="WORKSHOP.DEPENDENCIES_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.dependencies_failed", "获取依赖项目失败。请检查外置工坊数据库是否已更新，或稍后重试。"))

    @log_api_call
    def workshop_search_dependents(self, workshop_id: str, page: int = 1, page_size: int = 20):
        """基础渠道：从外置缓存库反查生态关联项。"""
        try:
            data = ExtDAO.search_workshop_dependents(workshop_id, page=page, page_size=page_size)
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except Exception as exc:
            return ApiResponse.error("获取生态关联失败", code="WORKSHOP.DEPENDENTS_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.dependents_failed", "获取生态关联失败。请检查外置工坊数据库是否已更新，或稍后重试。"))

    @log_api_call
    def workshop_get_same_author(self, workshop_id: str, page: int = 1, page_size: int = 20):
        """基础渠道：从外置缓存库查找同作者作品。"""
        try:
            data = ExtDAO.get_workshop_same_author(workshop_id, page=page, page_size=page_size)
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except Exception as exc:
            return ApiResponse.error("获取作者作品失败", code="WORKSHOP.SAME_AUTHOR_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.same_author_failed", "获取作者作品失败。请检查网络连接或外置工坊数据库状态后重试。"))

    @log_api_call
    def workshop_preheat_public_details(self, workshop_ids: list[str], return_items: bool = False):
        """普通模式：后台批量获取公开详情，不使用 Steam Web API Key。"""
        if not return_items:
            count = self._emit_workshop_public_details_async(workshop_ids, trace_label="workshop_related:normal")
            return ApiResponse.success({"count": count})

        normalized_ids = self._normalize_workshop_id_batch(workshop_ids)
        if not normalized_ids:
            return ApiResponse.success({"count": 0, "items": [], "missing_ids": []})
        try:
            online_data, _ = SteamWebAPI.fetch_item_details(normalized_ids, trace_label="workshop_id_lookup:normal")
            items = self._attach_workshop_translation_meta_to_items(list((online_data or {}).values()))
            item_map = {str(item.get("workshop_id") or ""): item for item in items if isinstance(item, dict)}
            missing_ids = [workshop_id for workshop_id in normalized_ids if workshop_id not in item_map]
            if item_map:
                EventBus.emit('workspace-online-update', item_map)
            return ApiResponse.success({"count": len(items), "items": items, "missing_ids": missing_ids})
        except Exception as exc:
            return ApiResponse.error("获取公开工坊详情失败", code="WORKSHOP.PUBLIC_DETAILS_FAILED", detail=exc, context={"workshop_ids": normalized_ids}, user_message=tr("api.workshop.public_details_failed", "获取公开工坊详情失败。请检查网络连接、Steam 服务状态，或稍后重试。"))

    @log_api_call
    def workshop_get_enhanced_details(self, workshop_id: str, current_detail: dict | None = None):
        """增强渠道详情：复用当前项详情，只补全当前条目本体。"""
        try:
            details = SteamWebAPI.get_enhanced_workshop_detail(workshop_id, current_detail=current_detail)
            if details:
                self._attach_workshop_translation_meta(details)
                return ApiResponse.success(details)
            return ApiResponse.error(tr("api.workshop.detail_not_found", "未找到模组详情"))
        except ValueError as exc:
            return ApiResponse.warning("工坊详情请求无效", code="WORKSHOP.ENHANCED_DETAIL_INVALID", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.detail_invalid", "工坊详情请求无效。请检查工坊 ID 或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取工坊详情失败", code="WORKSHOP.ENHANCED_DETAIL_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.detail_failed", "获取工坊详情失败。请检查网络连接、Steam 服务状态，或稍后重试。"))

    @log_api_call
    def workshop_translate_detail(self, workshop_id: str, target_language: str, current_detail: dict | None = None, force: bool = False, provider: str = DEFAULT_TRANSLATION_PROVIDER):
        """翻译并缓存当前工坊详情标题与说明。"""
        if self.translation_mgr.provider_requires_ai(provider):
            ai_ready = self._ai_check_enable_with_config()
            if ai_ready.get("status") != "success":
                return ai_ready
        try:
            normalized_id = normalize_workshop_id(workshop_id, digits_only=True, min_length=6, max_length=20)
            if not normalized_id:
                raise ValueError(str(tr("api.workshop.invalid_id", "工坊 ID 不能为空或格式不正确")))
            document = self._build_workshop_translation_document(normalized_id, current_detail)
            if not document.segments:
                raise ValueError(str(tr("api.workshop.no_translatable_detail", "当前工坊项目没有可翻译的标题或说明")))
            language_code = normalize_language_code(target_language)
            if not language_code:
                raise ValueError(str(tr("api.translation.target_language_required", "目标语言不能为空")))
            source_hash = self.translation_mgr.build_source_hash(document)
            row = WorkshopOnlineCache.get_or_none(WorkshopOnlineCache.workshop_id == normalized_id)
            translations = dict((row.translations if row else {}) or {})
            existing = translations.get(language_code)
            if existing and isinstance(existing, dict) and not force:
                return ApiResponse.success({
                    "workshop_id": normalized_id,
                    "language": language_code,
                    "translation": existing,
                    "source_hash": source_hash,
                    "is_stale": existing.get("source_hash") != source_hash,
                    "translations": translations,
                })
            result = self.translation_mgr.translate_document(document, target_language, provider_id=provider)
            translated = result.segment_map()
            translation = {
                "title": str(translated.get("title") or "").strip(),
                "description": str(translated.get("description") or "").strip(),
                "source_hash": result.source_hash,
                "provider": result.provider,
                "updated_at": result.updated_at,
            }
            if not translation["title"] and not translation["description"]:
                raise ValueError(str(tr("api.translation.empty_result", "翻译器未返回有效译文")))
            translations = self._save_workshop_translation_result(normalized_id, result.target_language, translation)
            return ApiResponse.success({
                "workshop_id": normalized_id,
                "language": result.target_language,
                "translation": translation,
                "source_hash": result.source_hash,
                "is_stale": False,
                "translations": translations,
            })
        except ValueError as exc:
            return ApiResponse.warning("工坊详情翻译参数无效", code="WORKSHOP.TRANSLATION_INVALID", detail=exc, context={"workshop_id": workshop_id, "target_language": target_language, "provider": provider}, user_message=tr("api.workshop.translation_invalid", "工坊详情翻译参数无效。请确认当前项目有可翻译内容，并检查目标语言和翻译服务配置。"))
        except Exception as exc:
            logger.error("工坊详情翻译失败: %s", exc, exc_info=True)
            return ApiResponse.error("工坊详情翻译失败", code="WORKSHOP.TRANSLATION_FAILED", detail=exc, context={"workshop_id": workshop_id, "target_language": target_language, "provider": provider}, user_message=tr("api.workshop.translation_failed", "工坊详情翻译失败。请检查翻译服务配置、AI 配置或网络连接。"))

    @log_api_call
    def workshop_clear_detail_translation(self, workshop_id: str, target_language: str = ""):
        """清理当前工坊详情的翻译缓存；target_language 为空时清理全部译文。"""
        try:
            normalized_id = normalize_workshop_id(workshop_id, digits_only=True, min_length=6, max_length=20)
            if not normalized_id:
                raise ValueError(str(tr("api.workshop.invalid_id", "工坊 ID 不能为空或格式不正确")))
            language_code = normalize_language_code(target_language) if target_language else ""
            with ext_db.atomic():
                row = WorkshopOnlineCache.get_or_none(WorkshopOnlineCache.workshop_id == normalized_id)
                translations = dict((row.translations if row else {}) or {})
                if language_code:
                    translations.pop(language_code, None)
                else:
                    translations = {}
                if row:
                    row.translations = translations
                    row.save(only=[WorkshopOnlineCache.translations])
            return ApiResponse.success({
                "workshop_id": normalized_id,
                "language": language_code,
                "translations": translations,
            })
        except ValueError as exc:
            return ApiResponse.warning("清理工坊翻译缓存参数无效", code="WORKSHOP.TRANSLATION_CLEAR_INVALID", detail=exc, context={"workshop_id": workshop_id, "target_language": target_language}, user_message=tr("api.workshop.translation_clear_invalid", "清理工坊翻译缓存参数无效。请检查工坊 ID 和目标语言后重试。"))
        except Exception as exc:
            logger.error("清理工坊翻译缓存失败: %s", exc, exc_info=True)
            return ApiResponse.error("清理工坊翻译缓存失败", code="WORKSHOP.TRANSLATION_CLEAR_FAILED", detail=exc, context={"workshop_id": workshop_id, "target_language": target_language}, user_message=tr("api.workshop.translation_clear_failed", "清理工坊翻译缓存失败。请稍后重试。"))

    @log_api_call
    def workshop_get_dependencies_enhanced(self, workshop_id: str, current_detail: dict | None = None):
        """增强渠道：获取依赖项目或合集子项详情。"""
        try:
            data = SteamWebAPI.get_workshop_dependencies_enhanced(workshop_id, current_detail=current_detail)
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except ValueError as exc:
            return ApiResponse.warning("依赖项目请求无效", code="WORKSHOP.DEPENDENCIES_INVALID", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.dependencies_invalid", "依赖项目请求无效。请检查工坊 ID 或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取依赖项目失败", code="WORKSHOP.DEPENDENCIES_ENHANCED_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.dependencies_network_failed", "获取依赖项目失败。请检查网络连接、Steam 服务状态，或稍后重试。"))

    @log_api_call
    def workshop_search_dependents_enhanced(self, workshop_id: str, cursor: str = "*", page_size: int = 20, filters: dict | None = None):
        """增强渠道：搜索依赖当前工坊项的生态关联项。"""
        try:
            data = SteamWebAPI.search_workshop_dependents_enhanced(workshop_id, cursor=cursor, page_size=page_size, filters=filters)
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except ValueError as exc:
            return ApiResponse.warning("生态关联请求无效", code="WORKSHOP.DEPENDENTS_INVALID", detail=exc, context={"workshop_id": workshop_id, "cursor": cursor, "page_size": page_size}, user_message=tr("api.workshop.dependents_invalid", "生态关联请求无效。请检查工坊 ID、筛选条件或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取生态关联失败", code="WORKSHOP.DEPENDENTS_ENHANCED_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.dependents_network_failed", "获取生态关联失败。请检查网络连接、Steam 服务状态，或稍后重试。"))

    @log_api_call
    def workshop_get_same_author_enhanced(self, workshop_id: str, author_steam_id: str = "", page: int = 1, page_size: int = 20, filters: dict | None = None):
        """增强渠道：分页获取同作者作品。"""
        try:
            data = SteamWebAPI.get_workshop_same_author_enhanced(
                workshop_id,
                author_steam_id=author_steam_id,
                page=page,
                page_size=page_size,
                filters=filters,
            )
            self._attach_workshop_translation_meta_to_result(data)
            return ApiResponse.success(data)
        except ValueError as exc:
            return ApiResponse.warning("作者作品请求无效", code="WORKSHOP.SAME_AUTHOR_INVALID", detail=exc, context={"workshop_id": workshop_id, "author_steam_id": author_steam_id, "page": page, "page_size": page_size}, user_message=tr("api.workshop.same_author_invalid", "作者作品请求无效。请检查作者信息、筛选条件或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取作者作品失败", code="WORKSHOP.SAME_AUTHOR_ENHANCED_FAILED", detail=exc, context={"workshop_id": workshop_id, "author_steam_id": author_steam_id}, user_message=tr("api.workshop.same_author_network_failed", "获取作者作品失败。请检查网络连接、Steam 服务状态，或稍后重试。"))

    @log_api_call
    def workshop_get_author_profiles(self, steam_ids: list[str]):
        """增强渠道：批量获取作者资料。"""
        try:
            return ApiResponse.success(SteamWebAPI.fetch_player_summaries(steam_ids or []))
        except ValueError as exc:
            return ApiResponse.warning("作者信息请求无效", code="WORKSHOP.AUTHOR_PROFILE_INVALID", detail=exc, context={"steam_ids": steam_ids}, user_message=tr("api.workshop.author_profile_invalid", "作者信息请求无效。请检查 Steam 用户 ID 或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取作者信息失败", code="WORKSHOP.AUTHOR_PROFILE_FAILED", detail=exc, context={"steam_ids": steam_ids}, user_message=tr("api.workshop.author_profile_failed", "获取作者信息失败。请检查网络连接、Steam Web API Key 或稍后重试。"))

    @log_api_call
    def workshop_get_user_files(self, steamid: str, page: int = 1, page_size: int = 25, filters: dict | None = None):
        """获取作者发布的工坊文件。"""
        try:
            return ApiResponse.success(SteamWebAPI.get_user_files(steamid, page=page, page_size=page_size, filters=filters))
        except ValueError as exc:
            return ApiResponse.warning("作者作品请求无效", code="WORKSHOP.USER_FILES_INVALID", detail=exc, context={"steamid": steamid, "page": page, "page_size": page_size}, user_message=tr("api.workshop.user_files_invalid", "作者作品请求无效。请检查 Steam 用户 ID、筛选条件或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取作者作品失败", code="WORKSHOP.USER_FILES_FAILED", detail=exc, context={"steamid": steamid}, user_message=tr("api.workshop.user_files_failed", "获取作者作品失败。请检查网络连接、Steam Web API Key 或稍后重试。"))

    @log_api_call
    def workshop_get_user_file_count(self, steamid: str, filters: dict | None = None):
        """获取作者工坊文件数量。"""
        try:
            return ApiResponse.success(SteamWebAPI.get_user_file_count(steamid, filters=filters))
        except ValueError as exc:
            return ApiResponse.warning("作者作品数量请求无效", code="WORKSHOP.USER_FILE_COUNT_INVALID", detail=exc, context={"steamid": steamid}, user_message=tr("api.workshop.user_file_count_invalid", "作者作品数量请求无效。请检查 Steam 用户 ID、筛选条件或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取作者作品数量失败", code="WORKSHOP.USER_FILE_COUNT_FAILED", detail=exc, context={"steamid": steamid}, user_message=tr("api.workshop.user_file_count_failed", "获取作者作品数量失败。请检查网络连接、Steam Web API Key 或稍后重试。"))

    @log_api_call
    def workshop_get_user_vote_summary(self, workshop_ids: list):
        """获取当前账号对工坊项的投票摘要。"""
        try:
            return ApiResponse.success(SteamWebAPI.get_user_vote_summary(workshop_ids))
        except ValueError as exc:
            return ApiResponse.warning("投票摘要请求无效", code="WORKSHOP.VOTE_SUMMARY_INVALID", detail=exc, context={"workshop_ids": workshop_ids}, user_message=tr("api.workshop.vote_summary_invalid", "投票摘要请求无效。请检查工坊 ID 列表、Steam 登录状态或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("获取投票摘要失败", code="WORKSHOP.VOTE_SUMMARY_FAILED", detail=exc, context={"workshop_ids": workshop_ids}, user_message=tr("api.workshop.vote_summary_failed", "获取投票摘要失败。请检查网络连接、Steam 登录状态或稍后重试。"))

    @log_api_call
    def workshop_can_subscribe(self, workshop_id: str):
        """检查当前账号是否可通过 WebAPI 订阅。"""
        try:
            return ApiResponse.success(SteamWebAPI.can_subscribe(workshop_id))
        except ValueError as exc:
            return ApiResponse.warning("订阅权限检查请求无效", code="WORKSHOP.SUBSCRIBE_CHECK_INVALID", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.subscribe_check_invalid", "订阅权限检查请求无效。请检查工坊 ID、Steam 登录状态或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("检查订阅权限失败", code="WORKSHOP.SUBSCRIBE_CHECK_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.subscribe_check_failed", "检查订阅权限失败。请确认 Steam 已登录、网络可用，且工坊项目仍可访问。"))

    @log_api_call
    def workshop_webapi_subscribe(self, workshop_id: str, options: dict | None = None):
        """备用 WebAPI 订阅入口。"""
        try:
            return ApiResponse.success(SteamWebAPI.subscribe_published_file(workshop_id, options))
        except ValueError as exc:
            return ApiResponse.warning("WebAPI 订阅请求无效", code="WORKSHOP.WEBAPI_SUBSCRIBE_INVALID", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.webapi_subscribe_invalid", "WebAPI 订阅请求无效。请检查工坊 ID、Steam 登录状态或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("WebAPI 订阅失败", code="WORKSHOP.WEBAPI_SUBSCRIBE_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.webapi_subscribe_failed", "WebAPI 订阅失败。请确认 Steam 已登录、网络可用，且 API Key 有订阅权限。"))

    @log_api_call
    def workshop_webapi_unsubscribe(self, workshop_id: str, options: dict | None = None):
        """备用 WebAPI 取消订阅入口。"""
        try:
            return ApiResponse.success(SteamWebAPI.unsubscribe_published_file(workshop_id, options))
        except ValueError as exc:
            return ApiResponse.warning("WebAPI 取消订阅请求无效", code="WORKSHOP.WEBAPI_UNSUBSCRIBE_INVALID", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.webapi_unsubscribe_invalid", "WebAPI 取消订阅请求无效。请检查工坊 ID、Steam 登录状态或 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("WebAPI 取消订阅失败", code="WORKSHOP.WEBAPI_UNSUBSCRIBE_FAILED", detail=exc, context={"workshop_id": workshop_id}, user_message=tr("api.workshop.webapi_unsubscribe_failed", "WebAPI 取消订阅失败。请确认 Steam 已登录、网络可用，稍后重试。"))

    @log_api_call
    def workshop_publish_file(self, payload: dict):
        """创建 Steam 工坊文件。"""
        try:
            return ApiResponse.success(SteamWebAPI.publish_file(payload))
        except ValueError as exc:
            return ApiResponse.warning("发布工坊文件参数无效", code="WORKSHOP.PUBLISH_INVALID", detail=exc, user_message=tr("api.workshop.publish_invalid", "发布工坊文件参数无效。请检查工坊表单内容、文件路径和 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("发布工坊文件失败", code="WORKSHOP.PUBLISH_FAILED", detail=exc, user_message=tr("api.workshop.publish_failed", "发布工坊文件失败。请检查 Steam 登录状态、网络连接、文件权限和工坊表单内容。"))

    @log_api_call
    def workshop_update_file(self, payload: dict):
        """更新 Steam 工坊文件。"""
        try:
            return ApiResponse.success(SteamWebAPI.update_file(payload))
        except ValueError as exc:
            return ApiResponse.warning("更新工坊文件参数无效", code="WORKSHOP.UPDATE_FILE_INVALID", detail=exc, user_message=tr("api.workshop.update_file_invalid", "更新工坊文件参数无效。请检查工坊表单内容、文件路径和 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("更新工坊文件失败", code="WORKSHOP.UPDATE_FILE_FAILED", detail=exc, user_message=tr("api.workshop.update_file_failed", "更新工坊文件失败。请检查 Steam 登录状态、网络连接、文件权限和工坊表单内容。"))

    @log_api_call
    def workshop_delete_file(self, payload: dict):
        """删除 Steam 工坊文件。"""
        try:
            return ApiResponse.success(SteamWebAPI.delete_file(payload))
        except ValueError as exc:
            return ApiResponse.warning("删除工坊文件参数无效", code="WORKSHOP.DELETE_FILE_INVALID", detail=exc, user_message=tr("api.workshop.delete_file_invalid", "删除工坊文件参数无效。请检查工坊项目 ID、Steam 登录状态和 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("删除工坊文件失败", code="WORKSHOP.DELETE_FILE_FAILED", detail=exc, user_message=tr("api.workshop.delete_file_failed", "删除工坊文件失败。请确认当前账号有权限操作该项目，并检查网络连接。"))

    @log_api_call
    def workshop_update_tags(self, payload: dict):
        """更新 Steam 工坊普通标签。"""
        try:
            return ApiResponse.success(SteamWebAPI.update_tags(payload))
        except ValueError as exc:
            return ApiResponse.warning("更新工坊标签参数无效", code="WORKSHOP.UPDATE_TAGS_INVALID", detail=exc, user_message=tr("api.workshop.update_tags_invalid", "更新工坊标签参数无效。请检查标签内容、工坊项目 ID 和 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("更新工坊标签失败", code="WORKSHOP.UPDATE_TAGS_FAILED", detail=exc, user_message=tr("api.workshop.update_tags_failed", "更新工坊标签失败。请确认当前账号有权限操作该项目，并检查网络连接。"))

    @log_api_call
    def workshop_update_key_value_tags(self, payload: dict):
        """更新 Steam 工坊 Key/Value 标签。"""
        try:
            return ApiResponse.success(SteamWebAPI.update_key_value_tags(payload))
        except ValueError as exc:
            return ApiResponse.warning("更新工坊键值标签参数无效", code="WORKSHOP.UPDATE_KEY_VALUE_TAGS_INVALID", detail=exc, user_message=tr("api.workshop.update_key_value_tags_invalid", "更新工坊键值标签参数无效。请检查标签内容、工坊项目 ID 和 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("更新工坊键值标签失败", code="WORKSHOP.UPDATE_KEY_VALUE_TAGS_FAILED", detail=exc, user_message=tr("api.workshop.update_key_value_tags_failed", "更新工坊键值标签失败。请确认当前账号有权限操作该项目，并检查网络连接。"))

    @log_api_call
    def workshop_set_developer_metadata(self, payload: dict):
        """设置 Steam 工坊开发者元数据。"""
        try:
            return ApiResponse.success(SteamWebAPI.set_developer_metadata(payload))
        except ValueError as exc:
            return ApiResponse.warning("设置工坊开发者元数据参数无效", code="WORKSHOP.DEVELOPER_METADATA_INVALID", detail=exc, user_message=tr("api.workshop.developer_metadata_invalid", "设置工坊开发者元数据参数无效。请检查元数据内容、工坊项目 ID 和 Steam Web API Key 后重试。"))
        except Exception as exc:
            return ApiResponse.error("设置工坊开发者元数据失败", code="WORKSHOP.DEVELOPER_METADATA_FAILED", detail=exc, user_message=tr("api.workshop.developer_metadata_failed", "设置工坊开发者元数据失败。请确认当前账号有权限操作该项目，并检查网络连接。"))

    
    # ==========================================
    # 收藏合集相关接口
    # ==========================================
    @log_api_call
    def collection_get_all(self):
        """从数据库获取已保存的合集列表"""
        return ApiResponse.success(CollectionDAO.get_all())

    @log_api_call
    def collection_remove(self, collection_id: str):
        """从数据库移除合集"""
        CollectionDAO.delete(collection_id)
        return ApiResponse.success(message=tr("api.collection.removed", "合集已移出名录"))
    
    @log_api_call
    def collection_add(self, collection_id: str):
        """
        同步解析并接入新合集。
        阻塞请求直到爬取完成，确保前端能立即得到数据。
        """
        coll_id = str(collection_id)
        new_coll = self._fetch_and_store_collection(coll_id)
        if not new_coll: return ApiResponse.error(tr("api.collection.invalid_or_empty", "无效的合集、合集为空，或无法获取合集信息"))
        return ApiResponse.success(model_to_dict(new_coll))

    def _fetch_and_store_collection(self, coll_id: str):
        """精确获取合集并写入缓存；用于导入和搜索结果点击，避免两条链路重复实现。"""
        child_wids = SteamWebAPI.fetch_collection_children(coll_id)
        if not child_wids: return None

        all_ids = list(set([coll_id] + child_wids))
        online_results, _ = SteamWebAPI.fetch_item_details(all_ids, force_refresh=True)
        if coll_id not in online_results: return None
        main_info = online_results[coll_id]
        final_children = self._build_collection_children(child_wids, online_results)

        total = len(final_children)
        # 持久化
        CollectionDAO.upsert_collection(coll_id, main_info, final_children, total)
        # 重新取回完整结构返回给前端
        return CollectionDAO.get_collection_by_id(coll_id)

    @log_api_call
    def lifecycle_fetch_collection(self, collection_id: str):
        """
        合集加载引擎 (分步模式，24小时缓存)：
        1. 立即从数据库返回缓存数据 (包含上一次的子项快照)
        2. 启动后台线程，执行：网络解析 -> 状态对比 -> 存库 -> EventBus 通知刷新
        """
        coll_id = str(collection_id)
        cached_coll = CollectionDAO.get_collection_by_id(coll_id) # 获取缓存
        is_fresh = False
        initial_data = None
        if cached_coll:
            # 检查缓存是否在 24 小时内
            if current_ms() - cached_coll.last_sync_time < 24 * 3600 * 1000: is_fresh = True
            initial_data = {
                "collection": model_to_dict(cached_coll),
                "children": cached_coll.children or [],
                "total": cached_coll.total,
                "is_cache": True # 标记这是缓存
            }
        if not cached_coll:
            fetched_coll = self._fetch_and_store_collection(coll_id)
            if fetched_coll:
                initial_data = {
                    "collection": model_to_dict(fetched_coll),
                    "children": fetched_coll.children or [],
                    "total": fetched_coll.total,
                    "is_cache": True
                }
        # 如果已有缓存但过期，保留旧数据先展示，后台刷新。
        elif not is_fresh:
            self._start_tracked_main_db_task("collection-refresh", self._bg_refresh_collection, coll_id)

        return ApiResponse.success(initial_data)

    def _resolve_collection_package_map(self, child_wids: list[str]) -> dict[str, str]:
        normalized_wids: list[str] = []
        seen_wids: set[str] = set()
        for wid in child_wids:
            wid_str = str(wid or '').strip()
            if wid_str and wid_str not in seen_wids:
                seen_wids.add(wid_str)
                normalized_wids.append(wid_str)

        if not normalized_wids: return {}

        resolved_map: dict[str, str] = {}
        manifest_map = ExtDAO.get_manifests_by_workshop_ids(normalized_wids)
        for wid, manifest in manifest_map.items():
            pid = manifest.package_id
            if wid and pid:
                resolved_map[wid] = pid

        store_priority = {'workshop': 0, 'self': 1, 'local': 2}
        installed_candidates: dict[str, dict[str, dict[str, int]]] = {}
        asset_records = (
            ModAsset
            .select(
                ModAsset.workshop_id,
                ModAsset.package_id,
                ModAsset.store,
                ModAsset.disabled,
                ModAsset.path
            )
            .where(ModAsset.workshop_id.in_(normalized_wids)) # type: ignore
            .dicts()
        )
        for asset in asset_records:
            wid = str(asset.get('workshop_id') or '').strip()
            pid = asset.get('package_id')
            if not wid or not pid:
                continue

            candidates_by_pid = installed_candidates.setdefault(wid, {})
            candidate = candidates_by_pid.setdefault(pid, {
                'count': 0,
                'disabled_rank': 1,
                'store_rank': 99,
                'path_len': 10 ** 9,
            })
            candidate['count'] += 1
            candidate['disabled_rank'] = min(candidate['disabled_rank'], 1 if asset.get('disabled') else 0)
            candidate['store_rank'] = min(candidate['store_rank'], store_priority.get(asset.get('store'), 99))
            path_len = len(str(asset.get('path') or '').strip())
            if path_len > 0:
                candidate['path_len'] = min(candidate['path_len'], path_len)

        for wid, candidates in installed_candidates.items():
            best_pid = min(
                candidates.items(),
                key=lambda item: ( -item[1]['count'], item[1]['disabled_rank'], item[1]['store_rank'], item[1]['path_len'], item[0] )
            )[0]
            resolved_map[wid] = best_pid

        return resolved_map

    def _build_collection_children(self, child_wids: list[str], online_results: dict[str, dict]) -> list[dict]:
        pid_map = self._resolve_collection_package_map(child_wids)
        final_children: list[dict] = []
        seen_wids: set[str] = set()

        for raw_wid in child_wids:
            wid = str(raw_wid or '').strip()
            if not wid or wid in seen_wids:
                continue
            seen_wids.add(wid)

            info = online_results.get(wid, {})
            final_children.append({
                "workshop_id": wid,
                "package_id": pid_map.get(wid),
                "title": info.get("title", f"Mod {wid}"),
                "preview_url": info.get("preview_url", "")
            })

        return final_children

    def _bg_refresh_collection(self, coll_id: str):
        """后台刷新任务 (网络密集 + 数据库写入)"""
        try:
            logger.debug(f"开始后台刷新合集: {coll_id}")
            # 1. 抓取最新子项 ID 列表
            child_wids = SteamWebAPI.fetch_collection_children(coll_id)
            # 2. 抓取所有项（含合集本身）的最新详情，这里的 batch_ids 包含合集 ID 自己
            all_ids = list(set([coll_id] + child_wids))
            online_results, _ = SteamWebAPI.fetch_item_details(all_ids, force_refresh=True)
            
            if coll_id not in online_results: return
            main_info = online_results[coll_id]

            # 3. 组装并准备持久化
            final_children = self._build_collection_children(child_wids, online_results)
            total = len(final_children)
            # 6. 存入数据库
            CollectionDAO.upsert_collection(coll_id, main_info, final_children, total)

            # 7. 通过 EventBus 通知前端：数据已就绪，请刷新
            EventBus.emit('workspace-collection-updated', {
                "id": coll_id,
                "data": {
                    "collection": main_info,
                    "children": final_children,
                    "total": total,
                    "is_cache": False
                }
            })
            logger.debug(f"后台刷新合集完成: {coll_id}")

        except Exception as e:
            logger.error(f"后台刷新合集失败: {e}", exc_info=True)
    
    
    # ==========================================
    # Git 仓库相关接口
    # ==========================================
    @log_api_call
    def github_fetch_info(self, url: str, source_branch: str = "", force_refresh: bool = False, source_ref_type: str = "branch"):
        """解析并获取远程 Git 仓库信息"""
        res = self.github_mgr.fetch_repo_info(url, source_branch=source_branch, force_refresh=force_refresh, source_ref_type=source_ref_type)
        if "error" in res:
            return ApiResponse.error(
                "获取 Git 仓库信息失败",
                code="GITHUB.INFO_FETCH_FAILED",
                data=res,
                user_message=_default_user_error_message(res["error"]),
            )
        return ApiResponse.success(res)

    @log_api_call
    def github_fetch_browser_info(self, url: str, source_branch: str = "", source_ref_type: str = "branch") -> dict[str, Any]:
        """统一读取 Git 浏览页所需的仓库信息和 README。"""
        try:
            result = self.github_mgr.fetch_repo_browser_info(url, source_branch=source_branch, source_ref_type=source_ref_type)
            if "error" in result:
                return ApiResponse.error("获取 Git 仓库信息失败", code="GITHUB.INFO_FETCH_FAILED", data=result, user_message=_default_user_error_message(result["error"]))
            return ApiResponse.success(result)
        except Exception as e:
            logger.error("获取 Git 仓库浏览信息失败: url=%s error=%s", url, e, exc_info=True)
            return ApiResponse.error("获取 Git 仓库浏览信息失败", code="GITHUB.BROWSER_FETCH_FAILED", detail=e, context={"url": url}, user_message=_default_user_error_message(str(e)))

    @log_api_call
    def github_fetch_branches(self, url: str, ref_type: str = "branch") -> dict[str, Any]:
        """按用户操作探测分支，不在普通订阅刷新中扫描全部分支。"""
        identity = self.github_mgr.parse_git_repo_url(url)
        if not identity:
            return ApiResponse.error(tr("api.github.invalid_url", "无效的 Git 仓库链接"))
        return ApiResponse.success({"repo_url": identity.url, "branches": self.github_mgr.fetch_repo_branches(identity.url, ref_type=ref_type)})

    @log_api_call
    def github_get_provider_catalog(self, url: str = "", force_refresh: bool = False):
        """获取 Git 推荐列表"""
        try:
            return ApiResponse.success(self.github_mgr.fetch_provider_catalog(url, force_refresh=bool(force_refresh)))
        except Exception as e:
            logger.error("获取 Git 推荐列表失败: %s", e, exc_info=True)
            return ApiResponse.error("获取 Git 推荐列表失败", code="GITHUB.PROVIDER_CATALOG_FAILED", detail=e, context={"url": url}, user_message=tr("api.github.provider_catalog_failed", "获取 Git 推荐列表失败。请检查网络连接、代理设置和推荐源地址，稍后重试。"))

    @log_api_call
    def github_fetch_readme(self, url: str, source_branch: str = ""):
        """获取公开 Git 仓库 README，用于在线推荐详情展示"""
        try:
            return ApiResponse.success(self.github_mgr.fetch_repo_readme(url, ref=source_branch))
        except Exception as e:
            logger.error("获取 Git 仓库 README 失败: %s", e, exc_info=True)
            return ApiResponse.error("获取 Git 仓库 README 失败", code="GITHUB.README_FETCH_FAILED", detail=e, context={"url": url, "source_branch": source_branch}, user_message=tr("api.github.readme_fetch_failed", "获取 Git 仓库 README 失败。请检查网络连接、仓库地址和分支名称后重试。"))

    @log_api_call
    def github_probe_mirror(self, mirror: dict[str, Any]):
        """在新增或编辑镜像时独立探测其支持的 GitHub 能力。"""
        try:
            result = self.github_mgr.probe_github_mirror(mirror)
            return ApiResponse.success(result)
        except Exception as exc:
            logger.warning("GitHub 镜像能力探测失败: %s", exc)
            return ApiResponse.error(
                "GitHub 镜像能力探测失败",
                code="GITHUB.MIRROR_PROBE_FAILED",
                detail=exc,
                user_message="镜像探测未完成，请检查地址和网络连接后重试。",
            )

    @log_api_call
    def github_mirror_catalog(self):
        """读取动态 GitHub 镜像节点目录缓存，不发起网络请求。"""
        return ApiResponse.success(self.github_mgr.get_github_mirror_catalog())

    @log_api_call
    def github_refresh_mirror_catalog(self, payload: Any = None):
        """刷新动态镜像节点目录：先按远端状态筛选，再本地探测候选能力。"""
        try:
            probe_limit = 24
            if isinstance(payload, dict):
                try:
                    probe_limit = max(1, min(48, int(payload.get("probe_limit", 24))))
                except (TypeError, ValueError):
                    probe_limit = 24
            return ApiResponse.success(self.github_mgr.start_mirror_catalog_refresh(force=True, probe_limit=probe_limit))
        except Exception as exc:
            logger.warning("GitHub 动态镜像目录刷新失败: %s", exc)
            return ApiResponse.error(
                "GitHub 动态镜像目录刷新失败",
                code="GITHUB.MIRROR_CATALOG_FAILED",
                detail=exc,
                user_message="动态镜像节点目录刷新失败，将继续使用已有缓存和直连。",
            )

    @staticmethod
    def _normalize_github_install_options(value: Any, default_ref_type: str = "branch") -> dict[str, str]:
        raw = value if isinstance(value, dict) else {}
        options = {key: str(raw.get(key) or "").strip() for key in ("ref_type", "asset_name", "source_subpath")}
        options["ref_type"] = options["ref_type"] or str(default_ref_type or "branch").strip() or "branch"
        return options

    @log_api_call
    def github_subscribe(self, payload: dict[str, Any]) -> dict[str, Any]:
        """添加订阅到数据库"""
        url = payload.get("url")
        if not url: return ApiResponse.error(tr("api.github.url_required", "URL 不能为空"))
        installed_version = str(payload.get("installed_version") or "").strip()
        info = payload.get("info") or {}
        provider, host = self.github_mgr.detect_repo_provider(url)
        install_type = str(payload.get("install_type") or "source").strip() or "source"
        target_branch = str(payload.get("default_branch") or info.get("latest_source_branch") or info.get("default_branch") or "").strip()
        options = self._normalize_github_install_options(payload.get("install_options"), info.get("source_ref_type") or "branch")
        options["source_subpath"] = options["source_subpath"] or str(info.get("source_subpath") or "")
        if install_type != "zip":
            identity, target_branch, options["ref_type"], link_subpath = self.github_mgr.resolve_repo_location(url, target_branch, options["ref_type"])
            options["source_subpath"] = options["source_subpath"] or link_subpath
            url = identity.url
            provider, host = identity.provider, identity.host
            info_url = str(info.get("repo_url") or "").strip().rstrip("/").lower()
            info_ref = str(info.get("latest_source_branch") or "").strip()
            info_matches = info_url == url.lower() and (
                install_type != "source" or (
                    info.get("source_status") == "available"
                    and info_ref == target_branch
                )
            )
            if not info_matches:
                info = self.github_mgr.fetch_repo_info(url, source_branch=target_branch, source_ref_type=options["ref_type"], force_refresh=True)
                if "error" in info:
                    return ApiResponse.error(str(info["error"]))
            target_branch = target_branch or str(info.get("latest_source_branch") or "")
            if install_type == "source" and (not target_branch or info.get("source_status") != "available"):
                return ApiResponse.error(tr("api.github.branch_required", "未找到目标分支，请探测并选择有效分支后重试。"))

        with db.atomic():
            record, created = GithubModRecord.get_or_create(
                repo_url=url,
                defaults={
                    "provider": str(payload.get("provider") or info.get("provider") or provider),
                    "host": str(payload.get("host") or info.get("host") or host),
                    "owner": info.get("owner") or payload.get("owner") or "",
                    "repo_name": info.get("repo") or payload.get("repo") or "",
                    "target_branch": target_branch,
                    "install_type": install_type,
                    "install_options": options,
                    "online_info_cache": info,
                    "last_sync_time": current_ms(),
                }
            )
            if created:
                self.github_mgr.record_timeline(url, "subscribe", "已添加 Git 仓库监听记录")
            else:
                # 再次订阅同一仓库时，更新监听策略和最新在线缓存，但不擅自覆盖已部署版本。
                record.provider = str(payload.get("provider") or info.get("provider") or provider)
                record.host = str(payload.get("host") or info.get("host") or host)
                record.owner = info.get("owner") or record.owner
                record.repo_name = info.get("repo") or record.repo_name
                record.target_branch = target_branch
                record.install_type = install_type
                record.online_info_cache = info
                record.last_sync_time = current_ms()
                record.install_options = options
                record.save()
        download_version = installed_version
        if install_type == "source":
            download_version = target_branch
        elif install_type == "zip":
            download_version = str(info.get("catalog_signature") or "").strip()
        elif install_type == "release":
            download_version = installed_version or str(info.get("latest_release_tag") or "").strip()
        download_result = self.github_trigger_download(url, install_type, download_version, options)
        if download_result.get("status") != "success":
            return download_result
        return download_result

    @log_api_call
    def github_get_subscribed(self):
        """获取所有已订阅的 Git 仓库"""
        records = list(GithubModRecord.select().dicts())
        for r in records:
            provider, host = self.github_mgr.detect_repo_provider(r.get("repo_url"))
            r["provider"] = r.get("provider") or provider
            r["host"] = r.get("host") or host
            # 将缓存的字典暴露给前端的 online_info 字段
            r["online_info"] = r.get("online_info_cache", {})
            local_folder = str(r.get("local_folder") or "").strip()
            if local_folder:
                local_path = _resolve_github_local_path(local_folder)
                local_exists = bool(local_path and os.path.exists(local_path))
                r["local_path"] = local_path
                r["local_exists"] = local_exists
            else:
                r["local_exists"] = False
            r["backend_status"] = self.github_mgr.subscription_status(r)

        return ApiResponse.success(records)

    def _schedule_github_subs_refresh(self, records: list) -> bool:
        """给 Git 仓库订阅刷新加最短触发间隔，避免页面频繁打开时重复打满 API。"""
        if not records: return False

        now = current_ms()
        with self._github_subs_refresh_lock:
            if self._github_subs_refresh_running:
                logger.debug("Git 仓库订阅后台刷新已在执行，跳过重复触发")
                return False
            if now - self._github_subs_refresh_started_at < GITHUB_SUBS_REFRESH_MIN_INTERVAL_MS:
                logger.debug("Git 仓库订阅后台刷新距离上次启动过近，跳过本轮触发")
                return False
            self._github_subs_refresh_running = True
            self._github_subs_refresh_started_at = now

        started = self._start_tracked_main_db_task("github-subs-refresh", self._bg_refresh_github_subs, records)
        if started: return True

        with self._github_subs_refresh_lock:
            self._github_subs_refresh_running = False
        return False

    def _bg_refresh_github_subs(self, records: list):
        """
        后台多线程并发刷新 Git 仓库数据
        """
        try:
            if not records: return
            
            updated_records = {}
            records_by_url = {record["repo_url"]: record for record in records}
            failures: list[dict[str, Any]] = []
            failure_codes: dict[str, int] = {}
            def record_failure(repo_url: str, error_code: str, diagnostic: Any):
                cached = dict(records_by_url[repo_url].get("online_info_cache") or {})
                cached.update(source_status="error", release_status="error", info_source="record_cache", fetch_warning=str(diagnostic or ""))
                updated_records[repo_url] = cached
                resolved_code = str(error_code or "GIT.REQUEST_FAILED").strip() or "GIT.REQUEST_FAILED"
                failure_codes[resolved_code] = failure_codes.get(resolved_code, 0) + 1
                if len(failures) < 8:
                    failures.append({
                        "repo_url": str(repo_url or ""),
                        "error_code": resolved_code,
                        "diagnostic": str(redact_sensitive_data(str(diagnostic or "")))[:300],
                    })

            # 使用线程池并发请求远端 API，避免串行卡顿
            # 假设有 5 个订阅，5 个线程同时发请求，耗时取决于最慢的一个 (通常 < 500ms)
            def fetch_single(record):
                repo_url = record["repo_url"]
                if str(record.get("install_type") or "").strip() == "zip":
                    info = self.github_mgr.resolve_catalog_subscription_info(record)
                    return repo_url, info or {}
                source_branch = ""
                if str(record.get("install_type") or "").strip() == "source":
                    source_branch = str(record.get("target_branch") or "").strip()
                info = self.github_mgr.fetch_repo_info(repo_url, source_branch=source_branch, source_ref_type=(record.get("install_options") or {}).get("ref_type") or "branch")
                return repo_url, info
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=5) as executor:
                # 提交所有任务，并保留 record 映射，失败汇总时能准确指出哪个仓库出问题。
                future_to_record = {executor.submit(fetch_single, r): r for r in records}
                for future, record in future_to_record.items():
                    try:
                        repo_url, info = future.result()
                        if info and "error" not in info:
                            updated_records[repo_url] = info
                        elif isinstance(info, dict) and info.get("error"):
                            record_failure(
                                repo_url,
                                info.get("error_code") or info.get("code") or "GIT.REQUEST_FAILED",
                                info.get("error"),
                            )
                    except Exception as e:
                        repo_url = str(record.get("repo_url") or "")
                        classified = classify_exception(e, module="git", action="refresh_subscriptions", context={"repo_url": repo_url})
                        record_failure(repo_url, classified.error_code or "GIT.REQUEST_FAILED", e)

            if failures:
                primary_error_code = max(failure_codes.items(), key=lambda item: item[1])[0]
                logger.warning(
                    "后台订阅远端信息刷新%s: failed=%s total=%s primary_error=%s",
                    "失败" if not updated_records else "部分失败",
                    sum(failure_codes.values()),
                    len(records),
                    primary_error_code,
                    extra={
                        "error_type": primary_error_code.split(".", 1)[0],
                        "error_code": primary_error_code,
                        "extra_context": {
                            "failure_codes": failure_codes,
                            "samples": failures,
                        },
                    },
                )

            # 如果没有成功获取到任何数据，直接结束
            if not updated_records: return
            # 批量更新数据库的缓存
            from backend.database.models import db, GithubModRecord
            import time
            current_time = int(time.time() * 1000)
            with db.atomic():
                for repo_url, info in updated_records.items():
                    old = records_by_url[repo_url]
                    updated = GithubModRecord.update(
                        online_info_cache=info,
                        last_sync_time=current_time
                    ).where((GithubModRecord.repo_url == repo_url) & (GithubModRecord.target_branch == old.get("target_branch", "")) &
                            (GithubModRecord.install_type == old.get("install_type", "source")) & (GithubModRecord.install_options == (old.get("install_options") or {}))).execute()
                    if updated:
                        current = GithubModRecord.get_by_id(repo_url).__data__
                        info["subscription_status"] = self.github_mgr.subscription_status(current)
                        info["tracking_ref"] = current["target_branch"]
                        info["tracking_ref_type"] = (current.get("install_options") or {}).get("ref_type") or "branch"
                    else:
                        info["discarded"] = True
            updated_records = {url: info for url, info in updated_records.items() if not info.get("discarded")}
            # 【核心】通过 EventBus 将最新数据推给前端 Vue
            EventBus.emit('github-online-update', updated_records)
            logger.info(f"后台 Git 仓库数据刷新完成，已推送 {len(updated_records)} 条更新")
        finally:
            with self._github_subs_refresh_lock:
                self._github_subs_refresh_running = False

    @log_api_call
    def github_trigger_download(self, url: str, install_type: str, version: str, install_options: dict[str, Any]):
        """触发下载与安装流程"""
        options = self._normalize_github_install_options(install_options)
        GithubModRecord.update(install_options=options).where(GithubModRecord.repo_url == url).execute()
        if str(install_type or "").strip() == "zip":
            task_id = self.github_mgr.install_catalog_zip_mod(self.download_mgr, url)
        else:
            try:
                task_id = self.github_mgr.install_repo_mod(self.download_mgr, url, install_type, version, install_options=options)
            except GitSelectionRequired as exc:
                return ApiResponse.error(str(exc), data={"selection": {"repo_url": url, "kind": exc.kind, "candidates": exc.candidates}})
        return ApiResponse.success({"task_id": task_id}, message=tr("api.github.deploy_started", "Git 订阅部署任务已启动"))

    @log_api_call
    def github_get_timeline(self, url: str):
        """获取某仓库的本地操作时间线"""
        logs = list(GithubTimeline.select().where(GithubTimeline.repo_url == url).order_by(GithubTimeline.time.desc()).dicts())
        result=[]
        title_map = {
            "subscribe": tr("ui.workspace.github.timeline.title.subscribe", "订阅"),
            "download": tr("ui.workspace.github.timeline.title.download", "下载"),
            "update": tr("ui.workspace.github.timeline.title.update", "更新"),
            "extract": tr("ui.workspace.github.timeline.title.extract", "解压"),
            "success": tr("ui.workspace.github.timeline.title.success", "部署成功"),
            "error": tr("ui.workspace.github.timeline.title.error", "错误"),
            "remove": tr("ui.workspace.github.timeline.title.remove", "移除"),
            "missing": tr("ui.workspace.github.timeline.title.missing", "本地缺失"),
        }
        color_map = {"subscribe": "primary", "download": "info", "update": "tip", "extract": "info", "success": "success", "error": "danger", "remove": "danger", "missing": "danger"}
        def timeline_desc_payload(action: str, message: str) -> dict[str, Any]:
            text = str(message or "")
            if action == "subscribe" and text == "已添加 Git 仓库监听记录":
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.subscribe", "已添加 Git 仓库监听记录"))
            if action == "missing" and text == "扫描时发现本地目录已不存在":
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.missing", "扫描时发现本地目录已不存在"))
            if action == "remove" and text == "已移除 Git 仓库订阅记录":
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.remove", "已移除 Git 仓库订阅记录"))
            if text.startswith("开始获取压缩包: "):
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.download_archive", "开始获取压缩包: {filename}", {"filename": text.removeprefix("开始获取压缩包: ")}))
            if text.startswith("开始获取清单压缩包: "):
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.download_catalog", "开始获取清单压缩包: {filename}", {"filename": text.removeprefix("开始获取清单压缩包: ")}))
            if text.startswith("部署成功！已安装版本: "):
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.deploy_success", "部署成功！已安装版本: {version}", {"version": text.removeprefix("部署成功！已安装版本: ")}))
            if text.startswith("部署失败: "):
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.deploy_failed", "部署失败: {reason}", {"reason": text.removeprefix("部署失败: ")}))
            if text.startswith("下载失败: "):
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.download_failed", "下载失败: {reason}", {"reason": text.removeprefix("下载失败: ")}))
            if action == "extract" and text == "压缩包获取成功，正在执行安装计划...":
                return _localized_message_payload(tr("ui.workspace.github.timeline.desc.extract", "压缩包获取成功，正在执行安装计划..."))
            return {"message": text}
        for log in logs:
            title = title_map.get(log["action"], log["action"])
            title_payload = _localized_message_payload(title)
            desc_payload = timeline_desc_payload(log["action"], log["message"])
            result.append({
                "time": log["time"],
                "type": log["action"],
                "desc": desc_payload["message"],
                "desc_key": desc_payload.get("message_key", ""),
                "desc_params": desc_payload.get("message_params", {}),
                "title": title_payload["message"],
                "title_key": title_payload.get("message_key", ""),
                "title_params": title_payload.get("message_params", {}),
                "color": color_map.get(log["action"], "info"),
            })
        return ApiResponse.success(result)
        
    @log_api_call
    def github_remove_subscription(self, url: str):
        """移除订阅，可选连带删除文件(前端应另行调用删除文件API)"""
        self.github_mgr.record_timeline(url, "remove", "已移除 Git 仓库订阅记录")
        GithubModRecord.delete().where(GithubModRecord.repo_url == url).execute()
        return ApiResponse.success(message=tr("api.github.subscription_removed", "已移除订阅记录"))
    
    
    # =========================================================================
    #  15 贴图优化管理
    # =========================================================================
    
    @log_api_call
    def texture_get_env_status(self, options: dict|None = None):
        """获取贴图优化工具状态"""
        try:
            status = self.texture_mgr.get_backend_status(options)
            return ApiResponse.success(status)
        except Exception as e:
            return ApiResponse.error(
                "读取贴图工具状态失败",
                code="TEXTURE.STATUS_FAILED",
                detail=e,
                user_message=tr("errors.texture.status_failed", "读取贴图工具状态失败。请检查工具路径和运行环境。"),
            )

    @log_api_call
    def texture_prepare_download(self, options: dict|None = None):
        """触发自动下载 todds"""
        try:
            res = self.texture_mgr.prepare_tool_download(self.download_mgr, options)
            if res.get("already_ready"):
                return ApiResponse.success(res, message=tr("api.texture.tool_ready", "工具已经就绪"))
            return ApiResponse.success(res, message=tr("api.texture.tool_download_started", "已启动工具下载任务"))
        except Exception as e:
            return ApiResponse.error(
                "启动贴图工具下载失败",
                code="TEXTURE.TOOL_DOWNLOAD_FAILED",
                detail=e,
                user_message=tr("errors.texture.tool_download_failed", "启动贴图工具下载失败。请检查网络连接、代理设置和工具目录写入权限。"),
            )

    @log_api_call
    def texture_analyze_mods(self, package_ids: List[str], options: dict|None = None):
        """
        开始分析选中模组的贴图（多线程异步预热）
        """
        request_options = dict(options or {})
        target_scope = str(request_options.get("target_scope") or "active").strip().lower()
        single_mod_target = request_options.get("single_mod_target")
        direct_targets = [single_mod_target] if isinstance(single_mod_target, dict) else None
        if not direct_targets and not package_ids and target_scope != "all":
            return ApiResponse.error(tr("errors.texture.no_analysis_targets", "未指定要分析的模组"))
        targets = direct_targets or self.texture_mgr.resolve_targets(package_ids, target_scope, self.active_context)
        if not targets:
            return ApiResponse.error(tr("errors.texture.no_valid_mod_paths", "未能找到指定模组的有效物理路径"))

        try:
            res = self.texture_mgr.start_analysis_task(targets, request_options)
            return ApiResponse.success(res, message=tr("api.texture.analysis_started", "贴图分析任务已在后台启动"))
        except Exception as e:
            logger.error("贴图分析启动失败", exc_info=True)
            return ApiResponse.error(
                "启动贴图分析失败",
                code="TEXTURE.ANALYSIS_START_FAILED",
                detail=e,
                user_message=tr("errors.texture.analysis_start_failed", "启动贴图分析失败。请检查所选模组路径、工具状态和文件权限。"),
            )

    @log_api_call
    def texture_start_task(self, package_ids: List[str], action: str = "optimize", options: dict|None = None):
        """
        开始贴图优化或清理已生成 DDS
        :param action: "optimize" / "clean_generated"
        """
        request_options = dict(options or {})
        target_scope = str(request_options.get("target_scope") or "active").strip().lower()
        single_mod_target = request_options.get("single_mod_target")
        direct_targets = [single_mod_target] if isinstance(single_mod_target, dict) else None
        residue_clean_only = action == "clean_generated" and bool(request_options.get("clean_uninstalled_residue_only"))
        clean_output_format = "dds"
        clean_without_source = False
        if action == "clean_generated":
            clean_output_format = str(request_options.get("clean_output_format") or "").strip().lower()
            if clean_output_format not in {"dds", "zstd"}:
                clean_output_format = "dds"
            request_options["clean_output_format"] = clean_output_format
            clean_without_source = bool(request_options.get("clean_without_source"))
        targets = (
            direct_targets or self.texture_mgr.resolve_clean_targets(
                package_ids,
                target_scope,
                residue_only=residue_clean_only,
                include_zstd=clean_output_format == "zstd",
                active_context=self.active_context,
            )
            if action == "clean_generated"
            else (direct_targets or self.texture_mgr.resolve_targets(package_ids, target_scope, self.active_context))
        )
        if not targets:
            residue_label = "ZSTD" if clean_output_format == "zstd" else "DDS"
            message = (
                tr("errors.texture.no_residue_targets", "未找到包含 {format} 的卸载残留模组目录", {"format": residue_label})
                if residue_clean_only
                else tr("errors.texture.no_valid_mod_paths", "未能找到指定模组的有效物理路径")
            )
            return ApiResponse.error(message)

        try:
            res = self.texture_mgr.start_task(targets, action=action, options=request_options)
            clean_output_label = "ZSTD" if clean_output_format == "zstd" else "DDS"
            if clean_without_source:
                message = tr("api.texture.task_queued.delete_orphan", "删除无源 {format}任务已加入队列", {"format": clean_output_label})
            elif residue_clean_only:
                message = tr("api.texture.task_queued.clean_residue", "清理卸载残留 {format}任务已加入队列", {"format": clean_output_label})
            elif action == "clean_generated":
                message = tr("api.texture.task_queued.clean_generated", "清理已生成 {format}任务已加入队列", {"format": clean_output_label})
            else:
                message = tr("api.texture.task_queued.optimize", "贴图优化任务已加入队列")
            return ApiResponse.success(res, message=message)
        except Exception as e:
            logger.error("贴图优化任务启动失败", exc_info=True)
            return ApiResponse.error(
                "启动贴图任务失败",
                code="TEXTURE.TASK_START_FAILED",
                detail=e,
                context={"action": action},
                user_message=tr("errors.texture.task_start_failed", "启动贴图任务失败。请检查所选模组路径、工具状态、磁盘空间和文件权限。"),
            )

    @log_api_call
    def texture_get_result_history(self, limit: int = 3):
        try:
            return ApiResponse.success(self.texture_mgr.list_result_history(limit))
        except Exception as e:
            return ApiResponse.error("读取贴图任务历史失败", code="TEXTURE.HISTORY_LOAD_FAILED", detail=e, user_message=tr("errors.texture.history_load_failed", "读取贴图任务历史失败。请稍后重试。"))

    @log_api_call
    def texture_get_exclusions(self):
        try:
            return ApiResponse.success(self.texture_mgr.get_exclusions())
        except Exception as e:
            return ApiResponse.error("读取贴图排除规则失败", code="TEXTURE.EXCLUSIONS_LOAD_FAILED", detail=e, user_message=tr("errors.texture.exclusions_load_failed", "读取贴图排除规则失败。请检查配置文件是否可访问。"))

    @log_api_call
    def texture_toggle_mod_exclusion(self, package_id: str, exclude: bool):
        try:
            return ApiResponse.success(self.texture_mgr.set_mod_exclusion(package_id, exclude))
        except Exception as e:
            return ApiResponse.error("保存模组贴图排除规则失败", code="TEXTURE.MOD_EXCLUSION_SAVE_FAILED", detail=e, context={"package_id": package_id}, user_message=tr("errors.texture.mod_exclusion_save_failed", "保存模组贴图排除规则失败。请检查配置文件权限。"))

    @log_api_call
    def texture_toggle_file_exclusion(self, mod_path: str, rel_path: str, exclude: bool):
        try:
            return ApiResponse.success(self.texture_mgr.set_file_exclusion(mod_path, rel_path, exclude))
        except Exception as e:
            return ApiResponse.error("保存文件贴图排除规则失败", code="TEXTURE.FILE_EXCLUSION_SAVE_FAILED", detail=e, context={"mod_path": mod_path, "rel_path": rel_path}, user_message=tr("errors.texture.file_exclusion_save_failed", "保存文件贴图排除规则失败。请检查配置文件权限。"))


    # =========================================================================
    #  16 文件搜索工具管理
    # =========================================================================

    @log_api_call
    def ripgrep_prepare_download(self, force: bool = False):
        """触发自动下载 ripgrep。"""
        try:
            from backend.text_search.tooling import prepare_ripgrep_download

            res = prepare_ripgrep_download(self.download_mgr, getattr(settings.config, "ripgrep_path", ""), force=bool(force))
            if res.get("already_ready"):
                return ApiResponse.success(res, message=tr("api.file_search.tool_ready", "工具已经就绪"))
            return ApiResponse.success(res, message=tr("api.file_search.ripgrep_download_started", "已启动 ripgrep 下载任务"))
        except Exception as e:
            return ApiResponse.error("启动 ripgrep 下载失败", code="FILE_SEARCH.RIPGREP_DOWNLOAD_FAILED", detail=e, user_message=tr("api.file_search.ripgrep_download_failed", "启动文件搜索工具下载失败。请检查网络连接、代理设置和工具目录写入权限。"))
    
    @log_api_call
    def search_files_start(self, payload: dict):
        if not self.file_search_mgr:
            return ApiResponse.error(tr("api.file_search.manager_not_initialized", "文件搜索管理器未初始化"))
        try:
            task_id = self.file_search_mgr.start_search(payload)
            return ApiResponse.success({"task_id": task_id}, message=tr("api.file_search.search_started", "搜索任务已启动"))
        except Exception as e:
            logger.error(f"启动文件搜索失败: {e}", exc_info=True)
            return ApiResponse.error("启动文件搜索失败", code="FILE_SEARCH.START_FAILED", detail=e, user_message=tr("api.file_search.start_failed", "启动文件搜索失败。请检查搜索路径、ripgrep 工具状态和文件访问权限。"))

    # =========================================================================
    #  17 模组汉化体检（Localization Audit）
    # =========================================================================

    @staticmethod
    def _localization_public_result(result: dict[str, Any]) -> dict[str, Any]:
        """移除仅后端使用的内部字段，避免把磁盘路径等细节带到前端。"""
        items: list[dict[str, Any]] = []
        for item in result.get("items") or []:
            cleaned = {key: value for key, value in item.items() if key not in {"_disabled", "path"}}
            cleaned["queryable"] = item["category"] == CATEGORY_MISSING_ZH and is_queryable_name(item["name"])
            items.append(cleaned)
        return {**result, "items": items}

    def _localization_cache_key(self, item):
        return (getattr(self.active_context, "profile_id", ""), self.active_context.game_config_path,
                item["package_id"], item["name"], item["workshop_id"])

    @staticmethod
    def _localization_valid_ids(ids):
        return isinstance(ids, list) and all(isinstance(pid, str) and pid.strip() for pid in ids)

    def _localization_build_audit(self, options: dict | None = None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """只读体检：复用当前环境的模组扫描结果、语言包归属与规则解析。"""
        if not self.active_context or not self.active_context.is_healthy:
            return None, ApiResponse.error(tr("api.localization.context_unhealthy", "当前环境未就绪，无法执行汉化体检"))
        opts = AuditOptions.from_dict(options)
        context = self.active_context
        active_load = self.load_order_mgr.read_active_mods() if self.load_order_mgr else {}
        if (not isinstance(active_load, dict) or active_load.get("errors") or not active_load.get("modify_time")
                or not self._localization_valid_ids(active_load.get("active_mods"))):
            return None, ApiResponse.error(tr("errors.load_order.parse_failed", "排序文件解析失败，请检查文件格式是否正确。"))
        active_ids = active_load["active_mods"]
        _, tokens = self._canonicalize_load_order_ids(active_ids)
        context_mods = list(_build_mod_map_for_load_order_tokens(ModDAO.get_profile_mods(context), tokens).values())
        disabled_mods = ModDAO.get_profile_disabled_mods(context)
        _attach_language_pack_type_flags(context_mods)
        _attach_language_pack_type_flags(disabled_mods)
        rule_mgr = self.sorter.rule_mgr if (self.sorter and self.sorter.rule_mgr) else None
        _attach_effective_rules_to_mod_instances(context_mods, rule_mgr)
        language_pack_owner_map = resolve_language_pack_ownership_for_mods(
            context_mods,
            user_mod_rules=(rule_mgr.user_mod_rules if rule_mgr else {}),
        )
        _attach_language_pack_ownership_to_mod_instances(context_mods, language_pack_owner_map)
        result = audit_mods(
            context_mods,
            active_ids=active_ids,
            game_version=str(getattr(self.active_context, "game_version", "") or ""),
            options=opts,
            disabled_mods=disabled_mods,
        )
        if self.active_context is not context:
            return None, ApiResponse.error(tr("api.localization.context_unhealthy", "当前环境未就绪，无法执行汉化体检"))
        # 复用本会话已查询到的工坊候选，导出报告时无需再次联网。
        cache = getattr(self, "_localization_candidate_cache", None)
        if isinstance(cache, dict) and cache:
            installed = {item["workshop_id"] for item in result["items"] if item["workshop_id"]}
            changed = False
            for item in result["items"]:
                cached = cache.get(self._localization_cache_key(item))
                if cached and item["active"] and item["category"] == CATEGORY_MISSING_ZH and not item["disabled"]:
                    item["candidates"] = [dict(candidate) for candidate in cached if candidate["workshop_id"] not in installed]
                    changed = True
            if changed:
                result["summary"] = build_summary(result["items"])
        return result, None

    @log_api_call
    def localization_audit(self, options: dict | None = None):
        """对当前环境执行模组汉化体检，返回统计与逐模组结果。"""
        try:
            result, error = self._localization_build_audit(options)
            if error:
                return error
            return ApiResponse.success(self._localization_public_result(result))
        except Exception as e:
            return ApiResponse.error(
                "汉化体检失败",
                code="LOCALIZATION.AUDIT_FAILED",
                detail=e,
                user_message=tr("api.localization.audit_failed", "汉化体检失败。请确认当前环境已正确扫描模组后重试。"),
            )

    def localization_cancel_query(self, request_id: str):
        current = getattr(self, "_localization_query", None)
        if current and current[0] == request_id:
            current[1].set()
        return ApiResponse.success({})

    @log_api_call
    def localization_query_candidates(self, package_ids: list[str] | None = None, options: dict | None = None, request_id: str = ""):
        """为缺失汉化的生效模组查询工坊候选汉化包。"""
        if package_ids is not None and not self._localization_valid_ids(package_ids):
            return ApiResponse.error(tr("api.localization.no_query_targets", "没有需要查询工坊候选的缺失汉化模组"))
        context = self.active_context
        stop = threading.Event()
        self._localization_query = (request_id, stop)

        def cancelled():
            return stop.is_set() or self.active_context is not context or self._localization_query[1] is not stop

        try:
            result, error = self._localization_build_audit(options)
            if error:
                return error
            target_ids = set(self._canonicalize_load_order_ids(package_ids)[0])
            targets = [
                item for item in missing_items(result)
                if (package_ids is None or item["package_id"] in target_ids) and is_queryable_name(item["name"])
            ]
            if not targets:
                return ApiResponse.warning(tr("api.localization.no_query_targets", "没有需要查询工坊候选的缺失汉化模组"))
            use_online = bool(SteamWebAPI._get_steam_web_api_key())
            fallback = threading.Event()

            def search_fn(query: str, limit: int) -> list[dict[str, Any]]:
                page_size = max(1, min(int(limit or 20), 50))
                if use_online and not fallback.is_set():
                    try:
                        data = SteamWebAPI.search_workshop_items_enhanced(
                            query, cursor="*", page_size=page_size, sort="relevance",
                            filters={"skip_author_profiles": True, "skip_summary_save": True},
                        )
                        if isinstance(data, dict) and isinstance(data.get("items"), list):
                            return data["items"]
                    except Exception:
                        pass  # 网络异常可能包含密钥，不返回原始异常。
                    fallback.set()
                if cancelled():
                    return []
                data = ExtDAO.search_workshop(query, 1, page_size=page_size)
                if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                    raise ValueError("Invalid workshop cache result")
                return data["items"]

            installed = {item["workshop_id"] for item in result["items"] if item["workshop_id"]}
            query_results = query_candidates_for_items(
                targets, search_fn, max_per_mod=3, concurrency=3, exclude_ids=installed, cancelled=cancelled,
            )
            if cancelled():
                return ApiResponse.warning(tr("api.common.cancelled", "已取消"))
            cache = getattr(self, "_localization_candidate_cache", {})
            for item in targets:
                entry = query_results.get(item["package_id"])
                if entry is None:
                    continue
                key = self._localization_cache_key(item)
                item["candidates"] = entry["candidates"]
                if entry["candidates"]:
                    cache[key] = entry["candidates"]
                else:
                    cache.pop(key, None)
            self._localization_candidate_cache = cache
            payload = {
                "results": query_results,
                "summary": build_summary(result["items"]),
                "source": "cache_fallback" if fallback.is_set() else ("steam_online" if use_online else "cache"),
            }
            return ApiResponse.success(payload, message=tr("api.localization.candidates_queried", "工坊候选查询完成"))
        except Exception as e:
            return ApiResponse.error(
                "查询工坊汉化候选失败",
                code="LOCALIZATION.QUERY_CANDIDATES_FAILED",
                detail=e,
                context={"package_ids": package_ids},
                user_message=tr("api.localization.query_candidates_failed", "查询工坊汉化候选失败。请检查网络连接、Steam Web API Key 或本地工坊缓存后重试。"),
            )

    @log_api_call
    def localization_export_report(self, export_format: str = "markdown", options: dict | None = None):
        """导出汉化体检报告（Markdown 或 JSON）。"""
        if not self.active_context or not self.active_context.is_healthy:
            return ApiResponse.error(tr("api.localization.context_unhealthy", "当前环境未就绪，无法执行汉化体检"))
        fmt = str(export_format).strip().lower()
        if fmt not in {"markdown", "json"}:
            return ApiResponse.error(tr("api.localization.export_failed", "导出汉化体检报告失败。请检查目标目录权限后重试。"))
        try:
            result, error = self._localization_build_audit(options)
            if error:
                return error
            if fmt == "json":
                content = json.dumps(build_json_payload(result), ensure_ascii=False, indent=2) + "\n"
                file_types = ("JSON Files (*.json)", "All Files (*.*)")
                suffix = ".json"
            else:
                content = build_markdown(result)
                file_types = ("Markdown Files (*.md)", "All Files (*.*)")
                suffix = ".md"
            target = file_mgr.save_file_dialog(
                initial_dir=self._get_default_desktop_dir(),
                default_filename=default_export_filename(fmt),
                file_types=file_types,
            )
            if not target:
                return ApiResponse.warning(tr("api.common.cancelled", "已取消"))
            target_path = Path(str(target))
            if target_path.suffix and target_path.suffix.lower() != suffix:
                return ApiResponse.error(tr("api.localization.export_failed", "导出汉化体检报告失败。请检查目标目录权限后重试。"))
            if not target_path.suffix:
                target_path = target_path.with_suffix(suffix)
            target_path.write_text(content, encoding="utf-8")
            return ApiResponse.success(
                {"path": normalize_path_for_storage(str(target_path)), "format": fmt},
                message=tr("api.localization.report_exported", "汉化体检报告已导出"),
            )
        except Exception as e:
            return ApiResponse.error(
                "导出汉化体检报告失败",
                code="LOCALIZATION.EXPORT_FAILED",
                detail=e,
                context={"export_format": fmt},
                user_message=tr("api.localization.export_failed", "导出汉化体检报告失败。请检查目标目录权限后重试。"),
            )

    @log_api_call
    def localization_enable_packs(self, package_ids: list[str], base_version_token: dict | None = None):
        """把已安装但未启用的汉化包智能插入到当前加载顺序并保存到 ModsConfig.xml。"""
        if not self.active_context or not self.active_context.is_healthy:
            return ApiResponse.error(tr("api.localization.context_unhealthy", "当前环境未就绪，无法执行汉化体检"))
        if not self.load_order_mgr:
            return ApiResponse.error(tr("api.load_order.manager_not_initialized", "加载顺序管理器未初始化"))
        targets = package_ids if self._localization_valid_ids(package_ids) else []
        if not targets:
            return ApiResponse.error(tr("api.localization.enable_no_targets", "未指定要启用的汉化包"))
        try:
            context = self.active_context
            manager = self.load_order_mgr
            latest = manager.read_active_mods()
            if (not isinstance(latest, dict) or latest.get("errors") or not latest.get("modify_time")
                    or not self._localization_valid_ids(latest.get("active_mods"))
                    or not isinstance(latest.get("version_token"), dict) or not latest["version_token"]):
                return ApiResponse.error(tr("errors.load_order.parse_failed", "排序文件解析失败，请检查文件格式是否正确。"))
            current_active = latest["active_mods"]
            version_token = latest["version_token"]
            if base_version_token is not None and base_version_token != version_token:
                return ApiResponse.warning(tr("api.load_order.disk_changed", "磁盘加载顺序已被外部修改，请先处理冲突。"))
            canonical_target_ids, target_token_map = self._canonicalize_load_order_ids(targets)
            canonical_current_ids, current_token_map = self._canonicalize_load_order_ids(current_active)
            if not canonical_target_ids or len(canonical_current_ids) != len(current_active):
                return ApiResponse.error(tr("errors.load_order.parse_failed", "排序文件解析失败，请检查文件格式是否正确。"))
            active_canonical_set = set(canonical_current_ids)
            pending_ids = [cid for cid in canonical_target_ids if cid not in active_canonical_set]
            already_active = [cid for cid in canonical_target_ids if cid in active_canonical_set]
            if not pending_ids:
                return ApiResponse.success(
                    {
                        "saved": True,
                        "enabled": [],
                        "already_active": already_active,
                        "active_ids": current_active,
                        "modify_time": latest.get("modify_time", 0) if isinstance(latest, dict) else 0,
                        "version_token": version_token,
                    },
                    message=tr("api.localization.packs_already_enabled", "所选汉化包已在启用列表中"),
                )
            context_mods = ModDAO.get_profile_mods(context)
            token_map = {**target_token_map, **current_token_map}
            mod_map = _build_mod_map_for_load_order_tokens(context_mods, token_map)
            pending = [mod_map[pid] for pid in pending_ids if pid in mod_map]
            _attach_language_pack_type_flags(pending)
            checked = audit_mods(pending, active_ids=current_active, game_version=context.game_version)
            allowed = {item["package_id"] for item in checked["items"] if item["is_language_pack"] and not item["disabled"]}
            if not allowed.issuperset(pending_ids) or any(target_token_map[pid] != pid for pid in pending_ids):
                return ApiResponse.error(tr("api.localization.enable_no_targets", "未指定要启用的汉化包"))
            final_ids = canonical_current_ids + pending_ids
            confirmed = set(final_ids)
            missing = set()
            rule_mgr = self.sorter.rule_mgr if self.sorter else None
            for pid in pending_ids:
                mod = mod_map[pid]
                dependencies = (resolve_mod_rules(rule_mgr, pid, mod)[1].get("dependencies")
                                if rule_mgr else mod.get("dependencies_mods"))
                for raw in dependencies or []:
                    dep = raw if isinstance(raw, dict) else {"package_id": raw}
                    required = parse_package_token(dep.get("target_id") or dep.get("package_id")).canonical_package_id
                    alternatives = {parse_package_token(alt).canonical_package_id for alt in dep.get("alternatives") or []}
                    if required and required not in confirmed and confirmed.isdisjoint(alternatives):
                        missing.add(required)
            if self.sorter:
                try:
                    ordered = self.sorter.smart_insert_mods(pending_ids.copy(), canonical_current_ids.copy(), mod_map)
                    missing.update(set(ordered) - confirmed)
                    if (sorted(ordered) == sorted(final_ids)
                            and [pid for pid in ordered if pid in active_canonical_set] == canonical_current_ids):
                        final_ids = ordered
                except Exception:
                    logger.warning("汉化包智能插入失败，回退为追加到启用列表末尾", exc_info=True)
            if missing:
                names = [mod_map.get(pid, {}).get("name") or pid for pid in sorted(missing)]
                return ApiResponse.warning(
                    tr("api.localization.missing_dependencies", "未保存加载顺序。请先安装并启用以下依赖：{names}", names=", ".join(names)),
                    {"missing_dependencies": sorted(missing), "saved": False},
                    code="LOCALIZATION.MISSING_DEPENDENCIES",
                )
            if self.active_context is not context or self.load_order_mgr is not manager:
                return ApiResponse.warning(tr("api.load_order.disk_changed", "磁盘加载顺序已被外部修改，请先处理冲突。"))
            final_tokens = self._restore_load_order_tokens(final_ids, token_map)
            save_res = self.load_order_save_with_token(final_tokens, True, version_token)
            if not isinstance(save_res, dict) or save_res.get("status") != "success":
                return save_res
            payload = dict(save_res.get("data") or {})
            payload["enabled"] = pending_ids
            payload["already_active"] = already_active
            return ApiResponse.success(payload, message=tr("api.localization.packs_enabled", "已启用汉化包并保存加载顺序"))
        except Exception as e:
            return ApiResponse.error(
                "启用汉化包失败",
                code="LOCALIZATION.ENABLE_PACKS_FAILED",
                detail=e,
                context={"package_ids": targets},
                user_message=tr("api.localization.enable_packs_failed", "启用汉化包失败。请检查目标汉化包状态、规则配置和 ModsConfig.xml 写入权限。"),
            )


if __name__ == "__main__":
    # valid_field_names = set(UserModData._meta.fields.keys()) # type: ignore
    # print(valid_field_names)
    # steam_mgr=SteamManager()
    # installed_workshop_ids = steam_mgr.get_installed_workshop_ids()
    # print(len(installed_workshop_ids))
    # print(settings.config.community_instead_db_path)
    api=API()
    # api.update_external_db('workshop_db')
    # res = api.lifecycle_check_updates()
    # print(res)
    
    # res = api.lifecycle_fetch_collection("3670074636")
    # print(res)
    res = api.get_mod_workshop_detail("3671245310", force_refresh=True)
    print(res)
    
    
    pass
