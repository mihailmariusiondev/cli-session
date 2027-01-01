"""Offline suite: no sockets (pytest-socket); the connection, Chrome's cookie reader and the clock are replaced."""
import json
import os
import socket
import subprocess
import sys
import threading
import time as real_time
import types
from pathlib import Path

import pytest
import yt_dlp.cookies
from curl_cffi.requests.exceptions import RequestException
from http.cookiejar import Cookie

import cli_session
from cli_session import (Blocked, CoolingDown, LoggedOut, NotInstalled, Pacer, Session, chrome_cookies, entries_from_jar, impersonation, jar_from_entries,
                         read_jar, renew_from_chrome, save_jar, user_agent)
from cli_session import installed as installed_module, pacing, session as session_module

CHROME_EPOCH = 11644473600


def cookie(name, value, domain=".example.test", expires=0, secure=True):
    return Cookie(0, name, value, None, False, domain, True, domain.startswith("."), "/", True, secure, expires, not expires, None, None, {})


def fake_chrome(monkeypatch, cookies, seen=None):
    def extract(browser, profile):
        if seen is not None:
            seen.append((browser, profile))
        if cookies is None:
            raise FileNotFoundError(profile)
        return iter(cookies)
    monkeypatch.setattr(yt_dlp.cookies, "extract_cookies_from_browser", extract)


# --- Chrome profile files ---

def test_chrome_expiry_microseconds_since_1601_become_unix_seconds(monkeypatch):
    unix = 1_900_000_000
    fake_chrome(monkeypatch, [cookie("a", "1", expires=(unix + CHROME_EPOCH) * 1_000_000), cookie("b", "2", expires=unix), cookie("c", "3", expires=0)])
    got = {c["name"]: c["expires"] for c in chrome_cookies("/chrome", "example.test")}
    assert got == {"a": unix, "b": unix, "c": -1}


def test_chrome_cookies_keep_only_the_domain_and_its_subdomains(monkeypatch):
    fake_chrome(monkeypatch, [cookie("in", "1", ".example.test"), cookie("sub", "2", ".www.example.test"), cookie("host", "3", "example.test"),
                              cookie("other", "4", ".notexample.test"), cookie("far", "5", ".other.test")])
    assert [c["name"] for c in chrome_cookies("/chrome", "example.test")] == ["in", "sub", "host"]


def test_default_profile_is_read_explicitly_never_the_user_data_dir(monkeypatch):
    seen = []
    fake_chrome(monkeypatch, [], seen)
    chrome_cookies("/chrome", "example.test")
    chrome_cookies("/chrome", "example.test", profile="Profile 2")
    assert seen == [("chrome", "/chrome/Default"), ("chrome", "/chrome/Profile 2")]


def test_an_unreadable_profile_gives_no_cookies(monkeypatch):
    fake_chrome(monkeypatch, None)
    assert chrome_cookies("/chrome", "example.test") == []


def test_user_agent_follows_last_version_and_falls_back_to_a_fixed_chrome(tmp_path):
    assert "Chrome/159.0.0.0" in user_agent(tmp_path / "none") and "Chrome/0" not in user_agent(tmp_path / "none")
    (tmp_path / "Last Version").write_text("152.0.7000.1\n")
    assert "Chrome/152.0.0.0 Safari" in user_agent(tmp_path)
    (tmp_path / "Last Version").write_text("garbage")
    assert "Chrome/159.0.0.0" in user_agent(tmp_path)


def test_impersonation_is_the_closest_profile_not_above_the_chrome(tmp_path):
    (tmp_path / "Last Version").write_text("150.0.1.2")
    assert 100 <= int(impersonation(tmp_path)[6:]) <= 150
    (tmp_path / "Last Version").write_text("1.0")  # older than any profile
    assert impersonation(tmp_path) == "chrome"


# --- jar ---

def test_jar_is_saved_atomically_with_0600_and_a_0700_dir(tmp_path):
    path = tmp_path / "state" / "cookies.json"
    save_jar(path, [{"name": "s", "value": "v", "domain": ".example.test", "path": "/", "secure": True, "expires": -1}])
    assert oct(path.stat().st_mode & 0o777) == "0o600" and oct(path.parent.stat().st_mode & 0o777) == "0o700"
    assert os.listdir(path.parent) == ["cookies.json"] and read_jar(path)[0]["value"] == "v"


def test_jar_entries_round_trip_through_a_cookiejar():
    entries = [{"name": "s", "value": "v", "domain": ".example.test", "path": "/", "secure": True, "expires": 1_900_000_000},
               {"name": "t", "value": "w", "domain": "example.test", "path": "/", "secure": False, "expires": -1}]
    assert entries_from_jar(jar_from_entries(entries)) == entries


def saved(path, **values):
    save_jar(path, [{"name": k, "value": v, "domain": ".example.test", "path": "/", "secure": True, "expires": -1} for k, v in values.items()])


def chrome_holds(monkeypatch, **values):
    monkeypatch.setattr(cli_session.jar, "chrome_cookies", lambda *a, **k: [{"name": k_, "value": v, "domain": ".example.test", "path": "/", "secure": True, "expires": -1} for k_, v in values.items()])


def test_renewal_swaps_only_the_named_cookies_and_only_when_chrome_differs(tmp_path, monkeypatch):
    path = tmp_path / "jar.json"
    saved(path, session="old", keep="k")
    chrome_holds(monkeypatch, session="old", other="x")
    assert renew_from_chrome(path, "/chrome", "example.test", names={"session"}) is False  # same value cannot help
    chrome_holds(monkeypatch, session="new", other="x")
    assert renew_from_chrome(path, "/chrome", "example.test", names={"session"}) is True
    assert {e["name"]: e["value"] for e in read_jar(path)} == {"session": "new", "keep": "k"}
    chrome_holds(monkeypatch)
    assert renew_from_chrome(path, "/chrome", "example.test") is False  # nothing in Chrome


def test_same_account_hook_can_refuse_the_swap(tmp_path, monkeypatch):
    path = tmp_path / "jar.json"
    saved(path, uid="mine", session="old")
    chrome_holds(monkeypatch, uid="theirs", session="new")
    calls = []

    def same(old, fresh):
        calls.append(({e["name"]: e["value"] for e in old}, {e["name"]: e["value"] for e in fresh}))
        return {e["value"] for e in old if e["name"] == "uid"} == {e["value"] for e in fresh if e["name"] == "uid"}
    assert renew_from_chrome(path, "/chrome", "example.test", same_account=same) is False
    assert {e["name"]: e["value"] for e in read_jar(path)} == {"uid": "mine", "session": "old"} and len(calls) == 1
    chrome_holds(monkeypatch, uid="mine", session="new")
    assert renew_from_chrome(path, "/chrome", "example.test", same_account=same) is True
    assert {e["name"]: e["value"] for e in read_jar(path)}["session"] == "new"


def test_same_account_is_asked_with_nothing_saved_too(tmp_path, monkeypatch):
    # a signed-out answer deletes the login cookies and the emptied jar is saved: that must not let another account in
    path, asked = tmp_path / "jar.json", []
    chrome_holds(monkeypatch, session="theirs")
    for left in ({}, {"other": "k"}):
        saved(path, **left)
        assert renew_from_chrome(path, "/chrome", "example.test", names={"session"}, same_account=lambda old, fresh: asked.append(old)) is False
        assert {e["name"]: e["value"] for e in read_jar(path)} == left
    assert asked == [[], []]
    assert renew_from_chrome(path, "/chrome", "example.test", names={"session"}, same_account=lambda old, fresh: True) is True


def test_an_expired_chrome_cookie_never_replaces_the_saved_one(tmp_path, monkeypatch):
    path, now = tmp_path / "jar.json", int(real_time.time())
    saved(path, session="rotated")
    fake_chrome(monkeypatch, [cookie("session", "stale", expires=(now - 60 + CHROME_EPOCH) * 1_000_000)])
    assert renew_from_chrome(path, "/chrome", "example.test") is False and read_jar(path)[0]["value"] == "rotated"
    fake_chrome(monkeypatch, [cookie("session", "stale", expires=now - 60), cookie("live", "1", expires=now + 600), cookie("tab", "2")])
    assert [e["name"] for e in chrome_cookies("/chrome", "example.test")] == ["live", "tab"]


# --- installed copy only ---

@pytest.fixture(autouse=True)
def installed(monkeypatch):
    """The suite runs from a checkout, which the guard refuses: make this checkout count as the mise installs dir."""
    monkeypatch.setattr(installed_module, "INSTALLS", Path(installed_module.__file__).resolve().parent.parent)


def not_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(installed_module, "INSTALLS", tmp_path / "mise/installs")


def test_a_copy_that_is_not_a_mise_install_sends_nothing(monkeypatch, tmp_path, capsys):
    touched = []
    monkeypatch.setattr(session_module.curl, "Session", lambda **kw: touched.append(kw))
    not_installed(monkeypatch, tmp_path)
    with pytest.raises(NotInstalled, match="not from a mise install"):
        session_module.send(jar_from_entries([]), "GET", "https://example.test/", {}, impersonate="chrome")
    assert touched == [] and issubclass(NotInstalled, OSError)
    assert "not from a mise install" in capsys.readouterr().err  # a CLI that calls every OSError a network failure still says why on stderr


def test_a_copy_that_is_not_a_mise_install_takes_no_turn_and_leaves_the_state_alone(monkeypatch, tmp_path):
    not_installed(monkeypatch, tmp_path)
    pacer = Pacer(tmp_path / "state" / "pace.json")
    with pytest.raises(NotInstalled), pacer.turn():
        pytest.fail("the turn must not start")
    assert not (tmp_path / "state").exists()


def test_a_copy_that_is_not_a_mise_install_cannot_make_a_session_request(monkeypatch, tmp_path):
    site = Site(tmp_path, monkeypatch, [(200, {})])
    not_installed(monkeypatch, tmp_path)
    with pytest.raises(NotInstalled):
        site.session.request("GET", "https://example.test/a", {})
    assert site.sent == []


def test_the_installs_dir_is_the_users_own_mise_dir_whatever_the_environment_says():
    env = {**os.environ, "HOME": "/tmp/elsewhere", "XDG_DATA_HOME": "/tmp/elsewhere", "MISE_DATA_DIR": "/tmp/elsewhere/mise", "PYTHONPATH": str(Path(cli_session.__file__).parent.parent)}
    out = subprocess.run([sys.executable, "-c", "import cli_session.installed as i; print(i.INSTALLS)"], env=env, capture_output=True, text=True, check=True).stdout.strip()
    assert out.endswith("/.local/share/mise/installs") and not out.startswith("/tmp/elsewhere")


# --- connection ---

def test_send_carries_the_jar_with_a_chrome_profile_no_proxy_no_redirects_and_keeps_set_cookie(monkeypatch):
    sent = {}

    class Reply:
        status_code, content = 200, b"ok"
        headers = types.SimpleNamespace(get_list=lambda name: ["s=rotated; Path=/; Domain=.example.test"], items=lambda: [("Content-Type", "text/html")])

    class FakeSession:
        def __init__(self, **kw): sent["session"] = kw
        def __enter__(self): return self
        def __exit__(self, *exc): return False
        def request(self, method, url, **kw): sent.update(kw); return Reply()
    monkeypatch.setattr(session_module.curl, "Session", FakeSession)
    jar = jar_from_entries([{"name": "s", "value": "old", "domain": ".example.test", "path": "/", "secure": True, "expires": -1}])
    status, headers, body = session_module.send(jar, "GET", "https://www.example.test/x", {"User-Agent": "u"}, impersonate="chrome150")
    assert (status, headers, body) == (200, {"content-type": "text/html"}, b"ok")
    assert sent["headers"]["Cookie"] == "s=old" and sent["allow_redirects"] is False and sent["impersonate"] == "chrome150" and sent["session"] == {"trust_env": False}
    assert {c.name: c.value for c in jar} == {"s": "rotated"}


def test_a_dead_network_is_an_oserror(monkeypatch):
    class Down:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *exc): return False
        def request(self, *a, **kw): raise RequestException("down")
    monkeypatch.setattr(session_module.curl, "Session", Down)
    with pytest.raises(OSError):
        session_module.send(jar_from_entries([]), "GET", "https://example.test/", {}, impersonate="chrome")


@pytest.mark.enable_socket
@pytest.mark.parametrize("status, blocked", [(403, True), (429, True), (200, False), (500, False)])
def test_a_refusal_whose_body_is_cut_is_still_a_block(tmp_path, status, blocked):
    """The real curl against a loopback server that promises 100 bytes, sends 4 and hangs up."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        def answer():
            with server.accept()[0] as peer:
                peer.recv(65536)
                peer.sendall(b"HTTP/1.1 %d X\r\nContent-Length: 100\r\nRetry-After: 90\r\nSet-Cookie: s=new\r\n\r\npart" % status)
        threading.Thread(target=answer, daemon=True).start()
        jar, pacer = jar_from_entries([]), Pacer(tmp_path / "pace.json", interval=(0, 0))
        session = Session(pacer, tmp_path / "jar.json", tmp_path, load=lambda: jar)
        with pytest.raises(Blocked if blocked else OSError) as stop:
            session.request("GET", "http://127.0.0.1:%d/" % server.getsockname()[1], {})
    if blocked:
        assert (stop.value.reply.status, stop.value.reply.body, [c.value for c in jar]) == (status, b"part", ["new"])
        assert stop.value.reply.cut and not session_module.Reply(status, {}, b"part").cut  # a classify that reads the page can tell half of one
        with pytest.raises(CoolingDown):
            session.request("GET", "http://127.0.0.1:1/", {})


# --- request flow ---

class Site:
    """A Session on tmp files whose connection answers from a script and whose clock never sleeps."""

    def __init__(self, tmp_path, monkeypatch, answers, renew=None):
        self.sent, self.answers = [], list(answers)
        monkeypatch.setattr(pacing, "time", types.SimpleNamespace(time=real_time.time, sleep=lambda s: None))
        monkeypatch.setattr(session_module, "send", self.send)
        self.pacer = Pacer(tmp_path / "state" / "pace.json", interval=(0, 0))
        self.jar_path = tmp_path / "state" / "cookies.json"
        saved(self.jar_path, session="old")
        self.renewed = []
        self.session = Session(self.pacer, self.jar_path, "/chrome", renew=(lambda: self.renewed.append(1) or renew) if renew is not None else None)

    def send(self, jar, method, url, headers, body=None, *, impersonate):
        self.sent.append((method, url))
        status, headers, rotate, answer_body = (*self.answers.pop(0), None, None)[:4]
        if rotate:
            jar.set_cookie(cookie("session", rotate))
        return status, headers, answer_body or b""


def test_a_signed_out_get_rereads_chrome_once_and_repeats_once(tmp_path, monkeypatch):
    site = Site(tmp_path, monkeypatch, [(401, {}), (200, {})], renew=True)
    assert site.session.request("GET", "https://example.test/a", {}).status == 200
    assert len(site.sent) == 2 and site.renewed == [1]


def test_a_second_signed_out_answer_is_final_and_a_failed_renewal_does_not_repeat(tmp_path, monkeypatch):
    site = Site(tmp_path, monkeypatch, [(401, {}), (401, {}), (200, {})], renew=True)
    with pytest.raises(LoggedOut):
        site.session.request("GET", "https://example.test/a", {})
    assert len(site.sent) == 2  # one repeat, never two
    site = Site(tmp_path / "b", monkeypatch, [(401, {}), (200, {})], renew=False)
    with pytest.raises(LoggedOut):
        site.session.request("GET", "https://example.test/a", {})
    assert len(site.sent) == 1


def test_a_write_is_never_repeated(tmp_path, monkeypatch):
    site = Site(tmp_path, monkeypatch, [(401, {}), (200, {})], renew=True)
    with pytest.raises(LoggedOut):
        site.session.request("POST", "https://example.test/a", {}, b"x=1")
    assert len(site.sent) == 1 and site.renewed == []


@pytest.mark.parametrize("answer", [(403, {}), (429, {}), (200, {"cf-mitigated": "challenge"})])
def test_a_refusal_of_the_write_itself_is_unconfirmed(tmp_path, monkeypatch, answer):
    site = Site(tmp_path, monkeypatch, [answer, (200, {})])
    with pytest.raises(Blocked) as stop:
        site.session.request("POST", "https://example.test/a", {}, b"x=1")
    assert (stop.value.exit_code, stop.value.write_happened) == (6, "unknown") and len(site.sent) == 1
    with pytest.raises(CoolingDown) as again:  # the cool-down is written all the same, and this one sent nothing
        site.session.request("POST", "https://example.test/a", {}, b"x=1")
    assert (again.value.exit_code, again.value.write_happened) == (5, False) and len(site.sent) == 1


def test_a_write_sent_as_a_get_and_a_refused_read(tmp_path, monkeypatch):
    for name, idempotent, want in (("a", False, (6, "unknown")), ("b", None, (5, False))):
        site = Site(tmp_path / name, monkeypatch, [(429, {})])
        with pytest.raises(Blocked) as stop:
            site.session.request("GET", "https://example.test/a", {}, idempotent=idempotent)
        assert (stop.value.exit_code, stop.value.write_happened) == want


@pytest.mark.parametrize("answer,want", [((401, {}), (3, False)), ((302, {}), (3, False)), ((403, {}), (6, "unknown")), ((200, {}), (6, "unknown")),
                                         ((401, {"cf-mitigated": "challenge"}), (6, "unknown")),
                                         ((401, {}, None, b"<title>Just a moment...</title>"), (6, "unknown"))])
def test_only_a_plain_sign_out_proves_the_write_did_not_happen(tmp_path, monkeypatch, answer, want):
    site = Site(tmp_path, monkeypatch, [answer])
    site.session.classify = lambda reply: "logged_out"  # a CLI may read a 403 or a page without the account as signed out
    with pytest.raises(LoggedOut) as stop:
        site.session.request("POST", "https://example.test/a", {}, b"x=1")
    assert (stop.value.exit_code, stop.value.write_happened) == want


def test_a_caller_can_mark_a_post_as_an_idempotent_read(tmp_path, monkeypatch):
    site = Site(tmp_path, monkeypatch, [(401, {}), (200, {})], renew=True)
    assert site.session.request("POST", "https://example.test/search", {}, b"q=1", idempotent=True).status == 200
    assert len(site.sent) == 2


def test_hint_never_guesses_between_two_words_nor_edits_the_users_text():
    import argparse

    from cli_session.cli import hint
    p = argparse.ArgumentParser(prog="demo")
    for flag in ("--min-price", "--max-price", "--price"):
        p.add_argument(flag)
    p.add_argument("--sort", choices=["price", "newest"])
    p.add_subparsers(dest="command").add_parser("send").add_argument("--text")
    assert hint(p, ["--mix-price", "5"], "unrecognized arguments: --mix-price 5") == "Run `demo --help`."
    assert hint(p, ["--sort=-price"], "argument --sort: invalid choice: '-price' (choose from 'price', 'newest')") == "Did you mean `demo --sort=price`?"
    wrong = "argument command: invalid choice: 'sent' (choose from 'send')"
    assert hint(p, ["sent", "--text", "sent"], wrong) == "Did you mean `demo send --text sent`?"


@pytest.mark.parametrize("answer,verdict,seconds", [((429, {"retry-after": "120"}), "rate_limited", 120), ((403, {}), "rate_limited", 3600),
                                                    ((200, {"cf-mitigated": "challenge"}), "challenge", 3600)])
def test_a_block_writes_the_cool_down_and_raises_exit_5_then_nothing_is_sent(tmp_path, monkeypatch, answer, verdict, seconds):
    site = Site(tmp_path, monkeypatch, [answer, (200, {})])
    with pytest.raises(Blocked) as stop:
        site.session.request("GET", "https://example.test/a", {})
    assert stop.value.exit_code == 5 and stop.value.verdict == verdict and stop.value.reply.status == answer[0]
    state = site.pacer.state()
    assert state["reason"] == verdict and seconds - 5 <= state["until"] - real_time.time() <= seconds + 5
    with pytest.raises(CoolingDown) as again:
        site.session.request("GET", "https://example.test/a", {})
    assert again.value.exit_code == 5 and again.value.reason == verdict and len(site.sent) == 1


def test_a_caller_classify_may_name_its_own_block_reason(tmp_path, monkeypatch):
    site = Site(tmp_path, monkeypatch, [(200, {})])
    site.session.classify = lambda reply: "waiting_room"
    with pytest.raises(Blocked) as stop:
        site.session.request("GET", "https://example.test/a", {})
    assert stop.value.verdict == "waiting_room" and site.pacer.state()["reason"] == "waiting_room"


def test_rotated_cookies_are_saved_after_each_response_even_a_refusal(tmp_path, monkeypatch):
    site = Site(tmp_path, monkeypatch, [(429, {}, "rotated")])
    with pytest.raises(Blocked):
        site.session.request("GET", "https://example.test/a", {})
    assert [e["value"] for e in read_jar(site.jar_path) if e["name"] == "session"] == ["rotated"]
    assert oct(site.jar_path.stat().st_mode & 0o777) == "0o600"


def test_the_pacer_spaces_requests_by_the_interval_and_writes_the_last_time(tmp_path, monkeypatch):
    now, slept = [1000.0], []
    monkeypatch.setattr(pacing, "time", types.SimpleNamespace(time=lambda: now[0], sleep=slept.append))
    pacer = Pacer(tmp_path / "pace.json", interval=(5, 5))
    with pacer.turn():
        now[0] += 1
    with pacer.turn():
        pass
    assert slept == [0, 5]  # nothing to wait for the first turn; the second waits the interval from the last response
    assert pacer.state()["last"] == 1001.0


def test_an_older_bare_timestamp_file_still_reads_as_a_cool_down(tmp_path):
    path = tmp_path / "rate"
    path.write_text(str(real_time.time() + 600))
    with pytest.raises(CoolingDown):
        with Pacer(path).turn():
            pass


def test_the_lock_serialises_two_commands(tmp_path):
    pacer, events = Pacer(tmp_path / "pace.json", interval=(0, 0)), []

    def command(name):
        with pacer.turn():
            events.append(("in", name))
            real_time.sleep(0.15)
            events.append(("out", name))
    threads = [threading.Thread(target=command, args=(n,)) for n in "ab"]
    threads[0].start()
    while not events:
        real_time.sleep(0.005)
    threads[1].start()
    for t in threads:
        t.join()
    assert [e[0] for e in events] == ["in", "out", "in", "out"] and events[0][1] == events[1][1]


def test_halt_writes_a_cool_down_outside_a_request(tmp_path):
    pacer = Pacer(tmp_path / "pace.json")
    pacer.halt("drift", 300)
    with pytest.raises(CoolingDown) as stop:
        with pacer.turn():
            pass
    assert stop.value.reason == "drift"


@pytest.mark.parametrize("status,headers,body,verdict", [
    (200, {}, b"<html>ok</html>", "ok"),
    (401, {}, b"", "logged_out"),
    (429, {}, b"", "rate_limited"),
    (403, {}, b"", "rate_limited"),
    (200, {"cf-mitigated": "challenge"}, b"", "challenge"),
    (200, {}, b"<title>Just a moment...</title>", "challenge"),
    (200, {}, b'<div class="g-recaptcha" data-sitekey="k"></div>', "challenge"),
    (200, {}, b"<p>the word captcha in a label</p>", "ok"),
    # block pages that come with a 200 and a title in another language, or none
    (200, {}, b"<title>Un momento...</title><script>(function(){window._cf_chl_opt = {cvId: '3',cType: 'managed'};}());</script>", "challenge"),
    (200, {}, b"<title>Attention Required! | Cloudflare</title><h1>Sorry, you have been blocked</h1>", "challenge"),
    (200, {}, b"<title>shop.example.test</title><script>var dd={'rt':'c','host':'geo.captcha-delivery.com'}</script><script src=\"https://ct.captcha-delivery.com/c.js\"></script>", "challenge"),
    (200, {}, b'<iframe src="https://geo.captcha-delivery.com/interstitial/?initialCid=x"></iframe>', "challenge"),
    # ordinary pages that load the same vendors' scripts, name their hosts in a policy or write about them
    (200, {}, b"<title>Listings</title><script>window.__CF$cv$params={r:'x'};a.src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'</script>", "ok"),
    (200, {}, b"<title>Listings</title><script>window.ddjskey='x'</script><script src=\"https://js.datadome.co/tags.js\"></script>", "ok"),
    (200, {}, b'<meta http-equiv="Content-Security-Policy" content="frame-src https://geo.captcha-delivery.com https://*.captcha-delivery.com">', "ok"),
    (200, {}, b"<title>Attention required: how to read a lease</title><p>what window._cf_chl_opt means</p>", "ok"),
])
def test_default_classify(status, headers, body, verdict):
    assert cli_session.default_classify(cli_session.Reply(status, headers, body)) == verdict


def test_only_the_connection_loads_curl():
    """A help page, a doctor or a CLI with its own transport must not pay for it; every public name still works."""
    env = {**os.environ, "PYTHONPATH": str(Path(cli_session.__file__).parent.parent)}
    code = """import sys, cli_session, cli_session.cli
from cli_session import Pacer, renew_from_chrome, require_installed, user_agent
assert "curl_cffi" not in sys.modules
assert cli_session.session.send is cli_session.send and "curl_cffi" in sys.modules
from cli_session import Reply, Session, default_classify, impersonation
assert impersonation("/none").startswith("chrome") and not hasattr(cli_session, "nothing")"""
    subprocess.run([sys.executable, "-c", code], env=env, check=True)


def test_hint_corrects_only_the_flag_argparse_names():
    import argparse
    from cli_session.cli import hint
    p = argparse.ArgumentParser(prog="demo")
    p.add_argument("--query")
    p.add_argument("--deal", choices=("sale", "rent"))
    p.add_argument("-k", "--kind", choices=("land", "house"))
    deal, kind = "argument --deal: invalid choice: 'rnet' (choose from 'sale', 'rent')", "argument -k/--kind: invalid choice: 'lnad' (choose from 'land', 'house')"
    assert hint(p, ["--query=rnet", "--deal=rnet"], deal) == "Did you mean `demo --query=rnet --deal=rent`?"
    assert hint(p, ["--query", "rnet", "--deal", "rnet"], deal) == "Did you mean `demo --query rnet --deal rent`?"
    assert hint(p, ["-k", "lnad"], kind) == "Did you mean `demo -k land`?"
    assert hint(p, ["-klnad"], kind) == "Run `demo --help`."  # a command that would come back unchanged is not offered


@pytest.mark.parametrize("wrong,valid,offered", [
    ("--unread", "--read", False), ("--price-from", "--price-to", False), ("photo-move", "photo-remove", False), ("unblock", "block", False), ("-x", "-o", False),
    ("--limt", "--limit", True), ("--limitt", "--limit", True), ("--linit", "--limit", True), ("--feilds", "--fields", True), ("photo-remvoe", "photo-remove", True)])
def test_hint_offers_only_a_word_one_slip_away(wrong, valid, offered):
    import argparse
    from cli_session.cli import hint
    p = argparse.ArgumentParser(prog="demo")
    if wrong.startswith("-"):
        p.add_argument(valid)
        message = f"unrecognized arguments: {wrong} 1"
    else:
        message = f"argument command: invalid choice: '{wrong}' (choose from '{valid}', 'zzz')"
    assert hint(p, [wrong, "1"], message) == (f"Did you mean `demo {valid} 1`?" if offered else "Run `demo --help`.")


def test_contract_hint_and_envelope():
    import argparse
    from cli_session.cli import EXIT, envelope, error, hint
    p = argparse.ArgumentParser(prog="demo")
    s = p.add_subparsers(dest="command")
    s.add_parser("doctor")
    srch = s.add_parser("search")
    srch.add_argument("--price-min")
    srch.add_argument("--deal", choices=("sale", "rent"))
    assert hint(p, ["doctr"], "argument command: invalid choice: 'doctr' (choose from 'doctor', 'search')") == "Did you mean `demo doctor`?"
    assert hint(p, ["doctr"], "argument command: invalid choice: 'doctr' (choose from doctor, search)") == "Did you mean `demo doctor`?"
    assert hint(p, ["search", "--price-mn=5"], "unrecognized arguments: --price-mn=5") == "Did you mean `demo search --price-min=5`?"
    assert hint(p, ["search", "--deal", "sael"], "argument --deal: invalid choice: 'sael' (choose from 'sale', 'rent')") == "Did you mean `demo search --deal sale`?"
    assert hint(p, ["search", "--zzz"], "unrecognized arguments: --zzz") == "Run `demo search --help`."
    srch.add_argument("--fresh", action="store_true")
    assert hint(p, ["search", "--fields", "a,b"], "unrecognized arguments: --fields a,b") == "Run `demo search --help`."
    srch.add_argument("--fields")
    # a bad flag with a value never maps to a value-less flag (publi24 suggested `--fresh title,price`)
    assert hint(p, ["search", "--feilds", "a,b"], "unrecognized arguments: --feilds a,b") == "Did you mean `demo search --fields a,b`?"
    assert hint(p, ["search", "--frseh"], "unrecognized arguments: --frseh") == "Did you mean `demo search --fresh`?"
    assert hint(p, [], "the following arguments are required: command") == "Run `demo --help`."
    # the two dashes are not likeness: a flag that means something else is never offered
    for flag in ("--name", "--type", "--out", "--asc", "--save", "--category"):
        srch.add_argument(flag)
    for wrong in ("--since", "--year", "--code", "--city"):
        assert hint(p, ["search", wrong, "x"], f"unrecognized arguments: {wrong} x") == "Run `demo search --help`."
    assert hint(p, ["search", "--deal=sael"], "argument --deal: invalid choice: 'sael' (choose from 'sale', 'rent')") == "Did you mean `demo search --deal=sale`?"
    e = envelope(2, "usage", error=error("usage", "bad", "run it"))
    assert e["ok"] is False and e["exit_code"] == 2 and set(e["error"]) == {"code", "message", "retryable", "write_happened", "next_step"}
    assert envelope(0, "ok", {"x": 1})["error"] is None and sorted(EXIT) == [0, 1, 2, 3, 4, 5, 6]


# --- Retry-After, read in one place ---

@pytest.mark.parametrize("value, seconds", [("120", 120), (" 5 ", 5), (90, 90), ("1.5", 1.5), ("Thu, 01 Jan 1970 00:20:00 GMT", 200), ("Thu, 01 Jan 1970 00:00:00 GMT", 0),
                                            (None, None), ("", None), ("soon", None), ("-5", None), ("9" * 400, None), ("Thu, 99 Foo 2026", None)])
def test_retry_after_is_seconds_from_now_else_the_default(monkeypatch, value, seconds):
    monkeypatch.setattr(pacing, "time", types.SimpleNamespace(time=lambda: 1000.0))
    assert pacing.retry_after_seconds(value) == seconds
    assert pacing.retry_after_seconds(value, 7) == (7 if seconds is None else seconds)
    assert pacing.cooldown_seconds(value) == (3600 if seconds is None else max(60, seconds))
    assert pacing.retry_after_seconds(0, 7) == 0 and pacing.cooldown_seconds(0) == 3600  # the number 0 stays «none» for the cool-down, as before


# --- ask only what changed ---

def asking(tmp_path, monkeypatch, answers, classify=cli_session.default_classify):
    monkeypatch.setattr(pacing, "time", types.SimpleNamespace(time=real_time.time, sleep=lambda s: None))
    sent = []

    def send(jar, method, url, headers, body=None, *, impersonate):
        sent.append(headers)
        return (*answers.pop(0), b"")
    monkeypatch.setattr(session_module, "send", send)
    return Session(Pacer(tmp_path / "pace.json", interval=(0, 0)), tmp_path / "jar.json", "/chrome", classify=classify), sent


def test_a_read_asks_only_for_what_changed_when_the_site_sent_a_validator(tmp_path, monkeypatch):
    site, sent = asking(tmp_path, monkeypatch, [(200, {"etag": 'W/"a1"', "last-modified": "Thu, 01 Jan 1970 00:00:00 GMT"}), (304, {})],
                        classify=lambda reply: "ok" if reply.status == 200 else "logged_out")  # a CLI's classify reads the page: a 304 has none
    headers = {"Accept": "text/html"}
    first = site.request("GET", "https://example.test/a", headers)
    assert site.request("GET", "https://example.test/a", headers, seen=first.headers).status == 304
    assert sent[1] == {"Accept": "text/html", "If-None-Match": 'W/"a1"', "If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"}
    assert headers == {"Accept": "text/html"} == sent[0] and site.pacer.state()["until"] == 0


def test_nothing_is_added_without_a_validator_nor_to_a_write(tmp_path, monkeypatch):
    site, sent = asking(tmp_path, monkeypatch, [(200, {}), (200, {}), (200, {})])
    site.request("GET", "https://example.test/a", {}, seen={"content-type": "text/html"})
    site.request("GET", "https://example.test/a", {}, seen={"etag": '"a"'}, idempotent=False)  # a write sent as a GET
    site.request("POST", "https://example.test/a", {}, b"x=1", seen={"etag": '"a"'})
    assert sent == [{}, {}, {}]


def test_a_304_nobody_asked_for_is_the_clis_to_judge(tmp_path, monkeypatch):
    site, _ = asking(tmp_path, monkeypatch, [(304, {})], classify=lambda reply: "odd")
    with pytest.raises(Blocked):
        site.request("GET", "https://example.test/a", {}, seen={})
