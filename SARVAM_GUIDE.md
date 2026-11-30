# Connecting Sarvam AI (your side)

The code is already integrated (`src/form_helper/sarvam.py`). You supply a key, test it, and restart.
It has been tested only against a local stand-in, not the real service.

## 1. Get a key

Sign up on the Sarvam dashboard (linked from https://docs.sarvam.ai), create an API subscription key and copy it.
Treat it like a password: never put it in code, HTML, git or screenshots.

## 2. Give it to the server

```bash
export SARVAM_API_KEY='your_key'                 # macOS / Linux
$env:SARVAM_API_KEY='your_key'                   # Windows PowerShell
docker run -e SARVAM_API_KEY="$SARVAM_API_KEY" ...   # Docker (other settings in README)
```

The key stays on the server. The browser never receives it.

## 3. Check the key before opening the app

```bash
pip install -r requirements.txt
python sarvam.py
```

It speaks a sentence in English, Hindi, Telugu and Tamil, transcribes it back, then makes one chat call.
Expect four `ok` lines and `chat ok: ...`. This uses a little credit.

## 4. Start and talk

```bash
PORTAL_MODE=mock DEMO_AUTH_BYPASS=1 python app.py
```

Open http://localhost:8000, choose Demo, tap the microphone and accept the voice notice.
On a phone you need an HTTPS tunnel (see README).

The conversation: Saarthi asks, listens, stops when you pause, reads the answer back, and waits for
"yes" or a correction. Other words: back, skip, repeat, help, stop. It stops listening after two silent turns.
It never listens for Aadhaar, PAN, EPIC, bank details, OTP, CAPTCHA, consent or upload, and never submits by voice.

## How it is wired

| Step | Browser | Server | Sarvam endpoint |
|---|---|---|---|
| Hear | records audio, detects silence | `POST /api/stt` | `/speech-to-text` (`saaras:v4`) |
| Understand | | rules first; model only if unclear | `/v1/chat/completions` |
| Speak | plays audio | `GET /api/say/<n>` | `/text-to-speech` (`bulbul:v3`) |

To change provider, replace `transcribe`, `speak` and `extract` in `src/form_helper/sarvam.py`.

## Settings

| Variable | Default | Use |
|---|---|---|
| `SARVAM_API_KEY` | none | Turns Sarvam on |
| `SARVAM_SPEAK_PERSONAL` | 1 | `0`: answers are read back by the device, not sent to Sarvam text-to-speech |
| `SARVAM_LLM` | 1 | `0`: no chat model; rules only |
| `SARVAM_TTS_SPEAKER` | model default | A voice name from Sarvam's list |
| `SARVAM_STT_MODEL`, `SARVAM_TTS_MODEL`, `SARVAM_CHAT_MODEL` | `saaras:v4`, `bulbul:v3`, `sarvam-105b-conversations` | If model names change |
| `SARVAM_BASE_URL` | `https://api.sarvam.ai` | For testing or a proxy |

For a more private demo: `SARVAM_SPEAK_PERSONAL=0 SARVAM_LLM=0`. Your voice is still sent for transcription,
including spoken names, dates, addresses and the phone number.

## Cost (listed prices when checked, 28 November 2026)

- Speech-to-text: ₹0.49 per minute
- Text-to-speech (`bulbul:v3`): ₹3.00 per 1,000 characters
- `sarvam-105b`: ₹10 per million input tokens, ₹25 per million output (introductory)
- Free starting credit: ₹100

Check the current figures at https://www.sarvam.ai/api-pricing. The app caches fixed prompts and limits
each session to 120 transcriptions and 200 spoken items per 10 minutes.

## Privacy: read before using real data

Sarvam's policy (https://www.sarvam.ai/privacy-policy) describes 30-day retention by default, possible
use of inputs for training, and possible processing outside India. Its wording on opting in versus out of
training is inconsistent, so ask Sarvam in writing, and opt out in your account if offered.
Use made-up data until then.

## If something goes wrong

| What you see | Check |
|---|---|
| Browser voice is used instead of Sarvam | Key not set in the same terminal; restart the app |
| `401` or `403` in `python sarvam.py` | Wrong or inactive key |
| `429` | Rate limit or no credit |
| `400` / `422` mentioning a model or speaker | Update the matching `SARVAM_*` variable |
| Microphone does nothing on a phone | Use HTTPS; allow the microphone in browser settings |
| Names heard wrongly | Use "Spell letter by letter" or type. Sarvam returns no confidence score, so the app always reads back |
| Recording cuts long answers | One turn is limited to 30 seconds |

Server logs show only the error type (for example `sarvam stt failed: HTTPError`), never what was said.
`python sarvam.py` prints the full error.

## Sources

- https://docs.sarvam.ai/api-reference-docs/api-guides-tutorials/speech-to-text/rest-api
- https://docs.sarvam.ai/api-reference-docs/text-to-speech/api/rest-api
- https://docs.sarvam.ai/api-reference/chat/chat-completions
- https://www.sarvam.ai/api-pricing
- https://www.sarvam.ai/privacy-policy
