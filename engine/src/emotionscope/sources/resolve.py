"""URL extraction without browser profiles, remote helpers or external downloaders."""

from __future__ import annotations

import gzip
import http.client
import io
import json
import re
import shutil
import sys
import time
import urllib.error
from pathlib import Path

from ..contracts import ServiceError
from .file import AUDIO, VIDEO
from .network import BILI_ORIGIN, Client, check_url, install_network

MAX_DURATION = 6 * 60 * 60
MAX_METADATA = 12 * 1024**2
BILI_CHUNK = 10 * 1024**2


def emit(**value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


def bili_tracks(play_info):
    """Keep only the HTTPS alternatives published for the very same DASH track."""
    dash = play_info.get("dash") or {}
    mirrors = {}
    for kind in ("video", "audio"):
        for track in dash.get(kind) or []:
            if not isinstance(track, dict):
                continue
            primary = track.get("baseUrl") or track.get("base_url") or track.get("url")
            backups = track.get("backupUrl") or track.get("backup_url") or []
            urls = []
            for url in [primary, *(backups if isinstance(backups, list) else [])]:
                try:
                    parsed = check_url(url)
                except ServiceError:
                    continue
                if parsed.scheme == "https" and url not in urls:
                    urls.append(url)
            if urls:
                track["baseUrl"] = urls[0]
                mirrors[urls[0]] = urls[1:3]
    return mirrors


def resolve(client, url, index):
    import yt_dlp
    from yt_dlp.globals import all_plugins_loaded, plugin_dirs
    from yt_dlp.networking import Response
    from yt_dlp.networking.exceptions import HTTPError, TransportError

    all_plugins_loaded.value = True
    plugin_dirs.value = []
    from yt_dlp.extractor.bilibili import BiliBiliIE

    class BiliMirrorIE(BiliBiliIE):
        @classmethod
        def ie_key(cls):
            return BiliBiliIE.ie_key()

        def extract_formats(self, play_info):
            mirrors = bili_tracks(play_info)
            formats = super().extract_formats(play_info)
            for fmt in formats:
                fmt.setdefault("http_headers", {})["Referer"] = BILI_ORIGIN
                fmt["_bili_backups"] = mirrors.get(fmt["url"], [])
            return formats

    class Restricted(yt_dlp.YoutubeDL):
        def urlopen(self, request):
            if isinstance(request, str):
                address, headers, data, method = request, {}, None, None
            else:
                address, headers, data, method = (
                    request.url,
                    request.headers,
                    request.data,
                    request.method,
                )
            try:
                conn = client.open(address, headers, data, method)
            except urllib.error.HTTPError as error:
                conn = error
            except OSError as error:
                raise TransportError("connection failed") from error
            with conn:
                body = conn.read(MAX_METADATA + 1)
                if (conn.headers.get("Content-Encoding") or "").lower() == "gzip" and body:
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as gz:
                        body = gz.read(MAX_METADATA + 1)
                if len(body) > MAX_METADATA:
                    raise ServiceError("METADATA_SIZE", "网页返回内容过大，请使用单个视频链接。", 422)
                result = Response(
                    io.BytesIO(body), conn.url, conn.headers, status=conn.status, reason=conn.reason
                )
                if conn.status >= 400:
                    raise HTTPError(result)
                return result

    options = {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "noprogress": True,
        "simulate": True,
        "skip_download": True,
        "cachedir": False,
        "enable_file_urls": False,
        "geo_bypass": False,
        "usenetrc": False,
        "proxy": "",
        "extract_flat": "in_playlist",
        "playlistend": 40,
        "ignoreerrors": False,
        "extractor_retries": 1,
        "retries": 1,
        "fragment_retries": 0,
        "noplaylist": True,
        "js_runtimes": {},
        "remote_components": [],
        "socket_timeout": 18,
        "allow_unplayable_formats": False,
        "check_formats": False,
        "format": "bestvideo[protocol^=http][height<=1080]+bestaudio[protocol^=http]/best[protocol^=http]/best",
    }
    with Restricted(options) as ydl:
        ydl.add_info_extractor(BiliMirrorIE())
        # Use a single entry after an explicit selection. Never pass a playlist to the downloader.
        info = ydl.extract_info(url, download=False)
        if not info:
            raise ServiceError("NO_VIDEO", "该网址没有可用的公开点播媒体。", 422)
        if "entries" in info:
            entries = [e for e in info["entries"] if e][:40]
            if not entries:
                raise ServiceError("NO_VIDEO", "没有找到可获取的视频。", 422)
            if len(entries) > 1 and index is None:
                emit(
                    status="candidates",
                    candidates=[
                        {"index": i, "title": safe_title(e.get("title"), f"视频 {i}")}
                        for i, e in enumerate(entries, 1)
                    ],
                )
                return None
            if index is None:
                index = 1
            if not 1 <= index <= len(entries):
                raise ServiceError("BAD_INDEX", "请重新选择一条视频。", 422)
            entry = entries[index - 1]
            target = entry.get("webpage_url") or entry.get("url")
            check_url(target)
            info = ydl.extract_info(target, download=False)
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
            raise ServiceError(
                "LIVE_UNSUPPORTED", "仅支持有限时长的点播资源，请选择已发布的视频。", 422
            )
        if (info.get("duration") or 0) > MAX_DURATION:
            raise ServiceError("DURATION_LIMIT", "视频超过 6 小时，请使用本地文件。", 422)
        formats = info.get("requested_formats") or [info]
        if len(formats) > 2 or any(
            f.get("has_drm") or f.get("fragments") or f.get("protocol") not in ("http", "https")
            for f in formats
        ):
            raise ServiceError(
                "FORMAT_UNSUPPORTED", "不支持受保护的内容或分片流，请使用有权使用的本地视频。", 422
            )
        return {"title": safe_title(info.get("title")), "formats": formats}


def safe_title(title, fallback="网页媒体"):
    text = " ".join(str(title or "").split())
    if "://" in text or "?" in text:
        return fallback
    return text[:128] or fallback


def incomplete():
    return ServiceError("INCOMPLETE", "未能收齐音视频数据，请稍后重试或导入本地文件。", 502, True)


def _extent(resp, start, end, expected):
    """Validate a bounded CDN response before appending any bytes."""
    try:
        length = int(resp.headers.get("Content-Length") or 0)
    except ValueError:
        raise incomplete() from None
    if resp.status == 200 and start == 0 and length >= 0 and expected in (None, length):
        return length, length
    if resp.status != 206 or length <= 0:
        raise incomplete()
    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", resp.headers.get("Content-Range", ""))
    if not match:
        raise incomplete()
    first, last, size = map(int, match.groups())
    if (
        first != start
        or last != (size - 1 if end is None else min(end, size - 1))
        or last - first + 1 != length
        or (expected is not None and expected != size)
    ):
        raise incomplete()
    return length, size


def _download(client, url, f, out, limit, done, last, part, total):
    check_url(url)
    ranged = "_bili_backups" in f
    headers = dict(f.get("http_headers") or {})
    size = retries = 0
    expected = validator = None
    while True:
        end = None
        if ranged:
            end = min(size + BILI_CHUNK, expected or size + BILI_CHUNK) - 1
            headers["Range"] = f"bytes={size}-{end}"
        # Only validated forward progress on this same URL earns a continuation.
        response = client.open(url, headers, continuation=True) if size else client.open(url, headers)
        with response as resp:
            if resp.status not in (200, 206):
                raise ServiceError("NOT_MEDIA", "网站没有返回视频，请换一个链接。", 422)
            if resp.headers.get_content_type() in ("text/html", "application/json"):
                raise ServiceError("NOT_MEDIA", "这个链接没有返回视频，请复制视频播放页的网址。", 422)
            length, expected = _extent(resp, size, end, expected)
            if expected + done > limit:
                raise ServiceError("CACHE_FULL", "素材超过缓存剩余空间，请清理或改用本地文件。", 409)
            if not expected and not (f.get("filesize") or f.get("duration")):
                raise ServiceError("UNBOUNDED", "站点未提供媒体大小或时长，请使用本地文件。", 422)
            etag = resp.headers.get("ETag")
            current = (etag, None if etag else resp.headers.get("Last-Modified"))
            if size and current != validator:
                if etag or validator[0]:
                    raise incomplete()
                # Some Bili edges report different Last-Modified dates per range.
                # Never splice those ranges. Keep the original total for _extent,
                # and require one complete response with no further continuations.
                out.seek(0)
                out.truncate()
                size = 0
                ranged = False
                del headers["Range"]
                continue
            validator = current
            target = size + length
            try:
                while data := resp.read(256 * 1024):
                    size += len(data)
                    if length and size > target:
                        raise incomplete()
                    if done + size > limit:
                        raise ServiceError("CACHE_FULL", "超过缓存限制，已停止下载。", 409)
                    if time.monotonic() - last > 0.25:
                        if shutil.disk_usage(Path(out.name).parent).free < 64 * 1024**2:
                            raise ServiceError("CACHE_FULL", "磁盘剩余空间不足，已停止下载。", 409)
                        emit(
                            status="downloading",
                            progress=(part + size / expected) / total if expected else 0,
                            downloaded=done + size,
                            expected=done + expected if expected else None,
                        )
                        last = time.monotonic()
                    out.write(data)
            except (http.client.IncompleteRead, ConnectionError, TimeoutError):
                if not ranged or not expected:
                    raise incomplete() from None
        if size and (not expected or size == expected):
            return size
        if not ranged or not expected:
            raise incomplete()
        if size < target:
            retries += 1
            if retries > 2:
                raise incomplete()


def read_file(client, f, base, limit, done, last, part, total):
    suffix = "." + str(f.get("ext", "mp4")).lower()
    path = Path(base + (suffix if suffix in VIDEO | AUDIO else ".mkv"))
    urls = [f["url"], *f.get("_bili_backups", [])]
    out = path.open("xb")
    try:
        with out:
            for i, url in enumerate(urls):
                if i:
                    out.seek(0)
                    out.truncate()
                try:
                    size = _download(client, url, f, out, limit, done, last, part, total)
                    return path.name, size
                except ServiceError as exc:
                    if exc.error["code"] != "INCOMPLETE" or i == len(urls) - 1:
                        raise
                except (
                    urllib.error.URLError,
                    http.client.HTTPException,
                    ConnectionError,
                    TimeoutError,
                ):
                    if i == len(urls) - 1:
                        raise
    except Exception:
        path.unlink(missing_ok=True)
        raise


def worker():
    try:
        request = json.loads(sys.stdin.buffer.readline(32768))
        url = request["url"]
        parsed = check_url(url)
        install_network()
        client = Client()
        ext = Path(parsed.path).suffix.lower()
        if ext in VIDEO | AUDIO:
            spec = {"formats": [{"url": url, "ext": ext[1:]}], "title": "网页媒体"}
        else:
            spec = resolve(client, url, request.get("index"))
        if spec is None:
            return
        formats = spec["formats"]
        limit = request["budget"] // len(formats)
        names = []
        total = 0
        for i, f in enumerate(formats):
            name, size = read_file(client, f, "part" + str(i), limit, total, 0, i, len(formats))
            names.append(name)
            total += size
        emit(status="fetched", parts=names, title=spec["title"], downloaded=total)
    except ServiceError as exc:
        emit(status="failed", error=exc.error)
    except Exception as exc:  # noqa: BLE001 - sanitize all third-party worker failures
        # Exception text may contain signed URLs. Never forward it to the desktop, disk or logs.
        text = str(exc).lower()
        if "404" in text or "not found" in text:
            error = ServiceError(
                "NOT_FOUND", "找不到这个视频，请检查链接是否完整或视频是否已下架。", 404
            )
        elif "timed out" in text or "timeout" in text:
            error = ServiceError("FETCH_TIMEOUT", "连接网站超时，请稍后重试。", 504, True)
        elif any(
            x in text
            for x in (
                "login",
                "sign in",
                "private",
                "403",
                "412",
                "401",
                "region",
                "geo",
                "drm",
                "captcha",
                "restricted",
            )
        ):
            error = ServiceError(
                "ACCESS_LIMITED", "网站拒绝了访问。请检查视频是否需要登录，或直接导入本地文件。", 403
            )
        elif "unsupported" in text:
            error = ServiceError("UNSUPPORTED", "没找到可导入的视频，请复制视频播放页的网址。", 422)
        else:
            error = ServiceError(
                "FETCH_FAILED",
                "获取失败。请先在浏览器中确认链接能否播放，再重试。",
                502,
                True,
            )
        emit(status="failed", error=error.error)
