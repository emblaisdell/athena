# Marv

The smarthome built on Ontolog.

## Basics

Marv listens for "Hey Marvin", listens to the next statement, and then will match

At the beginning of time, Marv reads in Ontolog files which define `action(...)`s.  Marv also reads in a JSON file that maps printf-like format strings to Ontolog code optionally containing parameters.  The JSON also contains a special startup action which is called as soon as the wake word is detected.

Strings (`%s`) are put in a `(Utf8 ...)` wrapper and numbers (`%d`) in a `(Numeral ...)` wrapper (the decimal-ASCII text of the number, distinct from `Int32`'s raw 4 bytes).

## Numerals

Before checking against a format, Marv runs a small script to convert English numbers to numerals (that will better match the format).

## Springboard

VOICE_ASSISTANT.md has parameters that already work well for the target microphone.  Please build around this.  Note for now that we don't need any text-to-speecn, just speech to text.

## Ontolog

Note that Ontolog is defined in a sibling directory.  Use this for documentation, but do not edit Ontolog.

## Implementation

A CPU-only Python pipeline, no LLM and no TTS:

```
mic → wake word ("hey marvin") → record command → STT
    → english→numerals → printf-format match → build Ontolog code → run via Ontolog CLI
```

| File | Role |
|---|---|
| [marv.py](marv.py) | Orchestrator: mic, wake word, recording, STT, and the main loop. |
| [numerals.py](numerals.py) | Converts spoken number words to numerals before matching ("sixty" → `60`). |
| [intents.py](intents.py) | Compiles each `%s`/`%d` format to a regex; wraps captures as `(Utf8 "…")` / `(Numeral "…")` and fills the code template. |
| [ontolog_runner.py](ontolog_runner.py) | Shells out to the sibling Ontolog CLI (`scala-cli … --main-class ontolog.Main`). |
| [actions.json](actions.json) | The startup action + the format→code map. |
| [actions.rw](actions.rw) | Ontolog rewrites defining the verbs (`setPower`, `timerSeconds`, …). |
| [.env.example](.env.example) | Every tunable; copy to `.env`. Mic/wake/silence defaults come from [VOICE_ASSISTANT.md](VOICE_ASSISTANT.md). |

Numbers are emitted as **quoted** digits — `(Numeral "60")`, not `(Numeral 60)`.
Ontolog's s-expression reader only ingests symbols, `$N` variables, and quoted
byte-strings; a bare integer token fails to deserialize. `actions.rw` is what
turns those decimal-string bytes into an integer.

### Setup

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env          # then edit DEVICE etc.
```

### Run

```bash
./venv/bin/python marv.py --list                 # show input devices
./venv/bin/python marv.py --device 4             # listen for "hey marvin"

# Test a single command without a mic:
./venv/bin/python marv.py --text "set a timer for sixty seconds"
```

### Ontolog execution modes (`--ontolog-mode` / `ONTOLOG_MODE`)

- **`do`** (default) — match the generated code against `Action` (arity 2) and
  run it. Real device control lives here: point a verb's right-hand side in
  `actions.rw` at an `(Action "podman_bc_lp32_v0" …)` backed by your container.
- **`transform`** — reduce the generated term to normal form and print it. Runs
  fully locally with no container runtime; good for trying things out. The
  shipped `actions.rw` verbs reduce to a `(Cmd …)` term so this works out of the box.
- **`print`** (or `--dry-run`) — just print the generated Ontolog code, run nothing.