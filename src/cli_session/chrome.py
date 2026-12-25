"""Read the user's Chrome profile from the files on disk: cookies, version, User-Agent. No browser is started and nothing is written to the profile."""
import os
import re
import time
from pathlib import Path

FALLBACK_MAJOR = 159  # used when the profile has no readable `Last Version`; never 0, so the User-Agent and the connection settings stay consistent with the profile's Chrome
CHROME_EPOCH = 11644473600  # seconds between 1601-01-01 (Chrome's clock) and 1970-01-01


def chrome_major(chrome_dir):
    """Major version of the Chrome whose user-data dir is `chrome_dir`."""
    try:
        return int(Path(chrome_dir, "Last Version").read_text().split(".")[0])
    except (OSError, ValueError):
        return FALLBACK_MAJOR


def user_agent(chrome_dir):
    return f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_major(chrome_dir)}.0.0.0 Safari/537.36"


def impersonation(chrome_dir):
    """curl_cffi's Chrome connection profile closest to (not above) the profile's Chrome; curl_cffi's newest "chrome" when none is that old."""
    from curl_cffi import requests as curl
    below = sorted(int(n[6:]) for n in curl.BrowserType.__members__ if re.fullmatch(r"chrome\d+", n) and int(n[6:]) <= chrome_major(chrome_dir))
    return f"chrome{below[-1]}" if below else "chrome"


def chrome_cookies(chrome_dir, domain, profile="Default"):
    """Cookies of `domain` (and its subdomains) in the profile `chrome_dir/profile`, as a list of {name, value, domain, path, secure, expires};
    [] when the profile or its store cannot be read. `expires` is Unix seconds, -1 for a session cookie. An expired cookie is left out, as Chrome
    itself does when it sends: its file copy can be older than the one a CLI saved."""
    from yt_dlp.cookies import extract_cookies_from_browser
    try:
        # The profile dir itself, never the user-data dir: yt-dlp would take the newest Cookies file of any profile.
        jar = extract_cookies_from_browser("chrome", os.path.join(chrome_dir, profile))
    except Exception:  # no such profile, locked or unreadable store: the caller falls back to its own stop
        return []
    domain = domain.lstrip(".")
    found = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path, "secure": bool(c.secure),
             "expires": c.expires // 1_000_000 - CHROME_EPOCH if c.expires and c.expires > 1e14 else c.expires or -1}  # yt-dlp hands over Chrome's raw microseconds since 1601
             for c in jar if c.domain.lstrip(".") == domain or c.domain.endswith("." + domain)]
    return [e for e in found if e["expires"] <= 0 or e["expires"] > time.time()]
