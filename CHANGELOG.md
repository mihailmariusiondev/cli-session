# Changelog

## 0.2.0

Nothing a caller of 0.1.0 uses changed its name. One answer did: `cooldown_seconds("1.5")` is now 60 (a `Retry-After` with a decimal point was not read and gave one hour). A consumer moves its pin when it wants the following.

- `Session.request(..., seen=reply.headers)`: a GET whose last answer had an `ETag` or a `Last-Modified` asks only for what changed; 304 comes back as a Reply, never judged by `classify`.
- `cli_session.pacing.retry_after_seconds(value, default)`: the one reader of `Retry-After`; `cooldown_seconds` uses it.
- `cli_session.pacing.Count`: one count per website and account, shared by every program, held at the caps the user writes in a file; `Pacer(..., count=)` adds each paced request. The wait at a cap holds no lock, `deadline=` ends it with `Busy`, `over_cap=True` counts without waiting, and a cap of 0 is refused. Without `count=`, or without a figure, nothing waits that did not before.
- One account, one renewal: a renewal leaves its mark in `<jar>.renewed`, a read refused while another command renewed repeats with that session instead of renewing or signing in again, and `Session.revive(name)` returns True when another command brought the cookie while it waited.
- `sign_in_chrome` and `Session(sign_in=...)`: when the session in Chrome's files is over too, a read signs the running Chrome in again (the site's own memory, else the login in Bitwarden), copies the cookies and is sent once more. Writes never do. `Session.revive(name)` does it for a jar without a session.
- `default_classify` also knows a block page by Cloudflare's challenge script, Cloudflare's "Attention Required!" title and DataDome's captcha or interstitial, whatever the status and the language. Pages that only load those vendors' scripts stay "ok".
- `Reply.cut` is true for a 403 or 429 whose body was cut (`send` returns it as a `CutBody`, still bytes), so a `classify` that reads the page can tell half of one.
- `import cli_session` no longer loads curl_cffi: `Session`, `send`, `Reply` and `default_classify` load it on first use.
- `send` returns a 403 or 429 whose body was cut, with the bytes that arrived: it used to be a retryable network error with no cool-down.
- `hint` offers a word only when it is one slip away (one letter added, missing or changed, or two neighbours swapped): `--since` no longer becomes `--name`, nor `--unread` `--read`. It also corrects `--flag=value`, only under the flag argparse names.
- A refused write is unconfirmed: `Blocked` carries `write_happened` `"unknown"` and `exit_code` 6 when the request was not idempotent, `LoggedOut` carries both too (3, or 6 when the answer does not prove a refusal). Reads and `CoolingDown` are unchanged. Each CLI must map `write_happened` and `exit_code` into its own envelope: moving the pin alone does not.
- `renew_from_chrome` always asks `same_account`, also when the jar holds none of the cookies (a signed-out answer may have deleted them); a hook must accept or refuse an empty `saved`.
- `chrome_cookies` leaves expired cookies out, so a stale file copy no longer replaces a newer saved cookie.
- CONTRACT.md: one shape for unconfirmed writes (rule 4) and for cut lists (rule 8), bodies cut half-way (rule 1), same account on renewal (rule 12).
- `cli_session.installed.require_installed()`: every paced turn and every connection refuses (`NotInstalled`, an OSError, reason on stderr) unless the library sits under the user's mise installs dir. A consumer's test suite needs an autouse fixture that points `cli_session.installed.INSTALLS` at its own venv.
- CONTRACT.md (15 rules for agent-driven CLIs and the website-to-CLI recipe with REA) and `cli_session.cli` (exit table, envelope, usage-error hint).
- First version: cookies of a domain from the user's Chrome profile files (Chrome expiry converted, Default profile or a named one), the profile Chrome's User-Agent and version with a fixed fallback, a paced request that classifies the answer and renews the session from Chrome once on a signed-out read, a per-site cool-down file under flock, and an atomic 0600 cookie file.
