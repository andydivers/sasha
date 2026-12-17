"""High-level voice helpers shared by handlers and background loops.

Voice output is powered by Cartesia (app.cartesia_client):
- voice replies to voice messages
- reminders spoken aloud
- audio version of the daily digest
- per-user chosen voice or a cloned ("my voice") voice
"""

from __future__ import annotations

import logging
import re
import unicodedata

from aiogram import Bot, types

from app import cartesia_client as cartesia
from app.database import get_user_pref, set_user_pref

logger = logging.getLogger(__name__)

MAX_SPEECH_CHARS = 600

PREF_VOICE_ENABLED = "voice_enabled"          # master switch: voice replies + voice reminders
PREF_AUDIO_DIGEST = "audio_digest_enabled"    # spoken version of the daily digest
PREF_VOICE_ID = "voice_id"                    # chosen curated voice
PREF_CLONED_VOICE_ID = "cloned_voice_id"      # user's instant voice clone

_SUPPORTED_LANGS = {
    "en", "ru", "es", "fr", "de", "pt", "zh", "ar", "hi", "ja", "ko", "it",
    "nl", "pl", "tr", "uk", "id", "th", "vi", "sv", "cs", "da", "fi", "el",
    "he", "hu", "no", "ro", "sk", "bg", "hr", "ms", "ta", "te", "bn", "gu",
    "kn", "ml", "mr", "pa", "or", "ur", "tl", "ka",
}


def cartesia_lang(lang: str) -> str:
    code = (lang or "en").lower().split("-")[0]
    return code if code in _SUPPORTED_LANGS else "en"


# ─── Preferences ─────────────────────────────────────────────────────


async def is_voice_enabled(user_id: int) -> bool:
    """Master switch: reply with voice to voice messages + voice reminders."""
    val = await get_user_pref(user_id, PREF_VOICE_ENABLED, True)
    return bool(val)


async def set_voice_enabled(user_id: int, enabled: bool):
    await set_user_pref(user_id, PREF_VOICE_ENABLED, bool(enabled))


async def is_audio_digest_enabled(user_id: int) -> bool:
    val = await get_user_pref(user_id, PREF_AUDIO_DIGEST, True)
    return bool(val)


async def set_audio_digest_enabled(user_id: int, enabled: bool):
    await set_user_pref(user_id, PREF_AUDIO_DIGEST, bool(enabled))


async def get_chosen_voice_id(user_id: int, lang: str) -> str:
    chosen = await get_user_pref(user_id, PREF_VOICE_ID, None)
    if chosen:
        return str(chosen)
    return cartesia.default_voice_id(lang)


async def set_chosen_voice_id(user_id: int, voice_id: str):
    await set_user_pref(user_id, PREF_VOICE_ID, voice_id)


async def get_cloned_voice_id(user_id: int) -> str | None:
    val = await get_user_pref(user_id, PREF_CLONED_VOICE_ID, None)
    return str(val) if val else None


async def set_cloned_voice_id(user_id: int, voice_id: str | None):
    await set_user_pref(user_id, PREF_CLONED_VOICE_ID, voice_id or None)


async def get_effective_voice_id(user_id: int, lang: str) -> str:
    """Cloned voice wins; otherwise the chosen curated voice or the language default."""
    cloned = await get_cloned_voice_id(user_id)
    if cloned:
        return cloned
    return await get_chosen_voice_id(user_id, lang)


# ─── Speech text helpers ─────────────────────────────────────────────

_SPEECH_CURRENCY = {
    "ru": {
        "THB": "бат", "RUB": "рублей", "USD": "долларов", "EUR": "евро",
        "VND": "донгов", "GBP": "фунтов", "KZT": "тенге", "UAH": "гривен",
        "TRY": "лир", "CNY": "юаней", "JPY": "иен", "INR": "рупий",
        "AED": "дирхамов", "KRW": "вон", "SGD": "сингапурских долларов",
    },
    "en": {
        "THB": "baht", "RUB": "rubles", "USD": "dollars", "EUR": "euros",
        "VND": "dong", "GBP": "pounds", "KZT": "tenge", "UAH": "hryvnia",
        "TRY": "lira", "CNY": "yuan", "JPY": "yen", "INR": "rupees",
        "AED": "dirhams", "KRW": "won", "SGD": "Singapore dollars",
    },
}

_NOISE_CHARS = set("☐✓✔•·▪●○→←↑↓★☆■□◆◇")


def spoken_currency(code: str, lang: str) -> str:
    code = (code or "").upper()
    table = _SPEECH_CURRENCY.get("ru" if lang == "ru" else "en", _SPEECH_CURRENCY["en"])
    if code in table:
        return table[code]
    return code.lower()


def spoken_amount(amount: str, currency: str, lang: str) -> str:
    """'80' + 'THB' -> '80 бат' (ru) / '80 baht' (en)."""
    num = str(amount or "").replace(" ", "")
    word = spoken_currency(currency, lang) if currency else ""
    return f"{num} {word}".strip()


def _is_noise(ch: str) -> bool:
    if ch in _NOISE_CHARS:
        return True
    cat = unicodedata.category(ch)
    return cat in ("So", "Sk", "Cs", "Cf", "Co", "Cn")


def speakable(text: str) -> str:
    """Turn a formatted bot reply into clean text for TTS."""
    if not text:
        return ""
    s = re.sub(r"<[^>]+>", " ", text)
    s = re.sub(r"https?://\S+", " ", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = "".join(" " if _is_noise(c) else c for c in s)
    s = s.replace("—", ",").replace("–", ",").replace("₽", " рублей").replace("฿", " бат")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*\n+\s*", ". ", s)
    s = re.sub(r"\.(\s*\.)+", ".", s)
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    s = s.strip(" .,:;-\n")
    s = re.sub(r"\s+", " ", s)
    if len(s) > MAX_SPEECH_CHARS:
        cut = s[:MAX_SPEECH_CHARS]
        cut = cut[: cut.rfind(" ")] if " " in cut else cut
        s = cut + "…"
    return s


def saved_items_speech(items: list, lang: str) -> str:
    """Speakable confirmation for saved expenses/income.

    items: list of (description, amount, currency) or
           (description, amount, currency, kind).
    """
    ru = lang == "ru"
    parts = []
    for it in items[:6]:
        desc = str(it[0] or "").strip()
        amt = str(it[1] or "").strip()
        cur = str(it[2] or "").strip()
        kind = it[3] if len(it) > 3 else "expense"
        money = spoken_amount(amt, cur, lang)
        piece = f"{desc}, {money}" if desc else money
        if kind == "income":
            piece = (f"доход {piece}" if ru else f"income {piece}")
        parts.append(piece)
    if not parts:
        return ""
    phrase = "; ".join(p for p in parts if p)
    return ("Записал: " + phrase) if ru else ("Logged: " + phrase)


# ─── Sending voice ───────────────────────────────────────────────────


async def send_voice(
    bot: Bot,
    chat_id: int,
    speech: str,
    lang: str,
    user_id: int,
    voice_id: str | None = None,
    reply_to: int | None = None,
) -> bool:
    """Synthesize speech and send it as a Telegram voice message.

    Falls back to an audio file when ffmpeg/OGG conversion is unavailable.
    Returns True when audio was sent.
    """
    if not cartesia.is_ready():
        return False
    text = speakable(speech)
    if not text:
        return False
    try:
        if not voice_id:
            voice_id = await get_effective_voice_id(user_id, lang)
        audio, kind = await cartesia.synthesize_voice(text, voice_id, cartesia_lang(lang))
        if not audio:
            return False
        if kind == "ogg":
            await bot.send_voice(
                chat_id=chat_id,
                voice=types.BufferedInputFile(audio, filename="sasha.ogg"),
                reply_to_message_id=reply_to,
            )
        else:
            await bot.send_audio(
                chat_id=chat_id,
                audio=types.BufferedInputFile(audio, filename="sasha.mp3"),
                reply_to_message_id=reply_to,
            )
        return True
    except Exception as e:
        logger.warning("send_voice failed for user %s: %s", user_id, e)
        return False
