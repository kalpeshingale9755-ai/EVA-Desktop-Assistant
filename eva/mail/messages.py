"""Every line EVA says by herself about email, in English, Hindi and Hinglish.
Hindi/Hinglish use feminine grammar for EVA, like eva/proactive/messages.py. Change wording here only."""
from __future__ import annotations

from eva.proactive.messages import lang_key


def important(name: str, summary: str, needs_reply: bool, lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        tail = " लगता है इसका जवाब देना है।" if needs_reply else ""
        return f"{name} की ओर से ज़रूरी ईमेल आया है। {summary}{tail}"
    if lang == "hinglish":
        tail = " Isme reply chahiye lagta hai." if needs_reply else ""
        return f"{name} ki taraf se important email aaya hai. {summary}{tail}"
    tail = " It looks like it needs a reply." if needs_reply else ""
    return f"Important email from {name}. {summary}{tail}"


def personal(name: str, subject: str, lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        return f"{name} का नया ईमेल आया है: {subject}।"
    if lang == "hinglish":
        return f"{name} ka naya email aaya hai: {subject}."
    return f"New email from {name}: {subject}."


def overflow(count: int, lang: str) -> str:
    lang = lang_key(lang)
    if lang == "hindi":
        return f"{count} और नए ईमेल आए हैं। ईमेल चेक करने को कहिए।"
    if lang == "hinglish":
        return f"{count} aur naye email aaye hain. Email check karne ko bolo."
    return f"{count} more new emails arrived. Ask me to check your email."
