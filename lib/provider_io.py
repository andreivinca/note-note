"""The error and IO shape every provider script answers with.

`out`, `fail`, `load_json`, `save_private` and `read_payload` existed twice,
byte for byte: once in `services/microsoft/msgraph.py`, which onenote.py and
sticky.py import from, and once in `plugins/org.note-note.notion/notion.py`, which had
its own. Identical copies are how a correction stops travelling — the next
fix to `save_private`'s atomic write would have been made in one of them and
believed to be everywhere. There is one of each here instead, and msgraph.py
re-exports them so its importers never had to learn a new name.

The two HTTP status groups are here for the same reason. `msgraph.http()`,
`onenote.graph_raw()` and `notion.api()` each decided on their own which
failures were worth another attempt, and by the time anyone compared them the
three answers disagreed and none of them covered a 500. They now read the
same two names.

The bounded response reader and the redirect refusal are here for the same
reason: three readers existed, and the oldest did not enforce the deadline
its docstring promised.

`load_json` and `read_payload` — how a provider reads back its tokens, the
account config, its caches and its payloads — read through
`lib/readfile.py` (docs/security.md, rules 1 and 9), against a cap the
file's owner names.

Standard library only, and `lib/` is already on the path of every script that
imports this.
"""
import http.client
import json, os, sys, time, urllib.request

import fileio
import readfile

# Where a provider keeps what it keeps: its state (tokens, merge records)
# and its caches. The host names them (services/platform/Platform.qml);
# a script run by hand falls back to the Omarchy locations.
HOME = os.path.expanduser("~")
STATE_DIR = os.environ.get("NOTE_NOTE_STATE_DIR") or os.path.join(os.environ.get("XDG_STATE_HOME", HOME + "/.local/state"), "omarchy")
CACHE_DIR = os.environ.get("NOTE_NOTE_CACHE_DIR") or os.path.join(os.environ.get("XDG_CACHE_HOME", HOME + "/.cache"), "omarchy")
# Where the host stages a pasted picture (services/clipboard/clipboard.py):
# the one place outside its own caches a provider takes a file to upload.
PASTE_DIR = os.environ.get("NOTE_NOTE_PASTE_DIR") or os.path.join(CACHE_DIR, "note-note-paste")

# A save's payload — a note's title and body — whether it arrives on stdin or
# in a file: the one limit the host's own writer keeps (lib/fileio.py).
MAX_PAYLOAD = fileio.MAX_PAYLOAD
# A provider's own JSON file when its owner names no cap of its own. The
# largest kept by default, OneNote's listing of up to 3,000 pages, takes a
# few MiB.
MAX_PRIVATE_FILE = 8 * 1024 * 1024


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def fail(msg, code=1, kind=None, retry_after=None):
    """The one error shape every provider script answers with.

    `kind` is what the queue in the host reads (docs/providers.md):
    "throttled" parks that provider's lane until `retryAfter` seconds have
    passed and then re-runs the job, "transient" re-runs the job a few times
    on its own, and anything else — including no kind at all, which is every
    error this plugin had before — is shown to the user as it stands.
    """
    payload = {"error": msg}
    if kind:
        payload["kind"] = kind
    if retry_after is not None:
        payload["retryAfter"] = round(float(retry_after), 3)
    out(payload)
    sys.exit(code)


def fail_throttled(error):
    """A `ratelimit.Throttled` as the queue expects to read it."""
    fail("rate limited — retrying in %ds" % max(1, round(error.retry_after)),
         kind="throttled", retry_after=error.retry_after)


def json_object(text):
    """`text` as a JSON object, or None when it is not one: not JSON, nested
    past what the parser can follow, or JSON whose top level is not an object.
    Every file and payload a provider reads is an object, so anything else
    is as unreadable as a corrupt one."""
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def load_json(path, default, cap=MAX_PRIVATE_FILE):
    """The JSON object stored at `path`, or `default`.

    Read the one bounded way (lib/readfile.py): a symlink, a FIFO or any
    other special file is refused without waiting on it, and so is a file
    of more than `cap` bytes. A file that is missing, unreadable, too large,
    not UTF-8, or not a JSON object is answered with `default`, as if it were
    not there: a cache is fetched again, and a token that cannot be read is
    no sign-in.
    """
    result = readfile.read_document(path, cap)
    if result.get("error"):
        return default
    value = json_object(result["text"])
    return default if value is None else value


def save_private(path, obj):
    """A private JSON file, committed whole (fileio.write_atomic): 0600 in a
    0700 directory, whatever the file had before."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fileio.write_atomic(path, json.dumps(obj), mode=0o600)


def discard(path):
    """Remove a file. One that is already gone counts as removed; every
    other failure is raised, because a caller that reports a credential as
    deleted must not be wrong about it."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def read_payload(path):
    """A JSON object payload, or None when it is not one: from stdin when
    path is "-" (how the plugin passes secrets and note bodies — nothing
    touches a shared temp directory), otherwise from the file at `path`.

    The limit is MAX_PAYLOAD bytes, counted before anything is decoded: a
    body of three-byte characters is three times as long here as it is in
    characters. A payload over it fails the command; one that is not UTF-8
    or not a JSON object is None.
    """
    if path == "-":
        raw = sys.stdin.buffer.read(MAX_PAYLOAD + 1)
        if len(raw) > MAX_PAYLOAD:
            fail("payload too large")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    else:
        result = readfile.read_document(path, MAX_PAYLOAD)
        if result.get("kind") == "too-large":
            fail("payload too large")
        if result.get("error"):
            return None
        text = result["text"]
    return json_object(text)


# ---------------------------------------------------------- HTTP transport

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses every redirect. A request that carries a bearer token, or a
    signed download URL that is a credential in itself, goes only where it
    was addressed; an opener built with this answers a redirect with the
    HTTPError it is, for the caller to refuse.

    `urlopen` follows redirects, and urllib copies a request's headers —
    `Authorization` among them — to wherever the redirect points, another
    host or plain http included. So every transport that sends a credential
    opens through `urllib.request.build_opener(NoRedirect)`, never urlopen.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_bounded(response, max_bytes, deadline=None):
    """The body of a response, at most `max_bytes` long — one byte more is an
    OverflowError — and, when `deadline` (a `time.monotonic()` value) is
    given, arrived by then, or a TimeoutError.

    A socket timeout bounds one read, not the transfer: a peer that drips a
    byte within every timeout keeps a fetch alive for as long as it likes,
    which is what the deadline is for. The body is taken with `read1`, which
    returns after one socket read; `read(n)` waits for the full n bytes and
    could outlive the deadline on the same drip.

    A body that ends before its Content-Length is an `http.client.IncompleteRead`,
    as `read()` would raise: `read1` answers a connection closed early with
    an empty read, which would otherwise pass part of a resource for all of
    it. A chunked body cut short raises the same from `read1` itself.
    """
    chunks, size = [], 0
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("the response did not arrive in time")
        chunk = response.read1(min(65536, max_bytes + 1 - size))
        if not chunk:
            owed = getattr(response, "length", None)
            if owed:
                raise http.client.IncompleteRead(b"".join(chunks), owed)
            return b"".join(chunks)
        size += len(chunk)
        if size > max_bytes:
            raise OverflowError("response larger than %d bytes" % max_bytes)
        chunks.append(chunk)


def read_error_body(error, max_bytes, deadline):
    """An HTTP error's body, bounded like any other (read_bounded), and
    closed once read. It only explains a status the caller already has, so
    one that is larger than `max_bytes` or has not arrived by `deadline` is
    answered as empty and the status speaks for itself."""
    with error:
        try:
            return read_bounded(error, max_bytes, deadline)
        except (OverflowError, OSError, http.client.HTTPException):
            return b""


# ------------------------------------------------------- HTTP classification

# A 429 or a 503 is the service telling this account to stop for a while, and
# both may carry a `Retry-After` saying how long. The transport records the
# cooldown independently of its retry policy: an uncertain mutation must
# not become a Retry/Throttled signal that authorizes repeating the write.
THROTTLED_STATUSES = (429, 503)
# A 500, a 502 or a 504 is one request going wrong at the far end, not the
# account being cut off, and it carries no `Retry-After` to park a lane on.
# Parking every other request behind one bad page would be the wrong trade, so
# these re-run that one job — 2.5s, 5s, 10s — and the third answer is
# delivered whatever it says (docs/providers.md, the `kind` table).
TRANSIENT_STATUSES = (500, 502, 504)


def error_message(body, limit=200):
    """The human half of an error body, whatever shape it arrived in.

    Graph answers `{"error": {"message": …}}` and Notion `{"message": …}`, but
    a 502 or a 504 usually comes from a gateway sitting in front of either and
    is a page of HTML instead. So JSON is read as JSON and anything else is
    passed through as one line of text, bounded — this string ends up in a
    message a person reads.
    """
    if isinstance(body, bytes):
        body = body.decode(errors="replace")
    text = (body or "").strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        return " ".join(text.split())[:limit]
    if isinstance(parsed, dict):
        inner = parsed.get("error")
        if isinstance(inner, dict):
            return str(inner.get("message") or inner.get("code") or "")[:limit]
        return str(parsed.get("message") or inner or "")[:limit]
    return " ".join(text.split())[:limit]


def transient_message(status, body=b""):
    """What a `TRANSIENT_STATUSES` response says, for the user. The status
    and the server's own words travel with it because the third attempt's
    answer is delivered as it stands, and by then this line is all the user
    gets. Graph is why that matters: it returns transient 500s in normal
    operation and says so in the body."""
    detail = error_message(body)
    return "server error %d%s" % (status, ": " + detail if detail else "")


def fail_transient(status, body=b""):
    """A `TRANSIENT_STATUSES` response as the queue expects to read it."""
    fail(transient_message(status, body), kind="transient")
