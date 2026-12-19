"""Exercise the real cloud worker against loopback only, using disposable profiles and evidence."""

import base64
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from emotionscope.cloud_transport import endpoint
from emotionscope.commands import Commands
from emotionscope.contracts import Retention, ServiceError
from emotionscope.core.events import Draft
from emotionscope.research import parse_research
from emotionscope.review import INSTRUCTION, parse_review
from emotionscope.settings import Settings
from emotionscope.storage.store import Store

KEY = "synthetic-key-for-loopback-only"
SID = "private-session"
REVIEW = {
    "action": "review",
    "ticket": "task",
    "consent": True,
    "id": SID,
    "segment": 1,
    "from_ms": 1000,
    "to_ms": 12950,
}


@pytest.fixture
def commands(tmp_path):
    svc = SimpleNamespace(
        root=tmp_path,
        store=Store(tmp_path),
        settings=Settings(gpu_batch=1),
        web_tasks={},
        transcodes={},
    )
    dispatcher = Commands(svc)
    try:
        yield dispatcher
    finally:
        dispatcher.close()
        svc.store.close()


@contextmanager
def rejects(code):
    with pytest.raises(ServiceError) as exc:
        yield
    assert exc.value.error["code"] == code
    assert KEY not in str(exc.value.error)


@pytest.fixture
def api():
    stub = SimpleNamespace(
        calls=[], status=200, entered=threading.Event(), release=threading.Event(), answer="OK"
    )
    stub.release.set()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            stub.calls.append((self.path, self.headers, body))
            stub.entered.set()
            stub.release.wait(10)
            if stub.status != 200:
                reply = {"error": "do not display " + KEY}
            elif self.path.endswith("/messages"):
                reply = {"content": [{"type": "thinking"}, {"type": "text", "text": stub.answer}]}
            elif self.path.endswith("/responses"):
                block = {"type": "output_text", "text": stub.answer}
                reply = {"output": [{"type": "reasoning"}, {"type": "message", "content": [block]}]}
            else:
                reply = {"choices": [{"message": {"content": stub.answer}}]}
            try:
                self.send_response(stub.status)
                if stub.status == 307:
                    self.send_header("Location", stub.base + "/redirected")
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())
            except ConnectionError:
                pass  # The cancellation test kills its transport before the response.

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        stub.base = f"http://127.0.0.1:{server.server_port}"
        stub.profile = {"protocol": "openai", "base_url": stub.base, "model": "fixture"}
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            yield stub
        finally:
            stub.release.set()
            server.shutdown()
            worker.join()


def speech(start, end, text, rev=1, final=True):
    data = {"text": text, "speaker_id": "s1", "language": "zh", "final": final}
    return Draft("speech.text", start, data, end, "a1", rev=rev)


def seed(store):
    store.create(
        {
            "id": SID,
            "created_ms": 0,
            "name": "private.mp4",
            "path": "X:/private/movie.mp4",
            "request": {"retention": Retention().model_dump()},
        }
    )
    store.rename_speaker(SID, "s1", "手工姓名")
    store.append(SID, [speech(1100, 1800, "其他片段")], 0, Retention())
    rows = [
        speech(900, 1500, "左边界外"),
        speech(1200, 1800, "旧修订"),
        speech(1200, 1800, "保留的台词", rev=2),
        speech(1900, 2100, "临时结果", final=False),
        speech(12000, 13000, "右边界外"),
        Draft("face.expression", 1000, {"top": "happy", "scores": {"happy": 1}}, track="f2"),
        Draft("face.expression", 1150, track="f3", status="unavailable", reason="lost"),
        Draft("face.mesh", 1400, {"layout": "private", "points": [(0.3, 0.5, 0.7)]}, track="f2"),
        Draft("user.marker", 1500, {"label": "私有笔记"}),
        Draft("audio.prosody", 1600, {"f0_hz": 140, "rms_dbfs": -20, "pause_ms": 0}),
        Draft("audio.prosody", 1700, {"f0_hz": 160, "rms_dbfs": -10, "pause_ms": 0}),
        Draft(
            "audio.expression",
            11000,
            {"label": "neutral", "speaker_id": "s1", "score": None, "events": []},
            12950,
        ),
        Draft("face.expression", 12950, {"top": "sad", "scores": {"sad": 1}}, track="f1"),
    ]
    store.append(SID, rows, 1, Retention())


@pytest.mark.parametrize(
    "protocol,suffix,path",
    [
        ("openai", "", "/v1/chat/completions"),
        ("responses", "/gateway/v1/", "/gateway/v1/responses"),
        ("anthropic", "/v1/messages", "/v1/messages"),
    ],
)
def test_worker_sends_only_selected_latest_evidence(commands, api, protocol, suffix, path):
    seed(commands.svc.store)
    profile = {"protocol": protocol, "model": "fixture", "base_url": (api.base + suffix).rstrip("/")}
    commands.call("cloud", {"action": "save", "profile": {**profile, "key": KEY}}, admin=True)
    api.answer = json.dumps(
        {
            "summary": "摘要",
            "moments": [
                {"id": 3, "observation": "后段", "from_ms": -1, "to_ms": 999999},
                {"id": 2, "observation": "空段"},
                {"id": 1, "observation": "前段", "interpretation": "推断"},
            ],
        }
    )
    result = commands.call("cloud", {**REVIEW, "profile": profile}, admin=True)
    assert result == {
        "summary": "摘要",
        "speech_count": 1,
        "moments": [
            {"from_ms": 1000, "to_ms": 6000, "observation": "前段", "interpretation": "推断"},
            {"from_ms": 11000, "to_ms": 12950, "observation": "后段", "interpretation": ""},
        ],
    }
    [(route, headers, body)] = api.calls
    assert route == path
    assert headers.get_content_type() == "application/json"
    assert body.pop("model") == profile["model"]
    if protocol == "anthropic":
        assert headers["x-api-key"] == KEY and headers["anthropic-version"] == "2023-06-01"
        assert "Authorization" not in headers
        assert body.pop("system") == INSTRUCTION and body.pop("max_tokens") > 0
    else:
        assert headers["Authorization"] == "Bearer " + KEY and "x-api-key" not in headers
    if protocol == "responses":
        assert body.pop("instructions") == INSTRUCTION and body.pop("store") is False
        text = body.pop("input")
    else:
        messages = body.pop("messages")
        if protocol == "openai":
            assert messages.pop(0) == {"role": "system", "content": INSTRUCTION}
        [user] = messages
        text = user.pop("content")
        assert user == {"role": "user"}
    assert body == {}
    # Compare the entire body so paths, manual names, meshes and other metadata cannot sneak in.
    assert json.loads(text) == [
        {
            "id": 1,
            "from_ms": 1000,
            "to_ms": 6000,
            "pitch_hz": 150,
            "dbfs": -15,
            "faces": {"f2": {"top": "happy"}},
            "speech": [{"from_ms": 1200, "to_ms": 1800, "speaker": "s1", "text": "保留的台词"}],
        },
        {
            "id": 3,
            "from_ms": 11000,
            "to_ms": 12950,
            "voice": [{"from_ms": 11000, "to_ms": 12950, "speaker": "s1", "label": "neutral"}],
        },
    ]


def test_saved_profiles_are_private_and_keys_bound_to_protocol_and_address(commands, api, tmp_path):
    call = commands.cloud.call
    assert call({"action": "save", "profile": {**api.profile, "key": KEY}})
    path = tmp_path / "cloud.dat"
    assert KEY.encode() not in path.read_bytes()
    assert KEY.encode() not in base64.b64decode(json.loads(path.read_bytes())["sealed"])
    assert call({"action": "profiles"}) == {"active": "openai", "profiles": {"openai": api.profile}}
    assert KEY not in str(commands.call("settings", {}, admin=True))
    for changes in (
        {"base_url": "https://example.org"},
        {"protocol": "responses", "base_url": "https://example.org"},
    ):
        with rejects("KEY"):
            call({"action": "save", "profile": {**api.profile, **changes}})
    assert not api.calls
    for changes in ({"base_url": api.base + "/other"}, {"protocol": "responses"}):
        assert call(
            {
                "action": "test",
                "ticket": "change",
                "consent": True,
                "profile": {**api.profile, **changes},
            }
        )
        assert "Authorization" not in api.calls.pop()[1]
    assert call({"action": "test", "ticket": "check", "consent": True, "profile": api.profile})
    [(_, headers, body)] = api.calls
    assert headers["Authorization"] == "Bearer " + KEY
    assert body["messages"][-1]["content"] == "Reply OK."
    assert call({"action": "remove", "protocol": "openai"})
    assert not path.exists()


def test_cloud_rejects_cli_no_consent_stale_target_and_invalid_selections(commands, api):
    seed(commands.svc.store)
    call = commands.cloud.call
    for action in ("profiles", "save", "review", "test", "reset", "remove", "cancel"):
        with rejects("FORBIDDEN"):
            commands.call("cloud", {**REVIEW, "action": action}, admin=False)
    call({"action": "save", "profile": {**api.profile, "key": KEY}})
    request = {**REVIEW, "profile": api.profile}
    for action in ("review", "test"):
        for consent in (False, None, 1):
            with rejects("CONSENT"):
                call({**request, "action": action, "consent": consent})
    with rejects("PROFILE"):
        call({**request, "profile": {**api.profile, "model": "stale"}})
    for changes in ({"segment": -1}, {"from_ms": True}, {"to_ms": 1000}, {"to_ms": 601001}):
        with rejects("RANGE"):
            call({**request, **changes})
    with rejects("EMPTY"):
        call({**request, "segment": 9})
    assert not api.calls


@pytest.mark.parametrize("status", [307, 401, 429, 504])
def test_service_errors_do_not_forward_redirects_or_error_payloads(commands, api, status):
    api.status = status
    with rejects("CLOUD"):
        commands.cloud.call(
            {
                "action": "test",
                "consent": True,
                "ticket": "test",
                "profile": {**api.profile, "key": KEY},
            }
        )
    assert len(api.calls) == 1


def test_cancel_only_matching_inflight_request_and_retry(commands, api):
    call = commands.cloud.call
    args = {
        "action": "test",
        "ticket": "pending",
        "consent": True,
        "profile": {**api.profile, "key": KEY},
    }
    api.release.clear()
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(call, args)
        try:
            assert api.entered.wait(5)
            call({"action": "cancel", "ticket": "other"})
            with rejects("BUSY"):
                call({**args, "ticket": "second"})
            call({"action": "cancel", "ticket": "pending"})
            with rejects("CANCELLED"):
                task.result(timeout=5)
        finally:
            api.release.set()
    assert call({**args, "ticket": "again"})


def test_hung_worker_is_reaped_without_leaking_key_and_retry_is_possible(commands, api):
    args = {
        "action": "test",
        "ticket": "timeout",
        "consent": True,
        "profile": {**api.profile, "key": KEY},
    }
    with patch("emotionscope.cloud.subprocess.Popen") as spawn:
        child = spawn.return_value.__enter__.return_value
        child.communicate.side_effect = [TimeoutExpired("worker", 90), (b"", None)]
        with rejects("TIMEOUT"):
            commands.cloud.call(args)
        assert KEY not in str(spawn.call_args)
        child.kill.assert_called_once()
        child.communicate.assert_called_with()
    assert commands.cloud.call({**args, "ticket": "retry"})
    assert len(api.calls) == 1


def test_empty_selection_is_valid_but_malformed_replies_are_not():
    points = [{"id": 1, "from_ms": 0, "to_ms": 5000}]
    for summary in ("", "没有变化"):
        assert parse_review(json.dumps({"summary": summary, "moments": []}), points) == {
            "summary": "",
            "moments": [],
        }
    for payload in ({}, {"summary": ""}, {"summary": "", "moments": None}, {"moments": []}):
        with rejects("FORMAT"):
            parse_review(json.dumps(payload), points)


@pytest.mark.parametrize("value", [True, 2, "1"])
def test_reply_must_reference_a_valid_integer_evidence_id(value):
    text = json.dumps({"summary": "摘要", "moments": [{"id": value, "observation": "未知证据"}]})
    with rejects("FORMAT"):
        parse_review(text, [{"id": 1, "from_ms": 0, "to_ms": 5000}])


def test_invalid_endpoints_are_rejected_before_connecting():
    for address in (
        "http://example.org",
        "https://example.org/v1/messages",
        "https://example.org/?key=x",
    ):
        with pytest.raises(ValueError):
            endpoint("openai", address)


@pytest.mark.parametrize("protocol", ["openai", "responses", "anthropic"])
def test_named_profiles_separate_credentials_and_support_no_key_loopback(commands, api, protocol):
    call = commands.cloud.call
    first = {**api.profile, "protocol": protocol, "slot": "custom-" + "a" * 36, "label": "A"}
    second = {**first, "slot": "custom-" + "b" * 36, "label": "B"}
    assert call({"action": "save", "profile": {**first, "key": KEY}})
    assert call({"action": "save", "profile": {**second, "model": "second"}})
    profiles = call({"action": "profiles"})
    assert len(profiles["profiles"]) == 2 and KEY not in str(profiles)
    assert profiles["profiles"][second["slot"]]["anonymous"]
    assert call({"action": "test", "profile": second, "ticket": "b", "consent": True})
    headers = api.calls[-1][1]
    assert "Authorization" not in headers and "x-api-key" not in headers
    assert call({"action": "test", "profile": first, "ticket": "a", "consent": True})
    assert KEY in str(api.calls[-1][1])
    assert call({"action": "save", "profile": {**first, "clear_key": True}})
    assert call({"action": "test", "profile": first, "ticket": "a2", "consent": True})
    assert KEY not in str(api.calls[-1][1])
    with rejects("KEY"):
        call({"action": "save", "profile": {**second, "base_url": "https://example.org"}})
    assert call({"action": "remove", "slot": first["slot"]})
    assert call({"action": "profiles"})["active"] == second["slot"]


def test_local_research_uses_final_utterances_and_one_face(commands, api):
    store = commands.svc.store
    seed(store)
    call = commands.cloud.call
    store.append(
        SID,
        [
            Draft("face.expression", 1540, {"top": "happy", "scores": {"happy": 1}}, track="f2"),
            Draft("face.expression", 1540, {"top": "neutral", "scores": {"neutral": 1}}, track="f3"),
            Draft("audio.prosody", 1800, {"f0_hz": 999, "rms_dbfs": -2, "pause_ms": 0}),
            Draft(
                "system.quality",
                1550,
                {
                    "module": "scene",
                    "effective_hz": 0,
                    "lag_ms": 0,
                    "dropped": 0,
                    "reason": "scene_cut",
                },
                status="gap",
                reason="scene_cut",
            ),
        ],
        1,
        Retention(),
    )
    data = {**REVIEW, "consent": False}
    for action in ("research_lines", "research_preview", "research"):
        with rejects("FORBIDDEN"):
            commands.call("cloud", {**data, "action": action}, admin=False)
    [row] = call({**data, "action": "research_lines"})
    assert row["text"] == "保留的台词"
    choice = {
        "answer": row["ref"],
        "corrected": "核对后的台词",
        "face": "f2",
        "linked": True,
        "sources": [
            {"source": "记录 1", "text": "说明", "relation": "support"},
            {"source": "记录 2", "text": "更正", "relation": "conflict"},
        ],
    }
    args = {**data, "action": "research_preview", "choice": choice}
    local = call(args)
    assert local["verdict"] == "支持与冲突并存"
    assert "intent" not in local
    windows = local["data"]["windows"]
    assert windows["during"]["expressions"] == {"happy": 1}
    assert windows["during"]["pitch_hz"] == 150 and windows["after"]["pitch_hz"] == 999
    assert windows["during"]["flags"] == ["scene_cut"]
    assert windows["before"]["from_ms"] == 1000 and windows["after"]["to_ms"] == 4800
    assert local["data"]["linked"]
    assert not call({**args, "choice": {"answer": row["ref"]}})["data"]["face"]
    for change in [{"speaker": "unknown"}, {"face": "f99"}, {"answer": "x"}, {"prior": row["ref"]}]:
        with pytest.raises(ServiceError):
            call({**args, "choice": {**choice, **change}})
    assert not api.calls
    call({"action": "save", "profile": api.profile})
    saved = call({"action": "profiles"})["profiles"]["openai"]
    args.update(action="research", stamp=local["stamp"], profile=saved)
    with rejects("CONSENT"):
        call(args)
    args["consent"] = True
    with rejects("STALE"):
        call({**args, "choice": {**choice, "corrected": "另一段"}})
    assert not api.calls
    api.answer = json.dumps(
        {
            "statements": [
                {"quote": "核对后", "action": "示例", "probability": 100},
                {"quote": "伪造", "action": "不能返回"},
            ],
            "checks": [
                {"refs": ["A", "E2"], "alternative": "时间不一致", "question": "哪一天？"},
                {"refs": ["A", "E9"], "alternative": "不存在", "question": "不可用"},
            ],
            "verdict": "模型不应修改记录",
        }
    )
    result = call(args)
    assert len(result["statements"]) == len(result["checks"]) == 1
    assert "verdict" not in result and "probability" not in str(result)
    payload = api.calls[-1][2]["messages"][-1]["content"]
    assert json.loads(payload) == local["data"]
    for forbidden in ["face.mesh", "private", "手工姓名", "私有笔记", "临时结果", "边界外", "旧修订"]:
        assert forbidden not in payload
    store.append(SID, [speech(1200, 1800, "更新后的台词", rev=3)], 1, Retention())
    with rejects("STALE"):
        call(args)
    assert len(api.calls) == 1


def test_research_checks_quotations_and_unknown_speakers(commands):

    store = commands.svc.store
    seed(store)
    call = commands.cloud.call
    store.append(
        SID,
        [Draft("speech.text", 1830, {"text": "并非如此", "language": "zh", "final": True}, 2200, "a1")],
        1,
        Retention(),
    )
    prior, answer = call({**REVIEW, "action": "research_lines"})
    args = {
        **REVIEW,
        "action": "research_preview",
        "choice": {"answer": answer["ref"], "prior": prior["ref"]},
    }
    preview = call(args)
    assert preview["data"]["interval_ms"] == 30
    assert preview["verdict"] == "暂无法核实" and preview["warnings"]
    assert preview["data"]["records"]["A"]["speaker"] is None
    assert preview["data"]["records"]["P"]["text"] == prior["text"]
    reply = {
        "statements": [{"quote": "并非", "action": "否认"}],
        "checks": [
            {"refs": ["A", "P"], "alternative": "可能指向不同事件", "question": "在说同一件事吗？"}
        ],
    }
    good = json.dumps(reply, ensure_ascii=False)
    bad = good.replace("可能指向不同事件", '提及"不同"事件')
    assert parse_research(bad, preview["data"])["normalized"]
    opinion = parse_research(good.replace("否认", "此人在说谎"), preview["data"])
    assert opinion["statements"][0]["action"] == "此人在说谎"
    for text in (
        good.replace("并非", "虚构"),
        good.replace('"P"', '"E1"'),
        "non-json",
    ):
        with rejects("FORMAT"):
            parse_research(text, preview["data"])
    with rejects("RANGE"):
        call({**args, "to_ms": 601001})
    with rejects("EMPTY"):
        call({**args, "to_ms": 1199})


def test_first_statement_accepts_a_question_without_fabricating_a_prior(commands):
    seed(commands.svc.store)
    call = commands.cloud.call
    first = call({**REVIEW, "action": "research_lines"})[0]
    args = {**REVIEW, "action": "research_preview"}
    choice = {"answer": first["ref"], "probes": False, "question": "  有哪些遗漏？  "}
    data = call({**args, "choice": choice})["data"]
    assert data["question"] == "有哪些遗漏？" and "P" not in data["records"]
    assert "question" not in call({**args, "choice": {**choice, "question": " "}})["data"]
    with rejects("STUDY"):
        call({**args, "choice": {**choice, "question": "问" * 1201}})


def test_study_prompt_and_full_transcript_require_preview_consent_and_matching_stamp(
    commands, monkeypatch
):
    from emotionscope import research

    store = commands.svc.store
    cloud = commands.cloud
    seed(store)
    store.append(SID, [speech(2000, 2600, "补充问题"), speech(2700, 3200, "后续回答")], 1, Retention())
    profile = {"model": "fixture", "protocol": "openai", "base_url": "https://example.invalid"}
    monkeypatch.setattr(cloud, "_load", lambda: {"active": "test", "profiles": {"test": profile}})
    calls = []

    def capture(_, prompt, payload):
        calls.append((prompt, json.loads(payload)))
        return json.dumps({"finding": {"reason": "更像是在隐瞒。", "scores": {"deception": 73}}})

    monkeypatch.setattr(cloud, "_send", capture)
    lines = cloud.call({**REVIEW, "action": "research_lines"})
    question = "这句回答是否回应了前文？"
    choice = {"answer": lines[1]["ref"], "prior": lines[0]["ref"], "question": question}
    args = {**REVIEW, "choice": choice, "profile": profile, "action": "research"}
    preview = cloud.call({**args, "action": "research_preview"})
    assert preview["version"] == "statement-6"
    with rejects("CONSENT"):
        cloud.call({**args, "stamp": preview["stamp"], "consent": False})
    with rejects("STALE"):
        cloud.call({**args, "stamp": "old"})
    with rejects("STALE"):
        cloud.call({**args, "stamp": preview["stamp"], "choice": {**choice, "question": "换个问题"}})
    assert calls == []
    result = cloud.call({**args, "stamp": preview["stamp"]})
    [(prompt, sent)] = calls
    assert prompt.startswith(research.INSTRUCTION)
    assert "优先级" not in prompt and "priority" not in prompt
    for keyword in (
        "心理行为分析",
        "微表情",
        "语音压力",
        "压力水平",
        "杜兴式微笑",
        "凝视稳定性",
        "心率",
        "欺骗指数",
        "不采用固定加权公式",
        "自主研判",
    ):
        assert keyword in prompt
    assert "spectral_ratio_db" in prompt
    assert sent == preview["data"]
    assert sent["question"] == question and question not in prompt
    assert "question 是用户手写的问题" in prompt
    assert list(sent["records"]) == ["P", "A", "C1"]
    assert sent["records"]["C1"]["text"] == "后续回答"
    assert result["finding"]["scores"] == {"deception": 73}
    monkeypatch.setattr(research, "INSTRUCTION", research.INSTRUCTION + "\n重新编辑")
    with rejects("STALE"):
        cloud.call({**args, "stamp": preview["stamp"]})
    assert len(calls) == 1


def test_local_cli_returns_only_opaque_session_and_asset_ids(commands):
    store = commands.svc.store
    seed(store)
    store.update(
        SID,
        modules=["face.expression", "body.action"],
        asset_id="a_test",
        backend={"body": {"backend": "cpu"}},
    )
    for info in (
        commands.call("sessions", {}, admin=False)[0],
        commands.call("status", {"id": SID}, admin=False),
    ):
        assert (info["id"], info["asset_id"]) == (SID, "a_test")
        assert not {"name", "path", "request"} & info.keys()
        assert "body.action" not in info["modules"] and "body" not in info["backend"]


def test_statement_evidence_matches_corrected_words_without_filtering_opinion():
    records = {
        "P": {"text": "你六点离开的吗？", "from_ms": 0},
        "A": {"text": "六点离开。", "corrected": "没有，七点离开。", "from_ms": 200},
        "C1": {"text": "谁送你回去的？", "from_ms": 900},
        "E1": {"text": "六点签退。"},
    }

    def assess(kind, refs, reason="签退和离开相差一小时。"):
        raw = {
            "finding": {
                "kind": kind,
                "reason": reason,
                "evidence": [{"ref": k, "quote": v} for k, v in refs],
            },
            "checks": [
                {"refs": ["A"], "alternative": "签退后还留在现场。", "question": "签退后做了什么？"}
            ],
        }
        return parse_research(json.dumps(raw), {"records": records})

    answer, source = ("A", "七点离开"), ("E1", "六点签退")
    valid = assess("conflict", [answer, source])
    assert valid["finding"]["evidence"][0]["quote"] == records["A"]["corrected"]
    assert len(valid["checks"]) == 1
    assert len(assess("nonclaim", [answer])["checks"]) == 1
    assert assess("evasive", [answer, ("P", "六点离开")])["finding"]["kind"] == "evasive"
    assert assess("open", [answer], "需要核对 15% 的佣金。")["finding"]["kind"] == "open"
    for kind, refs in (
        ("support", [answer]),
        ("conflict", [answer, answer]),
        ("support", [source]),
        ("evasive", [answer, ("C1", "谁送你回去的")]),
        ("evasive", [answer, source]),
        ("liar", [answer]),
        ("策略性隐瞒", []),
    ):
        assert assess(kind, refs)["finding"]["kind"] == kind
    for kind, refs in (
        ("open", [("A", "六点离开。")]),
        ("open", [("A", "虚构引文")]),
        ("conflict", [answer, ("E3", "不存在")]),
    ):
        with rejects("FORMAT"):
            assess(kind, refs)
    opinion = "我怀疑他是在撒谎或故意误导，欺骗指数 80。"
    assert assess("open", [answer], opinion)["finding"]["reason"] == opinion
