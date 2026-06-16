"""Marv's scheduler: reduce commands to MarvActions, queue them, fire them.

Firing an action renders its CaptionedText (SRT printed to the terminal, WAV
played over the speakers), runs its Action container via Ontolog `--do`, then
reduces any follow-on back into more actions. The ActionQueue is the single
source of pending work; in mic mode a background thread drains it while the main
thread listens for commands, so a timer set now still fires 60s later.
"""

from __future__ import annotations

import io
import threading
import time
import wave

import numpy as np

from action_queue import ActionQueue
from marv_actions import MarvAction, parse_marv_action_list
from ontolog_runner import OntologRunner


def srt_text(srt: str) -> str:
    """Extract the caption text from an SRT cue (drop index + timestamp lines)."""
    out = []
    for ln in srt.splitlines():
        s = ln.strip()
        if not s or s.isdigit() or "-->" in s:
            continue
        out.append(s)
    return " ".join(out)


class MarvScheduler:
    def __init__(self, runner: OntologRunner, *, run_actions: bool = True,
                 play_audio: bool = True, data_dir: str | None = None):
        self.runner = runner
        self.queue = ActionQueue()
        self.run_actions = run_actions
        self.play_audio = play_audio
        self.data_dir = data_dir
        self._lock = threading.Lock()
        # Set while a caption WAV is playing, so the mic loop can ignore the
        # speaker's own audio instead of waking on it.
        self.speaking = threading.Event()
        # When set, the code to reduce+fire the next time the queue drains
        # (turns the CRT off once the command's actions have all completed).
        self._shutdown_code: str | None = None

    # --- ingest -------------------------------------------------------------
    def schedule_code(self, code: str) -> int:
        """Reduce a command s-expression and schedule the resulting actions."""
        reduced = self.runner.reduce(code)
        if not reduced:
            print("  (no actions — reduction failed or returned nothing)")
            return 0
        return self._schedule_reduced(reduced)

    def run_action(self, code: str) -> None:
        """Reduce `code` straight to an Action and run it via --do — no
        scheduling, no queue. Used for startup/shutdown, which just flip the CRT."""
        if not self.run_actions:
            return
        _, out = self.runner.do_action(code)
        for ln in (out or "").splitlines():
            if ln.strip():
                print(f"    action: {ln.strip()}")

    def run_action_async(self, code: str) -> threading.Thread:
        """Run an Action on a background thread so the wake handler doesn't block
        on it. Returns the thread; join it before arming shutdown so the startup
        action runs before the shutdown can (else a no-speech wake could turn the
        CRT off then on)."""
        t = threading.Thread(target=self.run_action, args=(code,), daemon=True)
        t.start()
        return t

    def arm_shutdown(self, code: str) -> None:
        """Run `code` as an Action the next time the queue drains — turns the CRT
        off once a command's actions (SRT, WAV, Action) have all completed."""
        with self._lock:
            self._shutdown_code = code

    def _schedule_reduced(self, reduced: str) -> int:
        actions = parse_marv_action_list(reduced, self.data_dir)
        now = time.time()
        with self._lock:
            self.queue.schedule_all(actions)
        for a in actions:
            when = "now" if a.trigger - now < 1 else f"+{a.trigger - now:.0f}s"
            print(f"  scheduled @ {when}: {srt_text(a.srt) or '(silent)'}")
        return len(actions)

    # --- fire ---------------------------------------------------------------
    def _play_wav(self, data: bytes) -> None:
        self.speaking.set()
        try:
            import sounddevice as sd
            with wave.open(io.BytesIO(data), "rb") as w:
                rate = w.getframerate()
                frames = w.readframes(w.getnframes())
            sd.play(np.frombuffer(frames, dtype=np.int16), rate, blocking=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  (audio playback failed: {exc})")
        finally:
            self.speaking.clear()

    def _dispatch(self, a: MarvAction) -> None:
        text = srt_text(a.srt)
        if text:
            print(f"  ▶ {text}")
        if a.wav and self.play_audio:
            self._play_wav(a.wav)
        if self.run_actions and a.action:
            ok, out = self.runner.do_action(a.action)
            for ln in (out or "").splitlines():
                if ln.strip():
                    print(f"    action: {ln.strip()}")
        if a.followon:
            reduced = self.runner.reduce(a.followon)
            if reduced:
                self._schedule_reduced(reduced)

    def tick(self) -> float | None:
        """Fire every action that is due now; return seconds until the next one
        (0 if overdue), or None if the queue is empty."""
        with self._lock:
            due = self.queue.pop_due()
        for a in due:
            self._dispatch(a)
        # Once everything has drained, fire any armed shutdown (CRT off) exactly once.
        with self._lock:
            shutdown = self._shutdown_code if (self._shutdown_code and not self.queue) else None
            if shutdown:
                self._shutdown_code = None
        if shutdown:
            print("  shutdown:")
            self.run_action(shutdown)
        with self._lock:
            return self.queue.seconds_until_next()

    def drain(self) -> None:
        """Fire all pending actions, sleeping until each is due. Returns when the
        queue empties — used by --text mode."""
        while True:
            wait = self.tick()
            if wait is None:
                return
            if wait > 0:
                time.sleep(min(wait, 0.5))

    def serve_forever(self, stop: threading.Event) -> None:
        """Background loop for mic mode: fire due actions until stopped."""
        while not stop.is_set():
            wait = self.tick()
            stop.wait(0.25 if wait is None else min(wait, 0.5))
