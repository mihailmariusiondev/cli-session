# cli-session

Session code for unofficial site CLIs, so each one stops carrying its own copy: cookies and User-Agent read from the user's Chrome profile files, a connection that uses the user's Chrome session, request classification with one renewal, pacing and cool-down. Version 0.2.0, [MIT licensed](LICENSE).

The contract these CLIs follow, and the recipe for building one from a website, is in [CONTRACT.md](CONTRACT.md); `cli_session.cli` holds its exit table, envelope and usage-error hint.

## Install

```toml
dependencies = ["cli-session @ git+https://github.com/mihailmariusiondev/cli-session@<commit>"]
```

With hatchling as the build backend, add `[tool.hatch.metadata]` `allow-direct-references = true` to the consumer's `pyproject.toml`.

## Use

```python
from cli_session import Pacer, Session, Blocked, LoggedOut, CoolingDown, renew_from_chrome, user_agent

chrome = "/path/to/chrome-user-data-dir"      # holds Default/Cookies and "Last Version"
jar = "/path/to/state/cookies.json"            # saved 0600, atomically
site = Session(Pacer("/path/to/state/pace.json", interval=(1, 3)), jar, chrome,
               renew=lambda: renew_from_chrome(jar, chrome, "example.test", names={"session"}))
reply = site.request("GET", "https://example.test/api", {"User-Agent": user_agent(chrome)})
```

- `request` classifies the answer with `classify(reply)`: `"ok"`, `"logged_out"`, `"challenge"`, `"rate_limited"`, or any other string as a block reason. The default marks `cf-mitigated`, a captcha page, 401 and 403/429.
- A signed-out answer to an idempotent request (a GET unless `idempotent=` says otherwise) calls `renew()` once; if it returns true the request is sent once more. A write is never repeated; one sent as a GET needs `idempotent=False`. If another command renewed the session meanwhile (the mark in `<jar>.renewed`), the read is repeated with it and nothing is renewed twice.
- `seen=reply.headers` (or the `etag` and `last-modified` you kept) asks a GET only for what changed: a Reply with status 304 means nothing did.
- `sign_in=` is the step after `renew()`, for when Chrome's own session is over too: `sign_in_chrome(jar, "https://example.test/account", "example.test", item="<Bitwarden id>", start=["<command that makes sure Chrome runs>"], names=..., same_account=...)` opens that page in a background tab of the running Chrome (`cdp`, port 9222), waits for the site to let it in by itself, else fills the site's form once with the login from the open Bitwarden vault (`bw`), and copies the cookies. The page must show its password form only to who is signed out. It stops at a captcha. Tries are spaced in `<jar>.signin`: 24 hours after a captcha or a refused login, 10 minutes after anything else, a success included; the reason goes to stderr.
- `Session.revive(name)` runs the same two steps for a jar that lacks the cookie `name`.
- A block writes the cool-down (`Retry-After`, at least 60 s, one hour when absent) and raises `Blocked` (`exit_code` 5; 6 with `write_happened` `"unknown"` when the refused request was a write, which may have landed). While it runs every command gets `CoolingDown` without sending anything. Anything signed out for good raises `LoggedOut` (`exit_code` 3; also 6 with `"unknown"` on a write, unless the answer was a 401 or a redirect and no challenge); a dead network or a body cut half-way raises `OSError`, except a cut 403 or 429, which is a block all the same.
- `pacing.retry_after_seconds(value, default)` is the one reader of `Retry-After`, for a CLI with its own transport.
- `Pacer` keeps `until`, `reason` and `last` in one file under `flock`: one request at a time across processes, spaced by `interval`. `Pacer.turn()` and `Session.send()` serve flows that are not one plain request (a sign-in), `Pacer.halt()` writes a cool-down found outside a request.
- `renew_from_chrome(path, chrome_dir, domain, names=..., same_account=...)` copies the profile's cookies into the jar file when they differ; `same_account(saved, fresh)` can refuse a swap to another account; it is always asked, with `saved` empty when the jar holds none of those cookies.
- `chrome_cookies(chrome_dir, domain, profile="Default")` reads the cookie store of that profile through yt-dlp's reader (Chrome's microsecond expiry converted to Unix seconds); expired cookies are left out; the profile is never written.
- `user_agent` and `impersonation` use the user's Chrome session and version, taken from `Last Version` (Chrome 159 when unreadable, never 0). Requests ignore proxy variables of the environment.
