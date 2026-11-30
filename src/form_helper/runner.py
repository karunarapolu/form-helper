"""One Playwright browser per run, in its own worker thread (Playwright's sync API is bound to the thread that starts it).

The flows (check_status.py, form6.py, form8.py) are plain top-to-bottom scripts. Wherever the old scripts called input(),
they call ask_user(): it publishes the question to the web UI and blocks the worker on a threading.Event until the user
answers. While blocked it keeps pumping Playwright (page.wait_for_timeout), which is also what delivers the live
screencast frames, so the right-hand preview never freezes. Nothing the user types is written to disk or logged.
"""
import base64
import os
import queue
import re
import sys
import threading
import time

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

IDLE = 30 * 60  # seconds the browser stays open after the run ends
VIEW = {"width": 1280, "height": 800}
_ctx = threading.local()  # the Run owned by the current worker thread


_display = None


def _ensure_display():
    """Chromium always runs headed (headless browsers are easier for the portal to detect). On a Linux machine
    without a screen, start a virtual one (Xvfb); `xvfb-run -a python app.py` does the same from outside."""
    global _display
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and _display is None:
        from pyvirtualdisplay import Display
        _display = Display(visible=False, size=(1366, 900))
        _display.start()


class Cancelled(BaseException):  # BaseException so a flow's `except Exception` can never swallow a Stop
    pass


# Voice runs remember each answer (and how to fill it again) so a section can be read back and corrected before Next.
RECORDED = ("text", "tel", "date", "select", "multi", "file", "photo")
HIDDEN = ("captcha", "otp", "login_id", "confirm_submit")  # never read back or listed in the summary
SENSITIVE = ("aadhaar_number",)


def item_view(entry, index, section=""):
    """One answer as the voice page shows and speaks it (the Aadhaar number is masked)."""
    value = entry["value"]
    if isinstance(value, dict):
        shown = value["name"]
    elif isinstance(value, list):
        shown = ", ".join(value)
    elif not value:
        shown = "Skipped"
    elif entry["field"] in SENSITIVE:
        shown = "XXXX XXXX " + value[-4:]
    else:
        shown = str(value)
    spoken = value if isinstance(value, str) and entry["field"] not in SENSITIVE else shown  # raw text, unless masked
    return dict(i=index, field=entry["field"], label=entry["label"], shown=shown, value=spoken,
                edit=entry["apply"] is not None, section=section)


class Run:
    def __init__(self, key, title, steps, flow, voice=False):
        self.key, self.title, self.steps, self.flow, self.voice = key, title, list(steps), flow, voice
        self.entries, self.sections = [], []  # voice only: answers of the current section / of every section so far
        self.state, self.step, self.prompt, self.result, self.error = "starting", -1, None, None, None
        self.page, self.closed = None, False
        self.frame, self.frame_no, self.frame_at, self.cond = None, 0, 0.0, threading.Condition()
        self._seq, self._answer, self._lock = 0, None, threading.Lock()
        self._got, self._stop, self.inputs = threading.Event(), threading.Event(), queue.Queue()
        threading.Thread(target=self._main, daemon=True).start()

    # ---------------------------------------------------------------- used by the web UI
    def view(self):
        return dict(key=self.key, title=self.title, state=self.state, steps=self.steps, step=self.step,
                    prompt=self.prompt, result=self.result, error=self.error)

    def stop(self):
        self._stop.set()

    def send_input(self, kind, a, b=None):
        """Queue a click / typed text / key / scroll made on the live feed; the worker performs it in _pump()."""
        self.inputs.put((kind, a, b))

    def submit(self, seq, value):
        """Validate and hand the user's answer to the blocked worker. -> error text, or None when accepted."""
        with self._lock:
            p = self.prompt
            if not p or p["seq"] != seq:
                return "That question is no longer active."
            kind, options = p["type"], p["options"]
            if kind == "review":
                editable = [str(i["i"]) for i in p["items"] if i["edit"]]
                value = value if value == "continue" or value in editable else None
            elif kind == "ok":
                value = True
            elif kind == "multi":
                value = [v for v in (value or []) if v in options]
            elif kind in ("file", "photo"):
                value = value or None  # app.py passes the prepared {name, mimeType, buffer}
            elif kind == "select":
                value = value if value in options else None
            else:
                value = str(value or "").strip() or None
            if value in (None, []) and not p["optional"]:
                return "This one is needed."
            if kind in ("text", "tel", "date") and value and p["pattern"] and not re.fullmatch(p["pattern"], value):
                return p["hint"] or "That does not look right."
            self._answer = value
            self._got.set()
            return None

    # ---------------------------------------------------------------- used by the flows (via the helpers below)
    def ask(self, field, label, input_type, options, optional, hint, pattern, default, apply=None, items=None, record=True):
        if field == "confirm_submit" and self.voice:
            items = [item_view(e, n, title) for title, entries in self.sections for n, e in enumerate(entries)]
        with self._lock:
            self._seq += 1
            self._got.clear()
            self._answer = None
            self.prompt = dict(seq=self._seq, field=field, label=label, type=input_type, options=list(options or []),
                               optional=optional, hint=hint, pattern=pattern, default=default, items=items)
            self.state = "waiting"
        while not self._got.is_set():
            if self._stop.is_set():
                raise Cancelled
            self._pump()
        self.prompt, self.state = None, "running"
        if record and self.voice and input_type in RECORDED and field not in HIDDEN:
            self.entries.append(dict(field=field, label=label, type=input_type, options=list(options or []), hint=hint,
                                     pattern=pattern, value=self._answer, apply=apply))
        return self._answer

    def review(self, part):
        """Voice runs: read the section back before its Next is pressed; fix any answer the person points at.
        Only answers given through ask_fill / ask_select / ask_upload / ask_auto can be redone (they know their locator)."""
        while self.voice and self.entries:
            items = [item_view(e, n, part) for n, e in enumerate(self.entries)]
            choice = self.ask("section_review", part, "review", [], False, "", None, "", items=items, record=False)
            if choice == "continue":
                return
            entry = self.entries[int(choice)]
            value = self.ask(entry["field"], entry["label"], entry["type"], entry["options"], False, entry["hint"],
                             entry["pattern"], entry["value"] if isinstance(entry["value"], str) else "", record=False)
            entry["value"] = value
            entry["apply"](value)

    def _pump(self):
        """Let Playwright deliver events (screencast frames) for 100 ms; screenshot if no frame arrived for a while."""
        while not self.inputs.empty():
            kind, a, b = self.inputs.get_nowait()
            try:
                if kind == "click":
                    self.page.mouse.click(a, b)
                elif kind == "type":
                    self.page.keyboard.type(a)
                elif kind == "key":
                    self.page.keyboard.press(a)
                elif kind == "wheel":
                    self.page.mouse.wheel(0, a)
            except PlaywrightError:
                pass
        self.page.wait_for_timeout(100)
        if time.time() - self.frame_at > 1.0:
            self._publish(self.page.screenshot(type="jpeg", quality=55))

    def _publish(self, jpeg):
        with self.cond:
            self.frame, self.frame_no, self.frame_at = jpeg, self.frame_no + 1, time.time()
            self.cond.notify_all()

    # ---------------------------------------------------------------- the worker thread
    def _main(self):
        try:
            _ensure_display()
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
                context = browser.new_context(viewport=VIEW)
                page = self.page = context.new_page()
                page.set_default_timeout(60000)
                _ctx.run = self
                cdp = context.new_cdp_session(page)

                def on_frame(event):  # fires on every visual change, at the browser's own pace
                    self._publish(base64.b64decode(event["data"]))
                    cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

                cdp.on("Page.screencastFrame", on_frame)
                cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 55, "maxWidth": VIEW["width"],
                                                  "maxHeight": VIEW["height"], "everyNthFrame": 1})
                self.state = "running"
                try:
                    self.flow(page)
                    self.step, self.state = len(self.steps), "done"
                except Cancelled:
                    raise
                except Exception as exc:  # only the failing locator is shown: the full text can echo typed values
                    where = self.steps[self.step] if 0 <= self.step < len(self.steps) else "start"
                    found = re.search(r"waiting for ([^\n]+)", str(exc))
                    self.state, self.prompt = "failed", None
                    self.error = f"Stopped at “{where}” ({type(exc).__name__})" + (f": {found.group(1)}" if found else "")
                deadline = time.time() + IDLE  # keep the browser and the feed alive for inspection
                while not self._stop.is_set() and time.time() < deadline:
                    self._pump()
        except Cancelled:
            pass
        except Exception as exc:
            self.state = "failed"
            text = str(exc)
            self.error = ("The browser is not installed. Run:  playwright install chromium"
                          if "Executable doesn't exist" in text else
                          "No screen available. Install Xvfb (sudo apt install xvfb) or run: xvfb-run -a python app.py"
                          if "xvfb" in text.lower() or isinstance(exc, ImportError) else
                          f"Could not open the browser ({type(exc).__name__}).")
        finally:
            self.prompt, self.closed = None, True
            if self.state not in ("done", "failed"):
                self.state = "stopped"
            with self.cond:
                self.cond.notify_all()


# ==================================================================== helpers imported by the flows
def step(title):
    """Mark which of the flow's STEPS the script is in now."""
    run = _ctx.run
    run.step = run.steps.index(title)
    run.entries = []
    run.sections.append((title, run.entries))


def finish(records=None, text=""):
    """Final details for the left panel: records = [{column: value}], text = plain message."""
    _ctx.run.result = {"records": records or [], "text": text}


def ask_user(field_name, label, input_type="text", options=None, optional=False, hint="", pattern=None, default="", apply=None):
    """Block the Playwright worker until the user answers in the left panel of the web UI.

    input_type: text | tel | date | select (options) | multi (options) | file | photo | ok (just a Continue button).
    Returns the string (select: the chosen option; multi: a list; file/photo: {name, mimeType, buffer}; ok: True),
    or None / [] when the question is optional and was skipped.
    """
    return _ctx.run.ask(field_name, label, input_type, options, optional, hint, pattern, default, apply)


def ask_fill(locator, field, label, input_type="text", optional=False, hint="", pattern=None, default=""):
    value = ask_user(field, label, input_type, None, optional, hint, pattern, default, locator.fill)
    if value:
        locator.fill(value)
    return value


def ask_select(locator, field, label, optional=False):
    """Read the dropdown's real options (dependent dropdowns fill in late), let the user pick one, select it."""
    options = []
    for _ in range(20):
        options = locator.evaluate("s => [...s.options].filter(o => o.value).map(o => o.label.trim())")
        if options:
            break
        locator.page.wait_for_timeout(500)
    def pick(choice):
        locator.select_option(label=choice)

    value = ask_user(field, label, "select", options, optional, apply=pick)
    if value:
        pick(value)
    return value


def ask_upload(locator, field, label, photo=False, optional=False, hint=""):
    value = ask_user(field, label, "photo" if photo else "file", None, optional, hint, apply=locator.set_input_files)
    if value:
        locator.set_input_files(value)
    return value


def ask_auto(locator, field, label, optional=False, hint="", pattern=None):
    """For inputs whose type the selector files do not settle: skip if the portal pre-filled/locked it,
    pick if it is a dropdown, otherwise type (the portal's current text is offered as the default)."""
    if not locator.is_editable():
        return None
    if locator.evaluate("e => e.tagName") == "SELECT":
        return ask_select(locator, field, label, optional)
    return ask_fill(locator, field, label, "text", optional, hint, pattern, locator.input_value())


def next_part(button, marker, part):
    """Press a section's Next (the portal only keeps a section's answers then). `marker` must be visible once the
    next section is showing; if it is not, the portal rejected something: let the user fix it, then retry."""
    _ctx.run.review(part)
    while True:
        button.click()
        try:
            marker.wait_for(state="visible", timeout=8000)
            return
        except PlaywrightTimeoutError:
            ask_user("retry", f"The portal did not leave {part}. Fix the highlighted fields in the live browser, "
                              "then press Continue to try Next again.", "ok")
