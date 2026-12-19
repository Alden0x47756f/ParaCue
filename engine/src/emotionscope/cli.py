from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .contracts import ServiceError


def parser():
    root = argparse.ArgumentParser(prog="emotionscope", description="EmotionScope 本机命令行")
    cmds = root.add_subparsers(dest="action", required=True)
    for name in (
        "capabilities",
        "sessions",
        "analyze",
        "batch",
        "status",
        "events",
        "turns",
        "snapshot",
        "watch",
        "export",
    ):
        p = cmds.add_parser(name)
        p.add_argument("--json", action="store_true")
        if name in ("events", "snapshot", "watch", "export", "status", "turns"):
            p.add_argument("--session", required=True)
        if name in ("events", "snapshot", "watch", "export"):
            p.add_argument("--topics")
        if name in ("events", "snapshot", "export", "watch"):
            p.add_argument("--track-id")
            p.add_argument("--segment-id", type=int)
        if name == "turns":
            p.add_argument("--segment-id", type=int, default=0)
        if name in ("events", "export", "turns"):
            p.add_argument("--from-ms", type=int, default=0)
            p.add_argument("--to-ms", type=int)
        if name == "sessions":
            p.add_argument("--limit", type=int, default=100)
            p.add_argument("--offset", type=int, default=0)
            p.add_argument("--status")
        if name == "snapshot":
            p.add_argument("--at-ms", type=int)
        if name in ("events", "turns"):
            p.add_argument("--limit", type=int, default=200)
            p.add_argument("--cursor")
        if name == "watch":
            p.add_argument("--after-seq", type=int, default=0)
            p.add_argument("--jsonl", action="store_true")
        if name in {"analyze", "batch"}:
            if name == "analyze":
                p.add_argument("--asset", required=True)
                p.add_argument("--mode", choices=["live", "batch"], default="batch")
            else:
                p.description = (
                    "按顺序处理素材，等待每项结束再提交下一项。需要读取、创建及对应的主题权限。"
                )
                source = p.add_mutually_exclusive_group(required=True)
                source.add_argument(
                    "--asset", "--assets", nargs="+", metavar="ID", help="已登记的素材 ID"
                )
                source.add_argument(
                    "--files", type=Path, nargs="+", metavar="PATH", help="已授权目录中的本机文件"
                )
                p.add_argument("--save-transcript", action="store_true", help="保留转写，需要转写权限")
                p.add_argument("--allow-spool", action="store_true", help="允许使用已下载的缓存素材")
            p.add_argument("--channels", required=True)
            p.add_argument("--modules", required=True)
            p.add_argument("--backend", choices=["auto", "mixed", "cpu"])
            p.add_argument("--subject", choices=["single", "multi"], default="single")
            p.add_argument(
                "--body-model",
                choices=["classic", "temporal", "temporal_filtered"],
                help="Method for body.action (requires --modules face.box,body.action)",
            )
        if name == "export":
            p.add_argument("--out", type=Path, required=True)
            p.add_argument("--format", choices=["jsonl", "csv"], default="jsonl")
    return root


def output(obj, fd=None):
    print(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
        file=fd or sys.stdout,
        flush=True,
    )


def analysis_request(args, asset_id):
    req = {
        "source": {"kind": "asset", "asset_id": asset_id},
        "mode": args.get("mode", "batch"),
        "subject": args["subject"],
        "channels": [s.strip() for s in args["channels"].split(",")],
        "modules": [s.strip() for s in args["modules"].split(",")],
    }
    if args.get("save_transcript") or args.get("allow_spool"):
        req["retention"] = {"transcript": args["save_transcript"], "allow_spool": args["allow_spool"]}
    for name in ("body_model", "backend"):
        if args[name]:
            req[name] = args[name]
    return req


def run_batch(call, args, quiet):
    results = []
    inputs = args["asset"] or args["files"]
    code = 0
    for index, item in enumerate(inputs, 1):
        row = {"index": index}
        results.append(row)
        try:
            # Submit just one item. A stopped CLI must never leave a backlog in the engine.
            path = {"path": str(item.absolute())} if args["files"] else {}
            req = analysis_request(args, "a_pending" if path else item)
            status = call("batch_item", request=req, **path)
            row["id"] = status["id"]
            if not quiet:
                output(dict(row, total=len(inputs), status=status["status"]), sys.stderr)
            while status["status"] not in {"completed", "cancelled", "failed"}:
                time.sleep(0.25)
                status = call("status", id=row["id"])
            row["status"] = status["status"]
            if status.get("error"):
                row["error"] = status["error"]
            if row["status"] != "completed":
                code = 5
        except ServiceError as exc:
            # A lost status reply leaves the current item's state unknown. Do not submit the next.
            row.update(status="unknown" if "id" in row else "failed", error=exc.error)
            code = exit_code(exc)
            if "id" in row or exc.status not in (404, 422):
                break
        except KeyboardInterrupt:
            row.update(status="interrupted")
            code = 130
            break
    output({"data": results, "remaining": len(inputs) - len(results)})
    return code


def exit_code(error):
    return {400: 2, 422: 2, 401: 3, 403: 3, 404: 4}.get(error.status, 5)


def main(argv=None):
    from .bridge import ensure, request

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf8")
    args = vars(parser().parse_args(argv))
    action = args.pop("action")
    quiet = args.pop("json")
    sid = args.pop("session", None)
    try:
        info = ensure()

        def call(method, **kw):
            return request(method, kw, info=info)

        if action == "batch":
            return run_batch(call, args, quiet)
        if action == "analyze":
            req = analysis_request(args, args["asset"])
            output({"data": call("create", request=req)})
        elif action in {"capabilities", "sessions", "status"}:
            output({"data": call(action, id=sid, **args)})
        else:
            if args.get("topics"):
                args["topics"] = args["topics"].split(",")
            args = {k: v for k, v in args.items() if v is not None}
            if action == "watch":
                args.pop("jsonl")
                if args["after_seq"] < 0:
                    raise ServiceError("INVALID_CURSOR", "序号不能为负数。")
                while True:
                    page = call("stream", id=sid, query=args)
                    for row in page["data"]:
                        output(row)
                    args["after_seq"] = page["meta"]["after_seq"]
                    if not page["meta"]["more"]:
                        status = call("status", id=sid)
                        if (
                            status["status"] in ("completed", "failed", "cancelled")
                            and args["after_seq"] >= status["watermark_seq"]
                        ):
                            break
                        time.sleep(0.15)
            elif action == "export":
                output(
                    {
                        "data": call(
                            "export",
                            id=sid,
                            format=args.pop("format"),
                            target=str(args.pop("out").absolute()),
                            query=args,
                        )
                    }
                )
            else:
                output(call(action, id=sid, query=args))
        return 0
    except ServiceError as e:
        output({"error": e.error}, sys.stderr)
        return exit_code(e)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        output(
            {
                "error": {
                    "code": "IPC_FAILURE",
                    "message": "无法连接本机引擎。",
                    "details": [{"reason": type(exc).__name__}],
                    "retryable": True,
                }
            },
            sys.stderr,
        )
        return 5


if __name__ == "__main__":
    sys.exit(main())
