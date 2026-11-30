# context.md: Saarthi (hand-off for another Claude / developer)

Three parts. **Part C** = the Demo (latest). **Part A** = confirm-and-correct loop. **Part B** = earlier voice-mode build.

---
# Part C: Demo (practice portal + voice run)

## The brief (verbatim summary)
Add a **Demo** action that runs the voice (or text-fallback) flow with the existing confirm/correct loop and Playwright against a **local demo form** in `demo/`, so no real portal, OTP or record is touched. 6 fields: name, email, Aadhaar, change in Aadhaar name, proof document, captcha, plus the submit button. Add `selectors/demo.json` (conventions of `eci_form6.json`), `demo.py` (conventions of `form8.py` / the status script), homepage links, and `break.md` (every failure logged BEFORE its fix). Constraints unchanged: code first; `sarvam-105b-conversations` ONLY after a "no" on a non-sensitive field; Aadhaar/EPIC/login ID local regex only; nothing sensitive on disk or in logs; no new dependencies; "before each line: does it need to exist? does the standard library do it?"

## Decisions the user made (asked before building)
| Question | Answer |
|---|---|
| Two copies of the code exist (root flat files = stale; `src/form_helper/` = live) | New files go in **`src/form_helper/` only**. Root copies untouched. |
| What does the Demo button do | **Voice run on `/assistant`** (the existing "Type instead" box is the text fallback). |
| `check_application.py` does not exist | Template = `form8.py` + `check_status.py`. |

## What was built (all under `src/form_helper/`)
| File | What |
|---|---|
| `demo/index.html` | The practice portal (one file: HTML+CSS+JS). Sections A (name, email, Aadhaar) -> B (new name, proof file) -> C (captcha, "Preview and Submit") -> review -> Submit. Sections are revealed by Next; the inputs' own `required`/`pattern` rules gate each Next. Not styled like a government site and says so. Fixed captcha text `7K3QX`. |
| `selectors/demo.json` | Primary + alternatives per field, same shape as `eci_form8.json` (`<section>.<field>`, `navigation.next`). **Actually used** by `demo.py` through `locators.load/find` (the ECI json files are not). |
| `demo.py` | `TITLE/SUBTITLE/STEPS/run(page)` like `form8.py`; `check(form, proof)` = what the portal's Submit does (called by `app.py`); `url()` = `http://127.0.0.1:$PORT/demo-portal`. Uses `ask_fill/ask_upload/ask_user/next_part`, so the voice read-back, section review and correction loop work unchanged. Wrong captcha -> shows the portal's message in a Continue prompt and submits again. |
| `app.py` | `FLOWS["demo"]` (so `/typing` also lists a Demo card: typing mode), `POST /api/demo` (starts a **voice** run; POST + `X-Saarthi` so another site cannot start it), `GET /demo-portal`, `POST /demo-portal/submit` (-> `demo.check`; returns the fixed reference `DEMO-0001` and the Aadhaar masked; nothing stored). |
| `templates/homepage.html` | Demo band: "Start the demo" button (POST `/api/demo`, then `/assistant`), "Open the demo form" (`/demo-portal`), "Demo by typing" (`/typing`). |
| `tests/test_demo.py` | 7 tests: portal validation, routes/headers, button starts a voice run, selector keys exist, field classification, **every primary and alternative selector matches the live portal**, and a full voice-loop run in real Chromium (skips without `DISPLAY`: run `xvfb-run -a python -m unittest tests.test_demo -v`). `tests/test_voice.py`: `demo.py` added to the classification scan. |
| `break.md` | Failure log (pre-fix findings + fixes). |

Field ids reuse the existing lists in `voice.py` (no edit there): `name_of_applicant`, `email_id`, `new_first_name` = non-sensitive (LLM may fix after a "no"); `aadhaar_number` = sensitive (regex only, masked on screen, last 4 read aloud); `captcha` = box on screen, never voice; `demo_proof_file` = file picker.

## Verified / NOT verified
Verified: see `break.md` (42 tests; only the 5 pre-existing `test_core` errors remain). NOT verified: real Sarvam calls (no key here), real microphone, Hindi/Telugu, Docker image. In Docker the browser reaches the portal at `127.0.0.1:$PORT`; compose sets `PORT=8080`, same as gunicorn's bind.

## Notes / limits
* `test_core.py` (5 errors) tests the old unwired design: left as is (`break.md` #1).
* The demo does not hit the network except Sarvam (voice) and its own loopback portal.
* Without `SARVAM_API_KEY` the page says voice is off; "Type instead" and `/typing` still run the demo.

---
# Part A: confirm-and-correct loop for collected details

## The brief (verbatim)
> You are an expert Python and frontend systems engineer. In Saarthi (`form-helper`), implement a confirmation and correction loop for collecting user details before Playwright fills fields on the ECI portal, keeping deterministic code first and calling the Sarvam AI LLM API (`sarvam-105b-conversations` on `https://api.sarvam.ai/v1/chat/completions`) ONLY when the user says the value is incorrect.
>
> **1. Flow per field.** (1) Ask. (2) Capture & local code cleanup: trim whitespace/punctuation in code and run regex extraction/normalization/validation in Python when the field is an ID or number (no LLM call). (3) Repeat & ask for confirmation: read back the cleaned value. (4) Check confirmation: if confirmed ("yes", "correct", "haan", "sahi hai", "avnu") do NOT call the LLM, accept the value, pass it to the form-filling step, next field. If incorrect: if it is not Aadhaar, EPIC or other sensitive detail (reference_id in check_status.py is not sensitive; make a list of sensitive and non-sensitive stuff which can be easily edited), call the Sarvam Chat Completions API (`POST https://api.sarvam.ai/v1/chat/completions`, header `api-subscription-key: SARVAM_API_KEY`, model `sarvam-105b-conversations`) with the current value, field context and the user's correction to produce the updated candidate. If it is sensitive, use in-house regex corrections or a small local model (should not take too much time or resource). The model and regex corrections are only for sensitive details and only if the user says it's incorrect. (5) Loop until confirmed.
>
> **2. Constraints.** Call `sarvam-105b-conversations` ONLY when the user says the value is incorrect, never on initial capture or confirmation. Standard library / deterministic Python for trimming, formatting, ID/number regex before any LLM fallback. Keep collected details and transcripts in runtime memory only: do not write sensitive inputs or IDs to disk or logs. Integrate with the existing Flask/Playwright flow without unrequested dependencies or over-engineered wrappers.
>
> If about to run out of tokens, return the half-finished zip plus context.md. Do not assume anything; ask questions if ambiguous. Before each line ask: 1. Does this need to exist? 2. Does the standard library already do it?

## Decisions the user made (asked before building)
| Question | Answer |
|---|---|
| Which fields are sensitive? | **Sensitive (local regex only):** Aadhaar, EPIC (incl. family EPIC). **Non-sensitive (LLM allowed):** names, address, PIN, place, document names, reference number, **mobile number, email, date of birth**. |
| "Small local model"? | **Regex + difflib only.** No new dependency, no model download. |
| Which answers get the read-back? | **Typed-in values + choices** (text, tel, date, select, multi). NOT `ok` (Continue) and NOT section review: they already are confirmations. |

Judgement calls I made (flag to the user if wrong): `login_id` was on neither list the user gave. It can be an EPIC number, so it is **sensitive**. A field on neither list counts as sensitive (fail-safe). Choices (select/multi) are corrected by re-matching the options in code, never by the LLM.

## Repo state found before this work
The repo already had a yes/no read-back in `app.py` (`VOICE_PENDING`, `voice.confirm`, `voice.confirmation`, `voice.validate`), but a "no" only re-asked the question, and two tests in `test_voice.py` were stale (they expected the old direct submit). `test_core.py` also failed before this work (it tests the old, unwired design) and still does: 5 errors, unchanged.

## What was built
| File | Change |
|---|---|
| `voice.py` | `SENSITIVE_FIELDS`, `NON_SENSITIVE_FIELDS`, `is_sensitive()` (**the two editable lists, at the top**). `decide(said)` -> (True/False/None, correction): handles "no, it's Sharma", "sahi nahi hai", "avnu"/"avunu"/"haan"; `confirm()` now wraps it. `needs_confirm(p)`. `fix_local(p, current, said)`: regex-only repair of IDs/numbers ("third digit is five", "last two digits 4 5", "replace 3 with 9", "5 not 3", or the whole value again; a bare "o"/"oh" -> asks letter O vs zero, never guesses). `correct(p, current, said)`: select/multi -> `interpret`; sensitive -> `fix_local`; other -> `sarvam.extract` with an instruction holding the field label, hint and old value, falling back to `fix_local` if the LLM is off (`SARVAM_LLM=0`), errors or says NONE; the result always goes through `validate()`. `interpret`: pulls a pattern ID out of a sentence ("my epic number is A B C 1 2 ..."), compacts a spoken `reference_number`. `validate`: also checks ISO dates and e-mail shape. `confirmation`: dates are read in words. `stt_mode(..., confirming)`: a yes/no is always translated to English. New phrase `askfix` (en/hi/te). |
| `app.py` | `/api/voice/hear` rewritten: fresh answer -> `interpret` + `validate` (code only) -> read back; then `decide()`: yes -> `run.submit`; no -> `voice.correct` -> read back again; loops until yes. One pending value in memory (`VOICE_PENDING["answer"]`), dropped on submit/stop/new run or when the question changes. Sarvam errors are now logged as type + HTTP status only (`sarvam_failed`), because error bodies can echo what was said. |
| `templates/voice.html` | 2 lines: a read-back/correction counts as progress, so the 8-retry cap no longer ends a long correction session. |
| `test_voice.py` | 11 new tests (23 total, all pass): `decide`, `fix_local`, field classification completeness (fails if a new `ask_fill`/`ask_auto` field is on neither list), LLM called exactly when it should be (never on capture/confirm, never for sensitive, never for choices), loop until yes, fallback when the LLM errors, nothing sensitive in stdout. Mutation-checked: sending sensitive fields to the LLM, or unlisting a field, makes tests fail. |

## Per-field state machine (app.py)
1. Prompt asked (runner). Person speaks -> Sarvam STT.
2. `interpret()` + `validate()` in code. Invalid -> spoken problem (+ the field's hint), ask again.
3. `needs_confirm`? No -> submit. Yes -> store `{value, awaiting: "confirm"}`, say "I heard: ... Is that correct?"
4. Next utterance, `decide()`:
   - unclear -> read back again.
   - yes -> `run.submit` (Playwright fills it). No LLM.
   - no + words -> those words are the correction. Bare no -> say "What is the correct value?" (`awaiting: "correction"`); the next utterance is the correction. (For choices: the question and options are asked again.)
   - `voice.correct(...)` -> new candidate -> `awaiting: "confirm"` -> back to step 4. If the correction cannot be applied the value stays, the problem is spoken, and the person tries again.

## Verified here
- `python -m unittest test_voice` -> 23 tests OK (offline; Sarvam is mocked). JS in `voice.html` parses (node).
## NOT verified
- **Real calls to `sarvam-105b-conversations`**: no API key in the build sandbox. `sarvam.extract` (existing code) assumes `choices[0].message.content` is the bare answer; if that model returns reasoning text or empty content, the result will fail `validate()`, be shown, and be corrected by the person. Run `python sarvam.py` with a key ("chat ok:" line) first.
- Hindi/Telugu yes/no words in real STT output ("avnu", "sahi hai" etc. are matched as Latin text only; if STT returns Devanagari/Telugu script they will not match: add them to `YES_WORDS`/`NO_WORDS`). Not tested against the live portal or a real browser/microphone.

## Known limits / notes
- Reading a value back sends it to Sarvam text-to-speech (an Aadhaar number is spoken in full during the read-back, and shown on screen, because the person must check it). `SARVAM_SPEAK_PERSONAL` is defined in `sarvam.py` but nothing reads it: pre-existing, untouched.
- Non-sensitive corrections always go to the LLM first (as the brief says), even for a plain "no, it's Sharma". If you prefer code first and the LLM only when code cannot parse it, change `correct()` in `voice.py`.
- The pending value of the question being confirmed lives in `VOICE_PENDING` (process memory) until yes / stop / new run. Nothing is written to disk by this work.

---
# Part B: earlier voice-mode build

### The original brief (verbatim summary)
Role: senior Python, voice-UX and Playwright engineer on the **Saarthi ECI Voter Portal** MVP.
1. Keep the typing flow intact in a separate route; link to it from the homepage; homepage = voice interface only (no typing boxes). **Do not modify the right-panel live browser preview.**
2. Follow the hardcoded flows in `form6.py`, `form8.py`, `check_status.py` (same order, selectors, Playwright behaviour). No dynamic field discovery.
3. Minimal calm UI. Manual boxes ONLY for Captcha and file uploads (plus a final review view). Gemini/ChatGPT-style mic states: idle, listening (visual feedback), processing, speaking, barge-in / mute / stop.
4. Sarvam AI for STT and TTS; replay/interrupt; `SARVAM_API_KEY` env handling; clear error messages.
5. Flow: ask what to do -> route to form6 / form8 / status (unsupported -> say and show it, offer options again) -> ask each field by voice, fill via Playwright -> captcha/file = box/picker on the left -> before each next section read back + confirm, allow going back to fix -> full summary before submit, read key details aloud -> user clicks Submit.
6. Inspect code first; ask when ambiguous; "before each line: does it need to exist? does the standard library already do it?"

### Decisions the user made (asked before building)
- Login ID by voice; the **OTP uses a box** (like captcha). Aadhaar/EPIC/mobile are spoken.
- "Go back" = correct answers **within the current section, before its Next is pressed** (uses existing selectors only). Earlier, already-saved sections cannot be reopened (no selector exists; untestable here).
- Final submit = a **Submit button in the left panel**; it answers the script's existing `confirm_submit` prompt with "SUBMIT", so `form6.py`/`form8.py` are untouched.
- Languages: **English, Hindi, Telugu** (Tamil from the old `sarvam.py` was dropped).

### Repo facts found
- Live app: `app.py` + `runner.py` + flows + `templates/home.html` + `templates/workspace.html`. Flows call `ask_user/ask_fill/ask_select/ask_upload/ask_auto`, which block the Playwright worker until the left panel answers (`/api/state`, `/api/answer`, `/api/upload`).
- NOT wired to `app.py` (an older design; left alone): `templates/index.html`, `_chooser/_question/_review/_run/_side_*`, `_macros`, `mock_portal.html`, `forms.py`, `ui.css`, `test_acceptance.py`, `form_rules.json`. `test_core.py` already fails before this work (it tests that older design: CSRF meta tag, forms.py).
- `check_status.py` waits `page.wait_for_timeout(300000)` (5 min) before asking for the reference number. Pre-existing; not changed.

### What was built
| File | Change |
|---|---|
| `app.py` | `/` = voice page; `/typing` = old home. `launch()` extracted from `start()` (typing route behaves the same). New: `GET /api/voice/state`, `POST /api/voice/hear`, `POST /api/voice/say`. |
| `runner.py` | `Run(..., voice=False)`. In voice runs: every answer is recorded with its `apply` (how to refill it); `step()` starts a section list; `next_part()` first calls `Run.review(part)` (read back -> "change X" re-asks that field and refills it -> continue). `confirm_submit` prompts carry all sections as `items`. Helpers (`ask_fill/select/upload`) pass their locator action as `apply`. Typing runs: no recording and no review prompt, so no behaviour change. |
| `voice.py` (new) | Phrases (en/hi/te), `route()`, `interpret()` (select via difflib/word match, digits, dates, e-mail, month-year, review commands), `say()` (what to speak per prompt), `stt_mode()`, `keyterms()`. |
| `sarvam.py` | `.env` loader, `translate()`, explicit TTS speaker, `MIMES`, languages en/hi/te. |
| `templates/voice.html` (new) | Left: orb (idle / listening with level-driven pulse / understanding / speaking / working), caption, "You said", Replay, Type instead, cards (select chips, captcha/OTP box, file picker, section review with Change, final summary + Submit, result). Right: copy of the workspace live feed code (workspace.html itself is untouched). |
| `test_voice.py` (new) | 12 offline tests (interpretation, review/edit loop with a fake browser, routes with Sarvam stubbed). |
| `requirements.txt`, `.example.env`, `README.md` | `requests` was missing; HOST typo `127.0.0.0` -> `127.0.0.1`; Sarvam vars; docs. |

### How voice hooks into the runner (no flow edits)
The flows are unchanged. The voice page polls `/api/voice/state` (= `Run.view()` + `say`, `listen`, `manual`, `turn`) and answers through the same `Run.submit` as typing. `/api/voice/hear`: audio -> Sarvam STT -> (no run: `route()` -> `launch(key, spoken=True)`) or (`interpret()` for the open prompt -> `Run.submit`). Hindi/Telugu: STT mode `translate` (to English) or `translit` (names/addresses), prompts are translated with Sarvam `translate` and cached; field values reach the portal in English.
Turn-taking is in the page's JS: speak -> auto-listen (silence ends the turn) -> send; tap the orb to interrupt speech or end recording; Mute, Replay, Stop; 3 retries then "tap the mic".

### Verified here
- `python -m unittest test_voice` passes (12 tests).
- End to end in real Chromium with a fake microphone, stubbed Sarvam and a fake flow: route -> spoken text answer -> spoken select -> section read-back -> "change name" -> refill -> continue -> captcha box -> summary -> Submit -> result. No JS errors.
### NOT verified (no key, no portal access from the build sandbox)
- Real Sarvam calls (parameters were checked against docs.sarvam.ai: `/speech-to-text` saaras:v4 with `mode`/`keyterms`, `/text-to-speech` bulbul:v3, `/translate` sarvam-translate:v1). Run `python sarvam.py` with your key first.
- Hindi/Telugu quality (STT translate/translit, translated prompts, TTS).
- Any run against the real voters.eci.gov.in portal.

### Known limits
- Only answers given through `ask_fill/select/upload/auto` can be changed at the read-back; direct `ask_user` choices that branch the flow (constituency type, Aadhaar yes/no, relative type...) are shown but "cannot be changed here".
- Form 8 "Elector details" / "Application type" and the sign-in steps have no `next_part`, so no read-back there. The login ID is never read back or listed.
- No spoken barge-in (talking over Saarthi): tap the orb. This avoids Saarthi hearing itself.
- Aadhaar is masked on screen and only the last 4 digits are read aloud. Voice answers (including Aadhaar/EPIC) are sent to Sarvam as audio.
- Names/addresses: say just the value ("Sharma"); English lead-ins like "my surname is" are stripped, Hindi/Telugu ones are not.
- Left-panel UI text is English; only what is spoken is localised.
- `/workspace` (typing) still sends Home/Stop to `/`, which is now the voice page; change the two `"/"` in workspace.html to `"/typing"` if you want typing users to return to the typing home.
