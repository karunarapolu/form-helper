# context.md: Saarthi voice mode (hand-off for another Claude / developer)

## The original brief (verbatim summary)
Role: senior Python, voice-UX and Playwright engineer on the **Saarthi ECI Voter Portal** MVP.
1. Keep the typing flow intact in a separate route; link to it from the homepage; homepage = voice interface only (no typing boxes). **Do not modify the right-panel live browser preview.**
2. Follow the hardcoded flows in `form6.py`, `form8.py`, `check_status.py` (same order, selectors, Playwright behaviour). No dynamic field discovery.
3. Minimal calm UI. Manual boxes ONLY for Captcha and file uploads (plus a final review view). Gemini/ChatGPT-style mic states: idle, listening (visual feedback), processing, speaking, barge-in / mute / stop.
4. Sarvam AI for STT and TTS; replay/interrupt; `SARVAM_API_KEY` env handling; clear error messages.
5. Flow: ask what to do -> route to form6 / form8 / status (unsupported -> say and show it, offer options again) -> ask each field by voice, fill via Playwright -> captcha/file = box/picker on the left -> before each next section read back + confirm, allow going back to fix -> full summary before submit, read key details aloud -> user clicks Submit.
6. Inspect code first; ask when ambiguous; "before each line: does it need to exist? does the standard library already do it?"

## Decisions the user made (asked before building)
- Login ID by voice; the **OTP uses a box** (like captcha). Aadhaar/EPIC/mobile are spoken.
- "Go back" = correct answers **within the current section, before its Next is pressed** (uses existing selectors only). Earlier, already-saved sections cannot be reopened (no selector exists; untestable here).
- Final submit = a **Submit button in the left panel**; it answers the script's existing `confirm_submit` prompt with "SUBMIT", so `form6.py`/`form8.py` are untouched.
- Languages: **English, Hindi, Telugu** (Tamil from the old `sarvam.py` was dropped).

## Repo facts found
- Live app: `app.py` + `runner.py` + flows + `templates/home.html` + `templates/workspace.html`. Flows call `ask_user/ask_fill/ask_select/ask_upload/ask_auto`, which block the Playwright worker until the left panel answers (`/api/state`, `/api/answer`, `/api/upload`).
- NOT wired to `app.py` (an older design; left alone): `templates/index.html`, `_chooser/_question/_review/_run/_side_*`, `_macros`, `mock_portal.html`, `forms.py`, `ui.css`, `test_acceptance.py`, `form_rules.json`. `test_core.py` already fails before this work (it tests that older design: CSRF meta tag, forms.py).
- `check_status.py` waits `page.wait_for_timeout(300000)` (5 min) before asking for the reference number. Pre-existing; not changed.

## What was built
| File | Change |
|---|---|
| `app.py` | `/` = voice page; `/typing` = old home. `launch()` extracted from `start()` (typing route behaves the same). New: `GET /api/voice/state`, `POST /api/voice/hear`, `POST /api/voice/say`. |
| `runner.py` | `Run(..., voice=False)`. In voice runs: every answer is recorded with its `apply` (how to refill it); `step()` starts a section list; `next_part()` first calls `Run.review(part)` (read back -> "change X" re-asks that field and refills it -> continue). `confirm_submit` prompts carry all sections as `items`. Helpers (`ask_fill/select/upload`) pass their locator action as `apply`. Typing runs: no recording and no review prompt, so no behaviour change. |
| `voice.py` (new) | Phrases (en/hi/te), `route()`, `interpret()` (select via difflib/word match, digits, dates, e-mail, month-year, review commands), `say()` (what to speak per prompt), `stt_mode()`, `keyterms()`. |
| `sarvam.py` | `.env` loader, `translate()`, explicit TTS speaker, `MIMES`, languages en/hi/te. |
| `templates/voice.html` (new) | Left: orb (idle / listening with level-driven pulse / understanding / speaking / working), caption, "You said", Replay, Type instead, cards (select chips, captcha/OTP box, file picker, section review with Change, final summary + Submit, result). Right: copy of the workspace live feed code (workspace.html itself is untouched). |
| `test_voice.py` (new) | 12 offline tests (interpretation, review/edit loop with a fake browser, routes with Sarvam stubbed). |
| `requirements.txt`, `.example.env`, `README.md` | `requests` was missing; HOST typo `127.0.0.0` -> `127.0.0.1`; Sarvam vars; docs. |

## How voice hooks into the runner (no flow edits)
The flows are unchanged. The voice page polls `/api/voice/state` (= `Run.view()` + `say`, `listen`, `manual`, `turn`) and answers through the same `Run.submit` as typing. `/api/voice/hear`: audio -> Sarvam STT -> (no run: `route()` -> `launch(key, spoken=True)`) or (`interpret()` for the open prompt -> `Run.submit`). Hindi/Telugu: STT mode `translate` (to English) or `translit` (names/addresses), prompts are translated with Sarvam `translate` and cached; field values reach the portal in English.
Turn-taking is in the page's JS: speak -> auto-listen (silence ends the turn) -> send; tap the orb to interrupt speech or end recording; Mute, Replay, Stop; 3 retries then "tap the mic".

## Verified here
- `python -m unittest test_voice` passes (12 tests).
- End to end in real Chromium with a fake microphone, stubbed Sarvam and a fake flow: route -> spoken text answer -> spoken select -> section read-back -> "change name" -> refill -> continue -> captcha box -> summary -> Submit -> result. No JS errors.
## NOT verified (no key, no portal access from the build sandbox)
- Real Sarvam calls (parameters were checked against docs.sarvam.ai: `/speech-to-text` saaras:v4 with `mode`/`keyterms`, `/text-to-speech` bulbul:v3, `/translate` sarvam-translate:v1). Run `python sarvam.py` with your key first.
- Hindi/Telugu quality (STT translate/translit, translated prompts, TTS).
- Any run against the real voters.eci.gov.in portal.

## Known limits
- Only answers given through `ask_fill/select/upload/auto` can be changed at the read-back; direct `ask_user` choices that branch the flow (constituency type, Aadhaar yes/no, relative type...) are shown but "cannot be changed here".
- Form 8 "Elector details" / "Application type" and the sign-in steps have no `next_part`, so no read-back there. The login ID is never read back or listed.
- No spoken barge-in (talking over Saarthi): tap the orb. This avoids Saarthi hearing itself.
- Aadhaar is masked on screen and only the last 4 digits are read aloud. Voice answers (including Aadhaar/EPIC) are sent to Sarvam as audio.
- Names/addresses: say just the value ("Sharma"); English lead-ins like "my surname is" are stripped, Hindi/Telugu ones are not.
- Left-panel UI text is English; only what is spoken is localised.
- `/workspace` (typing) still sends Home/Stop to `/`, which is now the voice page; change the two `"/"` in workspace.html to `"/typing"` if you want typing users to return to the typing home.
