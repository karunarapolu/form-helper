# Saarthi: voter co-pilot on Deck

**Not a government website.** Supports Form 6, Form 8 and Track Application Status on https://voters.eci.gov.in/.

## Structure
- `app.py`: Flask routes, security headers, input checks, and the Deck calls (run, poll, interaction, cancel,
  live view token, screenshot, delete uploaded files). It has no form-specific logic.
- `deck_forms.py`: the registry. Fields, task prompts, input/output schemas, step lists and task ids.
- `templates/index.html`: builds every screen from the registry.
- `legacy/`: the old Playwright/voice app, unchanged and unused.

## Run
```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .example.env .env      # or keep your current .env; set DECK_API_KEY
python app.py             # http://localhost:8080
```
No Playwright, Sarvam, Google or LLM keys are needed. Docker: `docker compose up --build`.

**Port:** set `PORT` (default 8080) and `HOST` (default 127.0.0.1) in `.env` or the shell. Use `HOST=0.0.0.0`
to reach it from a phone on your network. That is plain HTTP, so use an HTTPS tunnel for real data.

## Submitting
`DECK_ALLOW_SUBMIT=0` (default): Form 6/8 stop at the portal preview.
`DECK_ALLOW_SUBMIT=1`: the agent pauses at the preview and submits only if you type `SUBMIT`.
The pause and the "do not submit" rule are instructions to Deck's agent, not a hard technical lock.
Watch the live view, and check the first runs closely.

## Add a form
1. Add an entry to `FORMS` in `deck_forms.py`: `title`, `task_env`, `task_id: ""`, `task_name`, `goal`,
   `submits`, `steps`, `fields` as `(id, label, kind, required)`, and `output`.
2. Run `python deck_forms.py`. It creates the missing Deck task and prints `DECK_TASK_...=task_...`.
3. Put that line in `.env` (or into `task_id`) and restart.

The new form appears as a button. The typing shortcut on the home screen only knows the first three.
Changing fields later also needs the Deck task updated to match.

## Tasks used
| Form | Task |
|---|---|
| Form 6 | `task_0vmko4qSnddnaLcy` (new) |
| Form 8 | `task_QpRNOQt1Fi784TON` (new) |
| Status | `task_NkhRDtdlBzYjq6V5` (your existing one, unchanged) |

Your older Form 6 tasks (`task_YYdy2tbC8cVha4At`, `task_qI0NP8z2Qme53j17`) are unused; delete them if you like.

## What is stored
- This app: nothing on disk, no inputs in logs. Only a session id, CSRF token and run id in memory.
- Deck: Form 6/8 text inputs are tokenized (vaulted, not readable back). Screenshots and reasoning are kept
  15 days, and can show personal data. Run outputs stay with the run. The status task is not tokenized.
- Uploaded files: the app asks Deck to delete them when it sees a run end. If the tab is closed before that,
  delete them in the Deck Console.
- The live view gives the browser a short-lived Deck session token (never the API key).
  Do not expose this app to the public without adding user sign-in.

## Not verified
No real Deck run was made through this app; it was tested against a stand-in server.
Your earlier Form 6 runs failed with `blocked` (the portal refused automation), while a status run succeeded.
Interactions must be answered within 5 minutes. Deck has no sandbox: every run reaches the real portal.
