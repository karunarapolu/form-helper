"""Form 6 (new voter registration), hardcoded top to bottom in the order of selectors/eci_form6.json.

Same pattern as check_status.py: sign in, then for every part ask the user for each value, fill it in, and press the
part's Next (the portal only keeps a part's answers when Next is pressed). No loops over schemas, no field discovery.
"""
from datetime import date

from playwright.sync_api import Error as PlaywrightError

from .check_status import LOGIN_STEPS, login
from .runner import (ask_auto, ask_fill, ask_select, ask_upload, ask_user, finish, next_part, step)

URL = "https://voters.eci.gov.in/form6"
TITLE, SUBTITLE = "Form 6", "New voter registration"
STEPS = [*LOGIN_STEPS, "Open form", "Part A · State & constituency", "Part B · Personal details",
         "Part C · Relative", "Part D · Contact", "Part E · Aadhaar", "Part F · Gender", "Part G · Date of birth",
         "Part H · Present address", "Part I · Disability", "Part J · Family member", "Part K · Declaration",
         "Captcha", "Review & submit"]
UPLOAD_HINT = "JPG, PNG or PDF, up to 2 MB."


def run(page):
    login(page)

    step("Open form")
    page.goto(URL, wait_until="commit", timeout=60000)

    # ==========================================
    # PART A: State, District & Constituency
    # ==========================================
    step("Part A · State & constituency")

    ask_select(page.locator('#stateCode'), "state", "State")
    ask_select(page.locator('#districtCd'), "district", "District")

    constituency = ask_user(
        "constituency_type", "Which constituency will you give?", "select",
        ["Assembly Constituency", "Parliamentary Constituency"]
    )

    if constituency == "Assembly Constituency":
        page.locator('#assemblyNoRadio').check(force=True)
        ask_select(page.locator('select[name="assemblyNo"]'), "assembly_constituency", "Assembly constituency")
    else:
        page.locator('#parliamentaryNo').check(force=True)
        ask_select(page.locator('select[name="parliamentaryNo"]'), "parliamentary_constituency",
                   "Parliamentary constituency")

    next_part(page.get_by_role('button', name='Move to Part B , Next'), page.locator('#firstB'), "Part A")

    # ==========================================
    # PART B: Personal details
    # ==========================================
    step("Part B · Personal details")

    ask_fill(page.locator('#firstB'), "first_and_middle_name", "First and middle name")
    ask_fill(page.locator('#fNameR'), "surname", "Surname", optional=True)
    ask_upload(page.locator('#upload-image'), "photograph", "Passport-size photo", photo=True,
               hint="Colour, front view, white background. It is resized to 4.5 cm x 3.5 cm JPG for you.")

    next_part(page.get_by_role('button', name='Move to Part C , Next'), page.locator('#fNameSur'), "Part B")

    # ==========================================
    # PART C: Relative
    # ==========================================
    step("Part C · Relative")

    relative = ask_user(
        "relative_type", "Whose name will you give as your relative?", "select",
        ["Father", "Mother", "Husband", "Wife", "Legal Guardian (orphan / third gender)"]
    )

    if relative == "Father":
        page.locator('input[name="relatives"][value="FTHR"]').check(force=True)
    elif relative == "Mother":
        page.locator('input[name="relatives"][value="MTHR"]').check(force=True)
    elif relative == "Husband":
        page.locator('input[name="relatives"][value="HSBN"]').check(force=True)
    elif relative == "Wife":
        page.locator('input[name="relatives"][value="WIFE"]').check(force=True)
    else:
        page.locator('input[name="relatives"][value="OTHR"]').check(force=True)

    ask_fill(page.locator('#fNameSur'), "relative_name", "Relative's first name")
    ask_fill(page.locator('#fNameSurname'), "relative_surname", "Relative's surname", optional=True)

    next_part(page.get_by_role('button', name='Move to Part D , Next'), page.locator('input[name="mobileNo"]'),
              "Part C")

    # ==========================================
    # PART D: Contact details
    # ==========================================
    step("Part D · Contact")

    mobile_owner = ask_user("mobile_owner", "Whose mobile number is it?", "select", ["Self", "Relative"])

    if mobile_owner == "Self":
        page.locator('input[type="checkbox"][value="Self"]').first.check(force=True)
    else:
        page.locator('input[type="checkbox"][value="Relative"]').first.check(force=True)

    ask_fill(page.locator('input[name="mobileNo"]'), "mobile_number", "Mobile number", "tel",
             pattern=r"[6-9]\d{9}", hint="A 10-digit mobile number.")

    email = ask_fill(page.locator('#relativeEmail'), "email_id", "Email (optional)", optional=True)

    if email:
        email_owner = ask_user("email_owner", "Whose email is it?", "select", ["Self", "Relative"])

        if email_owner == "Self":
            page.locator('input[type="checkbox"][value="Self"]').nth(1).check(force=True)
        else:
            page.locator('input[type="checkbox"][value="Relative"]').nth(1).check(force=True)

    next_part(page.get_by_role('button', name='Move to Part E , Next'),
              page.get_by_role('button', name='Move to Part F , Next'), "Part D")

    # ==========================================
    # PART E: Aadhaar
    # ==========================================
    step("Part E · Aadhaar")

    aadhaar = ask_user("aadhaar", "Do you have an Aadhaar number?", "select",
                       ["I have an Aadhaar number", "I do not have an Aadhaar number"])

    if aadhaar == "I have an Aadhaar number":
        page.locator('input[type="checkbox"][value="aadhaarnum"]').check(force=True)
        ask_fill(page.locator('#aadhaarNumber'), "aadhaar_number", "Aadhaar number", "tel",
                 pattern=r"\d{12}", hint="12 digits, no spaces.")
    else:
        page.locator('input[type="checkbox"][value="noaadhaarnum"]').check(force=True)

    next_part(page.get_by_role('button', name='Move to Part F , Next'),
              page.get_by_role('button', name='Move to Part G , Next'), "Part E")

    # ==========================================
    # PART F: Gender
    # ==========================================
    step("Part F · Gender")

    gender = ask_user("gender", "Gender", "select", ["Male", "Female", "Third gender"])

    if gender == "Male":
        page.locator('input[name="gender"][value="M"]').check(force=True)
    elif gender == "Female":
        page.locator('input[name="gender"][value="F"]').check(force=True)
    else:
        page.locator('input[name="gender"][value="T"]').check(force=True)

    next_part(page.get_by_role('button', name='Move to Part G , Next'),
              page.locator('input[type="date"][name="date"]'), "Part F")

    # ==========================================
    # PART G: Date of birth
    # ==========================================
    step("Part G · Date of birth")

    box_g = page.locator('.box').filter(has_text='G. Date of Birth details')

    ask_fill(page.locator('input[type="date"][name="date"]'), "date_of_birth", "Date of birth", "date")

    age_proof = ask_user(
        "age_proof_kind", "Which document proves your date of birth?", "select",
        ["A listed document (birth certificate, PAN, passport, ...)",
         "Another document (only if no listed one is available)"]
    )

    if age_proof.startswith("A listed"):
        # .first: the "Any other Document for proof of Date of Birth" radio also contains this text
        page.get_by_role('radio', name='Document for proof of Date of Birth').first.check(force=True)
        ask_select(page.locator('select[name="ageproof"]'), "age_proof_type", "Type of document")
    else:
        page.get_by_role(
            'radio',
            name='Any other Document for proof of Date of Birth (If no document is available) (Pl. Specify)'
        ).check(force=True)
        ask_fill(box_g.locator('input[type="text"]'), "other_age_proof", "Name of the document")

    ask_upload(page.locator('#ageProof'), "age_proof_file", "Upload the proof of date of birth", hint=UPLOAD_HINT)

    next_part(box_g.get_by_role('button', name='Next'),
              page.locator('.box').filter(has_text='H. Present Address Details')
              .get_by_role('button', name='Next'), "Part G")

    # ==========================================
    # PART H: Present address
    # ==========================================
    step("Part H · Present address")

    box_h = page.locator('.box').filter(has_text='H. Present Address Details')

    ask_fill(box_h.get_by_label('House/Building/ Apartment No'), "house", "House / building / apartment no.",
             optional=True)
    ask_fill(box_h.get_by_label('Street/Area/Locality/Mohalla/Road'), "street", "Street / area / locality / road",
             optional=True)
    ask_fill(box_h.get_by_label('Village/Town'), "village_town", "Village / town")
    ask_fill(box_h.get_by_label('Post Office'), "post_office", "Post office")
    ask_fill(box_h.get_by_label('PIN Code'), "pin_code", "PIN code", "tel", pattern=r"\d{6}",
             hint="A 6-digit PIN code.")
    ask_fill(box_h.get_by_label('Tehsil/Taluqa/Mandal'), "tehsil", "Tehsil / taluqa / mandal", optional=True)
    ask_auto(box_h.get_by_label('District'), "address_district", "District")
    ask_auto(box_h.get_by_label('State/UT'), "address_state", "State / UT")

    address_proof = ask_user(
        "address_proof_kind", "Which document proves your address?", "select",
        ["A listed document (utility bill, rent deed, passport, ...)",
         "Another document (only if no listed one is available)"]
    )

    if address_proof.startswith("A listed"):
        # .first: the "Any other document for Proof of Residence" radio also contains this text
        page.get_by_role('radio', name='Document for Proof of Residence').first.check(force=True)
        ask_select(page.locator('select[name="currentAddressProofType"]'), "address_proof_type", "Type of document")
    else:
        page.get_by_role(
            'radio',
            name='Any other document for Proof of Residence (If no document is available) (Pl. Specify)'
        ).check(force=True)
        ask_fill(box_h.locator('input[type="text"]').last, "other_address_proof", "Name of the document")

    ask_upload(page.locator('#currentAddressProof'), "address_proof_file", "Upload the proof of residence",
               hint=UPLOAD_HINT)

    next_part(box_h.get_by_role('button', name='Next'),
              page.locator('.box').filter(has_text='I. Category of Disability')
              .get_by_role('button', name='Next'), "Part H")

    # ==========================================
    # PART I: Disability (optional)
    # ==========================================
    step("Part I · Disability")

    box_i = page.locator('.box').filter(has_text='I. Category of Disability')

    disability = ask_user(
        "disability", "Disability category, if any (optional)", "multi",
        ["Locomotive", "Visual", "Deaf & Dumb", "Other"], optional=True
    )

    if "Locomotive" in disability:
        page.get_by_role('checkbox', name='Locomotive').check(force=True)

    if "Visual" in disability:
        page.get_by_role('checkbox', name='Visual').check(force=True)

    if "Deaf & Dumb" in disability:
        page.get_by_role('checkbox', name='Deaf & Dumb').check(force=True)

    if "Other" in disability:
        page.get_by_role('checkbox', name='Other').check(force=True)
        ask_fill(page.get_by_placeholder('Other Disability'), "other_disability", "Describe the disability")

    if disability:
        ask_fill(page.get_by_label('Percentage of disability'), "disability_percentage",
                 "Percentage of disability", "tel", pattern=r"\d{1,3}", hint="A number from 1 to 100.")

        certificate = ask_user("certificate_attached", "Are you attaching a disability certificate?", "select",
                               ["Yes", "No"])

        if certificate == "Yes":
            box_i.get_by_role('radio', name='Yes').check(force=True)
            ask_upload(box_i.locator('input[type="file"]'), "disability_certificate",
                       "Upload the disability certificate", hint=UPLOAD_HINT)
        else:
            box_i.get_by_role('radio', name='No').check(force=True)

    next_part(box_i.get_by_role('button', name='Next'), page.get_by_label('Name of Family Member'), "Part I")

    # ==========================================
    # PART J: Family member (optional)
    # ==========================================
    step("Part J · Family member")

    box_j = page.locator('.box').filter(has_text='J. The details of my family member')

    member = ask_fill(page.get_by_label('Name of Family Member'), "family_member_name",
                      "Name of a family member already on the electoral roll (optional)", optional=True)

    if member:
        ask_fill(page.get_by_label('Relationship with applicant'), "family_relationship", "Relationship with you")
        ask_fill(page.get_by_label('His/Her EPIC Number'), "family_epic", "Their EPIC number",
                 pattern=r"[A-Za-z]{3}\d{7}", hint="3 letters followed by 7 digits.")

    next_part(box_j.get_by_role('button', name='Next'),
              page.locator('.box').filter(has_text='K. Declaration').get_by_role('button', name='Next'), "Part J")

    # ==========================================
    # PART K: Declaration
    # ==========================================
    step("Part K · Declaration")

    box_k = page.locator('.box').filter(has_text='K. Declaration')

    ask_fill(box_k.get_by_label('Village/Town'), "birth_village_town", "Place of birth: village / town")
    ask_auto(box_k.get_by_label('State/UT'), "birth_state", "Place of birth: state / UT")
    ask_auto(box_k.get_by_label('District'), "birth_district", "Place of birth: district")
    ask_fill(page.get_by_placeholder('mm-yyyy'), "resident_since", "Living at the present address since (mm-yyyy)",
             pattern=r"(0[1-9]|1[0-2])-\d{4}", hint="Month and year, like 04-2019.")
    ask_fill(box_k.locator('input[type="text"]').nth(1), "age_proof_fallback", "Other age document (optional)",
             optional=True)
    ask_fill(page.get_by_label('Place', exact=True), "place", "Place (for the declaration)")
    ask_fill(page.get_by_label('Date', exact=True), "declaration_date", "Declaration date", "date",
             default=date.today().isoformat())

    next_part(box_k.get_by_role('button', name='Next'), page.locator('#captcha'), "Part K")

    # ==========================================
    # CAPTCHA & PREVIEW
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
        ask_user("submit_manually", "The final Submit button was not found. Press it in the browser window, "
                                    "then press Continue.", "ok")

    page.wait_for_timeout(3000)
    finish(text=page.locator("body").inner_text()[:2000])
