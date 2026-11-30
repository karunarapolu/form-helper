"""Offline checks: python -m unittest -v   (the Chromium test is skipped if `playwright install chromium` was not run)."""
import io
import re
import unittest

from PIL import Image

from form_helper import app, files, forms, locators


def sample(key):
    """Answers that switch on every optional branch of a form."""
    v = {}
    for f in forms.FORMS[key]["fields"]:
        v[f["id"]] = ",".join(o for o, _ in f["options"]) if f["kind"] == "multi" else f["options"][0][0] if f["options"] else "x"
    return v


def walk(actions):
    for op, *a in actions:
        if op == "when":
            yield from walk(a[1])
            yield from walk(a[2])
        else:
            yield op.removeprefix("try_"), a


class Selectors(unittest.TestCase):
    def test_every_selector_parses(self):
        for key in ("form6", "form8"):
            for name, specs in forms.FORMS[key]["sel"].items():
                for spec in specs:
                    locators.parse(spec.replace("{label}", "Name"))

    def test_every_plan_key_exists(self):
        for key in ("form6", "form8"):
            form = forms.FORMS[key]
            runs = [dict(sample(key), correction_type=o) for o, _ in forms.FIELDS8[3]["options"]] if key == "form8" else [sample(key)]
            for values in runs:
                self.check_plan(key, form, values)

    def check_plan(self, key, form, values):
        for sec, actions in form["plan"](values):
            for op, a in walk(actions):
                if op == "pick":  # try every answer the person can give
                    keys = [f"{a[0]}{o}{a[2] if len(a) > 2 else ''}" for f in form["fields"] if f["id"] == a[1] for o, _ in f["options"]]
                else:
                    keys = [a[0]] if op != "manual" else []
                for k in keys:
                    self.assertIn(f"{sec}.{k}", form["sel"], f"{key}: {sec}.{k}")
                for fid in ([a[1]] if op in ("set", "pick") else []):
                    self.assertIn(fid, {f["id"] for f in form["fields"]}, fid)
        for k in (f"{form['final']}.captcha_input", f"{form['final']}.preview_and_submit", "final.submit"):
            self.assertIn(k, form["sel"])

    def test_outline_lists_filled_fields(self):
        steps = forms.outline("form6", sample("form6"))
        self.assertEqual(steps[0]["id"], "signin")
        self.assertTrue(any(c["id"] == "surname" for s in steps for c in s["children"]))


class Files(unittest.TestCase):
    def png(self, size, mode="RGBA"):
        out = io.BytesIO()
        Image.effect_noise(size, 80).convert(mode).save(out, "PNG")
        return out.getvalue()

    def test_photo_is_resized_jpeg_under_limit(self):
        got = files.prepare(self.png((3000, 2000)), "photo", photo=True)
        img = Image.open(io.BytesIO(got["buffer"]))
        self.assertEqual((img.format, img.size, got["mimeType"]), ("JPEG", files.PHOTO_PX, "image/jpeg"))
        self.assertLessEqual(len(got["buffer"]), files.MAX)

    def test_large_proof_is_shrunk_under_2mb(self):
        got = files.prepare(self.png((4000, 4000)), "age_proof")
        self.assertLessEqual(len(got["buffer"]), files.MAX)

    def test_pdf_rules(self):
        self.assertEqual(files.prepare(b"%PDF-1.4 x", "p")["mimeType"], "application/pdf")
        with self.assertRaises(ValueError):
            files.prepare(b"%PDF-1.4 x", "photo", photo=True)
        with self.assertRaises(ValueError):
            files.prepare(b"%PDF-" + b"0" * files.MAX, "p")
        with self.assertRaises(ValueError):
            files.prepare(b"not an image", "p")


class Web(unittest.TestCase):
    def setUp(self):
        self.c = app.app.test_client()
        self.h = {"X-CSRF-Token": re.search(r'name="csrf" content="([^"]+)"', self.c.get("/").get_data(as_text=True)).group(1)}

    def post(self, path, body=None, **kw):
        r = self.c.post(path, json=body, headers=self.h, **kw)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()

    def test_csrf_required(self):
        self.assertEqual(self.c.post("/api/pick", json={"form": "form6"}).status_code, 403)

    def test_status_flow_to_review_and_masking(self):
        self.post("/api/pick", {"form": "status"})
        self.post("/api/answer", {"value": "9876543210"})
        self.post("/api/answer", {"value": "REF123456789"})
        d = self.post("/api/answer", {"value": ""})  # optional state skipped
        self.assertEqual(d["stage"], "review")
        self.assertNotIn("REF123456789", d["main"].replace('data-full="REF123456789"', ""))  # masked unless revealed
        self.assertIn("RE•••••••789", d["main"])

    def test_validation_and_required(self):
        self.post("/api/pick", {"form": "form6"})
        self.post("/api/answer", {"value": "9876543210"})
        self.assertIn("This one is needed", self.post("/api/answer", {"value": ""})["main"])

    def test_upload_resizes_in_memory(self):
        self.post("/api/pick", {"form": "form6"})
        for i in range(6):  # login_id .. surname(optional) -> photo is question 7
            self.post("/api/answer", {"value": "Delhi" if i else "9876543210"})
        buf = io.BytesIO()
        Image.new("RGB", (1200, 900), "red").save(buf, "PNG")
        r = self.c.post("/api/upload", data=buf.getvalue(), headers={**self.h, "Content-Type": "image/png", "X-Name": "me.png"})
        self.assertEqual(r.status_code, 200)
        sid = self.c.get_cookie("sid").value
        self.assertEqual(app.SESSIONS[sid]["files"]["photo"]["mimeType"], "image/jpeg")


try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "playwright missing")
class Browser(unittest.TestCase):
    def test_find_put_choose(self):
        try:
            pw = sync_playwright().start()
            browser = pw.chromium.launch()
        except Exception:
            self.skipTest("chromium not installed")
        try:
            page = browser.new_page()
            page.set_content("""<div class=box>H. Present Address Details<label>PIN Code <input id=pin></label>
              <select id=s><option value="">-</option><option value=KA>Karnataka</option></select>
              <input type=checkbox value=Self><input type=checkbox value=Self><button>Next</button></div>""")
            locators.put(locators.find(page, ["locator('.box').filter({ hasText: 'H. Present Address Details' }).get_by_label('PIN Code')"]), "560001")
            locators.put(locators.find(page, ["#s"]), "karnataka")
            locators.put(locators.find(page, ['input[type="checkbox"][value="Self"].first()']), None)
            locators.tap(locators.find(page, ["get_by_role('button', name='Next')"]))
            self.assertEqual(page.input_value("#pin"), "560001")
            self.assertEqual(page.input_value("#s"), "KA")
            self.assertTrue(page.locator("input[type=checkbox]").first.is_checked())
            with self.assertRaises(locators.NotFound):
                locators.find(page, ["#missing"], wait=500)
        finally:
            browser.close()
            pw.stop()


@unittest.skipUnless(sync_playwright, "playwright missing")
class Runner(unittest.TestCase):
    def test_section_fill_and_handshake(self):
        import threading
        import time

        from form_helper import runner
        try:
            pw = sync_playwright().start()
            browser = pw.chromium.launch()
        except Exception:
            self.skipTest("chromium not installed")
        try:
            page = browser.new_page()
            page.set_content("""<input id=firstB><input id=fNameR><input id=upload-image type=file>
              <button onclick="document.title='moved'" aria-label="Move to Part C , Next">Next</button>""")
            values = {"first_middle_name": "Asha", "photo": "me.jpg"}
            run = runner.Run.__new__(runner.Run)  # no thread, no real browser: just the pieces do() uses
            run.page, run.values, run.form = page, values, forms.FORMS["form6"]
            run.files, run.labels = {"photo": files.prepare(b"%PDF-1", "photo")}, {}
            run.steps, run.prompt, run.state = forms.outline("form6", values), None, "running"
            run._answers, run._stop = runner.queue.Queue(), threading.Event()
            for act in forms.plan6(values)[1][1]:  # Part B
                runner.do(run, "B", act)
            self.assertEqual(page.input_value("#firstB"), "Asha")
            self.assertEqual(page.title(), "moved")
            # a missing element pauses for the person; answering lets it continue
            def person():
                while not run.prompt:
                    time.sleep(0.2)
                run.answer("ok")
            threading.Thread(target=person, daemon=True).start()
            runner.do(run, "A", ("set", "state", "first_middle_name"))  # no #stateCode on this page
            self.assertEqual(run.state, "running")
        finally:
            browser.close()
            pw.stop()


if __name__ == "__main__":
    unittest.main()
