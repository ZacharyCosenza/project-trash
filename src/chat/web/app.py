"""The chat web service: a PIN-gated chat page that streams answers and logs every turn.

Routes:
  GET  /                  the chat page, or the PIN page until the browser has unlocked
  POST /api/unlock        checks the PIN (CHAT_PIN) and sets a signed cookie; pin_max_attempts wrong PINs lock that IP out for pin_lockout_hours
  POST /api/chat          streams one answer as NDJSON events (status, text, replace, visual, done, error)
  POST /api/reset         clears this browser's conversation and starts a new thread
  POST /api/heartbeat     keeps the machine awake while a page is open
  GET  /api/shapes        the district outlines the page's maps draw (unlocked browsers only)
  POST /api/admin/reload  bearer CRON_TOKEN; stops the app so its next start loads the new final layer
  GET  /healthz           health check

Each turn is written as one JSON file to <logs>/chat/<YYYY-MM-DD>/<thread>-<turn>.json (logs/ locally, the Tigris bucket on Fly).
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import fsspec
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import conf
from ..agent import ask_stream
from ..graph import META, PARAMS, SETTINGS, SHAPES

WEB = SETTINGS["web"]
STATIC = Path(__file__).resolve().parent / "static"
PIN = os.environ.get("CHAT_PIN") or str(PARAMS.get("chat_local", {}).get("pin", ""))
if not PIN:
    raise RuntimeError("set CHAT_PIN (a Fly secret), or chat_local.pin in conf/local/parameters_local.yml")
KEY = hashlib.sha256(f"trash-chat:{PIN}".encode()).digest()  # changing the PIN signs every browser out
CRON_TOKEN = os.environ.get("CRON_TOKEN", "")
LOGS = conf.logs_root()
SECURE = bool(os.environ.get("FLY_APP_NAME"))

THREADS = {}  # thread id -> {"history": [...], "turn": n}
STATE = {"last_seen": time.time(), "streams": 0}
STATE_LOCK = threading.Lock()
ATTEMPTS_PATH = f"{LOGS}/pin_attempts.json"
ATTEMPTS_LOCK = threading.Lock()


def _write_json(path, obj):
    if "://" not in path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    with fsspec.open(path, "w") as f:
        json.dump(obj, f, ensure_ascii=False, default=str)


def _load_attempts():
    try:
        with fsspec.open(ATTEMPTS_PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


ATTEMPTS = _load_attempts()  # hashed client IP -> times of its wrong PINs; kept in the logs folder so a restart doesn't reset them

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def touch(request: Request, call_next):
    STATE["last_seen"] = time.time()
    return await call_next(request)


def _sign(expiry):
    return hmac.new(KEY, str(expiry).encode(), hashlib.sha256).hexdigest()


def _unlocked(request):
    value = request.cookies.get("pin_ok", "")
    expiry, _, sig = value.partition(".")
    return expiry.isdigit() and int(expiry) > time.time() and hmac.compare_digest(sig, _sign(expiry))


def _thread_id(request):
    """This browser's conversation id (a new one if it has none, or the app restarted), and whether it is new."""
    thread_id = request.cookies.get("thread")
    if thread_id in THREADS:
        return thread_id, False
    thread_id = secrets.token_hex(8)
    THREADS[thread_id] = {"history": [], "turn": 0}
    return thread_id, True


def _write_log(record):
    """One JSON file per turn or reset, under logs/chat/<date>/."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    name = f"{record['thread_id']}-{record.get('turn', 0):03d}" + ("-reset" if record.get("event") == "reset" else "")
    _write_json(f"{LOGS}/chat/{day}/{name}.json", record)


def _client(request):
    """A hash of the visitor's IP. On Fly the proxy passes it in Fly-Client-IP; locally the socket address is the visitor."""
    ip = (request.headers.get("fly-client-ip") if SECURE else None) or request.client.host
    return hashlib.sha256(ip.encode()).hexdigest()[:16]


def _recent_failures(client):
    cutoff = time.time() - WEB["pin_lockout_hours"] * 3600
    return [t for t in ATTEMPTS.get(client, []) if t > cutoff]


@app.get("/")
def index(request: Request):
    return FileResponse(STATIC / ("index.html" if _unlocked(request) else "pin.html"))


@app.get("/healthz")
def healthz():
    return {"ok": True, "data_end": META["data_window"][1]}


@app.post("/api/unlock")
async def unlock(request: Request):
    body = await request.json()
    client = _client(request)
    with ATTEMPTS_LOCK:
        failures = _recent_failures(client)
        if len(failures) >= WEB["pin_max_attempts"]:
            return JSONResponse({"error": "locked", "attempts_left": 0, "lockout_hours": WEB["pin_lockout_hours"]}, status_code=429)
        if not hmac.compare_digest(str(body.get("pin", "")), PIN):
            ATTEMPTS[client] = failures + [time.time()]
            for other in list(ATTEMPTS):
                if not _recent_failures(other):
                    ATTEMPTS.pop(other)
            _write_json(ATTEMPTS_PATH, ATTEMPTS)
            left = WEB["pin_max_attempts"] - len(ATTEMPTS[client])
            print(f"pin: wrong attempt client={client} left={left}", flush=True)
            return JSONResponse({"error": "wrong PIN" if left else "locked", "attempts_left": left, "lockout_hours": WEB["pin_lockout_hours"]},
                                status_code=401 if left else 429)
        if ATTEMPTS.pop(client, None) is not None:
            _write_json(ATTEMPTS_PATH, ATTEMPTS)
    expiry = int(time.time()) + WEB["cookie_days"] * 86400
    response = JSONResponse({"ok": True})
    response.set_cookie("pin_ok", f"{expiry}.{_sign(expiry)}", max_age=WEB["cookie_days"] * 86400, httponly=True, secure=SECURE, samesite="lax")
    return response


@app.get("/api/shapes")
def shapes(request: Request):
    if not _unlocked(request):
        return JSONResponse({"error": "locked"}, status_code=401)
    return JSONResponse(SHAPES, headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/heartbeat")
def heartbeat(request: Request):
    return {"ok": _unlocked(request)}


@app.post("/api/reset")
def reset(request: Request):
    if not _unlocked(request):
        return JSONResponse({"error": "locked"}, status_code=401)
    old = request.cookies.get("thread")
    if old in THREADS:
        _write_log({"event": "reset", "thread_id": old, "turn": THREADS[old]["turn"], "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        THREADS.pop(old, None)
    thread_id = secrets.token_hex(8)
    THREADS[thread_id] = {"history": [], "turn": 0}
    response = JSONResponse({"ok": True})
    response.set_cookie("thread", thread_id, httponly=True, secure=SECURE, samesite="lax")
    return response


@app.post("/api/chat")
async def chat(request: Request):
    if not _unlocked(request):
        return JSONResponse({"error": "locked"}, status_code=401)
    question = str((await request.json()).get("message", "")).strip()[: WEB["max_question_chars"]]
    if not question:
        return JSONResponse({"error": "empty question"}, status_code=400)
    thread_id, new = _thread_id(request)
    thread = THREADS[thread_id]
    history = thread["history"][-2 * WEB["history_turns"]:]

    def events():
        with STATE_LOCK:
            STATE["streams"] += 1
        started = time.time()
        try:
            for event in ask_stream(question, history):
                if event["type"] == "done":
                    r = event["result"]
                    thread["turn"] += 1
                    thread["history"] += [{"role": "user", "content": question}, {"role": "assistant", "content": r["answer"]}]
                    seconds = round(time.time() - started, 1)
                    _write_log({"thread_id": thread_id, "turn": thread["turn"], "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "data_end": META["data_window"][1], "question": question, "answer": r["answer"], "draft_answer": r["draft_answer"],
                                "skill": next((t["input"].get("name") for t in r["trace"] if t["tool"] == "load_skill" and isinstance(t["input"], dict)), None),
                                "tool_calls": [{"tool": t["tool"], "input": t["input"], "ms": t.get("ms"),
                                                "output": t["output"][: SETTINGS["logs"]["max_logged_tool_chars"]]} for t in r["trace"]],
                                "tokens": r["tokens"], "cost": round(r["cost"], 5), "seconds": seconds, "stop_reason": r["stop_reason"],
                                "visual": r["visual"]})
                    print(f"turn thread={thread_id} n={thread['turn']} cost=${r['cost']:.3f} seconds={seconds}", flush=True)
                    yield json.dumps({"type": "done", "cost": round(r["cost"], 4), "seconds": seconds}) + "\n"
                else:
                    yield json.dumps(event) + "\n"
        except Exception as e:
            print(f"error thread={thread_id}: {type(e).__name__}: {e}", flush=True)
            yield json.dumps({"type": "error", "text": "Something went wrong answering that. Please try again."}) + "\n"
        finally:
            with STATE_LOCK:
                STATE["streams"] -= 1

    response = StreamingResponse(events(), media_type="application/x-ndjson")
    if new:
        response.set_cookie("thread", thread_id, httponly=True, secure=SECURE, samesite="lax")
    return response


@app.post("/api/admin/reload")
def admin_reload(request: Request):
    """Called by the nightly refresh: stop the app; Fly starts it again on the next request, loading the new final layer."""
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not CRON_TOKEN or not hmac.compare_digest(token, CRON_TOKEN):
        return JSONResponse({"error": "unauthorised"}, status_code=401)
    threading.Timer(1.0, lambda: os._exit(0)).start()
    return {"ok": True, "stopping": True}
