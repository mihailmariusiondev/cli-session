"""Cookie entries ({name, value, domain, path, secure, expires}) on disk and in a stdlib CookieJar; renewal from the user's Chrome."""
import http.cookiejar
import json
import os
from pathlib import Path

from .chrome import chrome_cookies


def save_jar(path, entries):
    """Atomic 0600 write (a crash never leaves half a jar); the parent dir is 0700."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + ".part")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(entries, f)
    os.replace(tmp, path)


def read_jar(path):
    """The saved entries; [] when there is no readable jar."""
    try:
        entries = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return []
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def jar_from_entries(entries):
    jar = http.cookiejar.CookieJar()
    for e in entries:
        domain, expires = e["domain"], e.get("expires")
        jar.set_cookie(http.cookiejar.Cookie(0, e["name"], e["value"], None, False, domain, True, domain.startswith("."), e.get("path", "/"), True,
                                             bool(e.get("secure")), expires if expires and expires > 0 else None, not expires or expires <= 0, None, None, {}))
    return jar


def entries_from_jar(jar):
    return [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path, "secure": c.secure, "expires": c.expires if c.expires else -1} for c in jar]


def renew_from_chrome(path, chrome_dir, domain, *, names=None, profile="Default", same_account=None):
    """Put the user's Chrome cookies for `domain` (only those called `names`, if given) into the jar file at `path`, replacing same-named ones.
    True only when Chrome holds a value the jar lacks (the same one cannot help). `same_account(saved, fresh)` may refuse the swap, so
    another account in that Chrome never replaces this one. It gets both entry lists and is always asked: `saved` is [] on the first session and also
    after a signed-out answer deleted the login cookies, which the jar alone cannot tell apart; a hook with no account on record accepts."""
    return adopt(path, chrome_cookies(chrome_dir, domain, profile), names=names, same_account=same_account)


def adopt(path, fresh, *, names=None, same_account=None):
    """Fresh cookies into the jar file, under the rules of `renew_from_chrome`."""
    fresh = [e for e in fresh if names is None or e["name"] in names]
    saved = read_jar(path)
    old = [e for e in saved if names is None or e["name"] in names]
    if not fresh or {e["value"] for e in fresh} <= {e["value"] for e in old}:
        return False
    if same_account and not same_account(old, fresh):
        return False
    save_jar(path, [e for e in saved if e["name"] not in {f["name"] for f in fresh}] + fresh)
    return True
