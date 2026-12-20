"""Session code every own CLI of a site needs: Chrome-profile cookies, a connection that uses the user's Chrome session, request classification with one renewal, pacing and cool-down."""
from .chrome import FALLBACK_MAJOR, chrome_cookies, chrome_major, impersonation, user_agent
from .errors import Blocked, CoolingDown, LoggedOut, NotInstalled, SessionError
from .installed import require_installed
from .jar import entries_from_jar, jar_from_entries, read_jar, renew_from_chrome, save_jar
from .pacing import Pacer
from .session import Reply, Session, default_classify, send
