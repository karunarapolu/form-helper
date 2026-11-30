"""Demo: the same confirm-and-correct voice flow as form8.py, on a practice form served by this app (demo/index.html).
Nothing real is touched: no portal, no OTP, no stored record. Selectors live in selectors/demo.json.

Same pattern as form8.py and check_status.py: TITLE / SUBTITLE / STEPS / run(page), registered in app.FLOWS.
"""
import os
import re

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .locators import find, load
from .runner import ask_fill, ask_upload, ask_user, finish, next_part, step

SEL, _ = load("demo.json")
TITLE, SUBTITLE = "Demo", "Practice run on a local form: nothing real is touched"
STEPS = ["Open form", "Part A · Your details", "Part B · Aadhaar correction", "Captcha", "Review & submit"]
CAPTCHA = "7K3QX"  # the text shown by demo/index.html (tests/test_demo.py keeps the two in step)
EMAIL = r"[^@\s]+@[^@\s]+\.[^@\s]+"
UPLOAD_HINT = "JPG, PNG or PDF, up to 2 MB."


def url():
    """The portal is a route of this same Flask app; the run's own browser opens it on this machine."""
    return f"http://127.0.0.1:{os.environ.get('PORT') or 8080}/demo-portal"


def check(form, proof):
    """What the portal's Submit does (called by app.py). -> (error text or None, confirmation). Nothing is stored or logged."""
    if not form.get("name", "").strip():
        return "Name is needed.", None
    if not re.fullmatch(EMAIL, form.get("email", "")):
        return "Enter a valid email.", None
    if not re.fullmatch(r"\d{12}", form.get("aadhaar", "")):
        return "Aadhaar must be 12 digits.", None
    if not form.get("new_name", "").strip():
        return "The corrected name is needed.", None
    if not proof or not proof.filename:
        return "Upload the proof document.", None
    if form.get("captcha", "") != CAPTCHA:
        return "The captcha does not match.", None
    return None, dict(reference="DEMO-0001", message=f"Aadhaar XXXX XXXX {form['aadhaar'][-4:]}. This was a practice run: nothing was sent anywhere.")


def run(page):
    at = lambda key: find(page, SEL[key])

    step("Open form")
    page.goto(url(), wait_until="load", timeout=15000)

    step("Part A · Your details")
    ask_fill(at("part_a.name"), "name_of_applicant", "Full name")
    ask_fill(at("part_a.email"), "email_id", "Email", pattern=EMAIL, hint="An email address such as name@example.com.")
    ask_fill(at("part_a.aadhaar"), "aadhaar_number", "Aadhaar number", "tel", pattern=r"\d{12}", hint="12 digits, no spaces.")
    next_part(at("part_a.next"), at("part_b.box"), "Part A")

    step("Part B · Aadhaar correction")
    ask_fill(at("part_b.new_name"), "new_first_name", "Name as it should appear on Aadhaar")
    ask_upload(at("part_b.proof"), "demo_proof_file", "Upload the proof of the correct name", hint=UPLOAD_HINT)
    next_part(at("part_b.next"), at("part_c.box"), "Part B")

    step("Captcha")
    captcha = ask_user("captcha", "Enter the CAPTCHA shown in the live browser", hint="Type the characters from the box in the live browser.")
    at("part_c.captcha").fill(captcha)
    at("part_c.next").click()
    at("review.box").wait_for(state="visible")

    step("Review & submit")
    ask_user("confirm_submit", "Check the preview in the live browser. Type SUBMIT to submit this practice form.",
             pattern=r"SUBMIT", hint="Type exactly SUBMIT, in capitals.")
    while True:
        at("review.next").click()
        try:
            at("result.box").wait_for(state="visible", timeout=5000)
            break
        except PlaywrightTimeoutError:  # e.g. a wrong captcha: the portal shows why
            ask_user("retry", f"The portal said: {at('review.error').inner_text()} Fix it in the live browser, "
                              "then press Continue to submit again.", "ok")
    finish(text=at("result.box").inner_text())
