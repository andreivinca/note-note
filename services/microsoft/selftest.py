#!/usr/bin/env python3
"""Tests for services/microsoft/msgraph.py — how a failure is classified.

Two properties, and neither is about a request succeeding.

**What each HTTP status means to the queue.** A 429 or a 503 carries a `Retry-After`
and parks the provider's whole lane; a 500, a 502 or a 504 is one request
going wrong at the far end and comes back as `kind="transient"`, re-running
that job alone rather than stopping everything behind it; anything else is
handed to the caller exactly as it arrived. Three request helpers used to
answer this question three different ways and none of them covered a 500, so
the answer now lives in `lib/provider_io.py` and this is what checks it.

**A grant revoked at Microsoft's end** (§3b). The stored `expires_at` cannot
know that consent was withdrawn, so a token that looks perfectly valid 401s
forever. One 401 must now force a refresh and retry once; a forced refresh
that itself fails must take the dead token off the disk and answer with the
same "not signed in" the app already shows when there is no token, so the UI
offers a sign-in instead of a Graph error string.

No network and no real state: the opener every request goes through
answers from a scripted stand-in (local test servers aside),
and every directory msgraph reads — the token file included — is redirected
into a temporary one before it is imported.

    python3 services/microsoft/selftest.py [-v]
"""
import argparse
import contextlib
import email.message
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
from unittest.mock import patch

# msgraph reads all of these into module constants at import, so they are set
# first: a test that ran against the real ones would sign the user out.
WORK = tempfile.mkdtemp(prefix="note-note-msgraph-selftest-")
CLIENT_ID = "00000000-0000-0000-0000-0000000005e1"
os.environ["XDG_CONFIG_HOME"] = os.path.join(WORK, "config")
os.environ["XDG_STATE_HOME"] = os.path.join(WORK, "state")
os.environ["XDG_CACHE_HOME"] = os.path.join(WORK, "cache")
os.environ["NOTE_NOTE_RATE_DIR"] = os.path.join(WORK, "rate")
os.environ["NOTE_NOTE_MS_TOKEN"] = os.path.join(WORK, "token.json")
os.environ["NOTE_NOTE_MS_CLIENT_ID"] = CLIENT_ID
os.environ["NOTE_NOTE_MS_ACCOUNT"] = "selftest"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tests"))
import msgraph  # noqa: E402
import ratelimit  # noqa: E402
from localhttp import LocalServer, answer_with, drip  # noqa: E402

FAILURES = []

ME = "https://graph.microsoft.com/v1.0/me"
# Long enough that `attempt_loop` hands the wait to the caller instead of
# sleeping on it, so a throttle costs this test no wall-clock time at all.
PARKED = "999"


def check(name, ok, detail=""):
    if ok:
        return 0
    FAILURES.append(name + (": " + detail if detail else ""))
    return 1


def headers(**fields):
    msg = email.message.Message()
    for key, value in fields.items():
        msg[key.replace("_", "-")] = value
    return msg


class Response:
    """Just enough of an HTTP response for `provider_io.read_bounded`."""

    def __init__(self, status, body):
        self.status = status
        self.body = body

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]

    def read1(self, size=-1):
        chunk = self.body if size < 0 else self.body[:size]
        self.body = self.body[len(chunk):]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Endpoint:
    """A scripted Graph and sign-in endpoint.

    Replies are queued per destination, because the interesting cases are the
    ones where a Graph request and a token refresh interleave; every request
    is kept so the test can say how many were made and what each carried.
    """

    def __init__(self, graph=(), token=()):
        self.calls = []
        self.queues = {"graph": list(graph), "token": list(token)}

    def open(self, req, timeout=None):
        url = req.full_url
        where = "token" if "login.microsoftonline.com" in url else "graph"
        self.calls.append((where, req.get_method(), url, req.get_header("Authorization")))
        queue = self.queues[where]
        if not queue:
            raise AssertionError("unscripted %s request: %s" % (where, url))
        status, body, hdrs = queue.pop(0)
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        if status >= 400:
            raise urllib.error.HTTPError(url, status, "", hdrs, io.BytesIO(body))
        return Response(status, body)

    def to(self, where):
        return [c for c in self.calls if c[0] == where]


@contextlib.contextmanager
def scripted(endpoint):
    """The transport's opener answered by `endpoint` for the duration, and
    stdout collected — every failure path in msgraph prints one JSON line
    and exits."""
    printed = io.StringIO()
    with patch.object(msgraph.OPENER, "open", endpoint.open), contextlib.redirect_stdout(printed):
        yield printed


def answered(printed):
    lines = printed.getvalue().splitlines()
    return json.loads(lines[-1]) if lines else {}


def sign_in(expires_in=3600, access="old"):
    """A token file as a signed-in provider would have left it."""
    msgraph.save_private(msgraph.TOKENS, {
        "access_token": access, "refresh_token": "refresh-me",
        "expires_at": time.time() + expires_in, "client_id": CLIENT_ID,
        "account": "someone@example.com",
    })


def test_throttled_statuses(verbose):
    """429 and 503 park the lane: they reach the caller as `Throttled`, which
    `fail_throttled` turns into the "throttled" kind the queue reads."""
    failures = 0
    for status in msgraph.THROTTLED_STATUSES:
        endpoint = Endpoint(graph=[(status, b"{}", headers(Retry_After=PARKED))])
        parked = None
        with scripted(endpoint):
            try:
                msgraph.http("GET", ME)
            except ratelimit.Throttled as t:
                parked = t.retry_after
        failures += check("%d parks the lane" % status, parked == float(PARKED),
                          "retry_after %r" % (parked,))
    # And the wait a missing header implies, which is why they park at all.
    no_header = urllib.error.HTTPError(ME, 429, "", headers(), io.BytesIO(b""))
    failures += check("a 429 without Retry-After is a real cooldown",
                      msgraph.wait_asked_by(no_header) == ratelimit.DEFAULT_COOLDOWN)
    blip = urllib.error.HTTPError(ME, 503, "", headers(), io.BytesIO(b""))
    failures += check("a 503 without Retry-After is a blip",
                      msgraph.wait_asked_by(blip) == ratelimit.SHORT_RETRY)
    if verbose:
        print("  %r park; a bare 429 waits %ss, a bare 503 %ss"
              % (list(msgraph.THROTTLED_STATUSES), ratelimit.DEFAULT_COOLDOWN, ratelimit.SHORT_RETRY))
    print("429 and 503 park the provider's lane")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_transient_statuses(verbose):
    """500, 502 and 504 re-run this job only, carrying the status and whatever
    the server actually said — the third attempt's answer is what the user sees."""
    failures = 0
    for status in msgraph.TRANSIENT_STATUSES:
        body = {"error": {"code": "InternalServerError", "message": "Transient error"}}
        endpoint = Endpoint(graph=[(status, body, headers())])
        error = None
        with scripted(endpoint):
            try:
                msgraph.http("GET", ME)
            except msgraph.GraphError as e:
                error = e
        failures += check("%d is transient" % status, error is not None and error.kind == "transient",
                          "raised %r" % (error,))
        failures += check("%d says what happened" % status,
                          str(status) in str(error) and "Transient error" in str(error),
                          "%r" % (error,))
        failures += check("%d is asked once" % status, len(endpoint.calls) == 1,
                          "%d requests" % len(endpoint.calls))
    if verbose:
        print("  %r re-run the one job" % (list(msgraph.TRANSIENT_STATUSES),))
    print("500, 502 and 504 re-run one job, not the lane")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_other_statuses_reach_the_caller(verbose):
    """Everything else is the caller's to interpret and arrives unchanged —
    a 404 is not a retry, and a 400 is the request being wrong."""
    failures = 0
    for status in (400, 403, 404):
        endpoint = Endpoint(graph=[(status, {"error": {"message": "nope"}}, headers())])
        with scripted(endpoint):
            got, res = msgraph.http("GET", ME)
        failures += check("%d is handed back" % status, got == status, "got %r" % (got,))
        failures += check("%d keeps its body" % status,
                          res.get("error", {}).get("message") == "nope", "%r" % (res,))
    if verbose:
        print("  400, 403 and 404 returned as they arrived")
    print("every other status is the caller's business")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_retry_policy_and_cooldown_are_independent(verbose):
    failures = 0
    # A read can replay in place. A write that needs reconciliation must
    # leave this process, even when Retry-After would permit a short sleep.
    endpoint = Endpoint(graph=[(503, b"busy", headers(Retry_After="0")), (200, b"{}", headers())])
    with scripted(endpoint):
        status, _ = msgraph.http("GET", ME)
    failures += check("a safe read replays", status == 200 and len(endpoint.calls) == 2)

    for policy in (msgraph.RetryPolicy.NEVER, msgraph.RetryPolicy.RESTART):
        key = "test-policy-" + policy.value
        endpoint = Endpoint(graph=[(503, b"busy", headers(Retry_After="999"))])
        restarted = False
        status = None
        with scripted(endpoint), patch.object(msgraph.settings, "rate_key", key):
            try:
                status, _ = msgraph.http("PATCH", ME, {}, retry_policy=policy)
            except ratelimit.Throttled:
                restarted = True
        failures += check(policy.value + " records the account cooldown", ratelimit.cooldown_remaining(key) > 990)
        failures += check(policy.value + " sends one request", len(endpoint.calls) == 1)
        failures += check(policy.value + " controls job restart", restarted == (policy is msgraph.RetryPolicy.RESTART))
        if policy is msgraph.RetryPolicy.NEVER:
            failures += check("an uncertain write reaches the caller", status == 503)

    # 429 is an explicit refusal, so even a create can retry that rejection.
    endpoint = Endpoint(graph=[(429, b"busy", headers(Retry_After="0")), (201, b"{}", headers())])
    with scripted(endpoint):
        status, _ = msgraph.http("POST", ME, {}, retry_policy=msgraph.RetryPolicy.NEVER)
    failures += check("a rejected create may retry", status == 201 and len(endpoint.calls) == 2)
    print("retry permission is distinct from account cooldown")
    return failures


def test_revoked_grant_refreshes_once(verbose):
    """§3b: a 401 on a token this disk still calls valid forces one refresh
    and repeats the request once, with the new token."""
    sign_in()
    endpoint = Endpoint(
        graph=[(401, {"error": {"message": "InvalidAuthenticationToken"}}, headers()),
               (200, {"displayName": "Someone"}, headers())],
        token=[(200, {"access_token": "new", "refresh_token": "r2", "expires_in": 3600}, headers())])
    with scripted(endpoint):
        status, res = msgraph.graph("GET", "/me")
    failures = 0
    failures += check("the retry succeeds", status == 200 and res.get("displayName") == "Someone",
                      "%r %r" % (status, res))
    failures += check("refreshed exactly once", len(endpoint.to("token")) == 1,
                      "%d refreshes" % len(endpoint.to("token")))
    failures += check("asked Graph exactly twice", len(endpoint.to("graph")) == 2,
                      "%d requests" % len(endpoint.to("graph")))
    sent = [call[3] for call in endpoint.to("graph")]
    failures += check("the retry carries the new token", sent == ["Bearer old", "Bearer new"],
                      "%r" % (sent,))
    failures += check("the new token is kept",
                      msgraph.load_json(msgraph.TOKENS, {}).get("access_token") == "new",
                      "%r" % (msgraph.load_json(msgraph.TOKENS, {}).get("access_token"),))
    if verbose:
        print("  %r" % (sent,))
    print("a revoked-looking 401 refreshes once and retries once")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_raw_requests_are_signed_and_gated_alike(verbose):
    """`graph_raw` sends its body as given and answers text, and is
    otherwise `graph`: a 401 refreshes once and retries once, and the
    transient gate is the caller's retry policy, open by default."""
    page = "/me/onenote/pages/1-abc/content"
    sign_in()
    endpoint = Endpoint(
        graph=[(401, b"InvalidAuthenticationToken", headers()),
               (200, b"<html>ok</html>", headers())],
        token=[(200, {"access_token": "new", "refresh_token": "r2", "expires_in": 3600}, headers())])
    with scripted(endpoint):
        status, body = msgraph.graph_raw("GET", page)
    failures = 0
    failures += check("the raw retry succeeds", status == 200 and body == "<html>ok</html>",
                      "%r %r" % (status, body))
    failures += check("the raw request refreshed exactly once", len(endpoint.to("token")) == 1,
                      "%d refreshes" % len(endpoint.to("token")))
    sent = [call[3] for call in endpoint.to("graph")]
    failures += check("the raw retry carries the new token", sent == ["Bearer old", "Bearer new"],
                      "%r" % (sent,))

    for status in msgraph.TRANSIENT_STATUSES:
        sign_in()
        endpoint = Endpoint(graph=[(status, b"Transient error", headers())])
        error = None
        with scripted(endpoint):
            try:
                msgraph.graph_raw("GET", page)
            except msgraph.GraphError as e:
                error = e
        failures += check("a raw %d is transient by default" % status,
                          error is not None and error.kind == "transient", "%r" % (error,))

        sign_in()
        endpoint = Endpoint(graph=[(status, b"Transient error", headers())])
        with scripted(endpoint):
            got, body = msgraph.graph_raw("GET", page, retry_policy=msgraph.RetryPolicy.NEVER)
        failures += check("a raw %d is the caller's when the gate is shut" % status,
                          got == status and body == "Transient error", "%r %r" % (got, body))
    if verbose:
        print("  %r" % (sent,))
    print("raw requests are signed and gated as JSON ones are")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_a_download_is_one_attempt_that_never_raises(verbose):
    """`download` answers bytes or None: an empty body, an error or a
    throttle is None, a throttle is recorded once for the rate key, and an
    address outside Graph is never sent the token. (A redirect is OPENER's:
    test_redirects_are_answered_not_followed.)"""
    resource = "https://graph.microsoft.com/v1.0/me/onenote/resources/0-abc/$value"
    deadline = time.monotonic() + 30
    key = "test-download"
    failures = 0
    sign_in()
    for reply, expected in (((200, b"picture", headers()), b"picture"),
                            ((200, b"", headers()), None),
                            ((404, b"not here", headers()), None)):
        endpoint = Endpoint(graph=[reply])
        with scripted(endpoint):
            got = msgraph.download(resource, 1024, deadline)
        failures += check("a %d answers %r" % (reply[0], expected), got == expected, "%r" % (got,))
        failures += check("a %d is asked once" % reply[0], len(endpoint.calls) == 1)

    endpoint = Endpoint(graph=[(429, b"", headers(Retry_After=PARKED))])
    with scripted(endpoint), patch.object(msgraph.settings, "rate_key", key):
        got = msgraph.download(resource, 1024, deadline)
    failures += check("a throttled download is None", got is None, "%r" % (got,))
    failures += check("a throttled download is asked once", len(endpoint.calls) == 1)
    failures += check("a throttled download records the cooldown", ratelimit.cooldown_remaining(key) > 990)

    endpoint = Endpoint()
    with scripted(endpoint):
        got = msgraph.download("https://example.com/v1.0/picture", 1024, deadline)
    failures += check("an address outside Graph is not asked", got is None and not endpoint.calls)
    print("a download is one attempt, answered with bytes or None")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_the_account_id_is_kept_only_in_its_own_sign_in(verbose):
    """`account_id` asks /me once for a sign-in that has no id yet, and keeps
    the answer in the token file as it is by then: a refresh that landed
    meanwhile is kept, and another sign-in's file is never written."""
    failures = 0
    error = None
    with patch.object(msgraph, "signed_in", side_effect=[{"cacheSession": "a"},
                                                         {"cacheSession": "b", "refresh_token": "new"}]), \
            patch.object(msgraph, "graph", return_value=(200, {"id": "account-a"})), \
            patch.object(msgraph, "save_private") as save:
        try:
            msgraph.account_id()
        except msgraph.GraphError as e:
            error = e
    failures += check("another sign-in's token is not written", not save.called)
    failures += check("the change is reported", str(error) == "the signed-in account changed", "%r" % (error,))

    with patch.object(msgraph, "signed_in", side_effect=[{"cacheSession": "a", "refresh_token": "old"},
                                                         {"cacheSession": "a", "refresh_token": "new"}]), \
            patch.object(msgraph, "graph", return_value=(200, {"id": "account-a"})), \
            patch.object(msgraph, "save_private") as save:
        answer = msgraph.account_id()
    failures += check("the id is answered", answer == "account-a", "%r" % (answer,))
    failures += check("a refresh that landed meanwhile is kept",
                      save.called and save.call_args.args[1] == {"cacheSession": "a", "refresh_token": "new",
                                                                 "userId": "account-a"},
                      "%r" % (save.call_args,))

    sign_in()
    token = msgraph.load_json(msgraph.TOKENS, {})
    token["userId"] = "recorded"
    msgraph.save_private(msgraph.TOKENS, token)
    with patch.object(msgraph, "graph", side_effect=AssertionError("asked /me")):
        answer = msgraph.account_id()
    failures += check("a recorded id costs no request", answer == "recorded", "%r" % (answer,))
    print("the account id is asked once and kept only in its own sign-in")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_dead_grant_is_forgotten(verbose):
    """And when the forced refresh cannot revive it, the token comes off the
    disk and the answer is the plain "not signed in" the UI knows how to
    offer a sign-in for — not a Graph error string the user cannot act on."""
    sign_in()
    endpoint = Endpoint(
        graph=[(401, {"error": {"message": "InvalidAuthenticationToken"}}, headers())],
        token=[(400, {"error": "invalid_grant",
                      "error_description": "AADSTS50173: token revoked"}, headers())])
    error = None
    with scripted(endpoint):
        try:
            msgraph.graph("GET", "/me")
        except msgraph.GraphError as e:
            error = e
    failures = 0
    failures += check("a dead grant fails", error is not None, "no error raised")
    failures += check("it fails as not signed in", str(error) == "not signed in", "%r" % (error,))
    failures += check("it is not dressed up as retryable", error is not None and error.kind is None, "%r" % (error,))
    failures += check("the dead token is gone", not os.path.exists(msgraph.TOKENS))
    failures += check("Graph was asked only once", len(endpoint.to("graph")) == 1,
                      "%d requests" % len(endpoint.to("graph")))
    if verbose:
        print("  raised %r" % (error,))
    print("a grant that will not refresh is deleted, not re-reported")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_ordinary_expiry_keeps_its_message(verbose):
    """The everyday path is untouched: a token that simply ran out and cannot
    be renewed still says "sign-in expired" and still stays on the disk, so
    only the forced path throws a sign-in away."""
    sign_in(expires_in=-10)
    endpoint = Endpoint(token=[(400, {"error": "invalid_grant",
                                      "error_description": "expired"}, headers())])
    error = None
    with scripted(endpoint):
        try:
            msgraph.access_token()
        except msgraph.GraphError as e:
            error = e
    failures = 0
    failures += check("an expired sign-in fails", error is not None, "no error raised")
    failures += check("it says the sign-in expired", str(error).startswith("sign-in expired:"), "%r" % (error,))
    failures += check("the token is left where it was", os.path.exists(msgraph.TOKENS))
    if verbose:
        print("  raised %r" % (error,))
    print("an ordinary expiry keeps its own message")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_a_blip_during_a_forced_refresh_keeps_the_token(verbose):
    """Where §3a and §3b meet, and the one ordering that must not drift.

    A forced refresh is the path that deletes a sign-in, and it is reached by
    any 401. If the token endpoint answers that refresh with a 500 — Microsoft
    having a bad minute, not the grant being gone — the transient failure has
    to win: the request is re-run and the token stays. Classify it the other
    way round, or delete before classifying, and a passing server blip signs
    the user out of a provider whose grant was never revoked.
    """
    sign_in()
    endpoint = Endpoint(
        graph=[(401, {"error": {"message": "InvalidAuthenticationToken"}}, headers())],
        token=[(500, {"error": "temporarily_unavailable"}, headers())])
    error = None
    with scripted(endpoint):
        try:
            msgraph.graph("GET", "/me")
        except msgraph.GraphError as e:
            error = e
    failures = 0
    failures += check("a blip fails the job", error is not None, "no error raised")
    failures += check("a blip is transient, not a sign-out",
                      error is not None and error.kind == "transient", "%r" % (error,))
    failures += check("the sign-in survives a blip", os.path.exists(msgraph.TOKENS),
                      "the token file was deleted")
    failures += check("and survives it intact",
                      msgraph.load_json(msgraph.TOKENS, {}).get("refresh_token") == "refresh-me",
                      "%r" % (msgraph.load_json(msgraph.TOKENS, {}),))
    if verbose:
        print("  raised %r" % (error,))
    print("a server blip during a forced refresh keeps the sign-in")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_optional_scopes_cannot_break_required_refresh(verbose):
    failures = 0
    required = "offline_access User.Read Notes.ReadWrite"
    base_grant = "User.Read Notes.ReadWrite"
    for optional_granted, optional_accepted in [(False, False), (True, True), (True, False)]:
        sign_in()
        token = msgraph.load_json(msgraph.TOKENS, {})
        token.update({"expires_at": 0, "scope": base_grant + (" Files.Read" if optional_granted else "")})
        msgraph.save_private(msgraph.TOKENS, token)
        requests = []

        def refresh(method, url, data, **kwargs):
            requests.append(data["scope"].split())
            if "Files.Read" in requests[-1] and not optional_accepted:
                return 400, {"error": "invalid_scope"}
            return 200, {"access_token": "new", "refresh_token": "new-refresh", "expires_in": 3600,
                         "scope": base_grant + (" Files.Read" if optional_accepted else "")}

        with patch.object(msgraph.settings, "scopes", required), patch.object(msgraph.settings, "optional_scopes", "Files.Read"):
            with patch.object(msgraph, "http", side_effect=refresh), patch.object(msgraph, "forget_token") as forget:
                access = msgraph.access_token(force=True)
                failures += check("optional failure never signs out", not forget.called)
        saved = msgraph.load_json(msgraph.TOKENS, {})
        failures += check("required sign-in remains usable", access == "new" and saved.get("access_token") == "new")
        failures += check("unconsented scopes are never requested", ("Files.Read" in requests[0]) == optional_granted)
        failures += check("optional failure retries required scopes", len(requests) == (2 if optional_granted and not optional_accepted else 1))
        failures += check("effective grant drops unavailable optional permission",
                          ("Files.Read" in saved.get("scope", "").split()) == optional_accepted)
        if verbose:
            print("  scopes requested: %r" % requests)
    print("optional scope renewal falls back without breaking required access")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_optional_refresh_with_malformed_reply_or_omitted_scope(verbose):
    sign_in()
    token = msgraph.load_json(msgraph.TOKENS, {})
    token.update({"expires_at": 0, "scope": "User.Read Notes.ReadWrite Files.Read"})
    msgraph.save_private(msgraph.TOKENS, token)
    with patch.object(msgraph.settings, "scopes", "offline_access User.Read Notes.ReadWrite"):
        with patch.object(msgraph.settings, "optional_scopes", "Files.Read"):
            with patch.object(msgraph, "http", side_effect=[(200, None), (200, {
                "access_token": "base-only", "refresh_token": "new-refresh", "expires_in": 3600})]) as request:
                access = msgraph.access_token()
    saved = msgraph.load_json(msgraph.TOKENS, {})
    failures = check("malformed optional reply retries required grant", access == "base-only" and request.call_count == 2)
    failures += check("omitted scope does not retain stale optional grant", "Files.Read" not in saved.get("scope", "").split())
    print("malformed optional replies and omitted scopes preserve base access")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_cache_session_and_inflight_refresh(verbose):
    sign_in(expires_in=-1)
    with patch.object(msgraph, "out") as output:
        msgraph.cmd_status()
        session = output.call_args.args[0]["cacheSession"]
        msgraph.cmd_status()
        failures = check("status assigns one stable cache session",
                         bool(session) and output.call_args.args[0]["cacheSession"] == session)
    with patch.object(msgraph, "http", return_value=(200, {
            "access_token": "renewed", "refresh_token": "renewed-refresh", "expires_in": 3600})):
        msgraph.access_token()
    failures += check("refresh retains the cache session",
                      msgraph.signed_in(CLIENT_ID).get("cacheSession") == session)

    def identified_during_refresh(*args, **kwargs):
        current = msgraph.signed_in(CLIENT_ID)
        current["userId"] = "stable-recovery-account"
        msgraph.save_private(msgraph.TOKENS, current)
        return 200, {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600}

    with patch.object(msgraph, "http", side_effect=identified_during_refresh):
        msgraph.access_token(force=True)
    failures += check("refresh preserves a concurrent recovery identity lookup",
                      msgraph.signed_in(CLIENT_ID).get("userId") == "stable-recovery-account")

    for action, status in (("logout", 200), ("other account", 200), ("other account", 400)):
        def reply(*args, **kwargs):
            if action == "logout":
                msgraph.forget_token()
            else:
                token = msgraph.signed_in(CLIENT_ID)
                token.update(cacheSession="other", access_token="other-access", refresh_token="other-refresh")
                msgraph.save_private(msgraph.TOKENS, token)
            return status, {"access_token": "late", "refresh_token": "late-refresh", "expires_in": 3600}

        sign_in()
        with patch.object(msgraph, "out") as output:
            msgraph.cmd_status()
            with patch.object(msgraph, "http", side_effect=reply):
                try:
                    msgraph.access_token(force=True)
                    failures += check("late refresh must fail after " + action, False)
                except msgraph.GraphError as error:
                    failures += check("late refresh reports account change",
                                      str(error) == "the signed-in account changed")
        current = msgraph.signed_in(CLIENT_ID)
        failures += check("late refresh cannot undo " + action,
                          current is None if action == "logout" else current.get("access_token") == "other-access")
    print("cache sessions survive refresh and reject late account responses")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_consent_upgrade_keeps_the_cache_session(verbose):
    """A device-code sign-in by the account already signed in (a provider
    asking for optional consent) keeps that account's cache session; one by
    another account, or one whose account cannot be told, starts anew."""
    failures = 0
    cases = (("same account adds consent", "user-1", "user-1", True),
             ("another account signs in", "user-1", "user-2", False),
             ("unidentified sign-in", "user-1", None, False),
             ("legacy sign-in identified by its own token", None, "user-1", True))
    for name, recorded, answer, kept in cases:
        sign_in()
        token = msgraph.signed_in(CLIENT_ID)
        token["cacheSession"] = "established"
        if recorded:
            token["userId"] = recorded
        msgraph.save_private(msgraph.TOKENS, token)

        def reply(method, url, data=None, headers=None, answer=answer, **kwargs):
            if url.endswith("/devicecode"):
                return 200, {"device_code": "d", "user_code": "u", "verification_uri": "v",
                             "interval": 0, "expires_in": 60}
            if "oauth2" in url:
                return 200, {"access_token": "upgraded", "refresh_token": "r", "expires_in": 3600,
                             "scope": "User.Read Notes.ReadWrite Files.ReadWrite"}
            # The previous token, asked by a legacy sign-in, is always user-1.
            if headers["Authorization"] == "Bearer old":
                return 200, {"id": "user-1"}
            if answer:
                return 200, {"id": answer, "mail": "someone@example.com"}
            return 401, {}

        with patch.object(msgraph, "http", side_effect=reply), patch.object(msgraph.time, "sleep"):
            with patch.object(msgraph, "out"):
                msgraph.cmd_login()
        saved = msgraph.signed_in(CLIENT_ID)
        failures += check(name + (" keeps" if kept else " replaces") + " the cache session",
                          (saved["cacheSession"] == "established") == kept and saved["access_token"] == "upgraded",
                          "%r" % (saved,))
    print("a consent upgrade keeps the account's cache session")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_the_entry_point_answers_for_the_library(verbose):
    """No function of the library writes to stdout: a failure is raised, with
    its kind, and the script's entry point is the one place it becomes the
    JSON error line. `configure` is how a script names its budget."""
    failures = 0
    printed = io.StringIO()
    code = None
    with patch.object(msgraph, "cmd_status", side_effect=msgraph.GraphError("boom", kind="transient")):
        with contextlib.redirect_stdout(printed):
            try:
                msgraph.run(["msgraph.py", "status"])
            except SystemExit as e:
                code = e.code
    failures += check("the entry point exits once", code == 1, "exit %r" % (code,))
    failures += check("with the error and its kind", answered(printed) == {"error": "boom", "kind": "transient"},
                      "%r" % (printed.getvalue(),))
    before = msgraph.settings.rate_key
    drive = msgraph.GRAPH + "/drives/d/items/d%21s/preview"
    shared = msgraph.GRAPH + "/shares/u!abc/driveItem"
    try:
        msgraph.configure("graph-test", [(60, 1)], optional_scopes="Files.Read")
        failures += check("configure names the budget", msgraph.budget_for(ME) == ("graph-test", [(60, 1)])
                          and msgraph.settings.optional_scopes == "Files.Read")
        failures += check("without a files budget OneDrive counts against the provider's own",
                          msgraph.budget_for(drive) == ("graph-test", [(60, 1)]))
        msgraph.configure("graph-test", [(60, 1)], files_rate_key="graph-test-drive", files_rate_windows=[(60, 2)])
        failures += check("OneDrive requests count against the files budget",
                          msgraph.budget_for(drive) == msgraph.budget_for(shared) == ("graph-test-drive", [(60, 2)]))
        failures += check("other Graph requests keep the provider's own budget",
                          msgraph.budget_for(ME) == ("graph-test", [(60, 1)]))
        failures += check("the sign-in endpoints stay unpaced",
                          msgraph.budget_for(msgraph.token_url("common")) == (None, []))
    finally:
        msgraph.configure(before, [], optional_scopes="")
    print("the library raises; the entry point answers")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_background_admission_leaves_foreground_available(verbose):
    failures = 0
    sign_in()
    endpoint = Endpoint(graph=[(200, {"value": []}, headers())])
    key = "graph-background-test"
    before = msgraph.settings
    msgraph.settings = msgraph.Settings(rate_key=key, rate_windows=[(60, 5), (3600, 7)])
    msgraph.ratelimit._save(key, {"stamps": [time.time()] * 3, "holders": [], "cooldownUntil": 0, "usage": {}})
    try:
        with scripted(endpoint):
            try:
                with msgraph.background_requests(reserve=2):
                    msgraph.graph("GET", "/me")
                failures += check("background Graph read defers at the reserve", False)
            except msgraph.ratelimit.Deferred:
                failures += check("deferred Graph read never touches HTTP", endpoint.calls == [])
            failures += check("background scope is restored after deferral", msgraph.settings.background_reserve == 0)
            status, response = msgraph.graph("GET", "/me")
            failures += check("foreground Graph read still succeeds", status == 200 and response == {"value": []})
    finally:
        msgraph.settings = before
    print("background Graph requests preserve foreground capacity")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_bounded_reader_holds_size_and_time(verbose):
    """One reader for every transport: it stops at the byte limit, and it
    stops at the deadline on a body that arrives a byte at a time — the
    reader it replaced in onenote.py waited for a full chunk and could
    outlive its deadline on exactly that drip."""
    import provider_io

    class Drip:
        def __init__(self, clock):
            self.clock = clock

        def read1(self, size):
            self.clock[0] += 1.0
            return b"x"

    failures = 0
    whole = provider_io.read_bounded(Response(200, b"abc" * 1000), 3000)
    failures += check("a body within the limit is read whole", whole == b"abc" * 1000)
    try:
        provider_io.read_bounded(Response(200, b"abcd"), 3)
        failures += check("a body over the limit is refused", False)
    except OverflowError:
        pass
    clock = [0.0]
    with patch.object(provider_io.time, "monotonic", side_effect=lambda: clock[0]):
        try:
            provider_io.read_bounded(Drip(clock), 1000, deadline=2.5)
            failures += check("a drip-fed body is cut off at the deadline", False)
        except TimeoutError:
            failures += check("a drip-fed body is cut off at the deadline", clock[0] == 3.0, "clock %r" % clock)
    return failures


class Socket:
    """An HTTP response's bytes from memory, then the connection's end."""

    def __init__(self, data):
        self.data = data

    def makefile(self, mode, *args, **kwargs):
        return io.BytesIO(self.data)


def cut_response(status=200):
    """A response whose connection closed after 300 of its 1000 bytes."""
    response = http.client.HTTPResponse(Socket(
        b"HTTP/1.1 %d OK\r\nContent-Type: image/png\r\nContent-Length: 1000\r\n\r\n" % status
        + b"\x89PNG" + b"x" * 296))
    response.begin()
    return response


class Broken(Response):
    """A body that breaks after its first bytes."""

    def __init__(self, error):
        Response.__init__(self, 200, b"\x89PNG")
        self.error = error

    def read1(self, size=-1):
        if self.body:
            return Response.read1(self, size)
        raise self.error


def test_a_body_cut_short_is_a_failure(verbose):
    """A connection that closes before the body's Content-Length is met
    hands back part of a resource: it must read as a failure, not as the
    resource, or a cut picture is cached for good and a cut listing reads
    as an empty one. And a body that breaks mid-read is the transport's
    failure like any other, answered as one."""
    import provider_io

    failures = 0
    try:
        provider_io.read_bounded(cut_response(), 1 << 20)
        failures += check("a body cut short is refused", False)
    except http.client.IncompleteRead:
        pass
    resource = "https://graph.microsoft.com/v1.0/me/onenote/resources/0-abc/$value"
    sign_in()
    breaks = {"a cut body": cut_response, "a reset connection": lambda: Broken(ConnectionResetError(104, "reset")),
              "a broken chunk": lambda: Broken(http.client.IncompleteRead(b""))}
    for name, make in breaks.items():
        with patch.object(msgraph.OPENER, "open", lambda req, timeout=None: make()):
            try:
                got = msgraph.download(resource, 1 << 20, time.monotonic() + 30)
            except Exception as error:      # noqa: BLE001 — the failure under test
                got = error
            failures += check("a download given %s answers None" % name, got is None, "%r" % (got,))
            try:
                answer = msgraph.graph_raw("GET", ME + "/onenote/pages/1/content")
            except msgraph.GraphError:
                answer = "GraphError"
            except Exception as error:      # noqa: BLE001 — the failure under test
                answer = error
            failures += check("a request given %s raises GraphError" % name, answer == "GraphError", "%r" % (answer,))
    print("a body cut short or broken mid-read is a failure")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_credentials_go_only_to_graph(verbose):
    """Graph hands out absolute URLs (a listing's nextLink), so they are
    remote content: a signed request goes only to https://graph.microsoft.com
    itself. It used to be signed for any URL starting "http", plain http to
    another host included."""
    failures = 0
    refused = {
        "plain http": "http://graph.microsoft.com/v1.0/me/messages",
        "another host": "https://evil.example/v1.0/me/messages",
        "a lookalike host": "https://graph.microsoft.com.evil.example/v1.0/me/messages",
        "userinfo": "https://someone@graph.microsoft.com/v1.0/me/messages",
        "a port": "https://graph.microsoft.com:8443/v1.0/me/messages",
        "a dot segment": "https://graph.microsoft.com/v1.0/me/../../evil",
        "another API version": "https://graph.microsoft.com/beta/me/messages",
    }
    for name, url in refused.items():
        sign_in()
        endpoint = Endpoint()
        error = None
        with scripted(endpoint):
            try:
                msgraph.graph("GET", url)
            except Exception as e:  # the unfixed transport reached the scripted endpoint
                error = e
        failures += check("a signed request to %s is refused" % name,
                          isinstance(error, msgraph.GraphError), "%r" % (error,))
        failures += check("a signed request to %s sends nothing" % name, endpoint.calls == [],
                          "%r" % (endpoint.calls,))
    endpoint = Endpoint()
    error = None
    with scripted(endpoint):
        try:
            msgraph.request("GET", refused["another host"], headers={"Authorization": "Bearer token"})
        except Exception as e:
            error = e
    failures += check("the shared transport refuses a bearer token for another host",
                      isinstance(error, msgraph.GraphError) and endpoint.calls == [], "%r" % (error,))
    sign_in()
    following = "https://graph.microsoft.com/v1.0/me/messages?$skip=100"
    endpoint = Endpoint(graph=[(200, {"value": []}, headers())])
    with scripted(endpoint):
        status, _ = msgraph.graph("GET", following)
    failures += check("Graph's own next page is still followed",
                      status == 200 and [call[2:] for call in endpoint.calls] == [(following, "Bearer old")],
                      "%r" % (endpoint.calls,))
    print("a credential goes to Graph and nowhere else")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_redirects_are_answered_not_followed(verbose):
    """urllib copies a request's headers to wherever a redirect points, so a
    3xx comes back to the caller as it is: neither a bearer token nor a
    refresh token in a form body follows it to another origin."""
    failures = 0
    with LocalServer(answer_with(200)) as elsewhere, \
            LocalServer(answer_with(302, Location=elsewhere.url + "/stolen")) as graph:
        status, _ = msgraph.request("POST", graph.url + "/common/oauth2/v2.0/token",
                                    b"grant_type=refresh_token&refresh_token=secret-refresh",
                                    {"Content-Type": "application/x-www-form-urlencoded"},
                                    retry_policy=msgraph.RetryPolicy.NEVER)
        failures += check("a redirected token request is answered with its 302", status == 302, "%r" % (status,))
        # Graph itself redirecting: the local server stands in for it.
        with patch.object(msgraph, "graph_url", side_effect=lambda url: url):
            status, _ = msgraph.request("GET", graph.url + "/v1.0/me", headers={"Authorization": "Bearer secret"},
                                        retry_policy=msgraph.RetryPolicy.NEVER)
        failures += check("a redirected Graph request is answered with its 302", status == 302, "%r" % (status,))
        failures += check("nothing reaches the other origin", elsewhere.seen == [], "%r" % (elsewhere.seen,))
    print("a redirect is answered, never followed")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_drip_fed_bodies_meet_the_deadline(verbose):
    """An attempt's timeout is a deadline for its whole answer. A body that
    arrives a byte at a time never trips a socket timeout, and used to be
    read to the end however long it took — an error's body with a plain
    blocking read, a success's without the deadline the reader offers."""
    failures = 0
    for status in (200, 404):
        with LocalServer(drip(status)) as server:
            started = time.monotonic()
            answer = None
            try:
                answer = msgraph.request("GET", server.url + "/v1.0/me", timeout=0.5,
                                         retry_policy=msgraph.RetryPolicy.NEVER)
            except msgraph.GraphError as error:
                answer = error
            elapsed = time.monotonic() - started
        failures += check("a drip-fed %d ends at the deadline" % status, elapsed < 1.5, "%.1fs" % elapsed)
        if status == 200:
            failures += check("a drip-fed success is a network error", isinstance(answer, msgraph.GraphError)
                              and answer.kind is None and "network error" in str(answer), "%r" % (answer,))
        else:
            failures += check("a drip-fed error keeps its status", answer == (404, b""), "%r" % (answer,))
    print("a drip-fed body ends at the attempt's deadline")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def test_a_sign_out_that_did_not_happen_is_an_error(verbose):
    """A token that cannot be deleted used to be answered `{"ok": true}`, and
    the next status found it signed in again. Only an already absent token
    counts as removed."""
    failures = 0
    locked = os.path.join(WORK, "locked")
    os.makedirs(locked, exist_ok=True)
    with patch.object(msgraph, "TOKENS", os.path.join(locked, "token.json")):
        sign_in()
        with msgraph.token_lock():
            pass
        os.chmod(locked, 0o500)
        try:
            if os.access(locked, os.W_OK):
                print("  (skipped: this user can write to any directory)")
                return failures
            printed, code = io.StringIO(), None
            with contextlib.redirect_stdout(printed):
                try:
                    msgraph.run(["msgraph.py", "logout"])
                except SystemExit as e:
                    code = e.code
            reply = answered(printed)
            failures += check("an undeletable token fails the sign-out", code == 1 and "error" in reply
                              and "ok" not in reply, "exit %r, %r" % (code, reply))
            failures += check("and the token is where it was", os.path.exists(msgraph.TOKENS))
        finally:
            os.chmod(locked, 0o700)
        for attempt in ("removes the token", "with no token left is still a sign-out"):
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                msgraph.run(["msgraph.py", "logout"])
            failures += check("a sign-out " + attempt, answered(printed) == {"ok": True}
                              and not os.path.exists(msgraph.TOKENS), printed.getvalue())
    print("a sign-out is answered ok only once the token is gone")
    print("  %d checks failed" % failures if failures else "  all green")
    return failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    total = 0
    try:
        total += test_throttled_statuses(args.verbose)
        total += test_transient_statuses(args.verbose)
        total += test_other_statuses_reach_the_caller(args.verbose)
        total += test_retry_policy_and_cooldown_are_independent(args.verbose)
        total += test_revoked_grant_refreshes_once(args.verbose)
        total += test_raw_requests_are_signed_and_gated_alike(args.verbose)
        total += test_a_download_is_one_attempt_that_never_raises(args.verbose)
        total += test_the_account_id_is_kept_only_in_its_own_sign_in(args.verbose)
        total += test_dead_grant_is_forgotten(args.verbose)
        total += test_ordinary_expiry_keeps_its_message(args.verbose)
        total += test_a_blip_during_a_forced_refresh_keeps_the_token(args.verbose)
        total += test_optional_scopes_cannot_break_required_refresh(args.verbose)
        total += test_optional_refresh_with_malformed_reply_or_omitted_scope(args.verbose)
        total += test_cache_session_and_inflight_refresh(args.verbose)
        total += test_consent_upgrade_keeps_the_cache_session(args.verbose)
        total += test_the_entry_point_answers_for_the_library(args.verbose)
        total += test_background_admission_leaves_foreground_available(args.verbose)
        total += test_bounded_reader_holds_size_and_time(args.verbose)
        total += test_a_body_cut_short_is_a_failure(args.verbose)
        total += test_credentials_go_only_to_graph(args.verbose)
        total += test_redirects_are_answered_not_followed(args.verbose)
        total += test_drip_fed_bodies_meet_the_deadline(args.verbose)
        total += test_a_sign_out_that_did_not_happen_is_an_error(args.verbose)
    finally:
        shutil.rmtree(WORK, ignore_errors=True)

    if FAILURES:
        print("\n%d failure(s):" % len(FAILURES))
        for line in FAILURES:
            print("  - " + line)
        return 1
    print("\nall green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
