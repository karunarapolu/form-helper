"""Saarthi: a split-screen co-pilot for voters.eci.gov.in (Form 6, Form 8, application status), driven by Playwright.

Left panel: the question the running script is waiting for. Right panel: a live view of the browser.
Run with ONE process:  python app.py   (on a Linux server without a screen: Xvfb is started automatically).
Nothing the user types is written to disk or logged; everything lives in this process's memory.
"""
import os
import threading
import time

from flask import Flask, Response, abort, jsonify, redirect, render_template, request

import check_status
import files
import form6
import form8
from runner import VIEW, Run

FLOWS = {"form6": form6, "form8": form8, "status": check_status}
KEYS = {"Enter", "Backspace", "Tab", "Escape", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # uploads arrive as raw bodies, held in memory only
RUN, LOCK = None, threading.Lock()


@app.before_request
def guard():
    # A custom header forces a CORS preflight, so another website cannot make the browser POST to this local app.
    if request.method == "POST" and request.headers.get("X-Saarthi") != "1":
        abort(403)


@app.after_request
def no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(Exception)
def errors(exc):
    code = getattr(exc, "code", 500)
    return jsonify(error=getattr(exc, "description", "Something went wrong")), code if isinstance(code, int) else 500


def current():
    return RUN or abort(404, "No active run")


@app.get("/")
def home():
    cards = [dict(key=k, title=m.TITLE, subtitle=m.SUBTITLE) for k, m in FLOWS.items()]
    return render_template("home.html", cards=cards, active=bool(RUN and not RUN.closed))


@app.get("/workspace")
def workspace():
    return render_template("workspace.html", view=VIEW) if RUN else redirect("/")


@app.post("/api/start/<key>")
def start(key):
    global RUN
    module = FLOWS.get(key) or abort(404, "Unknown workflow")
    with LOCK:
        if RUN:
            RUN.stop()
        RUN = Run(key, module.TITLE, module.STEPS, module.run)
    return jsonify(ok=True)


@app.get("/api/state")
def state():
    return jsonify(current().view())


@app.post("/api/answer")
def answer():
    data = request.get_json(silent=True) or {}
    error = current().submit(data.get("seq"), data.get("value"))
    return (jsonify(error=error), 400) if error else jsonify(ok=True)


@app.post("/api/upload")
def upload():
    run, seq = current(), request.headers.get("X-Seq", type=int)
    prompt = run.prompt
    if not prompt or prompt["seq"] != seq or prompt["type"] not in ("file", "photo"):
        abort(409, "That question is no longer active.")
    try:
        prepared = files.prepare(request.get_data(cache=False), prompt["field"], photo=prompt["type"] == "photo")
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    error = run.submit(seq, prepared)
    return (jsonify(error=error), 400) if error else jsonify(ok=True)


@app.post("/api/input")
def live_input():
    """A click, typed text, key or scroll made on the live feed (needed for portal steps nobody can script)."""
    data, run = request.get_json(silent=True) or {}, current()
    kind = data.get("kind")
    if kind == "click":
        run.send_input("click", min(max(float(data.get("x", 0)), 0), VIEW["width"]),
                       min(max(float(data.get("y", 0)), 0), VIEW["height"]))
    elif kind == "type":
        run.send_input("type", str(data.get("text", ""))[:200])
    elif kind == "key" and data.get("key") in KEYS:
        run.send_input("key", data["key"])
    elif kind == "wheel":
        run.send_input("wheel", min(max(float(data.get("dy", 0)), -1000), 1000))
    else:
        abort(400, "Unknown input")
    return jsonify(ok=True)


@app.post("/api/stop")
def stop():
    global RUN
    with LOCK:
        if RUN:
            RUN.stop()
        RUN = None
    return jsonify(ok=True)


@app.get("/video_feed")
def video_feed():
    run = current()

    def frames():
        last = 0
        while not run.closed and run is RUN:
            with run.cond:
                run.cond.wait_for(lambda: run.frame_no != last or run.closed, timeout=10)
                frame, last = run.frame, run.frame_no
            if frame:
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(frame)).encode()
                       + b"\r\n\r\n" + frame + b"\r\n")
                time.sleep(0.1)  # at most ~10 frames a second: smooth, and light on the connection

    return Response(frames(), mimetype="multipart/x-mixed-replace; boundary=frame")


if __name__ == "__main__":
    app.run(os.environ.get("HOST") or "127.0.0.1", int(os.environ.get("PORT") or 8080), threaded=True)
