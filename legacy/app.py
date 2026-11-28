"""Voice-first, privacy-first form co-pilot (hackathon prototype). Run with ONE worker process."""
import asyncio
import base64
import difflib
import hashlib
import hmac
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
from google.auth.transport import requests as google_transport
from google.oauth2 import id_token
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

import sarvam

BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, "form_rules.json"), encoding="utf-8") as fh:
    RULES = json.load(fh)

PORT = int(os.environ.get("PORT", "8080"))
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
    if fid == "phone":
        return value[:2] + "•" * 5 + value[-3:]
    if RULES["fields"].get(fid, {}).get("sensitive"):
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


def saveable():
    """Details that may be remembered: flagged "profile" in the rules, never a sensitive field."""
    return [f for f, v in RULES["fields"].items() if v.get("profile") and not v.get("sensitive")]


def persist(user):
    save_profile(user["id"], {"consent_at": int(time.time()), "fields": user["fields"], "profile": user["profile"]})


def remembered(session, flow, fid):
    user = session["user"]
    if flow["mode"] == "live" and user and user.get("consent") and fid in saveable():
        return user["profile"].get(fid)
    return None


def remember(session, fid, value):
    user = session["user"]
    if user and user.get("consent") and fid in user["fields"] and fid in saveable():
        user["profile"][fid] = value
        persist(user)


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

    def __init__(self, form_id, demo, mock, live_url):
        self.form_id, self.demo, self.mock, self.live_url = form_id, demo, mock, live_url
        self.armed = False  # live final submit is only possible while armed
        self.blocked = 0
        self.context = self.page = None

    def url(self, chaos):
        if self.mock:
            return f"{SELF}/mock-portal?form={self.form_id}" + ("&chaos=1" if chaos else "")
        return self.live_url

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
                                                 viewport={"width": 420, "height": 1100})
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
        wrong = todo
        for _ in range(4):
            for fid in wrong:
                try:
                    await self.set_field(fid, answers[fid])
                except (Stuck, PlaywrightError):
                    # A silently wiped earlier answer locks later fields: repair it on the next pass.
                    if all([await self.holds(f, answers[f]) for f in todo[:todo.index(fid)]]):
                        raise
                    break
            await asyncio.sleep(1)  # let the portal's late scripts run before verifying
            wrong = [f for f in todo if not await self.holds(f, answers[f])]
            if not wrong:
                break
        else:
            raise Stuck("values keep resetting")
        for fid in order:
            if answers.get(fid) == "":
                locator = await self.probe(RULES["fields"][fid]["selectors"])
                if locator and await locator.is_enabled() and await locator.input_value():
                    await self.put(locator, "")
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
        """JPEG bytes of the portal. ID, bank and OTP inputs are painted over in every frame."""
        page = self.page  # the context can be closed while a live-view request is running
        if not page:
            return None
        specs = [f["selectors"] for f in RULES["fields"].values() if f.get("sensitive")] + [RULES["portal"]["otp"]]
        css = ["input[type=password]"] + [c for s in specs for c in s.get("css", [])] + [
            f'[{attr}="{v}"]' for s in specs for attr in ("name", "id", "placeholder") for v in s.get(attr, [])]
        try:
            hidden = []
            for frame in page.frames:
                if mask_all:
                    hidden.append(frame.locator("input, textarea, select"))
                else:
                    hidden.append(frame.locator(", ".join(css)))
                    hidden += [frame.get_by_label(v, exact=True) for s in specs for v in s.get("label", [])]
            return await page.screenshot(type="jpeg", quality=60, full_page=True, mask=hidden, mask_color="#222222")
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


def data_url(jpeg):
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode() if jpeg else None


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


def current_session(touch=True):
    sid = request.cookies.get("sid", "")
    with SESSIONS_LOCK:
        session = SESSIONS.get(sid)
    if session and time.time() - session["touched"] > TTL:
        destroy(session)
        session = None
    if session and touch:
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
    answered = flow["answers"].get(fid)
    saved = None if answered is not None else remembered(session, flow, fid)
    if answered or saved:
        flow.update(stage="field_confirm", pending=answered or saved, from_profile=bool(saved))
    else:
        flow.update(stage="ask", from_profile=False)


def drop_dependents(flow, fid):
    for dependent in ["district", "assembly"][0 if fid == "state" else 1:]:
        flow["answers"].pop(dependent, None)


def advance(flow, session):
    """After a confirmed or skipped field, continue; during a fix, return to the final step."""
    if flow.pop("fixing", False):
        fid = form_of(flow)["fields"][flow["idx"]]
        if fid in ("state", "district"):  # dependent choices must be asked again
            drop_dependents(flow, fid)
        missing = [i for i, f in enumerate(form_of(flow)["fields"]) if f not in flow["answers"]]
        if missing:
            flow["fixing"] = len(missing) > 1
            return ask(flow, missing[0], session)
        flow["stage"] = "ready"
        return
    ask(flow, flow["idx"] + 1, session)


def pick_target(flow):
    return PORTAL_MODE == "mock" or flow.get("force_mock", False)


def official_url(flow):
    form = form_of(flow)
    return form["alt_url"] if flow.get("alt") else form["live_url"]


def begin(session, alt=False):
    """Start the chosen form: offer the remembered mobile number, otherwise ask for it."""
    flow = session["flow"]
    flow.update(stage="phone", answers={}, memory=[], force_mock=False, alt=alt, phone_saved=False)
    flow.pop("upload", None)
    phone = remembered(session, flow, "phone")
    if phone:
        flow.update(stage="phone_confirm", phone=phone, phone_saved=True)


def go_back(session):
    flow = session["flow"]
    stage = flow["stage"]
    flow.pop("fixing", None)
    if stage in ("confirm_form", "info", "phone"):
        flow["stage"] = "intent"
    elif stage == "phone_confirm":
        flow.update(stage="phone", phone_saved=False)
    elif stage == "field_confirm":
        flow.update(stage="ask", from_profile=False)
    elif stage in ("upload", "ready") or (stage == "ask" and flow["idx"] > 0):
        flow["idx"] = flow["idx"] - 1 if stage == "ask" else len(form_of(flow)["fields"]) - 1
        value = flow["answers"].get(form_of(flow)["fields"][flow["idx"]])
        flow.update(stage="field_confirm" if value else "ask", pending=value, from_profile=False)


def spoken_field(flow, said):
    """Which field of this form did the user name? Scored on words shared with its labels."""
    heard = set(tokens(said))
    scores = {f: len(heard & {w for label in RULES["fields"][f]["label"].values() for w in tokens(label)})
              for f in form_of(flow)["fields"]}
    best = max(scores, key=scores.get)
    return best if scores[best] else None


def edit_field(flow, fid):
    flow["answers"].pop(fid, None)
    flow.update(fixing=True, stage="ask", idx=form_of(flow)["fields"].index(fid), from_profile=False)


def stuck(session, reason):
    flow, portal = session["flow"], session["portal"]
    log.info("portal intervention: %s", reason)
    shot = None
    if portal:
        try:
            shot = data_url(run(portal.screenshot(mask_all=True), 30))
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
    portal = Portal(flow["form"], flow["mode"] == "demo", mock, official_url(flow))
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
    flow.update(stage="review", shot=data_url(run(session["portal"].screenshot(), 30)), recovering=False)


def current_field(flow):
    return form_of(flow)["fields"][flow["idx"]] if flow["stage"] in ("ask", "field_confirm") else None


def can_listen(flow):
    """Stages where the microphone may be open. Never around IDs, bank details, OTPs, CAPTCHAs or consent."""
    if flow["stage"] not in ("intent", "confirm_form", "phone", "phone_confirm", "ask", "field_confirm", "ready", "review"):
        return False
    fid = current_field(flow)
    return not (fid and RULES["fields"][fid].get("sensitive"))


def command_of(said):
    heard = " ".join(tokens(said))
    return next((name for name, words in RULES["commands"].items() if heard in {" ".join(tokens(w)) for w in words}), None)


def llm(instruction, said):
    if not (sarvam.enabled() and sarvam.USE_LLM and said):
        return None
    try:
        return sarvam.extract(instruction, said)
    except Exception as exc:  # the rule-based parser still works
        log.warning("sarvam chat failed: %s", type(exc).__name__)
        return None


def understand_intent(session, said, spoken):
    form_id = match_intent(said)
    if form_id or not (spoken and session.get("voice_ok")):
        return form_id
    guess = llm("Which Indian government form is wanted? Answer with one of: " + ", ".join(RULES["forms"]) + ".", said)
    return guess if guess in RULES["forms"] else None


def understand_field(session, flow, said, spell, spoken):
    """Rules first for structured values; for free speech the model strips filler words. Always validated."""
    fid = current_field(flow)
    field = RULES["fields"][fid]
    parse = lambda v: parse_value(fid, v, spell, flow["answers"]) if v else None
    if spell or field.get("sensitive") or not (spoken and session.get("voice_ok")):
        return parse(said)
    ask_model = lambda: llm(f'Extract the answer to "{field["label"]["en"]}" from the sentence. Write names and addresses in '
                            f'English letters, dates as DD/MM/YYYY. Do not add or guess anything.', said)
    if field["type"] in ("name", "text"):
        return parse(ask_model()) or parse(said)
    return parse(said) or parse(ask_model())


def converse(session, said, data):
    """Turn one spoken utterance into the same actions the buttons send."""
    flow = session["flow"]
    stage, command = flow["stage"], command_of(said)
    send = lambda action, value="": act(session, action, {"value": value, "spell": data.get("spell"), "spoken": True})
    if not can_listen(flow):
        return
    if not said:
        flow["notice"] = "retry"
    elif command == "repeat" or command == "stop":
        return
    elif command == "help":
        flow["say_help"] = True
    elif command == "back" and stage != "review":
        send("back")
    elif stage in ("confirm_form", "phone_confirm", "field_confirm"):
        words = tokens(said)
        if command in ("yes", "no"):
            send("yes" if command == "yes" else "fix")
        elif words and command_of(words[0]) == "no" and len(words) > 1 and stage == "field_confirm":
            send("fix")  # "no, it is Lakshmi Bai": correct and re-read in one turn
            send("answer", said.split(None, 1)[-1])
        else:
            flow["notice"] = "retry"
    elif stage == "ready":
        if command == "yes":
            send("fill")
        else:
            flow["notice"] = "retry"
    elif stage == "review":
        if command in ("submit", "yes"):
            flow["notice"] = "tap_submit"  # submission is never triggered by voice
        else:
            send("change", said)
    elif stage == "ask" and command == "skip":
        send("skip")
    elif stage == "intent":
        send("intent", said)
    else:
        send("answer", said)


def act(session, action, data):
    flow = session["flow"]
    stage = flow["stage"]
    value = str(data.get("value", ""))[:300]
    try:
        confidence = float(data.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    low = 0 < confidence < 0.55  # 0 means typed, or the browser gave no score

    if action == "voice":
        if low:  # the browser engine gives a score; unclear audio never advances
            flow["notice"] = "retry"
        else:
            converse(session, value.strip(), data)
        return

    if action == "demo" and stage == "landing":
        flow.update(mode="demo", stage="intent")
    elif action == "agree" and stage == "consent" and DATA_KEY:
        user = session["user"]
        user.update(consent=True, fields=saveable())
        persist(user)
        flow["stage"] = "intent"
    elif action == "no_save" and stage == "consent":
        delete_profile(session["user"]["id"])
        session["user"].update(consent=False, profile={}, fields=[])
        flow["stage"] = "intent"
    elif action == "intent" and stage == "intent":
        form_id = None if low else understand_intent(session, value, data.get("spoken") is True)
        if form_id:
            flow.update(stage="confirm_form", form=form_id)
        else:
            flow["notice"] = "retry"
    elif action == "pick" and stage == "intent" and value in RULES["forms"]:
        flow.update(stage="confirm_form", form=value)
    elif action in ("yes", "use_alt") and stage == "confirm_form":
        if "info" in form_of(flow):
            flow["stage"] = "info"
        else:
            begin(session, alt=action == "use_alt" and "alt_url" in form_of(flow))
    elif action == "back":
        go_back(session)
    elif action in ("fix", "other_form") and stage in ("confirm_form", "info"):
        flow["stage"] = "intent"
    elif action == "answer" and stage == "phone":
        phone = None if low else parse_phone(value)
        if phone:
            flow.update(stage="phone_confirm", phone=phone, phone_saved=False)
        else:
            flow["notice"] = "retry"
    elif action == "fix" and stage == "phone_confirm":
        flow.update(stage="phone", phone_saved=False)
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
                remember(session, "phone", flow["phone"])  # only after the OTP proved ownership
            if flow.get("recovering"):
                do_fill(session)  # auto-replay every saved field
            else:
                ask(flow, 0, session)

        guarded(session, verify)
        otp = None
    elif action == "answer" and stage == "ask":
        fid = form_of(flow)["fields"][flow["idx"]]
        parsed = None if low else understand_field(session, flow, value, bool(data.get("spell")), data.get("spoken") is True)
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
        if fid in ("state", "district") and flow["answers"].get(fid) not in (None, flow["pending"]):
            drop_dependents(flow, fid)
        flow["answers"][fid] = flow.pop("pending")
        if flow.get("from_profile") and fid not in flow["memory"]:
            flow["memory"].append(fid)
        elif not flow.get("from_profile") and flow["mode"] == "live":
            remember(session, fid, flow["answers"][fid])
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
        if value in form_of(flow)["fields"]:
            edit_field(flow, value)
    elif action == "change" and stage in ("review", "ready"):
        fid = None if low else spoken_field(flow, value)
        if fid:
            edit_field(flow, fid)
        else:
            flow["notice"] = "retry"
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
    """Fixed prompts from form_rules.json (safe to cache and to speak without voice consent)."""
    if key == "consent":
        return text(key, lang).replace("{list}", ", ".join(tr(RULES["fields"][f]["label"], lang) for f in saveable()))
    if key in RULES["strings"]:
        return text(key, lang)
    kind, _, fid = key.partition(".")
    if kind in ("field", "help") and fid in RULES["fields"]:
        return tr(RULES["fields"][fid]["label" if kind == "field" else "help"], lang)
    return None


UI_KEYS = ("app_title trust speak hear spell type_here delete logout wait back read_aloud reveal hide account signed_in "
           "saved_details nothing_saved close copilot_tab portal_tab live_view watch_only filling no_portal websites level_auto "
           "level_link open_official practice_badge tap_speak listening prefer_typing type_instead mic_https help_btn asks "
           "saved_memory your_form synced privacy_line ids_hidden wrong_link change_prompt change_btn camera choose_file "
           "upload_doc proof_hint start_talking stop_talking thinking speaking you_said voice_title voice_yes voice_no "
           "voice_down").split()
BACKABLE = ("confirm_form", "info", "phone", "phone_confirm", "field_confirm", "upload", "ready")


def label_of(fid, lang):
    return tr(RULES["fields"][fid]["label"], lang)


def form_panel(flow, lang):
    """The "Your form" status card: every field, masked, with where its value came from."""
    t = lambda key: text(key, lang)
    rows, fields = [], form_of(flow)["fields"]
    for fid in fields:
        value = flow["answers"].get(fid)
        status = ("st_pending" if value is None else "st_skipped" if value == "" else
                  "st_masked" if RULES["fields"][fid].get("sensitive") else
                  "st_memory" if fid in flow["memory"] else "st_filled")
        rows.append({"label": label_of(fid, lang), "value": mask(fid, value), "status": t(status), "kind": status})
    proof = "st_uploaded" if flow.get("upload") else "st_proof"
    rows.append({"label": t("proof_label"), "value": "" if flow.get("upload") else t("not_added"), "status": t(proof), "kind": proof})
    done = sum(1 for f in fields if f in flow["answers"])
    return {"count": t("filled_count").format(n=done, total=len(fields)), "rows": rows}


def screen(session):
    flow = session["flow"]
    lang, stage, mode = flow["lang"], flow["stage"], flow["mode"]
    t = lambda key: text(key, lang)
    portal, user = session["portal"], session["user"]
    out = {"screen": stage, "mode": mode, "lang": lang, "title": "", "body": [], "say": [], "secondary": [],
           "ui": {k: t(k) for k in UI_KEYS}, "practice": bool(portal and portal.mock),
           "disclaimer": f'{RULES["disclaimer"]} · rules v{RULES["version"]}, checked {RULES["last_verified"]}',
           "websites": RULES["websites"], "back": stage in BACKABLE or (stage == "ask" and flow["idx"] > 0),
           "portal_url": None, "official_url": None, "account": None}
    if portal:
        out["portal_url"] = t("practice_badge") if portal.mock else urllib.parse.urlsplit(portal.live_url).netloc
    if flow.get("form") and "live_url" in form_of(flow) and form_of(flow)["live_url"]:
        out["official_url"] = official_url(flow)
    if user:
        out["account"] = [{"label": label_of(f, lang), "value": mask(f, v)} for f, v in user["profile"].items() if f in RULES["fields"]]

    def button(action, key=None, label=None):
        return {"action": action, "label": label or t(key or action)}

    def say(key=None, value=None, private=False):
        if key:
            out["say"].append({"key": key, "text": static_prompt(key, lang)})
        if value:  # user data; `private` values are only ever read by the device voice
            out["say"].append({"text": value, "private": private})

    notice = flow.pop("notice", None)
    if notice:
        out["notice"] = t(notice)
        say(notice)
    if stage == "landing":
        out.update(title=t("landing"), primary={"action": "signin", "label": t("signin"), "href": "/auth/google"})
        out["secondary"] = [button("demo")]
    elif stage == "consent":
        out.update(title=t("consent_title"), body=[static_prompt("consent", lang)], primary=button("agree"))
        out["secondary"] = [button("no_save")]
        if not DATA_KEY:
            out["primary"] = button("no_save")
            out["secondary"] = []
            out["body"] = ["Saving is off on this server (no DATA_KEY set)."]
        say("consent")
    elif stage == "intent":
        first = ((user or {}).get("profile", {}).get("name") or "").split(" ")[0]
        out.update(title=t("home_title"), greeting=t("greeting") + (f", {first} ji" if first else "") + " 🙏", body=[t("home_sub")],
                   input={"type": "text", "mic": True}, primary=button("intent", "find"),
                   chips=[{"value": k, "label": tr(f["chip"], lang)} for k, f in RULES["forms"].items() if "chip" in f])
        say("home_title")
    elif stage in ("confirm_form", "info"):
        form = form_of(flow)
        out["title"] = tr(form["title"], lang)
        if stage == "confirm_form":
            out.update(body=[t("is_this")] + ([form["note"]] if form.get("note") else []), primary=button("yes"))
            out["secondary"] = [button("fix")] + ([button("use_alt", "use_utiitsl")] if "alt_url" in form else [])
            say("is_this")
            say(value=out["title"])
        else:
            out.update(body=[tr(form["info"], lang)], primary=button("other_form"))
            say(value=out["body"][0])
    elif stage == "phone":
        out.update(title=t("phone"), input={"type": "tel", "mic": True}, primary=button("answer", "use"),
                   help={"key": "help.phone", "text": static_prompt("help.phone", lang)})
        say("phone")
    elif stage == "phone_confirm":
        if flow.get("phone_saved"):
            shown = mask("phone", flow["phone"])
            out.update(title=t("phone_still").format(v=shown), memory=True,
                       primary=button("yes", "use_saved"), secondary=[button("fix", "say_different")])
            say(value=out["title"])
        else:
            out.update(title=t("readback"), value=flow["phone"], primary=button("yes", "send_otp"), secondary=[button("fix")])
            say("readback")
            say(value=" ".join(flow["phone"]))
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
        n, total = flow["idx"] + 1, len(form["fields"])
        out.update(step=t("question_of").format(n=n, total=total), progress=[n, total], panel=form_panel(flow, lang),
                   title=label_of(fid, lang), help={"key": "help." + fid, "text": static_prompt("help." + fid, lang)})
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
            if field.get("sensitive"):
                out["reveal"] = fid
            if flow.get("from_profile"):
                out.update(memory=True, body=[t("saved_value")], primary=button("yes", "use_saved"),
                           secondary=[button("fix", "say_different")])
            say("readback")
            say(value=" ".join(shown) if field.get("sensitive") else shown, private=bool(field.get("sensitive")))
        if fid == "state" and form.get("sir") and stage == "field_confirm":
            out["body"].append(tr(RULES["sir"]["status_text"][sir_status(flow["pending"])], lang))
    elif stage == "upload":
        out.update(title=t("upload"), step=t("proof_label"), panel=form_panel(flow, lang))
        out["drawer"] = {"kind": "upload", "title": t("upload"), "limits": form_of(flow)["upload"],
                         "primary": button("upload", "upload_doc"), "secondary": [button("skip_upload", "skip"), button("back")]}
        say("upload")
    elif stage in ("ready", "review"):
        form = form_of(flow)
        total = len(form["fields"])
        out["step"] = t("final_step")
        out["summary"] = [{"id": f, "label": label_of(f, lang), "value": mask(f, flow["answers"].get(f)),
                           "sensitive": bool(RULES["fields"][f].get("sensitive") and flow["answers"].get(f))}
                          for f in form["fields"]]
        out["summary"].append({"id": "", "label": label_of("phone", lang), "value": mask("phone", flow["phone"])})
        out["summary"].append({"id": "", "label": t("proof_label"), "value": t("st_uploaded" if flow.get("upload") else "not_added")})
        out["fix_label"] = t("fix")
        if form.get("sir"):
            out["body"] = [tr(RULES["sir"]["status_text"][sir_status(flow["answers"].get("state"))], lang)]
            if sir_status(flow["answers"].get("state")) != "unknown":
                out["details"] = RULES["sir"]["litigation_notes"]
        if stage == "ready":
            out.update(title=t("ready"), primary=button("fill"), progress=[total, total], panel=form_panel(flow, lang))
            say("ready")
        else:
            out.update(title=t("final_title"), screenshot=flow.get("shot"))
            out["body"] = [t("final_sub")] + out["body"]
            say("review")
            say(value=". ".join(f'{r["label"]}: {r["value"]}' for r in out["summary"] if not r.get("sensitive")))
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
                         "link": official_url(flow)}
        say("stuck")
    elif stage == "done":
        out.update(title=t(flow["message"]), primary=button("home"), value=flow.get("reference"))
        say(flow["message"])
    if flow.pop("say_help", None) and out.get("help"):
        out["say"] = [{"key": out["help"]["key"], "text": out["help"]["text"]}]
    agreed = bool(session.get("voice_ok"))
    out["voice"] = {"engine": "sarvam" if sarvam.enabled() else "browser", "agreed": agreed, "listen": can_listen(flow),
                    "consent": t("voice_sarvam" if sarvam.enabled() else "voice_browser")}
    # The browser asks for audio by position (/api/say/N), so no text ever travels in a URL.
    speech = out["say"] + ([{"key": out["help"]["key"], "text": out["help"]["text"]}] if out.get("help") else [])
    session["speech"] = [dict(item, lang=lang) for item in speech]
    if out.get("help"):
        out["help"]["index"] = len(speech) - 1
    for index, item in enumerate(out["say"]):
        item["index"] = index
    session["turn"] = out["turn"] = session.get("turn", 0) + 1
    return out


def revealed(flow, fid):
    """Unmask one ID/bank value on the user's explicit tap. Never an OTP, never spoken or logged."""
    if not RULES["fields"].get(fid, {}).get("sensitive"):
        return ""
    if flow["stage"] == "field_confirm" and form_of(flow)["fields"][flow["idx"]] == fid:
        return flow.get("pending", "")
    return flow["answers"].get(fid, "") if flow["stage"] in ("ready", "review") else ""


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
        f"media-src 'self' blob:; connect-src 'self'; frame-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors {ancestors}")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if mock else "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=(self), geolocation=()"
    response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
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
        if action in ("voice_ok", "voice_off"):
            session["voice_ok"] = action == "voice_ok"
        if action == "reveal":
            return jsonify(revealed=revealed(session["flow"], str(data.get("value", ""))), csrf=session["csrf"])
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
        elif action not in ("state", "voice_ok", "voice_off"):
            data.pop("spoken", None)  # only converse() may set it
            act(session, action, data)
        out = screen(session)
        out["csrf"] = session["csrf"]
        if action == "voice":
            out["command"] = command_of(str(data.get("value", "")))
        return jsonify(out)
    finally:
        lock.release()


@app.get("/api/live")
def api_live():
    """Watch-only picture of this session's server-side browser. Takes no lock, so filling is visible."""
    session = current_session(touch=False)
    portal = session and session["portal"]
    if not portal or not allow_rate(("live", session["sid"]), 900):
        return "", 204
    try:
        shot = run(portal.screenshot(mask_all=session["flow"].get("stage") == "intervention"), 10)
    except Stuck:
        shot = None
    return Response(shot, mimetype="image/jpeg") if shot else ("", 204)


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


_tts_cache = {}  # fixed prompts only, never user data


@app.get("/api/say/<int:index>")
def api_say(index):
    """Sarvam audio for item N of the current screen. Any failure: the browser reads the text itself."""
    session = current_session(touch=False)
    speech = (session or {}).get("speech") or []
    if not sarvam.enabled() or index >= len(speech):
        abort(404)
    item = speech[index]
    static = bool(item.get("key"))
    if not static and (item.get("private") or not sarvam.SPEAK_PERSONAL or not session.get("voice_ok")):
        abort(404)
    cached = _tts_cache.get((item["lang"], item["text"])) if static else None
    if not cached:
        if not (allow_rate(("tts", session["sid"]), 200) and allow_rate(("tts-ip", request.remote_addr), 400)):
            abort(429)
        try:
            cached = sarvam.speak(item["text"], item["lang"])
        except Exception as exc:
            log.warning("sarvam tts failed: %s", type(exc).__name__)
            abort(503)
        if static:
            _tts_cache[(item["lang"], item["text"])] = cached
    return Response(cached, mimetype="audio/mpeg")


@app.post("/api/stt")
def api_stt():
    """One spoken turn: audio in memory -> Sarvam -> the same state machine as the buttons."""
    session = api_session()
    if not sarvam.enabled() or not session.get("voice_ok"):
        abort(403)
    if request.mimetype not in ("audio/webm", "audio/ogg", "audio/mp4", "audio/wav"):
        abort(415)
    if not (allow_rate(("stt", session["sid"]), 120) and allow_rate(("stt-ip", request.remote_addr), 300)):
        abort(429)
    if not session["lock"].acquire(timeout=1):
        abort(409)
    try:
        flow = session["flow"]
        if not can_listen(flow):  # server-side guard: no audio is forwarded around sensitive steps
            abort(409)
        if request.args.get("lang") in sarvam.LANGS:
            flow["lang"] = request.args["lang"]
        fid = current_field(flow) if flow["stage"] == "ask" else None
        field = RULES["fields"].get(fid, {})
        # names, addresses and places are matched in English letters
        mode = "translit" if field.get("type") in ("name", "text") or fid in ("district", "assembly") else "transcribe"
        terms = [o["value"] for o in options_for(field["options"], flow["answers"])] if field.get("type") == "select" else []
        try:
            said = sarvam.transcribe(request.get_data(cache=False), request.mimetype, flow["lang"], mode, terms)
        except Exception as exc:
            log.warning("sarvam stt failed: %s", type(exc).__name__)
            said, flow["notice"] = None, "voice_down"
        if said is not None:
            converse(session, said[:300], {"spell": request.args.get("spell") == "1"})
        out = screen(session)
        out.update(csrf=session["csrf"], heard=said or "", command=command_of(said or ""), voice_failed=said is None)
        return jsonify(out)
    finally:
        session["lock"].release()


# ---------------------------------------------------------------- Google sign-in (code flow + PKCE)
def sign_in(session, subject):
    """Rotate the session ID on login (prevents fixation)."""
    user_id = keyed_hash("google:" + subject)
    record = load_profile(user_id)
    lang = session["flow"]["lang"]
    destroy(session)
    voice_ok = session.get("voice_ok")
    fresh = new_session(new_flow(lang))
    fresh["voice_ok"] = voice_ok
    record = record or {}
    fields = record.get("fields", ["name", "relative_name", "dob", "address"] if record else [])  # v1 records
    current = bool(record) and set(saveable()) <= set(fields)  # ask again when the saved set grows
    fresh["user"] = {"id": user_id, "consent": bool(record), "fields": fields, "profile": record.get("profile", {})}
    fresh["flow"].update(mode="live", stage="intent" if current else "consent")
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
    print(f"Running at http://localhost:{PORT}", flush=True)
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=PORT, threaded=True, debug=True)
