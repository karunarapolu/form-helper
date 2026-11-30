"""Form registry. One FORMS entry per supported flow; app.py, runner.py and the templates need no change.

Field   F(id, label, kind, required, options, pattern, when, hint, upper)
  kind: text | date | sensitive (masked in the UI) | select | multi | file (proof, <= 2 MB) | photo (resized JPG)
  options: [(value, label)]; when: (field_id, value) shows the field only if that answer has the value (None: any answer).
Plan    plan(values) -> [(section_id, [action, ...])]; the selector for an action is sel["<section_id>.<key>"]
  ("set", key, field_id[, label])   fill/select/upload the field's answer (skipped when unanswered); label fills {label} in the selector
  ("pick", prefix, field_id[, suffix])  check the radio/checkbox named prefix + answer + suffix
  ("click", key)  ("only", key, message): click if exactly one match, else ask the person
  ("when", field_id, [then], [else])   ("manual", message): pause until the person presses Continue
  Prefix an action with try_ (try_set, try_click) to ignore failures. Sections end with ("click", "next"): the portal
  only keeps a section's answers once Next is pressed.
"""
import re
from datetime import date

from .locators import load

PATTERNS = {"mobile": r"[6-9]\d{9}", "pin": r"\d{6}", "epic": r"[A-Za-z]{3}\d{7}", "aadhaar": r"\d{12}", "month": r"(0[1-9]|1[0-2])-\d{4}"}


def F(id, label, kind="text", required=True, options=None, pattern=None, when=None, hint="", upper=False):
    return dict(id=id, label=label, kind=kind, required=required, options=options, pattern=pattern, when=when, hint=hint, upper=upper)


def opts(*names):
    return [(n.lower().replace(" ", "_"), n) for n in names]


# Proof types: the portal's own dropdown values (from the supporting-document HTML supplied)
DOCS = [("BCMR", "Birth certificate"), ("PC", "PAN card"), ("DL", "Driving licence"), ("CCIS", "Class X / XII certificate"),
        ("WEGB", "Water / electricity / gas bill (1 year+)"), ("RSD", "Registered sale deed"), ("RRLD", "Registered rent / lease deed"),
        ("RDLR", "Land records / Kisan Bahi"), ("IPSP", "Indian passport"), ("CPNS", "Bank / Post Office passbook"),
        ("ADHR", "Aadhaar card"), ("anyother", "Any other document")]
_codes = lambda *c: [d for d in DOCS if d[0] in c]
AGE_DOCS = _codes("PC", "IPSP", "DL", "CCIS", "BCMR", "ADHR")                                  # Form 6 Part G dropdown
ADDR_DOCS = _codes("WEGB", "RSD", "RRLD", "RDLR", "IPSP", "CPNS", "ADHR")                      # Form 6 Part H dropdown
SHIFT_DOCS = ADDR_DOCS + [("anyother", "Any other document")]                                   # Form 8 Part C (shifting) dropdown
GENDER, OWNER = opts("Male", "Female", "Third gender"), opts("Self", "Relative")
RELATION = opts("Father", "Mother", "Husband", "Wife") + [("legal_guardian", "Legal guardian (orphan / third gender)")]
# Form 8 corrections: (slug used in selector keys, label in the app, label the portal prints in "Type of supporting document for ...")
CHANGES = [("name", "Name", "Name"), ("gender", "Gender", "Gender"), ("dob_age", "Date of birth / age", "DoB/Age"),
           ("relation_type", "Relation type", "Relation Type"), ("relative_name", "Relative's name", "Relative's Name"),  # last 4 portal labels: first two verified, rest guessed
           ("address", "Address", "Address"), ("mobile_number", "Mobile number", "Mobile Number"), ("photo", "Photo", "Photo")]

CHANGES_LABEL = {s: label.lower() for s, label, _ in CHANGES}
LOGIN = F("login_id", "Registered mobile, email or EPIC number (to sign in)", "sensitive")
PHONE = F("mobile_number", "Mobile number", "sensitive", pattern=PATTERNS["mobile"], hint="10-digit mobile number")
AADHAAR = F("aadhaar_number", "Aadhaar number", "sensitive", False, pattern=PATTERNS["aadhaar"], hint="12 digits, no spaces")
EMAIL = [F("email_id", "Email", "sensitive", False), F("email_owner", "Whose email is it?", "select", False, OWNER, when=("email_id", None))]
SIGN = [F("place", "Place (for the declaration)"), F("declaration_date", "Declaration date", "date")]

FIELDS6 = [
    LOGIN, F("state", "State"), F("district", "District"), F("assembly_constituency", "Assembly constituency"),
    F("first_middle_name", "First and middle name"), F("surname", "Surname", required=False), F("photo", "Passport photo", "photo"),
    F("relative_relationship", "Which relative's name will you give?", "select", options=RELATION), F("relative_name", "Relative's name"),
    F("relative_surname", "Relative's surname", required=False),
    PHONE, F("mobile_owner", "Whose mobile number is it?", "select", options=OWNER), *EMAIL, AADHAAR,
    F("gender", "Gender", "select", options=GENDER), F("date_of_birth", "Date of birth", "date"),
    F("age_proof_type", "Document that proves your date of birth", "select", options=AGE_DOCS), F("age_proof", "Proof of date of birth", "file"),
    F("house_no", "House / building / apartment number"), F("street_locality", "Street / area / locality", required=False),
    F("village_town", "Village or town"), F("post_office", "Post office"),
    F("pin_code", "PIN code", pattern=PATTERNS["pin"], hint="6-digit PIN code"), F("tehsil_mandal", "Tehsil / taluqa / mandal", required=False),
    F("address_proof_type", "Document that proves your address", "select", options=ADDR_DOCS), F("address_proof", "Proof of address", "file"),
    F("family_member_name", "A family member already on the roll: name (optional)", required=False),
    F("family_relationship", "Their relationship with you", required=False, when=("family_member_name", None)),
    F("family_epic", "Their EPIC number", "sensitive", False, pattern=PATTERNS["epic"], hint="3 letters + 7 digits", when=("family_member_name", None), upper=True),
    F("birth_village_town", "Birth village or town", required=False), F("birth_state", "Birth state", required=False),
    F("birth_district", "Birth district", required=False),
    F("residing_since", "Living at this address since (MM-YYYY)", pattern=PATTERNS["month"], hint="Month and year, like 06-2019"), *SIGN,
]

FIELDS8 = [
    LOGIN, F("application_for", "Who is the application for?", "select", options=[("self", "Myself"), ("other_elector", "Another elector")]),
    F("epic_number", "Voter ID (EPIC) number", "sensitive", pattern=PATTERNS["epic"], hint="3 letters + 7 digits", upper=True),
    F("correction_type", "What do you need?", "select",
      options=[("shifting_of_residence", "Shifting of residence"), ("correction_of_entries", "Correction of entries"),
               ("replacement_epic", "Replacement EPIC without correction"), ("marking_as_pwd", "Marking as person with disability")]),
    F("changes", "Which details need correcting?", "multi", options=[(s, label) for s, label, _ in CHANGES], when=("correction_type", "correction_of_entries")),
    F("applicant_name", "Your name (as the applicant)"), PHONE, F("mobile_owner", "Whose mobile number is it?", "select", options=OWNER, when=("mobile_number", None)),
    *EMAIL, AADHAAR, *SIGN,
]
# proofs for each correction: a document type, then the upload (placed right after the "changes" question)
_proofs = []
for _s, _label, _ in CHANGES:
    _proofs += [F(f"proof_type_{_s}", f"{_label}: which document supports the change?", "select", options=DOCS, when=("changes", _s)),
                F(f"proof_file_{_s}", f"{_label}: upload that document", "file", when=("changes", _s))]
FIELDS8[5:5] = _proofs

# new values typed into Part C (ids/selectors verified from the supplied Form 8 HTML); the other corrections stay manual
_shift, _addr = ("correction_type", "shifting_of_residence"), ("changes", "address")
_ADDR = [("house", "House / building / apartment number", True), ("street", "Street / area / locality", False), ("town", "Town or village", True),
         ("post_office", "Post office", True), ("pin", "PIN code", True), ("tehsil", "Tehsil / taluqa / mandal", False)]
_new = [F("new_first_name", "New first name", when=("changes", "name")), F("new_surname", "New surname", required=False, when=("changes", "name")),
        F("new_relative_name", "New relative's name", when=("changes", "relative_name")),
        F("new_relative_surname", "New relative's surname", required=False, when=("changes", "relative_name")),
        *[F(f"addr_{k}", f"New address: {label}", required=req, when=[_shift, _addr], pattern=PATTERNS["pin"] if k == "pin" else None,
            hint="6-digit PIN code" if k == "pin" else "") for k, label, req in _ADDR],
        F("shift_district", "New address: district", when=_shift),
        F("shift_proof_type", "Document that proves the new address", "select", options=SHIFT_DOCS, when=_shift),
        F("shift_proof", "Upload that document", "file", when=_shift),
        F("replacement_reason", "Why is a replacement EPIC needed?", "select", when=("correction_type", "replacement_epic"),
          options=[("lst", "Lost"), ("drbcf", "Destroyed (flood, fire, other disaster)"), ("mtld", "Mutilated")])]
FIELDS8[FIELDS8.index(next(f for f in FIELDS8 if f["id"] == "applicant_name")):0] = _new

STATUS_FIELDS = [LOGIN, F("reference", "Application reference number", "sensitive"), F("state", "State (only if the tracker asks)", required=False)]

NEXT = ("click", "next")


def plan6(v):
    return [
        ("A", [("set", "state", "state"), ("set", "district", "district"), ("click", "assembly_constituency_radio"),
               ("set", "assembly_constituency_name", "assembly_constituency"), NEXT]),
        ("B", [("set", "first_and_middle_name", "first_middle_name"), ("set", "surname", "surname"), ("set", "upload_photograph", "photo"), NEXT]),
        ("C", [("pick", "relative_type.", "relative_relationship"), ("set", "relative_name", "relative_name"),
               ("set", "relative_surname", "relative_surname"), NEXT]),
        ("D", [("pick", "mobile_owner_", "mobile_owner"), ("set", "mobile_number", "mobile_number"),
               ("pick", "email_owner_", "email_owner"), ("set", "email_id", "email_id"), NEXT]),
        ("E", [("when", "aadhaar_number", [("click", "aadhaar_number_checkbox"), ("set", "aadhaar_number_input", "aadhaar_number")],
                [("manual", "Aadhaar was left blank. Choose the Aadhaar option in the browser window, then press Continue.")]), NEXT]),
        ("F", [("pick", "gender.", "gender"), NEXT]),
        ("G", [("set", "date_of_birth", "date_of_birth"), ("click", "age_proof_document_radio"),
               ("set", "age_proof_document_select", "age_proof_type"), ("set", "upload_age_proof", "age_proof"), NEXT]),
        ("H", [("set", "house_building_apartment_no", "house_no"), ("set", "street_area_locality_mohalla_road", "street_locality"),
               ("set", "village_town", "village_town"), ("set", "post_office", "post_office"), ("set", "pin_code", "pin_code"),
               ("set", "tehsil_taluqa_mandal", "tehsil_mandal"), ("set", "district", "district"), ("set", "state_ut", "state"),  # reuses Part A (to confirm)
               ("click", "address_proof_document_radio"), ("set", "address_proof_document_select", "address_proof_type"),
               ("set", "upload_address_proof", "address_proof"), NEXT]),
        ("I", [NEXT]),  # disability (optional): left for the person to tick in the browser if needed
        ("J", [("set", "family_member_name", "family_member_name"), ("set", "relationship_with_applicant", "family_relationship"),
               ("set", "epic_number", "family_epic"), NEXT]),
        ("K", [("set", "birth_village_town", "birth_village_town"), ("set", "birth_state_ut", "birth_state"),
               ("set", "birth_district", "birth_district"), ("set", "resident_since_mm_yyyy", "residing_since"),
               ("set", "place", "place"), ("set", "date", "declaration_date"), NEXT]),
    ]


def part_c(v, changes):
    """Form 8 Part C actions for the chosen application type. Inputs whose selectors are unknown end in a manual pause."""
    kind = v.get("correction_type")
    if kind == "shifting_of_residence":
        return [("set", f"shift_{k}", f"addr_{k}") for k, *_ in _ADDR] + [
            ("set", "shift_district", "shift_district"), ("set", "shift_proof_type", "shift_proof_type"), ("set", "shift_proof", "shift_proof"), NEXT]
    if kind == "replacement_epic":
        return [("pick", "replacement_", "replacement_reason"), NEXT]
    if kind == "marking_as_pwd":
        return [("manual", "Fill the disability details in the browser window, then press Continue."), NEXT]
    proofs = [a for s, _, portal in CHANGES if s in changes
              for a in (("set", "proof_type", f"proof_type_{s}", portal), ("set", "proof_file", f"proof_file_{s}", portal))]
    typed = [("set", "name_first", "new_first_name"), ("set", "name_surname", "new_surname"),
             ("set", "relative_first", "new_relative_name"), ("set", "relative_surname", "new_relative_surname")] + (
            [("set", f"addr_{k}", f"addr_{k}") for k, *_ in _ADDR] if "address" in changes else [])
    manual = [CHANGES_LABEL[s] for s in changes if s in ("gender", "dob_age", "relation_type", "mobile_number", "photo")]
    return [*[("click", f"correction_checkbox_{s}") for s in changes], *typed, *proofs,
            *([("manual", f"Enter the new {', '.join(manual)} in the browser window, then press Continue.")] if manual else []), NEXT]


def plan8(v):
    changes = [s for s in (v.get("changes") or "").split(",") if s] if v.get("correction_type") == "correction_of_entries" else []
    proofs = [a for s, _, portal in CHANGES if s in changes
              for a in (("set", "proof_type", f"proof_type_{s}", portal), ("set", "proof_file", f"proof_file_{s}", portal))]
    return [
        ("initial_modal", [("pick", "application_for_", "application_for"), ("set", "epic_number", "epic_number"), ("click", "submit_epic")]),
        ("select_details_modal", [("only", "elector_row_radio", "Choose your record in the table in the browser window, then press Continue."),
                                  ("try_click", "next")]),
        ("application_type_modal", [("pick", "", "correction_type"), ("click", "next")]),
        ("A", [NEXT]),  # state / district / constituency: not filled (assumed pre-filled from the EPIC record; edit in the browser if not)
        ("B", [("set", "name_of_applicant", "applicant_name"), ("try_set", "epic_no", "epic_number"),
               ("when", "aadhaar_number", [("click", "aadhaar_number_checkbox"), ("set", "aadhaar_number_input", "aadhaar_number")],
                [("manual", "Aadhaar was left blank. Choose the Aadhaar option in the browser window, then press Continue.")]),
               ("pick", "mobile_", "mobile_owner", "_checkbox"), ("set", "mobile_number_input", "mobile_number"),
               ("pick", "email_", "email_owner", "_checkbox"), ("set", "email_input", "email_id"), NEXT]),
        ("C", [("pick", "", "correction_type", "_radio"), *part_c(v, changes)]),
        ("D", [("set", "place", "place"), ("set", "date", "declaration_date"), NEXT]),
    ]


S6, T6 = load("eci_form6.json")
S8, T8 = load("eci_form8.json")
LEAD = [("signin", "Sign in (CAPTCHA and OTP)"), ("open", "Open the form")]
TAIL = [("captcha", "CAPTCHA and preview"), ("approve", "Your approval"), ("result", "Submitted")]
FORMS = {
    "form6": dict(title="Form 6: New voter", url="https://voters.eci.gov.in/form6", sel=S6, titles=T6, final="L", submits=True,
                  lead=LEAD, tail=TAIL, fields=FIELDS6, plan=plan6),
    "form8": dict(title="Form 8: Correction", url="https://voters.eci.gov.in/form8", sel=S8, titles=T8, final="E", submits=True,
                  lead=LEAD, tail=TAIL, fields=FIELDS8, plan=plan8),
    "status": dict(title="Track application status", submits=False, lead=[("signin", "Sign in (CAPTCHA and OTP)"), ("track", "Look up the reference")],
                   tail=[("read", "Read the result")], fields=STATUS_FIELDS, plan=lambda v: [], titles={}),
}


def shown(field, values, fields=()):
    """A field shows when ANY of its `when` conditions holds (a tuple or a list of tuples) and the field it depends on is shown too."""
    whens = field["when"]
    if not whens:
        return True
    parents = {f["id"]: f for f in fields}
    for name, want in [whens] if isinstance(whens, tuple) else whens:
        answer = values.get(name) or ""
        if (bool(answer) if want is None else want in answer.split(",")) and (name not in parents or shown(parents[name], values, fields)):
            return True
    return False


def visible(key, values):
    fields = FORMS[key]["fields"]
    return [f for f in fields if shown(f, values, fields)]


def check(field, value):
    """Problem text for an answer, or None."""
    value = str(value).strip()
    if not value:
        return None if not field["required"] else "This one is needed."
    allowed = {v for v, _ in field["options"] or []}
    if len(value) > 200 or (field["kind"] == "select" and value not in allowed) or (field["kind"] == "multi" and not set(value.split(",")) <= allowed):
        return "Please choose one of the options."
    if field["kind"] == "date":
        try:
            date.fromisoformat(value)
        except ValueError:
            return "Please enter a valid date."
    if field["pattern"] and not re.fullmatch(field["pattern"], value):
        return field["hint"] or "Please check the format."


def mask(value):
    return value[:2] + "•" * (len(value) - 5) + value[-3:] if len(value) > 6 else "•" * len(value)


def display(field, value):
    """Text for a stored answer in the UI (sensitive ones masked)."""
    if value is None:
        return "Not yet added"
    if value == "":
        return "Skipped"
    if field["kind"] == "sensitive":
        return mask(value)
    if field["options"]:
        names = dict(field["options"])
        return ", ".join(names.get(v, v) for v in value.split(","))
    return value


def outline(key, values):
    """Steps shown in the live progress panel: [{id, title, state, children: [{id, label, state}]}]."""
    form, label = FORMS[key], {f["id"]: f["label"] for f in FORMS[key]["fields"]}

    def kids(actions):
        for op, *a in actions:
            if op == "when":
                yield from kids(a[1] if values.get(a[0]) else a[2])
            elif op.removeprefix("try_") in ("set", "pick") and values.get(a[1]):
                yield {"id": a[1], "label": label[a[1]], "state": "pending"}

    step = lambda id, title, children=(): {"id": id, "title": title, "state": "pending", "children": list(children)}
    return [*[step(*s) for s in form["lead"]],
            *[step(sec, f"Part {sec}: {form['titles'].get(sec, '')}" if len(sec) == 1 else form["titles"].get(sec, sec), kids(acts))
              for sec, acts in form["plan"](values)],
            *[step(*s) for s in form["tail"]]]
