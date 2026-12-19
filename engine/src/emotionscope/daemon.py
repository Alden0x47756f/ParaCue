"""The local daemon exits with its GUI owner, or after CLI-only work has finished."""

from __future__ import annotations

import hashlib
import threading
import time
import traceback
from pathlib import Path

import win32api
import win32event

from .bridge import Server, restricted
from .settings import DATA
from .service import SessionService
from .commands import Commands


def serve():
    DATA.mkdir(parents=True, exist_ok=True)
    mutex_name = "Local\\EmotionScope." + hashlib.sha256(str(DATA).casefold().encode()).hexdigest()[:24]
    handle = win32event.CreateMutex(restricted(), True, mutex_name)
    if win32api.GetLastError() == 183:
        handle.Close()
        return
    svc = None
    dispatcher = None
    server = None
    try:
        from .audio.models import preload_runtime

        try:
            preload_runtime()
        except (OSError, RuntimeError):
            pass
        svc = SessionService()
        dispatcher = Commands(svc)
        server = Server(dispatcher)
        listener = threading.Thread(target=server.serve, name="user-pipe", daemon=True)
        listener.start()
        if not server.ready.wait(4):
            raise RuntimeError("pipe unavailable")
        while listener.is_alive():
            if dispatcher.exit.wait(0.35):
                time.sleep(0.08)
                break
            if dispatcher.owner:
                if not dispatcher.owner.is_running():
                    break
            elif not svc.jobs and time.monotonic() - server.last_call > 45:
                break
            if (
                dispatcher.http
                and dispatcher.http.server
                and not any(t.expires > time.time() for t in dispatcher.http.tokens.items.values())
            ):
                dispatcher.http.stop()
    except Exception as exc:
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        (DATA / "startup.log").write_text(
            f"{type(exc).__name__} {Path(frame.filename).name}@{frame.lineno}", encoding="utf8"
        )
        raise
    finally:
        if server:
            server.stop()
        if dispatcher:
            dispatcher.close()
        if svc:
            svc.close()
        win32event.ReleaseMutex(handle)
        handle.Close()
