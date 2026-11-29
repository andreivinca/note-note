#!/usr/bin/env python3
"""Cross-process request pacing for Note Note's provider scripts.

Every HTTP request this plugin makes happens inside a short-lived `python3`
process: the host spawns one per operation, and one operation can be forty
requests. Nothing in such a process outlives it, so the only place a budget
can be kept is a file. This module keeps one per *rate key* — a small JSON
document guarded by `flock` — and admits requests against it.

The division of labour with the QML side is the point (docs/engine-notes.md).
This layer paces individual *requests* and sleeps **short** waits only, up to
`PACE_TIMEOUT`. A longer wait is never slept out here: a script blocked for
ten minutes is a process the host cannot answer for, and the user cannot
close. It becomes a `Throttled`, which the script reports as
`{"kind":"throttled","retryAfter":N}`, and the queue in the host parks that
provider's lane until the wait is over. Two layers, one wait, never both.

Admission is by **sliding-window count**, not by a fixed gap: while the
rolling counts are under budget every request goes straight through, so a
cold listing runs at full speed and only a genuinely heavy hour is paced. A
separate **concurrency** cap bounds how many requests one key may have in
flight across every process at once — Microsoft allows five per app+user.

The same file says where a budget went (`usage`): every admitted request is
counted by the hour under what its process was doing, as the script named it
(`doing`). And it says how far apart an operation that costs requests should
be repeated for what is left to last (`spacing`).

Standard library and the lib/ modules beside it, importable by an external provider:

    import ratelimit
    ratelimit.doing("save")
    with ratelimit.slot("my-api", [(60, 100)]):
        ...one request...
"""
import contextlib
import errno
import fcntl
import json
import math
import os
import re
import time
import uuid

import fileio
from provider_io import CACHE_DIR, load_json

# One directory, two files per key: <key>.json (the state) and <key>.lock (the
# flock). Overridable so the selftest never touches the real budget.
DEFAULT_DIR = os.path.join(CACHE_DIR, "note-note-rate")

# How long a request may wait *inside* the script before the wait becomes the
# host's problem instead. Twenty seconds is under every timeout above us and
# far under the tens of minutes a throttled Graph account stays throttled.
PACE_TIMEOUT = 20.0
# What a 429 without a `Retry-After` costs. OneNote's usually carry none, and
# a throttled account is throttled for far longer than a backoff guesses, so
# the honest answer is a real cooldown rather than three quick retries that
# spend budget to learn nothing.
DEFAULT_COOLDOWN = 60.0
# The longest cooldown recorded. Microsoft's widest OneNote window is an hour
# (400 requests per hour), so a service that asks for longer is asking for
# more than any limit it has; a wait that long is cut to this, and every
# admission cuts a stored one that is longer (a clock set back, a state file
# from before this cap).
MAX_COOLDOWN = 3600.0
# A blip (503, a dropped connection) is worth one short wait in-process.
SHORT_RETRY = 5.0

# Microsoft allows 5 concurrent requests per app+user; 4 leaves headroom for
# a request already in flight from another process we cannot see.
MAX_CONCURRENT = 4
# A slot holder whose process died mid-request would otherwise hold its slot
# for ever. Holders are reaped by pid *and* by age: 90 s is longer than any
# request this plugin makes (the longest read deadline is 60 s).
STALE_HOLDER = 90.0
# While the concurrency cap is full there is nothing to compute a wait from —
# a slot frees when someone else finishes — so that one case polls.
CONCURRENCY_POLL = 0.1
# The state file is bounded like everything else here: stamps outside the
# widest window are dropped on every admission, and this is the hard stop.
MAX_STAMPS = 5000
# And bounded on the way in, at the moment of reading (docs/security.md rule
# 1). MAX_STAMPS timestamps is about 100 KB of JSON, so anything past this is
# not a state file we wrote and is not worth parsing to find out.
MAX_STATE_BYTES = 256 * 1024
# The hours of use kept (`usage`): two days answer where a day's budget went.
USAGE_HOURS = 48
# The names one hour counts under, UNNAMED among them, each at most this
# long. A script names a handful; past this a request is counted as UNNAMED,
# so no caller can grow the state file.
MAX_PURPOSES = 32
MAX_PURPOSE_LENGTH = 32
UNNAMED = "unnamed"
# An hour of use is kept under the count of hours since the epoch.
HOUR_KEY = re.compile(r"[0-9]{1,10}")
# While less than this share of a window is spent, nothing is spaced out
# (`spacing`): light use is never slowed.
FREE_SHARE = 0.5


class Throttled(Exception):
    """The wait is longer than this process should sit on. `retry_after` is
    how many seconds the caller (ultimately the queue in the host) should
    wait before trying again."""

    def __init__(self, retry_after=DEFAULT_COOLDOWN, message=""):
        self.retry_after = float(retry_after)
        Exception.__init__(self, message or "throttled for %.0fs" % self.retry_after)


class Retry(Exception):
    """One attempt asked to be repeated after `after` seconds. Raised by the
    `once()` body of `attempt_loop`, never seen by its callers: the loop
    either sleeps it out or turns it into a `Throttled`."""

    def __init__(self, after):
        self.after = float(after)
        Exception.__init__(self, "retry in %.1fs" % self.after)


class Deferred(Exception):
    """Optional work yielded to the foreground reserve; no service throttle."""

    def __init__(self, retry_after):
        self.retry_after = float(retry_after)
        super().__init__("background work deferred for %.1fs" % self.retry_after)


# ---------------------------------------------------------------- this process

# A process is one operation (the host spawns one per job), so what it is
# doing is said once, and every request it is admitted for counts under it.
_purpose = UNNAMED
# key -> the requests this process has been admitted for.
_spent = {}


def doing(purpose):
    """Name what this process is doing: its requests are counted under it
    (`usage`). Called once, by the script's entry point."""
    global _purpose
    _purpose = _safe(purpose)[:MAX_PURPOSE_LENGTH] if purpose else UNNAMED


def spent(key):
    """The requests this process has been admitted for under `key`."""
    return _spent.get(key, 0)


# ---------------------------------------------------------------- state files

def _dir():
    return os.environ.get("NOTE_NOTE_RATE_DIR") or DEFAULT_DIR


def _safe(key):
    """A rate key is a file name, and an external provider chooses it."""
    out = "".join(c if (c.isalnum() or c in "._-") else "_" for c in str(key))
    return (out or "key")[:64]


def state_path(key):
    return os.path.join(_dir(), _safe(key) + ".json")


class _State(dict):
    """The key's state, with a flag saying whether it needs writing back."""
    dirty = False


def _load(key):
    st = _State(stamps=[], holders=[], cooldownUntil=0.0, usage={})
    # Read the one bounded way (provider_io.load_json over lib/readfile.py,
    # docs/security.md rules 1 and 9): cap+1 bytes once, never through a
    # symlink, and never waiting on a FIFO — this runs under the key's flock,
    # so a read that blocked would stall every process on the key. A budget
    # that cannot be read is a budget of nothing spent, which is the safe way
    # round: the request goes through, and the next 429 records a cooldown the
    # same as ever.
    raw = load_json(state_path(key), {}, MAX_STATE_BYTES)
    stamps = raw.get("stamps")
    if isinstance(stamps, list):
        st["stamps"] = [float(s) for s in stamps if isinstance(s, (int, float))][-MAX_STAMPS:]
    holders = raw.get("holders")
    if isinstance(holders, list):
        st["holders"] = [h for h in holders if isinstance(h, list) and len(h) == 3][:64]
    cd = raw.get("cooldownUntil")
    if isinstance(cd, (int, float)) and math.isfinite(cd):
        st["cooldownUntil"] = float(cd)
    usage = raw.get("usage")
    if isinstance(usage, dict):
        st["usage"] = _read_usage(usage)
    return st


def _read_usage(usage):
    """The hours of use a state file holds, each {purpose: count}: only what
    this module could have written, the newest USAGE_HOURS of it."""
    hours = {}
    for hour, counts in usage.items():
        if not isinstance(hour, str) or not HOUR_KEY.fullmatch(hour) or not isinstance(counts, dict):
            continue
        kept = {name: count for name, count in counts.items()
                if isinstance(name, str) and len(name) <= MAX_PURPOSE_LENGTH and type(count) is int and count > 0}
        if kept:
            hours[hour] = dict(list(kept.items())[:MAX_PURPOSES])
    return {hour: hours[hour] for hour in sorted(hours, key=int)[-USAGE_HOURS:]}


def _save(key, st):
    d = _dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    fileio.write_atomic(state_path(key), json.dumps({"stamps": st["stamps"], "holders": st["holders"],
                                                    "cooldownUntil": st["cooldownUntil"],
                                                    "usage": st["usage"]}), mode=0o600)


@contextlib.contextmanager
def _locked(key):
    """The key's state, read and (if the body dirtied it) written back, with
    an exclusive lock held across the whole read-modify-write. The lock file
    is separate from the state file because the state file is replaced by
    rename — locking a file that is about to be unlinked locks nothing.

    Held for a read-modify-write and nothing more. In particular it is *not*
    held while a request runs: `slot()` takes it to admit, releases it, and
    takes it again to release the concurrency slot. That is what lets several
    threads of one process hold slots at once — `flock` counts two
    descriptors on one file as two holders even inside a single process, so a
    lock held across the body would deadlock a thread against itself.
    """
    d = _dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(d, _safe(key) + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        st = _load(key)
        yield st
        if st.dirty:
            _save(key, st)
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


# ---------------------------------------------------------------- admission

def _alive(pid):
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError, ValueError, TypeError):
        # Not ours to signal, or not a pid at all: err towards "in use", and
        # let the age check reap it.
        return True
    except OSError as e:
        return e.errno != errno.ESRCH
    return True


def _reap(st, t):
    """Drop holders whose process is gone or whose slot is older than any
    request can legitimately be, and stamps no window can still see."""
    kept = [h for h in st["holders"] if (t - _num(h[1])) <= STALE_HOLDER and _alive(h[0])]
    if len(kept) != len(st["holders"]):
        st["holders"] = kept
        st.dirty = True
    if st["cooldownUntil"] and st["cooldownUntil"] <= t:
        # The cooldown ran out: forget it here, so the next process to look
        # does not have to. (A still-throttled account simply reports another.)
        st["cooldownUntil"] = 0.0
        st.dirty = True
    if st["cooldownUntil"] > t + MAX_COOLDOWN:
        st["cooldownUntil"] = t + MAX_COOLDOWN
        st.dirty = True


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _trim(st, windows, t):
    span = max([w[0] for w in windows] or [0])
    stamps = [s for s in st["stamps"] if s > t - span]
    if len(stamps) > MAX_STAMPS:
        stamps = stamps[-MAX_STAMPS:]
    if len(stamps) != len(st["stamps"]):
        st["stamps"] = stamps
        st.dirty = True


def window_wait(stamps, windows, t):
    """How long until one more request fits every window. 0 means now.

    A window is (span seconds, budget requests). While fewer than `budget`
    stamps fall inside the last `span` seconds the answer is 0 — which is why
    a burst runs at full speed — and once the window is full the answer is
    when its oldest relevant stamp leaves it.
    """
    wait = 0.0
    for span, budget in windows:
        if budget <= 0 or span <= 0:
            continue
        inside = sorted(s for s in stamps if s > t - span)
        if len(inside) >= budget:
            wait = max(wait, inside[len(inside) - budget] + span - t)
    return wait


def _count(key, st, t):
    """Count one admitted request: for this process (`spent`), and in the
    key's hours of use under what the process is doing (`usage`)."""
    _spent[key] = _spent.get(key, 0) + 1
    hour = int(t // 3600)
    counts = st["usage"].setdefault(str(hour), {})
    named = len(counts) - (UNNAMED in counts)
    name = _purpose if _purpose in counts or named < MAX_PURPOSES - 1 else UNNAMED
    counts[name] = counts.get(name, 0) + 1
    st["usage"] = {kept: st["usage"][kept] for kept in st["usage"] if int(kept) > hour - USAGE_HOURS}


def _acquire(key, windows, now, sleep, reserve=0):
    deadline = now() + PACE_TIMEOUT
    token = "%d-%s" % (os.getpid(), uuid.uuid4().hex[:8])
    while True:
        with _locked(key) as st:
            t = now()
            _reap(st, t)
            _trim(st, windows, t)
            if st["cooldownUntil"] > t:
                raise Throttled(st["cooldownUntil"] - t, "rate cooldown is active")
            limits = [(span, max(1, budget - reserve)) for span, budget in windows] if reserve else windows
            wait = window_wait(st["stamps"], limits, t)
            concurrency = MAX_CONCURRENT - 1 if reserve else MAX_CONCURRENT
            if wait <= 0 and len(st["holders"]) < concurrency:
                st["stamps"].append(t)
                _count(key, st, t)
                st["holders"].append([os.getpid(), t, token])
                st.dirty = True
                return token
            if reserve:
                raise Deferred(wait if wait > 0 else CONCURRENCY_POLL)
            # The concurrency cap has no deadline to compute: a slot frees
            # when another process finishes, so this is the one poll here.
            if wait <= 0:
                wait = CONCURRENCY_POLL
        if now() + wait > deadline:
            raise Throttled(max(wait, SHORT_RETRY), "paced out")
        sleep(wait)


def _release(key, token):
    with _locked(key) as st:
        kept = [h for h in st["holders"] if h[2] != token]
        if len(kept) != len(st["holders"]):
            st["holders"] = kept
            st.dirty = True


@contextlib.contextmanager
def slot(key, windows, now=time.time, sleep=time.sleep, reserve=0):
    """Admit one request against `key`'s budget, and hold a concurrency slot
    for as long as the body runs.

    Raises `Throttled` immediately when a cooldown is recorded, and when the
    projected wait is longer than `PACE_TIMEOUT`. `now`/`sleep` are injected
    so the selftest can run a fake clock.

    A positive reserve leaves requests in every window and one HTTP slot
    for the foreground. It raises Deferred immediately when optional work
    cannot fit, without sleeping or recording a service cooldown.
    """
    # The reserve is checked under the admission lock, so two background
    # workers cannot both spend the last request after an advisory check.
    token = _acquire(key, windows, now, sleep, reserve)
    try:
        yield
    finally:
        try:
            _release(key, token)
        except OSError:
            pass    # a released slot that cannot be written is reaped by age


def report_throttle(key, retry_after=DEFAULT_COOLDOWN, now=time.time):
    """Record that the service said no. Every process that starts during the
    cooldown then fails fast, without touching the network."""
    until = now() + min(max(float(retry_after), 1.0), MAX_COOLDOWN)
    with _locked(key) as st:
        if until > st["cooldownUntil"]:
            st["cooldownUntil"] = until
            st.dirty = True
    return until


def clear_throttle(key):
    """Forget a recorded cooldown — a request got through, so it is over."""
    with _locked(key) as st:
        if st["cooldownUntil"]:
            st["cooldownUntil"] = 0.0
            st.dirty = True


def cooldown_remaining(key, now=time.time):
    """Seconds left on the recorded cooldown; 0 when there is none."""
    with _locked(key) as st:
        return max(0.0, st["cooldownUntil"] - now())


def background_delay(key, windows, reserve=20, now=time.time):
    """Advisory delay for optional work, leaving budget for interactive calls.

    This does not reserve a slot or impose a cooldown. The eventual request
    still uses slot() and the ordinary limits. Only the background caller
    waits when its smaller budget is full.
    """
    with _locked(key) as st:
        t = now()
        limits = [(span, max(1, budget - reserve)) for span, budget in windows]
        return max(0.0, st["cooldownUntil"] - t, window_wait(st["stamps"], limits, t))


def spacing(key, windows, cost, reserve=20, now=time.time):
    """How many seconds apart an operation costing `cost` requests should be
    repeated for `key`'s budget to last: 0 while there is plenty.

    While less than FREE_SHARE of a window is spent the answer is 0. Past
    that, what is left has to last until the window gives requests back,
    which is when its oldest stamp leaves it: the operations are spread
    evenly over that time. `reserve` requests are left out of the count, for
    whatever else the budget is for. With less than one operation left, the
    answer is that time itself.

    This admits nothing and records nothing: the caller repeats its
    operation no sooner, and every request still goes through `slot`.
    """
    if cost <= 0:
        return 0.0
    with _locked(key) as st:
        t = now()
        gap = 0.0
        for span, budget in windows:
            inside = sorted(s for s in st["stamps"] if s > t - span)
            allowed = budget - reserve
            if allowed <= 0 or len(inside) < allowed * FREE_SHARE:
                continue
            returning = inside[0] + span - t
            left = allowed - len(inside)
            gap = max(gap, returning if left < cost else cost * returning / left)
        return gap


def usage(key, now=time.time):
    """Where `key`'s budget went: {hour: {purpose: requests}} for the last
    USAGE_HOURS hours that saw any, each hour named by the epoch second it
    began at and each purpose as its process named it (`doing`)."""
    with _locked(key) as st:
        oldest = int(now() // 3600) - USAGE_HOURS
        return {int(hour) * 3600: dict(counts) for hour, counts in st["usage"].items() if int(hour) > oldest}


def retry_after_of(headers):
    """`Retry-After` as seconds — a count or an HTTP date — or None.

    Graph's OneNote 429s usually carry no such header at all, which is why
    every caller has to decide what a missing one means (see DEFAULT_COOLDOWN).
    A value that is not a finite number reads as missing; one longer than
    MAX_COOLDOWN as MAX_COOLDOWN.
    """
    if headers is None:
        return None
    try:
        raw = headers.get("Retry-After")
    except AttributeError:
        return None
    if raw is None:
        return None
    raw = str(raw).strip()
    try:
        seconds = float(raw)
    except ValueError:
        seconds = None
    if seconds is not None:
        return min(max(0.0, seconds), MAX_COOLDOWN) if math.isfinite(seconds) else None
    try:
        from email.utils import parsedate_to_datetime
        import datetime
        when = parsedate_to_datetime(raw)
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=datetime.timezone.utc)
        return min(max(0.0, (when - datetime.datetime.now(datetime.timezone.utc)).total_seconds()), MAX_COOLDOWN)
    except (TypeError, ValueError, OverflowError, ImportError):
        return None


# ---------------------------------------------------------------- retry loop

@contextlib.contextmanager
def _maybe_slot(key, windows, now, sleep, reserve=0):
    if key:
        with slot(key, windows, now=now, sleep=sleep, reserve=reserve):
            yield
    else:
        yield


def attempt_loop(key, windows, once, attempts=3, now=time.time, sleep=time.sleep, reserve=0):
    """Run `once()` under the pacer, repeating what it asks to repeat.

    `once()` returns whatever the caller wants back, or raises `Retry(after)`
    to say the attempt failed in a way that is worth trying again — which is
    where every 429/503 in this plugin ends up. A short `after` is slept here
    and the attempt is repeated; a long one (or one arriving on the last
    attempt) is recorded as this key's cooldown and raised as `Throttled`,
    because a wait that long belongs to the queue in the host, not to a
    process holding a slot.

    `key` may be None — the token endpoint is deliberately unpaced, so that
    signing in never waits behind a Graph cooldown.
    """
    last = None
    for attempt in range(max(1, attempts)):
        retry = None
        with _maybe_slot(key, windows, now, sleep, reserve):
            try:
                return once()
            except Retry as r:
                retry = r
        last = retry
        wait = retry.after
        if attempt + 1 >= attempts or wait > PACE_TIMEOUT:
            break
        sleep(wait)
    wait = last.after if last else DEFAULT_COOLDOWN
    if key:
        report_throttle(key, wait, now=now)
    raise Throttled(wait)
