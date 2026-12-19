"""Immutable local copies for saved desktop sessions, shared by asset id."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from ..contracts import ServiceError
from ..sources.file import fingerprint
from .store import safeid


def destination(store, asset):
    root = (store.root / "library").resolve()
    aid = asset["asset_id"]
    suffix = Path(asset["path"]).suffix.lower()
    if (
        root.parent != store.root.resolve()
        or not re.fullmatch(r"a_[a-f0-9]{20}", aid)
        or not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix)
    ):
        raise ServiceError("ARCHIVE_PATH", "会话素材路径无效。", 409)
    return root / (aid + suffix)


def discard(store, asset):
    if not asset.get("archived") or not asset.get("path"):
        return
    path = destination(store, asset)
    if Path(asset["path"]) == path and not path.is_symlink():
        path.unlink(missing_ok=True)


def preserve(store, job, asset):
    if asset.get("archived"):
        return asset
    src = Path(asset["path"])
    target = destination(store, asset)
    tmp = target.with_name(safeid("copy") + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            # A crash between rename and the SQLite commit can leave our copy in place.
            if target.is_symlink() or fingerprint(target) != asset["fingerprint"]:
                raise ServiceError("ARCHIVE_CONFLICT", "会话副本已改变，请重新导入。", 409)
        else:
            if shutil.disk_usage(target.parent).free < src.stat().st_size + 64 * 2**20:
                raise ServiceError(
                    "ARCHIVE_FULL", "空间不足，无法保存原片。请清理磁盘或取消保留副本。", 409
                )
            with src.open("rb") as reader, tmp.open("xb") as writer:
                while data := reader.read(4 * 2**20):
                    job.gate()
                    writer.write(data)
                writer.flush()
                os.fsync(writer.fileno())
            if fingerprint(tmp) != asset["fingerprint"]:
                raise ServiceError("FILE_CHANGED", "复制过程中原片已变化，请重新导入。", 409)
            tmp.rename(target)
        with store.lock:
            latest = store.asset(asset["asset_id"])
            latest.update(path=str(target), archived=True)
            store.put_asset(latest)
            return latest
    except OSError as exc:
        raise ServiceError("ARCHIVE", "保存原片失败，请检查磁盘空间与写入权限。", 409) from exc
    finally:
        tmp.unlink(missing_ok=True)
