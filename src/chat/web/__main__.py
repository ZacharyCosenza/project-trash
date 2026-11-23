"""Run the chat web service: python -m chat.web

Locally it listens on 127.0.0.1. On Fly (FLY_APP_NAME set) it listens on 0.0.0.0 and stops itself after
idle_shutdown_seconds with no request, open page or streaming answer; Fly starts it again on the next visit.
"""
import os
import threading
import time

import uvicorn

from ..graph import SETTINGS
from .app import STATE, app

WEB = SETTINGS["web"]


def _idle_watch(server):
    while not server.should_exit:
        time.sleep(WEB["check_seconds"])
        if STATE["streams"] == 0 and time.time() - STATE["last_seen"] > WEB["idle_shutdown_seconds"]:
            print("idle: stopping", flush=True)
            server.should_exit = True


def main():
    on_fly = bool(os.environ.get("FLY_APP_NAME"))
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0" if on_fly else "127.0.0.1", port=int(os.environ.get("PORT", WEB["port"])), log_level="info"))
    if on_fly:
        threading.Thread(target=_idle_watch, args=(server,), daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
