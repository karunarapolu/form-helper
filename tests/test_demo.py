"""Demo checks:  python -m unittest tests.test_demo -v
The browser tests need Chromium (headed: run under `xvfb-run -a` on a machine without a screen); they skip themselves otherwise.
Sarvam is always stubbed: no key, no network."""
import contextlib
import io
import os
import re
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import requests
from PIL import Image
from werkzeug.serving import make_server

from form_helper import app, demo, locators, voice

H = {"X-Saarthi": "1"}
GOOD = dict(name="Priya Sharma", email="priya@example.com", aadhaar="123456789012", new_name="Priya S", captcha=demo.CAPTCHA)


class Proof:
    filename = "proof.jpg"


class Portal(unittest.TestCase):
    def test_submit_checks_every_field_and_returns_a_fixed_confirmation(self):
        self.assertEqual(demo.check(GOOD, Proof)[0], None)
        self.assertEqual(demo.check(GOOD, Proof)[1], demo.check(GOOD, Proof)[1])  # deterministic
        self.assertIn("XXXX XXXX 9012", demo.check(GOOD, Proof)[1]["message"])
        for key in GOOD:
            self.assertIsNotNone(demo.check({**GOOD, key: "wrong" if key == "captcha" else ""}, Proof)[0], key)
        self.assertIsNotNone(demo.check({**GOOD, "aadhaar": "1234"}, Proof)[0])
        self.assertIsNotNone(demo.check(GOOD, None)[0])

    def test_html_and_routes(self):
        html = (Path(app.__file__).with_name("demo") / "index.html").read_text(encoding="utf-8")
        self.assertIn(demo.CAPTCHA, html)  # the page and the server must agree on the captcha
        c = app.app.test_client()
        self.assertEqual(c.get("/demo-portal").status_code, 200)
        self.assertEqual(c.post("/demo-portal/submit", data=GOOD).status_code, 403)  # no X-Saarthi header
        self.assertEqual(c.post("/api/demo").status_code, 403)
        self.assertEqual(c.post("/demo-portal/submit", data=GOOD, headers=H).status_code, 400)  # no proof file
        ok = c.post("/demo-portal/submit", data={**GOOD, "proof": (io.BytesIO(b"x"), "p.jpg")}, headers=H)
        self.assertEqual((ok.status_code, ok.get_json()["reference"]), (200, "DEMO-0001"))
        self.assertIn(b'id="demo-start"', c.get("/").data)  # homepage button
        self.assertIn(b'href="/demo-portal"', c.get("/").data)
        self.assertIn(b'data-key="demo"', c.get("/typing").data)  # and the typing chooser

    def test_demo_button_starts_a_voice_run(self):
        with mock.patch.object(app, "launch") as launch:
            self.assertEqual(app.app.test_client().post("/api/demo", headers=H).status_code, 200)
        launch.assert_called_once_with("demo", spoken=True)

    def test_selector_keys_used_by_the_flow_exist(self):
        used = set(re.findall(r'at\("([\w.]+)"\)', Path(demo.__file__).read_text(encoding="utf-8")))
        self.assertGreater(len(used), 10)
        self.assertEqual(used - set(demo.SEL), set())

    def test_typed_fields_are_classified_and_aadhaar_is_local_only(self):
        fields = set(re.findall(r'ask_fill\(.*?,\s*"(\w+)",\s*"', Path(demo.__file__).read_text(encoding="utf-8"), re.S))
        self.assertEqual(fields - voice.SENSITIVE_FIELDS - voice.NON_SENSITIVE_FIELDS, set())
        self.assertTrue(voice.is_sensitive("aadhaar_number"))


def display_missing():
    return not os.environ.get("DISPLAY")


@contextlib.contextmanager
def serving():
    """The real app on a free port, as in production: the run's own browser calls back into /demo-portal."""
    server = make_server("127.0.0.1", 0, app.app, threaded=True)
    port = server.server_port
    with mock.patch.dict(os.environ, PORT=str(port)):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            if app.RUN:
                app.RUN.stop()
                app.RUN = None
            server.shutdown()


class Browser(unittest.TestCase):
    def test_every_selector_in_demo_json_matches_the_portal(self):
        from playwright.sync_api import sync_playwright
        with serving() as base, sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.goto(base + "/demo-portal")
            page.evaluate("document.querySelectorAll('[hidden]').forEach(e => e.hidden = false)")  # role locators skip hidden elements
            for key, specs in demo.SEL.items():
                for spec in specs:  # primary and every alternative
                    self.assertGreaterEqual(locators.build(page, spec).count(), 1, f"{key}: {spec}")
            browser.close()

    @unittest.skipIf(display_missing(), "needs a display: run under xvfb-run -a")
    def test_voice_demo_end_to_end(self):
        with serving() as base:
            def post(path, **kw):
                r = requests.post(base + path, headers={**H, **kw.pop("headers", {})}, **kw)
                self.assertLess(r.status_code, 400, r.text)
                return r.json()

            def wait(field):
                for _ in range(600):
                    p = app.RUN and app.RUN.prompt
                    if p and p["field"] == field:
                        return p["seq"]
                    time.sleep(0.05)
                self.fail(f"never asked {field}; run state {app.RUN and (app.RUN.state, app.RUN.error)}")

            def hear(seq, said):
                with mock.patch.object(app.sarvam, "transcribe", return_value=said):
                    return post("/api/voice/hear", data=b"a", headers={"X-Seq": str(seq), "Content-Type": "audio/webm"})

            out = io.StringIO()
            with mock.patch.object(app.sarvam, "KEY", "test-key"), mock.patch.object(voice.sarvam, "extract", return_value="Priya Sharma") as llm, \
                    contextlib.redirect_stdout(out):
                post("/api/demo")
                seq = wait("name_of_applicant")
                self.assertIn("I heard: Priya Sharmaa", hear(seq, "priya sharmaa")["say"])
                llm.assert_not_called()                                   # capture: code only
                self.assertIn("I heard: Priya Sharma", hear(seq, "no, it is Priya Sharma")["say"])
                self.assertEqual(llm.call_count, 1)                       # the "no" on a non-sensitive field
                self.assertTrue(hear(seq, "yes")["ok"])
                self.assertEqual(llm.call_count, 1)                       # confirmation: no model

                seq = wait("email_id")
                hear(seq, "priya at example dot com")
                self.assertTrue(hear(seq, "yes")["ok"])

                seq = wait("aadhaar_number")
                hear(seq, "1 2 3 4 5 6 7 8 9 0 1 2")
                self.assertIn("1 2 5 4 5 6 7 8 9 0 1 2", hear(seq, "no, third digit is five")["say"])
                self.assertTrue(hear(seq, "yes")["ok"])
                self.assertEqual(llm.call_count, 1)                       # Aadhaar never went to the model

                seq = wait("section_review")
                self.assertTrue(hear(seq, "continue")["ok"])
                seq = wait("new_first_name")
                hear(seq, "priya s")
                self.assertTrue(hear(seq, "yes")["ok"])

                seq = wait("demo_proof_file")
                png = io.BytesIO()
                Image.new("RGB", (40, 40), "white").save(png, "PNG")
                post("/api/upload", data=png.getvalue(), headers={"X-Seq": str(seq)})
                seq = wait("section_review")
                self.assertTrue(hear(seq, "continue")["ok"])

                seq = wait("captcha")
                post("/api/answer", json={"seq": seq, "value": demo.CAPTCHA})
                seq = wait("confirm_submit")
                post("/api/answer", json={"seq": seq, "value": "SUBMIT"})
                for _ in range(200):
                    if app.RUN.state in ("done", "failed"):
                        break
                    time.sleep(0.05)
            self.assertEqual(app.RUN.state, "done", app.RUN.error)
            text = app.RUN.result["text"]
            self.assertIn("DEMO-0001", text)
            self.assertIn("XXXX XXXX 9012", text)
            self.assertNotIn("1254567", out.getvalue())                    # nothing sensitive on stdout


if __name__ == "__main__":
    unittest.main()
