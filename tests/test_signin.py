"""Signing Chrome in again, offline: `Tab` or `enter` is replaced, and no command is run."""
import json
import subprocess
import time
import types
from pathlib import Path

import pytest

from cli_session import Blocked, CoolingDown, LoggedOut, Pacer, Session, installed, pacing, read_jar, renew_from_chrome, save_jar, session as session_module, sign_in_chrome, signin
from cli_session import jar as jar_module

GET = "GET", "https://example.test/a", {}


def entry(value, name="session", domain=".example.test"):
    return {"name": name, "value": value, "domain": domain, "path": "/", "secure": True, "expires": -1}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(installed, "INSTALLS", Path(installed.__file__).resolve().parent.parent)
    monkeypatch.setattr(pacing, "time", types.SimpleNamespace(time=time.time, sleep=lambda s: None))
    monkeypatch.setattr(signin, "Tab", None)
    monkeypatch.setattr(signin.subprocess, "run", lambda *a, **kw: pytest.fail(f"ran {a}"))


class Page:
    """A tab that goes through `states`; `made` records the filled forms and the closing."""

    def __init__(self, monkeypatch, *states):
        self.states, self.made, self.takes = list(states), [], True
        monkeypatch.setattr(signin, "Tab", lambda cdp, page, domain, context: self)
        monkeypatch.setattr(signin, "time", types.SimpleNamespace(sleep=lambda s: None, time=time.time, strftime=time.strftime, localtime=time.localtime))
        monkeypatch.setattr(signin, "bitwarden", lambda item: ("me@example.test", 'p"\'\\ñ'))

    def settle(self): return self.states.pop(0)
    def js(self, code): self.made.append(code); return self.takes
    def cookies(self): return [entry("new")]
    def close(self): self.made.append("closed")


def test_a_chrome_the_site_remembers_needs_no_password(monkeypatch):
    page = Page(monkeypatch, "in")
    assert signin.enter("cdp", "https://example.test/", "example.test", "item") == [entry("new")] and page.made == ["closed"]


def test_the_form_is_sent_once_and_the_password_arrives_whole(monkeypatch):
    page = Page(monkeypatch, "form", "in")
    assert signin.enter("cdp", "https://example.test/", "example.test", "item") == [entry("new")]
    assert len(page.made) == 2 and page.made[0].endswith('(%s, %s, "example.test")' % (json.dumps("me@example.test"), json.dumps('p"\'\\ñ')))


@pytest.mark.parametrize("states, item, error", [(["captcha"], "item", Blocked), (["form", "captcha"], "item", Blocked), (["form", "form"], "item", PermissionError),
                                                 (["form", None], "item", PermissionError), (["form"], None, OSError), ([None], "item", OSError)])
def test_what_stops_it_closes_the_tab_too(monkeypatch, states, item, error):
    page = Page(monkeypatch, *states)
    with pytest.raises(error):
        signin.enter("cdp", "https://example.test/", "example.test", item)
    assert page.made[-1] == "closed" and len(page.made) <= 2


class Line:
    """Chrome's DevTools line: answers by method; `states` are what the page says each second."""

    def __init__(self, states=(), refuse=None):
        self.states, self.refuse, self.asked, self.queue, self.closed = list(states), refuse, [], [], False

    def get(self, url, timeout): assert url == "http://chrome/json/version"; return types.SimpleNamespace(json=lambda: {"webSocketDebuggerUrl": "ws"})
    def ws_connect(self, url, timeout): return self
    def close(self): self.closed = True

    def send_str(self, text):
        q = json.loads(text)
        self.asked.append(q["method"])
        value = {"value": self.states.pop(0)} if q["method"] == "Runtime.evaluate" and self.states else {}
        result = {"targetId": "t", "sessionId": "s", "result": value, "cookies": [{**entry("v"), "size": 1}]}
        self.queue += [{"method": "an event"}, {"id": q["id"], **({"error": {}} if q["method"] == self.refuse else {"result": result})}]

    def recv_str(self, timeout): return json.dumps(self.queue.pop(0))


TAB = signin.Tab


@pytest.fixture
def chrome(monkeypatch):
    def make(*a, **kw):
        line = Line(*a, **kw)
        monkeypatch.setattr("curl_cffi.requests.Session", lambda **_: line)
        monkeypatch.setattr(signin, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=iter(range(10 ** 6)).__next__))
        return line
    return make


def test_the_tab_waits_until_the_page_is_still_and_is_closed(chrome):
    line = chrome(["loading", "form", "loading", None] + ["in"] * 5)
    tab = TAB("http://chrome/", "https://example.test/", "example.test")
    assert tab.settle() == "in" and not line.states and tab.cookies() == [entry("v")]
    tab.close()
    assert line.asked[-1] == "Target.closeTarget" and line.closed
    chrome(["loading"] * 100)
    assert TAB("http://chrome", "https://example.test/", "example.test").settle() is None


def test_a_tab_that_could_not_be_attached_is_closed(chrome):
    line = chrome(refuse="Target.attachToTarget")
    with pytest.raises(OSError):
        TAB("http://chrome", "https://example.test/", "example.test")
    assert line.asked[-1] == "Target.closeTarget" and line.closed


def test_the_vault_gives_both_or_nothing(monkeypatch):
    asked = []
    def run(argv, **kw):
        asked.append(argv)
        return types.SimpleNamespace(returncode=0, stdout=argv[2] + " \n")
    monkeypatch.setattr(signin.subprocess, "run", run)
    assert signin.bitwarden("id") == ["username ", "password "] and all("--nointeraction" in a for a in asked)
    monkeypatch.setattr(signin.subprocess, "run", lambda *a, **kw: types.SimpleNamespace(returncode=1, stdout=""))
    with pytest.raises(OSError):
        signin.bitwarden("id")


def test_the_cookies_of_the_domain_reach_the_jar(tmp_path, monkeypatch):
    jar = tmp_path / "cookies.json"
    save_jar(jar, [entry("old"), entry("keep", "other")])
    monkeypatch.setattr(signin, "enter", lambda *a: [entry("new"), entry("x", domain=".notexample.test"), entry("y", "secret")])
    assert sign_in_chrome(jar, "https://example.test/", "example.test", names={"session"}) is True
    assert {e["name"]: e["value"] for e in read_jar(jar)} == {"session": "new", "other": "keep"}


def test_another_account_is_never_taken(tmp_path, monkeypatch):
    jar = tmp_path / "cookies.json"
    save_jar(jar, [entry("old")])
    monkeypatch.setattr(signin, "enter", lambda *a: [entry("new")])
    assert sign_in_chrome(jar, "https://example.test/", "example.test", same_account=lambda saved, fresh: False) is False
    assert read_jar(jar) == [entry("old")]


def test_a_session_that_dies_idle_comes_back_every_time(tmp_path, monkeypatch):
    """care.com closes a session after about half an hour without use: the next read must sign in again, however recent the last good sign-in."""
    clock, made = [time.time()], []
    monkeypatch.setattr(signin, "time", types.SimpleNamespace(time=lambda: clock[0], strftime=time.strftime, localtime=time.localtime))
    monkeypatch.setattr(signin, "enter", lambda *a: made.append(1) or [entry(f"new{len(made)}")])
    s, sent = site(tmp_path, monkeypatch, [401, 200] * 3, sign_in=lambda: sign_in_chrome(tmp_path / "c.json", "https://example.test/", "example.test"))
    for n in (1, 2, 3):
        assert s.request(*GET).status == 200 and len(made) == n
        clock[0] += 35 * 60


def test_an_error_of_the_account_check_is_not_hidden(tmp_path, monkeypatch):
    monkeypatch.setattr(signin, "enter", lambda *a: [entry("new")])
    def broken(saved, fresh): raise PermissionError("jar")
    with pytest.raises(PermissionError):
        sign_in_chrome(tmp_path / "c.json", "https://example.test/", "example.test", same_account=broken)


@pytest.mark.parametrize("error, hours", [(Blocked("challenge"), 24), (PermissionError("no"), 24), (OSError("down"), 1 / 6), (subprocess.CalledProcessError(1, "x"), 1 / 6), (None, 1 / 6)])
def test_the_next_try_waits_and_the_wait_outlives_the_process(tmp_path, monkeypatch, capsys, error, hours):
    tries = []
    def enter(*a):
        tries.append(1)
        assert float((tmp_path / "c.json.signin").read_text()) > time.time() + 23 * 3600  # killed here, it would not send the form again
        if error:
            raise error
        return [entry("new")]
    monkeypatch.setattr(signin, "enter", enter)
    go = lambda: sign_in_chrome(tmp_path / "c.json", "https://example.test/", "example.test")
    if isinstance(error, Blocked):
        with pytest.raises(Blocked):
            go()
    else:
        assert go() is (error is None)
    assert abs(float((tmp_path / "c.json.signin").read_text()) - time.time() - hours * 3600) < 60
    assert go() is False and tries == [1] and "no new sign-in at example.test before" in capsys.readouterr().err


def site(tmp_path, monkeypatch, answers, **steps):
    sent = []
    def send(jar, method, url, headers, body=None, *, impersonate):
        sent.append(method)
        return answers.pop(0), {}, b""
    monkeypatch.setattr(session_module, "send", send)
    save_jar(tmp_path / "c.json", [entry("old")])
    return Session(Pacer(tmp_path / "pace.json", interval=(0, 0)), tmp_path / "c.json", "/chrome", **steps), sent


@pytest.mark.parametrize("renewed, answers", [(True, [401, 401, 200]), (False, [401, 200])])
def test_a_read_signs_in_when_the_copy_from_chrome_did_not_help(tmp_path, monkeypatch, renewed, answers):
    made, n = [], len(answers)
    s, sent = site(tmp_path, monkeypatch, answers, renew=lambda: renewed, sign_in=lambda: made.append(1) or True)
    assert s.request(*GET).status == 200 and len(sent) == n and made == [1]


def test_the_sign_in_happens_once_per_request_and_never_for_a_write(tmp_path, monkeypatch):
    made = []
    s, sent = site(tmp_path, monkeypatch, [401, 401, 401], renew=lambda: True, sign_in=lambda: made.append(1) or True)
    with pytest.raises(LoggedOut):
        s.request(*GET)
    assert len(sent) == 3 and made == [1]
    s, sent = site(tmp_path, monkeypatch, [401, 200], sign_in=lambda: made.append(1) or True)
    with pytest.raises(LoggedOut):
        s.request("POST", "https://example.test/a", {}, b"x=1")
    assert sent == ["POST"] and made == [1]


def test_a_captcha_at_the_sign_in_cools_the_site_down(tmp_path, monkeypatch):
    def captcha(): raise Blocked("challenge")
    s, sent = site(tmp_path, monkeypatch, [401, 200], sign_in=captcha)
    with pytest.raises(Blocked):
        s.request(*GET)
    with pytest.raises(CoolingDown):
        s.revive("session")
    assert sent == ["GET"]
    s, sent = site(tmp_path / "b", monkeypatch, [200], sign_in=captcha)
    with pytest.raises(Blocked):
        s.revive("other")
    with pytest.raises(CoolingDown):
        s.request(*GET)
    assert sent == []


def test_revive_goes_on_to_the_sign_in_when_chrome_lacks_the_cookie(tmp_path, monkeypatch):
    def step(name):
        return lambda: save_jar(tmp_path / "c.json", [entry("v", name)]) or True
    s, _ = site(tmp_path, monkeypatch, [], renew=step("other"), sign_in=step("session"))
    assert s.revive("session") is True
    s.sign_in = None
    assert s.revive("session") is False


# --- one account, one renewal ---

def one_account(tmp_path, monkeypatch):
    """A jar whose copy of the session is deliberately bad, Chrome's files holding the same bad one, and a site that takes only the good one."""
    made, sent = [], []
    monkeypatch.setattr(jar_module, "chrome_cookies", lambda *a: [entry("bad")])
    monkeypatch.setattr(signin, "enter", lambda *a: made.append(1) or [entry("good")])

    def send(jar, method, url, headers, body=None, *, impersonate):
        sent.append(next(c.value for c in jar))
        return 200 if sent[-1] == "good" else 401, {}, b""
    monkeypatch.setattr(session_module, "send", send)
    path = tmp_path / "c.json"
    save_jar(path, [entry("bad")])

    def command():
        return Session(Pacer(tmp_path / "pace.json", interval=(0, 0)), path, "/chrome", renew=lambda: renew_from_chrome(path, "/chrome", "example.test"),
                       sign_in=lambda: sign_in_chrome(path, "https://example.test/", "example.test"))
    return command, made, sent


def test_a_bad_copy_of_the_session_is_signed_in_again_once(tmp_path, monkeypatch):
    command, made, sent = one_account(tmp_path, monkeypatch)
    assert command().request(*GET).status == 200 and made == [1] and sent == ["bad", "good"]


def test_a_command_refused_while_another_renewed_repeats_with_that_session(tmp_path, monkeypatch):
    command, made, sent = one_account(tmp_path, monkeypatch)
    late, first = command(), command()
    locked, calls = late.pacer.locked, []

    def meanwhile():  # the second lock `late` takes is the one to renew: the other command gets there first
        calls.append(1)
        if len(calls) == 2:
            assert first.request(*GET).status == 200
        return locked()
    late.pacer.locked = meanwhile
    assert late.request(*GET).status == 200 and made == [1] and sent == ["bad", "bad", "good", "good"]


def test_a_command_goes_on_with_each_renewal_of_the_other_up_to_the_sign_in(tmp_path, monkeypatch):
    """Chrome's copy is over too: the other command renews from it and then signs in, both while this one is on its way."""
    command, made, sent = one_account(tmp_path, monkeypatch)
    monkeypatch.setattr(jar_module, "chrome_cookies", lambda *a: [entry("stale")])
    late, first = command(), command()
    locked, calls, step = late.pacer.locked, [], first.sign_in

    def meanwhile():
        calls.append(1)
        if len(calls) == 2:
            first.renew()
            (tmp_path / "c.json.renewed").write_text("the other command")
        if len(calls) == 4:
            step()
            (tmp_path / "c.json.renewed").write_text("the other command again")
        return locked()
    late.pacer.locked = meanwhile
    assert late.request(*GET).status == 200 and made == [1] and sent == ["bad", "stale", "good"]


def test_cookies_that_change_at_each_refusal_are_not_taken_for_a_renewal(tmp_path, monkeypatch):
    sent, renewals = [], []

    def send(jar, method, url, headers, body=None, *, impersonate):
        sent.append(1)
        return 401, {}, b""
    monkeypatch.setattr(session_module, "send", send)
    save_jar(tmp_path / "c.json", [entry("old")])
    session = Session(Pacer(tmp_path / "pace.json", interval=(0, 0)), tmp_path / "c.json", "/chrome", renew=lambda: renewals.append(1) and False)
    locked = session.pacer.locked
    calls = []

    def meanwhile():  # another command, refused too, saved a new token of its own
        calls.append(1)
        if len(calls) == 2:
            save_jar(tmp_path / "c.json", [entry("old"), entry("another", "csrf")])
        return locked()
    session.pacer.locked = meanwhile
    with pytest.raises(LoggedOut):
        session.request(*GET)
    assert sent == [1] and renewals == [1]


def test_a_refusal_that_deletes_the_cookie_is_not_taken_for_a_renewal(tmp_path, monkeypatch):
    sent, renewals = [], []

    def send(jar, method, url, headers, body=None, *, impersonate):
        sent.append(1)
        jar.clear()
        return 401, {}, b""
    monkeypatch.setattr(session_module, "send", send)
    save_jar(tmp_path / "c.json", [entry("old")])
    session = Session(Pacer(tmp_path / "pace.json", interval=(0, 0)), tmp_path / "c.json", "/chrome", renew=lambda: renewals.append(1) and False)
    with pytest.raises(LoggedOut):
        session.request(*GET)
    assert sent == [1] and renewals == [1]


def test_revive_finds_the_session_another_command_brought_while_it_waited(tmp_path, monkeypatch):
    save_jar(tmp_path / "c.json", [])
    session = Session(Pacer(tmp_path / "pace.json", interval=(0, 0)), tmp_path / "c.json", "/chrome", renew=lambda: pytest.fail("renewed twice"),
                      sign_in=lambda: pytest.fail("signed in twice"))
    turn = session.pacer.turn

    def meanwhile():
        save_jar(tmp_path / "c.json", [entry("v")])
        return turn()
    session.pacer.turn = meanwhile
    assert session.revive("session") is True
