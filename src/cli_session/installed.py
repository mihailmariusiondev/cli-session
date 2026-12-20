"""Live traffic comes only from the installed copy of a CLI (a mise install, pinned to a pushed commit)."""
import os
import pwd
import sys
from pathlib import Path

from .errors import NotInstalled

# shortcut: mise's default data dir for the current user (not MISE_DATA_DIR or HOME, which an agent can set); another data dir needs this constant changed.
INSTALLS = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/share/mise/installs"


def require_installed():
    """Where this library lives says whether the CLI around it is the installed one: a checkout's venv, a copy, `uv run`, `python -m` or a
    hand-made venv put it elsewhere, whatever the launch line. Called before every paced turn and every connection."""
    here = Path(__file__).resolve()
    if not here.is_relative_to(INSTALLS):
        message = (f"refused, nothing was sent: this copy runs from {here.parent.parent}, not from a mise install. Run the installed command "
                   "(change the code, commit, push, bump the pin, `mise install`); a checkout runs only its offline test suite.")
        print(message, file=sys.stderr)  # a CLI that maps every OSError to "check your network" would hide it; stderr is the contract's diagnostics channel
        raise NotInstalled(message)
