# Saarthi: voter form co-pilot (Playwright)

**Not a government website.** Helps with Form 6 (new voter), Form 8 (correction) and Track Application Status on https://voters.eci.gov.in/.
You answer one simple question at a time; Saarthi then opens a **real browser window on your computer**, fills the portal section by
section (pressing each section's Next), and waits for you at every CAPTCHA, OTP and the final preview. You can type in that window
yourself at any time. The portal is never submitted unless you type `SUBMIT` in the app.

## Run
```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
cp .example.env .env                                  # optional: PORT (default 8080), HOST (default 127.0.0.1)
python app.py                                         # http://localhost:8080
```
Run it on the computer whose screen you are using: the browser window opens where the app runs (it is headed, not for servers/Docker).
Run one process only (runs live in memory). Tests: `python -m unittest -v`.

## Files
| File | What it does |
|---|---|
| `app.py` | Flask routes, sessions, CSRF/CSP headers, validation. No form or browser logic. |
| `forms.py` | The registry: fields, dropdown options, fill plans, step lists. **Add or change form steps here.** |
| `runner.py` | One headed Playwright browser per run in its own thread; asks the person via `Run.ask`; executes plan actions. |
| `check_status.py` | Sign-in (CAPTCHA + OTP) and status tracking, adapted from the original terminal script. |
| `locators.py` | Turns the strings in `selectors/*.json` into Playwright locators (no `eval`); find/select/upload helpers. |
| `files.py` | Pillow resizing: photo to 413x531 px JPG, proofs to JPG under 2 MB, PDFs checked for 2 MB. All in memory. |
| `selectors/eci_form6.json`, `eci_form8.json` | The portal selectors (primary + alternatives per field). |
| `templates/` | `base.html` (layout, CSS, JS), `_chooser`, `_question`, `_review`, `_run`, `_side_form`, `_side_progress`, `_macros`. |

## Change a selector or a step
* **Selector changed on the portal:** edit its entry in `selectors/*.json` (`primary` first, then `alternatives`). Keys are `<section>.<field>`, e.g. `B.surname`, `B.next`. Strings use Playwright-Python style: CSS, or `get_by_role('button', name='Next')`, `.first()`, `.nth(1)`, `locator(...).filter({ hasText: '...' })`.
* **New question / field:** add an `F(...)` to the form's field list in `forms.py`.
* **New fill step:** add an action to the section in `plan6` / `plan8` (`set`, `pick`, `click`, `manual`, `when`; prefix `try_` to ignore failures). `python -m unittest` fails if a plan points at a selector key that does not exist.
* **Upload limits:** `MAX` and `PHOTO_PX` at the top of `files.py`.

## What is stored
Nothing on disk, no answers in logs. Answers, uploaded (resized) files and run state live in process memory for the session (30 min idle) and are dropped on Start over.
The browser window uses a fresh private profile. The text the portal shows at the end is displayed to you only. See `context.md` for what is verified and what is not.
