# Form Helper: voice-first co-pilot for Indian citizen forms (hackathon prototype)

**Not a government website.** Rules change; confirm on the official portal.
Rules data: `form_rules.json`, version 1.0.0, last verified 2026-11-27.

## Read this before demoing

- **The tested path is the practice portal** (`/mock-portal`). No official portal was reached or tested.
- **Demo cannot log in to an official portal.** Demo blocks every non-GET request that is not allowlisted (`demo_post_allow` is empty), so an official site's OTP request is blocked and you are offered the practice portal. This puts "never submit" ahead of "fill the live portal". Add an endpoint to `demo_post_allow` only after confirming it cannot submit anything.
- **Official-portal selectors are guesses.** Expect the "needs help" drawer (screenshot, link, practice option).
- For a reliable demo, set `PORTAL_MODE=mock`.

## Run locally

Python 3.10+ (tested on 3.13, Linux).

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
playwright install --with-deps chromium
PORTAL_MODE=mock DEMO_AUTH_BYPASS=1 python app.py     # http://localhost:8000
```

Windows PowerShell: set each variable first (`$env:PORTAL_MODE="mock"`), then `python app.py`. Gunicorn does not run on Windows.

Production-style: `gunicorn --workers 1 --threads 16 --timeout 180 --no-control-socket --bind 127.0.0.1:8000 app:app`
Always **one worker** (sessions are in memory) and **several threads** (the server's browser calls back into `/mock-portal`).

Visible browser on Linux: `BROWSER_MODE=headed xvfb-run -a python app.py` (needs the `xvfb` package).

Practice OTP: `123456`. Type the CAPTCHA you see. With `MOCK_CHAOS=1` (default) the portal wipes the address once and expires the session at preview, so you can watch recovery and replay.

## Docker

```bash
docker build -t form-helper .
docker run --rm -p 8000:8000 --shm-size=1g \
  -e PUBLIC_URL=http://localhost:8000 \
  -e DATA_KEY="$(python3 -c 'import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')" \
  -e GOOGLE_CLIENT_ID=... -e GOOGLE_CLIENT_SECRET=... \
  -v formdata:/data form-helper
```

Keep the same `DATA_KEY` across restarts, or saved profiles cannot be decrypted. `DEMO_AUTH_BYPASS` does not work through Docker port mapping (it only accepts loopback requests).

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | 8000 | Listen port |
| `PUBLIC_URL` | `http://localhost:8000` | Used for the OAuth redirect and origin check |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | none | Google sign-in |
| `DATA_KEY` | none | 32 random bytes, base64url. Without it, saving is off (with the bypass, a temporary key is used) |
| `DATA_DIR` | `./data` | Encrypted profiles |
| `BROWSER_MODE` | `headless` | `headed` for Xvfb |
| `PORTAL_MODE` | `auto` | `auto`: official site; Demo falls back to practice if unreachable. `mock`: always practice |
| `MOCK_CHAOS` | 1 | Hostile practice-portal behaviour |
| `DEMO_AUTH_BYPASS` | off | Offline dev sign-in, localhost only. **Never set it on a tunnelled or public server** |
| `TRUST_PROXY` | off | Set `1` behind one reverse proxy or tunnel so rate limits see the client IP |
| `MAX_SESSIONS`, `MAX_BROWSERS`, `OTP_IP_LIMIT` | 100, 8, 10 | Capacity and rate limits (10-minute window) |

**Google sign-in:** in Google Cloud Console create an OAuth client of type *Web application* with redirect URI `<PUBLIC_URL>/auth/callback`. The server runs the code flow with PKCE and verifies the ID token's signature, audience, issuer, expiry and nonce.

## HTTPS tunnel for a phone microphone

Browsers allow the microphone only on HTTPS (or localhost).

```bash
cloudflared tunnel --url http://localhost:8000      # or: ngrok http 8000
# restart the app with:
PUBLIC_URL=https://<tunnel-host> TRUST_PROXY=1 python app.py
```

Add `https://<tunnel-host>/auth/callback` to the OAuth client. The tunnel provider terminates TLS and can see traffic, so use fake data.

## Privacy and security (DPDP Act 2023 orientation, not a compliance certificate)

- Answers, phone and uploads live in server memory: 15-minute idle TTL, wiped on logout, submit or demo finish. Uploads are re-encoded in the browser and metadata is stripped again on the server.
- Live mode saves only name, relative's name, date of birth and address fields marked `profile` in the rules, after consent, AES-GCM encrypted. "Delete my data" removes the file.
- The cookie is an opaque ID (`HttpOnly; Secure; SameSite=Lax`). CSRF token, CSP with nonces, upload limits, log redaction, no debug mode.
- The server browser can resolve only the hosts in `allow_hosts` and itself.
- **Voice:** Chrome speech recognition sends audio to Google. gTTS receives only fixed prompts from `form_rules.json`. Your answers are read with the browser's `speechSynthesis`; if the device has no on-device voice for the language, the browser may use a network voice. Sensitive fields have no microphone.
- CAPTCHAs are never auto-solved.

**Dependency note:** only your five packages are listed. `app.py` also imports `cryptography` (a dependency of `google-auth`) for encryption, and `requests` (a dependency of `gTTS`) to fetch Google's keys.

## Known limits and untested items

Not tested:
- Any official government portal.
- Real Google sign-in (only the offline bypass was exercised).
- `docker build` / `docker run`, including whether the base image tag `v1.63.0-noble` pulls.
- gTTS audio (no network to Google here; the endpoint returned 503 and the UI falls back to the browser voice).
- Real microphones, speech recognition accuracy, real phones, camera capture, iOS/Safari, screen readers.
- Headed mode under Xvfb, an HTTPS tunnel, load or concurrency.
- Hindi, Telugu and Tamil wording by native speakers.

Limits:
- Upload size limits per form are placeholders, not verified official figures.
- District and assembly lists are small practice samples for a few states.
- Phone-to-user binding and rate limits are in memory and reset on restart.
- Python cannot guarantee memory is zeroed after an OTP is discarded.
- In Live mode on an official site, the app clicks submit only after "Yes, submit", but it cannot stop a portal that submits by itself at an earlier step.
- Voter roll revision (SIR) dates and court status change quickly. Several states have final rolls due 30 November 2026, and a Delhi SIR hearing was reported for 2 December 2026. Re-check and bump `version` / `last_verified`.

## Acceptance tests

Automated (practice portal, no real data, no external network):

```bash
python test_acceptance.py          # SHOTS=./shots to save screenshots (create the folder first)
```

It covers spoken date, phone, name and intent parsing; masking and log redaction; cookie, CSP and CSRF; low-confidence re-prompt; demo submit blocking; session-expiry replay; encrypted profile and deletion; every fillable form to review; offline fallback.

Manual, on a real phone before a demo:

| # | Step | Expected |
|---|---|---|
| 1 | Say "मुझे वोटर कार्ड बनवाना है" | Voter Form 6 is read back for confirmation |
| 2 | Speak a date of birth in each of the 4 languages | Correct date shown; nothing saved until "Yes" |
| 3 | Mumble or stay silent | Calm re-prompt, no advance, typing available |
| 4 | Spell a name letter by letter | Name assembled correctly |
| 5 | Enter Aadhaar | Typed only, shown as `XXXX XXXX 1234` |
| 6 | Upload a large camera photo | Compressed under the limit |
| 7 | Reach preview with chaos on | Asks only for CAPTCHA and OTP, then refills everything |
| 8 | Finish a Demo | "DEMO PREVIEW ONLY", no submit button |
| 9 | Live: save profile, start another form, then delete | Saved values offered, then gone |
