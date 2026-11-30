"""Form 8 (shifting of residence / correction of entries), hardcoded in the order of selectors/eci_form8.json.

Same pattern as check_status.py and form6.py. Covers Shifting of Residence and Correction of Entries only.
"""
from datetime import date

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .check_status import LOGIN_STEPS, login
from .runner import (ask_auto, ask_fill, ask_select, ask_upload, ask_user, finish, next_part, step)

URL = "https://voters.eci.gov.in/form8"
TITLE, SUBTITLE = "Form 8", "Correction of entries / shifting of residence"
STEPS = [*LOGIN_STEPS, "Open form", "Elector details", "Application type", "Part A · Constituency",
         "Part B · Details", "Part C · Application details", "Part D · Declaration", "Captcha", "Review & submit"]
UPLOAD_HINT = "JPG, PNG or PDF, up to 2 MB."
SHIFTING = "Shifting of Residence"
CORRECTION = "Correction of Entries in Existing Electoral Roll"
CORRECTIONS = ["Name", "Gender", "DoB/Age", "Relation type", "Relative's Name", "Address", "Mobile Number", "Photo"]


def proof_row(page, label):
    """One 'supporting document' row of a correction. The row's label text is only partly verified, so a miss
    hands over to the user instead of failing."""
    try:
        ask_select(page.locator(f'select[aria-label="Type of supporting document for {label}"]'),
                   f"proof_type_{label}", f"Type of document that supports the {label} correction")
        ask_upload(page.locator(f'input[aria-label="Upload {label} Proof"]'),
                   f"proof_file_{label}", f"Upload the document that supports the {label} correction",
                   hint=UPLOAD_HINT)
    except PlaywrightTimeoutError:
        ask_user(f"proof_manual_{label}", f"The document row for {label} was not found. Add it in the live browser, "
                                          "then press Continue.", "ok")


def run(page):
    login(page)

    step("Open form")
    page.goto(URL, wait_until="commit", timeout=60000)

    # ==========================================
    # INITIAL MODAL: who is applying, EPIC number
    # ==========================================
    step("Elector details")

    applicant = ask_user("application_for", "Who is the application for?", "select", ["Self", "Other elector"])

    if applicant == "Self":
        page.locator('input[name="applicationFor"][value="self"]').check(force=True)
        epic = page.locator('#popupEpic')
    else:
        page.locator('input[name="applicationFor"][value="aplOther"]').check(force=True)
        epic = page.locator('input[name="popupEpic"][placeholder="Enter Epic"]')

    ask_fill(epic, "epic_number", "EPIC number", pattern=r"[A-Za-z]{3}\d{7}", hint="3 letters followed by 7 digits.",
             default=epic.input_value())

    page.locator('#getEpic').locator('..').locator('button[type="submit"]').click()

    # ==========================================
    # SELECT DETAILS MODAL: pick the elector record
    # ==========================================
    try:
        page.locator('#tableFormExtra').first.wait_for(state="attached", timeout=10000)
    except PlaywrightTimeoutError:
        pass  # the portal showed no record table
    else:
        page.wait_for_timeout(1500)

        if page.locator('#tableFormExtra').count() == 1:
            page.locator('#tableFormExtra').check(force=True)
        else:
            ask_user("elector_row", "Several records were found. Click yours in the live browser, then press Continue.",
                     "ok")

        page.get_by_role('button', name='Ok').click()

    # ==========================================
    # APPLICATION TYPE MODAL: part, serial, type
    # ==========================================
    step("Application type")

    ask_auto(page.locator('#partNumber'), "part_number", "Part number")
    ask_auto(page.locator('#serialNumber'), "serial_number", "Serial number")

    kind = ask_user("application_type", "What is this application for?", "select", [SHIFTING, CORRECTION])

    if kind == SHIFTING:
        page.locator('#shifting').check(force=True)
    else:
        page.locator('#correction').check(force=True)

    page.locator('.modal-box').get_by_role('button', name='Ok').click()

    # ==========================================
    # PART A: constituency (locked and pre-filled by the portal: nothing to fill)
    # ==========================================
    step("Part A · Constituency")

    box_a = page.locator('.box').filter(
        has_text='A. Select State, District & Assembly/Parliamentary Constituency')
    box_b = page.locator('.box').filter(has_text='B. Details')

    next_part(box_a.get_by_role('button', name='Next'), box_b.get_by_role('button', name='Next'), "Part A")

    # ==========================================
    # PART B: Details
    # ==========================================
    step("Part B · Details")

    ask_auto(page.get_by_label('Name of the applicant'), "name_of_applicant", "Name of the applicant")
    ask_auto(page.get_by_label('EPIC NO'), "epic_no", "EPIC number", pattern=r"[A-Za-z]{3}\d{7}",
             hint="3 letters followed by 7 digits.")

    aadhaar = ask_user("aadhaar", "Do you have an Aadhaar number?", "select",
                       ["I have an Aadhaar number", "I do not have an Aadhaar number"])

    if aadhaar == "I have an Aadhaar number":
        box_b.get_by_role('checkbox', name='Aadhaar Number', exact=True).check(force=True)
        ask_fill(box_b.locator('input[type="password"], input[name*="aadhaar" i]'), "aadhaar_number",
                 "Aadhaar number", "tel", pattern=r"\d{12}", hint="12 digits, no spaces.")
    else:
        box_b.get_by_role(
            'checkbox',
            name="I am not able to furnish my Aadhaar Number because I don't have Aadhaar Number."
        ).check(force=True)

    mobile_owner = ask_user("mobile_owner", "Whose mobile number is it?", "select", ["Self", "Relative"])

    if mobile_owner == "Self":
        box_b.get_by_role('checkbox', name='Self').first.check(force=True)
    else:
        box_b.get_by_role('checkbox', name='Father/ Mother/ Any other relative (If available)').first.check(force=True)

    ask_fill(box_b.get_by_label('Mobile Number'), "mobile_number", "Mobile number", "tel",
             pattern=r"[6-9]\d{9}", hint="A 10-digit mobile number.")

    email = ask_fill(box_b.get_by_label('Email Id'), "email_id", "Email (optional)", optional=True)

    if email:
        email_owner = ask_user("email_owner", "Whose email is it?", "select", ["Self", "Relative"])

        if email_owner == "Self":
            box_b.get_by_role('checkbox', name='Self').nth(1).check(force=True)
        else:
            box_b.get_by_role('checkbox', name='Father/ Mother/ Any other relative (If available)').nth(1).check(
                force=True)

    box_c = page.locator('.box').filter(has_text='C. Submit application for')

    next_part(box_b.get_by_role('button', name='Next'), box_c.get_by_role('button', name='Next'), "Part B")

    # ==========================================
    # PART C: Application details
    # ==========================================
    step("Part C · Application details")

    if kind == SHIFTING:
        box_c.get_by_role('radio', name='Shifting of Residence').check(force=True)

        ask_fill(page.locator('#house'), "shift_house", "New address: house / building no.", optional=True)
        ask_fill(page.locator('#street'), "shift_street", "New address: street / area / locality", optional=True)
        ask_fill(page.locator('#townvillage'), "shift_town", "New address: village / town")
        ask_fill(page.locator('#postoffice'), "shift_post_office", "New address: post office")
        ask_fill(page.locator('#pincode'), "shift_pin", "New address: PIN code", "tel", pattern=r"\d{6}",
                 hint="A 6-digit PIN code.")
        ask_fill(page.locator('#tehsil'), "shift_tehsil", "New address: tehsil / taluqa / mandal", optional=True)
        ask_select(page.locator('#currentDistrictCd'), "shift_district", "New address: district")
        ask_select(page.locator('#addressproof'), "shift_proof_type", "Type of document that proves the new address")
        ask_upload(page.locator('#photoUpload'), "shift_proof_file", "Upload the proof of the new address",
                   hint=UPLOAD_HINT)
    else:
        box_c.get_by_role('radio', name='Correction of Entries in Existing Electoral Roll').check(force=True)

        changes = ask_user("corrections", "Which entries do you want to correct?", "multi", CORRECTIONS)

        if "Name" in changes:
            page.get_by_role('checkbox', name='Name', exact=True).check(force=True)
        if "Gender" in changes:
            page.get_by_role('checkbox', name='Gender', exact=True).check(force=True)
        if "DoB/Age" in changes:
            page.get_by_role('checkbox', name='DoB/Age').check(force=True)
        if "Relation type" in changes:
            page.get_by_role('checkbox', name='Relation type').check(force=True)
        if "Relative's Name" in changes:
            page.get_by_role('checkbox', name="Relative's Name").check(force=True)
        if "Address" in changes:
            page.get_by_role('checkbox', name='Address', exact=True).check(force=True)
        if "Mobile Number" in changes:
            page.get_by_role('checkbox', name='Mobile Number', exact=True).check(force=True)
        if "Photo" in changes:
            page.get_by_role('checkbox', name='Photo', exact=True).check(force=True)

        if "Name" in changes:
            ask_fill(page.locator('#firstname'), "new_first_name", "Correct name: first and middle name")
            ask_fill(page.locator('#lastname'), "new_surname", "Correct name: surname", optional=True)

        if "Relative's Name" in changes:
            ask_fill(page.locator('#relFirstname'), "new_relative_first", "Correct relative's name: first name")
            ask_fill(page.locator('#relSurname'), "new_relative_surname", "Correct relative's name: surname",
                     optional=True)

        if "Address" in changes:
            ask_fill(page.locator('#houseC'), "new_house", "Correct address: house / building no.", optional=True)
            ask_fill(page.locator('#streetC'), "new_street", "Correct address: street / area / locality",
                     optional=True)
            ask_fill(page.locator('#townvillageC'), "new_town", "Correct address: village / town")
            ask_fill(page.locator('#postofficeC'), "new_post_office", "Correct address: post office")
            ask_fill(page.locator('#pincodeName'), "new_pin", "Correct address: PIN code", "tel", pattern=r"\d{6}",
                     hint="A 6-digit PIN code.")
            ask_fill(page.locator('#tehsilNameC'), "new_tehsil", "Correct address: tehsil / taluqa / mandal",
                     optional=True)

        # supporting-document rows, one per ticked correction
        if "Name" in changes:
            proof_row(page, "Name")
        if "Gender" in changes:
            proof_row(page, "Gender")
        if "DoB/Age" in changes:
            proof_row(page, "DoB/Age")
        if "Relation type" in changes:
            proof_row(page, "Relation Type")
        if "Relative's Name" in changes:
            proof_row(page, "Relative's Name")
        if "Address" in changes:
            proof_row(page, "Address")
        if "Mobile Number" in changes:
            proof_row(page, "Mobile Number")
        if "Photo" in changes:
            proof_row(page, "Photo")

        # the selector files have no input for these new values: the user enters them in the live browser
        by_hand = [c for c in changes if c in ("Gender", "DoB/Age", "Relation type", "Mobile Number", "Photo")]

        if by_hand:
            ask_user("new_values_by_hand", f"Enter the new {', '.join(by_hand)} in the live browser "
                                           "(click the field, then type), then press Continue.", "ok")

    next_part(box_c.get_by_role('button', name='Next'),
              page.locator('.box').filter(has_text='D. Declaration').get_by_role('button', name='Next'), "Part C")

    # ==========================================
    # PART D: Declaration
    # ==========================================
    step("Part D · Declaration")

    box_d = page.locator('.box').filter(has_text='D. Declaration')

    ask_fill(box_d.get_by_label('Date', exact=True), "declaration_date", "Declaration date", "date",
             default=date.today().isoformat())
    ask_fill(box_d.get_by_label('Place', exact=True), "place", "Place (for the declaration)")

    next_part(box_d.get_by_role('button', name='Next'), page.locator('#captcha'), "Part D")

    # ==========================================
    # PART E: Captcha & preview
    # ==========================================
    step("Captcha")

    captcha = ask_user("captcha", "Enter the CAPTCHA shown at the bottom of the form",
                       hint="Look at the live browser on the right.")
    page.locator('#captcha').fill(captcha)

    page.get_by_role('button', name='Preview and Submit').click()
    page.wait_for_timeout(3000)

    # ==========================================
    # FINAL SUBMIT (only after the user types SUBMIT)
    # ==========================================
    step("Review & submit")

    ask_user("confirm_submit", "Check the portal's preview on the right. Type SUBMIT to send the application.",
             pattern=r"SUBMIT", hint="Type exactly SUBMIT, in capitals.")

    try:
        page.get_by_role('button', name='Submit', exact=True).click()
    except PlaywrightError:
        ask_user("submit_manually", "The final Submit button was not found. Click it in the live browser, "
                                    "then press Continue.", "ok")

    page.wait_for_timeout(3000)
    finish(text=page.locator("body").inner_text()[:2000])
