"""Import Android ZIP/JSONL into an independent PC Store, or export that store to JSONL."""

import json
import time
import zipfile
from argparse import ArgumentParser
from contextlib import closing, contextmanager
from pathlib import Path

from emotionscope.contracts import Query, Retention, SignalEvent
from emotionscope.core.events import Draft
from emotionscope.export import lines
from emotionscope.storage.store import Store


@contextmanager
def records(src):
    if zipfile.is_zipfile(src):
        with zipfile.ZipFile(src) as archive, archive.open("events.jsonl") as stream:
            yield stream
    else:
        with src.open("rb") as stream:
            yield stream


def read(src):
    sid = None
    with records(src) as stream:
        while raw := stream.readline(1048577):
            if len(raw) > 1048576:
                raise ValueError("Record too large")
            event = SignalEvent.model_validate_json(raw)
            if sid is None:
                sid = event.session_id
            if event.session_id != sid:
                raise ValueError("Multiple sessions")
            yield event


def load(src, root):
    if root.exists():
        raise FileExistsError("Use a new destination for the independent history")
    end = count = 0
    topics = set()
    for row in read(src):
        end = max(end, row.end_ms)
        topics.add(row.topic)
        count += 1
        sid = row.session_id
    if count == 0:
        raise ValueError("No events")
    policy = Retention(signals=True, mesh=True, transcript=True)
    with closing(Store(root)) as store:
        store.create(
            {
                "id": sid,
                "created_ms": int(time.time() * 1000),
                "watermark_seq": 0,
                "modules": sorted(topics),
                "duration_ms": end,
                "status": "completed",
                "request": {"retention": policy.model_dump()},
                "backend": {},
            }
        )
        seg = None
        batch = []
        for e in read(src):
            if batch and (len(batch) >= 400 or e.segment_id != seg):
                store.append(sid, batch, seg, policy)
                batch = []
            seg = e.segment_id
            batch.append(
                Draft(
                    e.topic,
                    e.start_ms,
                    e.data,
                    e.end_ms,
                    e.track_id,
                    e.source,
                    e.quality,
                    e.status,
                    e.reason,
                    e.event_id,
                    e.rev,
                )
            )
        if batch:
            store.append(sid, batch, seg, policy, checkpoint=True)
        print(sid, store.session(sid)["watermark_seq"])
    (root / "android-session.json").write_text(json.dumps({"id": sid}), encoding="utf8")


def save(root, dest):
    sid = json.loads((root / "android-session.json").read_text(encoding="utf8"))["id"]
    with closing(Store(root)) as store, dest.open("x", encoding="utf8") as out:
        for line in lines(store, sid, Query(limit=1000), "jsonl"):
            SignalEvent.model_validate_json(line)
            out.write(line)


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("import", "export"))
    p.add_argument("source", type=Path)
    p.add_argument("target", type=Path)
    args = p.parse_args()
    (load if args.mode == "import" else save)(args.source, args.target)
