"""Typed stops a CLI maps to its own envelope: Blocked and CoolingDown are exit 5, LoggedOut is the CLI's session-required exit."""


class NotInstalled(OSError):
    """A live request from code that is not a mise install (a checkout, a copy, a scratch venv). An OSError on purpose: every CLI already
    turns an OSError from its connection into its one envelope, and the message tells the agent what to run instead."""


class SessionError(Exception):
    def __init__(self, reply=None):
        super().__init__(type(self).__name__)
        self.reply = reply  # the Reply that caused it, when there was one


class LoggedOut(SessionError):
    """The site treats us as signed out and no renewal from Chrome helped (or the request was a write)."""


class Blocked(SessionError):
    """The site refused us (challenge, rate limit, or the CLI's own reason); the cool-down is already written."""
    exit_code = 5

    def __init__(self, verdict, reply=None):
        super().__init__(reply)
        self.verdict = verdict


class CoolingDown(Blocked):
    """An earlier refusal's cool-down is still running; nothing was sent."""

    def __init__(self, state):
        super().__init__(state["reason"] or "cooling_down")
        self.until, self.reason = state["until"], state["reason"]
