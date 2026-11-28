# Debug notes

## Ration card form failed to fill (fixed, 2026-11-28)

**Scope:** seen only on `ration` (practice portal). Voter 8, PAN, Passport and Driving Licence passed in the same run.

**Symptom**

```
Locator.fill: Timeout 8000ms exceeded
  get_by_label("Bank Account Number") resolved to <input disabled name="bank_account">
```

**Cause (inferred from the practice portal script, consistent with the fix working)**

1. With `chaos=1` the portal silently wipes the address 300 ms after it loses focus.
2. Later fields unlock only when every earlier required field has a value, so the wipe locks them again.
3. `Portal.fill` repaired wiped values only after the whole first pass. If the wipe landed mid-pass,
   it waited on a locked field and gave up.

Ration has extra fields after the address (Aadhaar, bank account, IFSC), which widens the timing window.
Welfare has the same fields, so it was exposed to the same race.

**Fix (`app.py`, `Portal.fill`)**

When a field cannot be set, check the earlier answers. If one was wiped, start another pass and refill
it (at most 4 passes). If nothing was wiped, fail at once as before and show the "needs help" drawer.

**Verified:** all six fillable forms reach the preview, and the full `test_acceptance.py` run passes.

**How to isolate a single form again**

Every form shares one engine, so a failing form can be separated like this:

- `PORTAL_MODE=mock MOCK_CHAOS=0 python app.py`. If the form passes with chaos off, it is a timing or reset problem.
- Check that form's `fields` list in `form_rules.json`, and each field's `selectors`.
- On an official portal, a failure is most likely a wrong selector. None of them has been checked against a real site.

## Not a bug

`portal intervention: Error` in the test log is expected: a test makes the portal unreachable on purpose.
