"""Saarthi: a split-screen co-pilot for voters.eci.gov.in (Form 6, Form 8, application status), driven by Playwright.

Left panel: the question the running script is waiting for. Right panel: a live view of the browser.
Run with ONE process:  python app.py   (on a Linux server without a screen: Xvfb is started automatically).
Nothing the user types is written to disk or logged; everything lives in this process's memory.
"""
import os
import threading
import time
from pathlib import Path

import requests
from flask import Flask, Response, abort, jsonify, redirect, render_template, request, send_from_directory

from . import check_status, demo, files, form6, form8, sarvam, voice
from .runner import VIEW, Run

FLOWS = {"form6": form6, "form8": form8, "status": check_status, "demo": demo}
KEYS = {"Enter", "Backspace", "Tab", "Escape", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # uploads arrive as raw bodies, held in memory only
RUN, LOCK = None, threading.Lock()
VOICE_PENDING = {}
VOICE_PENDING_LOCK = threading.Lock()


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
def landing():
    return render_template("homepage.html")


@app.get("/assistant")
def voice_home():
    """The voice assistant: a left panel that talks, and the same live browser feed as the typing workspace."""
    return render_template("voice.html", view=VIEW, voice_ready=sarvam.enabled(), langs=voice.LANGS)


@app.get("/typing")
def home():
    cards = [dict(key=k, title=m.TITLE, subtitle=m.SUBTITLE) for k, m in FLOWS.items()]
    return render_template("home.html", cards=cards, active=bool(RUN and not RUN.closed))


@app.get("/workspace")
def workspace():
    return render_template("workspace.html", view=VIEW) if RUN else redirect("/assistant")


def launch(key, spoken=False):
    global RUN
    module = FLOWS.get(key) or abort(404, "Unknown workflow")
    with LOCK:
        if RUN:
            RUN.stop()
        RUN = Run(key, module.TITLE, module.STEPS, module.run, spoken)
        with VOICE_PENDING_LOCK:
            VOICE_PENDING.clear()
    return module


@app.post("/api/start/<key>")
def start(key):
    launch(key)
    return jsonify(ok=True)


# ---------------------------------------------------------------- demo: a practice portal served here, and a voice run that fills it
@app.post("/api/demo")
def start_demo():
    """The homepage's Demo button: a voice run (the page then opens /assistant). A POST, so another website cannot start it."""
    launch("demo", spoken=True)
    return jsonify(ok=True)


@app.get("/demo-portal")
def demo_portal():
    return send_from_directory(Path(__file__).with_name("demo"), "index.html")


@app.post("/demo-portal/submit")
def demo_submit():
    error, confirmation = demo.check(request.form, request.files.get("proof"))
    return (jsonify(error=error), 400) if error else jsonify(confirmation)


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


# ---------------------------------------------------------------- voice (the typing routes above never touch any of this)
def voice_run():
    return RUN if RUN and RUN.voice and not RUN.closed else None


def voice_lang():
    lang = request.headers.get("X-Lang") or request.args.get("lang") or "en"
    return lang if lang in voice.LANGS else abort(400, "Unsupported language")


@app.get("/api/voice/state")
def voice_state():
    """The run's state plus what to say and whether to listen. With no voice run: the greeting / 'what do you want to do?'."""
    lang, run = voice_lang(), voice_run()
    if not run:
        return jsonify(state="idle", turn="route", say=voice.phrase("greet", lang), listen=True, prompt=None, steps=[], step=-1)
    view = run.view()
    p = view["prompt"]
    view.update(say=voice.say(view, lang), listen=bool(p and voice.listens(p)), manual=bool(p and p["field"] in voice.MANUAL),
                turn=f"p{p['seq']}" if p else view["state"] if view["state"] in ("done", "failed") else "work")
    return jsonify(view)


def sarvam_failed(exc, what):
    """Log the failure's type and HTTP status only: Sarvam's error text can echo what was said."""
    print(f"[Sarvam {what} error]", type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", None), flush=True)
    abort(502, f"Could not reach Sarvam {what}.")


@app.post("/api/voice/say")
def voice_say():
    """Text -> MP3 with Sarvam. The text was already composed (and translated) by /api/voice/state."""
    if not sarvam.enabled():
        abort(503, "Voice needs SARVAM_API_KEY. Set it in .env and restart.")
    data = request.get_json(silent=True) or {}
    try:
        return Response(sarvam.speak(str(data.get("text", ""))[:2500], voice_lang()), mimetype="audio/mpeg")
    except requests.RequestException as exc:
        sarvam_failed(exc, "text-to-speech")


@app.post("/api/voice/hear")
def voice_hear():
    """Transcribe, interpret, read back, and submit only what the person confirmed.
    A "no" is fixed by voice.correct() (Sarvam chat for non-sensitive fields, regex for sensitive ones); then it is read back again."""
    if not sarvam.enabled():
        abort(503, "Voice needs SARVAM_API_KEY. Set it in .env and restart.")

    lang, run = voice_lang(), voice_run()
    mime = (request.content_type or "").split(";")[0]
    if mime not in sarvam.MIMES:
        abort(415, "This browser recorded an audio format that Saarthi cannot send.")

    prompt = run.prompt if run else None
    seq = request.headers.get("X-Seq", type=int)
    if run and (not prompt or prompt["seq"] != seq):
        abort(409, "That question is no longer active.")

    with VOICE_PENDING_LOCK:  # one value waiting for its yes/no at a time, in memory only
        pending = VOICE_PENDING.get("answer")
        if pending and (pending["run"] is not run or pending["seq"] != seq):
            VOICE_PENDING.pop("answer")
            pending = None

    try:
        said = sarvam.transcribe(request.get_data(cache=False), mime, lang,
                                 voice.stt_mode(lang, prompt, bool(pending and pending["awaiting"] == "confirm")),
                                 voice.keyterms(prompt))
    except requests.RequestException as exc:
        sarvam_failed(exc, "speech-to-text")

    def reply(problem, error=""):
        return jsonify(heard=said, problem=problem, say=voice.say_problem(problem, prompt, lang, error))

    def ask_again(text):
        return jsonify(heard=said, confirm=True, say=text)

    if not said:
        return reply("again")

    # ------------------------------------------------------ which workflow?
    if not run:
        with VOICE_PENDING_LOCK:
            pending = VOICE_PENDING.get(("route", lang))
        if pending:
            decision = voice.confirm(said, lang)
            if decision is None:
                return ask_again(pending["say"])
            with VOICE_PENDING_LOCK:
                VOICE_PENDING.pop(("route", lang), None)
            if decision is False:
                return jsonify(heard=said, say=voice.phrase("greet", lang))
            module = launch(pending["key"], spoken=True)
            return jsonify(heard=said, started=pending["key"],
                           say=voice.phrase("starting", lang, title=voice.t(module.TITLE, lang)))
        key = voice.route(said)
        if not key:
            return reply("unsupported")
        text = voice.route_confirmation(key, lang)
        with VOICE_PENDING_LOCK:
            VOICE_PENDING[("route", lang)] = {"key": key, "say": text}
        return ask_again(text)

    # ------------------------------------------------------ an answer that is waiting for yes / no (or for a correction)
    if pending:
        verdict, rest = voice.decide(said)
        if pending["awaiting"] == "confirm" and verdict is None:
            return ask_again(voice.confirmation(prompt, pending["value"], lang))
        if verdict:
            with VOICE_PENDING_LOCK:
                VOICE_PENDING.pop("answer", None)
            error = run.submit(seq, pending["value"])
            return reply("invalid", error) if error else jsonify(heard=said, ok=True)
        correction = rest if verdict is False else said  # "no, it's Sharma" carries its correction; a bare "no" does not
        if not correction:
            pending["awaiting"] = "correction"
            return ask_again(voice.say(run.view(), lang) if prompt["type"] in ("select", "multi") else voice.phrase("askfix", lang))
        value, problem = voice.correct(prompt, pending["value"], correction)
        if problem:
            pending["awaiting"] = "correction"
            return reply(problem, prompt["hint"])
        pending.update(value=value, awaiting="confirm")
        return ask_again(voice.confirmation(prompt, value, lang))

    # ------------------------------------------------------ a fresh answer: clean it up in code, then read it back
    if voice.wants_repeat(said):
        return jsonify(heard=said, repeat=True)
    value, problem = voice.interpret(prompt, said)
    problem = problem or voice.validate(prompt, value)
    if problem:
        return reply(problem, prompt["hint"] if problem == "invalid" else "")
    if not voice.needs_confirm(prompt):
        error = run.submit(seq, value)
        return reply("invalid", error) if error else jsonify(heard=said, ok=True)
    with VOICE_PENDING_LOCK:
        VOICE_PENDING["answer"] = {"run": run, "seq": seq, "value": value, "awaiting": "confirm"}
    return ask_again(voice.confirmation(prompt, value, lang))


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
        with VOICE_PENDING_LOCK:
            VOICE_PENDING.clear()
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
