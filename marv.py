#!/usr/bin/env python3
"""Marv -- the smarthome voice front-end built on Ontolog.

Pipeline (no LLM, no cloud):

    mic -> wake word ("hey marvin") -> record command -> STT
        -> english numbers to numerals -> printf-format match -> Ontolog code
        -> reduce to a MarvActionList -> schedule -> fire (print SRT, play WAV,
           run the Action container, reschedule any follow-on)

The mic / wake-word / silence parameters are the ones from VOICE_ASSISTANT.md
that already work for the target microphone. Configuration comes from .env (via
python-dotenv) and is overridable per-flag on the command line.

Usage:
    ./venv/bin/python marv.py --list                 # show input devices
    ./venv/bin/python marv.py --device 4             # run, USB headset
    ./venv/bin/python marv.py --text "set a timer for five seconds"   # no mic
"""

from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
import time

import numpy as np
from dotenv import load_dotenv

from intents import ActionSet
from marv_scheduler import MarvScheduler
from numerals import english_to_numerals
from ontolog_runner import OntologRunner

# --- Audio / pipeline constants (from VOICE_ASSISTANT.md) --------------------
SAMPLE_RATE = 16_000
FRAME_SAMPLES = 1280          # 80 ms frames, the size openWakeWord expects
HERE = os.path.dirname(os.path.abspath(__file__))


def _bundled_marvin_model() -> str:
    import openwakeword
    return os.path.join(os.path.dirname(openwakeword.__file__),
                        "resources", "models", "hey_marvin_v0.1.onnx")


def _env(key: str, default: str) -> str:
    val = os.environ.get(key)
    return val if val not in (None, "") else default


def parse_args() -> argparse.Namespace:
    load_dotenv(os.path.join(HERE, ".env"))
    p = argparse.ArgumentParser(description="Marv voice front-end for Ontolog")

    # Runtime modes (no .env equivalent).
    p.add_argument("--list", action="store_true", help="list input devices and exit")
    p.add_argument("--debug-rms", action="store_true", help="print per-frame RMS while recording")
    p.add_argument("--text", metavar="COMMAND",
                   help="process a command string instead of listening (skips mic+STT)")
    p.add_argument("--dry-run", action="store_true",
                   help="print generated Ontolog code without reducing/scheduling it")
    p.add_argument("--no-audio", action="store_true", help="don't play caption WAVs")
    p.add_argument("--no-run-actions", action="store_true",
                   help="don't execute each MarvAction's Action container via --do")

    # Config (each mirrors a .env var; flag wins).
    p.add_argument("--device", default=_env("DEVICE", ""),
                   help="input device index or name substring")
    p.add_argument("--actions", default=_env("ACTIONS_FILE", os.path.join(HERE, "actions.json")))
    p.add_argument("--wake-model", default=_env("WAKE_MODEL_PATH", _bundled_marvin_model()))
    p.add_argument("--wake-threshold", type=float, default=float(_env("WAKE_THRESHOLD", "0.5")))
    p.add_argument("--wake-cooldown", type=float, default=float(_env("WAKE_COOLDOWN_SEC", "1.5")))
    p.add_argument("--max-command", type=float, default=float(_env("MAX_COMMAND_SEC", "8.0")))
    p.add_argument("--silence-end", type=float, default=float(_env("SILENCE_END_SEC", "1.0")))
    p.add_argument("--warmup", type=float, default=float(_env("WARMUP_SEC", "0.3")))
    p.add_argument("--silence-rms", type=float, default=float(_env("SILENCE_RMS", "10000")))
    p.add_argument("--whisper-model", default=_env("WHISPER_MODEL", "base.en"))
    p.add_argument("--ontolog-dir", default=_env("ONTOLOG_DIR", os.path.join(HERE, "..", "ontolog")))
    p.add_argument("--marv-rw", default=_env("MARV_RW", os.path.join(HERE, "ontolog", "marv.rw")),
                   help="the compiled marv.rw to load (alongside the engine's calc_prelude.rw)")
    p.add_argument("--podman-storage", default=_env("MARV_PODMAN_STORAGE", ""),
                   help="XDG_DATA_HOME override for podman (needed under snap-confined shells)")
    p.add_argument("--db", default=_env("MARV_DB", os.path.join(HERE, "ontolog", "marv.db")),
                   help="file-backed Ontolog SQLite DB, primed once at startup; empty = in-memory per call")
    p.add_argument("--main-class", default=_env("MARV_MAIN_CLASS", "Main"),
                   help="Ontolog main class: Main on the main branch, ontolog.Main on the dragon branch")
    return p.parse_args()


def device_arg(device: str):
    """Turn a --device string into what sounddevice wants (int index or name)."""
    if device == "":
        return None
    return int(device) if device.lstrip("-").isdigit() else device


def rms(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))


# --- The non-audio half of the pipeline (also used by --text) ---------------
def handle_command(text: str, actions: ActionSet, scheduler: MarvScheduler,
                   dry_run: bool) -> None:
    numeralized = english_to_numerals(text)
    print(f'  heard:   "{text}"')
    if numeralized != text:
        print(f'  numeric: "{numeralized}"')

    hit = actions.match(numeralized)
    if hit is None:
        print("  (no matching action)")
        return
    action, code = hit
    print(f'  matched: "{action.format}"')
    print(f"  ontolog: {code}")

    if dry_run:
        return
    scheduler.schedule_code(code)


def run_startup(actions: ActionSet, scheduler: MarvScheduler, dry_run: bool) -> None:
    if not actions.startup:
        return
    print(f"  startup: {actions.startup}")
    if not dry_run:
        scheduler.run_action(actions.startup)


# --- Audio capture ----------------------------------------------------------
def record_command(stream_queue: "queue.Queue", args) -> np.ndarray:
    """Collect frames until trailing silence or the hard time cap."""
    frame_sec = FRAME_SAMPLES / SAMPLE_RATE
    frames: list[np.ndarray] = []
    elapsed = 0.0
    silence = 0.0
    while elapsed < args.max_command:
        frame = stream_queue.get()
        frames.append(frame)
        elapsed += frame_sec
        if elapsed < args.warmup:
            continue  # ignore the tail of the wake word itself
        level = rms(frame)
        if args.debug_rms:
            print(f"    rms={level:8.0f}")
        silence = silence + frame_sec if level < args.silence_rms else 0.0
        if silence >= args.silence_end:
            break
    return np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16)


def listen_loop(args, actions: ActionSet, scheduler: MarvScheduler) -> None:
    import sounddevice as sd
    from openwakeword.model import Model
    from faster_whisper import WhisperModel

    score_key = os.path.splitext(os.path.basename(args.wake_model))[0]
    print(f"Loading wake-word model '{score_key}' ...")
    oww = Model(wakeword_model_paths=[args.wake_model])

    print(f"Loading Whisper '{args.whisper_model}' (int8) ...")
    whisper = WhisperModel(args.whisper_model, device="cpu", compute_type="int8")

    if scheduler.runner.available():
        print(f"Starting Ontolog server on port {scheduler.runner.port} ...")
        scheduler.runner.warmup()

    # Drain the action queue on a background thread so timers fire while we listen.
    stop = threading.Event()
    pump = threading.Thread(target=scheduler.serve_forever, args=(stop,), daemon=True)
    pump.start()

    audio_q: "queue.Queue[np.ndarray]" = queue.Queue()

    def callback(indata, frames, time_info, status):  # noqa: ARG001
        if status:
            print(status, file=sys.stderr)
        audio_q.put(np.frombuffer(bytes(indata), dtype=np.int16).copy())

    try:
        with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=FRAME_SAMPLES,
                               device=device_arg(args.device), dtype="int16",
                               channels=1, callback=callback):
            print(f'Listening for "hey marvin" (threshold {args.wake_threshold}). Ctrl-C to quit.\n')
            last_wake = -1e9
            was_speaking = False
            while True:
                frame = audio_q.get()

                # Don't wake on Marv's own caption audio coming back through the mic.
                if scheduler.speaking.is_set():
                    was_speaking = True
                    continue
                if was_speaking:
                    was_speaking = False
                    oww.reset()
                    while not audio_q.empty():
                        audio_q.get_nowait()
                    continue

                score = oww.predict(frame).get(score_key, 0.0)
                now = time.monotonic()
                if score < args.wake_threshold or (now - last_wake) < args.wake_cooldown:
                    continue

                last_wake = now
                print(f"[wake] score={score:.2f}")
                # Fire startup (CRT on) on the wake word itself, in the background,
                # so we start recording the command immediately instead of waiting
                # on its (slow) reduction.
                startup_thread = None
                if actions.startup:
                    print(f"  startup: {actions.startup}")
                    startup_thread = scheduler.run_action_async(actions.startup)

                audio = record_command(audio_q, args)
                audio_f32 = audio.astype(np.float32) / 32768.0
                segments, _ = whisper.transcribe(audio_f32, language="en")
                text = " ".join(seg.text for seg in segments).strip()
                if text:
                    handle_command(text, actions, scheduler, dry_run=False)
                else:
                    print("  (heard nothing)")
                # Turn the CRT back off once this command's actions have all fired.
                # Wait for startup to be enqueued first so it can't be skipped.
                if actions.shutdown:
                    if startup_thread is not None:
                        startup_thread.join()
                    scheduler.arm_shutdown(actions.shutdown)
                print()

                # Drop anything captured while we were busy so it can't re-trigger.
                oww.reset()
                while not audio_q.empty():
                    audio_q.get_nowait()
    finally:
        stop.set()


def main() -> None:
    args = parse_args()

    if args.list:
        import sounddevice as sd
        print(sd.query_devices())
        return

    ontolog_dir = os.path.abspath(args.ontolog_dir)
    actions = ActionSet.load(args.actions)
    runner = OntologRunner(
        ontolog_dir=ontolog_dir,
        rewrite_files=[os.path.join(ontolog_dir, "calc_prelude.rw"), args.marv_rw],
        podman_storage=args.podman_storage or None,
        db_path=args.db or None,
        main_class=args.main_class,
    )
    scheduler = MarvScheduler(
        runner,
        run_actions=not args.no_run_actions,
        play_audio=not args.no_audio,
    )

    dry_run = args.dry_run or not runner.available()
    if dry_run and not args.dry_run:
        print("(scala-cli/Ontolog not available -- generated code will only be printed)\n",
              file=sys.stderr)

    if args.text is not None:
        if not dry_run:
            print(f"Starting Ontolog server on port {runner.port} ...")
            runner.warmup()
        run_startup(actions, scheduler, dry_run)
        handle_command(args.text, actions, scheduler, dry_run)
        if actions.shutdown and not dry_run:
            scheduler.arm_shutdown(actions.shutdown)
        if not dry_run:
            scheduler.drain()
        runner.stop()
        return

    try:
        listen_loop(args, actions, scheduler)
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        runner.stop()


if __name__ == "__main__":
    main()
