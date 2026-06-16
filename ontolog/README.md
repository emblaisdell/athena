# Marv's Ontolog vocabulary (written in Phoenicia)

Marv's smarthome semantics are defined in **[marv.pho](marv.pho)** — a
[Phoenicia](../../phoenicia) source file — and compiled to **[marv.rw](marv.rw)**,
which the sibling Ontolog engine (`../../ontolog`) loads with `-r`. The engine is
never edited; all Marv vocabulary lives here.

## Compiling

```bash
PYTHONPATH=../../ace_py/src python3 ../../phoenicia/phoenicia.py marv.pho > marv.rw
```

## The action model

A spoken command reduces to a `MarvActionList` — a `Cons`-list of `MarvAction`s.
Each `MarvAction` has **four** slots:

```
(MarvAction
    (UTCTime <trigger time>)
    (CaptionedText (Ext:wav <bytes>) (Ext:srt <bytes>))
    <Action>          ; a container that runs and may have network side effects
    (Term <follow-on>))
```

- **UTCTime** — when Marv fires the action. `(currentTime)` resolves directly to
  `(UTCTime <iso8601 bytes>)` via the clock container (so it drops into this slot
  with no wrapper); `(After (currentTime) (Seconds (Numeral "60")))` stays symbolic
  for Marv's time evaluator.
- **CaptionedText** — `(Ext:wav <bytes>)` played over the speakers and
  `(Ext:srt <bytes>)` printed to the terminal. `Ext:<ext>` is Ontolog's
  file-by-extension convention. Both empty (`""`) = no audio/text.
- **Action** — a real container Action (`(Action "podman_bc_lp32_v0" <payload>)`)
  Marv runs at fire time. `noop` for display-only actions; `plug_on`/`plug_off`
  for Kasa control.
- **Term** — the deferred follow-on, reduced at fire time. `marvStop` →
  `(Term (MarvActionList (Nil)))` means "no follow-on".

## Container-backed operations (ace_py)

| Op | Container | What it does |
|---|---|---|
| `currentTime` | [containers/clock](../containers/clock) | UTC timestamp, timezone-naive |
| `marvSpeechWav` / `marvSpeechSrt` | [containers/tts](../containers/tts) | Piper **en_US-danny-low** → WAV bytes / timed SRT cue |
| `noop` | [containers/effects](../containers/effects) | the neutral Action |
| `plug_on` / `plug_off` | [../../calcutron/kasa](../../calcutron/kasa) | turn a Kasa plug on/off by alias |

`marvSpeech(Str("…"))` expands (via a `rw` rule) to a `CaptionedText` carrying
both `marvSpeechWav` and `marvSpeechSrt` of the same text.

## Phoenicia `rw` directive

`marv.pho` uses a directive added to Phoenicia for this project: structural
rewrites in **function-call syntax**, compiled to s-expressions.

```
rw marvStop() ~> Term(MarvActionList(Nil()));
rw weather()  ~> MarvActionList(Cons(MarvAction(UTCTime(currentTime()), …), Nil()));
```

`f(a, b)` → `(f a b)`; strings and `$N` variables pass through. Container FFI is
still declared with `context "tar" { calc/action name : T -> T; }` blocks.

## Two engine conventions baked in

1. **Lowercase = function (rewritten), uppercase = constructor (inert).** The
   engine binds an uppercase head by identity against a variable target and
   never rewrites it. So every rewrite-driven name is lowercase — `currentTime`,
   `marvSpeech`, `marvStop`, `marvSpeechWav`, the verbs — while data
   constructors stay uppercase: `MarvActionList`, `MarvAction`, `UTCTime`,
   `CaptionedText`, `Ext:wav`, `Ext:srt`, `After`, `Seconds`, `Utf8`, `Numeral`,
   `Term`. (`Numeral` = a number's decimal-ASCII text, what speech yields;
   `Int32` would be the 4 raw bytes of a 32-bit int and isn't used here.)
2. **Strings come back content-addressed** as `#<sha256>`; resolve via
   `$ONTOLOG_DATA_DIR/<hash>.bin` or `--cat`.

## Running it

The reduce loop runs in **transform** mode; Ontolog is a pure
`(term, currentTime) -> MarvActionList` function and Marv owns the queue, clock,
and I/O. Two operational requirements (see the `ontolog-cli-gotchas` memory):

```bash
# calc_prelude.rw defines podman_bc_lp32_v0/concat_lp32 — required for containers.
# XDG_DATA_HOME avoids the podman-under-snap storage mismatch in this VS Code env.
XDG_DATA_HOME=/tmp/xdg scala-cli run ../../ontolog/src --main-class ontolog.Main -- \
    -r ../../ontolog/calc_prelude.rw -r marv.rw -t '((weather) $0)'
```

Validated end-to-end: `marvStop`, `currentTime` (→ real UTC), `wake` (→ kasa
`plug_on` Action), and `weather` (→ Danny WAV: *RIFF 16-bit mono 16 kHz* + a
timed SRT cue).

## Open gaps

- **Device actuation for `setPower`/`setLevel`** is still a spoken confirmation
  only; it could route to `plug_on`/`plug_off` by matching the on/off literal.
- **Recurring actions**: because `currentTime` now reduces eagerly (container),
  a follow-on that must bind the clock at *fire* time needs a deferred variant —
  not needed by the current verb set (all follow-ons are `marvStop`).
- **The Marv-side scheduler/renderer is wired in**: [marv_actions.py](../marv_actions.py)
  (s-expr parser + time evaluator), [action_queue.py](../action_queue.py) (heap
  queue), and [marv_scheduler.py](../marv_scheduler.py) (prints SRT, plays WAV,
  runs each `Action` via `--do`, reschedules follow-ons) are driven by
  [marv.py](../marv.py). Run it with `--text "…"` (no mic) or `--device N`.
  Relative `After` triggers are anchored to *schedule* time so reduction latency
  doesn't eat the duration.
