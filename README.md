# Saarthi: voice-first co-pilot for Indian citizen forms (hackathon prototype)

**Not a government website.** Rules change; confirm on the official portal.
Rules data: `form_rules.json`, version 1.1.0, last verified 2026-11-28.

Related: [SARVAM_GUIDE.md](SARVAM_GUIDE.md) (voice setup), [debug.md](debug.md) (known failure and fix).

## Read this before demoing

- **Only the practice portal (`/mock-portal`) has been tested.** No official portal was reached.
- **Sarvam has not been called for real.** Tests use a local stand-in. Run `python sarvam.py` with your key first.
- **Demo cannot log in to an official portal.** It blocks every non-GET request that is not allowlisted
  (`demo_post_allow` is empty), so the official OTP request is blocked and the practice portal is offered.
  "Never submit" wins over "fill the live portal".
- **Official-portal selectors are guesses.** Expect the "needs help" drawer.
- For a reliable demo set `PORTAL_MODE=mock`.

## Run

Python 3.10+ (tested on 3.13, Linux).

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
playwright install --with-deps chromium
export SARVAM_API_KEY=your_key        # optional; without it the browser's speech features are used
PORTAL_MODE=mock DEMO_AUTH_BYPASS=1 python app.py      # http://localhost:8000
```

Windows PowerShell: set variables first (`$env:PORTAL_MODE="mock"`), then `python app.py`.
Gunicorn does not run on Windows.

Production style: `gunicorn --workers 1 --threads 16 --timeout 180 --no-control-socket --bind 127.0.0.1:8000 app:app`.
Always **one worker** (sessions are in memory) and **several threads** (the server's browser calls back into the app).

Practice OTP: `123456`. Type the CAPTCHA you see. With `MOCK_CHAOS=1` the portal wipes the address once
and expires the session at preview, so you can watch recovery.

### Docker

Build and run with Docker Compose:

```bash
docker compose build
docker compose up
```

Or combine both steps with `docker compose up --build`.

Open http://localhost:8000. Compose starts in practice-portal mode by default. Set optional
credentials and settings in a `.env` file before starting; for example, `SARVAM_API_KEY`,
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `DATA_KEY`. Keep the same `DATA_KEY` across
restarts or saved profiles cannot be read. The named `formdata` volume persists profile data;
`docker compose down` leaves it in place.

Use `docker compose up -d` to run in the background, `docker compose logs -f` to view logs, and
`docker compose down` to stop the service.

To select another host port, set `PORT` (for example, `PORT=8080 docker compose up --build`).

Alternatively, run the container directly:

```bash
docker build -t saarthi .
docker run --rm -p 8000:8000 --shm-size=1g \
  -e PUBLIC_URL=http://localhost:8000 \
  -e SARVAM_API_KEY="$SARVAM_API_KEY" \
  -e DATA_KEY="$(python3 -c 'import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')" \
  -e GOOGLE_CLIENT_ID=... -e GOOGLE_CLIENT_SECRET=... \
  -v formdata:/data saarthi
```

Keep the same `DATA_KEY` across restarts or saved profiles cannot be read.
`DEMO_AUTH_BYPASS` only accepts loopback requests, so it does not work through Docker port mapping.

### Phone testing over HTTPS (needed for the microphone)

```bash
cloudflared tunnel --url http://localhost:8000      # or: ngrok http 8000
PUBLIC_URL=https://<tunnel-host> TRUST_PROXY=1 python app.py
```

Add `https://<tunnel-host>/auth/callback` to the Google OAuth client. Never combine a tunnel with
`DEMO_AUTH_BYPASS`. The tunnel provider can see the traffic, so use made-up data.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `PORT`, `HOST` | 8000, 127.0.0.1 | Listen address for `python app.py` |
| `PUBLIC_URL` | `http://localhost:8000` | OAuth redirect and origin check |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | none | Google sign-in (Web application client, redirect `<PUBLIC_URL>/auth/callback`) |
| `DATA_KEY` | none | 32 random bytes, base64url. Without it saving is off (the bypass uses a temporary key) |
| `DATA_DIR` | `./data` | Encrypted profiles |
| `PORTAL_MODE` | `auto` | `auto`: official site, Demo falls back to practice if unreachable. `mock`: always practice |
| `BROWSER_MODE` | `headless` | `headed` for a visible server browser |
| `MOCK_CHAOS` | 1 | Hostile practice portal |
| `DEMO_AUTH_BYPASS` | off | Offline dev sign-in, localhost only |
| `TRUST_PROXY` | off | `1` behind one reverse proxy or tunnel |
| `MAX_SESSIONS`, `MAX_BROWSERS`, `OTP_IP_LIMIT` | 100, 8, 10 | Capacity and OTP rate limit |
| `SARVAM_*` | see the guide | Voice and language model |

An abandoned session holds one of the `MAX_BROWSERS` slots for up to 15 minutes. Raise it for a busy demo.

## What happens, end to end

1. **Start.** The person picks a language (English, Hindi, Telugu, Tamil) and Demo or Live.
   Live verifies a Google ID token on the server, then asks permission to save details.
2. **Voice permission.** Before the microphone is used, a dialog says where audio goes. Typing always works.
3. **Choose a form** by speaking, typing or tapping a chip. It is read back for confirmation.
4. **Phone, then CAPTCHA, then OTP**, one at a time. The server's browser enters them on the portal.
   The person solves the CAPTCHA. The OTP is typed and discarded after use.
5. **One question at a time.** Each answer is validated and read back. Say yes, no, back, skip, repeat,
   help or stop. "No, it is ..." corrects in one go. IDs and bank details are typed only.
6. **Proof upload** (camera or file), compressed in the browser and stripped of metadata on the server.
7. **Fill.** All confirmed answers are entered, silent resets are repaired, and the preview is opened.
   If the portal session expires, only CAPTCHA and OTP are asked again and answers are replayed.
8. **Review.** Masked summary, tap to reveal, edit any item, plus a picture of the filled portal.
9. **Finish.** Demo shows "DEMO PREVIEW ONLY" and erases. Live submits only after "Yes, submit"
   is pressed. Voice can never submit.

If anything cannot be done safely, a "needs help" screen shows a picture, the official link and the practice option.

### Voter ID

New registration uses Form 6 and corrections use Form 8. The app also shows the roll revision (SIR) note.

## The portal pane

| Option | What you get |
|---|---|
| **Live view (built)** | Watch-only pictures of the server's browser, refreshed about every 1.5 s. Sensitive values are masked |
| iframe of the official site (not used) | Would be a separate session that cannot show the filling, and sites may refuse framing (`X-Frame-Options`, CSP `frame-ancestors`) |
| "Open official website" link | Your own browser tab. Nothing is filled there |
| `BROWSER_MODE=headed` | A real window, visible only on the server machine (Linux without a screen: `xvfb-run -a python app.py`) |

Government sites may use firewalls or bot checks. The app does not try to get around them.
Login, CAPTCHA and OTP are always done by the person.

**Layouts:** laptop shows co-pilot and portal side by side. Phone has two tabs, "Co-Pilot" and "Portal".
Automated checks cover widths 320, 390 and 1366 with no sideways scrolling.

## Supported websites

"Auto" means the app may try to fill it (selectors unverified). "Link" means it is only linked.

| Website | URL | Level |
|---|---|---|
| Voter Services Login | https://voters.eci.gov.in/login | Auto |
| Voter Services Home | https://voters.eci.gov.in/ | Link |
| Service Voter Registration | https://svp.eci.gov.in/ | Link |
| myAadhaar | https://myaadhaar.uidai.gov.in/ | Link |
| Protean PAN | https://onlineservices.proteantech.in/paam/endUserRegisterContact.html | Auto |
| UTIITSL PAN (alternative) | https://www.pan.utiitsl.com/ | Auto |
| Passport Seva | https://www.passportindia.gov.in/ | Auto |
| Sarathi (Driving Licence) | https://sarathi.parivahan.gov.in/sarathiservice/stateSelection.do | Auto |
| NFSA (Ration Card) | https://nfsa.gov.in/ | Auto |
| NSAP (Pension) | https://nsap.nic.in/ | Auto |

## Privacy and security (oriented to the DPDP Act 2023, not a compliance certificate)

- Answers, phone and uploads stay in server memory: 15-minute idle limit, wiped on logout, submit or demo finish.
- Live mode saves name, relative's name, date of birth, address and phone, only after consent, AES-GCM encrypted.
  Phone is shown masked. One tap deletes everything. To save another detail, add `"profile": true` to a
  non-sensitive field in `form_rules.json`; people are then asked for consent again.
- Aadhaar, EPIC, PAN, bank details and OTPs are masked and never saved to the profile.
- Cookie holds only an opaque ID (`HttpOnly; Secure; SameSite=Lax`). CSRF token, CSP, upload limits,
  log redaction, no debug mode.
- The server browser can reach only `allow_hosts` and the practice portal.
- **Voice leaves your server.** With a Sarvam key, audio, read-backs of answers and unclear spoken requests
  go to Sarvam. This changes the original rule that personal data never goes to server text-to-speech.
  See the guide to turn parts off. Without a key, the browser's speech service is used (Chrome sends audio to Google).
- CAPTCHAs are never solved automatically.

## Assumptions made in the first build

- Demo blocks all unlisted POSTs, even though that stops official-site login.
- Official-site field selectors were written without access to the sites.
- "Voter ID" means Form 6 (new) and Form 8 (correction).
- Reusable profile means non-sensitive identity and address fields only.
- Upload size limits are placeholders.
- District and assembly lists are small samples for a few states.
- An unreachable official site falls back to the practice portal in Demo only.
- Encryption uses `cryptography`, installed as a dependency of `google-auth`.

## Choices that differ from the mockup

- The "Disability" form in the mockup was an example of layout; only existing forms are offered.
- "MCP Live" is labelled "Live view" (Playwright library is used, not MCP).
- "AI filling" is labelled "Filling…".
- "Nothing is sent" is worded "Nothing is submitted until you approve", because voice services do receive data.

## Changes in this version

- `gTTS` removed. Sarvam does speech-to-text, text-to-speech and unclear-sentence understanding.
- Dependencies: `flask`, `google-auth[requests]`, `gunicorn`, `playwright`.
- New files: `sarvam.py`, `ui.css`.

`ui.css` is the Tailwind source. The compiled CSS is already inlined in `templates/index.html`; to change it,
recompile with Tailwind 3.4.17 and replace the text between `/*TW*/` and `/*/TW*/`.

## Not tested

- Any official government portal, and real Google sign-in (offline bypass only).
- The real Sarvam API: accuracy, latency, voices, Indian-language recognition.
- `docker build` / `docker run`, including whether the base image tag `v1.63.0-noble` pulls.
- Real phones and microphones, iOS/Safari, camera capture, screen readers, background noise.
- Headed mode, an HTTPS tunnel, load or concurrency.
- Hindi, Telugu and Tamil wording by native speakers.

Also: rate limits and phone binding reset on restart; Python cannot guarantee that a discarded OTP is
zeroed in memory; in Live mode the app cannot stop a portal that submits by itself at an earlier step.
Roll revision dates change quickly: several states have final rolls due 30 November 2026 and a Delhi SIR
hearing was reported for 2 December 2026. Re-check, then bump `version` and `last_verified`.

## Acceptance tests

Automated (practice portal, stand-in Sarvam server, fake microphone, no real data):

```bash
python test_acceptance.py          # SHOTS=./shots saves screenshots (create the folder first)
```

Manual, on a real phone before a demo:

| # | Step | Expected |
|---|---|---|
| 1 | Say "मुझे वोटर कार्ड बनवाना है" | Voter Form 6 is read back |
| 2 | Speak a date of birth in each language | Correct date; nothing saved until "yes" |
| 3 | Stay silent twice | Listening stops; typing available |
| 4 | Say "no" then the right name | Name is corrected |
| 5 | Reach the Aadhaar question | No microphone; typed value shown as `XXXX XXXX 1234` |
| 6 | Upload a large camera photo | Accepted under the limit |
| 7 | Reach preview with chaos on | Only CAPTCHA and OTP asked again, then refilled |
| 8 | Say "submit" at review | Not submitted; asked to tap |
| 9 | Live: save profile, start another form, delete | Values offered, then gone |
| 10 | Switch Co-Pilot and Portal tabs | Portal picture updates, no sideways scroll |
