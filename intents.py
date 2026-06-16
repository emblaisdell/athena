"""Match a spoken command against printf-style formats and build Ontolog code.

The action config (actions.json) maps printf-like *format* strings to Ontolog
code *templates*:

    { "format": "turn %s the %s",  "code": "(setPower %s %s)" }
    { "format": "set a timer for %d seconds", "code": "(timerSeconds %d)" }

A format is compiled to a regex (`%s` -> a non-greedy text capture, `%d` -> an
integer capture). When a transcription matches, each capture is wrapped per the
README rule -- `%s` -> `(Utf8 "...")`, `%d` -> `(Numeral "...")` -- and dropped
into the code template's matching placeholder, in order.

Note: numbers are emitted as *quoted* decimal digits, e.g. `(Numeral "60")`.
`Numeral` is the decimal-ASCII text of a number (what speech yields), distinct
from `Int32` (the 4 raw bytes of a 32-bit int). Ontolog's s-expression reader
only ingests symbols, `$N` variables, and quoted byte-strings; a bare integer
token fails to deserialize. `Utf8`/`Numeral` are uppercase data-type
constructors, matched structurally by the marv.pho rewrites.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

# How each printf specifier is wrapped when substituted into the code template.
# Uppercase: these are data-type constructors, matched structurally in marv.pho.
STRING_WRAPPER = "Utf8"
NUMBER_WRAPPER = "Numeral"

_SPEC_RE = re.compile(r"%[sd]")
_PUNCT_RE = re.compile(r"[.,!?;:]")


def normalize(text: str) -> str:
    """Lowercase, drop sentence punctuation, and collapse whitespace.

    Applied to both the transcription and the format literals so that
    "Turn off the lights." matches the format "turn off the lights".
    """
    text = _PUNCT_RE.sub(" ", text.lower())
    return " ".join(text.split())


def _sexpr_quote(s: str) -> str:
    """Escape a Python string into an Ontolog quoted byte-string literal."""
    s = (s.replace("\\", "\\\\")
          .replace('"', '\\"')
          .replace("\n", "\\n")
          .replace("\t", "\\t"))
    return f'"{s}"'


def wrap_capture(spec: str, value: str) -> str:
    """Wrap one captured value according to its specifier (`%s` or `%d`)."""
    if spec == "%d":
        # Keep the digits verbatim (normalized to a canonical int form).
        return f'({NUMBER_WRAPPER} {_sexpr_quote(str(int(value)))})'
    return f'({STRING_WRAPPER} {_sexpr_quote(value)})'


@dataclass
class Action:
    format: str            # e.g. "set a timer for %d seconds"
    code: str              # e.g. "(timerSeconds %d)"
    regex: re.Pattern      # compiled, anchored matcher for the normalized format
    fmt_specs: list[str]   # specifiers in the format, in order
    code_specs: list[str]  # specifiers in the code template, in order

    @classmethod
    def build(cls, format: str, code: str) -> "Action":
        fmt_specs = _SPEC_RE.findall(format)
        code_specs = _SPEC_RE.findall(code)
        if fmt_specs != code_specs:
            raise ValueError(
                f"format/code specifiers disagree for {format!r}: "
                f"{fmt_specs} vs {code_specs}"
            )
        # Build a regex from the normalized format: escape literal chunks,
        # turn specifiers into capture groups.
        pattern, last = [], 0
        norm = normalize(format)
        for m in _SPEC_RE.finditer(norm):
            pattern.append(re.escape(norm[last:m.start()]))
            pattern.append(r"([+-]?\d+)" if m.group() == "%d" else r"(.+?)")
            last = m.end()
        pattern.append(re.escape(norm[last:]))
        regex = re.compile("^" + "".join(pattern) + "$")
        return cls(format, code, regex, fmt_specs, code_specs)

    def match(self, command: str) -> str | None:
        """Return the filled-in Ontolog code, or None if this action doesn't fit."""
        m = self.regex.fullmatch(normalize(command))
        if m is None:
            return None
        wrapped = [wrap_capture(spec, val)
                   for spec, val in zip(self.fmt_specs, m.groups())]
        # Replace the code template's specifiers left-to-right.
        out, i = [], 0
        for piece in _SPEC_RE.split(self.code):
            out.append(piece)
            if i < len(wrapped):
                out.append(wrapped[i])
                i += 1
        return "".join(out)


@dataclass
class ActionSet:
    startup: str | None
    shutdown: str | None
    actions: list[Action]

    @classmethod
    def load(cls, path: str) -> "ActionSet":
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        actions = [Action.build(a["format"], a["code"]) for a in cfg.get("actions", [])]
        return cls(startup=cfg.get("startup"), shutdown=cfg.get("shutdown"), actions=actions)

    def match(self, command: str) -> tuple[Action, str] | None:
        """Find the first action whose format matches; return it and its code."""
        for action in self.actions:
            code = action.match(command)
            if code is not None:
                return action, code
        return None
