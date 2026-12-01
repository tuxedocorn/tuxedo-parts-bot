"""Voice notes -> text with Google Cloud Speech-to-Text (same project, no extra keys)."""
import logging
import struct

from google.api_core.exceptions import InvalidArgument
from google.cloud import speech

client = speech.SpeechClient()
OPUS_RATES = (8000, 12000, 16000, 24000, 48000)


def _opus_rate(data):
    """Read the original sample rate from the OpusHead header, if it's one Google accepts."""
    i = data.find(b"OpusHead")
    if i >= 0 and len(data) >= i + 16:
        rate = struct.unpack_from("<I", data, i + 12)[0]
        if rate in OPUS_RATES:
            return rate
    return 16000


def transcribe(data):
    """Returns the transcript, or None if nothing was understood. Raises on voice notes over ~1 min."""
    first = _opus_rate(data)
    for rate in dict.fromkeys([first, 16000, 48000]):  # try header rate, then the common ones
        config = speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.OGG_OPUS,
            sample_rate_hertz=rate,
            language_code="es-US",
            alternative_language_codes=["en-US"],
            enable_automatic_punctuation=True,
        )
        try:
            resp = client.recognize(config=config, audio=speech.RecognitionAudio(content=data))
        except InvalidArgument as e:
            if "sample rate" in str(e).lower() or "sample_rate" in str(e).lower():
                continue
            raise
        text = " ".join(r.alternatives[0].transcript for r in resp.results if r.alternatives)
        return text.strip() or None
    logging.warning("no sample rate accepted for voice note")
    return None
