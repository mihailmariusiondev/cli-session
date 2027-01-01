"""Session code every own CLI of a site needs: Chrome-profile cookies, a connection that uses the user's Chrome session, request classification with one renewal, pacing and cool-down."""
import importlib

from .chrome import FALLBACK_MAJOR, chrome_cookies, chrome_major, impersonation, user_agent
from .errors import Blocked, Busy, CoolingDown, LoggedOut, NotInstalled, SessionError
from .installed import require_installed
from .jar import entries_from_jar, jar_from_entries, read_jar, renew_from_chrome, save_jar
from .pacing import Pacer
from .signin import sign_in_chrome


def __getattr__(name):
    """The connection's names load on first use: curl_cffi is most of the import, and `--help`, `doctor` and CLIs with their own transport never need it."""
    if name not in ("Reply", "Session", "default_classify", "send", "session"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    session = importlib.import_module(".session", __name__)
    return session if name == "session" else getattr(session, name)
