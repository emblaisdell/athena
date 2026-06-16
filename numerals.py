"""Convert spoken English number words into numerals.

Whisper transcribes "set a timer for sixty seconds", but the format strings in
actions.json are written with `%d` and expect digits. This module rewrites runs
of number-words ("sixty", "one hundred twenty five") into their numeral form
("60", "125") so the printf-style matcher can pull them out cleanly.

Only number-word *runs* are touched; the surrounding words are left verbatim.
"""

from __future__ import annotations

import re

# Single words worth 0-19 and the round tens.
_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

# Multipliers. "hundred" multiplies the current group; the rest close a group.
_MULTIPLIERS = {"hundred": 100}
_SCALES = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}

_NUMBER_WORDS = set(_UNITS) | set(_MULTIPLIERS) | set(_SCALES)
# "and" is glue inside a number ("one hundred and five"); never a number alone.
_GLUE = {"and"}


def _run_to_int(words: list[str]) -> int:
    """Collapse a list of number-words (no glue) into a single integer."""
    total = 0      # closed-out scale groups (thousands, millions, ...)
    group = 0      # the group currently being built
    for w in words:
        if w in _UNITS:
            group += _UNITS[w]
        elif w in _MULTIPLIERS:
            # "hundred" with no preceding unit means "one hundred".
            group = (group or 1) * _MULTIPLIERS[w]
        elif w in _SCALES:
            total += (group or 1) * _SCALES[w]
            group = 0
    return total + group


def english_to_numerals(text: str) -> str:
    """Replace each maximal run of number-words in ``text`` with its numeral.

    >>> english_to_numerals("set a timer for sixty seconds")
    'set a timer for 60 seconds'
    >>> english_to_numerals("dim to one hundred and five")
    'dim to 105'
    >>> english_to_numerals("turn off the lights")
    'turn off the lights'
    """
    # Keep word/space/other tokens so we can rebuild spacing faithfully.
    tokens = re.findall(r"[A-Za-z']+|[^A-Za-z']+", text)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.lower() in _NUMBER_WORDS:
            # Greedily consume a run of number-words, allowing interior glue
            # ("and") and the whitespace tokens between words.
            run: list[str] = []
            j = i
            last_number_end = i  # index just past the last real number word
            while j < len(tokens):
                low = tokens[j].lower()
                if low in _NUMBER_WORDS:
                    run.append(low)
                    j += 1
                    last_number_end = j
                elif low in _GLUE or tokens[j].strip() == "":
                    # glue word or whitespace: tentatively continue the run
                    j += 1
                else:
                    break
            out.append(str(_run_to_int(run)))
            i = last_number_end
        else:
            out.append(tok)
            i += 1
    return "".join(out)


if __name__ == "__main__":
    import doctest
    fails = doctest.testmod(verbose=False).failed
    for sample in [
        "set a timer for sixty seconds",
        "turn off the kitchen light",
        "play twenty one pilots",
        "dim the lights to one hundred and five",
        "wait two thousand twenty five milliseconds",
    ]:
        print(f"{sample!r:50} -> {english_to_numerals(sample)!r}")
    raise SystemExit(1 if fails else 0)
