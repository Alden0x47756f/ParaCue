from email.message import Message
from io import BytesIO
from types import SimpleNamespace
from urllib.request import Request

import pytest

from emotionscope.contracts import ServiceError
from emotionscope.service import SessionService
from emotionscope.sources import resolve
from emotionscope.sources.network import BILI_ORIGIN, Redirect, check_url
from emotionscope.sources.resolve import bili_tracks, read_file
from emotionscope.sources.web import fetch


@pytest.mark.parametrize(
    "url",
    [
        "file:///D:/media.mp4",
        "http://localhost/",
        "https://127.0.0.1/",
        "http://10.20.30.40",
        "https://192.168.0.1",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]",
        "http://224.0.0.1/",
        "http://0x7f.0.0.1/",
        "http://2130706433/",
        "http://169.254.169.254",
        "http://example.com@127.1/",
        "https://xn--a.local/",
        "https://198.18.0.40/",
        "https://example.org:8080/a",
        "https://example.com\\@example.net",
        "https://u:p@example.net/",
        "https://public.example.org/%20\n",
        "data:video/mp4;base64,",
    ],
)
def test_deny_private_targets(url):
    with pytest.raises(ServiceError):
        check_url(url)


def test_validate_every_redirect_and_strip_untrusted_headers():
    req = Request("https://video.example.org/page", headers={"Cookie": "dummy", "Authorization": "x"})
    for url in ("http://cdn.example.org/file.mp4", "https://localhost/private", "file:///tmp/a"):
        with pytest.raises(ServiceError):
            Redirect().redirect_request(req, None, 302, "", {}, url)
    result = Redirect().redirect_request(req, None, 302, "", {}, "https://cdn.example.org/movie.mp4")
    assert not result.has_header("Cookie") and not result.has_header("Authorization")


def test_bili_track_mirrors_are_per_stream_and_validated():
    video = {
        "baseUrl": "https://cdn.bilivideo.cn:8082/video",
        "backupUrl": [
            "https://127.0.0.1/v",
            "https://cdn.bilivideo.com/v",
            "http://other.example.org/v",
            "https://other.example.org/v",
        ],
    }
    audio = {
        "base_url": "https://cdn.bilivideo.cn:8082/audio",
        "backup_url": ["https://cdn.example.org:4483/a", "https://cdn.bilivideo.com/a"],
    }
    other = {"baseUrl": "https://cdn.bilivideo.cn:8082/x", "backupUrl": ["file:///x"]}
    mirrors = bili_tracks({"dash": {"video": [video, other], "audio": [audio]}})
    assert mirrors == {
        "https://cdn.bilivideo.com/v": ["https://other.example.org/v"],
        "https://cdn.bilivideo.com/a": [],
    }
    assert video["baseUrl"] == "https://cdn.bilivideo.com/v"
    assert audio["baseUrl"] == "https://cdn.bilivideo.com/a"
    with pytest.raises(ServiceError, match="端口"):
        check_url(other["baseUrl"])


@pytest.mark.parametrize("ref", [BILI_ORIGIN, BILI_ORIGIN + "video/private?token=x"])
def test_cdn_redirect_only_carries_static_origin(ref):
    req = Request(
        "https://a.bilivideo.com/v", headers={"Referer": ref, "Cookie": "x", "Authorization": "y"}
    )
    result = Redirect().redirect_request(req, None, 302, "", {}, "https://cdn.example.org/a")
    assert result.get_header("Referer") == (ref if ref == BILI_ORIGIN else None)
    assert not result.has_header("Cookie") and not result.has_header("Authorization")


@pytest.mark.parametrize("extent", ["bytes 0-2/3", "bytes 0-2/9", "bytes 1-3/4", ""])
def test_range_must_cover_whole_file(tmp_path, extent):
    response = BytesIO(b"abc")
    response.status = 206
    response.headers = Message()
    response.headers["Content-Type"] = "video/mp4"
    response.headers["Content-Length"] = "3"
    response.headers["Content-Range"] = extent
    client = SimpleNamespace(open=lambda *_: response)
    args = (
        client,
        {"url": "https://cdn.example.org/v"},
        str(tmp_path / "part0"),
        50,
        0,
        float("inf"),
        0,
        1,
    )
    if extent == "bytes 0-2/3":
        assert read_file(*args) == ("part0.mp4", 3)
    else:
        with pytest.raises(ServiceError):
            read_file(*args)
        assert not list(tmp_path.iterdir())


def piece(body, start, end, size, tag="same"):
    response = BytesIO(body)
    response.status = 206
    response.headers = Message()
    response.headers["Content-Type"] = "video/mp4"
    response.headers["Content-Length"] = str(end - start + 1)
    response.headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    response.headers["ETag"] = tag
    return response


class RangeClient:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def open(self, url, headers, *, continuation=False):
        self.calls.append((url, headers.get("Range"), continuation))
        return next(self.responses)


PRIMARY = "https://cdn.example.org/v"
BACKUP = "https://mirror.example.org/v"


def download(client, tmp_path, backups=(), limit=50):
    fmt = {"url": PRIMARY, "_bili_backups": backups, "http_headers": {"Referer": BILI_ORIGIN}}
    return read_file(client, fmt, str(tmp_path / "part0"), limit, 0, float("inf"), 0, 1)


def test_bili_resumes_from_actual_bytes_and_requests_bounded_ranges(tmp_path, monkeypatch):
    monkeypatch.setattr(resolve, "BILI_CHUNK", 5)
    client = RangeClient(piece(b"ab", 0, 4, 9), piece(b"cdefg", 2, 6, 9), piece(b"hi", 7, 8, 9))
    assert download(client, tmp_path) == ("part0.mp4", 9)
    assert (tmp_path / "part0.mp4").read_bytes() == b"abcdefghi"
    assert client.calls == [
        (PRIMARY, "bytes=0-4", False),
        (PRIMARY, "bytes=2-6", True),
        (PRIMARY, "bytes=7-8", True),
    ]


def test_bili_changed_etag_restarts_whole_track_on_its_own_mirror(tmp_path):
    client = RangeClient(
        piece(b"xx", 0, 5, 6, "edge"),
        piece(b"cdef", 2, 5, 6, "origin"),
        piece(b"abcdef", 0, 5, 6, "mirror"),
    )
    assert download(client, tmp_path, [BACKUP]) == ("part0.mp4", 6)
    assert (tmp_path / "part0.mp4").read_bytes() == b"abcdef"
    assert client.calls[-1] == (BACKUP, f"bytes=0-{resolve.BILI_CHUNK - 1}", False)


def dated_piece(body, start, end, size, modified):
    response = piece(body, start, end, size)
    del response.headers["ETag"]
    response.headers["Last-Modified"] = modified
    return response


def drifting_dates():
    return (
        dated_piece(b"xxx", 0, 2, 6, "Thu, 17 Dec 2026 02:17:40 GMT"),
        dated_piece(b"yyy", 3, 5, 6, "Thu, 17 Dec 2026 00:30:22 GMT"),
    )


def full_response(body, length=6):
    response = BytesIO(body)
    response.status = 200
    response.headers = Message()
    response.headers["Content-Type"] = "video/mp4"
    response.headers["Content-Length"] = str(length)
    return response


def test_bili_date_drift_restarts_once_without_range(tmp_path, monkeypatch):
    monkeypatch.setattr(resolve, "BILI_CHUNK", 3)
    client = RangeClient(*drifting_dates(), full_response(b"abcdef"))
    assert download(client, tmp_path) == ("part0.mp4", 6)
    assert (tmp_path / "part0.mp4").read_bytes() == b"abcdef"
    assert client.calls == [
        (PRIMARY, "bytes=0-2", False),
        (PRIMARY, "bytes=3-5", True),
        (PRIMARY, None, False),
    ]


@pytest.mark.parametrize("failure", ["short", "different_size", "missing_size", "partial_range"])
def test_bili_date_drift_requires_one_complete_response(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(resolve, "BILI_CHUNK", 3)
    response = full_response(b"abcd")
    if failure == "different_size":
        response.headers.replace_header("Content-Length", "4")
    elif failure == "missing_size":
        del response.headers["Content-Length"]
    elif failure == "partial_range":
        response = piece(b"abcd", 0, 3, 6)
    client = RangeClient(*drifting_dates(), response)
    with pytest.raises(ServiceError) as err:
        download(client, tmp_path)
    assert err.value.error["code"] == "INCOMPLETE"
    assert len(client.calls) == 3
    assert not list(tmp_path.iterdir())


def test_bili_date_drift_short_restart_can_use_clean_mirror(tmp_path, monkeypatch):
    monkeypatch.setattr(resolve, "BILI_CHUNK", 3)
    client = RangeClient(
        *drifting_dates(), full_response(b"abcd"), piece(b"123", 0, 2, 6), piece(b"456", 3, 5, 6)
    )
    assert download(client, tmp_path, [BACKUP]) == ("part0.mp4", 6)
    assert client.calls[-2] == (BACKUP, "bytes=0-2", False)
    assert (tmp_path / "part0.mp4").read_bytes() == b"123456"


@pytest.mark.parametrize("reason", ["offset", "size", "tag", "ignored"])
def test_bili_rejects_inconsistent_continuation(tmp_path, reason):
    next_part = piece(b"cdef", 2, 5, 6)
    if reason == "offset":
        next_part = piece(b"bcdef", 1, 5, 6)
    elif reason == "size":
        next_part = piece(b"cdef", 2, 5, 7)
    elif reason == "tag":
        next_part.headers.replace_header("ETag", "other")
    else:
        next_part.status = 200
    client = RangeClient(piece(b"ab", 0, 5, 6), next_part)
    with pytest.raises(ServiceError) as err:
        download(client, tmp_path)
    assert err.value.error["code"] == "INCOMPLETE"
    assert not list(tmp_path.iterdir())


def test_bili_empty_replies_have_finite_retry_budget(tmp_path):
    client = RangeClient(*(piece(b"", 0, 5, 6) for _ in range(3)))
    with pytest.raises(ServiceError) as err:
        download(client, tmp_path)
    assert err.value.error["code"] == "INCOMPLETE"
    assert len(client.calls) == 3
    assert not list(tmp_path.iterdir())


def test_bili_checks_whole_size_before_continuing_or_switching_mirrors(tmp_path, monkeypatch):
    monkeypatch.setattr(resolve, "BILI_CHUNK", 2)
    client = RangeClient(piece(b"ab", 0, 1, 6))
    with pytest.raises(ServiceError) as err:
        download(client, tmp_path, [BACKUP], limit=4)
    assert err.value.error["code"] == "CACHE_FULL"
    assert len(client.calls) == 1
    assert not list(tmp_path.iterdir())


def test_network_requires_separate_consent(tmp_path):
    svc = SessionService(tmp_path, start_worker=False)
    try:
        with pytest.raises(ServiceError) as e:
            fetch(svc, "https://example.org/movie.mp4", True)
        assert e.value.error["code"] == "NETWORK_DISABLED"
        with pytest.raises(ServiceError) as e:
            fetch(svc, "https://example.org/movie.mp4", False, once=True)
        assert e.value.error["code"] == "CONSENT_REQUIRED"
        assert svc.settings.network == "local_only"
        assert not svc.web_tasks and not svc.store.assets()
    finally:
        svc.close()
