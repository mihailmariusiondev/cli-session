"""The CLI contract's shared pieces (CONTRACT.md): the exit table, the JSON envelope, and the hint a usage error carries.
Stdlib only. A CLI imports `hint`, never copies it: the copies kept the faults fixed here."""
import argparse
import difflib
import re
import shlex
from os.path import commonprefix

EXIT = {0: "ok, preview or empty", 1: "local failure", 2: "usage", 3: "session or auth", 4: "upstream, drift or not found by key",
        5: "blocked or cooling down", 6: "sent, outcome unconfirmed"}


def envelope(exit_code, outcome, data=None, error=None):
    """The one JSON object every outcome prints. `error` is None on success, else error(...)."""
    return {"schema_version": 2, "ok": exit_code == 0, "outcome": outcome, "exit_code": exit_code, "data": data, "error": error}


def error(code, message, next_step, retryable=False, write_happened=False):
    return {"code": code, "message": message, "retryable": retryable, "write_happened": write_happened, "next_step": next_step}


def one_slip(a, b):
    """Is `b` one insertion, deletion, substitution or swap of neighbours away from `a`? A ratio also passed opposites (`--unread`, `--read`)."""
    n = len(commonprefix([a, b]))
    a, b = a[n:], b[n:]
    n = len(commonprefix([a[::-1], b[::-1]]))
    a, b = a[:len(a) - n], b[:len(b) - n]
    return max(len(a), len(b)) <= 1 or len(a) == 2 and a == b[::-1]


def hint(parser, argv, message):
    """next_step for an argparse error: the full corrected command when a valid word is one slip from the bad one, else the --help to run.
    shortcut: reads argparse's private _actions to find the options of the subcommand in argv; breaks if argparse renames it."""
    sub, path = parser, [parser.prog]
    for tok in argv:
        for a in sub._actions:
            if isinstance(a, argparse._SubParsersAction) and tok in a.choices:
                sub = a.choices[tok]
                path.append(tok)
                break
    bad = re.match(r"unrecognized arguments: (\S+)", message) or re.search(r"invalid choice: '([^']*)'", message)
    if bad:
        word = bad[1].split("=")[0]
        if message.startswith("unrecognized") and word.startswith("-"):  # `--sort=-price` is a bad value, not a flag
            at = next((i for i, t in enumerate(argv) if t.split("=")[0] == word), None)
            # a bad flag followed by a value only matches flags that take one (`--feilds a,b` is not `--fresh a,b`)
            valued = at is not None and ("=" in argv[at] or at + 1 < len(argv) and not argv[at + 1].startswith("-"))
            pool = [s for a in sub._actions if not valued or a.nargs != 0 for s in a.option_strings]
        else:
            pool = re.sub(r"['\"]", "", (re.search(r"choose from (.*)\)", message) or [None, ""])[1]).split(", ")
        # difflib ranks them without the dashes, and drops a short word where one slip is most of it (`-x`, `-o`)
        names = {s.lstrip("-"): s for s in pool if one_slip(word, s)}
        close = difflib.get_close_matches(word.lstrip("-"), names, 1)
        if close and len(names) == 1:  # two words one slip away can be opposites (`--mix-price`): no guess
            right, named = names[close[0]], re.match(r"argument (-\S+):", message)
            flags, flag, fixed = named[1].split("/") if named else [], None, []  # the same bad value under another flag is not an error
            for t in argv:
                flag = t if t.startswith("-") else flag
                if t.split("=")[0] == word and (flag in flags if flags else word.startswith("-") or right not in fixed):  # a command: once, never in the user's text
                    t = right + t[len(word):]
                elif t in [f"{f}={word}" for f in flags]:
                    t = t[:-len(word)] + right
                fixed.append(t)
            if fixed != list(argv):
                return "Did you mean `%s`?" % shlex.join([parser.prog] + fixed)
    return f"Run `{' '.join(path)} --help`."
