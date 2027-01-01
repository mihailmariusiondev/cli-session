"""One state file per site: cool-down (until, reason) and last request, under flock so one command talks to the site at a time. And one count per
website and account of what every program asks it, with the caps read from a file."""
import fcntl
import json
import random
import sys
import time
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path

from .errors import Busy, CoolingDown
from .installed import require_installed
from .jar import save_jar

# {site: {"day": n, "24h": n, "hour": n, "10min": n, "30s": n, "weights": {kind: n}}}: every figure is the user's, none is in the code
CAPS = Path.home() / ".config/cli-session/caps.json"
COUNTS = Path.home() / ".local/state/cli-session/counts"
SPANS = {"day": None, "24h": 86400, "hour": 3600, "10min": 600, "30s": 30}  # "day" is since local midnight, the others end now
KEEP = 8 * 86400  # a week of counts stays readable, to choose a site's figure from what it stood
NAP = 60  # the longest sleep at a cap: a changed figure or a cool-down written meanwhile is seen within it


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


def midnight(at, days=0):
    day = time.localtime(at)
    return time.mktime((day.tm_year, day.tm_mon, day.tm_mday + days, 0, 0, 0, 0, 0, -1))


def seconds_to_room(spent, now, window, cap, need):
    """How long until `need` more fits under `cap` in the window; 0 when it does now. An empty window takes anything: what weighs more than its
    cap would otherwise never go."""
    start = midnight(now) if window == "day" else now - SPANS[window]
    inside = sorted((at, weight) for at, weight in spent if at > start)
    used = sum(weight for _, weight in inside)
    if not used or used + need <= cap:
        return 0
    if window == "day":
        return midnight(now, 1) - now
    for at, weight in inside:
        used -= weight
        if used + need <= cap:
            break
    return at - start  # the last one when even an empty window is short: then it goes


class Count:
    """What every program asks one website with one account, in one total over all processes. `Pacer(..., count=Count(site, account))` adds each
    paced request; a program that asks the site some other way (a page in a browser) calls `take` itself. Whoever would pass a cap waits for the
    others; a site with no figure is counted and never held."""

    def __init__(self, site, account="", caps=None):
        """`caps`: a file of the same shape as CAPS kept elsewhere: it must exist, and a site's other entries in it are left alone (in CAPS an entry
        that is no window is a mistake). A figure may be written [value, "what it is"]."""
        self.site, self.caps = site, caps
        self.path = COUNTS / f"{'.'.join(filter(None, (site, account)))}.json"

    def figures(self):
        """(cap of each window that has one, weight of each kind that is not 1), read again at every take: a changed figure counts at once."""
        def plain(value):
            return value[0] if isinstance(value, list) else value
        try:
            found = json.loads(Path(self.caps or CAPS).read_text()).get(self.site, {})
            found = {name: plain(value) for name, value in found.items()}
            caps = {window: found[window] for window in SPANS if window in found}
            weights = {kind: plain(value) for kind, value in found.get("weights", {}).items()}
            if not all(isinstance(figure, (int, float)) for figure in (*caps.values(), *weights.values())):
                raise ValueError(f"a figure of {self.site} is not a number")
            if not all(cap > 0 for cap in caps.values()):
                raise ValueError(f"a cap of {self.site} is not above 0: leave the window out to have none")
            if not self.caps and (unknown := set(found) - set(SPANS) - {"weights"}):
                raise ValueError(f"{self.site} has no window called {', '.join(sorted(unknown))}")
        except FileNotFoundError:
            if self.caps:
                raise
            return {}, {}
        except (ValueError, TypeError, AttributeError, IndexError) as e:
            raise OSError(f"{self.caps or CAPS} cannot be read as caps: {e}") from None
        return caps, weights

    def spent(self):
        """[time, weight] of each request counted."""
        try:
            rows = json.loads(self.path.read_text())
            if not (isinstance(rows, list) and all(isinstance(row, list) and len(row) == 2 and all(isinstance(x, (int, float)) for x in row) for row in rows)):
                raise ValueError("not a list of [time, weight]")
        except FileNotFoundError:
            return []
        except ValueError as e:
            raise OSError(f"{self.path} cannot be read: {e}") from None
        return rows

    def nap(self, delay, deadline, told):
        """One nap, of NAP at most, of a wait at a cap that has `delay` to go. Busy when that is past the caller's `deadline`; says the wait once."""
        if deadline is not None and time.time() + delay > deadline:
            raise Busy(time.time() + delay)
        if not told:
            print(f"cli-session: {self.site} is at its limit; waiting {delay / 60:.0f} min", file=sys.stderr)
        time.sleep(min(delay, NAP))
        return True

    def take(self, kind="request", n=1, *, wait=True, done=None, deadline=None, over_cap=False):
        """Adds `n` of `kind` when every window has room, and returns 0. Else it sleeps until there is room and adds them; with `wait=False` it adds
        nothing and returns the seconds to wait.
        `done()`: the Unix times of what the site itself shows as done (the mails in Sent). They are then the count, one each, plus what was taken
        after the newest of them and is still on its way: what the user does by hand is counted, and never held.
        `deadline`: the Unix time a wait may last to, the same one for a try and its retries: no room by then raises Busy.
        `over_cap`: counted and let go at once, cap or no cap: for what must happen, like the read that proves a write already made."""
        shown, told = None, False
        while True:
            caps, weights = self.figures()
            need = n * weights.get(kind, 1)
            with Pacer(self.path.with_suffix(".lock")).locked():
                now = time.time()
                taken = self.spent()
                spent = [row for row in taken if row[0] <= now]  # dated later than now: the clock was set back
                if done:
                    if shown is None:
                        shown = list(done())
                    spent = [[at, 1] for at in shown] + [row for row in spent if int(row[0]) > max(shown, default=0)]  # such a record may keep whole seconds
                delay = max((seconds_to_room(spent, now, window, cap, need) for window, cap in caps.items()), default=0)
                if not delay or over_cap:
                    save_jar(self.path, [row for row in taken if row[0] > now - KEEP] + [[now, need]])
                    return 0
            if not wait:
                return delay
            told = self.nap(delay, deadline, told)
            if delay <= NAP:
                shown = None  # the next try may add: ask the site's record again, not at every nap


class Pacer:
    def __init__(self, path, interval=(1.0, 3.0), count=None):
        """`interval` = (low, high) seconds: a request waits until a random point of it has passed since the last response.
        `count`: the `Count` of the site and account, shared with the other programs that ask them."""
        self.path, self.interval, self.count = Path(path), interval, count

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
    def turn(self, kind="request", *, deadline=None, over_cap=False):
        """The lock is held for the whole request. Refuses (CoolingDown) during a cool-down, waits out the interval and yields
        `cool(reason, retry_after=None)`, which writes a cool-down for every later command. If the site's `count` is at a cap for one `kind`, it
        waits with the lock free, so that what still fits and `halt` go ahead, and starts again from the cool-down; `deadline` and `over_cap` as in
        `Count.take` (neither gets through a cool-down). Raises NotInstalled before touching the state when this is not the installed copy: every
        CLI's paced request goes through here, whatever its transport."""
        require_installed()
        told = False
        while True:
            with self.locked() as f:
                state = read_state(f)
                if state["until"] > time.time():
                    raise CoolingDown(state)
                time.sleep(max(0, state["last"] + random.uniform(*self.interval) - time.time()))
                delay = self.count.take(kind, wait=False, over_cap=over_cap) if self.count else 0
                if not delay:

                    def cool(reason, retry_after=None):
                        state.update(until=time.time() + cooldown_seconds(retry_after), reason=reason)

                    try:
                        yield cool
                    finally:
                        state["last"] = time.time()
                        write_state(f, state)
                    return
            told = self.count.nap(delay, deadline, told)

    def halt(self, reason, retry_after=None):
        """A durable stop found outside a request (a drift check, a waiting room): same file, same lock."""
        with self.locked() as f:
            state = read_state(f)
            state.update(until=time.time() + cooldown_seconds(retry_after), reason=reason)
            write_state(f, state)
