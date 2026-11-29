#!/usr/bin/env python3
"""Tests for lib/ratelimit.py — the cross-process request pacer.

Two halves, because the module has two jobs.

The **window and cooldown math** runs on a fake clock: `slot()` takes its
`now` and `sleep` from the caller, so a sixty-second wait costs nothing here
and every case is exact rather than approximately timed.

The **locking** cannot be faked, so the second half really does start eight
processes that hammer one key at once, and then checks the two invariants
that matter against what the state file actually recorded: the rolling window
count was never exceeded, and the concurrency cap was never exceeded.

    python3 lib/ratelimit_selftest.py [-v]
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ratelimit  # noqa: E402

FAILURES = []


def check(name, ok, detail=""):
    if ok:
        return 0
    FAILURES.append(name + (": " + detail if detail else ""))
    return 1


class Clock:
    """A clock that only moves when something sleeps on it."""

    def __init__(self, t=1000.0):
        self.t = t
        self.slept = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept += seconds
        self.t += seconds


def fresh(directory, key="k"):
    for suffix in (".json", ".lock"):
        try:
            os.remove(os.path.join(directory, ratelimit._safe(key) + suffix))
        except OSError:
            pass
    return key


def read_state(key):
    with open(ratelimit.state_path(key)) as handle:
        return json.load(handle)


# ---------------------------------------------------------------- fake clock

def test_windows(directory, verbose):
    failures = 0
    key = fresh(directory)
    windows = [(60, 5)]

    # A burst under budget is admitted with no wait at all — this is the
    # property that keeps a cold listing as fast as it is today.
    clock = Clock()
    for i in range(5):
        with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
            pass
    failures += check("burst admitted", clock.slept == 0, "slept %.1fs" % clock.slept)
    failures += check("burst recorded", len(read_state(key)["stamps"]) == 5)

    # The sixth needs the first to leave the window: a full minute, which is
    # longer than this process may sit on, so it becomes the host's problem.
    try:
        with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
            failures += check("over budget raises", False, "admitted a sixth request")
    except ratelimit.Throttled as t:
        failures += check("over budget retryAfter", abs(t.retry_after - 60.0) < 0.001,
                          "%.1f" % t.retry_after)

    # Near the edge of the window the wait is short, so it is slept here.
    clock.t += 45
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("near-cap wait slept", abs(clock.slept - 15.0) < 0.001,
                      "slept %.1fs" % clock.slept)

    # Two windows: whichever is tighter decides.
    key = fresh(directory, "two")
    clock = Clock()
    both = [(60, 100), (3600, 3)]
    for i in range(3):
        with ratelimit.slot(key, both, now=clock.now, sleep=clock.sleep):
            pass
    try:
        with ratelimit.slot(key, both, now=clock.now, sleep=clock.sleep):
            failures += check("hour window binds", False, "admitted a fourth")
    except ratelimit.Throttled as t:
        failures += check("hour window wait", abs(t.retry_after - 3600.0) < 0.001,
                          "%.1f" % t.retry_after)

    # Stamps outside every window are dropped, so the file cannot grow.
    key = fresh(directory, "trim")
    clock = Clock()
    for i in range(4):
        with ratelimit.slot(key, [(60, 100)], now=clock.now, sleep=clock.sleep):
            pass
    clock.t += 120
    with ratelimit.slot(key, [(60, 100)], now=clock.now, sleep=clock.sleep):
        pass
    failures += check("stamps trimmed", len(read_state(key)["stamps"]) == 1,
                      "%d left" % len(read_state(key)["stamps"]))
    print("windows and stamps")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_cooldown(directory, verbose):
    failures = 0
    key = fresh(directory, "cool")
    clock = Clock()

    ratelimit.report_throttle(key, 300, now=clock.now)
    start = time.time()
    try:
        with ratelimit.slot(key, [(60, 100)], now=clock.now, sleep=clock.sleep):
            failures += check("cooldown fails fast", False, "admitted during a cooldown")
    except ratelimit.Throttled as t:
        failures += check("cooldown retryAfter", abs(t.retry_after - 300.0) < 0.001,
                          "%.1f" % t.retry_after)
    failures += check("cooldown is instant", time.time() - start < 1.0)
    failures += check("cooldown slept nothing", clock.slept == 0, "slept %.1f" % clock.slept)

    # A worse cooldown extends it; a milder one does not shorten it.
    ratelimit.report_throttle(key, 60, now=clock.now)
    failures += check("cooldown never shortens",
                      abs(ratelimit.cooldown_remaining(key, now=clock.now) - 300.0) < 0.001)

    ratelimit.clear_throttle(key)
    with ratelimit.slot(key, [(60, 100)], now=clock.now, sleep=clock.sleep):
        pass
    failures += check("clear_throttle admits again", True)

    # A cooldown that simply ran out is forgotten by the next admission.
    ratelimit.report_throttle(key, 10, now=clock.now)
    clock.t += 11
    with ratelimit.slot(key, [(60, 100)], now=clock.now, sleep=clock.sleep):
        pass
    failures += check("expired cooldown cleared", read_state(key)["cooldownUntil"] == 0)
    # No cooldown outlasts the longest the service can ask for, whatever a
    # caller or the state file says.
    key = fresh(directory, "cool-long")
    ratelimit.report_throttle(key, 10 ** 12, now=clock.now)
    failures += check("a reported cooldown is at most the longest",
                      ratelimit.cooldown_remaining(key, now=clock.now) == ratelimit.MAX_COOLDOWN,
                      "%r" % ratelimit.cooldown_remaining(key, now=clock.now))
    for stored in ("1e300", "Infinity"):
        key = fresh(directory, "cool-stored")
        write(ratelimit.state_path(key), ('{"stamps": [], "holders": [], "cooldownUntil": %s}' % stored).encode())
        try:
            with ratelimit.slot(key, [(60, 100)], now=clock.now, sleep=clock.sleep):
                waited = 0.0
        except ratelimit.Throttled as t:
            waited = t.retry_after
        failures += check("a stored cooldown of %s waits at most the longest" % stored,
                          waited <= ratelimit.MAX_COOLDOWN, "%r" % waited)
    print("cooldowns")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


class Stalled(Exception):
    """What a read that waits runs into (`within`)."""


def within(seconds, function):
    """`function()`, or Stalled once it has run `seconds`: a read that waits
    on a FIFO must fail this suite, not hang it."""
    def expire(signum, frame):
        raise Stalled()

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return function()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def write(path, data):
    with open(path, "wb") as handle:
        handle.write(data)


def test_state_file_is_read_safely(directory, verbose):
    """The state file is read under the key's flock, so a read that waited —
    `open()` on a FIFO waits for a writer — stalled every process on the key.
    It is read the bounded way instead (docs/security.md rule 9), and any
    file that is not the key's own small JSON object reads as no state at
    all: a budget that cannot be read fails open."""
    failures = 0
    elsewhere = os.path.join(directory, "elsewhere.json")
    write(elsewhere, json.dumps({"cooldownUntil": time.time() + 3600}).encode())
    cases = {
        "a FIFO": os.mkfifo,
        "a symlink": lambda path: os.symlink(elsewhere, path),
        "too large": lambda path: write(path, b'{"cooldownUntil": 1e12, "pad": "'
                                        + b"x" * ratelimit.MAX_STATE_BYTES + b'"}'),
        "not UTF-8": lambda path: write(path, b'{"cooldownUntil": 1e12, "pad": "\xff"}'),
        "not an object": lambda path: write(path, b'[{"cooldownUntil": 1e12}]'),
    }
    empty = {"stamps": [], "holders": [], "cooldownUntil": 0.0, "usage": {}}
    for name, make in cases.items():
        key = fresh(directory, "unreadable")
        make(ratelimit.state_path(key))

        def look():
            with ratelimit._locked(key) as st:
                return dict(st)

        try:
            state = within(2.0, look)
        except Stalled:
            state = "still waiting after 2s"
        failures += check("a state file that is %s reads as no state, at once" % name, state == empty, "%r" % (state,))
        fresh(directory, key)
    # The lock is opened beside the state file: a symlink there must not
    # create or lock a file somewhere else.
    key = fresh(directory, "linked-lock")
    target = os.path.join(directory, "lock-target")
    os.symlink(target, os.path.join(directory, ratelimit._safe(key) + ".lock"))
    try:
        with ratelimit._locked(key):
            pass
    except OSError:
        pass
    failures += check("a symlinked lock file is not followed", not os.path.exists(target))
    fresh(directory, key)
    print("an unreadable state file fails open without waiting")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_concurrency(directory, verbose):
    failures = 0
    key = fresh(directory, "conc")
    clock = Clock()
    windows = [(60, 1000)]

    held = []
    for i in range(ratelimit.MAX_CONCURRENT):
        cm = ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep)
        cm.__enter__()
        held.append(cm)
    failures += check("cap holders recorded",
                      len(read_state(key)["holders"]) == ratelimit.MAX_CONCURRENT)

    # One more has nothing to wait for but another process finishing, so it
    # polls to the pacing timeout and then hands the wait upwards.
    try:
        with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
            failures += check("cap holds", False, "admitted past MAX_CONCURRENT")
    except ratelimit.Throttled as t:
        failures += check("cap retryAfter", t.retry_after == ratelimit.SHORT_RETRY,
                          "%.1f" % t.retry_after)
        failures += check("cap polled to the timeout",
                          abs(clock.slept - ratelimit.PACE_TIMEOUT) < ratelimit.CONCURRENCY_POLL * 2,
                          "slept %.2f" % clock.slept)

    held.pop().__exit__(None, None, None)
    failures += check("release frees a slot",
                      len(read_state(key)["holders"]) == ratelimit.MAX_CONCURRENT - 1)
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    for cm in held:
        cm.__exit__(None, None, None)
    failures += check("all released", read_state(key)["holders"] == [])

    # A process that died holding a slot: reaped by its pid being gone.
    gone = subprocess.Popen(["true"])
    gone.wait()                                  # reaped, so its pid is free again
    dead = gone.pid
    clock = Clock()
    ratelimit._save(key, ratelimit._State(
        stamps=[], cooldownUntil=0.0, usage={},
        holders=[[dead, clock.now(), "dead-%d" % i] for i in range(ratelimit.MAX_CONCURRENT)]))
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("dead holder reaped", clock.slept == 0, "slept %.1f" % clock.slept)

    # A slot held by a live process (this one) that never released: reaped by
    # age, so a crash between the acquire and the release heals on its own.
    clock = Clock()
    ratelimit._save(key, ratelimit._State(
        stamps=[], cooldownUntil=0.0, usage={},
        holders=[[os.getpid(), clock.now() - ratelimit.STALE_HOLDER - 1, "old-%d" % i]
                 for i in range(ratelimit.MAX_CONCURRENT)]))
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("stale holder reaped", clock.slept == 0, "slept %.1f" % clock.slept)
    print("concurrency slots")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_attempt_loop(directory, verbose):
    failures = 0
    key = fresh(directory, "loop")
    clock = Clock()
    windows = [(60, 1000)]

    tries = [0]

    def flaky():
        tries[0] += 1
        if tries[0] < 3:
            raise ratelimit.Retry(2.0)
        return "ok"

    got = ratelimit.attempt_loop(key, windows, flaky, now=clock.now, sleep=clock.sleep)
    failures += check("attempt_loop retries", got == "ok" and tries[0] == 3, "%r" % got)
    failures += check("attempt_loop slept the short waits", abs(clock.slept - 4.0) < 0.001,
                      "slept %.1f" % clock.slept)
    failures += check("a success records no cooldown", read_state(key)["cooldownUntil"] == 0)

    # A long wait is never slept here: it is recorded and handed upwards.
    key = fresh(directory, "loop2")
    clock = Clock()

    def throttled():
        raise ratelimit.Retry(300.0)

    try:
        ratelimit.attempt_loop(key, windows, throttled, now=clock.now, sleep=clock.sleep)
        failures += check("long wait raises", False, "returned")
    except ratelimit.Throttled as t:
        failures += check("long wait retryAfter", abs(t.retry_after - 300.0) < 0.001)
    failures += check("long wait slept nothing", clock.slept == 0, "slept %.1f" % clock.slept)
    failures += check("long wait recorded",
                      abs(ratelimit.cooldown_remaining(key, now=clock.now) - 300.0) < 0.001)

    # Every attempt exhausted, each asking for a short wait: still a cooldown.
    key = fresh(directory, "loop3")
    clock = Clock()
    count = [0]

    def always():
        count[0] += 1
        raise ratelimit.Retry(1.0)

    try:
        ratelimit.attempt_loop(key, windows, always, now=clock.now, sleep=clock.sleep)
        failures += check("exhausted raises", False, "returned")
    except ratelimit.Throttled as t:
        failures += check("exhausted attempts", count[0] == 3, "%d attempts" % count[0])
        failures += check("exhausted retryAfter", t.retry_after == 1.0)

    # No key: the token endpoint must never wait behind a Graph cooldown.
    ratelimit.report_throttle("loop3", 600, now=clock.now)
    failures += check("unpaced ignores cooldowns",
                      ratelimit.attempt_loop(None, windows, lambda: "free",
                                             now=clock.now, sleep=clock.sleep) == "free")
    print("attempt_loop")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_retry_after(verbose):
    failures = 0
    import email.utils

    cases = [
        ({"Retry-After": "12"}, 12.0),
        ({"Retry-After": " 3.5 "}, 3.5),
        ({"Retry-After": "not a number"}, None),
        ({}, None),
        # Not a wait at all: the header is read as missing.
        ({"Retry-After": "inf"}, None),
        ({"Retry-After": "1e400"}, None),
        ({"Retry-After": "nan"}, None),
        # Longer than any limit the service has: the longest cooldown.
        ({"Retry-After": "99999999999"}, ratelimit.MAX_COOLDOWN),
    ]
    for headers, want in cases:
        got = ratelimit.retry_after_of(headers)
        failures += check("retry_after_of %r" % headers, got == want, "%r" % got)
    failures += check("retry_after_of(None)", ratelimit.retry_after_of(None) is None)

    stamp = email.utils.formatdate(time.time() + 30, usegmt=True)
    got = ratelimit.retry_after_of({"Retry-After": stamp})
    failures += check("retry_after_of an HTTP date", got is not None and 25 < got < 35, "%r" % got)
    far = "Fri, 31 Dec 9999 23:59:59 GMT"
    got = ratelimit.retry_after_of({"Retry-After": far})
    failures += check("retry_after_of a date years ahead", got == ratelimit.MAX_COOLDOWN, "%r" % got)
    print("retry_after_of")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_background(directory, verbose):
    failures = 0
    key = fresh(directory, "background")
    clock = Clock()
    windows = [(60, 5), (3600, 7)]
    for i in range(3):
        with ratelimit.slot(key, windows, reserve=2, now=clock.now, sleep=clock.sleep):
            pass
    try:
        with ratelimit.slot(key, windows, reserve=2, now=clock.now, sleep=clock.sleep):
            failures += check("background stops at the foreground reserve", False)
    except ratelimit.Deferred as deferred:
        failures += check("background wait is local", deferred.retry_after == 60)
    failures += check("background never sleeps for budget", clock.slept == 0)
    failures += check("background does not record a service cooldown", read_state(key)["cooldownUntil"] == 0)
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("foreground can use its reserved budget", len(read_state(key)["stamps"]) == 4)

    key = fresh(directory, "background-slots")
    held = []
    for i in range(ratelimit.MAX_CONCURRENT - 1):
        cm = ratelimit.slot(key, [(60, 100)], reserve=20, now=clock.now, sleep=clock.sleep)
        cm.__enter__()
        held.append(cm)
    try:
        with ratelimit.slot(key, [(60, 100)], reserve=20, now=clock.now, sleep=clock.sleep):
            failures += check("background leaves an HTTP slot", False)
    except ratelimit.Deferred:
        failures += check("background slot wait never parks the lane", clock.slept == 0)
    with ratelimit.slot(key, [(60, 100)], now=clock.now, sleep=clock.sleep):
        failures += check("foreground takes its HTTP slot", len(read_state(key)["holders"]) == ratelimit.MAX_CONCURRENT)
    for cm in held:
        cm.__exit__(None, None, None)

    # Every process sees room at startup; only two may actually spend it.
    key = fresh(directory, "background-race")
    ratelimit._save(key, {"stamps": [time.time()] * 78, "holders": [], "cooldownUntil": 0, "usage": {}})
    script = (
        "import sys\n"
        "sys.path.insert(0, %r)\n"
        "import ratelimit\n"
        "try:\n"
        "    with ratelimit.slot(sys.argv[1], [(60,100),(3600,350)], reserve=20):\n"
        "        print('admitted')\n"
        "except ratelimit.Deferred:\n"
        "    print('deferred')\n"
    ) % os.path.dirname(os.path.abspath(__file__))
    workers = [subprocess.Popen([sys.executable, "-c", script, key], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=dict(os.environ, NOTE_NOTE_RATE_DIR=directory))
               for _ in range(8)]
    admitted = 0
    for worker in workers:
        output, error = worker.communicate(timeout=10)
        failures += check("background race worker completes", worker.returncode == 0, error.decode())
        admitted += int(output.strip() == b"admitted")
    failures += check("competing processes preserve the reserve atomically",
                      admitted == 2 and len(read_state(key)["stamps"]) == 80)
    print("background admission and foreground reserve")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


# ---------------------------------------------------------------- real locks

HAMMER = r"""
import json, os, sys, time
sys.path.insert(0, %(lib)r)
import ratelimit
key, rounds = sys.argv[1], int(sys.argv[2])
windows = json.loads(sys.argv[3])
log = []
for i in range(rounds):
    with ratelimit.slot(key, windows):
        held_from = time.time()
        time.sleep(0.02)                 # long enough for the cap to bind
        log.append([held_from, time.time()])
sys.stdout.write(json.dumps(log))
"""


def test_usage(directory, verbose):
    """Every admitted request is counted by the hour under what its process
    is doing, and for the process itself."""
    failures = 0
    key = fresh(directory, "usage")
    windows = [(60, 100)]
    clock = Clock(7200.0)
    before = ratelimit.spent(key)
    ratelimit.doing("save")
    for _ in range(3):
        with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
            pass
    ratelimit.doing("open page!")
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("requests are counted under what the process is doing",
                      ratelimit.usage(key, now=clock.now) == {7200: {"save": 3, "open_page_": 1}},
                      "%r" % ratelimit.usage(key, now=clock.now))
    failures += check("a process knows what it spent", ratelimit.spent(key) - before == 4)
    failures += check("a key nothing was asked of has spent nothing", ratelimit.spent("usage-untouched") == 0)

    clock.t += 3600
    ratelimit.doing("")
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("each hour is counted apart, and an unnamed process as unnamed",
                      ratelimit.usage(key, now=clock.now) == {7200: {"save": 3, "open_page_": 1},
                                                              10800: {ratelimit.UNNAMED: 1}},
                      "%r" % ratelimit.usage(key, now=clock.now))

    # A deferred or throttled request was never sent, so it is not counted.
    ratelimit.report_throttle(key, 30, now=clock.now)
    try:
        with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
            pass
    except ratelimit.Throttled:
        pass
    failures += check("a refused request is not counted",
                      ratelimit.usage(key, now=clock.now)[10800] == {ratelimit.UNNAMED: 1})
    ratelimit.clear_throttle(key)

    clock.t += ratelimit.USAGE_HOURS * 3600
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("hours older than the ledger keeps are dropped",
                      list(ratelimit.usage(key, now=clock.now)) == [int(clock.t // 3600) * 3600],
                      "%r" % ratelimit.usage(key, now=clock.now))

    # No caller can grow the state file: past the cap a new name is unnamed.
    key = fresh(directory, "usage-names")
    clock = Clock(7200.0)
    for index in range(ratelimit.MAX_PURPOSES + 3):
        ratelimit.doing("purpose-%d" % index)
        with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
            pass
    counts = ratelimit.usage(key, now=clock.now)[7200]
    failures += check("an hour counts under a bounded number of names",
                      len(counts) == ratelimit.MAX_PURPOSES and counts[ratelimit.UNNAMED] == 4, "%r" % counts)
    key = fresh(directory, "usage-long")
    ratelimit.doing("x" * 200)
    with ratelimit.slot(key, windows, now=clock.now, sleep=clock.sleep):
        pass
    failures += check("a name is bounded",
                      ratelimit.usage(key, now=clock.now) == {7200: {"x" * ratelimit.MAX_PURPOSE_LENGTH: 1}})

    # A state file from before the ledger, and one holding what this module
    # never wrote, are read as no usage rather than refused.
    key = fresh(directory, "usage-old")
    ratelimit.doing("")
    write(ratelimit.state_path(key), b'{"stamps": [], "holders": [], "cooldownUntil": 0}')
    failures += check("a state file without usage has none", ratelimit.usage(key) == {})
    write(ratelimit.state_path(key), json.dumps({"stamps": [], "holders": [], "cooldownUntil": 0, "usage": {
        "2": {"save": 2, "bad": -1, "worse": "many", "x" * 99: 1}, "soon": {"save": 1}, "3": ["save"],
        "\u00b2": {"save": 1}, "9" * 5000: {"save": 1}, "-1": {"save": 1}, "1.5": {"save": 1}}}).encode())
    failures += check("usage this module did not write is left out",
                      ratelimit.usage(key, now=Clock(7200.0).now) == {7200: {"save": 2}},
                      "%r" % ratelimit.usage(key, now=Clock(7200.0).now))
    with ratelimit.slot(key, windows, now=Clock(7200.0).now, sleep=clock.sleep):
        pass
    failures += check("and a request is still admitted and counted beside it",
                      ratelimit.usage(key, now=Clock(7200.0).now) == {7200: {"save": 2, ratelimit.UNNAMED: 1}},
                      "%r" % ratelimit.usage(key, now=Clock(7200.0).now))
    print("usage")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_spacing(directory, verbose):
    """How far apart an operation should be repeated for the budget to last."""
    failures = 0
    windows = [(3600, 120)]

    def spaced(stamps, cost=2, now=10000.0, reserve=20, over=windows):
        key = fresh(directory, "spacing")
        ratelimit._save(key, {"stamps": stamps, "holders": [], "cooldownUntil": 0, "usage": {}})
        return ratelimit.spacing(key, over, cost, reserve=reserve, now=lambda: now)

    failures += check("an unused budget spaces nothing", spaced([]) == 0)
    failures += check("under half the budget nothing is spaced", spaced([9990.0] * 49) == 0)
    # 50 of the 100 allowed are spent, all ten seconds ago: the 50 left have
    # to last the 3590 seconds until the first comes back.
    failures += check("past half, what is left is spread until the window gives requests back",
                      abs(spaced([9990.0] * 50) - 2 * 3590 / 50) < 1e-9, "%r" % spaced([9990.0] * 50))
    failures += check("a costlier operation is spaced further",
                      abs(spaced([9990.0] * 50, cost=5) - 5 * 3590 / 50) < 1e-9)
    failures += check("an operation that costs nothing is not spaced", spaced([9990.0] * 99, cost=0) == 0)
    # Requests about to leave the window give the budget back soon.
    failures += check("a window about to give requests back spaces little",
                      abs(spaced([6410.0] * 50) - 2 * 10 / 50) < 1e-9, "%r" % spaced([6410.0] * 50))
    failures += check("with less than one operation left, the wait is for the window",
                      spaced([9990.0] * 99) == 3590, "%r" % spaced([9990.0] * 99))
    failures += check("the reserve is left alone", spaced([9990.0] * 105) == 3590)
    failures += check("stamps outside the window are not counted", spaced([6000.0] * 90) == 0)
    failures += check("the widest gap of every window is the answer",
                      abs(spaced([9990.0] * 50, over=[(60, 1000), (3600, 120)]) - 2 * 3590 / 50) < 1e-9)
    key = fresh(directory, "spacing")
    ratelimit._save(key, {"stamps": [9990.0] * 60, "holders": [], "cooldownUntil": 0, "usage": {}})
    ratelimit.spacing(key, windows, 2, now=lambda: 10000.0)
    failures += check("asking admits nothing", len(read_state(key)["stamps"]) == 60)
    print("spacing")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_hammer(directory, verbose):
    """Eight processes, one key, at once. Nothing here is faked."""
    failures = 0
    key = fresh(directory, "hammer")
    span, budget, rounds, workers = 0.5, 8, 5, 8
    # A wide second window keeps every stamp in the file, so the check below
    # reads exactly what the pacer recorded rather than what survived a trim.
    windows = json.dumps([[span, budget], [3600, 100000]])
    lib = os.path.dirname(os.path.abspath(__file__))
    script = HAMMER % {"lib": lib}

    procs = [subprocess.Popen([sys.executable, "-c", script, key, str(rounds), windows],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=dict(os.environ, NOTE_NOTE_RATE_DIR=directory))
             for _ in range(workers)]
    holds = []
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=180)
        if proc.returncode != 0:
            failures += check("hammer worker", False, stderr.decode()[-400:])
            continue
        holds.extend(json.loads(stdout))

    failures += check("hammer ran every request", len(holds) == workers * rounds,
                      "%d of %d" % (len(holds), workers * rounds))

    # 1. The window, as the state file recorded it: no `span` seconds may hold
    #    more than `budget` admissions.
    stamps = sorted(read_state(key)["stamps"])
    worst = 0
    for i, t in enumerate(stamps):
        inside = sum(1 for s in stamps if t - span < s <= t)
        worst = max(worst, inside)
    failures += check("rolling window never exceeded", worst <= budget,
                      "%d admissions inside %.1fs (budget %d)" % (worst, span, budget))
    failures += check("every request stamped", len(stamps) == workers * rounds,
                      "%d stamps" % len(stamps))

    # 2. The concurrency cap, as the workers experienced it: the held
    #    intervals sit strictly inside the file's own, so an overlap here is a
    #    real one.
    edges = [(a, 1) for a, _ in holds] + [(b, -1) for _, b in holds]
    edges.sort()
    live = peak = 0
    for _, delta in edges:
        live += delta
        peak = max(peak, live)
    failures += check("concurrency cap never exceeded", peak <= ratelimit.MAX_CONCURRENT,
                      "%d held at once (cap %d)" % (peak, ratelimit.MAX_CONCURRENT))
    if verbose:
        print("  peak concurrency %d, busiest window %d/%d" % (peak, worst, budget))
    failures += check("hammer left no holder", read_state(key)["holders"] == [],
                      "%r" % read_state(key)["holders"])
    print("eight processes on one key (%d requests)" % len(holds))
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="note-note-rate-selftest-") as directory:
        os.environ["NOTE_NOTE_RATE_DIR"] = directory
        total = 0
        total += test_windows(directory, args.verbose)
        total += test_cooldown(directory, args.verbose)
        total += test_state_file_is_read_safely(directory, args.verbose)
        total += test_concurrency(directory, args.verbose)
        total += test_attempt_loop(directory, args.verbose)
        total += test_retry_after(args.verbose)
        total += test_background(directory, args.verbose)
        total += test_usage(directory, args.verbose)
        total += test_spacing(directory, args.verbose)
        total += test_hammer(directory, args.verbose)

    if FAILURES:
        print("\n%d failure(s):" % len(FAILURES))
        for line in FAILURES:
            print("  - " + line)
        return 1
    print("\nall green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
