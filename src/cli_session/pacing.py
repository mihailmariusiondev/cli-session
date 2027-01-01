"""One state file per site: cool-down (until, reason) and last request, under flock so one command talks to the site at a time."""
import fcntl
import json
import random
import time
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path

from .errors import CoolingDown
from .installed import require_installed


def retry_after_seconds(value, default=None):
    """The one reader of Retry-After: seconds from now that it asks for (a count or an HTTP date; 0 for a date gone by), `default` when it is
    absent or unreadable. A CLI adds its own floor and default, never its own parser."""
    raw = "" if value is None else str(value).strip()
    try:
        delay = float(raw) if raw.replace(".", "", 1).isdecimal() else parsedate_to_datetime(raw).timestamp() - time.time()
    except (TypeError, ValueError, OverflowError):
        return default
    return default if delay == float("inf") else max(0, delay)


def cooldown_seconds(retry_after):
    """Retry-After as a cool-down: at least 60 s; one hour when the site gave none."""
    return max(60, retry_after_seconds(retry_after or None, 3600))


def read_state(f):
    f.seek(0)
    try:
        data = json.loads(f.read())
    except ValueError:
        data = {}
    if not isinstance(data, dict):  # an older bare timestamp
        data = {"until": data}
    return {"until": float(data.get("until") or 0), "reason": data.get("reason"), "last": float(data.get("last") or 0)}


def write_state(f, state):
    f.seek(0)
    f.truncate()
    f.write(json.dumps(state))
    f.flush()


class Pacer:
    def __init__(self, path, interval=(1.0, 3.0)):
        """`interval` = (low, high) seconds: a request waits until a random point of it has passed since the last response."""
        self.path, self.interval = Path(path), interval

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.path.open("a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield f

    def state(self):
        """Current state without the lock (for status output)."""
        try:
            with self.path.open() as f:
                return read_state(f)
        except OSError:
            return {"until": 0.0, "reason": None, "last": 0.0}

    @contextmanager
    def turn(self):
        """The lock is held for the whole request. Refuses (CoolingDown) during a cool-down, waits out the interval, and yields
        `cool(reason, retry_after=None)`, which writes a cool-down for every later command. Raises NotInstalled before touching the state when
        this is not the installed copy: every CLI's paced request goes through here, whatever its transport."""
        require_installed()
        with self.locked() as f:
            state = read_state(f)
            if state["until"] > time.time():
                raise CoolingDown(state)
            time.sleep(max(0, state["last"] + random.uniform(*self.interval) - time.time()))

            def cool(reason, retry_after=None):
                state.update(until=time.time() + cooldown_seconds(retry_after), reason=reason)

            try:
                yield cool
            finally:
                state["last"] = time.time()
                write_state(f, state)

    def halt(self, reason, retry_after=None):
        """A durable stop found outside a request (a drift check, a waiting room): same file, same lock."""
        with self.locked() as f:
            state = read_state(f)
            state.update(until=time.time() + cooldown_seconds(retry_after), reason=reason)
            write_state(f, state)
