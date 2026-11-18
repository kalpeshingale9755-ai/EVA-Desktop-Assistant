"""Stage 6c - site search capability.

Fixes: "search marathi songs on youtube" used to become a Google search.
Now EVA opens the search page *inside* the named site.

Pure python, standard library only. No LLM needed, so it is fast and
deterministic (EVA rule: local deterministic actions before LLM).

Two public things:
    parse_site_search(text)  -> (site_key, query) or None
    run_site_search(site_key, query, opener=webbrowser.open) -> dict
"""
from __future__ import annotations

import re
import webbrowser
from urllib.parse import quote_plus

# site_key -> (url template, display name). {q} is the url-encoded query.
SITES = {
    "youtube": ("https://www.youtube.com/results?search_query={q}", "YouTube"),
    "youtube_music": ("https://music.youtube.com/search?q={q}", "YouTube Music"),
    "maps": ("https://www.google.com/maps/search/?api=1&query={q}", "Google Maps"),
    "google_images": ("https://www.google.com/search?tbm=isch&q={q}", "Google Images"),
    "amazon": ("https://www.amazon.in/s?k={q}", "Amazon"),
    "flipkart": ("https://www.flipkart.com/search?q={q}", "Flipkart"),
    "wikipedia": ("https://en.wikipedia.org/w/index.php?search={q}", "Wikipedia"),
    "spotify": ("https://open.spotify.com/search/{q}", "Spotify"),
    "jiosaavn": ("https://www.jiosaavn.com/search/{q}", "JioSaavn"),
    "github": ("https://github.com/search?q={q}", "GitHub"),
    "stackoverflow": ("https://stackoverflow.com/search?q={q}", "Stack Overflow"),
    "reddit": ("https://www.reddit.com/search/?q={q}", "Reddit"),
}

# Spoken names (English, Hinglish, Hindi script) -> site_key.
# Longer phrases are matched first, so "youtube music" wins over "youtube".
SITE_ALIASES = {
    "youtube music": "youtube_music", "yt music": "youtube_music",
    "यूट्यूब म्यूजिक": "youtube_music",
    "youtube": "youtube", "you tube": "youtube", "yt": "youtube",
    "यूट्यूब": "youtube", "यू ट्यूब": "youtube", "यूट्यब": "youtube",
    "google maps": "maps", "maps": "maps", "map": "maps",
    "गूगल मैप्स": "maps", "गूगल मैप": "maps", "मैप्स": "maps", "मैप": "maps",
    "google images": "google_images", "गूगल इमेजेस": "google_images",
    "amazon": "amazon", "अमेज़न": "amazon", "अमेजन": "amazon",
    "flipkart": "flipkart", "फ्लिपकार्ट": "flipkart",
    "wikipedia": "wikipedia", "wiki": "wikipedia",
    "विकिपीडिया": "wikipedia", "विकी": "wikipedia",
    "spotify": "spotify", "स्पॉटिफाई": "spotify", "स्पोटिफाई": "spotify",
    "jiosaavn": "jiosaavn", "jio saavn": "jiosaavn", "saavn": "jiosaavn",
    "जियोसावन": "jiosaavn", "सावन": "jiosaavn",
    "github": "github", "गिटहब": "github", "गिथब": "github",
    "stack overflow": "stackoverflow", "stackoverflow": "stackoverflow",
    "स्टैक ओवरफ्लो": "stackoverflow",
    "reddit": "reddit", "रेडिट": "reddit",
}

# Words that say "search / play / show".  A command needs one of these.
SEARCH_VERBS = [
    "search for", "search", "look up", "lookup", "find", "play", "show me", "show",
    "सर्च करो", "सर्च कर", "सर्च", "खोजो", "खोज", "ढूंढो", "ढूंढ", "ढूँढो", "ढूँढ",
    "चलाओ", "चला", "बजाओ", "बजा", "लगाओ", "दिखाओ", "दिखा",
    "dhundo", "dhoondo", "dhundh", "khojo", "khoj", "chalao", "chala", "bajao",
    "lagao", "dikhao", "search karo", "search kar",
]

# Filler words dropped from the query. Hindi "pe/par/mein/ka/ke/ki" are glue words.
FILLERS = {
    "on", "in", "at", "for", "from", "please", "pls", "eva", "hey", "the",
    "me", "mujhe", "karo", "kar", "do", "de", "dena", "to", "ko",
    "pe", "par", "per", "mein", "me.", "ka", "ke", "ki",
    "पर", "पे", "में", "मैं", "का", "के", "की", "को", "करो", "कर", "दो", "दे",
    "मुझे", "ईवा", "इवा", "प्लीज", "प्लीज़", "से", "और", "तो",
}

_PUNCT = re.compile(r"[\.,!?;:\"'।()\[\]{}]")


def _normalize(text: str) -> str:
    text = _PUNCT.sub(" ", text.lower())
    return " " + " ".join(text.split()) + " "


def _strip_phrases(padded: str, phrases: list[str]) -> tuple[str, bool]:
    """Remove whole-word phrases (longest first). Returns (text, found_any)."""
    found = False
    for p in sorted(phrases, key=len, reverse=True):
        needle = f" {p} "
        while needle in padded:
            padded = padded.replace(needle, " ", 1)
            found = True
            padded = " " + padded.strip() + " "
    return padded, found


def parse_site_search(text: str):
    """Return (site_key, query) if `text` asks to search inside a known site.

    Needs BOTH a site name and a search word, and a non-empty query.
    "open youtube" -> None (that is open_url's job).
    "youtube par marathi gaane khojo" -> ("youtube", "marathi gaane")
    """
    if not text or not text.strip():
        return None
    padded = _normalize(text)

    # 1) find the site (longest alias first)
    site_key = None
    for alias in sorted(SITE_ALIASES, key=len, reverse=True):
        if f" {alias} " in padded:
            site_key = SITE_ALIASES[alias]
            padded, _ = _strip_phrases(padded, [alias])
            break
    if site_key is None:
        return None

    # 2) need a search verb
    padded, has_verb = _strip_phrases(padded, SEARCH_VERBS)
    if not has_verb:
        return None

    # 3) drop filler words, keep the real query
    words = [w for w in padded.split() if w not in FILLERS]
    query = " ".join(words).strip()
    if not query:
        return None
    return site_key, query


def build_url(site_key: str, query: str) -> str:
    template, _ = SITES[site_key]
    return template.format(q=quote_plus(query.strip()))


def run_site_search(site_key: str, query: str, opener=webbrowser.open) -> dict:
    """Open the in-site search page. Returns a plain dict the Core can map to
    its TaskOutcome (SUCCESS / FAILED)."""
    if site_key not in SITES:
        return {"outcome": "FAILED", "message": f"Unknown site: {site_key}", "url": None}
    query = (query or "").strip()
    if not query:
        return {"outcome": "FAILED", "message": "Nothing to search for.", "url": None}
    url = build_url(site_key, query)
    name = SITES[site_key][1]
    try:
        ok = opener(url)
    except Exception as exc:  # browser missing, etc.
        return {"outcome": "FAILED", "message": f"Could not open {name}: {exc}", "url": url}
    if ok is False:
        return {"outcome": "FAILED", "message": f"Browser did not open {name}.", "url": url}
    return {"outcome": "SUCCESS", "message": f"Searching {name} for {query}.", "url": url,
            "site": site_key, "query": query}


# Text the Planner prompt can include so the LLM knows these sites exist.
def site_list_for_prompt() -> str:
    return ", ".join(f"{k} ({v[1]})" for k, v in SITES.items())


from typing import Callable, Optional
from eva.common.types import TaskOutcome
from eva.core.capability import Capability, CapabilityResult, Risk
from eva.understanding.request import RequestObject


class SiteSearchCapability(Capability):
    name = "site_search"
    description = "Search inside a specific website (YouTube, Amazon, Maps, etc.)"
    risk = Risk.LOW
    timeout_s = 10.0

    def __init__(self, opener: Optional[Callable[[str], bool]] = None) -> None:
        self._opener = opener

    def match(self, request: RequestObject) -> dict | None:
        hit = parse_site_search(request.clean_text)
        if hit:
            site, query = hit
            return {"site": site, "query": query}
        return None

    def execute(self, args: dict) -> CapabilityResult:
        opener = self._opener or webbrowser.open
        res = run_site_search(args.get("site", ""), args.get("query", ""), opener=opener)
        outcome = TaskOutcome.SUCCESS if res.get("outcome") == "SUCCESS" else TaskOutcome.FAILED
        return CapabilityResult(
            outcome,
            res.get("message", ""),
            {"url": res.get("url"), "site": res.get("site"), "query": res.get("query")},
        )

