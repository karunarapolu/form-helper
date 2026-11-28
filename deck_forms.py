"""Form registry. To add a form, add one entry to FORMS; app.py and index.html need no change.

Field: (id, label, kind, required). kind: text | date | sensitive | file | "a,b,c" (dropdown).
Create the Deck task for a new entry with:  python deck_forms.py
"""
import os

AGENT_ID = os.environ.get("DECK_AGENT_ID") or "agt_znZGTkzwzitgECEf"
SOURCE_ID = os.environ.get("DECK_SOURCE_ID") or "src_gevve4RcH0TynjWb"  # https://voters.eci.gov.in

RULES = (
    "Work only on https://voters.eci.gov.in/. If sign-in is needed, use {mobile_number} when given, otherwise ask. "
    "Ask the user for any captcha you cannot read and for every one-time code. "
    "Never repeat codes, captcha text, ID numbers or phone numbers in the output. "
    "Never guess a missing value: ask the user. "
)
SUBMIT_RULE = (
    "Final submission rule: if {submit_mode} is not exactly 'confirm', stop at the preview and never press the final "
    "Submit button; return submitted=false. If it is 'confirm', stop at the preview and ask the user a question telling "
    "them to check the screen and type SUBMIT. Press Submit only if the answer is exactly SUBMIT."
)
SUBMIT_OUTPUT = {
    "submitted": ("boolean", "True only if the final Submit button was pressed and the portal confirmed it"),
    "application_reference_number": ("string", "Reference number shown after submission, else null"),
    "notes": ("string", "What was filled and anything still missing or rejected, without ID or phone numbers"),
}
ADDRESS = [
    ("house_no", "House number or name", "text", True),
    ("street_locality", "Street or locality", "text", False),
    ("village_town", "Village or town", "text", True),
    ("post_office", "Post office", "text", True),
    ("pin_code", "PIN code", "text", True),
    ("tehsil_mandal", "Tehsil or mandal", "text", False),
]
AREA = [
    ("state", "State", "text", True),
    ("district", "District", "text", True),
    ("assembly_constituency", "Assembly constituency", "text", True),
]

FORMS = {
    "form6": {
        "title": "Form 6: New voter",
        "task_env": "DECK_TASK_FORM6", "task_id": "task_0vmko4qSnddnaLcy",
        "task_name": "Saarthi: ECI Form 6 new voter registration",
        "goal": "Fill ECI Form 6 (new voter registration) with the input values and attached files. " + SUBMIT_RULE,
        "submits": True,
        "steps": ["Sign in (CAPTCHA and OTP)", "Open Form 6", "Fill details", "Attach documents", "Preview", "Your approval"],
        "fields": [
            *AREA,
            ("first_middle_name", "First and middle name", "text", True),
            ("surname", "Surname", "text", False),
            ("relative_name", "Relative's name", "text", True),
            ("relative_relationship", "Relationship", "Father,Mother,Husband,Wife", True),
            ("mobile_number", "Mobile number", "sensitive", True),
            ("email_id", "Email", "sensitive", False),
            ("aadhaar_number", "Aadhaar number", "sensitive", False),
            ("gender", "Gender", "Male,Female,Third gender", True),
            ("date_of_birth", "Date of birth", "date", True),
            ("birth_village_town", "Birth village or town", "text", False),
            ("birth_district", "Birth district", "text", False),
            ("birth_state", "Birth state", "text", False),
            *ADDRESS,
            ("residing_since_month_year", "Living here since (MM/YYYY)", "text", True),
            ("disability_details", "Disability (only if applicable)", "text", False),
            ("family_roll_details", "Family member's roll details (optional)", "text", False),
            ("photo", "Passport photo", "file", True),
            ("age_proof", "Proof of date of birth", "file", True),
            ("address_proof", "Proof of address", "file", True),
        ],
        "output": SUBMIT_OUTPUT,
    },
    "form8": {
        "title": "Form 8: Correction",
        "task_env": "DECK_TASK_FORM8", "task_id": "task_QpRNOQt1Fi784TON",
        "task_name": "Saarthi: ECI Form 8 correction",
        "goal": "Fill ECI Form 8 for the existing elector {epic_number}, for the purpose {correction_type}, "
                "applying {change_details}, with the attached files. " + SUBMIT_RULE,
        "submits": True,
        "steps": ["Sign in (CAPTCHA and OTP)", "Open Form 8", "Find your voter record", "Fill changes", "Preview", "Your approval"],
        "fields": [
            ("epic_number", "Voter ID (EPIC) number", "sensitive", True),
            ("correction_type", "What do you need?",
             "Shifting of residence,Correction of entries,Replacement of EPIC,Marking as person with disability", True),
            ("change_details", "What should change, and to what?", "text", True),
            ("mobile_number", "Mobile number", "sensitive", True),
            *AREA,
            *[(i, label, kind, False) for i, label, kind, _ in ADDRESS],
            ("aadhaar_number", "Aadhaar number", "sensitive", False),
            ("supporting_proof", "Proof for the change", "file", False),
            ("photo", "New photo (only if changing photo)", "file", False),
        ],
        "output": SUBMIT_OUTPUT,
    },
    "status": {
        "title": "Track application status",
        "task_env": "DECK_TASK_STATUS", "task_id": "task_NkhRDtdlBzYjq6V5",  # your existing, already working task
        "task_name": "Check voter application status",
        "goal": "Sign in, open Track Application Status, look up {application_reference_number} and return what is shown.",
        "submits": False,
        "steps": ["Sign in (CAPTCHA and OTP)", "Open Track Application Status", "Look up reference", "Read result"],
        "fields": [("application_reference_number", "Application reference number", "sensitive", True)],
        "output": {
            "application_status": ("string", "Current status of the application"),
            "application_type": ("string", "Type of voter application"),
            "last_updated_date": ("string", "Date the status was last updated"),
        },
    },
}


def task_id(key):
    return os.environ.get(FORMS[key]["task_env"]) or FORMS[key]["task_id"]


def task_body(key):
    """The POST /v2/tasks body built from a registry entry."""
    form, props, secret = FORMS[key], {}, []
    for name, label, kind, _ in form["fields"]:
        if kind == "file":
            props[name] = {"type": "object", "description": label, "properties": {
                "purpose": {"const": "attachment"}, "file_name": {"type": "string"},
                "content_type": {"type": "string"}, "data": {"type": "string", "contentEncoding": "base64"}}}
        else:
            props[name] = {"type": "string", "description": label}
            secret.append(name)  # Deck vaults these instead of storing them with the run
    if form["submits"]:
        props["submit_mode"] = {"type": "string", "description": "'preview' or 'confirm'"}
    return {
        "name": form["task_name"], "agent_id": AGENT_ID, "prompt": RULES + form["goal"],
        "input_schema": {"type": "object", "properties": props, "tokenized": secret},
        "output_schema": {"type": "object", "properties": {
            k: {"type": t, "description": d} for k, (t, d) in form["output"].items()}},
        "settings": {"sensitive": True},
    }


if __name__ == "__main__":  # create tasks for entries that have no task id yet
    import app  # loads .env and provides the Deck client
    for key in app.registry.FORMS:
        if not app.registry.task_id(key):
            made = app.deck("POST", "/tasks", json=app.registry.task_body(key))
            print(f"{app.registry.FORMS[key]['task_env']}={made['id']}")
