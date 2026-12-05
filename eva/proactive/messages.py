"""Every line EVA says by herself, in English, Hindi and Hinglish. No LLM needed.

Hindi/Hinglish use feminine grammar for EVA ("main yaad dilaungi").
Change wording here only.
"""
from __future__ import annotations

from typing import Callable, Dict

LANGS = ("english", "hindi", "hinglish")


def lang_key(language) -> str:
    key = str(getattr(language, "value", language) or "english").lower()
    return key if key in LANGS else "english"


def all_langs(fn: Callable[[str], str]) -> Dict[str, str]:
    return {lang: fn(lang) for lang in LANGS}


# ---------------------------------------------------------------- durations
def _unit(n: int, kind: str, lang: str) -> str:
    if lang == "hindi":
        word = {"hour": "घंटा" if n == 1 else "घंटे", "minute": "मिनट", "second": "सेकंड"}[kind]
    elif lang == "hinglish":
        word = {"hour": "ghanta" if n == 1 else "ghante", "minute": "minute", "second": "second"}[kind]
    else:
        word = kind if n == 1 else kind + "s"
    return f"{n} {word}"


def duration_label(seconds: float, lang: str) -> str:
    lang = lang_key(lang)
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(_unit(hours, "hour", lang))
    if minutes:
        parts.append(_unit(minutes, "minute", lang))
    if secs and not hours:
        parts.append(_unit(secs, "second", lang))
    return " ".join(parts) or _unit(0, "second", lang)


def when_phrase(absolute: bool, delay_seconds: float, clock_label: str, lang: str) -> str:
    lang = lang_key(lang)
    if absolute:
        return {"hindi": f"{clock_label} पर", "hinglish": f"{clock_label} par"}.get(lang, f"at {clock_label}")
    dur = duration_label(delay_seconds, lang)
    return {"hindi": f"{dur} बाद", "hinglish": f"{dur} baad"}.get(lang, f"in {dur}")


# ---------------------------------------------------------------- battery
def battery_low(pct: int, lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        return f"बैटरी {pct} प्रतिशत है। कृपया चार्जर लगा दीजिए।"
    if lang == "hinglish":
        return f"Battery {pct} percent hai. Please charger laga do."
    return f"Battery is at {pct} percent. Please plug in the charger."


def battery_critical(pct: int, lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        return f"बैटरी बहुत कम है, {pct} प्रतिशत। अभी चार्जर लगाइए।"
    if lang == "hinglish":
        return f"Battery bahut low hai, {pct} percent. Abhi charger laga do."
    return f"Battery is very low, {pct} percent. Plug in the charger now."


# ---------------------------------------------------------------- reminders and timers
def reminder_due(text: str, late: bool, lang: str) -> str:
    lang = lang_key(lang)
    text = (text or "").strip()
    if lang == "hindi":
        head = "पहले का रिमाइंडर" if late else "रिमाइंडर"
        return f"{head}: {text}।" if text else f"{head}।"
    if lang == "hinglish":
        head = "Pehle ka reminder" if late else "Reminder"
        return f"{head}: {text}." if text else f"{head}."
    head = "Earlier reminder" if late else "Reminder"
    return f"{head}: {text}." if text else ("This is the reminder you asked for." if not late else "Earlier reminder.")


def timer_done(length_seconds: float, lang: str) -> str:
    lang = lang_key(lang)
    label = duration_label(length_seconds, lang)
    if lang == "hindi":
        return f"आपका {label} का टाइमर पूरा हो गया।"
    if lang == "hinglish":
        return f"Aapka {label} ka timer khatam ho gaya."
    return f"Your {label} timer is done."


def reminder_set(text: str, when: str, lang: str) -> str:
    lang = lang_key(lang)
    text = (text or "").strip()
    if lang == "hindi":
        return f"ठीक है, मैं आपको {when} याद दिलाऊँगी" + (f": {text}।" if text else "।")
    if lang == "hinglish":
        return f"Theek hai, main aapko {when} yaad dilaungi" + (f": {text}." if text else ".")
    return f"Okay, I'll remind you {when}" + (f": {text}." if text else ".")


def timer_set(length_seconds: float, lang: str) -> str:
    lang = lang_key(lang)
    label = duration_label(length_seconds, lang)
    if lang == "hindi":
        return f"{label} का टाइमर लगा दिया।"
    if lang == "hinglish":
        return f"{label} ka timer laga diya."
    return f"Timer set for {label}."


def reminder_too_far(lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        return "मैं सिर्फ़ एक हफ़्ते तक का रिमाइंडर लगा सकती हूँ।"
    if lang == "hinglish":
        return "Main sirf ek hafte tak ka reminder laga sakti hoon."
    return "I can only set reminders up to one week ahead."


def reminder_failed(lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        return "मैं रिमाइंडर सेव नहीं कर पाई।"
    if lang == "hinglish":
        return "Main reminder save nahi kar payi."
    return "I could not save that reminder."


def reminders_cancelled(count: int, lang: str) -> str:
    lang = lang_key(lang)
    if count == 0:
        return {"hindi": "कोई रिमाइंडर नहीं मिला।", "hinglish": "Koi reminder nahi mila."}.get(
            lang, "You have no reminders to cancel.")
    if lang == "hindi":
        return f"{count} रिमाइंडर हटा दिए।"
    if lang == "hinglish":
        return f"{count} reminder hata diye."
    return f"Cancelled {count} reminder{'s' if count != 1 else ''}."


# ---------------------------------------------------------------- do not disturb
def dnd_on(seconds: float, lang: str) -> str:
    lang = lang_key(lang)
    label = duration_label(seconds, lang)
    if lang == "hindi":
        return f"ठीक है, मैं {label} तक आपको परेशान नहीं करूँगी।"
    if lang == "hinglish":
        return f"Theek hai, main {label} tak aapko disturb nahi karungi."
    return f"Okay, I won't disturb you for {label}."


def dnd_off(lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        return "ठीक है, अब मैं पहले की तरह बताऊँगी।"
    if lang == "hinglish":
        return "Theek hai, ab main pehle ki tarah bataungi."
    return "Okay, I'm back to normal."


# ---------------------------------------------------------------- background task news
def task_done(text: str, lang: str) -> str:
    lang = lang_key(lang)
    text = (text or "").strip()
    if lang == "hindi":
        return "काम हो गया। " + text
    if lang == "hinglish":
        return "Kaam ho gaya. " + text
    return "All done. " + text


def task_failed(text: str, lang: str) -> str:
    lang = lang_key(lang)
    text = (text or "").strip()
    if lang == "hindi":
        return "यह काम नहीं हो पाया। " + text
    if lang == "hinglish":
        return "Yeh kaam nahi ho paya. " + text
    return "That did not work. " + text
