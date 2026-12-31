# backend/managers/mgr_mod_vault.py

import os
import re
import shutil
import stat
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from backend.settings import MOD_VAULT_DIR
from backend.utils.event_bus import EventBus
from backend.utils.json_io import read_json_dataset, write_json_atomic
from backend.utils.logger import logger
from backend.utils.tools import normalize_package_id


def _on_rm_readonly(func, path, _exc_info):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        pass


def _safe_rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onerror=_on_rm_readonly)


def _sanitize_folder_name(raw: str, fallback: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(raw or "").strip()).strip(". ")
    return cleaned or fallback


class ModVaultManager:
    """
    防下架与防坏档本地保险箱（Mod Snapshot Vault）。

    - 独立存放在 backups/mod_vault/ 下，不参与常规 Mod 扫描，不产生双份共存污染；
    - 支持基于 (file_count, total_bytes, max_mtime) 的增量快照留档；
    - 支持自动识别已下架/缺失工坊 Mod 及工坊已变动 Mod，一键复活/回滚到本地安全目录。
    """

    MANIFEST_NAME = "vault_manifest.json"
    SCHEMA_VERSION = 1

    def __init__(self, vault_root: Path | str | None = None):
        self.vault_root = Path(vault_root) if vault_root else Path(MOD_VAULT_DIR)
        self.manifest_path = self.vault_root / self.MANIFEST_NAME
        self._lock = threading.RLock()
        self._active_task_id: str | None = None

    @property
    def is_snapshotting(self) -> bool:
        return self._active_task_id is not None

    def _ensure_root(self) -> None:
        self.vault_root.mkdir(parents=True, exist_ok=True)

    def _load_manifest(self) -> dict[str, Any]:
        default_payload = {
            "schema_version": self.SCHEMA_VERSION,
            "last_snapshot_at": 0,
            "items": {},
        }
        if not self.manifest_path.is_file():
            return default_payload
        try:
            data = read_json_dataset(self.manifest_path)
            if isinstance(data, dict) and isinstance(data.get("items"), dict):
                data.setdefault("schema_version", self.SCHEMA_VERSION)
                data.setdefault("last_snapshot_at", 0)
                return data
        except Exception as exc:
            logger.warning("读取防下架保险箱清单失败，将使用空清单: %s", exc)
        return default_payload

    def _save_manifest(self, manifest: dict[str, Any]) -> None:
        self._ensure_root()
        write_json_atomic(self.manifest_path, manifest)

    @staticmethod
    def compute_dir_fingerprint(dir_path: Path) -> tuple[int, int, float]:
        """快速计算目录指纹：(file_count, total_bytes, max_mtime)。"""
        file_count = 0
        total_bytes = 0
        max_mtime = 0.0
        for root, _dirs, files in os.walk(dir_path):
            for fname in files:
                fpath = os.path.join(root, fname)
                try:
                    st = os.stat(fpath)
                    file_count += 1
                    total_bytes += st.st_size
                    if st.st_mtime > max_mtime:
                        max_mtime = st.st_mtime
                except OSError:
                    continue
        return file_count, total_bytes, round(max_mtime, 3)

    @staticmethod
    def _copy_dir_atomic(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp_dst = dst.parent / f".tmp_{dst.name}_{uuid.uuid4().hex[:8]}"
        try:
            shutil.copytree(src, tmp_dst)
            if dst.exists():
                _safe_rmtree(dst)
            os.replace(tmp_dst, dst)
        except Exception:
            _safe_rmtree(tmp_dst)
            raise

    def snapshot_mods(
        self,
        mods: list[dict[str, Any]],
        *,
        progress_cb: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """
        对传入的工坊 Mod 列表执行增量快照。
        每个条目需包含: workshop_id, package_id, name, author, path
        """
        with self._lock:
            self._ensure_root()
            manifest = self._load_manifest()
            items: dict[str, dict[str, Any]] = manifest["items"]

            valid_mods: list[dict[str, Any]] = []
            seen_wids: set[str] = set()
            for mod in mods or []:
                wid = str(mod.get("workshop_id") or "").strip()
                src_str = str(mod.get("path") or "").strip()
                if not wid or wid in seen_wids or not src_str:
                    continue
                src_path = Path(src_str)
                if not src_path.is_dir():
                    continue
                seen_wids.add(wid)
                valid_mods.append({
                    "workshop_id": wid,
                    "package_id": normalize_package_id(mod.get("package_id")),
                    "name": str(mod.get("name") or wid).strip(),
                    "author": str(mod.get("author") or "").strip(),
                    "path": src_path,
                })

            total = len(valid_mods)
            copied = 0
            skipped = 0
            failed = 0
            errors: list[str] = []
            now_ms = int(time.time() * 1000)

            for idx, entry in enumerate(valid_mods, start=1):
                wid = entry["workshop_id"]
                src_path: Path = entry["path"]
                vault_dir = self.vault_root / wid
                if progress_cb:
                    progress_cb(idx, total, entry["name"])

                try:
                    file_count, total_bytes, max_mtime = self.compute_dir_fingerprint(src_path)
                    prev = items.get(wid)
                    unchanged = (
                        isinstance(prev, dict)
                        and vault_dir.is_dir()
                        and prev.get("file_count") == file_count
                        and prev.get("total_bytes") == total_bytes
                        and abs(float(prev.get("source_mtime") or 0.0) - max_mtime) < 0.01
                    )
                    if unchanged:
                        # 同步可能更新的展示名称/作者元信息
                        prev["name"] = entry["name"]
                        prev["author"] = entry["author"]
                        if entry["package_id"]:
                            prev["package_id"] = entry["package_id"]
                        skipped += 1
                        continue

                    self._copy_dir_atomic(src_path, vault_dir)
                    items[wid] = {
                        "workshop_id": wid,
                        "package_id": entry["package_id"],
                        "name": entry["name"],
                        "author": entry["author"],
                        "snapshot_time": now_ms,
                        "source_mtime": max_mtime,
                        "file_count": file_count,
                        "total_bytes": total_bytes,
                        "source_path": str(src_path),
                    }
                    copied += 1
                except Exception as exc:
                    failed += 1
                    msg = f"{entry['name']} ({wid}): {exc}"
                    errors.append(msg)
                    logger.warning("保险箱留档失败 %s", msg)

            manifest["last_snapshot_at"] = now_ms
            self._save_manifest(manifest)

            return {
                "total": total,
                "copied": copied,
                "skipped": skipped,
                "failed": failed,
                "errors": errors,
                "last_snapshot_at": now_ms,
            }

    def create_snapshot_async(
        self,
        mods: list[dict[str, Any]],
        *,
        scope: str = "active",
        on_complete: Callable[[dict[str, Any]], None] | None = None,
    ) -> str | None:
        """在后台线程执行增量快照并通过 EventBus 推送进度。"""
        with self._lock:
            if self._active_task_id is not None:
                return None
            task_id = uuid.uuid4().hex
            self._active_task_id = task_id

        scope_label = "已启用工坊模组" if scope == "active" else "全部工坊模组"
        EventBus.emit_progress(
            task_id,
            "mod_vault",
            status="pending",
            progress=0,
            message=f"正在准备防下架留档（{scope_label}）...",
            metrics={"total": len(mods), "current": 0, "title": "防下架保险箱留档"},
        )

        def _worker():
            try:
                def _on_progress(current: int, total: int, label: str):
                    pct = int((current / total) * 100) if total > 0 else 100
                    EventBus.emit_progress(
                        task_id,
                        "mod_vault",
                        status="running",
                        progress=pct,
                        message=f"正在留档 ({current}/{total}): {label}",
                        metrics={"current": current, "total": total, "label": label, "title": "防下架保险箱留档"},
                    )

                result = self.snapshot_mods(mods, progress_cb=_on_progress)
                summary_msg = (
                    f"防下架留档完成：新增/更新 {result['copied']} 个，跳过未变动 {result['skipped']} 个"
                    + (f"，失败 {result['failed']} 个" if result["failed"] else "")
                )
                EventBus.emit_progress(
                    task_id,
                    "mod_vault",
                    status="success" if result["failed"] == 0 or result["copied"] > 0 else "failed",
                    progress=100,
                    message=summary_msg,
                    metrics=result,
                )
                EventBus.send_toast(summary_msg, type="success" if result["failed"] == 0 else "warning", duration=4500)
                if on_complete:
                    on_complete(result)
            except Exception as exc:
                logger.error("防下架保险箱后台留档异常: %s", exc, exc_info=True)
                EventBus.emit_progress(
                    task_id,
                    "mod_vault",
                    status="failed",
                    progress=100,
                    message=f"防下架留档失败: {exc}",
                )
                EventBus.send_toast(f"防下架留档失败：{exc}", type="error", duration=5000)
            finally:
                with self._lock:
                    if self._active_task_id == task_id:
                        self._active_task_id = None

        threading.Thread(target=_worker, name=f"mod-vault-{task_id[:8]}", daemon=True).start()
        return task_id

    def get_overview(
        self,
        installed_mods: list[dict[str, Any]],
        active_pids: set[str] | None = None,
    ) -> dict[str, Any]:
        """
        汇总保险箱内所有快照条目及其相对当前工坊/本地目录的状态。
        状态分类：
        - delisted_recoverable: 工坊文件已丢失且本地无副本（可一键复活）
        - modified_recoverable: 工坊文件仍存在但与快照指纹不同（可回滚旧版）
        - restored_local: 工坊文件已丢失，但本地已有同 package_id 副本
        - protected: 工坊文件正常且与快照一致
        """
        with self._lock:
            manifest = self._load_manifest()
            raw_items: dict[str, dict[str, Any]] = manifest.get("items") or {}
            active_set = {normalize_package_id(p) for p in (active_pids or set()) if p}

            workshop_by_wid: dict[str, dict[str, Any]] = {}
            local_pids: set[str] = set()
            for mod in installed_mods or []:
                source = str(mod.get("source") or "").lower()
                state = str(mod.get("state") or "present").lower()
                pid = normalize_package_id(mod.get("package_id"))
                wid = str(mod.get("workshop_id") or "").strip()
                mpath = str(mod.get("path") or "").strip()
                exists_on_disk = bool(mpath and os.path.isdir(mpath))
                if source == "workshop" and wid and exists_on_disk and state == "present":
                    workshop_by_wid[wid] = mod
                elif source in {"local", "self"} and pid and exists_on_disk and state == "present":
                    local_pids.add(pid)

            entries: list[dict[str, Any]] = []
            total_bytes = 0
            delisted_count = 0
            modified_count = 0
            restored_local_count = 0
            protected_count = 0

            status_rank = {
                "delisted_recoverable": 0,
                "modified_recoverable": 1,
                "restored_local": 2,
                "protected": 3,
            }

            for wid, meta in raw_items.items():
                vault_dir = self.vault_root / wid
                if not vault_dir.is_dir():
                    continue
                pid = normalize_package_id(meta.get("package_id"))
                item_bytes = int(meta.get("total_bytes") or 0)
                total_bytes += item_bytes

                ws_mod = workshop_by_wid.get(wid)
                if ws_mod is None:
                    # 再兜底检查原 source_path 是否物理存在
                    src_hint = str(meta.get("source_path") or "").strip()
                    ws_exists = bool(src_hint and os.path.isdir(src_hint))
                    ws_path = Path(src_hint) if ws_exists else None
                else:
                    ws_exists = True
                    ws_path = Path(str(ws_mod.get("path")))

                if not ws_exists:
                    if pid and pid in local_pids:
                        status = "restored_local"
                        restored_local_count += 1
                    else:
                        status = "delisted_recoverable"
                        delisted_count += 1
                else:
                    # 快速对比最新修改时间/大小判断是否发生工坊更新变动
                    cur_fc, cur_bytes, cur_mtime = self.compute_dir_fingerprint(ws_path)
                    same_fp = (
                        cur_fc == int(meta.get("file_count") or -1)
                        and cur_bytes == item_bytes
                        and abs(cur_mtime - float(meta.get("source_mtime") or 0.0)) < 0.01
                    )
                    if same_fp:
                        status = "protected"
                        protected_count += 1
                    else:
                        status = "modified_recoverable"
                        modified_count += 1

                entries.append({
                    "workshop_id": wid,
                    "package_id": pid,
                    "name": str(meta.get("name") or wid),
                    "author": str(meta.get("author") or ""),
                    "snapshot_time": int(meta.get("snapshot_time") or 0),
                    "file_count": int(meta.get("file_count") or 0),
                    "total_bytes": item_bytes,
                    "status": status,
                    "is_active": bool(pid and pid in active_set),
                    "has_local_copy": bool(pid and pid in local_pids),
                })

            entries.sort(key=lambda x: (status_rank.get(x["status"], 9), not x["is_active"], x["name"].lower()))

            return {
                "summary": {
                    "item_count": len(entries),
                    "delisted_count": delisted_count,
                    "modified_count": modified_count,
                    "restored_local_count": restored_local_count,
                    "protected_count": protected_count,
                    "total_bytes": total_bytes,
                    "last_snapshot_at": int(manifest.get("last_snapshot_at") or 0),
                    "vault_dir": str(self.vault_root),
                    "is_snapshotting": self.is_snapshotting,
                },
                "items": entries,
            }

    def restore_mods(self, workshop_ids: list[str], target_dir: Path | str) -> dict[str, Any]:
        """从保险箱一键复活（或回滚）指定工坊 Mod 到安全本地目录。"""
        with self._lock:
            manifest = self._load_manifest()
            items: dict[str, dict[str, Any]] = manifest.get("items") or {}
            dest_root = Path(target_dir)
            dest_root.mkdir(parents=True, exist_ok=True)

            restored: list[dict[str, Any]] = []
            errors: list[str] = []

            for raw_wid in workshop_ids or []:
                wid = str(raw_wid or "").strip()
                if not wid:
                    continue
                meta = items.get(wid)
                vault_dir = self.vault_root / wid
                if not meta or not vault_dir.is_dir():
                    errors.append(f"保险箱中未找到备份: {wid}")
                    continue

                pid = normalize_package_id(meta.get("package_id"))
                folder_name = _sanitize_folder_name(pid or wid, wid)
                dst_path = dest_root / folder_name
                try:
                    self._copy_dir_atomic(vault_dir, dst_path)
                    restored.append({
                        "workshop_id": wid,
                        "package_id": pid,
                        "name": str(meta.get("name") or wid),
                        "restored_path": str(dst_path),
                    })
                except Exception as exc:
                    errors.append(f"{meta.get('name') or wid} ({wid}): {exc}")
                    logger.warning("保险箱恢复失败 %s: %s", wid, exc)

            return {
                "restored": restored,
                "restored_count": len(restored),
                "errors": errors,
                "target_dir": str(dest_root),
            }

    def delete_items(self, workshop_ids: list[str]) -> dict[str, Any]:
        """从保险箱删除指定备份以释放空间。"""
        with self._lock:
            manifest = self._load_manifest()
            items: dict[str, dict[str, Any]] = manifest.get("items") or {}
            deleted = 0
            errors: list[str] = []

            for raw_wid in workshop_ids or []:
                wid = str(raw_wid or "").strip()
                if not wid:
                    continue
                vault_dir = self.vault_root / wid
                try:
                    if vault_dir.exists():
                        _safe_rmtree(vault_dir)
                    if wid in items:
                        del items[wid]
                        deleted += 1
                except Exception as exc:
                    errors.append(f"{wid}: {exc}")

            self._save_manifest(manifest)
            return {"deleted_count": deleted, "errors": errors}
