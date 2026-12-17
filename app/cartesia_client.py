"""Cartesia voice layer for Sasha.

- Sonic 3.6 text-to-speech (streaming bytes -> MP3)
- Instant voice cloning (10-60s clip -> private voice id)
- MP3 -> OGG/OPUS conversion for Telegram voice messages (ffmpeg)

Docs: https://docs.cartesia.ai
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import tempfile

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://api.cartesia.ai"
API_VERSION = "2026-08-14"
MODEL_ID = "sonic-3.6"

_api_key: str = ""
_ready: bool = False
_ffmpeg_exe: str | None = None

# Curated voices for the bot languages. Russian voices are native ru;
# other languages use Sonic 3.6 multilingual voices from the Cartesia library.
VOICES: dict[str, list[dict]] = {
    "ru": [
        {"id": "1e4176b1-3db9-44d6-a601-4fe68b041942", "name": "Sergei",
         "label_ru": "Сергей — надёжный мужской", "label_en": "Sergei — reliable male"},
        {"id": "064b17af-d36b-4bfb-b003-be07dba1b649", "name": "Tatiana",
         "label_ru": "Татьяна — дружелюбный", "label_en": "Tatiana — friendly female"},
        {"id": "25b7aaa6-1670-42dc-b791-419322400803", "name": "Daria",
         "label_ru": "Дарья — уверенный", "label_en": "Daria — confident female"},
        {"id": "069ff31a-5524-4945-a403-f746ee617507", "name": "Alexei",
         "label_ru": "Алексей — деловой", "label_en": "Alexei — polished male"},
    ],
    "default": [
        {"id": "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4", "name": "Skylar",
         "label_ru": "Skylar — тёплый женский", "label_en": "Skylar — warm female"},
        {"id": "47c38ca4-5f35-497b-b1a3-415245fb35e1", "name": "Daniel",
         "label_ru": "Daniel — спокойный мужской", "label_en": "Daniel — calm male"},
        {"id": "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc", "name": "Jacqueline",
         "label_ru": "Jacqueline — чёткий женский", "label_en": "Jacqueline — clear female"},
        {"id": "62ae83ad-4f6a-430b-af41-a9bede9286ca", "name": "Gemma",
         "label_ru": "Gemma — британский женский", "label_en": "Gemma — British female"},
        {"id": "ef191366-f52f-447a-a398-ed8c0f2943a1", "name": "Archie",
         "label_ru": "Archie — британский мужской", "label_en": "Archie — British male"},
    ],
}

# Short phrase used when a user previews a voice.
SAMPLE_TEXT = {
    "ru": "Привет! Я Саша. Буду отвечать тебе этим голосом.",
    "en": "Hi! I'm Sasha. I'll reply to you in this voice.",
    "es": "¡Hola! Soy Sasha. Te responderé con esta voz.",
    "fr": "Salut ! Je suis Sasha. Je te répondrai avec cette voix.",
    "de": "Hallo! Ich bin Sasha. Ich antworte dir mit dieser Stimme.",
    "pt": "Olá! Sou a Sasha. Vou responder com esta voz.",
    "zh": "你好！我是萨莎。我会用这个声音回复你。",
    "ja": "こんにちは！サシャです。この声で返事をします。",
    "hi": "नमस्ते! मैं साशा हूँ। मैं इस आवाज़ में जवाब दूँगी।",
    "ar": "مرحباً! أنا ساشا. سأرد عليك بهذا الصوت.",
}

_CLONE_ERROR_HINTS = (401, 402, 403)


class CartesiaError(Exception):
    """Cartesia API error with HTTP status (0 for transport errors)."""

    def __init__(self, message: str, status_code: int = 0):
        super().__init__(message)
        self.status_code = status_code


def init_cartesia(api_key: str):
    global _api_key, _ready
    _api_key = (api_key or "").strip()
    _ready = bool(_api_key)
    if _ready:
        logger.info("Cartesia voice client initialized")
    else:
        logger.info("Cartesia API key not set: voice output disabled")


def is_ready() -> bool:
    return _ready


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {_api_key}",
        "Cartesia-Version": API_VERSION,
    }


def voices_for_lang(lang: str) -> list[dict]:
    return VOICES.get(lang, VOICES["default"])


def default_voice_id(lang: str) -> str:
    return voices_for_lang(lang)[0]["id"]


def sample_text(lang: str) -> str:
    for l in (lang, "en"):
        if l in SAMPLE_TEXT:
            return SAMPLE_TEXT[l]
    return SAMPLE_TEXT["en"]


def voice_name(voice_id: str) -> str:
    for lst in VOICES.values():
        for v in lst:
            if v["id"] == voice_id:
                return v["name"]
    return ""


async def synthesize(
    text: str,
    voice_id: str,
    lang: str = "en",
    speed: float | None = None,
    emotion: str | None = None,
) -> bytes:
    """Generate MP3 audio for the text with Sonic 3.6."""
    if not _ready:
        raise CartesiaError("Cartesia is not configured")
    if not text.strip():
        raise CartesiaError("Empty transcript")
    body: dict = {
        "model_id": MODEL_ID,
        "transcript": text,
        "voice": {"mode": "id", "id": voice_id},
        "language": lang or "en",
        "output_format": {"container": "mp3", "sample_rate": 44100, "bit_rate": 128000},
    }
    gc: dict = {}
    if speed:
        gc["speed"] = max(0.6, min(1.5, float(speed)))
    if emotion:
        gc["emotion"] = emotion
    if gc:
        body["generation_config"] = gc
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{BASE_URL}/tts/bytes", headers=_headers(), json=body)
    except Exception as e:
        raise CartesiaError(f"TTS transport error: {e}")
    if resp.status_code >= 400:
        raise CartesiaError(f"TTS HTTP {resp.status_code}: {resp.text[:300]}", resp.status_code)
    if not resp.content:
        raise CartesiaError("TTS returned empty audio")
    return resp.content


async def clone_voice(
    audio_bytes: bytes,
    name: str,
    lang: str,
    filename: str = "voice.ogg",
    mime: str = "audio/ogg",
) -> str:
    """Create an instant voice clone from a short clip. Returns the new voice id."""
    if not _ready:
        raise CartesiaError("Cartesia is not configured")
    data = {"name": name, "language": lang or "en", "access": "private"}
    files = {"clip": (filename, audio_bytes, mime)}
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{BASE_URL}/voices/clone", headers=_headers(), data=data, files=files
            )
    except Exception as e:
        raise CartesiaError(f"Clone transport error: {e}")
    if resp.status_code >= 400:
        raise CartesiaError(
            f"Clone HTTP {resp.status_code}: {resp.text[:300]}", resp.status_code
        )
    try:
        payload = resp.json()
    except Exception:
        raise CartesiaError("Clone returned non-JSON response")
    voice_id = payload.get("id")
    if not voice_id:
        raise CartesiaError(f"Clone response has no id: {str(payload)[:200]}")
    return voice_id


async def delete_voice(voice_id: str) -> bool:
    """Best-effort removal of a cloned voice."""
    if not _ready or not voice_id:
        return False
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.delete(f"{BASE_URL}/voices/{voice_id}", headers=_headers())
        return resp.status_code < 300
    except Exception as e:
        logger.warning("Voice delete failed: %s", e)
        return False


# ─── MP3 -> OGG/OPUS (Telegram voice) ────────────────────────────────


def _ffmpeg_path() -> str:
    global _ffmpeg_exe
    if _ffmpeg_exe is not None:
        return _ffmpeg_exe
    exe = shutil.which("ffmpeg")
    if not exe:
        try:
            import imageio_ffmpeg  # bundled static ffmpeg with libopus

            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as e:
            logger.warning("No ffmpeg available for voice conversion: %s", e)
            exe = ""
    _ffmpeg_exe = exe or ""
    return _ffmpeg_exe


def _mp3_to_ogg(mp3: bytes) -> bytes:
    exe = _ffmpeg_path()
    if not exe:
        return b""
    with tempfile.TemporaryDirectory(prefix="sasha_tts_") as td:
        src = os.path.join(td, "in.mp3")
        dst = os.path.join(td, "out.ogg")
        with open(src, "wb") as f:
            f.write(mp3)
        proc = subprocess.run(
            [
                exe, "-y", "-hide_banner", "-loglevel", "error",
                "-i", src,
                "-c:a", "libopus", "-b:a", "32k", "-ar", "48000", "-ac", "1",
                "-application", "voip", dst,
            ],
            capture_output=True,
            timeout=90,
        )
        if proc.returncode != 0 or not os.path.exists(dst):
            logger.warning(
                "ffmpeg ogg conversion failed: %s",
                proc.stderr.decode("utf-8", "ignore")[:300],
            )
            return b""
        with open(dst, "rb") as f:
            return f.read()


async def synthesize_voice(
    text: str, voice_id: str, lang: str = "en", speed: float | None = None
) -> tuple[bytes, str]:
    """Generate speech ready for Telegram.

    Returns (audio_bytes, "ogg") for a voice message, or (mp3_bytes, "mp3")
    as a fallback when ffmpeg is unavailable.
    """
    mp3 = await synthesize(text, voice_id, lang, speed=speed)
    try:
        ogg = await asyncio.to_thread(_mp3_to_ogg, mp3)
    except Exception as e:
        logger.warning("ogg conversion error: %s", e)
        ogg = b""
    if ogg:
        return ogg, "ogg"
    return mp3, "mp3"
