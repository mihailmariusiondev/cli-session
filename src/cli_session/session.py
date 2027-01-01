"""One request: paced and serialised, sent with the user's Chrome connection profile, rotated cookies saved, the answer classified."""
import re
import time
import types
from email.message import Message
from pathlib import Path
from typing import NamedTuple
from urllib.request import Request

from curl_cffi import requests as curl
from curl_cffi.requests.exceptions import RequestException

from .chrome import impersonation
from .errors import Blocked, LoggedOut
from .installed import require_installed
from .jar import entries_from_jar, jar_from_entries, read_jar, save_jar

CHALLENGE_PAGE = re.compile(r"<title>[^<]*Just a moment|data-sitekey|class=[\"'][^\"']*(?:g-recaptcha|h-captcha)|<iframe[^>]+(?:recaptcha|hcaptcha)|<img[^>]+captcha"
                            # what only the block page itself holds: ordinary pages load /cdn-cgi/challenge-platform/ and js.datadome.co too, or name captcha-delivery.com in a policy
                            r"|<title>[^<]*Attention Required! \| Cloudflare|_cf_chl_opt\s*=|captcha-delivery\.com/(?:captcha|interstitial|[ci]\.js)", re.I)
# what an answer said about its version -> how the next request asks for a newer one
VALIDATORS = (("etag", "If-None-Match"), ("last-modified", "If-Modified-Since"))


class CutBody(bytes):
    """What came of a refusal's body before the connection was cut."""


class Reply(NamedTuple):
    status: int
    headers: dict  # lower-cased names
    body: bytes

    @property
    def text(self):
        return self.body.decode("utf-8", errors="replace")

    @property
    def cut(self):
        """The body is not whole: a classify that reads a 403's text must not take a missing word as proof."""
        return isinstance(self.body, CutBody)


def default_classify(reply):
    """"ok", "logged_out", "challenge" or "rate_limited". A CLI's own classify may return any other string: it is taken as the reason of a block."""
    if reply.headers.get("cf-mitigated") == "challenge" or CHALLENGE_PAGE.search(reply.body[:60000].decode("latin-1")):
        return "challenge"
    if reply.status == 401:
        return "logged_out"
    return "rate_limited" if reply.status in (403, 429) else "ok"


def send(jar, method, url, headers, body=None, *, impersonate, timeout=18):
    """One request with Chrome's connection profile, no environment proxies, redirects not followed. Cookies go in and out through `jar`
    (a CookieJar). Returns (status, lower-cased headers, bytes); a dead network or a cut body is an OSError (but a cut 403 or 429 comes back
    with the bytes that arrived, as a CutBody), and so is a copy that is not a mise install (NotInstalled)."""
    require_installed()
    request = Request(url, method=method)
    jar.add_cookie_header(request)
    cookie = {"Cookie": request.get_header("Cookie")} if request.has_header("Cookie") else {}
    whole = True
    try:
        with curl.Session(trust_env=False) as session:
            reply = session.request(method, url, data=body, timeout=timeout, allow_redirects=False, impersonate=impersonate, headers={**headers, **cookie})
    except RequestException as error:
        reply = error.response  # what had come when the body was cut: a refusal needs no more than its status
        if reply is None or reply.status_code not in (403, 429):
            raise OSError(str(error)) from None
        whole = False
    cookies = Message()
    for line in reply.headers.get_list("set-cookie"):
        cookies["Set-Cookie"] = line
    jar.extract_cookies(types.SimpleNamespace(info=lambda: cookies), request)
    return reply.status_code, {key.lower(): value for key, value in reply.headers.items()}, reply.content if whole else CutBody(reply.content)


class Session:
    def __init__(self, pacer, jar_path, chrome_dir, *, load=None, classify=default_classify, renew=None, sign_in=None):
        """`load()` -> CookieJar (default: the entries of `jar_path`); `renew()` -> True if it put a newer session where `load` reads it
        (usually `renew_from_chrome`); `sign_in()` the same, asked when that did not help (usually `sign_in_chrome`); `classify(reply)` as `default_classify`."""
        self.pacer, self.jar_path, self.chrome_dir, self.classify, self.renew, self.sign_in = pacer, jar_path, chrome_dir, classify, renew, sign_in
        self.load = load or (lambda: jar_from_entries(read_jar(jar_path)))

    def send(self, jar, method, url, headers, body=None):
        return send(jar, method, url, headers, body, impersonate=impersonation(self.chrome_dir))

    def renewals(self):
        """The mark the last renewal left, whichever command made it."""
        try:
            return Path(f"{self.jar_path}.renewed").read_text()
        except OSError:
            return ""

    def renewed(self, step):
        """Runs one renewal step and, when it worked, leaves its mark for the commands that were refused meanwhile."""
        if not step():
            return False
        Path(f"{self.jar_path}.renewed").write_text(str(time.time_ns()))
        return True

    def revive(self, name):
        """A session for a jar without the cookie `name`: from Chrome's files, else by signing Chrome in. True when the jar has it now."""
        def has():
            return any(e["name"] == name for e in read_jar(self.jar_path))
        had = has()
        with self.pacer.turn() as cool:
            if not had and has():
                return True  # another command brought it while this one waited for the lock
            try:
                return any(self.renewed(step) and has() for step in (self.renew, self.sign_in) if step)
            except Blocked as stop:  # a captcha at the sign-in
                cool(stop.verdict)
                raise

    def request(self, method, url, headers, body=None, *, idempotent=None, seen=None):
        """The Reply of a request the site did not refuse. Raises Blocked (cool-down written), CoolingDown (nothing sent), LoggedOut, OSError (network).
        Signed out on an idempotent request (a GET unless said otherwise): the session is re-read from Chrome and the request repeated once, and once more after `sign_in`.
        A write is never repeated, and a refusal of it carries `write_happened` "unknown": sites have answered 403 to a change they had applied. Only a
        plain sign-out (a 401 or a redirect that is no challenge) says it did not happen. A write sent as a GET needs `idempotent=False`.
        `seen`: the headers of the last answer to this same GET (`Reply.headers`, or the `etag` and `last-modified` kept from it). The site is then asked only
        for what changed: a Reply with status 304 and no body means nothing did. A site that sent neither is asked as always."""
        idempotent = method == "GET" if idempotent is None else idempotent
        happened = False if idempotent else "unknown"
        steps = [step for step in (self.renew, self.sign_in) if step] if idempotent else []
        asked = {ask: seen[had] for had, ask in VALIDATORS if seen.get(had)} if seen and idempotent and method == "GET" else {}
        if asked:
            headers = {**headers, **asked}
        while True:
            with self.pacer.turn() as cool:
                jar = self.load()
                before = entries_from_jar(jar)
                reply = Reply(*self.send(jar, method, url, headers, body))
                if entries_from_jar(jar) != before:
                    save_jar(self.jar_path, entries_from_jar(jar))
                mark = self.renewals()
                verdict = "ok" if asked and reply.status == 304 else self.classify(reply)  # a CLI's classify reads the page, and a 304 has none
                if verdict not in ("ok", "logged_out"):
                    cool(verdict, reply.headers.get("retry-after"))
                    raise Blocked(verdict, reply, happened)
            if verdict == "ok":
                return reply
            if not steps:
                plain = (reply.status == 401 or 300 <= reply.status < 400) and default_classify(reply) != "challenge"
                raise LoggedOut(reply, False if plain else happened)
            try:
                with self.pacer.locked():  # the jar is rewritten: never alongside another process's save
                    if self.renewals() != mark:
                        continue  # another command renewed it while this one waited: one account, one renewal
                    while steps:
                        if self.renewed(steps.pop(0)):
                            break
                    else:
                        raise LoggedOut(reply)
            except Blocked as stop:  # a captcha at the sign-in
                stop.reply = stop.reply or reply
                self.pacer.halt(stop.verdict)
                raise
