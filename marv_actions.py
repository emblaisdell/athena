"""Parse a reduced Ontolog MarvActionList into scheduled MarvActions.

Ontolog reduces a spoken command (in transform mode) to:

    (MarvActionList
        (Cons (MarvAction
                  (UTCTime <time>)
                  (CaptionedText (Ext:wav <bytes>) (Ext:srt <bytes>))
                  <Action>
                  (Term <follow-on>))
              ...
              (Nil)))

Byte-strings come back content-addressed as `(#<sha256>)`; the bytes live at
`$ONTOLOG_HOME/<hash>.bin` (default `~/.local/share/ontolog`). Trigger times are
a small symbolic algebra — `(UTCTime <iso>)`, `(After <t> <dur>)`, `(Seconds
(Int n))`, `(Minutes (Int n))` — that this module evaluates to a Unix epoch (the
time math Ontolog leaves for Marv; see ontolog/README.md).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

# An s-expression is a token string (atom) or a list of s-expressions.
Sexpr = "str | list"

_EMPTY_LIST = "(MarvActionList (Nil))"


# --- s-expression reader ----------------------------------------------------
def _tokenize(text: str) -> list[str]:
    toks: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c in "()":
            toks.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            toks.append(text[i:j])  # keep the quotes; this is a string atom
            i = j
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '()"':
                j += 1
            toks.append(text[i:j])
            i = j
    return toks


def parse_sexpr(text: str):
    """Parse the first complete s-expression in *text*."""
    toks = _tokenize(text)
    pos = 0

    def read():
        nonlocal pos
        tok = toks[pos]
        if tok == "(":
            pos += 1
            out = []
            while toks[pos] != ")":
                out.append(read())
            pos += 1  # consume ')'
            return out
        if tok == ")":
            raise ValueError("unexpected ')'")
        pos += 1
        return tok

    if not toks:
        raise ValueError("empty s-expression")
    return read()


def dumps(node) -> str:
    """Re-serialize a parsed node back to s-expression text."""
    if isinstance(node, list):
        return "(" + " ".join(dumps(x) for x in node) + ")"
    return node


def _head(node) -> str:
    return node[0] if isinstance(node, list) and node else node


def _unwrap(node):
    """Peel single-element wrapper lists, e.g. `(#hash)` -> `#hash`."""
    while isinstance(node, list) and len(node) == 1:
        node = node[0]
    return node


# --- byte / time resolution -------------------------------------------------
def default_data_dir() -> str:
    env = os.environ.get("ONTOLOG_HOME")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".local", "share", "ontolog")


def _unescape(s: str) -> str:
    return (s.replace('\\"', '"').replace("\\n", "\n")
             .replace("\\t", "\t").replace("\\\\", "\\"))


def resolve_bytes(node, data_dir: str) -> bytes:
    """Resolve a value node (`(#hash)`, `#hash`, or `"literal"`) to bytes."""
    atom = _unwrap(node)
    if not isinstance(atom, str):
        raise ValueError(f"expected a byte-string atom, got {atom!r}")
    if atom.startswith("#"):
        with open(os.path.join(data_dir, f"{atom[1:]}.bin"), "rb") as f:
            return f.read()
    if atom.startswith('"') and atom.endswith('"'):
        return _unescape(atom[1:-1]).encode("utf-8")
    return atom.encode("utf-8")


def _parse_utc(b: bytes) -> float:
    """Parse a timezone-naive ISO-8601 UTC timestamp into a Unix epoch."""
    dt = datetime.strptime(b.decode("utf-8").strip(), "%Y-%m-%dT%H:%M:%S")
    return dt.replace(tzinfo=timezone.utc).timestamp()


def _eval_duration(node, data_dir: str) -> float:
    """(Seconds (Numeral n)) / (Minutes (Numeral n)) / (Hours (Numeral n)) ->
    seconds. The inner Numeral is the decimal-ASCII text of the count."""
    unit = _head(node)
    count = int(resolve_bytes(node[1][1], data_dir).decode("utf-8"))
    scale = {"Seconds": 1, "Minutes": 60, "Hours": 3600}.get(unit)
    if scale is None:
        raise ValueError(f"unknown duration unit {unit!r}")
    return count * scale


def eval_time(node, data_dir: str) -> float:
    """Evaluate a time expression to a Unix epoch (seconds).

    `currentTime` reduces straight to `(UTCTime <iso bytes>)`, so UTCTime wraps a
    timestamp byte-string; `(After (UTCTime ..) (Seconds ..))` offsets it.
    """
    h = _head(node)
    if h == "UTCTime":
        inner = node[1]
        if isinstance(_unwrap(inner), str):       # wraps a raw timestamp byte-string
            return _parse_utc(resolve_bytes(inner, data_dir))
        return eval_time(inner, data_dir)          # legacy: (UTCTime (UTC ..))
    if h == "UTC":
        return _parse_utc(resolve_bytes(node[1], data_dir))
    if h == "After":
        # Anchor relative offsets to *schedule* time, not the engine's clock read
        # baked in during reduction: TTS/clock containers add seconds of latency,
        # so a "5 second" timer must still be 5s from when it's queued (and must
        # land after its companion "started" action). The embedded base time
        # (node[1]) is the engine's reduction-time now, discarded as stale.
        return time.time() + _eval_duration(node[2], data_dir)
    raise ValueError(f"cannot evaluate time expression headed by {h!r}")


# --- the parsed action ------------------------------------------------------
@dataclass
class MarvAction:
    trigger: float           # Unix epoch when Marv should fire this action
    wav: bytes               # audio to play over the speakers (b"" = silent)
    srt: str                 # caption to print to the terminal ("" = none)
    action: str              # s-expr of the Action term, run via Ontolog --do
    followon: str | None     # s-expr of the follow-on MarvActionList, or None

    @property
    def is_silent(self) -> bool:
        return not self.wav

    @property
    def has_caption(self) -> bool:
        return bool(self.srt)


def _cons_to_list(node) -> list:
    """Flatten a (Cons a (Cons b (Nil))) chain into [a, b]."""
    out = []
    while isinstance(node, list) and _head(node) == "Cons":
        out.append(node[1])
        node = node[2]
    return out


def _find_marv_action_list(tree):
    """Locate the (MarvActionList ...) node, unwrapping a transform's
    `((0 <term>))` substitution envelope if present."""
    if isinstance(tree, list) and _head(tree) == "MarvActionList":
        return tree
    if isinstance(tree, list):
        for child in tree:
            found = _find_marv_action_list(child)
            if found is not None:
                return found
    return None


def _parse_action(node, data_dir: str) -> MarvAction:
    # node = (MarvAction (UTCTime ..) (CaptionedText (Ext:wav h) (Ext:srt h)) <Action> (Term ..))
    _, time_node, caption_node, action_node, term_node = node
    wav = resolve_bytes(caption_node[1][1], data_dir)        # (Ext:wav <h>)
    srt = resolve_bytes(caption_node[2][1], data_dir).decode("utf-8")  # (Ext:srt <h>)

    follow_node = term_node[1]                               # (Term <follow-on>)
    followon = None if dumps(follow_node) == _EMPTY_LIST else dumps(follow_node)

    return MarvAction(
        trigger=eval_time(time_node, data_dir),
        wav=wav,
        srt=srt,
        action=dumps(action_node),
        followon=followon,
    )


def parse_marv_action_list(text: str, data_dir: str | None = None) -> list[MarvAction]:
    """Parse a reduced MarvActionList s-expression into MarvActions, in order."""
    data_dir = data_dir or default_data_dir()
    tree = parse_sexpr(text)
    ml = _find_marv_action_list(tree)
    if ml is None:
        raise ValueError("no (MarvActionList ...) found in input")
    return [_parse_action(e, data_dir) for e in _cons_to_list(ml[1])]
