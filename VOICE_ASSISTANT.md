# Voice Assistant Pipeline

A CPU-only voice assistant that listens for the wake phrase **"hey marvin,"** transcribes what you say next, maps it to a structured intent from [tools.md](tools.md), and speaks back what it's about to do. The whole pipeline runs locally — no API keys, no cloud calls.

## Pipeline

```
mic → wake-word detector → record command → STT → intent LLM → explain → TTS → speaker
```

Each stage is a separate model/library; they're glued together in [listen_and_transcribe.py](listen_and_transcribe.py).

## Tools used

| Stage | Library | What it does | Why we picked it |
|---|---|---|---|
| Wake-word | **openWakeWord** (`openwakeword`) | Streams 80 ms PCM frames into a small ONNX classifier; returns a per-model score every frame. | Bundles a pretrained `hey_marvin_v0.1.onnx`. Fully local, ~2 ms per frame on CPU. |
| Audio I/O | **sounddevice** | Mic capture (`RawInputStream`) and speaker output (`sd.play`). | Cleaner API than PyAudio, bundles PortAudio via wheels. |
| Speech-to-text | **faster-whisper** | CTranslate2-backed Whisper. Takes numpy audio directly — no ffmpeg. Default model: `base.en`, int8 quantized. | Much faster than `openai-whisper`; runs the int8 `base.en` model at usable speed even on old CPUs. |
| Intent classification | **llama-cpp-python** + **Llama-3.2-1B-Instruct (Q4_K_M GGUF)** | Maps the transcription to an S-expression like `(weather)` or `(timerSeconds 60)`. | Small enough to run on CPU. Supports KV-cache prefix reuse so the constant system prompt is only evaluated once. |
| Text-to-speech | **piper-tts** + **en_US-danny-low** voice (16 kHz ONNX, ~60 MB) | Synthesizes the explanation back to audio. | MIT-licensed, fully local, real-time on weak CPUs. |
| Config loading | **python-dotenv** | Loads `.env` into `os.environ` at startup. | Standard pattern; lets you tune values without editing the script. |

All models live locally:
- Wake word: bundled inside the `openwakeword` package.
- Whisper: cached at `~/.cache/huggingface/hub/` on first run.
- Llama GGUF: cached at `~/.cache/huggingface/hub/` (~770 MB).
- Piper voices: `voices/` directory in the project.

## How a single interaction flows

1. **Wake detection.** 16 kHz mono audio comes in as 1280-sample (80 ms) `int16` frames. Each frame is scored by the wake-word model. When the score for `hey_marvin_v0.1` crosses `WAKE_THRESHOLD`, we switch into "recording" state.
2. **Command capture.** Subsequent frames are stored verbatim. After `WARMUP_SEC` (so we ignore the trailing audio of the wake word itself), every frame's RMS is compared against `SILENCE_RMS`. After `SILENCE_END_SEC` of trailing silence — or `MAX_COMMAND_SEC` total — recording stops.
3. **Transcription.** Captured int16 audio is converted to float32, divided by 32768, and handed to `faster_whisper.WhisperModel.transcribe(...)`. The result is concatenated into one string.
4. **Intent classification.** The transcription becomes the user turn in a chat-completion call against Llama-3.2-1B. The system prompt (built from [tools.md](tools.md)) was warmed up at startup, so the KV cache contains its tokens already — only the new user input + the short generated S-expression are evaluated.
5. **Explanation.** A small Python function parses the S-expression (e.g. `(timerSeconds 90)`) and builds a sentence ("Setting a timer for 90 seconds"). For whole-minute timers it converts to minutes; pluralization is correct.
6. **Speak + drain.** Piper synthesizes the sentence; `sd.play(..., blocking=True)` plays it. Then we drain the input stream of any frames captured during playback, so the speaker's own audio doesn't re-trigger the wake word.

## `.env` reference

Every tunable is in [.env](.env). Anything commented out falls back to the script's hardcoded default. CLI flags (`--device`, `--whisper-model`, etc.) override the corresponding `.env` value at runtime.

### Audio input

| Var | Default | What it does | When to change |
|---|---|---|---|
| `DEVICE` | system default | Input device index or name substring. Run `--list` to see options. | If sounddevice picks the wrong mic. On this machine `4` is the USB headset. |

### Wake-word detection

| Var | Default | What it does | When to change |
|---|---|---|---|
| `WAKE_MODEL_PATH` | bundled `hey_marvin_v0.1.onnx` | Override the wake model with a different openWakeWord ONNX. Score key is auto-derived from the filename. | To try `alexa`, `hey_jarvis`, `hey_mycroft`, etc., or a custom-trained model. |
| `WAKE_THRESHOLD` | `0.5` | Score required to fire. 0.0–1.0. | Higher (0.6–0.8) if you get false wakes; lower (0.3–0.4) if it ignores you. |
| `WAKE_COOLDOWN_SEC` | `1.5` | After a detection, ignore further wakes for this long. | Prevents a single utterance from triggering twice. |

### Command capture

| Var | Default | What it does | When to change |
|---|---|---|---|
| `MAX_COMMAND_SEC` | `8.0` | Hard cap on a single command, regardless of silence. | Raise if you need to say long commands. |
| `SILENCE_END_SEC` | `1.0` | Required trailing silence to end recording. | Raise if it cuts you off mid-pause; lower for snappier responses. |
| `WARMUP_SEC` | `0.3` | After wake, skip silence detection for this long. | Prevents the tail of "marvin" being treated as the first silence frame. |
| `SILENCE_RMS` | `10000` | int16 RMS below this counts as silence. Tuned to this room/mic. | Use `--debug-rms` to see real values. Pick something safely between your room tone and your speech. |

### Speech-to-text

| Var | Default | What it does | When to change |
|---|---|---|---|
| `WHISPER_MODEL` | `base.en` | faster-whisper model size. Options: `tiny.en` (~75 MB), `base.en` (~150 MB), `small.en` (~480 MB), and multilingual variants without the `.en`. | `tiny.en` for snappier transcription, `small.en` for better accuracy on noisy audio. |

### Intent classification

| Var | Default | What it does | When to change |
|---|---|---|---|
| `TOOLS_FILE` | `tools.md` | Path to the intent definitions consumed by the system prompt. | Pointing at a different intent set, e.g. for A/B testing. |
| `LLM_REPO` | `bartowski/Llama-3.2-1B-Instruct-GGUF` | HF repo containing the GGUF model. | Swap to a different model (e.g. `Qwen/Qwen2.5-1.5B-Instruct-GGUF`). |
| `LLM_FILENAME` | `Llama-3.2-1B-Instruct-Q4_K_M.gguf` | Specific quantization within the repo. | `Q4_0` is smaller/faster but lower quality; `Q5_K_M`/`Q6_K` higher quality but slower. |

### Text-to-speech

| Var | Default | What it does | When to change |
|---|---|---|---|
| `VOICE_PATH` | `voices/en_US-danny-low.onnx` | Path to a Piper `.onnx` voice. Each voice needs its `.onnx.json` sibling. | Use [voices/](voices/) to add more. The conversation transcript lists 37 English options. |

## CLI flags

These don't have `.env` equivalents — they're runtime modes, not configuration:

- `--list` — print input devices and exit.
- `--debug-rms` — print per-frame RMS during recording (useful for tuning `SILENCE_RMS`).
- `--no-speak` — disable TTS output (skip Piper entirely).

Plus an override flag for every config var: `--device`, `--wake-model`, `--whisper-model`, `--tools-file`, `--llm-repo`, `--llm-filename`, `--voice`.

## Files in the project

- [listen_and_transcribe.py](listen_and_transcribe.py) — the main script (wake → record → STT → LLM → TTS).
- [listen_marvin.py](listen_marvin.py) — earlier wake-word-only version, kept as a minimal example.
- [tools.md](tools.md) — intent definitions, dropped verbatim into the LLM system prompt.
- [.env](.env) — all configuration.
- [build_llama_cpp.sh](build_llama_cpp.sh) — rebuilds `llama-cpp-python` from source with CMake flags auto-detected from `/proc/cpuinfo`. Needed when the prebuilt wheel assumes instructions your CPU doesn't have.
- [voices/](voices/) — Piper voice models (`en_US-danny-low.onnx`, `en_US-amy-low.onnx`).
- [venv/](venv/) — Python virtualenv with all dependencies.

## Quickstart

```bash
# One-time setup
python3 -m venv venv
./venv/bin/pip install openwakeword sounddevice faster-whisper piper-tts python-dotenv
./venv/bin/pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu

# If "Illegal instruction" on llama load (pre-AVX2 CPU):
sudo apt install cmake
./build_llama_cpp.sh

# Pick a mic
./venv/bin/python listen_and_transcribe.py --list

# Run
./venv/bin/python listen_and_transcribe.py --device 4
```

## Gotchas worth remembering

- **Prebuilt llama-cpp-python wheels assume AVX2 + FMA.** On a pre-Haswell CPU (e.g. Ivy Bridge i5-3320M) the prebuilt wheel SIGILLs the moment it tries to evaluate a token. Fix: [build_llama_cpp.sh](build_llama_cpp.sh) detects your `/proc/cpuinfo` flags and rebuilds from source.
- **`hf-xet` can stall HuggingFace downloads at 0%.** Workaround: `HF_HUB_DISABLE_XET=1` for that run.
- **python-dotenv only strips inline `# comments` after quoted values.** With `KEY= # comment` (unquoted/empty), the comment becomes the value. So in [.env](.env), all explanatory text is on its own comment-only lines.
- **TTS output can re-trigger the wake word.** After `sd.play(blocking=True)` we drain the input stream's pending frames — otherwise the speaker's "hey" would queue up and process as fresh mic input.
- **`SILENCE_RMS` is hardware-specific.** The 10000 value was tuned for this USB mic in this room with `--debug-rms`. A different mic or quieter environment will need a different number.
