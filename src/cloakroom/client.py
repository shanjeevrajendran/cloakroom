"""Client for the local service, used by hooks. In rules mode it can run in-process without the service."""
from __future__ import annotations

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import build, config, engine, filelog, handoff, store


class Unavailable(RuntimeError):
    """The service isn't reachable (it is being started in the background) - callers must fail closed."""


STARTUP_WAIT = float(os.environ.get("CLOAKROOM_STARTUP_WAIT", "40"))  # hooks have 60 s; model load takes 4-25 s
# The agents stop waiting for a hook after this many seconds (gen_hooks.py, agents.TIMEOUTS). What happens then is
# theirs to decide, and Gemini goes on with the unchecked original, so a hook answers before that: its calls to the
# service share one clock, and when it runs out the answer is the fail-closed one.
HOOK_SECONDS = {"start": 30, "prompt": 60, "pre": 60, "post": 120, "scrub": 30}
REQUEST_SECONDS = 30.0  # one request when no hook clock runs (the proxy, the command line)
SLOW = "the check took longer than the agent waits for Cloakroom"
WINDOWS = os.name == "nt"
_UNTIL = [0.0]  # time.monotonic() when the running hook must have answered; 0: no clock


def start_clock(event: str):
    """A hook call starts: it has its agent's time limit, less a margin to print the answer."""
    _UNTIL[0] = time.monotonic() + HOOK_SECONDS.get(event, 60) * 0.85 - 2


def stop_clock():
    _UNTIL[0] = 0.0


def seconds_left(most: float | None = None) -> float:
    """Seconds one request may take: what is left on the hook's clock (REQUEST_SECONDS without one), at most `most`."""
    left = _UNTIL[0] - time.monotonic() if _UNTIL[0] else REQUEST_SECONDS
    return left if most is None else min(left, most)


def _wait_until_up(port: int, seconds: float) -> bool:
    """After starting the service, wait for it to answer /health as Cloakroom (the first check of a session would
    otherwise be denied while the model loads)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        h = health(port)
        if h is not None:
            return h.get("service") == "cloakroom"
        time.sleep(0.5)
    return False


class _Down(Exception):
    """Nothing is listening, or the service stopped before it answered."""


def _timed_out(e: BaseException) -> bool:
    return isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)


def _once(req, timeout: float, port: int) -> dict:
    if timeout <= 0:
        raise Unavailable(SLOW)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            detail = json.load(e)
        except Exception:
            detail = {}
        if not is_cloakroom(port):
            raise Unavailable(port_taken(port)) from e
        raise Unavailable(detail.get("detail") or detail.get("error") or f"HTTP {e.code}") from e
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        if _timed_out(e):
            # the service is there and busy (a long check, or still loading its model). Asking again would make
            # it do the work twice, and starting a second service helps nothing: this call fails closed.
            raise Unavailable(SLOW) from e
        raise _Down() from e


def _post(path: str, body: dict, timeout: float | None = None, wait: float | None = None) -> dict:
    """timeout: the most seconds for one request; the hook's clock (start_clock) caps it."""
    port = config.load()["port"]

    def request():
        left = seconds_left(timeout)
        sent = {**body, "seconds": round(left, 2)} if path in ("/mask", "/look", "/find") else body  # the service stops there too
        return urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(sent).encode(),
                                      {"Content-Type": "application/json", "X-Cloakroom-Token": config.token()}), left
    for _ in range(3):  # another call may find the service outdated and stop it between these two steps
        _current_service(port, STARTUP_WAIT if wait is None else wait, timeout)
        try:
            return _once(*request(), port)
        except _Down:
            continue
    raise Unavailable("cloakroom service stopped answering; run: cloakroom doctor")


def _current_service(port: int, wait: float, timeout: float | None = None):
    """Returns once Cloakroom's service answers on the port and runs the installed code: starts it when nothing is
    there, replaces it when it runs other code (build.py). Before that no text is sent to it."""
    h, ours = health(port), False  # ours: this call started it
    for _ in range(3):
        if h is None:  # nothing there, or a service that is still loading the model or busy
            if not _listening(port):
                start_background()
                ours = True
            if _UNTIL[0]:  # a hook's clock runs: not past it
                wait = min(wait, max(0.0, seconds_left()))
            if not _wait_until_up(port, wait if ours else min(wait, seconds_left(timeout))):
                raise Unavailable("cloakroom service is starting; try again in a few seconds" if ours or not wait else SLOW)
            h = health(port) or {}
        if h.get("service") != "cloakroom":
            raise Unavailable(port_taken(port))
        if not build.outdated(h, build.on_disk()):
            return
        switch(port)
        h, ours = None, True
    raise Unavailable(old_service(port))


def switch(port: int):
    """Replace a service that runs other code than the installed one. One hook at a time does it; the next one finds
    the new service there. Only a process proven to be this home's `cloakroom serve` is stopped: its command line
    says so and it takes this home's token. Anything else stays, and the check fails closed."""
    try:
        with store.locked(config.private_dir() / "serve.lock", max(0.0, seconds_left(20))):
            _replace(port)
    except store.Busy as e:
        raise Unavailable("cloakroom service is being replaced after an upgrade; try again in a few seconds") from e


def _replace(port: int):
    h = health(port)
    if h is None or h.get("service") != "cloakroom" or not build.outdated(h, build.on_disk()):
        return  # another hook was first
    pid = service_pid(port)
    if pid is None or not _takes_our_token(port):
        raise Unavailable(old_service(port))
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError as e:
        raise Unavailable(old_service(port)) from e
    if not _until(lambda: not _listening(port) or service_pid(port) not in (pid, None), 10):
        raise Unavailable(old_service(port))
    if _listening(port):  # another hook found nothing there and started the new one
        return
    start_background()
    _until(lambda: _listening(port), 10)  # it listens before it loads the model: the next hook sees it


def _until(done, seconds: float) -> bool:
    end = time.monotonic() + max(0.0, seconds_left(seconds))
    while not done():
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)
    return True


def _listening(port: int) -> bool:
    """Something holds the port, also when it doesn't answer yet (a loading service resets or keeps waiting the calls
    that don't fit in its queue): only a refused connection says that nothing is there. Not on Windows: it refuses a
    call that doesn't fit too, and either way takes two seconds to say so. Its own list of listeners tells."""
    try:
        socket.create_connection(("127.0.0.1", port), 0.5).close()
        return True
    except OSError as e:
        if not WINDOWS:
            return not isinstance(e, ConnectionRefusedError)
    try:
        return bool(_windows_listeners(port, "127.0.0.1", "0.0.0.0"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False  # no list: a service that is started for nothing can't take the port, and ends


def old_service(port: int) -> str:
    return (f"the program on port {port} is an older Cloakroom service that could not be replaced. Quit the program named "
            "'cloakroom serve' (it starts again by itself), or restart your computer")


def _takes_our_token(port: int) -> bool:
    """An empty request that carries this home's token. Cloakroom's service takes the token, then finds no request in it."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/restore", b"", {"X-Cloakroom-Token": config.token()})
    try:
        urllib.request.urlopen(req, timeout=5).close()
    except urllib.error.HTTPError as e:
        try:
            return e.code == 500 and json.load(e) == {"error": "JSONDecodeError"}
        except (ValueError, OSError):
            return False
    except (OSError, http.client.HTTPException):
        return False
    return False


def service_pid(port: int) -> int | None:
    """The process listening on the port, when its command line is `cloakroom serve`. None when that can't be told."""
    try:
        pid = _listener(port)
        return pid if pid and is_service_command(_command_line(pid)) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def is_service_command(command: str) -> bool:
    return bool(re.search(r"""(?:^|[\s"/\\])cloakroom(?:\.exe)?"?\s+serve\s*$""", command))


def _run(*argv: str) -> str:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(argv, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, **flags).stdout


def _windows_listeners(port: int, *hosts: str) -> set[int]:
    """The ids of the processes that listen on the port at one of these addresses."""
    rows = [line.split() for line in _run("netstat", "-ano", "-p", "TCP").splitlines()]
    return {int(r[-1]) for r in rows if r[1:3] in [[f"{h}:{port}", "0.0.0.0:0"] for h in hosts]}


def _listener(port: int) -> int | None:
    """The process id that listens on 127.0.0.1:port, among the processes this user can see."""
    if os.name == "nt":
        found = _windows_listeners(port, "127.0.0.1")
    elif sys.platform == "darwin":
        found = {int(n) for n in _run("/usr/sbin/lsof", "-nP", "-t", f"-iTCP@127.0.0.1:{port}", "-sTCP:LISTEN").split()}
    else:
        with open("/proc/net/tcp") as f:
            rows = [line.split() for line in f][1:]
        sockets = {f"socket:[{r[9]}]" for r in rows if r[1] == f"0100007F:{port:04X}" and r[3] == "0A"}  # listening
        found = set()
        for pid in filter(str.isdigit, os.listdir("/proc") if sockets else ()):
            try:
                if any(os.readlink(f"/proc/{pid}/fd/{fd}") in sockets for fd in os.listdir(f"/proc/{pid}/fd")):
                    found.add(int(pid))
            except OSError:  # another user's process, or one that just ended
                continue
    return found.pop() if len(found) == 1 else None


def _command_line(pid: int) -> str:
    if os.name == "nt":
        return _run("powershell", "-NoProfile", "-Command",
                    f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine").strip()
    if sys.platform == "darwin":
        return _run("/bin/ps", "-ww", "-o", "command=", "-p", str(pid)).strip()
    with open(f"/proc/{pid}/cmdline") as f:
        return f.read().replace("\0", " ").strip()


def dashboard_code() -> str:
    """A one-time sign-in code for the dashboard, from the running service."""
    return _post("/dashboard/code", {})["code"]


def warm_up(session: str):
    """Start the service if it isn't running and return at once: Unavailable says it is still starting."""
    _post("/mask", {"text": "warm up", "session": session}, timeout=5, wait=0)


def health(port: int) -> dict | None:
    """The service's /health, or None if nothing answers. Another program on the port answers too: check 'service'."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            h = json.load(r)
        return h if isinstance(h, dict) else {}
    except Exception:
        return None


def is_cloakroom(port: int) -> bool:
    h = health(port)
    return h is None or h.get("service") == "cloakroom"


def port_taken(port: int) -> str:
    return (f"port {port} is used by another program, not Cloakroom. Pick a free port: set \"port\" in "
            f"~/.cloakroom/config.json (for example {{\"port\": 37788}}) or CLOAKROOM_PORT, then restart Claude Code")


def start_background(command: str = "serve"):
    """Start `cloakroom serve` (or another command) detached, once. Output goes to ~/.cloakroom/serve.log (never values)."""
    log = config.private_dir() / "serve.log"
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    if os.name == "nt":  # detach from the hook's console so the service outlives it, without a window
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        detach = {"creationflags": flags}
    else:
        detach = {"start_new_session": True}
    with os.fdopen(fd, "ab") as out:
        subprocess.Popen([sys.executable, "-m", "cloakroom", *command.split()], stdout=out, stderr=out,
                         stdin=subprocess.DEVNULL, env=os.environ.copy(), **detach)


def mask(text: str, session: str, ocr: bool = False, roots: list[str] | None = None, read: str = "",
         commits=()) -> dict:
    """ocr: the text came from OCR (engine.OCR_DIGITS also applies). roots: the working folder(s), and read: the file
    being read, whose file-log entries apply (filelog.py). commits: short hashes git confirmed as commits."""
    cfg = config.load()
    if cfg["mode"] == "rules":
        files = filelog.known(roots, read) if roots else None
        r = engine.mask(text, handoff.vault_for(session), "rules", cfg["allow"], cfg["always"], ocr, files, commits, roots or ())
        return {"text": r.text, "mode": "rules", "masked": r.masked, "skipped": r.skipped}
    return _post("/mask", {"text": text, "session": session, **({"ocr": True} if ocr else {}),
                           **({"roots": roots, "read": read} if roots else {}),
                           **({"commits": sorted(commits)} if commits else {})})


def look(texts: list[str], session: str) -> set[str]:
    """The kinds of data in any of the texts, each read alone. Nothing is stored or remembered."""
    cfg = config.load()
    if cfg["mode"] == "rules":
        return engine.kinds_in(texts, handoff.vault_for(session), "rules", cfg["allow"], cfg["always"])
    return set(_post("/look", {"texts": texts, "session": session})["kinds"])


def find(text: str, session: str, seconds: float | None = None) -> list[tuple[int, int, str, str]]:
    """(start, end, kind, source) of what the text itself shows, whatever the session remembers. Nothing is stored.
    seconds: the longest to wait for it."""
    cfg = config.load()
    if cfg["mode"] == "rules":
        return engine.fresh(text, "rules", cfg["allow"], cfg["always"])
    return [tuple(f) for f in _post("/find", {"text": text, "session": session}, seconds)["found"]]


def restore(text: str, session: str) -> dict:
    if config.load()["mode"] == "rules":
        out, unknown = handoff.vault_for(session).restore(text)
        return {"text": out, "unknown": unknown}
    return _post("/restore", {"text": text, "session": session})
