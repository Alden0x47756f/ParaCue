"""Read the desktop's local conversation over HTTP using only Python's standard library."""

import argparse
import getpass
import http.client
import json
import os
import sys
from urllib.parse import quote, urlencode


def read(port, token, session, segment, limit):
    rows = []
    params = {"segment_id": segment, "limit": limit}
    endpoint = "/api/v1/sessions/" + quote(session, safe="") + "/turns?"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        while True:
            conn.request(
                "GET", endpoint + urlencode(params), headers={"Authorization": "Bearer " + token}
            )
            res = conn.getresponse()
            if res.status == 410:
                raise SystemExit("读取期间记录有更新，请重新读取。")
            if res.status != 200:
                raise SystemExit(f"读取失败（HTTP {res.status}），请检查端口、会话和临时授权。")
            result = json.loads(res.read())
            rows.extend(result["data"])
            cursor = result["meta"]["next_cursor"]
            if not cursor:
                return {"data": rows, "meta": result["meta"]}
            params["cursor"] = cursor
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="读取 EmotionScope 的本机对话。")
    parser.add_argument("--session", required=True)
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--segment", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100, help="每页条数")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    token = os.environ.get("EMOTIONSCOPE_TOKEN") or getpass.getpass("本机临时令牌 ")
    try:
        result = read(args.port, token, args.session, args.segment, args.limit)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise SystemExit("请先在桌面端的开发接口中启用本机 API。") from exc
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return
    by_id = {r["id"]: r for r in result["data"]}
    for row in result["data"]:
        prior = by_id.get(row["question_id"])
        if not prior:
            continue
        label = "问答" if row["pair_status"] == "confirmed" else "相邻发言"
        print(f"{prior['start_ms'] / 1000:.3f}–{row['end_ms'] / 1000:.3f} s  {label}")
        print(f"  {prior['speaker_id']}  {prior['text']}")
        print(f"  {row['speaker_id']}  {row['text']}")
        if row["latency_ms"] is not None:
            print(f"  间隔 {row['latency_ms']} ms")
        if row["overlap_ms"] is not None:
            print(f"  重叠 {row['overlap_ms']} ms")
        for key, value in row["metrics"].items():
            if "center" in value:
                print(
                    f"  {key}  {value['value']:.2f}  此前 {value['n']} 次中位数 {value['center']:.2f}"
                )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
