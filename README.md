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

## Docker

```bash
docker compose build
docker compose up
```
Run these to open the files in docker.

## Voice mode (home page) and typing mode
`/` is the public landing page. Choose **Use Saarthi** to open `/assistant`, the voice assistant: Saarthi asks what you want (Form 6, Form 8, application status), then asks each question aloud, listens, fills the portal,
reads each section back before pressing its Next (say "change surname", or tap Change), shows a full summary and waits for you to press Submit.
Captcha, OTP and file uploads use a box / file picker on the left. `/typing` is the original typing flow, unchanged. The right-hand live browser is the same in both.
Set `SARVAM_API_KEY` in `.env` (see `.example.env`) and restart; without it the voice page says so and the typing flow keeps working.
Languages: English, Hindi, Telugu (pick in the header). Tests that need no key and no browser: `python -m unittest tests.test_voice -v`.
`context.md` explains the design for anyone continuing the work.

## Files
| File | What it does |
|---|---|
| `src/form_helper/app.py` | Flask routes, sessions, CSRF/CSP headers, validation. No form or browser logic. |
| `src/form_helper/forms.py` | The registry: fields, dropdown options, fill plans, step lists. **Add or change form steps here.** |
| `src/form_helper/runner.py` | One headed Playwright browser per run in its own thread; asks the person via `Run.ask`; executes plan actions. |
| `src/form_helper/check_status.py` | Sign-in (CAPTCHA + OTP) and status tracking, adapted from the original terminal script. |
| `src/form_helper/locators.py` | Turns the strings in `src/form_helper/selectors/*.json` into Playwright locators (no `eval`); find/select/upload helpers. |
| `src/form_helper/voice.py` | Voice logic, no Flask/browser: spoken phrases (en/hi/te), routing, turning a transcript into a field value, what to say for each prompt. |
| `src/form_helper/sarvam.py` | Sarvam AI speech-to-text, text-to-speech, translate; reads `.env` from the project root. `python sarvam.py` checks your key. |
| `src/form_helper/templates/voice.html` | The voice page (home). `home.html` + `workspace.html` are the typing flow at `/typing`. |
| `src/form_helper/demo.py`, `demo/index.html`, `selectors/demo.json` | The Demo: a practice form served at `/demo-portal` and the flow that fills it (same confirm/correct loop). Start it from the homepage's **Start the demo**. |
| `src/form_helper/files.py` | Pillow resizing: photo to 413x531 px JPG, proofs to JPG under 2 MB, PDFs checked for 2 MB. All in memory. |
| `src/form_helper/selectors/eci_form6.json`, `eci_form8.json` | The portal selectors (primary + alternatives per field). |
| `src/form_helper/templates/` | `base.html` (layout, CSS, JS), `_chooser`, `_question`, `_review`, `_run`, `_side_form`, `_side_progress`, `_macros`. |

## Change a selector or a step
* **Selector changed on the portal:** edit its entry in `src/form_helper/selectors/*.json` (`primary` first, then `alternatives`). Keys are `<section>.<field>`, e.g. `B.surname`, `B.next`. Strings use Playwright-Python style: CSS, or `get_by_role('button', name='Next')`, `.first()`, `.nth(1)`, `locator(...).filter({ hasText: '...' })`.
* **New question / field:** add an `F(...)` to the form's field list in `src/form_helper/forms.py`.
* **New fill step:** add an action to the section in `plan6` / `plan8` (`set`, `pick`, `click`, `manual`, `when`; prefix `try_` to ignore failures). `python -m unittest` fails if a plan points at a selector key that does not exist.
* **Upload limits:** `MAX` and `PHOTO_PX` at the top of `src/form_helper/files.py`.

## What is stored
Nothing on disk, no answers in logs. Answers, uploaded (resized) files and run state live in process memory for the session (30 min idle) and are dropped on Start over.
The browser window uses a fresh private profile. The text the portal shows at the end is displayed to you only. See `context.md` for what is verified and what is not.

## Confirm and correct (voice)

Every typed-in value and choice is read back ("I heard ... Is that correct?"). Say yes (also haan, sahi hai, avunu) to accept it.
Say no, optionally with the fix ("no, the last digit is 5"). Aadhaar, EPIC and login-ID fixes use local regex only; other fields are
fixed by the Sarvam chat model, and only after a "no". Which fields are which: `SENSITIVE_FIELDS` / `NON_SENSITIVE_FIELDS` at the top of `src/form_helper/voice.py`.

## Demo
Homepage -> **Start the demo** opens the voice assistant already on a practice form (`/demo-portal`, served by this app; no real portal is touched). Typing: `/typing` -> Demo. Test: `xvfb-run -a python -m unittest tests.test_demo -v`. Failures found while building it: `break.md`.
