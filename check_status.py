
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

LOGIN_URL = "https://voters.eci.gov.in/login"
TRACK_URL = "https://voters.eci.gov.in/home/track"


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
    """Click a visible button whose text matches one of the names."""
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


with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    context = browser.new_context()
    page = context.new_page()

    page.set_default_timeout(15000)

    try:
        print("Opening ECI login page...")

        page.goto(
            LOGIN_URL,
            wait_until="commit",
            timeout=60000
        )

        page.wait_for_timeout(3000)

        print("Page title:", page.title())

        # Exact selector from the HTML you inspected
        login_field = page.locator("#mobOrEpic")
        login_field.wait_for(state="visible")

        login_id = input(
            "Registered mobile / email / EPIC number: "
        ).strip()

        login_field.fill(login_id)

        # CAPTCHA is deliberately entered manually
        captcha_field = page.locator("#captcha")
        captcha_field.wait_for(state="visible")

        captcha = input(
            "Enter the CAPTCHA shown in the browser: "
        ).strip()

        captcha_field.fill(captcha)

        print("Requesting OTP...")

        if not click_button(page, ["Request OTP"]):
            raise RuntimeError(
                "Could not find the enabled Request OTP button."
            )

        page.wait_for_timeout(2000)

        print("\nVisible fields after requesting OTP:")
        print(visible_inputs(page))

        otp_field = find_field(
            page,
            ["otp", "one-time password", "verification code"]
        )

        if otp_field is None:
            print(
                "\nOTP field was not detected automatically."
                "\nCheck the browser and the printed field list."
            )
            raise RuntimeError("Could not detect OTP field.")

        otp = input("Enter the OTP received on your phone: ").strip()
        otp_field.fill(otp)

        # The portal may label the next button differently
        if not click_button(
            page,
            ["Verify OTP", "Verify", "Continue", "Login", "Submit"]
        ):
            print(
                "\nCould not identify the OTP verification button."
                "\nPlease inspect the browser and click it manually."
            )
            input("Press Enter after completing login in the browser...")

        page.wait_for_timeout(3000)

        print("Login page URL:", page.url)

        # Go directly to the requested tracking page
        print("\nOpening application tracking page...")

        page.goto(
            TRACK_URL,
            wait_until="commit",
            timeout=60000
        )

        page.wait_for_timeout(4000)

        print("Tracking page title:", page.title())
        print("Tracking page URL:", page.url)

        print("\nVisible tracking-page fields:")
        print(visible_inputs(page))

        reference_field = find_field(
            page,
            [
                "reference",
                "application number",
                "application id",
                "acknowledgement",
                "acknowledgment"
            ]
        )

        if reference_field is None:
            print(
                "\nCould not automatically identify the reference field."
                "\nInspect the browser and the printed field list."
            )
            raise RuntimeError(
                "Tracking reference field not detected."
            )

        reference_number = input(
            "\nApplication reference number: "
        ).strip()

        reference_field.fill(reference_number)

        # Some versions of the tracker also require a state selection.
        state_field = page.locator("select").first

        if state_field.count() and state_field.is_visible():
            print("\nA state dropdown is present.")
            print(
                state_field.locator("option").evaluate_all(
                    "els => els.map(e => ({text:e.text, value:e.value}))"
                )
            )

            state_name = input(
                "Enter your state exactly as shown in the dropdown: "
            ).strip()

            state_field.select_option(label=state_name)

        if not click_button(
            page,
            ["Track", "Search", "Submit"]
        ):
            print(
                "\nCould not detect the tracking button."
                "\nClick it manually in the browser."
            )
            input("Press Enter after clicking the tracking button...")

        page.wait_for_timeout(3000)

        print("\n========== APPLICATION STATUS ==========")

        try:
            print(page.locator("body").inner_text()[:6000])
        except Exception as error:
            print("Could not read page text:", error)

        print("======================================")

        input("\nPress Enter to close the browser...")

    except Exception as error:
        print("\nERROR:", error)
        input(
            "\nBrowser is being kept open for inspection."
            "\nPress Enter to close it..."
        )

    finally:
        browser.close()
