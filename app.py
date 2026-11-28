"""Saarthi: typing-first co-pilot for voters.eci.gov.in, run by Deck (https://api.deck.co/v2).

Nothing the user types is written to disk or logged; form values pass straight through to Deck.
The old Playwright app (voice, saved memory, Google sign-in, other forms) is kept in legacy/.
"""
import base64
import hmac
import logging
import os
import secrets
import threading
import time
import urllib.parse

BASE = os.path.dirname(os.path.abspath(__file__))
if os.path.exists(os.path.join(BASE, ".env")):  # real environment variables win over .env
    with open(os.path.join(BASE, ".env"), encoding="utf-8") as fh:
        for line in fh:
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key, value.strip().strip("\"'"))

import requests
from flask import Flask, abort, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

import deck_forms as registry  # imported after .env so its settings are picked up

API = os.environ.get("DECK_API_BASE") or "https://api.deck.co/v2"
KEY = os.environ.get("DECK_API_KEY", "")
LIVE_ORIGIN = "https://live.components.deck.co"
ALLOW_SUBMIT = os.environ.get("DECK_ALLOW_SUBMIT") == "1"  # off: forms always stop at the preview
TTL = 30 * 60
MAX_FILE = 2 * 1024 * 1024
FINISHED = ("completed", "failed", "canceled")
ERRORS = {
    "blocked": "The voter portal blocked automated access. Please try again in a few minutes.",
    "interaction_timeout": "The 5 minute window to answer ran out. Please start again.",
    "interaction_input_invalid": "The portal did not accept that answer. Please start again.",
    "timeout": "The run took too long and was stopped.",
}

log = logging.getLogger("saarthi")  # only error codes and exception types are ever logged
logging.basicConfig(level=logging.INFO)
logging.getLogger("werkzeug").setLevel(logging.ERROR)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024  # JSON bodies stay in memory (multipart would spill to disk)
SESSIONS, LOCK = {}, threading.Lock()  # sid -> ids only, never form values


class DeckError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def deck(method, path, **kwargs):
    try:
        reply = requests.request(method, API + path, headers={"Authorization": f"Bearer {KEY}"}, timeout=60, **kwargs)
        body = reply.json() if reply.content else {}
    except (requests.RequestException, ValueError) as exc:
        raise DeckError(502, "deck_unreachable") from exc
    if not reply.ok:
        errors = body.get("errors")
        code = errors[0].get("code") if isinstance(errors, list) and errors else f"http_{reply.status_code}"
        raise DeckError(502, code)
    return body


# ---------------------------------------------------------------- sessions and security
def session_for(create=False):
    now, sid = time.time(), request.cookies.get("sid", "")
    with LOCK:
        for old in [k for k, v in SESSIONS.items() if now - v["touched"] > TTL]:
            del SESSIONS[old]
        session = SESSIONS.get(sid)
        if not session and create:
            if len(SESSIONS) >= 200:
                abort(503)
            g.new_sid = secrets.token_urlsafe(32)
            session = SESSIONS[g.new_sid] = {"csrf": secrets.token_urlsafe(32), "run": None, "starts": []}
        if session:
            session["touched"] = now
    return session


def api_session():
    session = session_for() or abort(401)
    origin = request.headers.get("Origin")
    if origin and urllib.parse.urlsplit(origin).netloc != request.host:
        abort(403)
    if not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), session["csrf"]):
        abort(403)
    return session


@app.before_request
def before():
    g.nonce, g.new_sid = secrets.token_urlsafe(16), None


@app.after_request
def headers(response):
    response.headers.update({
        "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{g.nonce}'; style-src 'nonce-{g.nonce}'; "
                                   f"img-src 'self' data: https:; connect-src 'self'; frame-src {LIVE_ORIGIN}; "
                                   "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    })
    if g.new_sid:
        response.set_cookie("sid", g.new_sid, httponly=True, secure=request.is_secure, samesite="Lax")
    return response


@app.errorhandler(Exception)
def errors(exc):
    if isinstance(exc, HTTPException):
        return jsonify(error=exc.description), exc.code
    if isinstance(exc, DeckError):
        log.warning("deck error: %s", exc.code)
        return jsonify(error=ERRORS.get(exc.code, f"Deck error: {exc.code}")), exc.status
    log.error("unhandled %s", type(exc).__name__)  # no message or traceback: it could hold user data
    return jsonify(error="Something went wrong"), 500


# ---------------------------------------------------------------- inputs
def strip_jpeg_metadata(blob):
    """Drop EXIF/XMP/comment segments (camera location, device)."""
    if not blob.startswith(b"\xff\xd8\xff"):
        return None
    out, i = bytearray(blob[:2]), 2
    while i + 4 <= len(blob):
        if blob[i] != 0xFF:
            return None
        marker, size = blob[i + 1], int.from_bytes(blob[i + 2:i + 4], "big")
        if marker == 0xDA:  # image data starts
            return bytes(out + blob[i:])
        if size < 2:
            return None
        if marker not in (0xE1, 0xE2, 0xED, 0xFE):
            out += blob[i:i + 2 + size]
        i += 2 + size
    return None


def attachment(name, data_url):
    head, _, encoded = str(data_url).partition(",")
    mime = head.removeprefix("data:").removesuffix(";base64")
    try:
        blob = base64.b64decode(encoded, validate=True)
    except ValueError:
        abort(400, f"{name}: unreadable file")
    if mime == "image/jpeg":
        blob, ext = strip_jpeg_metadata(blob), "jpg"
    elif mime == "application/pdf" and blob.startswith(b"%PDF-"):
        ext = "pdf"
    else:
        blob = None
    if not blob or len(blob) > MAX_FILE:
        abort(400, f"{name}: use a photo or a PDF under 2 MB")
    return {"purpose": "attachment", "file_name": f"{name}.{ext}", "content_type": mime,
            "data": base64.b64encode(blob).decode()}


def run_input(form, values):
    out = {}
    for name, label, kind, required in form["fields"]:
        value = str(values.get(name) or "").strip()
        if not value:
            if required:
                abort(400, f"Please fill in: {label}")
            continue
        if kind == "file":
            out[name] = attachment(name, value)
        elif len(value) > 500 or ("," in kind and value not in kind.split(",")):
            abort(400, f"Please check: {label}")
        else:
            out[name] = value
    if form["submits"]:
        out["submit_mode"] = "confirm" if ALLOW_SUBMIT else "preview"
    return out


# ---------------------------------------------------------------- run helpers
def current_run(session):
    return session["run"] or abort(404, "No active run")


def purge_files(run_id):
    """Delete uploaded documents from Deck storage once a run has ended."""
    try:
        for item in deck("GET", f"/task-runs/{run_id}", params={"include": "storage"}).get("storage") or []:
            deck("DELETE", f"/storage/{item['id']}")
        return True
    except DeckError as exc:
        log.warning("file cleanup failed: %s", exc.code)
        return False


def latest_screenshot(run_id):
    params, last = {"limit": 100}, None
    while True:  # the list is oldest first
        page = deck("GET", f"/task-runs/{run_id}/screenshots", params=params)
        last = (page.get("data") or [last])[-1]
        if not page.get("has_more"):
            return last and last.get("url")
        params["cursor"] = page["next_cursor"]


# ---------------------------------------------------------------- routes
@app.get("/")
def index():
    session = session_for(create=True)
    forms = {key: {"title": f["title"], "steps": f["steps"], "submits": f["submits"], "fields": f["fields"]}
             for key, f in registry.FORMS.items()}
    return render_template("index.html", nonce=g.nonce, csrf=session["csrf"],
                           config={"forms": forms, "allowSubmit": ALLOW_SUBMIT})


@app.get("/healthz")
def healthz():
    return "ok"


@app.post("/api/run")
def start_run():
    session = api_session()
    data = request.get_json(silent=True) or {}
    key, values = data.get("form"), data.get("values")
    if key not in registry.FORMS or not isinstance(values, dict) or data.get("confirmed") is not True:
        abort(400, "Choose a form and confirm your details first")
    if not KEY or not registry.task_id(key):
        abort(503, "Set DECK_API_KEY and the task id for this form (see README)")
    body = {"input": run_input(registry.FORMS[key], values), "source_id": registry.SOURCE_ID}
    now = time.time()
    session["starts"] = [t for t in session["starts"] if now - t < 600]
    if len(session["starts"]) >= 4:  # each start can send an OTP and costs a run
        abort(429, "Too many attempts. Please wait a few minutes.")
    session["starts"].append(now)
    run = deck("POST", f"/tasks/{registry.task_id(key)}/run", json=body)
    session["run"] = {"id": run["id"], "form": key, "purged": False}
    return jsonify(status=run["status"])


@app.get("/api/run")
def poll_run():
    session = api_session()
    run = current_run(session)
    data = deck("GET", f"/task-runs/{run['id']}")
    status = data["status"]
    out = {"status": status, "result": data.get("result"), "output": data.get("output"),
           "interaction": data.get("interaction") if status == "interaction_required" else None}
    if data.get("errors"):
        code = data["errors"][0].get("code", "task_failed")
        out["error"] = ERRORS.get(code, f"The run failed ({code}).")
    if status in FINISHED and not run["purged"]:
        run["purged"] = purge_files(run["id"])
    return jsonify(out)


@app.get("/api/live")
def live():
    """Deck's live view. The browser gets a short-lived session token, never the API key."""
    run = current_run(api_session())
    token = deck("POST", "/token")["token"]
    query = urllib.parse.urlencode({"token": token, "taskRunId": run["id"], "interactions": "external", "theme": "light"})
    return jsonify(url=f"{LIVE_ORIGIN}/?{query}")


@app.get("/api/screenshot")
def screenshot():
    return jsonify(url=latest_screenshot(current_run(api_session())["id"]))


@app.post("/api/interaction")
def interaction():
    run = current_run(api_session())
    values = (request.get_json(silent=True) or {}).get("input")
    if not isinstance(values, dict) or not values:
        abort(400, "Please enter an answer")
    if not ALLOW_SUBMIT and any(str(v).strip().upper() == "SUBMIT" for v in values.values()):
        abort(403, "Final submission is switched off (DECK_ALLOW_SUBMIT)")
    deck("POST", f"/task-runs/{run['id']}/interaction", json={"input": values})
    return jsonify(ok=True)


@app.post("/api/cancel")
def cancel():
    session = api_session()
    if session["run"]:
        try:
            deck("POST", f"/task-runs/{session['run']['id']}/cancel")
        except DeckError as exc:  # already finished
            log.info("cancel: %s", exc.code)
        purge_files(session["run"]["id"])
        session["run"] = None
    return jsonify(ok=True)


# Voice is switched off for now. The old /api/say and /api/stt routes are in legacy/app.py.

if __name__ == "__main__":
    app.run(os.environ.get("HOST") or "127.0.0.1", int(os.environ.get("PORT") or 8080), threaded=True)
