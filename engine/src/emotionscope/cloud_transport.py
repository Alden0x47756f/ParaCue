"""One outbound request in a disposable process. No SDK, redirects, cookies or request logs."""

from __future__ import annotations

import http.client
import json
import re
import ssl
import sys
from urllib.parse import urlsplit

ROUTES = {"openai": "/chat/completions", "responses": "/responses", "anthropic": "/messages"}
MAX_RESPONSE = 2 * 1024**2


def is_local(address):
    return urlsplit(address).hostname in ("localhost", "127.0.0.1", "::1")


def endpoint(protocol, address):
    """Accept an API root, a versioned base, or the full operation URL."""
    if protocol not in ROUTES or not isinstance(address, str) or not address.isascii():
        raise ValueError
    if not 1 <= len(address) <= 1024 or re.search(r"[\x00-\x20\\?#\x7f]", address):
        raise ValueError
    parsed = urlsplit(address)
    if not parsed.hostname or parsed.username is not None or parsed.port == 0:
        raise ValueError
    loopback = is_local(address)
    if parsed.scheme != "https" and not (loopback and parsed.scheme == "http"):
        raise ValueError
    if "%" in parsed.netloc or any(x in (".", "..") for x in parsed.path.split("/")):
        raise ValueError
    route = ROUTES[protocol]
    path = parsed.path.rstrip("/") or "/v1"
    if path.endswith(tuple(ROUTES.values())) and not path.endswith(route):
        raise ValueError
    return parsed._replace(path=path if path.endswith(route) else path + route).geturl()


def encode(profile, instruction, text):
    protocol = profile["protocol"]
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    body = {"model": profile["model"]}
    message = {"role": "user", "content": text}
    if protocol == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
        if profile["key"]:
            headers["x-api-key"] = profile["key"]
        body.update(system=instruction, messages=[message], max_tokens=2500)
    else:
        if profile["key"]:
            headers["Authorization"] = "Bearer " + profile["key"]
        if protocol == "responses":
            body.update(instructions=instruction, input=text, store=False)
        else:
            body.update(messages=[{"role": "system", "content": instruction}, message])
    return headers, json.dumps(body, ensure_ascii=False).encode("utf8")


def decode(protocol, result):
    if protocol == "openai":
        text = result["choices"][0]["message"]["content"]
    else:
        blocks = (
            result["content"]
            if protocol == "anthropic"
            else [
                block
                for message in result["output"]
                if message.get("type") == "message"
                for block in message["content"]
            ]
        )
        text = "".join(b["text"] for b in blocks if b.get("type") in ("text", "output_text"))
    if not isinstance(text, str) or not text.strip() or len(text) > 32000:
        raise ValueError
    return text.strip()


def request(profile, instruction, text):
    url = urlsplit(endpoint(profile["protocol"], profile["base_url"]))
    headers, body = encode(profile, instruction, text)
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = connection(url.hostname, url.port, timeout=70)
    try:
        conn.request("POST", url.path, body, headers)
        with conn.getresponse() as response:
            if response.status != 200:
                return {"error": response.status}
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ValueError
            return {"text": decode(profile["protocol"], json.loads(raw))}
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        data = json.loads(sys.stdin.buffer.read(256 * 1024))
        reply = request(**data)
    except TimeoutError:
        reply = {"error": 504}
    except ssl.SSLError:
        reply = {"error": "TLS"}
    except (OSError, http.client.HTTPException):
        reply = {"error": "NETWORK"}
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, RecursionError):
        reply = {"error": "FORMAT"}
    print(json.dumps(reply, ensure_ascii=True), flush=True)
