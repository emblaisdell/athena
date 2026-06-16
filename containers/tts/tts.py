"""TTS container: synthesize Marv's speech with the Piper en_US-danny-low voice.

Two ACE calculations back the `(marvSpeech text)` rewrite in marv.pho:

    marvSpeechWav : Str -> Ext:wav   -- raw WAV bytes of the spoken text
    marvSpeechSrt : Str -> Ext:srt   -- an SRT cue timed to the audio duration

Both run the Danny Piper voice (bundled in the image). Marv displays the SRT in
the terminal and plays the WAV over the speakers.
"""

import io
import wave

from piper import PiperVoice

from ace_py import calculation, run

_MODEL = "en_US-danny-low.onnx"
_voice = None


def _get_voice():
    global _voice
    if _voice is None:
        # Config defaults to <model>.json alongside the model file.
        _voice = PiperVoice.load(_MODEL)
    return _voice


def _synth_wav(text: str) -> bytes:
    voice = _get_voice()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        # piper-tts >= 1.3 exposes synthesize_wav; older releases wrote via
        # synthesize(text, wav_file).
        if hasattr(voice, "synthesize_wav"):
            voice.synthesize_wav(text, wav_file)
        else:
            voice.synthesize(text, wav_file)
    return buf.getvalue()


def _wav_duration(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
        frames = wav_file.getnframes()
        rate = wav_file.getframerate()
    return frames / float(rate) if rate else 0.0


def _fmt_ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


@calculation
def marvSpeechWav(text: str) -> bytes:
    """Raw WAV bytes of `text` spoken in the Danny voice."""
    return _synth_wav(text)


@calculation
def marvSpeechSrt(text: str) -> str:
    """A one-cue SRT timed to the spoken duration of `text`."""
    duration = _wav_duration(_synth_wav(text))
    return f"1\n00:00:00,000 --> {_fmt_ts(duration)}\n{text}\n"


if __name__ == "__main__":
    run()
