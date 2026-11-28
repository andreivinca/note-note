#!/usr/bin/env python3
"""Microsoft account service for Note Note providers.

Owns the OAuth 2.0 device-code sign-in, the token file and its refresh, and
the Graph HTTP helpers that provider scripts (sticky.py, onenote.py) import.
It is the Microsoft library's core: README.md beside it lists every
Microsoft endpoint the app calls.
Standard library only. A script says which budget and scopes are its own
with `configure()` before its first request; what cannot be answered is
raised as `GraphError`, carrying the `kind` the host's queue reads, and
the script's entry point turns it into the one JSON error line — no
function here writes to stdout on a script's behalf.

  msgraph.py status              -> {"configured":bool,"signedIn":bool,"account":str}
  msgraph.py login               -> line 1: {"userCode","verificationUri","message"}
                                    then blocks; last line: {"ok":true,"account":...}
  msgraph.py logout              -> {"ok":true} once the token is gone, else {"error"}

The app registration is the provider's own (its `microsoftClientId`, handed
in through the environment below), registered once by the plugin author;
users only sign in to their account. An optional
~/.config/omarchy/note-note.json
{"microsoft": {"<provider id>": {"clientId": ..., "tenant": ...}}}
gives one provider a registration of the user's own instead.
"""
import contextlib
from dataclasses import dataclass, field
from enum import Enum
import fcntl
from http.client import HTTPException  # `http` here is this module's request helper
import json, os, sys, time, urllib.request, urllib.parse, urllib.error, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))
import ratelimit  # noqa: E402
from provider_io import (  # noqa: E402
    out, fail, fail_throttled, load_json, save_private, discard, read_bounded, read_error_body,
    transient_message, NoRedirect, THROTTLED_STATUSES, TRANSIENT_STATUSES, HOME, STATE_DIR,
    MAX_PRIVATE_FILE,
)

CONFIG = os.environ.get("NOTE_NOTE_ACCOUNT_CONFIG") or os.path.join(os.environ.get("XDG_CONFIG_HOME", HOME + "/.config"), "omarchy/note-note.json")
# Each provider signs in on its own: it points the script at its own token
# file (NOTE_NOTE_MS_TOKEN), asks only for its own scopes (NOTE_NOTE_MS_SCOPES)
# and names its own app registration (NOTE_NOTE_MS_CLIENT_ID) — Sticky Notes
# and OneNote share this code and nothing else. NOTE_NOTE_MS_ACCOUNT is the
# provider's id, under which CONFIG may hold a registration of the user's own.
TOKENS = os.environ.get("NOTE_NOTE_MS_TOKEN") or os.path.join(STATE_DIR, "note-note-ms-token.json")
ACCOUNT = os.environ.get("NOTE_NOTE_MS_ACCOUNT", "")
# The provider's public-client registration (Microsoft Entra: personal and
# work accounts, public client flows enabled). Every user of that provider
# signs in through it. Empty — no provider behind the call — and nobody can.
CLIENT_ID = os.environ.get("NOTE_NOTE_MS_CLIENT_ID", "")
TENANT = "common"
GRAPH = "https://graph.microsoft.com/v1.0"
# What the two files this module owns may weigh when read back
# (provider_io.load_json). A token file is a few kilobytes of JWT and refresh
# token; the account config is the user's note-note.json, which the settings
# writer caps the same way (services/settings/config_io.py).
MAX_TOKEN_FILE = 64 * 1024
MAX_CONFIG_FILE = 1024 * 1024


class GraphError(Exception):
    """A request or a sign-in that could not be answered. `kind` is what the
    host's queue reads (docs/providers.md): "transient" re-runs the job
    on its own, none shows the message as it stands. A throttle is not one
    of these — it is `ratelimit.Throttled`, and parks the lane."""

    def __init__(self, message, kind=None):
        super().__init__(message)
        self.kind = kind


@dataclass
class Settings:
    """What the script that imports this says about itself (`configure`).

    The pacing: sticky.py and onenote.py each name their own key, so a
    throttle on one never parks the other (docs/providers.md, the
    rate-key table); left unset, nothing is paced at all, which is what an
    unaware caller gets. A provider that calls OneDrive as well names a
    files key for it, since Microsoft limits OneDrive apart from the
    service the provider's own key is for (`budget_for`). The scopes: each
    provider asks for its own, the required ones on every refresh and the
    optional ones only once granted.
    """
    rate_key: str = None
    rate_windows: list = field(default_factory=list)
    files_rate_key: str = None
    files_rate_windows: list = field(default_factory=list)
    scopes: str = os.environ.get("NOTE_NOTE_MS_SCOPES", "offline_access User.Read")
    optional_scopes: str = os.environ.get("NOTE_NOTE_MS_OPTIONAL_SCOPES", "")
    background_reserve: int = 0


settings = Settings()


@contextlib.contextmanager
def background_requests(reserve=20):
    """Keep optional Graph reads out of the foreground request allowance."""
    previous = settings.background_reserve
    settings.background_reserve = reserve
    try:
        yield
    finally:
        settings.background_reserve = previous


def configure(rate_key, rate_windows, scopes=None, optional_scopes=None,
              files_rate_key=None, files_rate_windows=()):
    """Called once by the provider script, before its first request."""
    settings.rate_key = rate_key
    settings.rate_windows = list(rate_windows)
    settings.files_rate_key = files_rate_key
    settings.files_rate_windows = list(files_rate_windows)
    if scopes is not None:
        settings.scopes = scopes
    if optional_scopes is not None:
        settings.optional_scopes = optional_scopes


def config():
    """The registration this provider signs in through: its own, unless the
    user gave it one of theirs under its id in CONFIG."""
    entries = load_json(CONFIG, {}, MAX_CONFIG_FILE).get("microsoft", {})
    own = entries.get(ACCOUNT, {}) if isinstance(entries, dict) and ACCOUNT else {}
    if not isinstance(own, dict):
        own = {}
    client_id = str(own.get("clientId", "")).strip() or CLIENT_ID
    tenant = str(own.get("tenant", "")).strip() or TENANT
    return client_id, tenant


# Default ceiling for a response body; callers pass their own max_bytes.
MAX_BODY = 8 * 1024 * 1024


GRAPH_ORIGIN = "https://graph.microsoft.com/"
GRAPH_HOST = "graph.microsoft.com"
# The Graph paths that address OneDrive, which Microsoft limits on its own:
# https://learn.microsoft.com/graph/throttling-limits
DRIVE_PATHS = ("/v1.0/drives/", "/v1.0/shares/", "/v1.0/me/drive/")

# Every request this module sends — Graph's, and the sign-in endpoints',
# whose form bodies carry refresh tokens and device codes — goes through this
# opener, which answers a redirect with the 3xx it is instead of following it
# (provider_io.NoRedirect). A test replaces its `open`.
OPENER = urllib.request.build_opener(NoRedirect)


def graph_url(url):
    """`url` when a Graph credential may be sent to it, otherwise "".

    Graph hands out absolute URLs of its own — a listing's
    `@odata.nextLink`, a page's `self` — and they arrive in responses, so
    they are remote content (docs/security.md rule 4). One is accepted only
    if it is https to exactly graph.microsoft.com — no userinfo, no port, so
    `graph.microsoft.com.evil.example` and `graph.microsoft.com@evil.example`
    both fail — under /v1.0/, with no dot segment and no fragment. A
    provider may narrow this for its own resources (OneNote's
    notebook_inventory.graph_url), never widen it. The sign-in endpoints are
    not Graph and carry no bearer token: they are built from constants
    (`token_url`), not checked here.
    """
    if not isinstance(url, str):
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    if parsed.scheme != "https" or parsed.netloc != GRAPH_HOST or parsed.fragment:
        return ""
    if not parsed.path.startswith("/v1.0/"):
        return ""
    if any(part in (".", "..") for part in urllib.parse.unquote(parsed.path).split("/")):
        return ""
    return url


def budget_for(url):
    """The rate key and windows a URL is paced against, or (None, []) for
    one that must not be.

    Only Graph counts against a provider's budgets: a OneDrive request
    against its files key when it names one, any other against its own.
    The sign-in endpoints are deliberately unpaced: a token refresh that
    waited behind a Graph cooldown would turn "OneNote is busy" into "you
    are signed out".
    """
    if not url.startswith(GRAPH_ORIGIN):
        return None, []
    if settings.files_rate_key and urllib.parse.urlsplit(url).path.startswith(DRIVE_PATHS):
        return settings.files_rate_key, settings.files_rate_windows
    if settings.rate_key:
        return settings.rate_key, settings.rate_windows
    return None, []


def wait_asked_by(error):
    """How long a 429/503 wants us to wait.

    Graph's OneNote throttles usually carry no `Retry-After` at all, and a
    throttled account stays that way for tens of minutes — so a missing
    header on a 429 means a real cooldown, not a guess at a short one. A 503
    defaults to a short wait; RetryPolicy determines whether to try again.
    """
    wait = ratelimit.retry_after_of(error.headers)
    if wait is not None:
        return wait
    return ratelimit.SHORT_RETRY if error.code == 503 else ratelimit.DEFAULT_COOLDOWN


class RetryPolicy(Enum):
    """What may happen after a response leaves a request's outcome uncertain."""

    REPLAY = "replay"       # Safe to send the identical request again (reads).
    RESTART = "restart"     # Retry the job, including its fresh read and merge.
    NEVER = "never"         # Return the failure; the caller retains recovery state.


def http(method, url, data=None, headers=None, form=False, max_bytes=MAX_BODY,
         retry_policy=None):
    """One Graph request, paced and retried.

    The retry loop is `ratelimit.attempt_loop`: short waits are slept here,
    and anything longer becomes a `Throttled` the caller reports upwards
    rather than a process sitting blocked for ten minutes. (The hand-rolled
    loop this replaced fell off its own end and returned None when all three
    attempts were throttled, which reached the caller as a TypeError.)

    Reads default to REPLAY; writes default to RESTART. Creates, uploads,
    and callers handling partial writes use NEVER. An explicit 429 rejection
    may be retried under any policy; a 503 leaves the outcome uncertain.
    """
    body = None
    hdrs = dict(headers or {})
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            hdrs["Content-Type"] = "application/json"
    status, raw = request(method, url, body, hdrs, max_bytes=max_bytes,
                          retry_policy=retry_policy)
    try:
        return status, json.loads(raw) if raw else {}
    except ValueError:
        return status, {"error": raw.decode(errors="replace")}


def request(method, url, body=None, headers=None, max_bytes=MAX_BODY,
            timeout=30, retry_policy=None):
    """Shared bounded transport; response decoding belongs to the caller.

    A request that carries a bearer token goes only to a `graph_url`, and
    nowhere else even by redirect (OPENER). Each attempt has an absolute
    deadline, `timeout` seconds after it starts: no socket wait is longer
    than that, and the body — an error's too — is read against the
    deadline, so a peer that drips a byte at a time cannot keep the attempt
    alive past it (provider_io.read_bounded).
    """
    if retry_policy is None:
        retry_policy = RetryPolicy.REPLAY if method in ("GET", "HEAD") else RetryPolicy.RESTART
    if not isinstance(retry_policy, RetryPolicy):
        raise ValueError("retry_policy must be a RetryPolicy")
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    if req.has_header("Authorization") and not graph_url(url):
        raise GraphError("refused to send the sign-in to an address outside Microsoft Graph")
    rate_key, rate_windows = budget_for(url)

    def once():
        deadline = time.monotonic() + timeout
        try:
            with OPENER.open(req, timeout=timeout) as response:
                return response.status, read_bounded(response, max_bytes, deadline)
        except OverflowError as error:
            raise GraphError(str(error)) from error
        except TimeoutError as error:
            raise GraphError("network error: no answer within %g seconds" % timeout) from error
        except urllib.error.HTTPError as error:
            raw = read_error_body(error, max_bytes, deadline)
            if error.code in THROTTLED_STATUSES:
                wait = wait_asked_by(error)
                if error.code == 429 or retry_policy is RetryPolicy.REPLAY:
                    raise ratelimit.Retry(wait)
                # Recording the account cooldown does not authorize replay.
                # NEVER must not raise Throttled: the host would interpret
                # that exception as permission to run the job again.
                if rate_key:
                    ratelimit.report_throttle(rate_key, wait)
                if retry_policy is RetryPolicy.RESTART:
                    raise ratelimit.Throttled(wait)
            if retry_policy is not RetryPolicy.NEVER and error.code in TRANSIENT_STATUSES:
                raise GraphError(transient_message(error.code, raw), kind="transient")
            return error.code, raw
        except urllib.error.URLError as error:
            raise GraphError("network error: %s" % error.reason) from error
        except (OSError, HTTPException) as error:
            # The connection broke while the body was read.
            raise GraphError("network error: the answer was cut off (%s)" % type(error).__name__) from error

    return ratelimit.attempt_loop(rate_key, rate_windows, once,
                                 reserve=settings.background_reserve if rate_key else 0)


def download(url, max_bytes, deadline):
    """A Graph resource's bytes — a page's picture or recording — or None
    when they cannot be had now. A download is optional: a failed one costs
    its caller the one resource, never the sign-in.

    One attempt, paced like any Graph request (`budget_for`), signed, and
    never redirected (OPENER). The body is read against the caller's
    `deadline` (time.monotonic), and no socket wait is longer than 20
    seconds. Nothing forces a refresh: the page read that named the
    resource has already met any 401 (`signed`), and a grant revoked since
    then shows as a failed download until the next read signs the account
    out. A throttle is recorded once for the rate key, so the page's other
    resources, and the next process, fail fast instead of asking again.
    """
    if not graph_url(url):
        return None
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + access_token()})
    rate_key, rate_windows = budget_for(url)

    def once():
        try:
            with OPENER.open(req, timeout=20) as response:
                return read_bounded(response, max_bytes, deadline)
        except urllib.error.HTTPError as error:
            if error.code in THROTTLED_STATUSES:
                raise ratelimit.Retry(wait_asked_by(error))
            return None
        except (OSError, OverflowError, HTTPException):
            return None

    try:
        data = ratelimit.attempt_loop(rate_key, rate_windows, once, attempts=1,
                                      reserve=settings.background_reserve if rate_key else 0)
    except ratelimit.Throttled:
        return None
    # Graph serves a just-written resource as 200 with an empty body, and
    # caching that would poison the page for good.
    return data or None


# ---------------------------------------------------------------- tokens

def token_url(tenant):
    return "https://login.microsoftonline.com/%s/oauth2/v2.0/token" % tenant


def signed_in(client_id):
    """The token file, if it is a sign-in through `client_id`. A refresh
    token works only with the registration that issued it, so a token from
    another one — a provider given a registration of its own, or the user's
    override changing — is no sign-in at all, and the provider asks again."""
    tok = load_json(TOKENS, None, MAX_TOKEN_FILE)
    if not tok or tok.get("client_id") != client_id:
        return None
    return tok


@contextlib.contextmanager
def token_lock():
    os.makedirs(os.path.dirname(TOKENS), mode=0o700, exist_ok=True)
    fd = os.open(TOKENS + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def forget_token(expected_refresh=None):
    """Throw the sign-in away. `cmd_status` then reports signed out and the
    provider shows its sign-in row, which is the only useful thing to offer
    once the token on disk is known to be dead.

    `expected_refresh` guards a race that only exists because this file is
    shared: a lane runs up to four processes at once (lib/ratelimit.py), and
    Entra rotates the refresh token every time one is used. Two processes that
    meet a 401 together both force a refresh; the first is answered and writes
    the new token, and the second is told `invalid_grant` about a refresh
    token that is merely no longer current. Deleting then would sign the user
    out of a grant that is perfectly alive, so the file goes only while it
    still holds the very token whose refresh failed. `cmd_logout` passes
    nothing and means it unconditionally.

    A token that is already gone is as good as removed. One that cannot be
    removed — its directory unwritable, say — is a GraphError: the sign-in
    is still on disk, and the next status would find it there, so nothing
    may report it gone.
    """
    try:
        with token_lock():
            if expected_refresh is not None and (load_json(TOKENS, None, MAX_TOKEN_FILE) or {}).get("refresh_token") != expected_refresh:
                return
            discard(TOKENS)
    except OSError as error:
        raise GraphError("the sign-in could not be removed: %s" % (error.strerror or error)) from error


def access_token(force=False):
    """This provider's access token, refreshed when it has to be.

    Ordinarily "has to be" is the stored `expires_at`, minus a minute. `force`
    is the other case, and it is the answer to a 401 on a token this disk
    still calls valid: the grant was revoked at Microsoft's end — consent
    withdrawn, an admin action, a conditional-access change — and nothing here
    can know that until it asks. A forced refresh either hands back a working
    token or proves the sign-in is gone, and one that is gone is deleted
    rather than left to 401 forever behind a raw Graph error.

    `signed_in()` handles the neighbouring case, a token issued by a
    registration that is no longer this provider's; this handles the
    registration being right and the grant being gone.
    """
    client_id, tenant = config()
    if not client_id:
        raise GraphError("not configured")
    tok = signed_in(client_id)
    if not tok:
        raise GraphError("not signed in")
    expected = os.environ.get("NOTE_NOTE_MS_CACHE_SESSION", "")
    if expected and tok.get("cacheSession") != expected:
        raise GraphError("the signed-in account changed")
    if not force and tok.get("expires_at", 0) - 60 > time.time():
        return tok["access_token"]
    used = tok.get("refresh_token", "")
    required = settings.scopes.split()
    grant = tok.get("scope", "")
    granted = grant.split() if isinstance(grant, str) else []
    optional = [scope for scope in settings.optional_scopes.split() if scope in granted and scope not in required]

    def refresh(scopes, retry_policy=None):
        status, result = http("POST", token_url(tenant), {
            "client_id": client_id, "grant_type": "refresh_token",
            "refresh_token": used, "scope": " ".join(scopes),
        }, form=True, retry_policy=retry_policy)
        if not isinstance(result, dict):
            result = {}
        if status == 200 and "access_token" in result:
            # OAuth may omit scope when it equals the request. Do not retain
            # stale optional permissions from the token being replaced.
            result.setdefault("scope", " ".join(scopes))
        return status, result

    if optional:
        # Renew optional scopes only after consent. If they become unavailable,
        # retry the required grant before declaring the account unusable. An
        # optional-scope failure must never delete an otherwise valid sign-in.
        status, res = refresh(required + optional, retry_policy=RetryPolicy.NEVER)
        if status != 200 or "access_token" not in res:
            status, res = refresh(required)
    else:
        status, res = refresh(required)
    if status != 200 or "access_token" not in res:
        if force:
            # `invalid_grant` has two meanings here and they want opposite
            # answers. If another process refreshed while this one was asking,
            # the rotation is why this failed and its token is the good one —
            # take it rather than reporting a sign-out that is not true.
            fresh = signed_in(client_id)
            if fresh and fresh.get("cacheSession") != tok.get("cacheSession"):
                raise GraphError("the signed-in account changed")
            if fresh and fresh.get("refresh_token") != used:
                return fresh["access_token"]
            forget_token(used)
            raise GraphError("not signed in")
        raise GraphError("sign-in expired: %s" % res.get("error_description", res.get("error", status)))
    # Do not hold the lock during a network request: logout must be immediate.
    # Recheck under the same lock used by logout and login before committing.
    with token_lock():
        fresh = signed_in(client_id)
        if not fresh or fresh.get("cacheSession") != tok.get("cacheSession"):
            raise GraphError("the signed-in account changed")
        if fresh.get("refresh_token") != used:
            return fresh["access_token"]
        fresh.update(res)
        fresh["expires_at"] = time.time() + int(res.get("expires_in", 3600))
        fresh["client_id"] = client_id
        save_private(TOKENS, fresh)
        return fresh["access_token"]


def signed(send):
    """`send(token)` with this provider's access token — and once more with a
    forced refresh if the answer is a 401, which says the token was revoked
    rather than merely old (`access_token`). `graph` and `graph_raw` both
    sign through this, so there is one copy of the second pass to keep right."""
    status, answer = send(access_token())
    if status == 401:
        status, answer = send(access_token(force=True))
    return status, answer


def graph(method, path, data=None, extra_headers=None, max_bytes=MAX_BODY, retry_policy=None):
    """One Graph request with a JSON body and a JSON answer, `signed`.

    `path` is relative to GRAPH, or an absolute URL that Graph handed out;
    one that is not a `graph_url` is refused by `request` before anything is
    sent."""
    url = path if path.startswith("http") else GRAPH + path

    def send(token):
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        headers.update(extra_headers or {})
        return http(method, url, data, headers, max_bytes=max_bytes, retry_policy=retry_policy)

    return signed(send)


def graph_raw(method, path, data=None, content_type=None, extra_headers=None,
              max_bytes=MAX_BODY, retry_policy=None):
    """One Graph request whose body is sent as given and whose answer is
    text: OneNote's page HTML, and the multipart bodies that carry a page's
    pictures and recordings. Those run to Graph's 4 MB request limit, so it
    waits 60 seconds for an answer where `graph` waits 30. It is `signed`,
    and reads `path`, as `graph` does.

    The retry policy is the transport's (`request`): reads can replay,
    replacements restart their job with a fresh merge, and uncertain inserts
    and uploads stop."""
    url = path if path.startswith("http") else GRAPH + path

    def send(token):
        headers = {"Authorization": "Bearer " + token}
        if content_type:
            headers["Content-Type"] = content_type
        headers.update(extra_headers or {})
        status, raw = request(method, url, data, headers, max_bytes=max_bytes, timeout=60,
                              retry_policy=retry_policy)
        return status, raw.decode(errors="replace")

    return signed(send)


def account_id():
    """The signed-in account's stable Graph id: never an email or a display
    name, which change, nor a token, which rotates. A sign-in records it
    (`cmd_login`); one made before that did asks /me once and keeps the
    answer in the token file as it is by then, so a refresh that landed
    meanwhile is kept, and never in a file that has become another
    sign-in's."""
    client_id, _ = config()
    tok = signed_in(client_id)
    if not tok:
        raise GraphError("not signed in")
    expected = os.environ.get("NOTE_NOTE_MS_CACHE_SESSION", "")
    if expected and tok.get("cacheSession") != expected:
        raise GraphError("the signed-in account changed")
    if tok.get("userId"):
        return tok["userId"]
    status, me = graph("GET", "/me?$select=id")
    if status != 200 or not me.get("id"):
        raise GraphError("could not identify the signed-in account")
    with token_lock():
        current = signed_in(client_id)
        if not current or current.get("cacheSession") != tok.get("cacheSession"):
            raise GraphError("the signed-in account changed")
        current["userId"] = me["id"]
        save_private(TOKENS, current)
    return me["id"]


# ---------------------------------------------------------------- caches

def current_session():
    """The signed-in account's cacheSession: what a cache must carry to be
    read as this account's. Empty when no one is signed in."""
    return (signed_in(config()[0]) or {}).get("cacheSession", "")


def load_for_session(path, default, cap=MAX_PRIVATE_FILE):
    """A cache of the signed-in account's; another account's stays unread.
    `cap` is the cache's own byte limit (provider_io.load_json)."""
    cached = load_json(path, None, cap)
    if not isinstance(cached, dict) or cached.get("cacheSession", "") != current_session():
        return default
    return cached


def save_for_session(path, data):
    """A cache stamped with the session it was fetched under — the one the
    provider asked for (NOTE_NOTE_MS_CACHE_SESSION), which must still be the
    signed-in one: a write that lands after a new sign-in is dropped."""
    session = os.environ.get("NOTE_NOTE_MS_CACHE_SESSION") or current_session()
    if session != current_session():
        return
    data["cacheSession"] = session
    save_private(path, data)


# ---------------------------------------------------------------- commands

def cmd_status():
    client_id, _ = config()
    with token_lock():
        tok = signed_in(client_id) if client_id else None
        # A cache belongs to this sign-in, not to a display name that two accounts
        # can share. Refresh preserves it; a new device-code sign-in replaces it.
        if tok and not tok.get("cacheSession"):
            tok["cacheSession"] = uuid.uuid4().hex
            save_private(TOKENS, tok)
    out({"configured": bool(client_id), "signedIn": bool(tok), "account": (tok or {}).get("account", ""),
         "scope": (tok or {}).get("scope", ""), "cacheSession": (tok or {}).get("cacheSession", "")})


def profile(access, fields="id"):
    """The user an access token belongs to, as Graph's /me reports `fields`,
    or {} when it cannot say: a sign-in never fails on this answer."""
    try:
        status, me = http("GET", GRAPH + "/me?$select=" + fields,
                          headers={"Authorization": "Bearer " + access, "Accept": "application/json"},
                          retry_policy=RetryPolicy.NEVER)
    except (GraphError, ratelimit.Throttled, ratelimit.Deferred, OSError):
        return {}
    return me if status == 200 and isinstance(me, dict) else {}


def cmd_login():
    client_id, tenant = config()
    if not client_id:
        fail("not configured")
    # Nothing in this flow may be re-run by the host. The user is reading a
    # code off the screen, and a second run mints a different one — so a 5xx
    # anywhere here is delivered as it stands rather than as "transient".
    status, res = http("POST", "https://login.microsoftonline.com/%s/oauth2/v2.0/devicecode" % tenant,
                       {"client_id": client_id, "scope": settings.scopes}, form=True, retry_policy=RetryPolicy.NEVER)
    if status != 200 or "device_code" not in res:
        fail(res.get("error_description", res.get("error", "device code request failed")))
    out({"userCode": res["user_code"], "verificationUri": res["verification_uri"], "message": res.get("message", "")})
    interval = int(res.get("interval", 5))
    deadline = time.time() + int(res.get("expires_in", 900))
    while time.time() < deadline:
        time.sleep(interval)
        status, tok = http("POST", token_url(tenant), {
            "client_id": client_id, "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": res["device_code"],
        }, form=True, retry_policy=RetryPolicy.NEVER)
        if status == 200 and "access_token" in tok:
            tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600))
            tok["client_id"] = client_id
            # Asked with the token just minted, not through `graph()`: this
            # probe is allowed to fail (the account name is a nicety), and
            # `graph()` would answer a 401 here — Entra replication lag right
            # after a redemption is real — by forcing a refresh and, if that
            # failed too, deleting the sign-in the user has this second
            # completed.
            me = profile(tok["access_token"], "id,displayName,userPrincipalName,mail")
            tok["account"] = me.get("mail") or me.get("userPrincipalName") or me.get("displayName") or ""
            if me.get("id"):
                tok["userId"] = me["id"]
            previous = signed_in(client_id) or {}
            previous_user = previous.get("userId")
            if not previous_user and previous.get("expires_at", 0) > time.time():
                previous_user = profile(previous.get("access_token", "")).get("id")
            with token_lock():
                current = signed_in(client_id) or {}
                # Consent added to the account already signed in (a
                # provider's optional scopes) keeps its cache session, and
                # with it that account's caches and running jobs. Any other
                # sign-in, or one whose account cannot be told apart, starts
                # a new session.
                same = (bool(tok.get("userId")) and previous_user == tok["userId"]
                        and bool(current.get("cacheSession"))
                        and current.get("cacheSession") == previous.get("cacheSession"))
                tok["cacheSession"] = current["cacheSession"] if same else uuid.uuid4().hex
                save_private(TOKENS, tok)
            out({"ok": True, "account": tok["account"]})
            return
        err = tok.get("error", "")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        fail(tok.get("error_description", err or "sign-in failed"))
    fail("the code expired before you signed in")


def cmd_logout():
    # Providers keep their own caches and clear them on their "signed out".
    # `ok` means the token is gone: one that could not be removed is raised by
    # forget_token, and the entry point answers with that error instead.
    forget_token()
    out({"ok": True})


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "status":
        cmd_status()
    elif cmd == "login":
        cmd_login()
    elif cmd == "logout":
        cmd_logout()
    else:
        fail("usage: msgraph.py status|login|logout", 2)


def run(argv):
    """The entry point: the one place a failure becomes the JSON error line."""
    try:
        main(argv)
    except SystemExit:
        raise
    except GraphError as error:
        fail(str(error), kind=error.kind)
    except ratelimit.Throttled as t:
        fail_throttled(t)
    except Exception as e:  # never leave the caller without JSON
        fail("%s: %s" % (type(e).__name__, e))


if __name__ == "__main__":
    run(sys.argv)
