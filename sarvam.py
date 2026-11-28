"""Sarvam AI client: speech-to-text, text-to-speech and chat. Optional: without SARVAM_API_KEY the app
uses the browser's own speech features. Run `python sarvam.py` to check your key against the real API."""
import base64
import os
import sys

import requests

KEY = os.environ.get("SARVAM_API_KEY", "").strip()
BASE = os.environ.get("SARVAM_BASE_URL", "https://api.sarvam.ai").rstrip("/")
STT_MODEL = os.environ.get("SARVAM_STT_MODEL", "saaras:v4")
TTS_MODEL = os.environ.get("SARVAM_TTS_MODEL", "bulbul:v3")
TTS_SPEAKER = os.environ.get("SARVAM_TTS_SPEAKER", "")  # empty: the model's default voice
CHAT_MODEL = os.environ.get("SARVAM_CHAT_MODEL", "sarvam-105b-conversations")
USE_LLM = os.environ.get("SARVAM_LLM", "1") == "1"
SPEAK_PERSONAL = os.environ.get("SARVAM_SPEAK_PERSONAL", "1") == "1"  # 0: read answers back on the device
LANGS = {"en": "en-IN", "hi": "hi-IN", "te": "te-IN", "ta": "ta-IN"}


def enabled():
    return bool(KEY)


def _post(path, timeout, **kw):
    reply = requests.post(BASE + path, headers={"api-subscription-key": KEY}, timeout=timeout, **kw)
    reply.raise_for_status()
    return reply.json()


def transcribe(audio, mime, lang, mode="transcribe", keyterms=()):
    """Up to 30 seconds of audio. The API gives no confidence score, so callers must read values back."""
    extension = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/wav": "wav", "audio/mpeg": "mp3"}[mime]
    data = [("model", STT_MODEL), ("mode", mode), ("language_code", LANGS[lang])]
    data += [("keyterms", term[:64]) for term in list(keyterms)[:50]]
    out = _post("/speech-to-text", 25, data=data, files={"file": ("speech." + extension, audio, mime)})
    return (out.get("transcript") or "").strip()


def speak(text, lang):
    """MP3 bytes."""
    body = {"text": text[:2500], "language_code": LANGS[lang], "model": TTS_MODEL, "output_audio_codec": "mp3",
            "speech_sample_rate": 24000, "pace": 0.9}
    if TTS_SPEAKER:
        body["speaker"] = TTS_SPEAKER
    return base64.b64decode(_post("/text-to-speech", 20, json=body)["audios"][0])


def extract(instruction, said):
    """Pull one value out of a spoken sentence. The caller validates the result; never pass IDs or OTPs."""
    body = {"model": CHAT_MODEL, "temperature": 0, "max_tokens": 120, "messages": [
        {"role": "system", "content": instruction + " Reply with the value only, no other words. If it is not there, reply NONE."},
        {"role": "user", "content": said}]}
    answer = (_post("/v1/chat/completions", 12, json=body)["choices"][0]["message"]["content"] or "").strip().strip('"\'.')
    return None if not answer or answer.upper() == "NONE" or len(answer) > 300 else answer


def self_test():
    if not KEY:
        sys.exit("Set SARVAM_API_KEY first.")
    samples = {"en": "I need a new voter card.", "hi": "मुझे नया वोटर कार्ड चाहिए।",
               "te": "నాకు కొత్త ఓటరు కార్డు కావాలి.", "ta": "எனக்கு புதிய வாக்காளர் அட்டை வேண்டும்."}
    failed = False
    for lang, phrase in samples.items():
        try:
            audio = speak(phrase, lang)
            print(f"[{lang}] text-to-speech ok ({len(audio)} bytes); speech-to-text heard: {transcribe(audio, 'audio/mpeg', lang)}")
        except Exception as exc:
            failed = True
            body = getattr(getattr(exc, "response", None), "text", "")
            print(f"[{lang}] FAILED: {type(exc).__name__} {exc} {body[:300]}")
    try:
        print("chat ok:", extract("Extract the person's name in English letters.", "mera naam Lakshmi Devi hai"))
    except Exception as exc:
        failed = True
        print("chat FAILED:", type(exc).__name__, exc, getattr(getattr(exc, "response", None), "text", "")[:300])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    self_test()
