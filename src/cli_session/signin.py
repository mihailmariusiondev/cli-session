"""Sign in again through the user's running Chrome when its saved session is over too: open the site's page in a background tab, let Chrome come in by
itself while the site remembers it, else fill the site's own form once with the login kept in Bitwarden, and hand over the cookies. Never a captcha:
the first one stops it. The password goes from `bw` to the page in memory: no argument, no log."""
import json
import subprocess
import sys
import time
from pathlib import Path

from .errors import Blocked
from .installed import require_installed
from .jar import adopt

HOUR, SOON = 3600, 600
# What the page shows: a captcha in sight, a sign-in form (the smallest form with a password: a sign-up form asks for more), or neither. A page of another site is still
# on its way. `ours`: https and the site itself.
LOOK = """(domain => {
  const ours = u => u.protocol === 'https:' && (u.hostname === domain || u.hostname.endsWith('.' + domain));
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && r.bottom > 0 && r.right > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0 };
  const visible = f => [...f.elements].filter(e => e.type !== 'hidden' && seen(e));
  const forms = [...document.forms].filter(f => visible(f).some(e => e.type === 'password')).sort((a, b) => visible(a).length - visible(b).length);
  const captcha = /just a moment|attention required|un momento/i.test(document.title) || [...document.querySelectorAll('iframe')].some(f =>
    /captcha|challenges\\.cloudflare/i.test(f.src) && !/size=invisible/.test(f.src) && seen(f) && f.offsetHeight > 65);
  return { ready: document.readyState === 'complete' && ours(location), captcha, form: forms[0], visible, ours };
})"""
STATE = f"(domain => {{ const p = ({LOOK})(domain); return p.captcha ? 'captcha' : !p.ready ? 'loading' : p.form ? 'form' : 'in' }})"
FILL = """((user, password, domain) => {
  const { form, visible, ours } = (%s)(domain);
  if (!form || !ours(location)) return false;
  const put = (e, v) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, v);
    for (const t of ['input', 'change', 'blur']) e.dispatchEvent(new Event(t, { bubbles: true })) };
  const all = visible(form), who = all.find(e => e.tagName === 'INPUT' && ['email', 'text', 'tel'].includes(e.type));
  const go = all.find(e => e.type === 'submit') || all.find(e => e.tagName === 'BUTTON');
  const to = (go && go.getAttribute('formaction')) || form.getAttribute('action');
  if (!who || !ours(to ? new URL(to, document.baseURI) : location)) return false;
  put(who, user); put(all.find(e => e.type === 'password'), password);
  for (const e of form.elements) if (e.type === 'checkbox' && /remember|recordar/i.test(e.name + e.id) && !e.checked) e.click();
  setTimeout(() => go ? go.click() : form.requestSubmit(), 500);
  return true;
})""" % LOOK


class Tab:
    """One background tab of the running Chrome, over its DevTools address."""

    def __init__(self, cdp, page, domain, context=None):
        from curl_cffi import requests as curl
        self.n, self.tab, self.target, self.domain, self.context = 0, None, None, domain, {"browserContextId": context} if context else {}
        self.http = curl.Session(trust_env=False)
        try:
            self.line = self.http.ws_connect(self.http.get(cdp.rstrip("/") + "/json/version", timeout=10).json()["webSocketDebuggerUrl"], timeout=10)
            self.target = self.ask("Target.createTarget", url=page, background=True, **self.context)["targetId"]
            self.tab = self.ask("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        except BaseException:
            self.close()
            raise

    def ask(self, method, **params):
        self.n += 1
        self.line.send_str(json.dumps({"id": self.n, "method": method, "params": params, **({"sessionId": self.tab} if self.tab else {})}))
        until = time.monotonic() + 20
        while (left := until - time.monotonic()) > 0:
            got = json.loads(self.line.recv_str(timeout=left))
            if got.get("id") == self.n:
                if "error" in got:
                    raise OSError(f"Chrome refused {method}")
                return got["result"]
        raise OSError(f"Chrome did not answer {method}")

    def js(self, code):
        """The value; None while the page is changing."""
        try:
            return self.ask("Runtime.evaluate", expression=code, returnByValue=True).get("result", {}).get("value")
        except OSError:
            return None

    def settle(self, seconds=45):
        """"in", "form" or "captcha" once the page has said the same for five seconds (it redirects, and draws its form late); None if it never settles."""
        until, last, same = time.monotonic() + seconds, None, 0
        while time.monotonic() < until:
            time.sleep(1)
            now = self.js(f"({STATE})({json.dumps(self.domain)})")
            last, same = now, same + 1 if now == last else 1
            if same >= 5 and now in ("in", "form", "captcha"):
                return now
        return None

    def cookies(self):
        self.tab = None  # the browser's own call
        return [{k: c[k] for k in ("name", "value", "domain", "path", "secure", "expires")} for c in self.ask("Storage.getCookies", **self.context)["cookies"]]

    def close(self):
        try:
            self.tab = None
            if self.target:
                self.ask("Target.closeTarget", targetId=self.target)
        except Exception:  # the tab is gone already, or Chrome is
            pass
        self.http.close()


def bitwarden(item):
    """(user, password) of the vault item; OSError when the vault is closed or has no such item."""
    got = []
    for what in ("username", "password"):
        run = subprocess.run(["bw", "get", what, item, "--nointeraction"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=200)
        if run.returncode or not run.stdout.strip():
            raise OSError("Bitwarden is closed or lacks the login")
        got.append(run.stdout.rstrip("\n"))
    return got


def enter(cdp, page, domain, item=None, start=(), *, context=None):
    """The cookies of a Chrome that is signed in at `page`. Raises Blocked at a captcha, PermissionError when the login was sent and did not let it in, OSError for the rest."""
    if start:
        subprocess.run(start, check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=160)
    tab = Tab(cdp, page, domain, context)
    try:
        state = tab.settle()
        if state == "form" and item:
            user, password = bitwarden(item)
            if not tab.js(f"{FILL}({json.dumps(user)}, {json.dumps(password)}, {json.dumps(domain)})"):
                raise OSError("the sign-in form has changed or is of another site")
            time.sleep(3)
            state = tab.settle()
            if state in ("form", None):  # sent: whatever came, not again soon
                raise PermissionError("the login was sent and the site did not let Chrome in")
        if state == "captcha":
            raise Blocked("challenge")
        if state != "in":
            raise OSError("the page did not let Chrome in" if state else "the page did not load")
        return tab.cookies()
    finally:
        tab.close()


def sign_in_chrome(path, page, domain, *, item=None, start=(), cdp="http://127.0.0.1:9222", names=None, same_account=None):
    """The last step of a renewal, for `Session(sign_in=...)`: True when the jar at `path` got the cookies of a Chrome that is signed in again.
    `page` shows a form with a password only to who is signed out; `start` is the command that makes sure that Chrome is running; `item` the Bitwarden id.
    `<jar>.signin` spaces the tries over all processes: 24 h after a captcha or a refused login (an account gets locked), 10 minutes else: a site may
    close an idle session within the hour, so a good sign-in must not bar the next one."""
    require_installed()
    domain = domain.lstrip(".").lower()
    stamp = Path(f"{path}.signin")
    try:
        until = float(stamp.read_text())
    except (OSError, ValueError):
        until = 0
    if until > time.time():
        print(f"cli-session: no new sign-in at {domain} before {time.strftime('%d/%m %H:%M', time.localtime(until))}", file=sys.stderr)
        return False

    def wait(seconds):
        stamp.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp.write_text(str(time.time() + seconds))

    wait(24 * HOUR)  # a run killed half-way may have sent the form
    try:
        fresh = [c for c in enter(cdp, page, domain, item, start) if c["domain"].lstrip(".") == domain or c["domain"].endswith("." + domain)]
    except (Blocked, PermissionError) as e:
        print(f"cli-session: sign-in at {domain} stopped: {'the site shows a captcha' if isinstance(e, Blocked) else e}", file=sys.stderr)
        if isinstance(e, Blocked):
            raise
        return False
    except Exception as e:  # Chrome, its line, the vault or the page: nothing was refused, so it may be tried again soon
        wait(SOON)
        print(f"cli-session: could not sign in at {domain}: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
        return False
    wait(SOON)
    if not (taken := adopt(path, fresh, names=names, same_account=same_account)):
        print(f"cli-session: Chrome is signed in at {domain}, but its session is another account's or the one that just failed", file=sys.stderr)
    return taken
