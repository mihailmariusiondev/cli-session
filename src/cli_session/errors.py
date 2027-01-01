"""Typed stops a CLI maps to its own envelope by `exit_code`: LoggedOut 3, Blocked, CoolingDown and Busy 5, and 6 for the first two when they answered a
write that may have landed (`write_happened` "unknown")."""


class NotInstalled(OSError):
    """A live request from code that is not a mise install (a checkout, a copy, a scratch venv). An OSError on purpose: every CLI already
    turns an OSError from its connection into its one envelope, and the message tells the agent what to run instead."""


class SessionError(Exception):
    exit_code = 3

    def __init__(self, reply=None, write_happened=False):
        super().__init__(type(self).__name__)
        self.reply = reply  # the Reply that caused it, when there was one
        self.write_happened = write_happened  # "unknown" when the refused request was a write that may have landed (CONTRACT rule 4)
        if write_happened == "unknown":
            self.exit_code = 6


class LoggedOut(SessionError):
    """The site treats us as signed out and no renewal from Chrome helped (or the request was a write). Exit 6 when the answer does not prove the write was refused."""


class Blocked(SessionError):
    """The site refused us (challenge, rate limit, or the CLI's own reason); the cool-down is already written. Exit 6 when it refused a write."""
    exit_code = 5

    def __init__(self, verdict, reply=None, write_happened=False):
        super().__init__(reply, write_happened)
        self.verdict = verdict


class CoolingDown(Blocked):
    """An earlier refusal's cool-down is still running; nothing was sent."""

    def __init__(self, state):
        super().__init__(state["reason"] or "cooling_down")
        self.until, self.reason = state["until"], state["reason"]


class Busy(CoolingDown):
    """The site's count has no room before the caller's deadline; nothing was sent and the site said nothing. `until`: when there is room."""

    def __init__(self, until):
        super().__init__({"reason": "busy", "until": until})
