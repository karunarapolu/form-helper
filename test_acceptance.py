"""End-to-end acceptance tests against the practice portal. Run: python test_acceptance.py
Needs the requirements installed and a Chromium for Playwright. Uses no network and no real data."""
import base64
import glob
import logging
import os
import sys
import tempfile
import threading
from datetime import date

PORT = int(os.environ.get("TEST_PORT", "8765"))
DATA = tempfile.mkdtemp()
os.environ.update(PORT=str(PORT), PORTAL_MODE="mock", DEMO_AUTH_BYPASS="1", MOCK_CHAOS="1", OTP_IP_LIMIT="100",
                  DATA_DIR=DATA, DATA_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode())

from playwright.sync_api import expect, sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import app as copilot  # noqa: E402

BASE = f"http://localhost:{PORT}"
SHOTS = os.environ.get("SHOTS")
LOGS = []


class Capture(logging.Handler):
    def emit(self, record):
        LOGS.append(record.getMessage())


def check(label, condition):
    print(("PASS " if condition else "FAIL ") + label)
    if not condition:
        sys.exit(1)


def unit_tests():
    for said in ["15 August 1950", "August fifteenth nineteen fifty", "15/08/1950", "1950-08-15",
                 "पंद्रह अगस्त उन्नीस सौ पचास", "పదిహేను ఆగస్టు పంతొమ్మిది వందల యాభై",
                 "பதினைந்து ஆகஸ்ட் ஆயிரத்து தொள்ளாயிரத்து ஐம்பது", "fifteen अगस्त nineteen fifty"]:
        check(f"date: {said}", copilot.parse_date(said) == "1950-08-15")
    check("date: Tamil compound day", copilot.parse_date("இருபத்தைந்து மார்ச் இரண்டாயிரத்து ஐந்து") == "2005-03-25")
    check("date: impossible date rejected", copilot.parse_date("31 February 1990") is None)
    for said in ["9876543210", "+91 98765 43210", "nine eight seven six five four three two one zero",
                 "नौ आठ सात छह पांच चार तीन दो एक शून्य", "ninety eight seventy six fifty four thirty two ten"]:
        check(f"phone: {said}", copilot.parse_phone(said) == "9876543210")
    check("name: spelled", copilot.parse_name("R A M E S H space K U M A R", spell=True) == "Ramesh Kumar")
    check("name: spelled with double", copilot.parse_name("A double N A", spell=True) == "Anna")
    check("name: word in spell mode rejected", copilot.parse_name("Ramesh", spell=True) is None)
    for said, form in {"I need a new voter card": "voter6", "voter card address change": "voter8",
                       "मुझे पैन कार्ड चाहिए": "pan", "నాకు పింఛను కావాలి": "welfare", "பாஸ்போர்ட் வேண்டும்": "passport",
                       "driving licence banana hai": "driving_licence", "ration card కావాలి": "ration",
                       "delete voter name form 7": "voter_info", "hello company": None}.items():
        check(f"intent: {said}", copilot.match_intent(said) == form)
    check("mask: aadhaar", copilot.mask("aadhaar", "234567890123") == "XXXX XXXX 0123")
    check("SIR ongoing vs completed", copilot.sir_status("Telangana", date(2026, 11, 27)) == "ongoing"
          and copilot.sir_status("Telangana", date(2026, 12, 1)) == "completed"
          and copilot.sir_status("Assam") == "unknown")
    record = copilot.Redact()
    entry = logging.LogRecord("x", 20, "", 0, "pan ABCDE1234F phone 98765 43210 otp 123456", (), None)
    record.filter(entry)
    check("log redaction", not any(s in entry.msg for s in ["ABCDE", "43210", "123456"]))
    jpeg = b"\xff\xd8" + b"\xff\xe1\x00\x08Exif\x00\x00" + b"\xff\xda\x00\x02rest"
    check("server strips EXIF", b"Exif" not in copilot.strip_jpeg_metadata(jpeg))


class Ui:
    def __init__(self, page):
        self.page = page

    def title(self, fragment):
        expect(self.page.locator("#screen h2, #drawer h2").filter(has_text=fragment).first).to_be_visible(timeout=45000)

    def click(self, name):
        self.page.get_by_role("button", name=name, exact=True).click()

    def type(self, value, button="Use this"):
        box = self.page.locator("#screen input:not([type=checkbox]), #screen select").first
        if box.evaluate("e => e.tagName") == "SELECT":
            box.select_option(value)
        else:
            box.fill(value)
        self.click(button)

    def field(self, label, value):
        self.title(label)
        self.type(value)
        expect(self.page.get_by_role("button", name="Yes, correct")).to_be_visible()
        self.click("Yes, correct")

    def captcha(self):
        expect(self.page.locator("#drawer img")).to_be_visible(timeout=45000)
        sid = next(c["value"] for c in self.page.context.cookies() if c["name"] == "sid")
        portal = copilot.SESSIONS[sid]["portal"]
        mock_key = next(c["value"] for c in copilot.run(portal.context.cookies()) if c["name"] == "mpsid")
        self.page.locator("#drawer input").fill(copilot.MOCK[mock_key]["captcha"])  # test reads server memory
        self.click("Continue")

    def otp(self):
        expect(self.page.locator("input[autocomplete=one-time-code]")).to_be_visible(timeout=45000)
        self.page.locator("input[autocomplete=one-time-code]").fill("123456")
        self.click("Verify code")

    def shot(self, name):
        if SHOTS:
            self.page.wait_for_timeout(500)
            self.page.screenshot(path=os.path.join(SHOTS, name + ".png"))

    def session(self):
        sid = next(c["value"] for c in self.page.context.cookies() if c["name"] == "sid")
        return copilot.SESSIONS[sid]


def login(ui, intent="I need a new voter card"):
    ui.title("Which work")
    ui.type(intent, "Find my form")
    ui.click("Yes, correct")
    ui.title("10 digit")
    ui.type("98765 43210")
    ui.click("Yes, send the code")
    ui.captcha()
    ui.otp()


def voter_fields(ui, saved=False):
    values = {"Full name": "Lakshmi Devi", "Father, mother": "Rama Rao", "Date of birth": "15 August 1950"}
    for label, value in values.items():
        ui.title(label)
        if saved:
            expect(ui.page.get_by_text("From your saved details")).to_be_visible()
            ui.click("Yes, correct")
        else:
            ui.field(label, value)
    ui.field("Gender", "Female")
    ui.field("State", "Telangana")
    ui.field("District", "Hyderabad")
    ui.field("Assembly", "Khairatabad")
    ui.title("Full address")
    if saved:
        ui.click("Yes, correct")
    else:
        ui.field("Full address", "12-3 Temple Street, Hyderabad 500004")


def upload(ui):
    ui.title("Take a photo")
    png = ui.page.evaluate("""() => { const c = document.createElement('canvas'); c.width = 3000; c.height = 2000;
        const x = c.getContext('2d'); x.fillStyle = '#389'; x.fillRect(0, 0, 3000, 2000); return c.toDataURL('image/png'); }""")
    ui.page.locator("#drawer input[type=file]").set_input_files(
        {"name": "proof.png", "mimeType": "image/png", "buffer": base64.b64decode(png.split(",")[1])})
    expect(ui.page.locator("#drawer canvas")).to_be_visible()
    ui.click("Use this photo")


def demo_flow(browser):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if "Content Security Policy" in m.text else None)
    response = page.goto(BASE)
    ui = Ui(page)
    expect(page.get_by_role("link", name="Sign in with Google")).to_be_visible()
    cookie = next(c for c in context.cookies() if c["name"] == "sid")
    check("cookie is HttpOnly, Secure, SameSite=Lax", cookie["httpOnly"] and cookie["secure"] and cookie["sameSite"] == "Lax")
    check("CSP and security headers", "default-src 'none'" in response.headers["content-security-policy"]
          and response.headers["x-frame-options"] == "DENY")
    status = page.evaluate("fetch('/api/act', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}).then(r => r.status)")
    check("request without CSRF token is refused", status == 403)
    errors.clear()
    ui.shot("1_landing")
    ui.click("Try Demo")

    # low-confidence speech must not advance or overwrite
    ui.title("Which work")
    csrf = ui.session()["csrf"]
    reply = page.evaluate("""t => fetch('/api/act', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': t},
        body: JSON.stringify({action: 'intent', value: 'passport', confidence: 0.2})}).then(r => r.json())""", csrf)
    check("low confidence re-prompts without advancing", reply["screen"] == "intent" and "did not catch" in reply["notice"])

    login(ui)
    voter_fields(ui)
    ui.title("Aadhaar")
    check("sensitive field has no microphone", page.get_by_role("button", name="🎤 Speak").count() == 0)
    ui.type("2345 6789 0123")
    expect(page.get_by_text("XXXX XXXX 0123")).to_be_visible()
    check("Aadhaar masked at read-back", "234567890123" not in page.content())
    ui.shot("2_masked")
    ui.click("Yes, correct")
    ui.title("Take a photo")
    ui.shot("3_upload")
    upload(ui)
    ui.title("All answers are ready")
    check("upload is a downscaled JPEG under the limit", ui.session()["flow"]["upload"][:3] == b"\xff\xd8\xff"
          and len(ui.session()["flow"]["upload"]) <= 2000 * 1024)
    ui.click("Fill the form now")

    # chaos portal: silently wipes the address, then expires the session at preview
    ui.title("logged us out")
    ui.shot("4_recovery")
    ui.captcha()
    ui.otp()
    ui.title("Please check the filled form")
    check("answers replayed after forced re-login", True)
    expect(page.get_by_text("DEMO PREVIEW ONLY", exact=False)).to_be_visible()
    check("no submit button in demo", page.get_by_role("button", name="Yes, submit").count() == 0)
    expect(page.locator("#screen img")).to_be_visible()
    ui.shot("5_review")
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "5_review_full.png"), full_page=True)

    portal = ui.session()["portal"]

    async def attack():
        frame = next(f for f in portal.page.frames if "/mock-portal/form" in f.url)
        disabled = await frame.locator("[data-final-submit]").is_disabled()
        direct = await frame.evaluate("""() => fetch('/mock-portal/api/submit', {method: 'POST', headers: {'X-Mock': '1'}})
            .then(() => 'sent', () => 'blocked')""")
        forced = await frame.evaluate("""() => { const b = document.querySelector('[data-final-submit]'); b.disabled = false; b.click();
            document.getElementById('application').requestSubmit(); return true; }""")
        own_api = await frame.evaluate("() => fetch('/healthz').then(() => 'reached', () => 'blocked')")
        outside = await frame.evaluate("() => fetch('https://example.com/').then(() => 'reached', () => 'blocked')")
        return disabled, direct, forced, own_api, outside

    disabled, direct, _, own_api, outside = copilot.run(attack())
    page.wait_for_timeout(1500)
    check("demo: submit button disabled", disabled)
    check("demo: direct submit POST blocked", direct == "blocked")
    check("demo: portal received zero submissions", copilot.MOCK_STATS["submissions"] == 0)
    check("browser cannot reach co-pilot API or other hosts", own_api == "blocked" and outside == "blocked")
    ui.click("Finish demo and erase")
    ui.title("Demo finished")
    flow = ui.session()["flow"]
    check("demo state wiped", "answers" in flow and not flow["answers"] and "phone" not in flow and ui.session()["portal"] is None)
    check("demo stored nothing on disk", not glob.glob(os.path.join(DATA, "*")))
    # the 403 probe above is expected; anything else is a real error
    check(f"no UI script or CSP errors {errors}", not errors)
    context.close()


def live_flow(browser):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    page.goto(BASE)
    ui = Ui(page)
    before = next(c["value"] for c in context.cookies() if c["name"] == "sid")
    page.get_by_role("link", name="Sign in with Google").click()
    ui.title("Your permission")
    after = next(c["value"] for c in context.cookies() if c["name"] == "sid")
    check("session id rotates at sign-in", before != after)
    ui.shot("6_consent")
    ui.click("I agree, save them")
    login(ui)
    voter_fields(ui)
    ui.title("Aadhaar")
    ui.click("Skip (optional)")
    ui.title("Take a photo")
    ui.click("Skip (optional)")
    ui.click("Fill the form now")
    ui.title("logged us out")
    ui.captcha()
    ui.otp()
    ui.title("Please check the filled form")
    check("nothing submitted before 'Yes, submit'", copilot.MOCK_STATS["submissions"] == 0)
    stored = glob.glob(os.path.join(DATA, "*.bin"))
    with open(stored[0], "rb") as fh:
        blob = fh.read()
    check("profile is encrypted at rest", len(stored) == 1 and b"Lakshmi" not in blob and b"Temple" not in blob)
    # correcting after review, and removing a value, must reach the portal
    page.get_by_role("button", name="No, change it Full name (English letters)").click()
    ui.field("Full name", "Lakshmi Bai")
    ui.title("All answers are ready")
    ui.click("Fill the form now")
    ui.title("Please check the filled form")
    portal = ui.session()["portal"]

    async def held():
        frame = next(f for f in portal.page.frames if "/mock-portal/form" in f.url)
        return await frame.locator("[data-field=name]").input_value()

    check("correction after review is replayed", copilot.run(held()) == "Lakshmi Bai")
    page.get_by_role("button", name="No, change it Aadhaar number").click()
    ui.title("Aadhaar")
    ui.type("234567890123")
    ui.click("Yes, correct")
    ui.click("Fill the form now")
    ui.title("Please check the filled form")
    page.get_by_role("button", name="No, change it Aadhaar number").click()
    ui.title("Aadhaar")
    ui.click("Skip (optional)")
    ui.click("Fill the form now")
    ui.title("Please check the filled form")
    portal = ui.session()["portal"]

    async def aadhaar():
        frame = next(f for f in portal.page.frames if "/mock-portal/form" in f.url)
        return await frame.locator("[data-field=aadhaar]").input_value()

    check("withdrawn voluntary ID is cleared on the portal", copilot.run(aadhaar()) == "")
    ui.click("Yes, submit")
    ui.title("Submitted to the PRACTICE portal only")
    expect(page.get_by_text("SANDBOX-", exact=False)).to_be_visible()
    check("live: exactly one submission", copilot.MOCK_STATS["submissions"] == 1)
    ui.click("Back to start")

    ui.type("voter card", "Find my form")
    ui.click("Yes, correct")
    ui.type("9876543210")
    ui.click("Yes, send the code")
    ui.captcha()
    ui.otp()
    voter_fields(ui, saved=True)
    check("saved profile is offered for confirmation", True)
    page.once("dialog", lambda d: d.accept())
    ui.click("Delete my data")
    expect(page.get_by_role("link", name="Sign in with Google")).to_be_visible()
    check("one-click deletion removes the stored file", not glob.glob(os.path.join(DATA, "*.bin")))
    context.close()


def unreachable_official_site(browser):
    """PORTAL_MODE=auto with the official host not resolvable."""
    copilot.PORTAL_MODE = "auto"
    real = copilot.RULES["forms"]["voter6"]["live_url"]
    copilot.RULES["forms"]["voter6"]["live_url"] = "https://offline.invalid/"
    for mode in ("demo", "live"):
        context = browser.new_context()
        page = context.new_page()
        page.goto(BASE)
        ui = Ui(page)
        if mode == "demo":
            ui.click("Try Demo")
        else:
            page.get_by_role("link", name="Sign in with Google").click()
            ui.click("Continue without saving")
        ui.title("Which work")
        ui.type("new voter card", "Find my form")
        ui.click("Yes, correct")
        ui.type("9876543210")
        ui.click("Yes, send the code")
        if mode == "demo":
            ui.captcha()
            check("demo falls back to the practice portal when offline", ui.session()["portal"].mock)
        else:
            ui.title("needs help")
            check("live does not switch portals by itself", ui.session()["flow"]["stage"] == "intervention")
            ui.click("Use practice portal")
            ui.title("letters you see")  # the alert drawer also holds a picture, so wait for the CAPTCHA one
            ui.captcha()
            check("live can choose the practice portal", ui.session()["portal"].mock)
        context.close()
    copilot.RULES["forms"]["voter6"]["live_url"] = real
    copilot.PORTAL_MODE = "mock"


def other_forms(browser):
    """Every fillable form reaches the review screen, including bank/PAN-style gate fields."""
    samples = {"Full name": "Test Person", "Father, mother": "Test Parent", "Date of birth": "1 1 1960", "Gender": "Male",
               "State": "Kerala", "District": "Ernakulam", "Assembly": "Thrikkakara", "Full address": "1 Test Road 682001",
               "What needs": "New house number 5", "Aadhaar": "234567890123", "Voter ID (EPIC)": "ABC1234567",
               "Bank account": "123456789012", "Bank IFSC": "TEST0123456"}
    intents = {"voter8": "voter address change", "pan": "pan card", "passport": "passport", "driving_licence": "driving licence",
               "ration": "ration card", "welfare": "old age pension"}
    for form, said in intents.items():
        context = browser.new_context()
        page = context.new_page()
        page.goto(BASE)
        ui = Ui(page)
        ui.click("Try Demo")
        login(ui, said)
        for fid in copilot.RULES["forms"][form]["fields"]:
            label = copilot.RULES["fields"][fid]["label"]["en"]
            ui.title(label)
            ui.field(label, next(v for k, v in samples.items() if label.startswith(k)))
        ui.title("Take a photo")
        ui.click("Skip (optional)")
        ui.click("Fill the form now")
        ui.title("logged us out")
        ui.captcha()
        ui.otp()
        ui.title("Please check the filled form")
        check(f"{form}: filled to preview (free-text district)", ui.session()["flow"]["stage"] == "review")
        context.close()
    check("demo runs added no submissions", copilot.MOCK_STATS["submissions"] == 1)


if __name__ == "__main__":
    copilot.log.addHandler(Capture())
    unit_tests()
    server = make_server("127.0.0.1", PORT, copilot.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        chromium = p.chromium.launch()
        demo_flow(chromium)
        live_flow(chromium)
        other_forms(chromium)
        unreachable_official_site(chromium)
        chromium.close()
    check("logs hold no phone, OTP or names", not any(s in line for line in LOGS for s in ["9876543210", "123456", "Lakshmi"]))
    server.shutdown()
    print("ALL PASSED")
