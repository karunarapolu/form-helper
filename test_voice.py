"""Voice checks, no browser and no Sarvam key needed:  python -m unittest test_voice -v"""
import threading
import time
import unittest
from unittest import mock

import app
import runner
import voice


def prompt(**kw):
    return dict(dict(seq=1, field="x", label="L", type="text", options=[], optional=False, hint="", pattern=None,
                     default="", items=None), **kw)


class Interpret(unittest.TestCase):
    def test_routing(self):
        for said, key in [("I want to fill form 6", "form6"), ("I need to register as a new voter", "form6"),
                          ("correct my name", "form8"), ("form eight please", "form8"),
                          ("check the status of my application", "status"), ("track form 6 application", "status"),
                          ("I need form 7 to delete a name", None), ("what is the weather", None)]:
            self.assertEqual(voice.route(said), key, said)

    def test_select_and_multi(self):
        self.assertEqual(voice.interpret(prompt(type="select", options=["Assembly Constituency", "Parliamentary Constituency"]), "assembly"),
                         ("Assembly Constituency", None))
        self.assertEqual(voice.interpret(prompt(type="select", options=["Male", "Female", "Third gender"]), "I am female.")[0], "Female")
        self.assertEqual(voice.interpret(prompt(type="select", options=["Self", "Relative"]), "banana")[1], "nomatch")
        self.assertEqual(voice.interpret(prompt(type="multi", options=["Name", "Gender", "Address", "Photo"]), "name and address"),
                         (["Name", "Address"], None))

    def test_digits_dates_email(self):
        self.assertEqual(voice.interpret(prompt(type="tel"), "9 8 7 six five 4 3 2 1 0.")[0], "9876543210")
        self.assertEqual(voice.interpret(prompt(field="epic_number", pattern=r"[A-Za-z]{3}\d{7}"), "A B C 1 2 3 4 5 6 7")[0], "ABC1234567")
        self.assertEqual(voice.interpret(prompt(type="date"), "15th August 1999")[0], "1999-08-15")
        self.assertEqual(voice.interpret(prompt(type="date"), "15/08/1999")[0], "1999-08-15")
        self.assertEqual(voice.interpret(prompt(type="date"), "someday")[1], "date")
        self.assertEqual(voice.interpret(prompt(field="resident_since"), "April 2019")[0], "04-2019")
        self.assertEqual(voice.interpret(prompt(field="email_id", optional=True), "ravi dot kumar at gmail dot com")[0], "ravi.kumar@gmail.com")

    def test_text_skip_and_silence(self):
        self.assertEqual(voice.interpret(prompt(), "my surname is sharma"), ("Sharma", None))
        self.assertEqual(voice.interpret(prompt(optional=True), "skip"), (None, None))
        self.assertEqual(voice.interpret(prompt(optional=False), "skip")[0], "Skip")  # a required question has no skip
        self.assertEqual(voice.interpret(prompt(), "   ")[1], "again")

    def test_review_commands(self):
        items = [dict(i=0, field="a", label="First and middle name", edit=True), dict(i=1, field="b", label="Surname", edit=True),
                 dict(i=2, field="c", label="Gender", edit=False)]
        review = lambda said: voice.interpret(prompt(type="review", items=items), said)
        self.assertEqual(review("yes, continue"), ("continue", None))
        self.assertEqual(review("change the first name"), ("0", None))
        self.assertEqual(review("change surname"), ("1", None))
        self.assertEqual(review("change 2"), ("1", None))
        self.assertEqual(review("change gender")[1], "cant_edit")
        self.assertEqual(review("change")[1], "which")

    def test_speech(self):
        self.assertEqual(voice.spoken(dict(field="mobile_number", value="9876543210"), "en"), "9 8 7 6 5 4 3 2 1 0")
        self.assertEqual(voice.spoken(dict(field="date_of_birth", value="1999-08-15"), "en"), "15 August 1999")
        self.assertEqual(voice.spoken(dict(field="aadhaar_number", value="XXXX XXXX 1234"), "en"), "ending 1 2 3 4")
        view = dict(state="waiting", prompt=prompt(seq=7, type="select", label="Gender", options=["Male", "Female"], optional=True))
        self.assertEqual(voice.say(view, "en"), "Gender. Options: Male, Female. You can say skip.")
        self.assertTrue(voice.listens(prompt()) and not voice.listens(prompt(field="captcha")) and not voice.listens(prompt(type="file")))
        self.assertEqual(voice.stt_mode("hi", prompt()), "translit")
        self.assertEqual(voice.stt_mode("hi", prompt(type="tel")), "translate")
        self.assertEqual(voice.stt_mode("en", prompt()), "transcribe")


class FakeButton:
    clicks = 0

    def click(self):
        FakeButton.clicks += 1


class FakeMarker:
    def wait_for(self, **kw):
        pass


class SectionReview(unittest.TestCase):
    """The review before Next: answers are read back, one is corrected (and refilled), then Next is pressed."""

    def test_edit_then_continue(self):
        for patch in (mock.patch.object(runner.Run, "_main"), mock.patch.object(runner.Run, "_pump", lambda self: time.sleep(0.005))):
            patch.start()
            self.addCleanup(patch.stop)
        run = runner.Run("t", "T", ["Part B"], None, voice=True)
        filled, FakeButton.clicks = {}, 0

        class Box:
            def __init__(self, name): self.name = name
            def fill(self, v): filled[self.name] = v

        def flow():
            runner._ctx.run = run
            runner.step("Part B")
            runner.ask_fill(Box("first"), "first_and_middle_name", "First and middle name")
            runner.ask_fill(Box("surname"), "surname", "Surname")
            runner.ask_user("who", "Direct question", "select", ["a", "b"])  # no locator: shown, cannot be changed
            runner.ask_user("captcha", "Captcha")                              # never read back
            runner.next_part(FakeButton(), FakeMarker(), "Part B")

        worker = threading.Thread(target=flow, daemon=True)
        worker.start()

        def answer(expect, value):
            for _ in range(400):
                p = run.prompt
                if p and p["type"] == expect["type"] and p["label"] == expect["label"]:
                    self.assertIsNone(run.submit(p["seq"], value))
                    return p
                time.sleep(0.01)
            self.fail(f"never asked {expect}")

        answer(dict(type="text", label="First and middle name"), "Ravi")
        answer(dict(type="text", label="Surname"), "Sharmaa")
        answer(dict(type="select", label="Direct question"), "a")
        answer(dict(type="text", label="Captcha"), "xyz12")
        review = answer(dict(type="review", label="Part B"), "1")  # fix the surname
        self.assertEqual([(i["label"], i["shown"], i["edit"]) for i in review["items"]],
                         [("First and middle name", "Ravi", True), ("Surname", "Sharmaa", True), ("Direct question", "a", False)])
        self.assertEqual(FakeButton.clicks, 0)  # Next has not been pressed yet
        again = answer(dict(type="text", label="Surname"), "Sharma")
        self.assertFalse(again["optional"])
        review = answer(dict(type="review", label="Part B"), "continue")
        self.assertEqual(review["items"][1]["shown"], "Sharma")
        worker.join(5)
        self.assertEqual(filled, {"first": "Ravi", "surname": "Sharma"})  # the corrected value was filled again
        self.assertEqual(FakeButton.clicks, 1)

    def test_review_rejects_unchangeable_item_and_typing_mode_skips_review(self):
        with mock.patch.object(runner.Run, "_main"):
            run = runner.Run("t", "T", ["A"], None, voice=True)
        run.prompt = dict(seq=1, type="review", options=[], optional=False, pattern=None, hint="", items=[
            dict(i=0, edit=True), dict(i=1, edit=False)])
        self.assertEqual(run.submit(1, "1"), "This one is needed.")
        self.assertIsNone(run.submit(1, "0"))
        with mock.patch.object(runner.Run, "_main"):
            typing = runner.Run("t", "T", ["A"], None)
        typing.entries = [dict(field="f")]
        typing.review("A")  # returns at once: typing runs never get a review prompt
        self.assertIsNone(typing.prompt)


class Routes(unittest.TestCase):
    def setUp(self):
        self.c = app.app.test_client()
        self.h = {"X-Saarthi": "1"}
        app.RUN = None
        p = mock.patch.object(app.sarvam, "KEY", "test-key")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(setattr, app, "RUN", None)

    def hear(self, said, seq=0, lang="en"):
        with mock.patch.object(app.sarvam, "transcribe", return_value=said):
            return self.c.post(f"/api/voice/hear?lang={lang}", data=b"audio", headers={**self.h, "X-Seq": str(seq)},
                               content_type="audio/webm;codecs=opus")

    def test_typing_routes_still_there(self):
        self.assertEqual(self.c.get("/typing").status_code, 200)
        self.assertIn("/typing", self.c.get("/").get_data(as_text=True))
        self.assertEqual(self.c.get("/workspace").status_code, 302)

    def test_greeting_and_routing(self):
        state = self.c.get("/api/voice/state?lang=hi").get_json()
        self.assertEqual((state["turn"], state["listen"]), ("route", True))
        self.assertIn("सारथी", state["say"])
        unsupported = self.hear("I need form 7").get_json()
        self.assertEqual(unsupported["problem"], "unsupported")
        self.assertIn("not supported", unsupported["say"])
        with mock.patch.object(app, "launch", return_value=app.form6) as launch:
            started = self.hear("fill form 6").get_json()
        launch.assert_called_once_with("form6", spoken=True)
        self.assertEqual(started["started"], "form6")

    def test_answer_goes_to_the_open_prompt(self):
        with mock.patch.object(runner.Run, "_main"):
            run = app.RUN = runner.Run("t", "T", ["A"], None, voice=True)
        run.prompt = prompt(seq=3, field="mobile_number", type="tel", pattern=r"[6-9]\d{9}", hint="A 10-digit mobile number.")
        bad = self.hear("one two three", seq=3).get_json()
        self.assertEqual(bad["problem"], "invalid")
        self.assertIn("10-digit", bad["say"])
        self.assertEqual(self.hear("whatever", seq=2).status_code, 409)  # a stale question
        self.assertEqual(self.hear("9 8 7 6 5 4 3 2 1 0", seq=3).get_json()["ok"], True)
        self.assertEqual(run._answer, "9876543210")
        state = self.c.get("/api/voice/state").get_json()
        self.assertEqual(state["turn"], "p3")

    def test_needs_key_and_known_audio_type(self):
        with mock.patch.object(app.sarvam, "KEY", ""):
            self.assertEqual(self.c.post("/api/voice/hear", data=b"a", headers=self.h, content_type="audio/webm").status_code, 503)
        self.assertEqual(self.c.post("/api/voice/hear", data=b"a", headers=self.h, content_type="text/plain").status_code, 415)
        self.assertEqual(self.c.post("/api/voice/say", json={"text": "hi"}).status_code, 403)  # no X-Saarthi header


if __name__ == "__main__":
    unittest.main()
