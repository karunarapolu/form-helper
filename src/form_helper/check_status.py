"""Check application status on voters.eci.gov.in. Hardcoded, top-to-bottom: the blueprint form6.py and form8.py copy.

Every selector / id below is unchanged from the working terminal script; only input() became ask_user().
login() is shared: form6.py and form8.py sign in with it too.
"""
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .runner import ask_user, finish, step

LOGIN_URL = "https://voters.eci.gov.in/login"
TRACK_URL = "https://voters.eci.gov.in/home/track"

TITLE, SUBTITLE = "Check application status", "Track an application with its reference number"
LOGIN_STEPS = ["Sign in", "Verify OTP"]
STEPS = [*LOGIN_STEPS, "Find application", "Application status"]


def runtime_error(message):
    print(f"RuntimeError: {message}")
    raise RuntimeError(message)


def visible_inputs(page):
    """Return visible input fields and their identifying attributes."""
    return page.locator("input").evaluate_all("""
        elements => elements
            .filter(e => {
                const r = e.getBoundingClientRect();
                return r.width > 0 && r.height > 0 &&
                       !e.disabled && e.type !== "hidden";
            })
            .map(e => ({
                id: e.id,
                name: e.name,
                type: e.type,
                placeholder: e.placeholder,
                aria: e.getAttribute("aria-label")
            }))
    """)


def find_field(page, keywords):
    """Find a visible input using its id, name, placeholder or label."""
    for field in visible_inputs(page):
        description = " ".join(str(v) for v in field.values()).lower()

        if any(word.lower() in description for word in keywords):
            selector = None

            if field["id"]:
                selector = f"#{field['id']}"
            elif field["name"]:
                selector = f'input[name="{field["name"]}"]'

            if selector:
                locator = page.locator(selector).first

                if locator.is_visible():
                    return locator

    return None


def click_button(page, names):
    """Click a visible, enabled button matching one of the names."""
    for name in names:
        button = page.get_by_role(
            "button",
            name=name,
            exact=False
        ).first

        try:
            if button.is_visible() and button.is_enabled():
                button.click()
                return True

        except PlaywrightTimeoutError:
            pass

    return False


def login(page):
    # ==========================================
    # LOGIN
    # ==========================================
    step("Sign in")

    page.goto(
        LOGIN_URL,
        wait_until="commit",
        timeout=60000
    )

    page.wait_for_timeout(3000)

    login_field = page.locator("#mobOrEpic")
    login_field.wait_for(state="visible")

    login_id = ask_user(
        "login_id",
        "Registered mobile / email / EPIC number",
        hint="The number or email you registered on the voter portal."
    )

    login_field.fill(login_id)

    # CAPTCHA
    captcha_field = page.locator("#captcha")
    captcha_field.wait_for(state="visible")

    captcha = ask_user(
        "captcha",
        "Enter the CAPTCHA shown in the browser panel",
        hint="Type the characters from the image in the live browser on the right."
    )

    captcha_field.fill(captcha)

    # ==========================================
    # REQUEST OTP
    # ==========================================
    step("Verify OTP")

    if not click_button(page, ["Request OTP"]):
        runtime_error(
            "Could not find the enabled Request OTP button."
        )
        

    page.wait_for_timeout(2000)

    # ==========================================
    # ENTER OTP
    # ==========================================
    otp_fields = page.locator('input[name^="otp"]')

    otp_fields.first.wait_for(state="visible")

    if otp_fields.count() != 6:
        runtime_error(
            f"Expected 6 OTP fields, found {otp_fields.count()}."
        )

    otp = ask_user(
        "otp",
        "Enter the 6-digit OTP",
        "tel",
        pattern=r"\d{6}",
        hint="The OTP must be exactly 6 digits."
    )

    for i, digit in enumerate(otp):
        otp_fields.nth(i).fill(digit)

    # ==========================================
    # VERIFY OTP
    # ==========================================
    if not click_button(
        page,
        ["Verify OTP", "Verify", "Continue", "Login", "Submit"]
    ):
        ask_user(
            "verify_manually",
            "The verify button was not found. Complete the verification in the browser, then press Continue.",
            "ok"
        )

    page.wait_for_timeout(3000)

    if (
        page.url.endswith("/otp")
        or page.url.endswith("/login")
    ):
        runtime_error(
            "Login was not completed. Check OTP verification."
        )

def run(page):
    login(page)

    # ==========================================
    # OPEN TRACKING PAGE
    # ==========================================
    step("Find application")

    page.goto(
        TRACK_URL,
        wait_until="commit",
        timeout=60000
    )

    # ==========================================
    # WAIT FOR REFERENCE NUMBER FIELD
    # ==========================================
    reference_field = page.locator(
        'input[id*="refNo"], input[name*="refNo"]'
    ).first

    try:
        reference_field.wait_for(
            state="visible",
            timeout=120000
        )

    except PlaywrightTimeoutError:
        runtime_error(
            "Tracking reference field did not appear. "
            f"Current URL: {page.url}"
        )

    # ==========================================
    # ENTER REFERENCE NUMBER
    # ==========================================
    reference_number = ask_user(
        "reference_number",
        "Application reference number"
    )

    reference_field.fill(reference_number)

    # ==========================================
    # SUBMIT TRACKING REQUEST
    # ==========================================
    if not click_button(page, ["Submit"]):
        ask_user(
            "track_manually",
            "The tracking button was not found. Click it in the browser, then press Continue.",
            "ok"
        )

    page.wait_for_timeout(3000)

    # ==========================================
    # EXTRACT GENERIC TABLE
    # ==========================================
    step("Application status")

    try:
        table = page.locator("#genericTable")

        table.wait_for(
            state="visible",
            timeout=60000
        )

        headers = [
            h.strip()
            for h in table.locator("thead th").all_inner_texts()
        ]

        records = []

        for row in table.locator("tbody tr").all():
            values = row.locator("td").all_inner_texts()

            records.append({
                header: value.strip()
                for header, value in zip(headers, values)
            })

        if records:
            finish(records=records)
        else:
            finish(text="No application records found.")

    except PlaywrightTimeoutError:
        finish(
            text="Application status table not found or did not load."
        )