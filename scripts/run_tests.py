"""The test suite in parts that run at the same time: `python scripts/run_tests.py [-j N] [pytest options]`.

Every test file is one part, the largest first, on at most half of the machine's processors (never more than 8). A test
that is lost on the way fails the run: the tests are collected first, and as many must have a result at the end.
"""
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTCOMES = ("passed", "failed", "skipped", "xfailed", "xpassed", "error")


def pytest(*args, temp=None):
    """temp: this part's own temporary folder. In pytest's shared one, parts that end together clean up each other's."""
    own = [f"--basetemp={temp}"] if temp else []
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *own, *args], cwd=ROOT,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout


def counts(text):
    """{outcome: number} from pytest's last line ("12 passed, 1 skipped in 0.4s")."""
    last = next((ln for ln in reversed(text.splitlines()) if re.search(r"\bin [\d.]+s", ln)), "")
    found = re.findall(r"(\d+) (passed|failed|skipped|xfailed|xpassed|errors?)\b", last)
    return {("error" if k.startswith("error") else k): int(n) for n, k in found}


def main(args):
    jobs = max(1, min(8, (os.cpu_count() or 2) // 2))
    if args[:1] == ["-j"]:
        jobs, args = max(1, int(args[1])), args[2:]
    began = time.monotonic()
    code, listed = pytest("--collect-only", "tests", *args)
    per_file = {}
    for line in listed.splitlines():
        if "::" in line and line.startswith("tests/"):
            name = line.split("::")[0]
            per_file[name] = per_file.get(name, 0) + 1
    expected = sum(per_file.values())
    if code or not expected:
        print(listed)
        return code or 1
    total, bad = dict.fromkeys(OUTCOMES, 0), 0
    with tempfile.TemporaryDirectory() as temp, ThreadPoolExecutor(jobs) as pool:
        # the slowest file first (it alone takes as long as the rest together), then by number of tests
        order = sorted(per_file, key=lambda f: (not f.endswith("test_exposure.py"), -per_file[f]))
        for name, (code, out) in zip(order, pool.map(lambda f: pytest(f, *args, temp=Path(temp) / Path(f).stem), order)):
            got = counts(out)
            for k, n in got.items():
                total[k] += n
            missing = per_file[name] - sum(got.values())
            if code or missing:
                bad += 1
                print(f"--- {name}: exit {code}, {missing} test(s) without a result\n{out}")
    said = ", ".join(f"{n} {k}" for k, n in total.items() if n)
    print(f"{said} of {expected} tests in {len(per_file)} files, {jobs} at a time, {time.monotonic() - began:.0f}s")
    return 1 if bad or sum(total.values()) != expected else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
