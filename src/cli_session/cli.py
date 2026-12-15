"""The CLI contract's shared pieces (CONTRACT.md): the exit table, the JSON envelope, and the hint a usage error carries.
Stdlib only. A CLI that does not depend on cli-session copies `hint` (it is one function)."""
import argparse
import difflib
import re
import shlex

EXIT = {0: "ok, preview or empty", 1: "local failure", 2: "usage", 3: "session or auth", 4: "upstream, drift or not found by key",
        5: "blocked or cooling down", 6: "sent, outcome unconfirmed"}


def envelope(exit_code, outcome, data=None, error=None):
    """The one JSON object every outcome prints. `error` is None on success, else error(...)."""
    return {"schema_version": 2, "ok": exit_code == 0, "outcome": outcome, "exit_code": exit_code, "data": data, "error": error}


def error(code, message, next_step, retryable=False, write_happened=False):
    return {"code": code, "message": message, "retryable": retryable, "write_happened": write_happened, "next_step": next_step}


def hint(parser, argv, message):
    """next_step for an argparse error: the full corrected command when a valid word is close to the bad one, else the --help to run.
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
        if word.startswith("-"):
            at = next((i for i, t in enumerate(argv) if t.split("=")[0] == word), None)
            # a bad flag followed by a value only matches flags that take one (`--feilds a,b` is not `--fresh a,b`)
            valued = at is not None and ("=" in argv[at] or at + 1 < len(argv) and not argv[at + 1].startswith("-"))
            pool = [s for a in sub._actions if not valued or a.nargs != 0 for s in a.option_strings]
        else:
            pool = re.sub(r"['\"]", "", (re.search(r"choose from (.*)\)", message) or [None, ""])[1]).split(", ")
        close = difflib.get_close_matches(word, pool, 1, 0.6)
        if close:
            return "Did you mean `%s`?" % shlex.join([parser.prog] + [close[0] + t[len(word):] if t.split("=")[0] == word else t for t in argv])
    return f"Run `{' '.join(path)} --help`."
