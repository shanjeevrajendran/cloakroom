"""1.6.2: after an upgrade the background service must not go on with the old code. Real `cloakroom serve` processes from
copies of the program, each on a free port with a throwaway home; the service runs on the rules, so no model is needed."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import cloakroom
from cloakroom import build, client

SOURCE = Path(cloakroom.__file__).parent
EMAIL = "o.vashti@quillmere.net"
# One hook's worth of work in a process of its own: the client asks for the full check, the service it starts runs on
# the rules (no model in these tests).
CLIENT = """
import json, os, sys
from cloakroom import client
start = client.start_background
def on_the_rules(*a):
    os.environ["CLOAKROOM_MODE"] = "rules"
    try: start(*a)
    finally: os.environ["CLOAKROOM_MODE"] = "full"
client.start_background = on_the_rules
for _ in range(int(sys.argv[1])):
    try: print(json.dumps(client.mask("mail %s", "s")), flush=True)
    except client.Unavailable as e: print(json.dumps({"unavailable": str(e)}), flush=True)
    if len(sys.argv) > 2: sys.stdin.readline()
""" % EMAIL


class Place:
    """One home and port, and the programs started there."""

    def __init__(self, tmp):
        self.tmp, self.home = tmp, tmp / "service-home"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]

    def env(self, program, mode="full", home=None):
        return {**os.environ, "CLOAKROOM_HOME": str(home or self.home), "CLOAKROOM_PORT": str(self.port),
                "CLOAKROOM_MODE": mode, "PYTHONPATH": str(program), "CLOAKROOM_STARTUP_WAIT": "30"}

    def program(self, name, change="", age=0):
        """A copy of Cloakroom as an installer leaves it; change: a line that makes it another build."""
        at = self.tmp / name
        shutil.copytree(SOURCE, at / "cloakroom", ignore=shutil.ignore_patterns("__pycache__"))
        self.change(at, change, age)
        return at

    def change(self, at, line, age=0):
        with open(at / "cloakroom" / "safe.py", "a") as f:
            f.write(f"\n# {line}\n")
        for p in (at / "cloakroom").iterdir():
            os.utime(p, (time.time() - age, time.time() - age))

    def serve(self, program, home=None):
        p = subprocess.Popen([sys.executable, "-m", "cloakroom", "serve"], env=self.env(program, "rules", home), cwd=self.tmp)
        end = time.monotonic() + 20
        while client.health(self.port) is None and time.monotonic() < end:
            time.sleep(0.05)
        return p

    def ask(self, program, times=1):
        r = subprocess.run([sys.executable, "-c", CLIENT, str(times)], env=self.env(program), cwd=self.tmp, capture_output=True,
                           text=True, timeout=90)
        assert r.returncode == 0, r.stderr
        return [json.loads(line) for line in r.stdout.splitlines()]

    def pid(self):
        return client.service_pid(self.port)


@pytest.fixture
def place(tmp_path):
    p = Place(tmp_path)
    yield p
    pid = p.pid()
    if pid:
        os.kill(pid, signal.SIGTERM)


def masked(answers):
    return all(EMAIL not in json.dumps(a) and a.get("masked") for a in answers)


def alive(p):
    return p.poll() is None


pytestmark = pytest.mark.skipif(os.name == "nt", reason="starts and stops real processes the Mac and Linux way")


# --- the first check after an upgrade runs on the new code ------------------------------------------------------------

def test_an_upgrade_in_place_with_the_same_version(place):
    program = place.program("one")
    old = place.serve(program)
    assert masked(place.ask(program)) and alive(old)  # nothing changed: the same service answers
    place.change(program, "a new build, the version label is the same")
    assert masked(place.ask(program))
    old.wait(10)
    assert client.health(place.port)["build"] == build.on_disk(program / "cloakroom")["build"]


def test_going_back_to_an_older_build_in_place(place):
    program = place.program("one")
    old = place.serve(program)
    place.change(program, "installed again from an older package", age=90 * 86400)
    assert masked(place.ask(program))
    old.wait(10)
    assert client.health(place.port)["build"] == build.on_disk(program / "cloakroom")["build"]


def test_a_service_from_before_builds_were_compared(place):
    """1.6.1 and earlier say only their version."""
    program = place.program("old")
    f = program / "cloakroom" / "daemon.py"
    f.write_text(f.read_text().replace("**build.at_start(), ", ""))
    old = place.serve(program)
    assert "build" not in client.health(place.port)
    assert masked(place.ask(place.program("new")))
    old.wait(10)
    assert "build" in client.health(place.port)


def test_a_program_that_was_already_running_during_the_upgrade(place):
    """The proxy lives for days: it must take the new service as it is, not stop it for running newer code."""
    program = place.program("one")
    place.serve(program)
    p = subprocess.Popen([sys.executable, "-c", CLIENT, "3", "wait"], env=place.env(program), cwd=place.tmp, text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    first = json.loads(p.stdout.readline())
    place.change(program, "upgraded under it")
    pids = []
    for _ in range(2):
        p.stdin.write("\n")
        p.stdin.flush()
        first = [first, json.loads(p.stdout.readline())][-1]
        assert masked([first])
        pids.append(place.pid())
    p.stdin.write("\n")
    p.stdin.close()
    p.wait(10)
    assert pids[0] == pids[1]


def test_the_first_check_does_not_wait_for_a_name_lookup(place):
    """Python's HTTP server asks for this computer's name before it listens: 35 seconds on a Mac where that hangs."""
    program = place.program("one")
    (program / "sitecustomize.py").write_text("import socket, time\nsocket.getfqdn = lambda *a: time.sleep(60) or 'x'\n")
    old = place.serve(program)
    place.change(program, "a new build")
    assert masked(place.ask(program))
    old.wait(10)


# --- no call goes unchecked during the switch ---------------------------------------------------------------------------

def test_many_calls_at_the_moment_of_the_switch(place):
    program = place.program("one")
    old = place.serve(program)
    place.change(program, "a new build")
    runs = [subprocess.Popen([sys.executable, "-c", CLIENT, "3"], env=place.env(program), cwd=place.tmp, text=True,
                             stdout=subprocess.PIPE) for _ in range(6)]
    answers = [json.loads(line) for r in runs for line in r.communicate(timeout=90)[0].splitlines()]
    assert len(answers) == 18 and masked(answers)
    old.wait(10)


def test_the_new_service_is_started_once(place, monkeypatch):
    """A call that finds the old service just gone must not stop the new one while that is still loading."""
    program = place.program("one")
    place.serve(program)
    place.change(program, "a new build")
    log = place.home / "serve.log"
    runs = [subprocess.Popen([sys.executable, "-c", CLIENT, "1"], env=place.env(program), cwd=place.tmp,
                             stdout=subprocess.DEVNULL) for _ in range(6)]
    seen = set()
    while any(r.poll() is None for r in runs):
        seen.add(place.pid())
        time.sleep(0.02)
    assert len(seen - {None}) <= 2 and log.exists()  # the old one and one new one


# --- what is not Cloakroom's own service is never stopped ---------------------------------------------------------------

class Pretender(BaseHTTPRequestHandler):
    """Another program that answers as Cloakroom does, an old one at that."""
    asked: list = []

    def _say(self, code, body):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._say(200, json.dumps({"service": self.server.name, "version": "0.1"}).encode())

    def do_POST(self):
        self.asked.append(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        self._say(self.server.code, b'{"error": "JSONDecodeError"}')  # word for word what Cloakroom answers

    def log_message(self, *a):
        pass


@pytest.fixture
def pretender(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Pretender)
    srv.name, srv.code, Pretender.asked = "cloakroom", 500, []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("CLOAKROOM_MODE", "full")
    monkeypatch.setenv("CLOAKROOM_PORT", str(srv.server_address[1]))
    killed = []
    monkeypatch.setattr(client.os, "kill", lambda *a: killed.append(a))
    monkeypatch.setattr(client, "start_background", lambda *a: pytest.fail("a second service was started"))
    yield srv, killed
    srv.shutdown()


@pytest.mark.parametrize("name,code", [("cloakroom", 500), ("cloakroom", 200), ("cloakroom", 403), ("other", 200)])
def test_another_program_is_left_alone_and_gets_no_text(name, code, pretender):
    srv, killed = pretender
    srv.name, srv.code = name, code
    with pytest.raises(client.Unavailable):
        client.mask(f"mail {EMAIL}", "s")
    assert killed == [] and not any(EMAIL.encode() in body for body in Pretender.asked)


def test_the_service_of_another_home_is_left_alone(place):
    """Another user of this computer, or a test: it doesn't take this home's token."""
    program = place.program("one")
    other = place.serve(program, home=place.tmp / "other-home")
    place.change(program, "a new build")
    assert "unavailable" in place.ask(program)[0] and alive(other)


@pytest.mark.parametrize("command,ours", [
    ("/usr/bin/python3 -m cloakroom serve", True), ("C:\\Python\\python.exe -m cloakroom serve", True),
    ("/Users/q/.local/bin/cloakroom serve", True), ('"C:\\Tools\\cloakroom.exe" serve', True),
    ("/opt/py/bin/python /opt/bin/cloakroom serve", True),
    ("/usr/bin/python3 -m cloakroom proxy --port 9", False), ("/usr/bin/python3 -m http.server", False),
    ("vim cloakroom serve.txt", False), ("node cloakroom-serve.js", False), ("/usr/bin/python3 -m mycloakroom serve", False),
    ("", False)])
def test_which_process_is_the_service(command, ours):
    assert client.is_service_command(command) is ours


def test_finding_the_service_on_windows(monkeypatch):
    lines = ["", "Active Connections", "  Proto  Local Address  Foreign Address  State  PID",
             "  TCP    127.0.0.1:4777    0.0.0.0:0    LISTENING    812", "  TCP    127.0.0.1:47770   0.0.0.0:0    LISTENING    9",
             "  TCP    127.0.0.1:4777    127.0.0.1:50001    ESTABLISHED    812", "  TCP    0.0.0.0:4777    0.0.0.0:0    LISTENING    7"]
    monkeypatch.setattr(client, "_run", lambda *a: "\n".join(lines) if a[0] == "netstat" else "C:\\Py\\python.exe -m cloakroom serve\n")
    monkeypatch.setattr(client.os, "name", "nt")
    try:
        assert client.service_pid(4777) == 812 and client.service_pid(4778) is None
    finally:
        monkeypatch.undo()


def test_a_call_whose_service_is_stopped_under_it_is_sent_again(monkeypatch):
    """Another hook replaced the service between this call's look at it and its request."""
    monkeypatch.setenv("CLOAKROOM_MODE", "full")
    looks, answers = [], [client._Down(), {"text": "ok"}]

    def once(*a):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(client, "_current_service", lambda *a: looks.append(a))
    monkeypatch.setattr(client, "_once", once)
    assert client.mask("x", "s") == {"text": "ok"} and len(looks) == 2


def test_a_switch_that_takes_too_long_fails_closed(monkeypatch):
    from cloakroom import config, store
    monkeypatch.setattr(client, "seconds_left", lambda most=None: 0.1)
    with store.locked(config.private_dir() / "serve.lock"), pytest.raises(client.Unavailable, match="being replaced"):
        client.switch(1)


# --- two installs on one computer -----------------------------------------------------------------------------------------

def test_two_installs_do_not_restart_each_other(place):
    a, b = place.program("a", "build a", age=1000), place.program("b", "build b", age=10)
    pids, answers = [], []
    for program in (a, b, a, b, a, b):
        answers += place.ask(program)
        pids.append(place.pid())
    assert masked(answers) and len(set(pids[1:])) == 1 and pids[0] != pids[1]  # the newer install's service stays
    assert client.health(place.port)["build"] == build.on_disk(b / "cloakroom")["build"]


def test_two_copies_of_one_build_share_the_service(place):
    a, b = place.program("a", "same", age=1000), place.program("b", "same", age=10)
    place.ask(a)
    first = place.pid()
    place.ask(b)
    assert place.pid() == first


def test_of_two_builds_exactly_one_gives_way():
    """Whatever the versions and dates, never both and never neither: that would be a loop, or two that never switch."""
    kinds = [{"version": v, "installed": t, "build": h, "place": p} for v in ("1.6.1", "1.6.2", "1.10.0")
             for t in (5, 9) for h in ("aa", "bb") for p in ("x",)]
    for one in kinds:
        for two in kinds:
            two = {**two, "place": "y"}
            if one["build"] != two["build"]:
                assert build.outdated(one, two) != build.outdated(two, one)
            else:
                assert not build.outdated(one, two)


def test_an_answer_that_makes_no_sense_counts_as_old():
    now = build.on_disk()
    for odd in ({}, {"build": 7}, {"build": "x", "place": "y", "version": None, "installed": "soon"}):
        assert build.outdated(odd, now)


# --- Gemini, whose hook never waits for a start ----------------------------------------------------------------------------

def test_gemini_runs_on_the_rules_while_the_service_switches(monkeypatch):
    from cloakroom import agents
    monkeypatch.setenv("CLOAKROOM_MODE", "full")
    monkeypatch.setattr(client, "health", lambda port: {"service": "cloakroom", "version": "1.6.1"})
    switched = []
    monkeypatch.setattr(client, "switch", lambda port: switched.append(port))
    assert agents._rules_until_warm() is True and len(switched) == 1
    monkeypatch.setenv("CLOAKROOM_MODE", "full")
    monkeypatch.setattr(client, "health", lambda port: {"service": "cloakroom", **build.on_disk()})
    assert agents._rules_until_warm() is False and len(switched) == 1
