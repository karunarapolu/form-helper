"""Voice-first, privacy-first form co-pilot (hackathon prototype). Run with ONE worker process."""
import asyncio
import base64
import difflib
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import date

from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # installed by google-auth
from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request
from google.auth.transport import requests as google_transport  # `requests` is installed by gTTS
from google.oauth2 import id_token
from gtts import gTTS
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, "form_rules.json"), encoding="utf-8") as fh:
    RULES = json.load(fh)

PORT = int(os.environ.get("PORT", "8000"))
SELF = f"http://127.0.0.1:{PORT}"
PUBLIC_URL = os.environ.get("PUBLIC_URL", f"http://localhost:{PORT}").rstrip("/")
BROWSER_MODE = os.environ.get("BROWSER_MODE", "headless")
PORTAL_MODE = os.environ.get("PORTAL_MODE", "auto")  # auto: official portal, mock if unreachable | mock
MOCK_CHAOS = os.environ.get("MOCK_CHAOS", "1") == "1"
BYPASS = os.environ.get("DEMO_AUTH_BYPASS") == "1"
CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE, "data"))
TTL = 15 * 60
MAX_SESSIONS = int(os.environ.get("MAX_SESSIONS", "100"))
MAX_BROWSERS = int(os.environ.get("MAX_BROWSERS", "8"))


def _load_key():
    raw = os.environ.get("DATA_KEY", "")
    if raw:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        if len(key) != 32:
            raise RuntimeError("DATA_KEY must be 32 random bytes, base64url encoded")
        return key
    return secrets.token_bytes(32) if BYPASS else None  # None: profile saving is disabled


DATA_KEY = _load_key()
HASH_KEY = hashlib.sha256(b"copilot-hash" + (DATA_KEY or secrets.token_bytes(32))).digest()


def keyed_hash(value):
    return hmac.new(HASH_KEY, value.encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- logging with ID redaction
class Redact(logging.Filter):
    PATTERNS = re.compile(r"[A-Z]{5}\d{4}[A-Z]|[A-Z]{3}\d{7}|[A-Z]{4}0[A-Z0-9]{6}|\d(?:[\s-]?\d){3,}")

    def filter(self, record):
        record.msg, record.args = self.PATTERNS.sub("[redacted]", record.getMessage()), ()
        record.exc_info = record.exc_text = None  # tracebacks can carry filled values
        return True


log = logging.getLogger("copilot")
_handler = logging.StreamHandler()
_handler.addFilter(Redact())
log.addHandler(_handler)
log.setLevel(logging.INFO)
logging.getLogger("werkzeug").setLevel(logging.ERROR)


def text(key, lang):
    entry = RULES["strings"][key]
    return entry.get(lang, entry["en"])


def tr(entry, lang):
    return entry.get(lang, entry["en"])


# ---------------------------------------------------------------- spoken input parsing (en/hi/te/ta)
NUM = {}


def _words(start, items):
    for offset, group in enumerate(items):
        for word in group.split("/"):
            NUM[word] = start + offset


_words(0, "zero/oh one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())
for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split()):
    NUM[w] = (i + 2) * 10
_words(1, "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split())
NUM.update({"thirtieth": 30})
_words(0, ("शून्य/जीरो एक/पहली दो/दूसरी तीन/तीसरी चार/चौथी पांच/पाँच छह/छः/छे सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह/पन्द्रह सोलह सत्रह अठारह उन्नीस "
           "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस "
           "चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ "
           "साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी "
           "अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे").split())
_words(0, "సున్నా/జీరో ఒకటి రెండు మూడు నాలుగు ఐదు/అయిదు ఆరు ఏడు ఎనిమిది తొమ్మిది పది పదకొండు పన్నెండు పదమూడు పద్నాలుగు/పధ్నాలుగు పదిహేను పదహారు పదిహేడు పద్దెనిమిది పంతొమ్మిది".split())
for i, w in enumerate("ఇరవై ముప్పై/ముప్ఫై నలభై యాభై/ఏభై అరవై డెబ్బై/డెబ్భై ఎనభై తొంభై".split()):
    for form in w.split("/"):
        NUM[form] = (i + 2) * 10
_words(0, "பூஜ்யம்/சைபர்/ஜீரோ ஒன்று/ஒண்ணு இரண்டு/ரெண்டு மூன்று/மூணு நான்கு/நாலு ஐந்து/அஞ்சு ஆறு ஏழு எட்டு ஒன்பது பத்து பதினொன்று பன்னிரண்டு பதிமூன்று பதினான்கு பதினைந்து பதினாறு பதினேழு பதினெட்டு பத்தொன்பது".split())
_TA_UNITS = ["ஒன்று", "இரண்டு", "மூன்று", "நான்கு", "ஐந்து", "ஆறு", "ஏழு", "எட்டு", "ஒன்பது"]
_TA_SIGNS = ["ொன்று", "ிரண்டு", "ூன்று", "ான்கு", "ைந்து", "ாறு", "ேழு", "ெட்டு", "ொன்பது"]
for tens, (plain, stem) in enumerate([("இருபது", "இருபத்த"), ("முப்பது", "முப்பத்த"), ("நாற்பது", "நாற்பத்த"), ("ஐம்பது", "ஐம்பத்த"),
                                      ("அறுபது", "அறுபத்த"), ("எழுபது", "எழுபத்த"), ("எண்பது", "எண்பத்த"), ("தொண்ணூறு", "தொண்ணூற்ற")], start=2):
    NUM[plain] = tens * 10
    NUM[stem + "ி"] = tens * 10  # spaced form, e.g. "இருபத்தி ஐந்து"
    for unit in range(9):
        NUM[stem + (_TA_SIGNS[unit] if unit not in (1, 2, 3) else ("ி" + _TA_UNITS[unit]))] = tens * 10 + unit + 1
NUM.update({"hundred": 100, "सौ": 100, "వందల": 100, "వంద": 100, "நூறு": 100, "thousand": 1000, "हजार": 1000, "వేల": 1000, "వెయ్యి": 1000,
            "ஆயிரத்து": 1000, "ஆயிரம்": 1000, "தொள்ளாயிரத்து": 900, "தொள்ளாயிரத்தி": 900, "இரண்டாயிரத்து": 2000, "இரண்டாயிரத்தி": 2000, "இரண்டாயிரம்": 2000})
MONTHS = {}
for names in ("january february march april may june july august september october november december",
              "jan feb mar apr may jun jul aug sep oct nov dec",
              "जनवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर",
              "జనవరి ఫిబ్రవరి మార్చి ఏప్రిల్ మే జూన్ జూలై ఆగస్టు సెప్టెంబర్ అక్టోబర్ నవంబర్ డిసెంబర్",
              "ஜனவரி பிப்ரவரி மார்ச் ஏப்ரல் மே ஜூன் ஜூலை ஆகஸ்ட் செப்டம்பர் அக்டோபர் நவம்பர் டிசம்பர்"):
    for index, name in enumerate(names.split(), 1):
        MONTHS[name] = index
REPEAT = {"double": 2, "triple": 3, "डबल": 2, "ट्रिपल": 3, "డబుల్": 2, "ట్రిపుల్": 3, "டபுள்": 2, "ட்ரிபிள்": 3}
SPACE_WORDS = {"space", "स्पेस", "స్పేస్", "ஸ்பேஸ்"}


def norm(value):
    return unicodedata.normalize("NFC", str(value)).replace("़", "").replace("‌", "").strip()


NUM = {norm(k): v for k, v in NUM.items()}
MONTHS = {norm(k): v for k, v in MONTHS.items()}


def tokens(value):
    out = []
    for tok in re.split(r"[\s,./|।\-]+", norm(value).lower()):
        tok = re.sub(r"^(\d+)(st|nd|rd|th)$", r"\1", tok)
        if tok and tok not in ("and", "of", "the"):
            out.append(tok)
    return out


def numbers(toks):
    """Combine number words into integers; adjacent unrelated numbers stay separate."""
    out, total, cur, seen = [], 0, 0, False

    def flush():
        nonlocal total, cur, seen
        if seen:
            out.append(total + cur)
        total, cur, seen = 0, 0, False

    for tok in toks:
        if tok.isdigit():
            flush()
            out.append(int(tok))
            continue
        value = NUM.get(tok)
        if value is None:
            flush()
            continue
        if value == 1000:
            total, cur = total + (cur or 1) * 1000, 0
        elif value == 100:
            cur = (cur or 1) * 100
        elif value >= 1000:
            flush()
            total = value
        elif value >= 100 and cur == 0:
            cur = value
        elif cur == 0:
            cur = value
        elif (cur % 100 == 0 and value < 100) or (cur % 10 == 0 and cur % 100 >= 20 and value < 10):
            cur += value
        else:
            flush()
            cur = value
        seen = True
    flush()
    return out


def _year(parts):
    if len(parts) == 2 and parts[0] in (19, 20) and parts[1] < 100:
        return parts[0] * 100 + parts[1]
    return parts[0] if len(parts) == 1 else None


def parse_date(value):
    toks = tokens(value)
    if len(toks) == 1 and re.fullmatch(r"\d{8}", toks[0]):
        toks = [toks[0][:2], toks[0][2:4], toks[0][4:]]
    month_at = next((i for i, t in enumerate(toks) if t in MONTHS), None)
    if month_at is not None:
        month = MONTHS[toks[month_at]]
        before, after = numbers(toks[:month_at]), numbers(toks[month_at + 1:])
        if before:
            day, year = before[-1], _year(after)
        else:
            day, year = (after[0], _year(after[1:])) if after else (None, None)
    else:
        parts = numbers(toks)
        day, month, year = (parts[0], parts[1], _year(parts[2:])) if len(parts) >= 3 else (None, None, None)
        if year is not None and len(toks) == 3 and len(toks[0]) == 4:  # ISO from a date picker
            day, year = year, day
    try:
        result = date(year, month, day)
    except (TypeError, ValueError):
        return None
    return result.isoformat() if date(1900, 1, 1) <= result <= date.today() else None


def parse_digits(value):
    toks, out, repeat, i = tokens(value), "", 1, 0
    while i < len(toks):
        tok = toks[i]
        if tok in REPEAT:
            repeat, i = REPEAT[tok], i + 1
            continue
        if tok.lstrip("+").isdigit():
            piece = "".join(str(int(c)) for c in tok.lstrip("+"))  # also maps native-script digits
        elif tok in NUM and NUM[tok] < 100:
            number = NUM[tok]
            following = NUM.get(toks[i + 1]) if i + 1 < len(toks) else None
            if number >= 20 and number % 10 == 0 and following is not None and 0 < following < 10:
                number, i = number + following, i + 1
            piece = str(number)
        else:
            return None
        out += piece[0] * repeat + piece[1:]
        repeat, i = 1, i + 1
    return out


def parse_name(value, spell=False):
    value = norm(value)
    if spell:
        out, repeat = "", 1
        for tok in re.split(r"[\s,.\-]+", value):
            low = tok.lower()
            if not tok:
                continue
            if low in SPACE_WORDS:
                out += " "
            elif low in REPEAT:
                repeat = REPEAT[low]
            elif len([c for c in tok if unicodedata.category(c)[0] != "M"]) <= (1 if tok.isascii() else 2):
                out, repeat = out + tok * repeat, 1
            else:
                return None
        value = out.strip()
        value = value.title() if value.isascii() else value
    value = re.sub(r"\s+", " ", value).strip(" .")
    ok = 2 <= len(value) <= 60 and all(unicodedata.category(c)[0] in "LM" or c in " .'" for c in value)
    return (value.title() if value.isascii() and value.islower() else value) if ok else None


def match_option(value, options):
    said = norm(value).lower().strip(" .")
    table = {}
    for option in options:
        for alias in [option["value"], *option["aliases"]]:
            table[norm(alias).lower()] = option["value"]
    if said in table:
        return table[said]
    hits = {v for k, v in table.items() if re.search(rf"(?<!\S){re.escape(k)}(?!\S)", said)}
    if len(hits) == 1:
        return hits.pop()
    close = difflib.get_close_matches(said, table, n=1, cutoff=0.85)
    return table[close[0]] if close else None


def options_for(kind, answers):
    if kind in ("states", "genders"):
        return RULES["options"][kind]
    geography = RULES["practice_geography"].get(answers.get("state"), {})
    names = list(geography) if kind == "districts" else geography.get(answers.get("district"), [])
    return [{"value": n, "aliases": []} for n in names]


def parse_value(fid, raw, spell, answers):
    field, raw = RULES["fields"][fid], norm(raw)[:300]
    kind = field["type"]
    if not raw:
        return None
    if kind == "select":
        options = options_for(field["options"], answers)
        if not options:  # no practice data for this state: free text, matched on the portal
            return raw if re.fullmatch(r"[^<>{}]{2,60}", raw) else None
        return match_option(raw, options)
    if kind == "name":
        return parse_name(raw, spell)
    if kind == "date":
        return parse_date(raw)
    if kind == "text":
        return raw if len(raw) >= 3 and not re.search(r"[<>]", raw) else None
    compact = re.sub(r"[\s\-]", "", raw).upper()
    pattern = {"aadhaar": r"[2-9]\d{11}", "epic": r"[A-Z]{3}\d{7}", "pan": r"[A-Z]{5}\d{4}[A-Z]",
               "bank": r"\d{9,18}", "ifsc": r"[A-Z]{4}0[A-Z0-9]{6}"}[kind]
    return compact if re.fullmatch(pattern, compact) else None


def parse_phone(value):
    digits = parse_digits(value) or ""
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if re.fullmatch(r"[6-9]\d{9}", digits) else None


def match_intent(value):
    said, scores = norm(value).lower(), {}
    for form, by_lang in RULES["intents"].items():
        for words in by_lang.values():
            for word in words:
                word = norm(word).lower()
                found = re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", said) if word.isascii() else word in said
                if found:
                    scores[form] = scores.get(form, 0) + len(word)
    if not scores:
        return None
    best = max(scores, key=scores.get)
    if not best.startswith("voter"):
        return best
    if "voter_info" in scores:  # specific beats generic "voter"
        return "voter_info"
    changing = any(norm(word) in said for word in RULES["voter_change_words"])
    return "voter8" if "voter8" in scores or changing else best


def mask(fid, value):
    if not value:
        return "—"
    if fid == "dob":
        return "/".join(reversed(value.split("-")))
    if fid == "aadhaar":
        return "XXXX XXXX " + value[-4:]
    if fid == "phone" or RULES["fields"].get(fid, {}).get("sensitive"):
        return "X" * max(len(value) - 4, 0) + value[-4:]
    return value


def sir_status(state, today=None):
    entry = RULES["sir"]["states"].get(state)
    if not entry:
        return "unknown"
    return "ongoing" if (today or date.today()) <= date.fromisoformat(entry["final_roll"]) else "completed"


# ---------------------------------------------------------------- encrypted profile store (live mode)
def _profile_path(user_hash):
    return os.path.join(DATA_DIR, user_hash + ".bin")


def load_profile(user_hash):
    if not DATA_KEY or not os.path.exists(_profile_path(user_hash)):
        return None
    with open(_profile_path(user_hash), "rb") as fh:
        blob = fh.read()
    try:
        return json.loads(AESGCM(DATA_KEY).decrypt(blob[:12], blob[12:], user_hash.encode()))
    except Exception:  # wrong key or tampered file
        log.warning("profile could not be decrypted")
        return None


def save_profile(user_hash, profile):
    if not DATA_KEY:
        return
    os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
    nonce = os.urandom(12)
    blob = nonce + AESGCM(DATA_KEY).encrypt(nonce, json.dumps(profile).encode(), user_hash.encode())
    tmp = _profile_path(user_hash) + ".tmp"  # ciphertext only
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:
        fh.write(blob)
    os.replace(tmp, _profile_path(user_hash))


def delete_profile(user_hash):
    try:
        os.remove(_profile_path(user_hash))
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- rate limits
_rate, _rate_lock = {}, threading.Lock()


def allow_rate(key, limit, window=600):
    now = time.time()
    with _rate_lock:
        hits = [t for t in _rate.get(key, []) if now - t < window]
        ok = len(hits) < limit
        if ok:
            hits.append(now)
        _rate[key] = hits
        return ok


# ---------------------------------------------------------------- browser automation
class Expired(Exception):
    pass


class Stuck(Exception):
    pass


_loop, _loop_lock, _browser, _browser_lock = None, threading.Lock(), None, None


def run(coro, timeout=100):
    """Run a coroutine on the single Playwright event-loop thread."""
    global _loop
    with _loop_lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True).start()
    future = asyncio.run_coroutine_threadsafe(coro, _loop)
    try:
        return future.result(timeout)
    except TimeoutError:
        future.cancel()
        raise Stuck("timeout")


async def get_browser():
    global _browser, _browser_lock
    _browser_lock = _browser_lock or asyncio.Lock()
    async with _browser_lock:
        if _browser is None or not _browser.is_connected():
            playwright = await async_playwright().start()
            # DNS-level allowlist: also covers redirects, which request routing does not see.
            resolver = "MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, " + ", ".join(f"EXCLUDE {h}" for h in RULES["allow_hosts"])
            _browser = await playwright.chromium.launch(headless=BROWSER_MODE != "headed",
                                                        args=[f"--host-resolver-rules={resolver}"])
    return _browser


# Demo only: submit controls are disabled and native form submission is neutralised in every frame.
NO_SUBMIT_JS = """(() => {
  const kill = () => document.querySelectorAll('button[type=submit],form button:not([type]),input[type=submit],input[type=image],[data-final-submit]')
    .forEach(b => { if (!b.disabled) { b.disabled = true; b.setAttribute('data-copilot-blocked', '1'); } });
  addEventListener('submit', e => { e.preventDefault(); e.stopImmediatePropagation(); }, true);
  HTMLFormElement.prototype.submit = function () {};
  HTMLFormElement.prototype.requestSubmit = function () {};
  new MutationObserver(kill).observe(document, {subtree: true, childList: true, attributes: true, attributeFilter: ['disabled', 'type']});
  addEventListener('DOMContentLoaded', kill);
})();"""


class Portal:
    """One isolated browser context for one co-pilot session."""

    def __init__(self, form_id, demo, mock):
        self.form_id, self.demo, self.mock = form_id, demo, mock
        self.armed = False  # live final submit is only possible while armed
        self.blocked = 0
        self.context = self.page = None

    def url(self, chaos):
        if self.mock:
            return f"{SELF}/mock-portal?form={self.form_id}" + ("&chaos=1" if chaos else "")
        return RULES["forms"][self.form_id]["live_url"]

    def permitted(self, url):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme in ("data", "blob", "about"):
            return True
        if f"{parts.scheme}://{parts.netloc}" == SELF:
            return parts.path.startswith("/mock-portal")  # never the co-pilot's own API
        return parts.scheme == "https" and parts.hostname in RULES["allow_hosts"] and parts.port in (None, 443)

    async def guard(self, route):
        req = route.request
        if not self.permitted(req.url):
            return await route.abort()
        parts = urllib.parse.urlsplit(req.url)
        is_self = f"{parts.scheme}://{parts.netloc}" == SELF
        if req.method not in ("GET", "HEAD", "OPTIONS"):
            if self.demo:  # default deny: only listed non-submitting endpoints
                safe = (is_self and parts.path in RULES["mock_safe_posts"]) or (
                    not is_self and req.url.split("?")[0] in RULES["forms"][self.form_id]["demo_post_allow"])
            else:
                safe = not (is_self and parts.path == "/mock-portal/api/submit" and not self.armed)
            if not safe:
                self.blocked += 1
                return await route.abort()
        await route.continue_()

    async def open(self, chaos=False):
        await self.close()
        browser = await get_browser()
        self.context = await browser.new_context(accept_downloads=False, service_workers="block",
                                                 viewport={"width": 420, "height": 900})
        await self.context.route("**/*", self.guard)
        if self.demo:
            await self.context.add_init_script(NO_SUBMIT_JS)
            await self.context.route_web_socket("**/*", lambda ws: ws.close())
        self.page = await self.context.new_page()
        self.page.set_default_timeout(8000)
        self.page.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
        await self.page.goto(self.url(chaos), wait_until="domcontentloaded", timeout=15000)
        if not self.permitted(self.page.url):
            raise Stuck("left allowlist")

    async def close(self):
        if self.context:
            context, self.context, self.page = self.context, None, None
            try:
                await context.close()
            except PlaywrightError:
                pass

    async def probe(self, spec):
        """Ordered fallback selectors (label, placeholder, name, id, css) across all frames."""
        for strategy in ("label", "placeholder", "name", "id", "css"):
            for value in spec.get(strategy, []):
                for frame in self.page.frames:
                    if strategy == "label":
                        locator = frame.get_by_label(value, exact=True)
                    elif strategy == "placeholder":
                        locator = frame.get_by_placeholder(value, exact=True)
                    elif strategy == "name":
                        locator = frame.locator(f'[name="{value}"]')
                    elif strategy == "id":
                        locator = frame.locator(f'[id="{value}"]')
                    else:
                        locator = frame.locator(value)
                    try:
                        if await locator.count() and await locator.first.is_visible():
                            return locator.first
                    except PlaywrightError:
                        continue  # frame navigated or detached
        return None

    async def dismiss_popups(self):
        button = await self.probe(RULES["portal"]["popup_close"])
        if button:
            try:
                await button.click(timeout=2000)
            except PlaywrightError:
                pass

    async def wait(self, spec, seconds=8, enabled=True, check_expiry=True):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check_expiry and await self.probe(RULES["portal"]["expired"]):
                raise Expired()
            await self.dismiss_popups()
            locator = await self.probe(spec)
            if locator:
                try:
                    if not enabled or await locator.is_enabled(timeout=500):
                        return locator
                except PlaywrightError:
                    pass
            await asyncio.sleep(0.2)
        return None

    async def need(self, key, **kw):
        locator = await self.wait(RULES["portal"][key], **kw)
        if not locator:
            raise Stuck(key)
        return locator

    async def put(self, locator, value):
        await locator.click()
        await locator.fill(value)
        for event in ("input", "change", "blur"):
            await locator.dispatch_event(event)

    # ----- login
    async def start_login(self, phone):
        """Fill phone; return a CAPTCHA picture if the portal shows one (never solved by us)."""
        await self.put(await self.need("phone"), phone)
        return await self.captcha_picture()

    async def captcha_picture(self):
        if not await self.probe(RULES["portal"]["captcha_input"]):
            return None
        image = await self.wait(RULES["portal"]["captcha_image"], 4, enabled=False)
        if not image:
            raise Stuck("captcha image")
        await image.evaluate("el => el.decode ? el.decode().catch(() => {}) : null")
        return "data:image/png;base64," + base64.b64encode(await image.screenshot()).decode()

    async def send_otp(self, captcha=None):
        before = self.blocked
        if captcha is not None:
            await self.put(await self.need("captcha_input"), captcha)
        await (await self.need("send_otp")).click()
        end = time.monotonic() + 8
        while time.monotonic() < end:
            if self.blocked > before:
                raise Stuck("demo blocked a request")
            if await self.probe(RULES["portal"]["otp"]):
                return True
            if await self.probe(RULES["portal"]["error"]):
                return False
            await asyncio.sleep(0.2)
        raise Stuck("otp field")

    async def verify_otp(self, otp):
        await self.put(await self.need("otp"), otp)
        await (await self.need("verify_otp")).click()
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if await self.probe(RULES["portal"]["logged_in"]):
                return True
            if await self.probe(RULES["portal"]["error"]):
                return False
            await asyncio.sleep(0.2)
        raise Stuck("after otp")

    # ----- form filling
    def formatted(self, fid, value, input_type):
        if fid == "dob" and input_type != "date":
            return "/".join(reversed(value.split("-")))
        return value

    async def set_field(self, fid, value):
        spec = RULES["fields"][fid]["selectors"]
        locator = await self.wait(spec)
        if not locator:
            raise Stuck(fid)
        if await locator.evaluate("el => el.tagName") == "SELECT":
            end, wanted = time.monotonic() + 8, norm(value).lower()
            while True:  # cascading AJAX options arrive late
                labels = await locator.evaluate("el => [...el.options].filter(o => o.value).map(o => o.label)")
                table = {norm(label).lower(): label for label in labels}
                hit = table.get(wanted) or next((table[k] for k in difflib.get_close_matches(wanted, table, 1, 0.9)), None)
                if hit:
                    break
                if time.monotonic() > end:
                    raise Stuck(fid)
                await asyncio.sleep(0.2)
            await locator.click()
            await locator.select_option(label=hit)
            for event in ("input", "change", "blur"):
                await locator.dispatch_event(event)
        else:
            await self.put(locator, self.formatted(fid, value, await locator.get_attribute("type")))

    async def holds(self, fid, value):
        locator = await self.wait(RULES["fields"][fid]["selectors"], 4, enabled=False)
        if not locator:
            return False
        if await locator.evaluate("el => el.tagName") == "SELECT":
            current = await locator.evaluate("el => el.selectedOptions[0] ? el.selectedOptions[0].label : ''")
            return difflib.SequenceMatcher(None, norm(current).lower(), norm(value).lower()).ratio() >= 0.9
        current = await locator.input_value()
        return norm(current) == norm(self.formatted(fid, value, await locator.get_attribute("type")))

    async def fill(self, order, answers, upload):
        """Replay every confirmed answer, repair silent resets, upload proof, open preview."""
        todo = [f for f in order if answers.get(f)]
        for fid in todo:
            await self.set_field(fid, answers[fid])
        for fid in order:
            if answers.get(fid) == "":
                locator = await self.probe(RULES["fields"][fid]["selectors"])
                if locator and await locator.is_enabled() and await locator.input_value():
                    await self.put(locator, "")
        await asyncio.sleep(1)  # let the portal's late scripts run before verifying
        for _ in range(3):
            wrong = [f for f in todo if not await self.holds(f, answers[f])]
            if not wrong:
                break
            for fid in wrong:
                await self.set_field(fid, answers[fid])
            await asyncio.sleep(1)
        else:
            raise Stuck("values keep resetting")
        if upload:
            chooser = await self.wait(RULES["portal"]["file"], 4)
            if not chooser:
                raise Stuck("file")
            await chooser.set_input_files({"name": "proof.jpg", "mimeType": "image/jpeg", "buffer": upload})
        gate = await self.probe(RULES["portal"]["gate"])
        if gate:
            await gate.click()
        await (await self.need("preview")).click()
        end = time.monotonic() + 8
        while time.monotonic() < end:
            if await self.probe(RULES["portal"]["expired"]):
                raise Expired()
            if await self.probe(RULES["portal"]["preview_ready"]):
                return
            if await self.probe(RULES["portal"]["error"]):
                raise Stuck("portal error")
            await asyncio.sleep(0.2)
        raise Stuck("preview")

    async def screenshot(self, mask_all=False):
        if not self.page:
            return None
        hidden = []
        try:
            for frame in self.page.frames:
                if mask_all:
                    hidden.append(frame.locator("input, textarea, select"))
                else:
                    for fid, field in RULES["fields"].items():
                        if field.get("sensitive"):
                            locator = await self.probe(field["selectors"])
                            if locator:
                                hidden.append(locator)
                    hidden.append(frame.locator("input[type=password]"))
                    break
            # grow the viewport so a form inside an iframe is fully visible
            await self.page.set_viewport_size({"width": 420, "height": 1500})
            image = await self.page.screenshot(type="jpeg", quality=60, full_page=True, mask=hidden, mask_color="#222222")
            return "data:image/jpeg;base64," + base64.b64encode(image).decode()
        except PlaywrightError:
            return None

    async def submit(self):
        if self.demo:
            raise Stuck("demo never submits")
        self.armed = True
        try:
            await (await self.need("submit")).click()
            ack = await self.wait(RULES["portal"]["ack"], 10, enabled=False, check_expiry=False)
            return (await ack.inner_text()).strip()[:80] if ack else None
        finally:
            self.armed = False


# ---------------------------------------------------------------- sessions
SESSIONS, SESSIONS_LOCK = {}, threading.Lock()


def new_flow(lang="en"):
    return {"mode": None, "stage": "landing", "lang": lang, "answers": {}, "idx": 0, "notice": None}


def new_session(flow=None):
    sid = secrets.token_urlsafe(32)
    session = {"sid": sid, "csrf": secrets.token_urlsafe(32), "flow": flow or new_flow(), "user": None,
               "portal": None, "touched": time.time(), "lock": threading.Lock()}
    with SESSIONS_LOCK:
        if len(SESSIONS) >= MAX_SESSIONS:
            idle = [s for s in SESSIONS.values() if not s["portal"] and not s["flow"]["mode"]]
            if not idle:
                abort(503)
            SESSIONS.pop(min(idle, key=lambda s: s["touched"])["sid"], None)
        SESSIONS[sid] = session
    g.new_sid = sid
    return session


def current_session():
    sid = request.cookies.get("sid", "")
    with SESSIONS_LOCK:
        session = SESSIONS.get(sid)
    if session and time.time() - session["touched"] > TTL:
        destroy(session)
        session = None
    if session:
        session["touched"] = time.time()
    return session


def close_portal(session):
    portal, session["portal"] = session["portal"], None
    if portal:
        try:
            run(portal.close(), 20)
        except Exception as exc:
            log.warning("close failed: %s", type(exc).__name__)


def destroy(session):
    with SESSIONS_LOCK:
        SESSIONS.pop(session["sid"], None)
    close_portal(session)
    session["flow"].clear()
    session["flow"].update(new_flow())


def reap():
    while True:
        time.sleep(30)
        with SESSIONS_LOCK:
            stale = [s for s in SESSIONS.values() if time.time() - s["touched"] > TTL]
        for session in stale:
            if session["lock"].acquire(blocking=False):
                try:
                    destroy(session)
                finally:
                    session["lock"].release()


threading.Thread(target=reap, daemon=True).start()
PHONE_OWNERS = {}  # keyed hash of phone -> keyed hash of Google user (memory only)


# ---------------------------------------------------------------- flow
def form_of(flow):
    return RULES["forms"][flow["form"]]


def ask(flow, idx, session):
    """Move to field idx (prefilled from the saved profile when consented), or on to upload."""
    fields = form_of(flow)["fields"]
    flow["idx"] = idx
    flow.pop("pending", None)
    if idx >= len(fields):
        flow["stage"] = "upload" if "upload" not in flow else "ready"
        return
    fid = fields[idx]
    saved = (session["user"] or {}).get("profile", {}).get(fid) if flow["mode"] == "live" else None
    if saved and not flow["answers"].get(fid):
        flow.update(stage="field_confirm", pending=saved, from_profile=True)
    else:
        flow.update(stage="ask", from_profile=False)


def advance(flow, session):
    """After a confirmed or skipped field, continue; during a fix, return to the final step."""
    if flow.pop("fixing", False):
        fid = form_of(flow)["fields"][flow["idx"]]
        if fid in ("state", "district"):  # dependent choices must be asked again
            for dependent in ["district", "assembly"][0 if fid == "state" else 1:]:
                flow["answers"].pop(dependent, None)
        missing = [i for i, f in enumerate(form_of(flow)["fields"]) if f not in flow["answers"]]
        if missing:
            flow["fixing"] = len(missing) > 1
            return ask(flow, missing[0], session)
        flow["stage"] = "ready"
        return
    ask(flow, flow["idx"] + 1, session)


def pick_target(flow):
    return PORTAL_MODE == "mock" or flow.get("force_mock", False)


def stuck(session, reason):
    flow, portal = session["flow"], session["portal"]
    log.info("portal intervention: %s", reason)
    shot = None
    if portal:
        try:
            shot = run(portal.screenshot(mask_all=True), 30)
        except Exception:
            pass
    flow.update(stage="intervention", shot=shot)


def guarded(session, operation):
    """Run a portal operation; turn expiry into recovery and other trouble into a handoff."""
    try:
        operation()
    except Expired:
        session["flow"].update(recovering=True)
        guarded(session, lambda: login(session, chaos=False))
    except (Stuck, PlaywrightError) as exc:
        stuck(session, str(exc) if isinstance(exc, Stuck) else type(exc).__name__)


def login(session, chaos):
    """Open the portal, type the phone, show CAPTCHA if any, otherwise request the OTP."""
    flow = session["flow"]
    close_portal(session)
    with SESSIONS_LOCK:
        if sum(1 for s in SESSIONS.values() if s["portal"]) >= MAX_BROWSERS:
            raise Stuck("server busy")
    mock = pick_target(flow)
    portal = Portal(flow["form"], flow["mode"] == "demo", mock)
    session["portal"] = portal
    try:
        run(portal.open(chaos=chaos and MOCK_CHAOS))
    except PlaywrightError:
        if mock or flow["mode"] != "demo":  # live users must choose the practice portal themselves
            raise
        portal.mock = True  # official site unreachable: fall back to the practice portal
        flow.update(force_mock=True, notice="offline")
        run(portal.open(chaos=chaos and MOCK_CHAOS))
    picture = run(portal.start_login(flow["phone"]))
    if picture:
        flow.update(stage="captcha", captcha=picture)
    else:
        request_otp(session, None)


def request_otp(session, captcha):
    flow = session["flow"]
    ip = request.remote_addr or "?"
    if not (allow_rate(("otp-s", session["sid"]), 4) and allow_rate(("otp-ip", ip), int(os.environ.get("OTP_IP_LIMIT", "10")))):
        flow.update(stage="phone", notice="rate")
        close_portal(session)
        return
    if run(session["portal"].send_otp(captcha)):
        flow.update(stage="otp")
        flow.pop("captcha", None)
    else:
        flow.update(stage="captcha", captcha=run(session["portal"].captcha_picture()), notice="portal_rejected")
        if not flow["captcha"]:
            raise Stuck("send otp rejected")


def do_fill(session):
    flow = session["flow"]
    run(session["portal"].fill(form_of(flow)["fields"], flow["answers"], flow.get("upload") or None))
    flow.update(stage="review", shot=run(session["portal"].screenshot(), 30), recovering=False)


def act(session, action, data):
    flow = session["flow"]
    stage = flow["stage"]
    value = str(data.get("value", ""))[:300]
    try:
        confidence = float(data.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    low = 0 < confidence < 0.55  # 0 means typed, or the browser gave no score

    if action == "demo" and stage == "landing":
        flow.update(mode="demo", stage="intent")
    elif action == "agree" and stage == "consent" and DATA_KEY:
        user = session["user"]
        user["consent"] = True
        user["profile"] = user.get("profile", {})
        save_profile(user["id"], {"consent_at": int(time.time()), "profile": user["profile"]})
        flow["stage"] = "intent"
    elif action == "no_save" and stage == "consent":
        delete_profile(session["user"]["id"])
        session["user"].update(consent=False, profile={})
        flow["stage"] = "intent"
    elif action == "intent" and stage == "intent":
        form_id = None if low else match_intent(value)
        if form_id:
            flow.update(stage="confirm_form", form=form_id)
        else:
            flow["notice"] = "retry"
    elif action == "yes" and stage == "confirm_form":
        if "info" in form_of(flow):
            flow["stage"] = "info"
        else:
            flow.update(stage="phone", answers={}, force_mock=False)
            flow.pop("upload", None)
    elif action in ("fix", "other_form") and stage in ("confirm_form", "info"):
        flow["stage"] = "intent"
    elif action == "answer" and stage == "phone":
        phone = None if low else parse_phone(value)
        if phone:
            flow.update(stage="phone_confirm", phone=phone)
        else:
            flow["notice"] = "retry"
    elif action == "fix" and stage == "phone_confirm":
        flow["stage"] = "phone"
    elif action == "yes" and stage == "phone_confirm":
        user = session["user"]
        if user and PHONE_OWNERS.get(keyed_hash(flow["phone"]), user["id"]) != user["id"]:
            flow.update(stage="phone", notice="phone_bound")
        else:
            guarded(session, lambda: login(session, chaos=True))
    elif action == "captcha" and stage == "captcha":
        answer = value.strip()[:12]
        if answer:
            guarded(session, lambda: request_otp(session, answer))
    elif action == "otp" and stage == "otp":
        otp = re.sub(r"\D", "", value)
        data.clear()  # the OTP is never stored, logged or echoed
        if not 4 <= len(otp) <= 8 or not allow_rate(("verify", session["sid"]), 8):
            flow["notice"] = "portal_rejected"
            return

        def verify():
            if not run(session["portal"].verify_otp(otp)):
                flow["notice"] = "portal_rejected"
                return
            if session["user"]:
                PHONE_OWNERS[keyed_hash(flow["phone"])] = session["user"]["id"]
            if flow.get("recovering"):
                do_fill(session)  # auto-replay every saved field
            else:
                ask(flow, 0, session)

        guarded(session, verify)
        otp = None
    elif action == "answer" and stage == "ask":
        fid = form_of(flow)["fields"][flow["idx"]]
        parsed = None if low else parse_value(fid, value, bool(data.get("spell")), flow["answers"])
        if parsed:
            flow.update(stage="field_confirm", pending=parsed)
        else:
            flow["notice"] = "retry"  # prior answers stay, no advance
    elif action == "skip" and stage == "ask":
        fid = form_of(flow)["fields"][flow["idx"]]
        if fid in form_of(flow)["voluntary"]:
            flow["answers"][fid] = ""
            advance(flow, session)
    elif action == "fix" and stage == "field_confirm":
        flow.update(stage="ask", from_profile=False)
        flow.pop("pending", None)
    elif action == "yes" and stage == "field_confirm":
        fid = form_of(flow)["fields"][flow["idx"]]
        flow["answers"][fid] = flow.pop("pending")
        user = session["user"]
        if flow["mode"] == "live" and user.get("consent") and RULES["fields"][fid].get("profile"):
            user["profile"][fid] = flow["answers"][fid]
            save_profile(user["id"], {"consent_at": int(time.time()), "profile": user["profile"]})
        advance(flow, session)
    elif action == "skip_upload" and stage == "upload":
        flow.update(upload=b"", stage="ready")
    elif action == "fill" and stage == "ready":
        def fill():
            if not session["portal"]:
                flow["recovering"] = True  # log in again, then replay instead of re-asking
                return login(session, chaos=False)
            do_fill(session)
        guarded(session, fill)
    elif action == "edit" and stage in ("review", "ready"):
        fields = form_of(flow)["fields"]
        if value in fields:
            flow["answers"].pop(value, None)
            flow.update(fixing=True, stage="ask", idx=fields.index(value), from_profile=False)
    elif action == "try_again" and stage == "intervention":
        flow["recovering"] = len(flow["answers"]) == len(form_of(flow)["fields"])
        guarded(session, lambda: login(session, chaos=False))
    elif action == "practice" and stage == "intervention":
        flow.update(force_mock=True, recovering=len(flow["answers"]) == len(form_of(flow)["fields"]))
        guarded(session, lambda: login(session, chaos=False))
    elif action == "finish" and stage == "review" and flow["mode"] == "demo":
        close_portal(session)
        lang = flow["lang"]
        flow.clear()
        flow.update(new_flow(lang), stage="done", mode="demo", message="done_demo")
    elif action == "submit" and stage == "review" and flow["mode"] == "live" and data.get("confirm") == "Yes, submit":
        flow["stage"] = "submitting"  # a second click cannot submit twice
        try:
            reference = run(session["portal"].submit())
        except Exception as exc:
            log.warning("submit unconfirmed: %s", type(exc).__name__)
            reference = None
        message = "unconfirmed" if not reference else "practice_submitted" if session["portal"].mock else "submitted"
        close_portal(session)
        lang = flow["lang"]
        flow.clear()
        flow.update(new_flow(lang), stage="done", mode="live", message=message, reference=reference)
    elif action == "home" and stage in ("done", "intervention", "info"):
        close_portal(session)
        mode, lang = flow["mode"], flow["lang"]
        flow.clear()
        flow.update(new_flow(lang))
        if mode == "live" and session["user"]:
            flow.update(mode="live", stage="intent")


# ---------------------------------------------------------------- screen description sent to the UI
def static_prompt(key, lang):
    """The only strings gTTS may speak: fixed prompts from form_rules.json, never user data."""
    if key in RULES["strings"]:
        return text(key, lang)
    if key.startswith("field.") and key[6:] in RULES["fields"]:
        return tr(RULES["fields"][key[6:]]["label"], lang)
    return None


def screen(session):
    flow = session["flow"]
    lang, stage, mode = flow["lang"], flow["stage"], flow["mode"]
    t = lambda key: text(key, lang)
    portal = session["portal"]
    out = {"screen": stage, "mode": mode, "lang": lang, "title": "", "body": [], "say": [], "secondary": [],
           "ui": {k: t(k) for k in ("app_title", "trust", "speak", "hear", "spell", "type_here", "delete", "logout", "wait")},
           "practice": bool(portal and portal.mock), "disclaimer": f'{RULES["disclaimer"]} · rules v{RULES["version"]}, checked {RULES["last_verified"]}',
           "can_delete": bool(session["user"])}

    def button(action, key=None, label=None):
        return {"action": action, "label": label or t(key or action)}

    def say(key=None, value=None):
        if key:
            out["say"].append({"key": key, "text": static_prompt(key, lang)})
        if value:
            out["say"].append({"text": value})  # spoken by the browser, never sent to gTTS

    notice = flow.pop("notice", None)
    if notice:
        out["notice"] = t(notice)
        say(notice)
    if stage == "landing":
        out.update(title=t("landing"), primary={"action": "signin", "label": t("signin"), "href": "/auth/google"})
        out["secondary"] = [button("demo")]
    elif stage == "consent":
        out.update(title=t("consent_title"), body=[t("consent")], primary=button("agree"))
        out["secondary"] = [button("no_save")]
        if not DATA_KEY:
            out["primary"] = button("no_save")
            out["secondary"] = []
            out["body"] = ["Saving is off on this server (no DATA_KEY set)."]
        say("consent")
    elif stage == "intent":
        out.update(title=t("intent"), input={"type": "text", "mic": True}, primary=button("intent", "find"))
        say("intent")
    elif stage in ("confirm_form", "info"):
        form = form_of(flow)
        out["title"] = tr(form["title"], lang)
        if stage == "confirm_form":
            out.update(body=[t("is_this")] + ([form["note"]] if form.get("note") else []), primary=button("yes"))
            out["secondary"] = [button("fix")]
            say("is_this", out["title"])
        else:
            out.update(body=[tr(form["info"], lang)], primary=button("other_form"))
            say(value=out["body"][0])
    elif stage == "phone":
        out.update(title=t("phone"), input={"type": "tel", "mic": True}, primary=button("answer", "use"))
        say("phone")
    elif stage == "phone_confirm":
        spaced = " ".join(flow["phone"])
        out.update(title=t("readback"), value=flow["phone"], primary=button("yes", "send_otp"))
        out["secondary"] = [button("fix")]
        say("readback", spaced)
    elif stage == "captcha":
        out["title"] = t("expired" if flow.get("recovering") else "captcha")
        out["drawer"] = {"kind": "captcha", "title": t("captcha"), "image": flow["captcha"],
                         "input": {"type": "text", "mic": False}, "primary": button("captcha", "continue")}
        say("expired" if flow.get("recovering") else "captcha")
    elif stage == "otp":
        box = {"type": "otp", "mic": False}
        if flow.get("recovering"):
            out["title"] = t("expired")
            out["drawer"] = {"kind": "alert", "title": t("otp"), "input": box, "primary": button("otp", "verify")}
        else:
            out.update(title=t("otp"), input=box, primary=button("otp", "verify"))
        if portal and portal.mock:
            out["hint"] = "Practice portal code: 123456"
        say("otp")
    elif stage in ("ask", "field_confirm"):
        form = form_of(flow)
        fid = form["fields"][flow["idx"]]
        field = RULES["fields"][fid]
        out["progress"] = f'{flow["idx"] + 1} / {len(form["fields"])}'
        out["title"] = tr(field["label"], lang)
        if field.get("sensitive"):
            out["tag"] = t("voluntary" if fid in form["voluntary"] else "mandatory")
        if stage == "ask":
            box = {"type": "secret" if field.get("sensitive") else "text", "mic": not field.get("sensitive"),
                   "spell": field["type"] == "name"}
            if field["type"] == "date":
                box["placeholder"] = "DD/MM/YYYY"
            if field["type"] == "select":
                box["options"] = [o["value"] for o in options_for(field["options"], flow["answers"])]
            out.update(input=box, primary=button("answer", "use"))
            if fid in form["voluntary"]:
                out["secondary"] = [button("skip")]
            if field.get("sensitive"):
                out["body"] = [t("type_only")]
            say("field." + fid)
        else:
            shown = mask(fid, flow["pending"])
            out.update(value=shown, primary=button("yes"), secondary=[button("fix")])
            if flow.get("from_profile"):
                out["body"] = [t("saved_value")]
            say("readback", " ".join(shown) if field.get("sensitive") else shown)
        if fid == "state" and form.get("sir") and stage == "field_confirm":
            out["body"].append(tr(RULES["sir"]["status_text"][sir_status(flow["pending"])], lang))
    elif stage == "upload":
        out["title"] = t("upload")
        out["drawer"] = {"kind": "upload", "title": t("upload"), "limits": form_of(flow)["upload"],
                         "primary": button("upload", "upload_btn"), "secondary": [button("skip_upload", "skip")]}
        say("upload")
    elif stage in ("ready", "review"):
        form = form_of(flow)
        out["summary"] = [{"id": f, "label": tr(RULES["fields"][f]["label"], lang), "value": mask(f, flow["answers"].get(f))}
                          for f in form["fields"]]
        out["summary"].append({"id": "", "label": t("phone"), "value": mask("phone", flow["phone"])})
        out["fix_label"] = t("fix")
        if form.get("sir"):
            out["body"] = [tr(RULES["sir"]["status_text"][sir_status(flow["answers"].get("state"))], lang)]
            if sir_status(flow["answers"].get("state")) != "unknown":
                out["details"] = RULES["sir"]["litigation_notes"]
        if stage == "ready":
            out.update(title=t("ready"), primary=button("fill"))
            say("ready")
        else:
            out.update(title=t("review"), screenshot=flow.get("shot"))
            say("review", ". ".join(f'{r["label"]}: {r["value"]}' for r in out["summary"]))
            if mode == "demo":
                out.update(banner=t("demo_only"), primary=button("finish", "finish_demo"))
            else:
                if out["practice"]:
                    out["banner"] = t("practice_only")
                out["primary"] = {"action": "submit", "label": t("submit"), "confirm": "Yes, submit"}
    elif stage == "intervention":
        out["title"] = t("stuck")
        practice = not (portal and portal.mock)
        out["drawer"] = {"kind": "alert", "title": t("stuck"), "image": flow.get("shot"),
                         "primary": button("practice") if practice else button("try_again"),
                         "secondary": ([button("try_again")] if practice else []) + [button("home")],
                         "link": form_of(flow)["live_url"]}
        say("stuck")
    elif stage == "done":
        out.update(title=t(flow["message"]), primary=button("home"), value=flow.get("reference"))
        say(flow["message"])
    return out


# ---------------------------------------------------------------- web app
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024 + 1024
if os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)


@app.before_request
def before():
    g.nonce = secrets.token_urlsafe(16)
    g.new_sid = None


@app.after_request
def headers(response):
    mock = request.path.startswith("/mock-portal")
    ancestors = "'self'" if mock else "'none'"
    response.headers["Content-Security-Policy"] = (
        f"default-src 'none'; script-src 'nonce-{g.nonce}'; style-src 'nonce-{g.nonce}'; img-src 'self' data: blob:; "
        f"media-src 'self'; connect-src 'self'; frame-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors {ancestors}")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if mock else "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=(self), geolocation=()"
    response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if not request.path.startswith("/tts/"):
        response.headers["Cache-Control"] = "no-store"
    if g.new_sid:
        response.set_cookie("sid", g.new_sid, httponly=True, secure=True, samesite="Lax", path="/")
    return response


@app.errorhandler(Exception)
def errors(exc):
    if isinstance(exc, HTTPException):
        return jsonify(error=exc.name), exc.code
    log.error("unhandled %s", type(exc).__name__)
    return jsonify(error="Something went wrong"), 500


def api_session():
    session = current_session()
    if not session:
        abort(401)
    origin = request.headers.get("Origin")
    if origin and urllib.parse.urlsplit(origin).netloc not in (request.host, urllib.parse.urlsplit(PUBLIC_URL).netloc):
        abort(403)
    if not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), session["csrf"]):
        abort(403)
    return session


@app.get("/")
def index():
    session = current_session()
    if not session:
        if not allow_rate(("session", request.remote_addr), 120):
            abort(429)
        session = new_session()
    return render_template("index.html", nonce=g.nonce, csrf=session["csrf"])


@app.get("/healthz")
def healthz():
    return "ok"


@app.post("/api/act")
def api_act():
    session = api_session()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    action = str(data.get("action", ""))
    lock = session["lock"]  # logout/delete swap `session`, so release the lock we took
    if not lock.acquire(timeout=1):
        abort(409)
    try:
        if data.get("lang") in ("en", "hi", "te", "ta"):
            session["flow"]["lang"] = data["lang"]
        if action == "logout":
            lang = session["flow"]["lang"]
            destroy(session)
            session = new_session(new_flow(lang))
        elif action == "delete" and session["user"]:
            lang, user_id = session["flow"]["lang"], session["user"]["id"]
            delete_profile(user_id)
            for phone, owner in list(PHONE_OWNERS.items()):
                if owner == user_id:
                    PHONE_OWNERS.pop(phone, None)
            with SESSIONS_LOCK:
                mine = [s for s in SESSIONS.values() if s["user"] and s["user"]["id"] == user_id]
            for other in mine:
                destroy(other)
            session = new_session(new_flow(lang))
        elif action != "state":
            act(session, action, data)
        out = screen(session)
        out["csrf"] = session["csrf"]
        return jsonify(out)
    finally:
        lock.release()


def strip_jpeg_metadata(blob):
    """Drop EXIF/XMP/comment segments; the browser canvas already does, this is the backstop."""
    if not blob.startswith(b"\xff\xd8\xff"):
        return None
    out, i = bytearray(blob[:2]), 2
    while i + 4 <= len(blob):
        if blob[i] != 0xFF:
            return None
        marker, size = blob[i + 1], int.from_bytes(blob[i + 2:i + 4], "big")
        if marker == 0xDA:  # image data starts
            return bytes(out + blob[i:])
        if size < 2:
            return None
        if marker not in (0xE1, 0xE2, 0xED, 0xFE):
            out += blob[i:i + 2 + size]
        i += 2 + size
    return None


@app.post("/api/upload")
def api_upload():
    session = api_session()
    with session["lock"]:
        flow = session["flow"]
        if flow["stage"] != "upload":
            abort(409)
        limit = form_of(flow)["upload"]["max_kb"] * 1024
        if request.mimetype != "image/jpeg" or (request.content_length or 0) > limit:
            abort(413)
        clean = strip_jpeg_metadata(request.get_data(cache=False))  # raw body: stays in memory
        if not clean or len(clean) > limit:
            abort(400)
        flow.update(upload=clean, stage="ready")
        out = screen(session)
        out["csrf"] = session["csrf"]
        return jsonify(out)


_tts_cache = {}


@app.get("/tts/<lang>/<key>")
def tts(lang, key):
    phrase = static_prompt(key, lang) if lang in ("en", "hi", "te", "ta") else None
    if not phrase:
        abort(404)
    if (lang, key) not in _tts_cache:
        try:
            buffer = io.BytesIO()
            gTTS(phrase, lang=lang, tld="co.in", timeout=5).write_to_fp(buffer)
            _tts_cache[(lang, key)] = buffer.getvalue()
        except Exception:
            abort(503)  # the browser falls back to speechSynthesis
    return Response(_tts_cache[(lang, key)], mimetype="audio/mpeg", headers={"Cache-Control": "public, max-age=86400"})


# ---------------------------------------------------------------- Google sign-in (code flow + PKCE)
def sign_in(session, subject):
    """Rotate the session ID on login (prevents fixation)."""
    user_id = keyed_hash("google:" + subject)
    record = load_profile(user_id)
    lang = session["flow"]["lang"]
    destroy(session)
    fresh = new_session(new_flow(lang))
    fresh["user"] = {"id": user_id, "consent": bool(record), "profile": (record or {}).get("profile", {})}
    fresh["flow"].update(mode="live", stage="intent" if record else "consent")
    return redirect("/")


@app.get("/auth/google")
def auth_google():
    session = current_session()
    if not session:
        return redirect("/")
    host = request.host.split(":")[0]
    if BYPASS and host in ("localhost", "127.0.0.1") and request.remote_addr in ("127.0.0.1", "::1"):
        return sign_in(session, "offline-developer")
    if not CLIENT_ID or not CLIENT_SECRET:
        return "Google sign-in is not configured. Use Try Demo, or see README.", 503
    verifier, state, nonce = secrets.token_urlsafe(48), secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    session["oauth"] = {"verifier": verifier, "state": state, "nonce": nonce}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = urllib.parse.urlencode({"client_id": CLIENT_ID, "redirect_uri": PUBLIC_URL + "/auth/callback",
                                    "response_type": "code", "scope": "openid", "state": state, "nonce": nonce,
                                    "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})
    return redirect("https://accounts.google.com/o/oauth2/v2/auth?" + query)


@app.get("/auth/callback")
def auth_callback():
    session = current_session()
    oauth = session.pop("oauth", None) if session else None
    if not oauth or not hmac.compare_digest(request.args.get("state", ""), oauth["state"]):
        abort(403)
    body = urllib.parse.urlencode({"code": request.args.get("code", ""), "client_id": CLIENT_ID,
                                   "client_secret": CLIENT_SECRET, "code_verifier": oauth["verifier"],
                                   "redirect_uri": PUBLIC_URL + "/auth/callback", "grant_type": "authorization_code"}).encode()
    try:
        with urllib.request.urlopen("https://oauth2.googleapis.com/token", body, timeout=10) as reply:
            token = json.load(reply)["id_token"]
        claims = id_token.verify_oauth2_token(token, google_transport.Request(), CLIENT_ID)  # signature, aud, iss, exp
    except Exception as exc:
        log.warning("sign-in failed: %s", type(exc).__name__)
        abort(403)
    if not hmac.compare_digest(str(claims.get("nonce", "")), oauth["nonce"]):
        abort(403)
    return sign_in(session, claims["sub"])


# ---------------------------------------------------------------- sandbox portal (fake; stores no personal data)
MOCK, MOCK_STATS = {}, {"submissions": 0}


def mock_session(create=False):
    key = request.cookies.get("mpsid", "")
    state = MOCK.get(key)
    if state and time.time() - state["at"] > TTL:
        state = None
    if not state and create:
        for old in [k for k, v in MOCK.items() if time.time() - v["at"] > TTL] or (list(MOCK)[:1] if len(MOCK) > 500 else []):
            MOCK.pop(old, None)
        key = secrets.token_urlsafe(16)
        state = MOCK[key] = {"at": time.time(), "captcha": "", "sent": False, "authed": False, "chaos": False,
                             "gate": False, "preview": False, "key": key}
    return state


@app.get("/mock-portal")
def mock_portal():
    state = mock_session(create=True)
    form_id = request.args.get("form", "voter6")
    if "fields" not in RULES["forms"].get(form_id, {}):
        form_id = "voter6"
    state.update(authed=False, sent=False, chaos=request.args.get("chaos") == "1", at=time.time())
    page = Response(render_template("mock_portal.html", nonce=g.nonce, view="login", form_id=form_id))
    page.set_cookie("mpsid", state["key"], httponly=True, secure=True, samesite="Lax", path="/mock-portal")
    return page


@app.get("/mock-portal/form")
def mock_form():
    state = mock_session()
    form_id = request.args.get("form", "")
    if not state or not state["authed"] or "fields" not in RULES["forms"].get(form_id, {}):
        abort(403)
    fields = [(fid, RULES["fields"][fid]) for fid in RULES["forms"][form_id]["fields"]]
    return render_template("mock_portal.html", nonce=g.nonce, view="form", form_id=form_id,
                           title=RULES["forms"][form_id]["title"]["en"], fields=fields, chaos=state["chaos"],
                           states=[s["value"] for s in RULES["options"]["states"]],
                           genders=[s["value"] for s in RULES["options"]["genders"]])


@app.get("/mock-portal/captcha.svg")
def mock_captcha():
    state = mock_session()
    if not state:
        abort(403)
    state["captcha"] = "".join(secrets.choice("ACDEFHJKMNPRTUVWXY34679") for _ in range(5))
    chars = "".join(f'<text x="{18 + i * 30}" y="{38 + secrets.randbelow(10) - 5}" transform="rotate({secrets.randbelow(30) - 15} {28 + i * 30} 32)">{c}</text>'
                    for i, c in enumerate(state["captcha"]))
    lines = "".join(f'<line x1="0" y1="{secrets.randbelow(60)}" x2="170" y2="{secrets.randbelow(60)}" stroke="#999"/>' for _ in range(4))
    return Response(f'<svg xmlns="http://www.w3.org/2000/svg" width="170" height="60" font-size="30" font-family="monospace">'
                    f'<rect width="170" height="60" fill="#eee"/>{lines}{chars}</svg>', mimetype="image/svg+xml")


@app.get("/mock-portal/options")
def mock_options():
    time.sleep(0.6)  # slow cascading dropdowns, like the real thing
    geography = RULES["practice_geography"].get(request.args.get("state", ""), {})
    district = request.args.get("district")
    return jsonify(geography.get(district, []) if district else list(geography))


@app.post("/mock-portal/api/<action>")
def mock_api(action):
    state = mock_session()
    if not state or request.headers.get("X-Mock") != "1":  # custom header blocks cross-site posts
        return jsonify(ok=False, expired=True), 440
    data = request.get_json(silent=True) or {}
    if action == "send-otp":
        good = bool(state["captcha"]) and hmac.compare_digest(str(data.get("captcha", "")).upper().encode(), state["captcha"].encode())
        state["captcha"] = ""
        state["sent"] = good and bool(re.fullmatch(r"[6-9]\d{9}", str(data.get("phone", ""))))
        return jsonify(ok=state["sent"])
    if action == "verify":
        state["authed"] = state["sent"] and data.get("otp") == "123456"
        return jsonify(ok=state["authed"])
    if not state["authed"]:
        return jsonify(ok=False, expired=True), 440
    if action == "gate":
        state["gate"] = True
    elif action == "upload":
        return jsonify(ok=request.get_data()[:3] == b"\xff\xd8\xff")
    elif action == "preview":
        if state["chaos"]:  # hostile quirk: session dies right after the user filled everything
            state.update(chaos=False, authed=False)
            return jsonify(ok=False, expired=True), 440
        state["preview"] = True
    elif action == "submit":
        if not state["preview"]:
            return jsonify(ok=False), 409
        MOCK_STATS["submissions"] += 1
        state.update(preview=False, authed=False)
        return jsonify(ok=True, reference="SANDBOX-" + secrets.token_hex(4).upper())
    else:
        abort(404)
    return jsonify(ok=True)


@app.get("/mock-portal/stats")
def mock_stats():
    return jsonify(MOCK_STATS)


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=PORT, threaded=True, debug=False)
