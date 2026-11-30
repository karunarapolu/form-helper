"""Voice checks, no browser and no Sarvam key needed:  python -m tests.test_voice -v"""
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from form_helper import app, runner, voice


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


class Decide(unittest.TestCase):
    def test_yes_no_and_embedded_correction(self):
        for said in ["yes", "Yes, that's correct", "haan", "sahi hai", "avnu", "avunu", "ok"]:
            self.assertEqual(voice.decide(said), (True, ""), said)
        for said, rest in [("no", ""), ("not correct", ""), ("sahi nahi hai", ""), ("No, it's Sharma", "Sharma"),
                           ("that's wrong, it's 5 not 3", "5 not 3"), ("galat", "")]:
            self.assertEqual(voice.decide(said), (False, rest), said)
        for said in ["maybe", "yes my name is ravi", ""]:
            self.assertEqual(voice.decide(said)[0], None, said)


class FixLocal(unittest.TestCase):
    aadhaar = prompt(field="aadhaar_number", type="tel", pattern=r"\d{12}")
    epic = prompt(field="epic_number", pattern=r"[A-Za-z]{3}\d{7}")

    def test_numbers(self):
        cur = "123456789012"
        for said, want in [("third digit is five", "125456789012"), ("change the 3rd digit to 5", "125456789012"),
                           ("digit 3 is 5", "125456789012"), ("last digit 7", "123456789017"),
                           ("last two digits are 4 5", "123456789045"), ("first two digits 9 8", "983456789012"),
                           ("replace 3 with 9", "129456789012"), ("it should be 9 instead of 3", "129456789012"),
                           ("9 8 7 6 5 4 3 2 1 0 1 2", "987654321012")]:
            self.assertEqual(voice.correct(self.aadhaar, cur, said), (want, None), said)
        self.assertEqual(voice.correct(self.aadhaar, cur, "last digit oh")[1], "ambiguous")  # O or zero: ask
        self.assertEqual(voice.correct(self.aadhaar, cur, "replace 1 with 9")[1], "invalid")  # 1 occurs twice: nothing guessed
        self.assertEqual(voice.correct(self.aadhaar, cur, "twelfth digit is 3 and 4")[1], "invalid")

    def test_epic(self):
        self.assertEqual(voice.correct(self.epic, "ABC1234567", "first letter is x"), ("XBC1234567", None))
        self.assertEqual(voice.correct(self.epic, "ABC1234567", "my epic number is x y z 9 8 7 6 5 4 3"), ("XYZ9876543", None))
        self.assertEqual(voice.correct(self.epic, "ABC1234567", "last digit nine"), ("ABC1234569", None))

    def test_pattern_id_is_extracted_from_a_sentence(self):
        self.assertEqual(voice.interpret(self.epic, "my epic number is a b c 1 2 3 4 5 6 7")[0], "ABC1234567")
        self.assertEqual(voice.interpret(prompt(field="reference_number"), "my reference number is a b c 1 2 3")[0], "ABC123")

    def test_choices_are_matched_again_not_sent_to_the_model(self):
        p = prompt(type="select", options=["Male", "Female"])
        with mock.patch.object(voice.sarvam, "extract") as llm:
            self.assertEqual(voice.correct(p, "Male", "female"), ("Female", None))
        llm.assert_not_called()


class Classification(unittest.TestCase):
    def test_every_typed_field_is_listed_once(self):
        """A new ask_fill / ask_auto field must be put on one of the two lists in voice.py (unlisted = sensitive = local only)."""
        import re
        seen = {"login_id"}
        for name in ("form6.py", "form8.py", "check_status.py", "demo.py"):
            with open(Path(voice.__file__).with_name(name), encoding="utf-8") as f:
                seen |= set(re.findall(r'ask_(?:fill|auto)\(.*?,\s*"(\w+)",\s*"', f.read(), re.S))
        self.assertGreater(len(seen), 40)  # the regex really found the flows' fields
        self.assertEqual(seen - voice.SENSITIVE_FIELDS - voice.NON_SENSITIVE_FIELDS, set())
        self.assertFalse(voice.SENSITIVE_FIELDS & voice.NON_SENSITIVE_FIELDS)
        self.assertTrue(all(voice.is_sensitive(f) for f in ("aadhaar_number", "epic_number", "epic_no", "family_epic", "login_id", "unlisted")))
        self.assertFalse(any(voice.is_sensitive(f) for f in ("reference_number", "surname", "mobile_number", "date_of_birth")))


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

    def run_with(self, p):
        with mock.patch.object(runner.Run, "_main"):
            run = app.RUN = runner.Run("t", "T", ["A"], None, voice=True)
        run.prompt = p
        return run

    def hear(self, said, seq=0, lang="en"):
        with mock.patch.object(app.sarvam, "transcribe", return_value=said):
            return self.c.post(f"/api/voice/hear?lang={lang}", data=b"audio", headers={**self.h, "X-Seq": str(seq)},
                               content_type="audio/webm;codecs=opus")

    def test_typing_routes_still_there(self):
        self.assertEqual(self.c.get("/typing").status_code, 200)
        landing = self.c.get("/").get_data(as_text=True)
        self.assertIn("Making Digital Bharat accessible", landing)
        self.assertIn('href="/assistant">Use Saarthi', landing)
        assistant = self.c.get("/assistant")
        self.assertEqual(assistant.status_code, 200)
        self.assertEqual(self.c.get("/workspace").location, "/assistant")

    def test_greeting_and_routing(self):
        state = self.c.get("/api/voice/state?lang=hi").get_json()
        self.assertEqual((state["turn"], state["listen"]), ("route", True))
        self.assertIn("सारथी", state["say"])
        unsupported = self.hear("I need form 7").get_json()
        self.assertEqual(unsupported["problem"], "unsupported")
        self.assertIn("not supported", unsupported["say"])
        with mock.patch.object(app, "launch", return_value=app.form6) as launch:
            asked = self.hear("fill form 6").get_json()
            self.assertTrue(asked["confirm"])
            launch.assert_not_called()  # nothing starts before the yes
            started = self.hear("avnu").get_json()
        launch.assert_called_once_with("form6", spoken=True)
        self.assertEqual(started["started"], "form6")

    def test_answer_is_read_back_and_submitted_only_after_yes(self):
        run = self.run_with(prompt(seq=3, field="mobile_number", type="tel", pattern=r"[6-9]\d{9}", hint="A 10-digit mobile number."))
        bad = self.hear("one two three", seq=3).get_json()
        self.assertEqual(bad["problem"], "invalid")
        self.assertIn("10-digit", bad["say"])
        self.assertEqual(self.hear("whatever", seq=2).status_code, 409)  # a stale question
        read_back = self.hear("9 8 7 6 5 4 3 2 1 0", seq=3).get_json()
        self.assertTrue(read_back["confirm"])
        self.assertIn("9 8 7 6 5 4 3 2 1 0", read_back["say"])
        self.assertIsNone(run._answer)  # not submitted yet
        self.assertTrue(self.hear("hmm", seq=3).get_json()["confirm"])  # unclear: asked again, still nothing submitted
        self.assertIsNone(run._answer)
        self.assertEqual(self.hear("yes", seq=3).get_json()["ok"], True)
        self.assertEqual(run._answer, "9876543210")
        self.assertEqual(self.c.get("/api/voice/state").get_json()["turn"], "p3")

    def test_wrong_value_is_fixed_by_the_model_only_for_non_sensitive_fields(self):
        run = self.run_with(prompt(seq=5, field="surname", label="Surname"))
        with mock.patch.object(voice.sarvam, "extract", return_value="Sharma") as llm:
            self.assertTrue(self.hear("sharmaa", seq=5).get_json()["confirm"])  # capture: code only
            llm.assert_not_called()
            asked = self.hear("no", seq=5).get_json()                            # a bare no: ask for the value, still no model
            llm.assert_not_called()
            self.assertIn("correct value", asked["say"])
            self.assertIn("I heard: Sharma", self.hear("it should be sharma", seq=5).get_json()["say"])
            instruction, said = llm.call_args.args
            self.assertIn("Sharmaa", instruction)  # the old value and the field are in the prompt
            self.assertIn("Surname", instruction)
            self.assertEqual(llm.call_count, 1)
            self.assertIsNone(run._answer)
            self.assertEqual(self.hear("yes", seq=5).get_json()["ok"], True)   # confirmation: no model
            self.assertEqual(llm.call_count, 1)
        self.assertEqual(run._answer, "Sharma")

    def test_no_with_the_correction_in_the_same_breath_and_loop_until_yes(self):
        run = self.run_with(prompt(seq=5, field="mobile_number", type="tel", label="Mobile number", pattern=r"[6-9]\d{9}", hint="A 10-digit mobile number."))
        with mock.patch.object(voice.sarvam, "extract", side_effect=["9876543215", "98765"]) as llm:
            self.hear("9 8 7 6 5 4 3 2 1 0", seq=5)
            self.assertIn("9 8 7 6 5 4 3 2 1 5", self.hear("no, the last digit is 5", seq=5).get_json()["say"])
            bad = self.hear("no, it is 98765", seq=5).get_json()   # model's answer fails the pattern: said so, nothing submitted
            self.assertEqual(bad["problem"], "invalid")
            self.assertIn("10-digit", bad["say"])
            self.assertIsNone(run._answer)
            self.assertEqual(self.hear("yes", seq=5).get_json()["ok"], True)  # confirms the last good candidate
        self.assertEqual(run._answer, "9876543215")

    def test_sensitive_value_never_reaches_the_model_nor_stdout(self):
        import contextlib, io
        run = self.run_with(prompt(seq=2, field="aadhaar_number", type="tel", label="Aadhaar number", pattern=r"\d{12}"))
        out = io.StringIO()
        with mock.patch.object(voice.sarvam, "extract") as llm, contextlib.redirect_stdout(out):
            self.hear("1 2 3 4 5 6 7 8 9 0 1 2", seq=2)
            self.hear("no", seq=2)
            self.assertIn("1 2 5 4 5 6 7 8 9 0 1 2", self.hear("third digit is five", seq=2).get_json()["say"])
            self.hear("no, 9 9 9 9 9 9 9 9 9 9 9 9", seq=2)
            self.assertEqual(self.hear("yes", seq=2).get_json()["ok"], True)
        llm.assert_not_called()
        self.assertEqual(run._answer, "999999999999")
        self.assertNotIn("9999", out.getvalue())

    def test_model_failure_falls_back_to_code_and_logs_status_only(self):
        import contextlib, io, requests
        run = self.run_with(prompt(seq=1, field="surname", label="Surname"))
        err = requests.HTTPError("boom 123456789012", response=mock.Mock(status_code=500, text="echoed 123456789012"))
        out = io.StringIO()
        with mock.patch.object(voice.sarvam, "extract", side_effect=err), contextlib.redirect_stdout(out):
            self.hear("sharmaa", seq=1)
            self.assertIn("I heard: Sharma.", self.hear("no, it's sharma", seq=1).get_json()["say"])
        self.assertIn("500", out.getvalue())
        self.assertNotIn("123456789012", out.getvalue())

    def test_choice_is_confirmed_and_continue_is_not(self):
        run = self.run_with(prompt(seq=4, field="gender", type="select", options=["Male", "Female"], label="Gender"))
        self.assertTrue(self.hear("male", seq=4).get_json()["confirm"])
        self.assertTrue(self.hear("no", seq=4).get_json()["confirm"])        # asks the question again, with options
        self.assertIn("I heard: Female", self.hear("female", seq=4).get_json()["say"])
        self.assertEqual(self.hear("correct", seq=4).get_json()["ok"], True)
        self.assertEqual(run._answer, "Female")
        run = self.run_with(prompt(seq=6, field="verify_manually", type="ok", label="Press Continue"))
        self.assertEqual(self.hear("continue", seq=6).get_json()["ok"], True)  # no read-back for 'ok'

    def test_needs_key_and_known_audio_type(self):
        with mock.patch.object(app.sarvam, "KEY", ""):
            self.assertEqual(self.c.post("/api/voice/hear", data=b"a", headers=self.h, content_type="audio/webm").status_code, 503)
        self.assertEqual(self.c.post("/api/voice/hear", data=b"a", headers=self.h, content_type="text/plain").status_code, 415)
        self.assertEqual(self.c.post("/api/voice/say", json={"text": "hi"}).status_code, 403)  # no X-Saarthi header


if __name__ == "__main__":
    unittest.main()
