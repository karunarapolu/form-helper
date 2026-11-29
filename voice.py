"""Voice logic with no Flask and no browser: what Saarthi says, and how a transcript becomes the value a prompt needs.

app.py moves audio and HTTP; runner.py asks the questions (unchanged flows); this file is the part in between.
Speech arrives as English text whenever possible: Sarvam's `translate` mode turns Hindi/Telugu speech into English,
and `translit` writes names/addresses in Latin letters (see stt_mode), because the portal only takes English input.
"""
import difflib
import re
from datetime import date, datetime

import sarvam

LANGS = tuple(sarvam.LANGS)  # en, hi, te
MANUAL = ("captcha", "otp")  # answered in a box on screen, never by voice (they are read from the live browser / the SMS)
MAX_SPOKEN_OPTIONS = 8
KEY_FIELDS = {"first_and_middle_name", "surname", "name_of_applicant", "relative_name", "mobile_number", "email_id",
              "date_of_birth", "house", "village_town", "pin_code", "state", "district", "epic_number", "epic_no",
              "application_type", "new_first_name", "new_surname", "reference_number"}

# ---------------------------------------------------------------- fixed phrases (portal labels are translated on the fly)
PHRASES = {
    "greet": {
        "en": "Namaste, I am Saarthi. What would you like to do? Fill Form 6 to register as a new voter, Form 8 to correct or change your voter details, or check your application status.",
        "hi": "नमस्ते, मैं सारथी हूँ। आप क्या करना चाहेंगे? नए मतदाता पंजीकरण के लिए फ़ॉर्म 6, मतदाता विवरण सुधारने या बदलने के लिए फ़ॉर्म 8, या अपने आवेदन की स्थिति देखना।",
        "te": "నమస్కారం, నేను సారథిని. మీరు ఏమి చేయాలనుకుంటున్నారు? కొత్త ఓటరు నమోదుకు ఫారం 6, ఓటరు వివరాల సవరణ లేదా మార్పుకు ఫారం 8, లేదా మీ దరఖాస్తు స్థితి తెలుసుకోవడం."},
    "unsupported": {
        "en": "Sorry, that is not supported yet. I can help with Form 6, Form 8, or checking your application status.",
        "hi": "क्षमा करें, यह अभी उपलब्ध नहीं है। मैं फ़ॉर्म 6, फ़ॉर्म 8 या आवेदन की स्थिति में मदद कर सकता हूँ।",
        "te": "క్షమించండి, ఇది ప్రస్తుతం అందుబాటులో లేదు. నేను ఫారం 6, ఫారం 8 లేదా దరఖాస్తు స్థితిలో సహాయం చేయగలను."},
    "starting": {
        "en": "Okay, starting {title}. The browser is opening.",
        "hi": "ठीक है, {title} शुरू कर रहा हूँ। ब्राउज़र खुल रहा है।",
        "te": "సరే, {title} ప్రారంభిస్తున్నాను. బ్రౌజర్ తెరుచుకుంటోంది."},
    "again": {
        "en": "Sorry, I did not catch that. Please say it again.",
        "hi": "माफ़ कीजिए, समझ नहीं आया। कृपया फिर से बोलिए।",
        "te": "క్షమించండి, అర్థం కాలేదు. దయచేసి మళ్లీ చెప్పండి."},
    "nomatch": {
        "en": "I could not match that. Please say one of the options.",
        "hi": "यह किसी विकल्प से मेल नहीं खाया। कृपया कोई एक विकल्प बोलिए।",
        "te": "ఇది ఏ ఎంపికతోనూ సరిపోలలేదు. దయచేసి ఒక ఎంపికను చెప్పండి."},
    "invalid": {
        "en": "That does not look right.",
        "hi": "यह सही नहीं लग रहा।",
        "te": "ఇది సరైనదిగా కనిపించడం లేదు."},
    "date": {
        "en": "Please say the day, month and full year.",
        "hi": "कृपया दिन, महीना और पूरा साल बोलिए।",
        "te": "దయచేసి రోజు, నెల, పూర్తి సంవత్సరం చెప్పండి."},
    "which": {
        "en": "Which one do you want to change? Say its name.",
        "hi": "कौन सा बदलना है? उसका नाम बोलिए।",
        "te": "ఏది మార్చాలి? దాని పేరు చెప్పండి."},
    "cant_edit": {
        "en": "That one cannot be changed here. You can fix it in the live browser, or start again.",
        "hi": "इसे यहाँ नहीं बदला जा सकता। आप इसे लाइव ब्राउज़र में ठीक कर सकते हैं।",
        "te": "దీన్ని ఇక్కడ మార్చలేరు. మీరు లైవ్ బ్రౌజర్‌లో సరిచేయవచ్చు."},
    "options": {"en": "Options: {opts}.", "hi": "विकल्प: {opts}।", "te": "ఎంపికలు: {opts}."},
    "multi": {
        "en": "You can name more than one.",
        "hi": "आप एक से ज़्यादा बता सकते हैं।",
        "te": "మీరు ఒకటి కంటే ఎక్కువ చెప్పవచ్చు."},
    "skip": {"en": "You can say skip.", "hi": "आप स्किप बोल सकते हैं।", "te": "మీరు స్కిప్ అనవచ్చు."},
    "file": {
        "en": "Please choose the file on the screen.",
        "hi": "कृपया स्क्रीन पर फ़ाइल चुनिए।",
        "te": "దయచేసి స్క్రీన్‌పై ఫైల్‌ను ఎంచుకోండి."},
    "type": {
        "en": "Please type it in the box on the screen.",
        "hi": "कृपया स्क्रीन पर दिए बॉक्स में टाइप कीजिए।",
        "te": "దయచేసి స్క్రీన్‌పై ఉన్న బాక్స్‌లో టైప్ చేయండి."},
    "ok": {
        "en": "Say continue when you are ready.",
        "hi": "तैयार होने पर 'continue' बोलिए।",
        "te": "సిద్ధమైనప్పుడు 'continue' అనండి."},
    "review": {
        "en": "Please check these. Say continue to go on, or say change and the name of the field.",
        "hi": "कृपया जाँच लीजिए। आगे बढ़ने के लिए 'continue' बोलिए, या 'change' और फ़ील्ड का नाम बोलिए।",
        "te": "దయచేసి సరిచూడండి. ముందుకు వెళ్లడానికి 'continue' అనండి, లేదా 'change' అని ఫీల్డ్ పేరు చెప్పండి."},
    "submit": {
        "en": "Everything is on the screen. Key details: {items}. Press the Submit button when you are ready.",
        "hi": "सब कुछ स्क्रीन पर है। मुख्य विवरण: {items}। तैयार होने पर Submit बटन दबाइए।",
        "te": "అన్నీ స్క్రీన్‌పై ఉన్నాయి. ముఖ్య వివరాలు: {items}. సిద్ధమైనప్పుడు Submit బటన్ నొక్కండి."},
    "done": {"en": "All done. The details are on the screen.", "hi": "हो गया। विवरण स्क्रीन पर हैं।", "te": "పూర్తయింది. వివరాలు స్క్రీన్‌పై ఉన్నాయి."},
    "failed": {
        "en": "Something went wrong. Please look at the screen.",
        "hi": "कुछ गड़बड़ हो गई। कृपया स्क्रीन देखिए।",
        "te": "ఏదో తప్పు జరిగింది. దయచేసి స్క్రీన్ చూడండి."},
    "ending": {"en": "ending", "hi": "अंतिम अंक", "te": "చివరి అంకెలు"},
  "uploaded": {"en": "uploaded", "hi": "अपलोड हो गया", "te": "అప్‌లోడ్ అయింది"},
 "ambiguous": {
        "en": "I heard an O sound. Please clarify: did you mean the letter O or the digit zero?",
        "hi": "मुझे ओ जैसी आवाज़ सुनाई दी। कृपया बताइए: अक्षर O या अंक शून्य?",
        "te": "నాకు ఓ అనే శబ్దం వినిపించింది. దయచేసి స్పష్టం చేయండి: O అనే అక్షరమా, లేక సున్నా అనే అంకెనా?"
    },
}


def phrase(key, lang, **fill):
    return PHRASES[key][lang].format(**fill)


_translated = {}


def t(text, lang):
    """Portal labels and options are English; speak them in the chosen language. Falls back to English if Sarvam fails."""
    if lang == "en" or not text:
        return text
    if (text, lang) not in _translated:
        try:
            _translated[text, lang] = sarvam.translate(text, lang)
        except Exception:  # speaking English is better than staying silent
            return text
    return _translated[text, lang]


# ---------------------------------------------------------------- what to say
def spoken(item, lang):
    """One answer as speech: digits one by one, dates in words, e-mails with 'at' and 'dot'."""
    v, field = item["value"], item["field"]
    if field in ("aadhaar_number",):
        return f"{phrase('ending', lang)} {' '.join(v[-4:])}"
    if re.search(r"\.(jpg|pdf)$", v):
        return phrase("uploaded", lang)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        d = date.fromisoformat(v)
        return f"{d.day} {d:%B} {d.year}"
    if field == "email_id":
        return v.replace("@", " at ").replace(".", " dot ")
    if re.fullmatch(r"[A-Za-z0-9]{5,}", v) and re.search(r"\d", v):
        return " ".join(v)
    return v


def listens(p):
    """Does this prompt expect the person to speak? (not: captcha / OTP boxes, file pickers, the final Submit button)"""
    return p["field"] not in MANUAL and p["type"] not in ("file", "photo") and p["field"] != "confirm_submit"


_said = {}


def say(view, lang):
    """The sentence(s) to speak for the run's current screen ('' when nothing should be said)."""
    p = view["prompt"]
    if not p:
        return phrase(view["state"], lang) if view["state"] in ("done", "failed") else ""
    key = (p["seq"], lang)
    if key not in _said:
        if len(_said) > 300:
            _said.clear()
        _said[key] = _say_prompt(p, lang)
    return _said[key]


def _say_prompt(p, lang):
    kind, field = p["type"], p["field"]
    if kind == "review":
        rows = "; ".join(f"{t(i['label'], lang)}: {spoken(i, lang)}" for i in p["items"])
        return f"{rows}. {phrase('review', lang)}"
    if field == "confirm_submit":
        items = [i for i in p["items"] if i["field"] in KEY_FIELDS] or p["items"][:8]
        rows = "; ".join(f"{t(i['label'], lang)}: {spoken(i, lang)}" for i in items)
        return phrase("submit", lang, items=rows)
    parts = [t(p["label"], lang)]
    if p["hint"] and field not in MANUAL:
        parts.append(t(p["hint"], lang))
    if kind in ("select", "multi") and 0 < len(p["options"]) <= MAX_SPOKEN_OPTIONS:
        parts.append(phrase("options", lang, opts=", ".join(t(o, lang) for o in p["options"])))
    if kind == "multi":
        parts.append(phrase("multi", lang))
    if kind == "date":
        parts.append(phrase("date", lang))
    if field in MANUAL:
        parts.append(phrase("type", lang))
    elif kind in ("file", "photo"):
        parts.append(phrase("file", lang))
    elif kind == "ok":
        parts.append(phrase("ok", lang))
    elif p["optional"]:
        parts.append(phrase("skip", lang))
    return " ".join(x if x.endswith((".", "?", "।", ":")) else x + "." for x in parts)


def say_problem(problem, p, lang, runner_error=""):
    """What to say when an answer was not usable. runner_error is the runner's own hint (English), translated."""
    text = phrase(problem, lang)
    if problem == "invalid" and runner_error:
        text += " " + t(runner_error, lang)
    return text


# ---------------------------------------------------------------- speech to text settings
def stt_mode(lang, prompt):
    """English speech: plain transcription. Hindi/Telugu: free text without a pattern is transliterated to Latin letters
    (names, addresses); everything else is translated to English so options, digits and dates can be matched."""
    if lang == "en":
        return "transcribe"
    if prompt and prompt["type"] == "text" and not prompt["pattern"] and prompt["field"] != "email_id":
        return "translit"
    return "translate"


def keyterms(prompt):
    """Words Sarvam should favour (saaras:v4): the options being asked about."""
    if not prompt:
        return ["Form 6", "Form 8", "application status"]
    names = prompt["options"] if prompt["type"] in ("select", "multi") else [i["label"] for i in prompt["items"] or []]
    return [n for n in names if n][:50]


# ---------------------------------------------------------------- transcript -> value
YES = {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "continue", "done", "proceed", "next", "correct", "right", "fine",
       "haan", "han", "ha", "theek", "sahi", "avunu", "sare"}
SKIP = {"skip", "none", "no", "nothing", "nope", "nahi", "leave", "kaadu"}
CHANGE = {"change", "edit", "fix", "modify", "update", "wrong", "redo", "replace", "incorrect"}
FILLER = {"the", "a", "an", "my", "to", "it", "is", "that", "this", "please", "i", "want", "would", "like", "need", "one", "of"}
DIGITS = {
    "zero": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9"
}
MONTH_FORMATS = ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d %m %Y")
LEAD_IN = re.compile(r"^(?:my\b.*?\b(?:is|are)|it(?:'s| is)|this is)\s+", re.I)


def norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def pick(said, options):
    """The option the person meant, or None. Exact, then 'option inside what was said', then 'what was said inside one
    option', then difflib, then shared words (so 'first name' finds 'First and middle name')."""
    s = norm(said)
    names = [norm(o) for o in options]
    if not s:
        return None
    if s in names:
        return options[names.index(s)]
    inside = [n for n in names if n and f" {n} " in f" {s} "]
    if inside:
        return options[names.index(max(inside, key=len))]
    holds = [n for n in names if f" {s} " in f" {n} "]
    if len(holds) == 1:
        return options[names.index(holds[0])]
    close = difflib.get_close_matches(s, names, n=2, cutoff=0.75)
    if close and (len(close) == 1 or difflib.SequenceMatcher(None, s, close[0]).ratio() - difflib.SequenceMatcher(None, s, close[1]).ratio() > 0.08):
        return options[names.index(close[0])]
    words = set(s.split()) - FILLER
    if words:
        score = [len(words & set(n.split())) / len(words) for n in names]
        best = max(score)
        if best >= 0.6 and score.count(best) == 1:
            return options[score.index(best)]
    return None


def compact(said):
    """'9 8 seven six' -> '987 6' without spaces: spoken digits (words or numerals) and letters joined together."""
    return "".join(DIGITS.get(w, w) for w in norm(said).split())


def parse_date(said):
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", said.lower())
    s = re.sub(r"\bof\b|,", " ", re.sub(r"[-/.]", " ", s))
    s = re.sub(r"\s+", " ", s).strip()
    if s in ("today", "aaj"):
        return date.today().isoformat()
    for fmt in MONTH_FORMATS:
        try:
            d = datetime.strptime(s, fmt).date()
        except ValueError:
            continue
        if 1900 <= d.year <= date.today().year + 1:
            return d.isoformat()
    return None


def parse_month_year(said):
    s = re.sub(r"[-/.,]", " ", said.lower())
    for fmt in ("%B %Y", "%b %Y", "%m %Y"):
        try:
            return datetime.strptime(re.sub(r"\s+", " ", s).strip(), fmt).strftime("%m-%Y")
        except ValueError:
            continue
    return None


def parse_email(said):
    s = re.sub(r"\s+(?:at the rate(?: of)?|at)\s+", "@", said.strip().lower())
    s = re.sub(r"\s+dot\s+", ".", s)
    s = s.replace(" ", "")
    return s if re.fullmatch(r"[^@]+@[^@]+\.[^@]+", s) else None


def interpret(p, said):
    """-> (value, problem). problem is None when the value is usable (value may be None: an optional question skipped),
    otherwise a key of PHRASES to speak. Pattern checks are left to Run.submit (it also knows the field's hint)."""
    kind, field, text = p["type"], p["field"], said.strip()
    words = norm(text).split()
    if not words:
        return None, "again"
    if kind == "review":
        return _interpret_review(p["items"], words)
    if p["optional"] and set(words) & SKIP and len(words) <= 3:
        return None, None
    if kind == "ok":
        return (True, None) if set(words) & YES else (None, "again")
    if kind == "select":
        choice = pick(text, p["options"])
        return (choice, None) if choice else (None, "nomatch")
    if kind == "multi":
        parts = [x for x in re.split(r"\band\b|\bplus\b|\baur\b|\bmariyu\b|,", text, flags=re.I) if x.strip()]
        chosen = []
        for part in parts:
            choice = pick(part, p["options"])
            if choice and choice not in chosen:
                chosen.append(choice)
        return (chosen, None) if chosen else (None, "nomatch")
    if kind == "date":
        value = parse_date(text)
        return (value, None) if value else (None, "date")
    if field == "resident_since":
        value = parse_month_year(text)
        return (value, None) if value else (None, "again")
    if field == "email_id" or (field == "login_id" and re.search(r"@|\bat\b", text.lower())):
        value = parse_email(text)
        return (value, None) if value else (None, "again")
    if kind == "tel" or p["pattern"] or field == "login_id":
        value = compact(text)
        if kind == "tel" or (field == "login_id" and value.isdigit()):
            value = re.sub(r"\D", "", value)
        elif "epic" in field or field == "login_id":
            value = value.upper()
        return (value, None) if value else (None, "again")
    value = LEAD_IN.sub("", text).strip(" .,!?")
    if not value:
        return None, "again"
    return (value.title() if value.islower() else value), None


def _interpret_review(items, words):
    verbs = set(words) & CHANGE
    rest = [w for w in words if w not in CHANGE and w not in FILLER and w != "correct"]
    if not verbs and (set(words) & YES):
        return "continue", None
    if not rest:
        return None, "which"
    labels = [i["label"] for i in items]
    if len(rest) == 1 and compact(rest[0]).isdigit():
        index = int(compact(rest[0])) - 1
    else:
        label = pick(" ".join(rest), labels)
        index = labels.index(label) if label else -1
    if not 0 <= index < len(items):
        return None, "which"
    return (str(index), None) if items[index]["edit"] else (None, "cant_edit")


def wants_repeat(said):
    return bool(re.search(r"\b(repeat|again|say that again|dohrao)\b", said.lower())) and len(said.split()) <= 4


# ---------------------------------------------------------------- first question: which workflow?
def route(said):
    """'form6' | 'form8' | 'status' | None (anything else is not supported)."""
    s = norm(said)
    if re.search(r"\b(status|track|tracking)\b", s):
        return "status"
    other = re.search(r"\bform (?!6\b|8\b|six\b|eight\b)\w+|\b(delet\w+|object\w+|overseas|nri|postal|proxy)\b", s)
    if other:
        return None
    if re.search(r"\bform (8|eight)\b|\b(correct\w*|shift\w*|chang\w+|transfer|update\w*|replace\w*)\b", s):
        return "form8"
    if re.search(r"\bform (6|six)\b|\b(new voter|regist\w+|enrol\w*|new (card|epic|voter)|first time)\b", s):
        return "form6"
    return None

def confirm(said, lang):
    """Return True for a clear yes, False for a clear no, and None if unclear."""
    s = norm(said)

    yes = {
        "yes", "yeah", "yep", "yup", "correct", "right",
        "haan", "han", "haa", "ji haan", "theek hai", "sahi hai",
        "avunu", "avunandi", "sare", "sari"
    }
    no = {
        "no", "nope", "nah", "nahi", "nahin", "galat",
        "kaadu", "kadu", "vaddu"
    }

    if s in yes:
        return True
    if s in no:
        return False
    return None


def confirmation(p, value, lang):
    """Compose a readback. Identifiers are spoken character by character."""
    if value is None:
        shown = phrase("skip", lang)
    elif isinstance(value, list):
        shown = ", ".join(str(x) for x in value)
    else:
        shown = str(value)

        field = p["field"]
        identifier = (
            field in KEY_FIELDS
            or "reference" in field
            or "epic" in field
            or field.endswith("_number")
            or field.endswith("_id")
            or p["type"] == "tel"
        )

        if identifier:
            shown = " ".join(shown)

    prompts = {
        "en": f"I heard: {shown}. Is that correct? Say yes or no.",
        "hi": f"मैंने सुना: {shown}। क्या यह सही है? हाँ या नहीं कहें।",
        "te": f"నేను విన్నది: {shown}. ఇది సరైనదేనా? అవును లేదా కాదు అని చెప్పండి."
    }
    return prompts[lang]


def route_confirmation(key, lang):
    titles = {
        "form6": {"en": "Form 6", "hi": "फ़ॉर्म 6", "te": "ఫారం 6"},
        "form8": {"en": "Form 8", "hi": "फ़ॉर्म 8", "te": "ఫారం 8"},
        "status": {
            "en": "application status",
            "hi": "आवेदन की स्थिति",
            "te": "దరఖాస్తు స్థితి"
        }
    }
    title = titles[key][lang]
    prompts = {
        "en": f"You want to open {title}. Is that correct? Say yes or no.",
        "hi": f"आप {title} खोलना चाहते हैं। क्या यह सही है? हाँ या नहीं कहें।",
        "te": f"మీరు {title} తెరవాలనుకుంటున్నారు. ఇది సరైనదేనా? అవును లేదా కాదు అని చెప్పండి."
    }
    return prompts[lang]


def validate(p, value):
    """Check a parsed answer against the prompt's expected format before confirmation."""
    if value is None:
        return None

    if isinstance(value, list):
        return None if value else "invalid"

    if isinstance(value, str):
        value = value.strip().strip(" ,.;:")
        if not value:
            return "invalid"

        pattern = p.get("pattern")
        if pattern:
            try:
                if not re.fullmatch(pattern, value):
                    return "invalid"
            except re.error:
                return "invalid"

        if p["type"] == "tel" and not value.isdigit():
            return "invalid"

    return None