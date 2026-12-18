#!/usr/bin/env python3
"""OneNote provider (Notes.ReadWrite; optional OneDrive ordering permissions).

  onenote.py list [--cached|--max-age S|--force] -> {"notebooks":[{id,name,userRole}],
                                           "sectionGroups":[{id,name,notebook,notebookId,parentGroupId?}],
                                           "sections":[{id,name,notebook,notebookId,parentGroupId?,modified}],
                                           "sectionRanks":{id: rank},
                                           "pages":[{id,sectionId,title,modified}],
                                           "pendingSections":[sectionId]}
                                           the tree, and the pages listed so far: list-step lists the
                                           pending sections' pages
                                           parentGroupId: the section group the section or group sits in;
                                           none for one directly in its notebook
                                           sectionRanks: a section's or group's place among its holder's
                                           children, as the last section-order pass ranked it
                                           --cached: cache only; --max-age S: cache if younger than S seconds;
                                           --force: list every section again, ignoring the per-section timestamps
  onenote.py list-step <file|->       -> one page-list response for {"sectionId", "interactive"?}
  onenote.py section-order            -> {"sectionRanks","sectionOrderWarnings"}: the custom section order
  onenote.py reorder-pages <file|->   -> save {"sectionId", "expected", "order"} and return the inventory holding it
  onenote.py page <id>                  -> {"title","body"(markdown),"editable","view"}: the page opened,
                                           from this device when OneDrive vouches for the page kept here
  onenote.py page <id> --cached         -> the same from this device alone, no request, with "current":
                                           whether it is known to be the page OneNote holds; or {"miss":true}
  onenote.py page <id> --check          -> the page read from OneNote again, without a view
  onenote.py changes [<sectionId> [<id>]] -> {"check":bool}: one round of what OneDrive says changed, and
                                           whether the open page, <id> in that section, is due a check
  onenote.py recording <src> <title>    -> {"url"}: a recording's playable file, fetched to play it
  onenote.py stage <id> <file|->        -> {"ok":true}: keeps {"title","body","view"} on this device as
                                           the draft `update` writes; no request
  onenote.py update <id> <file|->       -> writes the staged draft to the page, for the editor saving
                                           from {"view"}, with {"resolution"?}:
                                           {"ok":true,"title","body","view","merged","nextSaveAfter"}
  onenote.py create <sectionId> <file>  -> {"ok":true,"page":{...}}: an empty page, titled by {"title"}
  onenote.py delete <id>                -> {"ok":true}
  onenote.py create-section <notebookId|groupId> <file|->  -> {"ok":true,"section":{...}}
  onenote.py create-section-group <notebookId> <file|->  -> {"ok":true,"group":{...}}
  onenote.py rename-section <sectionId> <file|->  -> {"ok":true,"name":...}: renames the section's .one file
  onenote.py delete-section <sectionId>  -> {"ok":true,"pages":[...]}: deletes the section's .one file
  onenote.py rename-group <groupId> <file|->  -> {"ok":true,"name":...}: renames the group's OneDrive folder
  onenote.py delete-group <groupId>     -> {"ok":true,"pages":[...]}: deletes the group's OneDrive folder, with
                                           everything in it
  onenote.py search-sync <file|->      -> reconcile {"pages":[...]} with the text cache
  onenote.py search-step <file|->      -> index one due page, with {"preferredSections":[...]}
  onenote.py search <file|->           -> local matches for {"query":"..."}
  onenote.py clear-search <session>    -> clear text belonging to that sign-in
  onenote.py clear-cache                -> {"ok":true}: forget the listing, the section order, the changes
                                           OneDrive reported and the pages kept on this device
  onenote.py usage                      -> {"<rate key>": {"<hour>": {"<command>": requests}}}: where each
                                           budget went, by the hour (UTC) and the command that spent it
"""
import html as _html
import contextlib
import fcntl
import json, os, re, shutil, sys, time, urllib.parse, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "services", "microsoft"))
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))
sys.path.insert(0, HERE)
import msgraph  # noqa: E402
import onenote_web  # noqa: E402
import fileio  # noqa: E402
import ratelimit  # noqa: E402
from msgraph import graph, graph_raw, access_token  # noqa: E402
import readfile  # noqa: E402
from provider_io import (fail, fail_throttled, out, load_json, save_private, read_payload, error_message,  # noqa: E402
                         TRANSIENT_STATUSES, STATE_DIR, CACHE_DIR, PASTE_DIR)
import onenote_md  # noqa: E402
import onenote_patch  # noqa: E402
from onenote_audio import RecordingIdentity  # noqa: E402
from notemerge import MergeRefused, MergeStore, StaleRemote, fingerprint, snapshot  # noqa: E402
import search_index  # noqa: E402
import notebook_inventory  # noqa: E402
import revision_objects  # noqa: E402
import page_order  # noqa: E402
import blank_lines  # noqa: E402
import list_indents  # noqa: E402
import list_edits  # noqa: E402
import section_changes  # noqa: E402

# OneNote's own Graph budget, shared with no other provider: a throttle here
# parks OneNote and leaves Sticky Notes listing. Microsoft's delegated OneNote
# limits are 120 requests/minute *and* 400/hour per app+user (and 5 concurrent,
# which lib/ratelimit.py caps at 4); these windows stay under both with room
# for the other things the account may be doing. They are OneNote's API
# limits alone: its OneDrive requests (a section's file, its preview, a
# shared notebook) count against OneDrive's own, and are paced apart.
# Optional consent stays out of the required refresh scopes, including when
# an older, still-loaded UI supplies the previous combined scope list.
msgraph.configure("graph-onenote", [(60, 100), (3600, 350)],
                  scopes=" ".join(scope for scope in msgraph.settings.scopes.split()
                                  if scope not in ("Files.Read", "Files.ReadWrite")),
                  optional_scopes="Files.Read Files.ReadWrite",
                  files_rate_key="graph-onenote-drive", files_rate_windows=[(60, 100), (3600, 350)])

ONENOTE_CACHE = os.path.join(CACHE_DIR, "note-note-onenote.json")
# The custom section order the last pass established (cmd_section_order):
# a file of its own, since the pass runs beside the listing, not inside it.
ONENOTE_ORDER = os.path.join(CACHE_DIR, "note-note-onenote-order.json")
ONENOTE_IMG_DIR = os.path.join(CACHE_DIR, "note-note-onenote-img")
ONENOTE_AUDIO_DIR = os.path.join(CACHE_DIR, "note-note-onenote-audio")
# The list levels the last reads restored from OneNote's native objects,
# with the Graph HTML each was read for (read_list_levels).
ONENOTE_LEVELS = os.path.join(CACHE_DIR, "note-note-onenote-levels.json")
# What OneDrive has said of each section's changes (section_changes.Ledger).
ONENOTE_CHANGES = os.path.join(CACHE_DIR, "note-note-onenote-changes.json")
# The pages last read from OneNote or saved to it (kept_page).
ONENOTE_PAGES_DIR = os.path.join(CACHE_DIR, "note-note-onenote-pages")
MAX_KEPT_PAGES = 500
MAX_KEPT_PAGES_BYTES = 64 * 1024 * 1024
MAX_KEPT_PAGE = 4 * 1024 * 1024   # one kept page; a larger one is read from OneNote each time
# Seconds a page just read stands for the page OneNote holds, whatever
# OneDrive says: a reload that follows a check does not read it twice.
RECENT_READ = 30
MAX_REMEMBERED_LEVELS = 4   # pages: the page check reads the open one
# This provider's limits: what it will read from Graph and keep around.
MAX_SECTIONS = 500
INVENTORY_VERSION = 3   # invalidates an inventory from before section groups were listed
PAGE_METADATA_VERSION = 2   # a list from before pages carried their web address is fetched again once open
MAX_WEB_URL = 2048
# Seconds after this app wrote a section's page order before any refresh
# lists the section again. Graph shows a written order a few seconds after
# OneNote takes it, and a listing any sooner could bring the old order back;
# the provider offers no Refresh for the section until then
# (sectionOrderSettlesAt).
RELIST_AFTER = 30
READ_ONLY_REASON = "This notebook is shared with you as read-only."
MAX_PAGES = 3000
MAX_LIST_BODY = 4 * 1024 * 1024   # one page of a listing
SECTION_ORDER_VERSION = 5       # invalidates an order file holding positions, which the ranks replaced
MAX_ORDER_CACHE = 1024 * 1024
MAX_PAGE_HTML = 4 * 1024 * 1024   # a page's content, and what any raw answer may hold
MAX_IMAGE = 20 * 1024 * 1024      # one cached image
MAX_AUDIO = 100 * 1024 * 1024     # one existing recording
MAX_AUDIO_CACHE_BYTES = 400 * 1024 * 1024
MAX_AUDIO_CACHE_FILES = 100
# Graph's 4 MB request limit counts text and every binary part. Unchanged
# recordings need no upload, but copied/recreated media share these bounds.
MAX_UPLOAD = 3 * 1024 * 1024      # one uploaded image or recording
MAX_UPLOAD_TOTAL = 3.5 * 1024 * 1024
MAX_UPLOAD_PARTS = 4


def budgets():
    """Every budget a OneNote command can spend from, as (rate key, windows):
    OneNote's API, OneDrive's, and the web revision service's."""
    return ((msgraph.settings.rate_key, msgraph.settings.rate_windows),
            (msgraph.settings.files_rate_key, msgraph.settings.files_rate_windows),
            (onenote_web.RATE_KEY, onenote_web.RATE_WINDOWS))


# ---------------------------------------------------------------- OneNote



def graph_err(res, status):
    """Graph's message, and its error code when it gives one: a message can
    say nothing ("Something failed, the API cannot share any more
    information …"), and the code is what Microsoft's error reference
    lists. Never an empty message, which would explain nothing."""
    err = res.get("error") if isinstance(res, dict) else None
    if isinstance(err, dict):
        message = err.get("message") or "Graph error %s" % status
        code = err.get("code")
        return "%s (error %s)" % (message, code) if code else message
    # http() hands a body that is not JSON over as {"error": <its text>} —
    # a gateway's page of HTML, say: its words, as one bounded line.
    return error_message(err if isinstance(err, str) else "") or "Graph error %s" % status


def cached_resource(collection, resource_id):
    return next((value for value in (load_listing() or {}).get(collection, [])
                 if value.get("id") == resource_id), {})


def notebook_record(collection, resource_id):
    """A notebook, or a page or section's notebook, as the inventory has it ({} if unknown)."""
    cache = load_listing() or {}

    def find(kind, identifier):
        return next((item for item in cache.get(kind, []) if item.get("id") == identifier), {})

    resource = find(collection, resource_id)
    if collection == "pages":
        resource = find("sections", resource.get("sectionId"))
    if collection in ("pages", "sections", "sectionGroups"):
        resource = find("notebooks", resource.get("notebookId"))
    return resource


def resource_read_only(collection, resource_id):
    """Resolve a page or section's current notebook permission from the inventory."""
    return str(notebook_record(collection, resource_id).get("userRole", "")).lower() in ("reader", "none")


def require_writable(collection, resource_id):
    if resource_read_only(collection, resource_id):
        fail(READ_ONLY_REASON)


def require_revision_access(collection, resource_id, not_writable, not_granted):
    """Fail unless the section, or section group, can be written under the
    current sign-in — through OneNote's web revision service
    (services/microsoft/onenote_web.py) or as its file or folder: both need
    a personal notebook this account may edit, and Files.ReadWrite."""
    if not onenote_web.writable_notebook(notebook_record(collection, resource_id)):
        fail(not_writable)
    if not onenote_web.write_granted():
        fail(not_granted)


def open_page_revision(page_id):
    """The page's cell in OneNote's web revision service, just read:
    (session, cell, state). The cell is joined by the page's OneNote client
    ID, from the listing or else from Graph, and must hold that page. Only
    for an account the service lets in (require_revision_access)."""
    client_id = cached_resource("pages", page_id).get("clientId")
    if not client_id:
        status, metadata = graph("GET", resource_url("pages", page_id) + "?$select=id,links")
        client_id = revision_objects.client_guid(metadata) if status == 200 and isinstance(metadata, dict) else None
    if not client_id:
        raise onenote_web.WebError("OneNote did not identify the page")
    section = cached_resource("sections", cached_resource("pages", page_id).get("sectionId"))
    session = onenote_web.Session.for_section(section, graph)
    cell = revision_objects.Section(session.read_section()).cell(client_id)
    state = session.read(cell)
    if blank_lines.Page(state).identity() != client_id:
        raise onenote_web.WebError("The page's revisions could not be verified; refresh the section")
    return session, cell, state


def resource_url(collection, resource_id):
    resource = cached_resource(collection, resource_id)
    url = notebook_inventory.graph_url(resource.get("self"))
    return url or "/me/onenote/%s/%s" % (collection, urllib.parse.quote(resource_id, safe=""))


def page_content_url(page_id):
    resource = cached_resource("pages", page_id)
    url = notebook_inventory.graph_url(resource.get("contentUrl"))
    return url or resource_url("pages", page_id) + "/content"


def page_web_url(page):
    """The address OneNote on the web opens the page at, from its links, or
    "". It is remote content the user's browser is sent to, with no
    credential of this app's: an https address of bounded length, as a link
    in a note is."""
    links = page.get("links")
    link = links.get("oneNoteWebUrl") if isinstance(links, dict) else None
    url = link.get("href") if isinstance(link, dict) else None
    if not isinstance(url, str) or len(url) > MAX_WEB_URL:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    return url if parsed.scheme == "https" and parsed.hostname else ""


def page_record(page, section):
    result = {"id": page["id"], "title": page.get("title", "") or "",
              "sectionId": section["id"], "modified": page.get("lastModifiedDateTime", "")}
    for name in ("order", "level"):
        value = page.get(name)
        if type(value) is int and value >= 0:
            result[name] = value
    client_id = revision_objects.client_guid(page)
    if client_id:
        result["clientId"] = client_id
    web_url = page_web_url(page)
    if web_url:
        result["webUrl"] = web_url
    endpoint = notebook_inventory.graph_url(page.get("self"))
    if not endpoint:
        section_url = notebook_inventory.graph_url(section.get("pagesUrl"))
        if section_url and "/sections/" in section_url:
            endpoint = section_url.split("/sections/", 1)[0] + "/pages/" + urllib.parse.quote(page["id"], safe="")
    if endpoint:
        result["self"] = endpoint
    content = notebook_inventory.graph_url(page.get("contentUrl"))
    if content:
        result["contentUrl"] = content
    return result


def section_pages_url(section_id, pages_url=None):
    """Graph's native page order and hierarchy within a section.

    `pagelevel=true` includes `order` and `level`; without it Graph omits
    both even when explicitly selected. Keep Graph's ordered sequence
    through pagination and caching, including any gaps in order numbers.
    """
    if pages_url is None:
        pages_url = cached_resource("sections", section_id).get("pagesUrl")
    endpoint = notebook_inventory.graph_url(pages_url) or resource_url("sections", section_id) + "/pages"
    return endpoint + "?pagelevel=true&$select=id,title,lastModifiedDateTime,self,contentUrl,order,level,links&$orderby=order&$top=100"


def collect_section_pages(section, get):
    """Follow a bounded section listing, validating every continuation."""
    found = []
    visited = set()
    url = section_pages_url(section["id"], section.get("pagesUrl"))
    while url and len(found) < MAX_PAGES and len(visited) < MAX_PAGES:
        if url in visited:
            return {"pages": found, "error": "Microsoft returned a repeated page listing link"}
        visited.add(url)
        status, response = get(url)
        if status != 200:
            return {"pages": found, "error": graph_err(response, status),
                    "kind": "transient" if status in TRANSIENT_STATUSES else None}
        if not isinstance(response.get("value"), list):
            # A body cut short or empty: no word on the section's pages.
            return {"pages": found, "error": "Microsoft returned an unreadable page listing", "kind": "transient"}
        found.extend(page_record(page, section) for page in response["value"])
        next_url = response.get("@odata.nextLink")
        url = notebook_inventory.graph_url(next_url)
        if next_url and not url:
            return {"pages": found[:MAX_PAGES], "error": "Microsoft returned an invalid page listing link"}
    if url or len(found) > MAX_PAGES:
        return {"pages": found[:MAX_PAGES], "error": "The page listing limit was reached"}
    return {"pages": found}


def content_index():
    client_id = msgraph.config()[0]
    token = msgraph.signed_in(client_id) or {}
    session = os.environ.get("NOTE_NOTE_MS_CACHE_SESSION") or token.get("cacheSession", "")

    def valid():
        current = msgraph.signed_in(client_id) or {}
        return bool(session and current.get("cacheSession") == session)

    return search_index.Index(CACHE_DIR, session, valid)


# The listing and the order are the signed-in account's (msgraph
# load_for_session / save_for_session): another account's stay unread.
def load_listing(default=None):
    return msgraph.load_for_session(ONENOTE_CACHE, default)


def save_listing(cached):
    msgraph.save_for_session(ONENOTE_CACHE, cached)


def invalidate_page_lists(cache, section_id=None):
    """Invalidate responses begun before a mutation of this inventory."""
    cache["pageRevision"] = uuid.uuid4().hex
    cache["pageListSerial"] = cache.get("pageListSerial", 0) + 1
    cache.pop("notebookProgress", None)
    if section_id is not None:
        cache.get("sectionProgress", {}).pop(section_id, None)


@contextlib.contextmanager
def file_lock(path):
    """Hold `path`'s lock: for a read-modify-write of that file, never
    across a network request."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def listing_lock():
    """Serialise cache updates, never network requests."""
    return file_lock(ONENOTE_CACHE)


def load_order():
    return msgraph.load_for_session(ONENOTE_ORDER, {})


def save_order(order):
    msgraph.save_for_session(ONENOTE_ORDER, order)


def search_ticket(page_id):
    try:
        return content_index().ticket(page_id)
    except (OSError, ValueError):
        return None


def remember_search(page_id, html, ticket=None, saved=False):
    # Cache maintenance cannot turn a successful note read/save into a failed
    # operation. The background controller reports cache failures separately.
    try:
        return content_index().record(page_id, search_index.searchable_text(html), ticket, saved)
    except (OSError, ValueError):
        return False


def cmd_search_sync(payload):
    data = read_payload(payload)
    if not isinstance(data, dict):
        fail("invalid search inventory")
    out({"status": content_index().sync(data.get("pages"))})


def cmd_search_step(payload):
    data = read_payload(payload) or {}
    preferred = data.get("preferredSections", [])
    if not isinstance(preferred, list) or len(preferred) > MAX_SECTIONS:
        fail("invalid search scope")
    index = content_index()
    ticket = index.next_page(preferred)
    if ticket is None:
        out({"status": index.status()})
        return
    delay = ratelimit.background_delay(msgraph.settings.rate_key, msgraph.settings.rate_windows)
    if delay > 0:
        out({"status": index.status(), "deferred": True, "retryAfter": delay})
        return
    ticket = index.claim_page(preferred)
    if ticket is None:
        out({"status": index.status()})
        return
    try:
        with msgraph.background_requests():
            status, html = graph_raw("GET", page_content_url(ticket["id"]), max_bytes=MAX_PAGE_HTML,
                                     retry_policy=msgraph.RetryPolicy.NEVER)
    except ratelimit.Deferred as deferred:
        index.release(ticket)
        out({"status": index.status(), "deferred": True, "retryAfter": deferred.retry_after})
        return
    except (ratelimit.Throttled, msgraph.GraphError):
        index.failed(ticket)
        raise
    if status == 200:
        try:
            index.record(ticket["id"], search_index.searchable_text(html), ticket)
        except ValueError:
            index.failed(ticket)
    else:
        index.failed(ticket, status)
    out({"status": index.status()})


def cmd_search(payload):
    data = read_payload(payload) or {}
    query = data.get("query", "")
    if not isinstance(query, str) or len(query) > 4096:
        fail("invalid search query")
    result = content_index().search(query)
    out({"paths": ["onenote:" + page_id for page_id in result["ids"]], "status": result["status"]})


def files_read_granted():
    """Whether the sign-in may read OneDrive, which the section order and
    the changed sections come from. Inspects existing consent without
    refreshing or changing the sign-in."""
    try:
        token = msgraph.signed_in(msgraph.config()[0]) or {}
        return bool({"Files.Read", "Files.ReadWrite"}.intersection(token.get("scope", "").split()))
    except Exception:
        return False


def read_ledger():
    """The change ledger as it stands, to be asked and not changed."""
    return section_changes.Ledger(msgraph.load_for_session(ONENOTE_CHANGES, {}), time.time())


@contextlib.contextmanager
def change_ledger():
    """The change ledger under its lock, written back as the body ends."""
    with file_lock(ONENOTE_CHANGES):
        ledger = read_ledger()
        yield ledger
        msgraph.save_for_session(ONENOTE_CHANGES, ledger.state)


def followed_in_own_drive(section_id):
    """How OneDrive can say when the section changes: True when its file is
    in the account's own drive, False when it is in another account's, None
    when neither - without OneDrive consent, or outside a personal notebook
    - and nothing follows it."""
    cache = load_listing() or {}
    notebooks, sections = cache.get("notebooks", []), cache.get("sections", [])
    if not section_id or not files_read_granted():
        return None
    if section_id in section_changes.tracked(notebooks, sections):
        return True
    if section_id in section_changes.watchable(notebooks, sections):
        return False
    return None


def follow_changes(section_id=""):
    """Bring the change ledger up to now: a round of the account's own
    drive, then a look at `section_id`'s file when that is in another
    account's. Each request is made outside the ledger's lock, and the round
    is recorded before the look, which may fail on its own."""
    if not files_read_granted():
        return
    cache = load_listing() or {}
    own = section_changes.tracked(cache.get("notebooks", []), cache.get("sections", []))
    if own:
        result = section_changes.read(graph, read_ledger().cursor, own)
        with change_ledger() as ledger:
            ledger.record_round(time.time(), own, result)
            ledger.keep(own)
    if followed_in_own_drive(section_id) is False:
        seen = section_changes.marker(graph, section_id)
        with change_ledger() as ledger:
            if seen is None:
                ledger.forget(section_id)
            else:
                ledger.record_marker(time.time(), section_id, seen)
            ledger.keep(own)


@contextlib.contextmanager
def writing(section_id):
    """Around this app's own write to a page of the section: the ledger is
    told as it starts and as it ends, so the change OneDrive then reports is
    known for the write's own (section_changes.Ledger). A section nothing
    follows has no reports to explain. Keeping the ledger cannot fail a
    save: a write it missed only costs the checks it would have spared."""
    def record():
        if not section_id or followed_in_own_drive(section_id) is None:
            return
        try:
            with change_ledger() as ledger:
                ledger.record_write(time.time(), section_id)
        except OSError:
            pass

    record()
    try:
        yield
    finally:
        record()


def read_from_onenote(page_id, read_at):
    """Tell the ledger the page was read from OneNote at `read_at`: the
    check a write of this app left owed on its section is made by a read
    (section_changes.Ledger). Keeping the ledger cannot fail the read."""
    section_id = cached_resource("pages", page_id).get("sectionId", "")
    if not section_id:
        return
    try:
        with change_ledger() as ledger:
            ledger.record_read(read_at, section_id)
    except OSError:
        pass


def cmd_changes(section_id="", page_id=""):
    """One round of what OneDrive says changed, and whether the open page,
    `page_id` in `section_id`, is due a check: {"check": bool}. The page
    kept here says when OneNote held what is on screen. A section nothing
    follows - in a work or school notebook, or without OneDrive consent - is
    due every time, as before. A round is optional work: it leaves notes
    their share of the budget, a pause answers deferred, and a failure is
    not run again, since the next minute's round is its retry. The provider
    checks the page after either."""
    try:
        with msgraph.background_requests():
            follow_changes(section_id)
    except (ratelimit.Deferred, ratelimit.Throttled) as paused:
        out({"deferred": True, "retryAfter": paused.retry_after})
        return
    except msgraph.GraphError as error:
        fail(str(error))
    own = followed_in_own_drive(section_id)
    if own is None:
        out({"check": True})
        return
    kept = kept_page(page_id) if page_id else None
    out({"check": read_ledger().check_due(time.time(), section_id, own, kept["readAt"] if kept else None)})


def order_matches(order):
    """Whether the order file was written under the present policy and consent."""
    return (isinstance(order, dict) and order.get("version") == SECTION_ORDER_VERSION
            and order.get("scope") == files_read_granted())


def remembered_ranks(order):
    """Each section's and group's place among its holder's children, as the
    last pass ranked them (the order file): none without consent or with an
    order file from another policy or consent state - no stale custom order
    is kept. The provider places each holder's children by them, and a
    section or group the pass has not ranked after them (Provider.qml,
    holderChildren): a new one waits there for the pass that follows the
    listing."""
    ranks = order.get("ranks") if order_matches(order) and order.get("scope") else None
    return ranks if isinstance(ranks, dict) else {}


def ordered_sections(sections, cache, token, groups=()):
    """Optional-workaround boundary; normal note access never depends on it.
    Answers the TOC metadata to keep, the warnings and the ranks of the
    sections and groups among their holders' children: no metadata and no
    rank, with a warning, where the pass could not run. The optional code
    never hands sections back: Graph's listing stays as it is."""
    warning = ["Custom section order unavailable; sections sorted alphabetically"]
    if not sections:
        return {}, [], {}
    if not files_read_granted():
        return {}, warning, {}
    try:
        # HIGH-RISK WORKAROUND: keep even imports inside the failure boundary.
        # A parser/module failure must not affect page reads, edits or listing.
        # Optional code cannot emit a second JSON reply or leak an exception
        # payload through a helper that prints before raising SystemExit.
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
            import section_order
            saved, warnings, ranks = section_order.arrange(
                [dict(section) for section in sections], cache, section_order.Remote(token),
                [dict(group) for group in groups])
        # Never let optional code rank anything Graph did not list, nor keep
        # more metadata than the order file allows.
        known = {section["id"] for section in sections} | {group["id"] for group in groups}
        if (not isinstance(saved, dict) or len(json.dumps(saved).encode()) > MAX_ORDER_CACHE
                or not isinstance(warnings, list) or not all(isinstance(value, str) for value in warnings)
                or not isinstance(ranks, dict)
                or not all(key in known and type(rank) is int and rank >= 0 for key, rank in ranks.items())):
            return {}, warning, {}
        return saved, warnings, ranks
    except (Exception, SystemExit):
        # Never include exception text here: it could contain a signed URL.
        # KeyboardInterrupt still cancels the command rather than continuing.
        return {}, warning, {}


class Listing:
    """The listing cache, and what a re-listing may skip.

    Two things are folded in here, and both exist to spend fewer requests on
    an account that has not changed:

    **Continue, never restart.** Each section's pages are written into the
    cache as its request comes back, with the section's own
    `lastModifiedDateTime` beside them. A listing cut short by a throttle
    keeps everything it fetched, and the next run picks up the tail.

    **Diff by timestamp.** The notebook inventory includes each section's
    last modification time, so a re-listing fetches pages only for
    the sections whose stamp moved (and ones it has never seen). A quiet
    account skips page requests entirely. `--force` — the
    Refresh row — ignores the stamps and fetches everything.
    """

    def __init__(self, cache, sections, notebooks=None, groups=None):
        self.sections = sections
        self.notebooks = cache.get("notebooks", []) if notebooks is None else notebooks
        self.groups = cache.get("sectionGroups", []) if groups is None else groups
        self.by_section = {}
        for pg in (cache.get("pages") or []):
            self.by_section.setdefault(pg.get("sectionId", ""), []).append(pg)
        seen = cache.get("sectionPages")
        self.seen = dict(seen) if isinstance(seen, dict) else {}
        self.progress = dict(cache.get("sectionProgress") or {})
        if cache.get("pageMetadataVersion") != PAGE_METADATA_VERSION:
            # A cursor saved by an older listing would finish its section
            # without the metadata the new query asks for. Complete lists
            # stay as they are: each says which metadata it carries
            # (`outdated`), and only an opened section is fetched again.
            self.progress = {}
        self.notebook_progress = cache.get("notebookProgress")
        self.warnings = cache.get("listingWarnings", [])
        self.revision = cache.get("pageRevision", "")
        self.serial = cache.get("pageListSerial", 0)
        # `fetched` is when the account's notebooks and sections were last
        # discovered, which is what --max-age is measured against. Only a
        # discovery moves it: a section refreshed or a listing completed
        # afterwards is no newer than the inventory its stamps came from.
        self.fetched = cache.get("fetched", 0) if isinstance(cache.get("fetched"), (int, float)) else 0

    def stale(self, sct, force):
        if force:
            return True
        was = self.seen.get(sct["id"])
        # A section we have never finished has no entry at all, which is how
        # an interrupted run knows its own tail.
        return not isinstance(was, dict) or was.get("modified") != sct.get("modified", "")

    def record(self, sct, pages, ordered=False):
        """`ordered`: the pages are in an order this app just wrote, which
        Graph may not list yet (order_settling)."""
        self.by_section[sct["id"]] = pages
        seen = {"modified": sct.get("modified", ""), "metadata": PAGE_METADATA_VERSION}
        if ordered:
            seen["ordered"] = time.time()
        self.seen[sct["id"]] = seen
        self.progress.pop(sct["id"], None)

    def order_settling(self, section_id):
        """Whether this app wrote the section's page order in the last
        RELIST_AFTER seconds, which Graph may not list yet."""
        was = self.seen.get(section_id)
        ordered = was.get("ordered") if isinstance(was, dict) else None
        return isinstance(ordered, (int, float)) and time.time() - ordered < RELIST_AFTER

    def orders_settling(self):
        """When Graph should list each order this app wrote moments ago
        (epoch seconds); its section is not listed again before then."""
        return {sid: self.seen[sid]["ordered"] + RELIST_AFTER for sid in self.seen if self.order_settling(sid)}

    def outdated(self):
        """Sections listed in full, but before the page metadata listings
        now carry (hierarchy and client identities). They count as current
        for discovery and search coverage; the provider fetches one again
        when it is opened, which is the only place the metadata is used."""
        return [section["id"] for section in self.sections
                if not self.stale(section, False)
                and self.seen[section["id"]].get("metadata") != PAGE_METADATA_VERSION]

    def prepare_sections(self, force=False):
        for section in self.sections:
            sid = section["id"]
            progress = self.progress.get(sid, {})
            if force:
                self.seen.pop(sid, None)
            if force or progress.get("modified") != section.get("modified", ""):
                self.progress.pop(sid, None)

    def pages(self):
        found = []
        for sct in self.sections:
            found.extend(self.by_section.get(sct["id"], []))
        return found[:MAX_PAGES]

    def complete(self):
        return (not self.warnings and not self.notebook_progress and self.within_limits()
                and all(not self.stale(section, False) for section in self.sections))

    def save(self, complete):
        live = set(sct["id"] for sct in self.sections)
        self.seen = dict((k, v) for k, v in self.seen.items() if k in live)
        self.progress = {key: value for key, value in self.progress.items() if key in live}
        complete = complete and self.complete()
        self.serial += 1
        save_listing({"sections": self.sections, "notebooks": self.notebooks, "sectionGroups": self.groups,
                      "pages": self.pages(),
                      "sectionPages": self.seen, "fetched": self.fetched,
                      "sectionProgress": self.progress, "listingWarnings": self.warnings,
                      "notebookProgress": self.notebook_progress,
                      "pageRevision": self.revision,
                      "pageListSerial": self.serial,
                      "inventoryVersion": INVENTORY_VERSION,
                      "pageMetadataVersion": PAGE_METADATA_VERSION,
                      "inventoryComplete": complete})

    def page_limit(self, section_id):
        other_pages = sum(len(self.by_section.get(section["id"], []))
                          for section in self.sections if section["id"] != section_id)
        return max(0, MAX_PAGES - other_pages)

    def pending(self):
        # A full cache can still refresh its existing sections. A capped
        # continuation stops until a refresh or changed section restarts it.
        return [section["id"] for section in self.sections
                if self.stale(section, False) and self.page_limit(section["id"]) > 0
                and not self.progress.get(section["id"], {}).get("limited")]

    def partial(self):
        """Sections whose pages are listed only in part: a first listing
        under way, or one cut at the page limit. A section listed again keeps
        its whole earlier list meanwhile (retain_pages)."""
        return [section["id"] for section in self.sections
                if section["id"] in self.progress and section["id"] not in self.seen]

    def retain_pages(self, section_id, pages):
        """Publish partial titles without treating absent pages as deletions."""
        updated = {page["id"]: page for page in pages}
        previous = self.by_section.get(section_id, [])
        retained = [updated.get(page["id"], page) for page in previous]
        seen = {page["id"] for page in previous}
        retained.extend(page for page in pages if page["id"] not in seen)
        self.by_section[section_id] = retained[:self.page_limit(section_id)]

    def answer(self):
        pending = self.pending()
        retries = {sid: self.progress.get(sid, {}).get("retryAt", 0) for sid in pending}
        order = load_order()
        return {"sections": self.sections, "sectionRanks": remembered_ranks(order),
                "notebooks": self.notebooks,
                "sectionGroups": self.groups, "pages": self.pages(), "inventoryReady": True,
                "inventoryComplete": self.complete(),
                "pendingSections": pending, "partialSections": self.partial(),
                "outdatedSections": self.outdated(),
                "sectionRetryAt": retries,
                "sectionOrderSettlesAt": self.orders_settling(),
                "pageListSerial": self.serial,
                "listingWarnings": self.warnings}

    def within_limits(self):
        # Hitting either listing cap means we cannot claim complete coverage.
        return (len(self.sections) < MAX_SECTIONS
                and sum(len(self.by_section.get(sct["id"], [])) for sct in self.sections) < MAX_PAGES)


def retain_missing(current, previous):
    """An incomplete inventory cannot establish that a cached item was removed."""
    seen = {item["id"] for item in current}
    return current + [item for item in previous if item["id"] not in seen]


def cmd_onenote_list(cached, max_age=0, force=False):
    """The account's notebooks and sections, and the pages listed so far;
    `list-step` lists the rest a section at a time. The custom section order is not
    established here: the listing answers the ranks the last pass left
    (remembered_ranks) and says when a pass is due - after every network
    listing, and whenever the order file no longer matches the policy or
    the consent - and the provider runs `section-order` beside it."""
    c = load_listing()
    order = load_order()
    if cached or (max_age and c and c.get("inventoryVersion") == INVENTORY_VERSION
                  and c.get("inventoryComplete") is True
                  and time.time() - c.get("fetched", 0) < max_age):
        inventory_ready = c is not None
        c = c or {"sections": [], "pages": []}
        sections = c.get("sections", [])
        answer = Listing(c, sections).answer() if inventory_ready else {}
        answer.update(sections=sections, sectionRanks=remembered_ranks(order),
                      notebooks=c.get("notebooks", []),
                      sectionGroups=c.get("sectionGroups", []),
                      pages=c.get("pages", []), cached=True, inventoryReady=inventory_ready,
                      inventoryComplete=c.get("inventoryComplete", False),
                      sectionOrderPending=bool(sections) and not order_matches(order))
        out(answer)
        return
    cache = c if isinstance(c, dict) else {}
    revision = cache.get("pageRevision", "")
    discovery_progress = cache.get("notebookProgress") if not force else None
    # A checkpoint is resumed only when it is of this layout: an older one
    # cannot say what it had found.
    if discovery_progress and discovery_progress.get("inventoryVersion") != INVENTORY_VERSION:
        discovery_progress = None
    refresh_pages = force or bool(discovery_progress and discovery_progress.get("force"))

    def checkpoint(progress):
        with listing_lock():
            latest = load_listing() or {}
            if latest.get("pageRevision", "") != revision:
                raise msgraph.GraphError("The notebook inventory changed — retry the listing", kind="transient")
            progress["force"] = refresh_pages
            progress["inventoryVersion"] = INVENTORY_VERSION
            latest["notebookProgress"] = progress
            save_listing(latest)

    try:
        with msgraph.background_requests():
            notebooks, groups, sections, warnings = notebook_inventory.discover(
                graph, MAX_SECTIONS, MAX_LIST_BODY,
                progress=discovery_progress,
                checkpoint=checkpoint,
                cached_notebooks=cache.get("notebooks", []))
    except ratelimit.Deferred as deferred:
        with listing_lock():
            latest = load_listing() or {}
            progress = latest.get("notebookProgress") or {}
            sections = retain_missing(progress.get("sections", []), latest.get("sections", []))[:MAX_SECTIONS]
            notebooks = retain_missing(progress.get("notebooks", []), latest.get("notebooks", []))[:MAX_SECTIONS]
            groups = retain_missing(progress.get("sectionGroups", []), latest.get("sectionGroups", []))[:MAX_SECTIONS]
            listing = Listing(latest, sections, notebooks, groups)
            if progress.get("notebooks"):
                listing.warnings = progress.get("warnings", []) + ["Notebook discovery is incomplete"]
                if (sections != latest.get("sections", []) or notebooks != latest.get("notebooks", [])
                        or groups != latest.get("sectionGroups", [])
                        or listing.warnings != latest.get("listingWarnings", [])):
                    listing.prepare_sections()
                    listing.revision = uuid.uuid4().hex
                    listing.save(False)
            ready = latest.get("inventoryVersion") == INVENTORY_VERSION or bool(notebooks)
            out(dict(listing.answer(), inventoryReady=ready, deferred=True, retryAfter=deferred.retry_after))
        return
    except notebook_inventory.DiscoveryError as error:
        if error.status == 200:
            # An answer cut short or empty: worth another attempt.
            fail(str(error), kind="transient")
        else:
            fail(graph_err(error.response, error.status),
                 kind="transient" if error.status in TRANSIENT_STATUSES else None)
    if warnings:
        notebooks = retain_missing(notebooks, cache.get("notebooks", []))[:MAX_SECTIONS]
        groups = retain_missing(groups, cache.get("sectionGroups", []))[:MAX_SECTIONS]
        sections = retain_missing(sections, cache.get("sections", []))
    sections = sections[:MAX_SECTIONS]
    discovered = time.time()
    # The pages are listed a section at a time, by `list-step`: this answers
    # the tree first, with the sections still to list as `pendingSections`.
    with listing_lock():
        latest = load_listing() or {}
        if latest.get("pageRevision", "") != revision:
            answer = Listing(latest, latest.get("sections", [])).answer()
            out(dict(answer, deferred=True, retryAfter=0.1))
            return
        listing = Listing(latest, sections, notebooks, groups)
        listing.fetched = discovered
        listing.warnings = warnings
        listing.notebook_progress = None
        listing.revision = uuid.uuid4().hex
        listing.prepare_sections(refresh_pages)
        listing.save(listing.complete())
        out(dict(listing.answer(), cached=False, sectionOrderPending=bool(sections)))


def cmd_list_step(payload):
    """Fetch at most 100 page titles, then yield the queue to user actions.

    Pagination is persisted. Until a section is complete, cached pages are
    retained; a partial response cannot establish that a page was deleted.
    """
    data = read_payload(payload) or {}
    sid = data.get("sectionId")
    if not isinstance(sid, str) or len(sid) > 1024:
        fail("invalid section")
    interactive = data.get("interactive") is True
    with listing_lock():
        cache = load_listing() or {}
        listing = Listing(cache, cache.get("sections", []))
        section = next((section for section in listing.sections if section["id"] == sid), None)
        if section is None:
            out(listing.answer())
            return
        # No refresh lists a section before Graph can show the order this
        # app just wrote there.
        if data.get("refresh") is True and not listing.order_settling(sid):
            listing.seen.pop(sid, None)
            listing.progress.pop(sid, None)
            listing.revision = uuid.uuid4().hex
            listing.save(False)
        if sid not in listing.pending():
            out(listing.answer())
            return
        progress = listing.progress.get(sid, {})
        retry_after = max(0, progress.get("retryAt", 0) - time.time())
        if retry_after and not interactive:
            out(dict(listing.answer(), deferred=True, retryAfter=retry_after))
            return
        url = progress.get("url") or section_pages_url(sid, section.get("pagesUrl"))
        if progress.get("url") and not notebook_inventory.graph_url(url):
            fail("invalid saved page listing link")
        revision = listing.revision

    try:
        with contextlib.nullcontext() if interactive else msgraph.background_requests():
            status, response = graph("GET", url, max_bytes=MAX_LIST_BODY,
                                     retry_policy=msgraph.RetryPolicy.NEVER)
    except ratelimit.Deferred as deferred:
        out(dict(listing.answer(), deferred=True, retryAfter=deferred.retry_after))
        return

    with listing_lock():
        latest = load_listing() or {}
        listing = Listing(latest, latest.get("sections", []))
        current = listing.progress.get(sid, {})
        # Another discovery, creation, deletion or section refresh invalidates
        # the response. A continuation also has to match its starting point.
        if (listing.revision != revision or current.get("url") != progress.get("url")
                or not listing.stale(section, False)):
            out(listing.answer())
            return
        # A 200 whose body is cut short or empty says nothing of the
        # section's pages, no more than a failed request does.
        listed = status == 200 and isinstance(response.get("value"), list)
        if not listed:
            listing.progress[sid] = dict(progress, modified=section.get("modified", ""),
                                         retryAt=time.time() + 300)
            listing.save(False)
            error = graph_err(response, status) if status != 200 else "Microsoft returned an unreadable page listing"
            out(dict(listing.answer(), listingError=error))
            return
        found = progress.get("pages", [])
        seen = {page["id"] for page in found}
        for page in response["value"]:
            if page["id"] not in seen:
                found.append(page_record(page, section))
                seen.add(page["id"])
        limit = listing.page_limit(sid)
        next_url = response.get("@odata.nextLink")
        visited = progress.get("visited", []) + [url]
        if next_url and (not notebook_inventory.graph_url(next_url) or next_url in visited
                         or len(visited) >= MAX_PAGES):
            listing.progress[sid] = dict(progress, modified=section.get("modified", ""),
                                         retryAt=time.time() + 300)
            listing.save(False)
            out(dict(listing.answer(), listingError="Microsoft returned an invalid page listing link"))
            return
        limited = len(found) > limit or (bool(next_url) and len(found) >= limit)
        found = found[:limit]
        if next_url or limited:
            listing.progress[sid] = {"modified": section.get("modified", ""), "url": next_url,
                                     "pages": found, "visited": visited, "limited": limited}
            listing.retain_pages(sid, found)
        else:
            listing.record(section, found)
        listing.save(listing.complete())
        out(dict(listing.answer(), sectionId=sid, sectionComplete=not next_url and not limited))


def cmd_section_order():
    """Establish the custom section order for the listing in the cache. Runs
    after the listing and beside the note lane, on the provider's word: the
    OneDrive metadata it reads can take a while, and neither the pages nor a
    note may wait for it (docs/onenote-section-order.md). The order goes to
    its own file - the ranks of the sections and groups among their holders'
    children, the TOC metadata the next pass may reuse, and the warnings -
    and the answer is the ranks: a section a listing brought meanwhile has
    none, and waits after its holder's ranked children for the next pass."""
    listing = load_listing() or {}
    sections = listing.get("sections", [])
    scope = files_read_granted()
    # This token has already worked for normal notes. Optional metadata uses
    # the snapshot as-is; it cannot refresh or invalidate the account.
    token = access_token() if sections and scope else ""
    metadata, warnings, ranks = ordered_sections(sections, load_order().get("metadata"), token,
                                                 listing.get("sectionGroups", []))
    order = {"version": SECTION_ORDER_VERSION, "scope": scope, "metadata": metadata, "warnings": warnings,
             "ranks": ranks}
    save_order(order)
    out({"sectionRanks": remembered_ranks(order), "sectionOrderWarnings": warnings})


# Page images and recordings are only fetched from Graph's resource endpoint, with
# the bearer token, and never across a redirect: an <img src> in page content
# is untrusted and must not be able to send our token (or any request)
# anywhere else. Anything else is shown as text, not loaded.
RESOURCE_PATH_RE = re.compile(notebook_inventory.ROOT_PATH.pattern + r"resources/[A-Za-z0-9!._-]+/\$value$")


class FetchBudget:
    """What one command may spend fetching one kind of resource: a request
    count and a wall-clock deadline. A page read spends the image budget on
    its pictures; recordings are fetched only when played, or when a save
    copies their bytes, under a budget of their own. Each resource cache is
    bounded too, so a page full of unique attachments can neither hold a
    fetch open nor fill the disk."""

    def __init__(self, seconds, requests):
        self.seconds = seconds
        self.requests = requests
        self.deadline = 0.0      # monotonic; 0 until a command starts it
        self.used = 0
        self.missed = 0          # resources asked for and not fetched

    def start(self):
        self.deadline = time.monotonic() + self.seconds
        self.used = 0
        self.missed = 0

    def spent(self):
        return self.used >= self.requests or bool(self.deadline and time.monotonic() > self.deadline)

    def until(self):
        """The deadline one fetch must finish by."""
        return self.deadline or time.monotonic() + self.seconds


MAX_CACHE_BYTES = 200 * 1024 * 1024
MAX_CACHE_FILES = 400
_image_budget = FetchBudget(seconds=45, requests=40)
# A recording is fetched while its player waits, so it may take longer than
# a picture; the provider process itself is stopped after ten minutes.
_recording_budget = FetchBudget(seconds=300, requests=MAX_UPLOAD_PARTS)


def image_allowed(src):
    if not notebook_inventory.graph_url(src):
        return False
    try:
        u = urllib.parse.urlsplit(src)
    except ValueError:
        return False
    return bool(RESOURCE_PATH_RE.match(u.path)) and not u.query


# A cached image on its own says nothing about where it came from, and a save
# has to hand OneNote the very same resource back. The index remembers that,
# and is written by the page load that filled the cache.
IMAGE_INDEX = os.path.join(ONENOTE_IMG_DIR, "index.json")
AUDIO_INDEX = os.path.join(ONENOTE_AUDIO_DIR, "index.json")


def remember_images(images):
    """What the load saw: where each cached image came from, so a save can
    hand OneNote the same resource back (known_image). A page whose images
    could not all be fetched opens read-only, and a save refuses one that
    reads so (cmd_onenote_update): the editor would be missing a picture."""
    index = load_json(IMAGE_INDEX, {})
    files = index.get("files", {})
    for img in images:
        name = os.path.basename(img.get("local", "").replace("file://", ""))
        if name:
            files[name] = {"src": img.get("src", ""), "width": img.get("width", 0)}
    # Entries whose file is gone are dead weight; the cache prunes itself.
    files = {k: v for k, v in files.items() if os.path.exists(os.path.join(ONENOTE_IMG_DIR, k))}
    # An editor can still reference a staged paste while the next save reads
    # the page. Keep its resource alias so that read cannot cause a re-upload.
    staged = {path: entry for path, entry in index.get("staged", {}).items() if os.path.isfile(path)}
    staged = dict(list(staged.items())[-128:])
    save_private(IMAGE_INDEX, {"files": files, "staged": staged})


def file_path_of(url):
    return urllib.parse.unquote(url[len("file://"):])


def known_image(url):
    """A file:// url from the note -> the OneNote resource it came from."""
    if not url.startswith("file://"):
        return None
    path = file_path_of(url)
    index = load_json(IMAGE_INDEX, {})
    if os.path.dirname(path) == ONENOTE_IMG_DIR:
        return index.get("files", {}).get(os.path.basename(path))
    # A paste the last save already uploaded: the editor still shows the
    # staged file until the page is reloaded, and without this the same bytes
    # would go up again on every autosave in between.
    return index.get("staged", {}).get(path)


# A note names each recording by its Graph resource. The index keeps what a
# save needs to know about those resources without reading their pages:
# `resources` maps one to its title and MIME type, and `instances` maps a
# recording ID to the resource behind it. A copy keeps its original's
# resource in the editor until the page reloads, so the upload a save
# acknowledged is found here by the copy's ID (RecordingIdentity).
MAX_RECORDING_INDEX = 500


def recording_identity():
    return RecordingIdentity(load_json(AUDIO_INDEX, {}).get("instances", {}))


def remember_recording_index(resources=(), instances=()):
    """Add (resource, details) and (ID, resource) pairs; the newest are kept."""
    index = load_json(AUDIO_INDEX, {})
    known = {"resources": dict(index.get("resources", {})), "instances": dict(index.get("instances", {}))}
    for name, pairs in (("resources", resources), ("instances", instances)):
        for key, value in pairs:
            known[name].pop(key, None)
            known[name][key] = value
        known[name] = dict(list(known[name].items())[-MAX_RECORDING_INDEX:])
    if known != {"resources": index.get("resources"), "instances": index.get("instances")}:
        save_private(AUDIO_INDEX, known)


def remember_recordings(recordings):
    """The details and instance of each recording a page read shows."""
    playable = [recording for recording in recordings if image_allowed(recording["src"])]
    if not playable:
        return
    remember_recording_index(
        resources=[(item["src"], {"title": item["title"], "mime": item["mime"]}) for item in playable],
        instances=[(item["id"], item["src"]) for item in playable if item.get("id")])


def known_recording(src):
    """The title and MIME type a page read recorded for a Graph resource."""
    return load_json(AUDIO_INDEX, {}).get("resources", {}).get(src)


def acknowledged_uploads(staged, html):
    """(upload, Graph resource) for each upload whose data-id marks exactly
    one resource in the page that the save produced."""
    resources = {}
    for node in onenote_patch.walk(onenote_patch.parse(html)):
        if node.tag in {"img", "object"} and node.attrs.get("data-id"):
            source = node.attrs.get("src" if node.tag == "img" else "data", "")
            resources.setdefault(node.attrs["data-id"], []).append(source)
    for upload in staged.values():
        sources = resources.get(upload["dataId"], [])
        if len(sources) == 1 and image_allowed(sources[0]):
            yield upload, sources[0]


def remember_staged(staged, html):
    """Match upload aliases by the data-id written with each upload, and
    return the uploads that matched.

    Patch order and document order can differ. Only an exact, unique marker
    can associate a local paste with its acknowledged OneNote resource.
    """
    acknowledged = list(acknowledged_uploads(staged, html))
    images = [(upload, src) for upload, src in acknowledged if upload["kind"] == "image"]
    recordings = [(upload, src) for upload, src in acknowledged if upload["kind"] == "audio"]
    if any(upload["kind"] == "image" for upload in staged.values()):
        remember_uploaded_images(images)
    if recordings:
        remember_uploaded_recordings(recordings)
    return [upload for upload, _ in acknowledged]


# A save's uploads, recorded under their page before the request that
# carries them. Nothing but its data-id ties an upload to the resource
# OneNote made of it, so the next read of the page that shows a data-id
# resolves that upload (resolve_pending_uploads) — the read that starts
# every save and every load. No read in between can lose an upload that
# went up, whatever happens to the request after it. Written and read only
# under the page's merge journal lock.
PENDING_UPLOADS_DIR = os.path.join(STATE_DIR, "note-note-onenote-uploads")
MAX_PENDING_UPLOADS = 32


def pending_uploads_path(page_id):
    return os.path.join(PENDING_UPLOADS_DIR, fingerprint(page_id) + ".json")


def remember_pending_uploads(page_id, staged):
    """Record a save's uploads, by data-id, before they are sent."""
    path = pending_uploads_path(page_id)
    pending = load_json(path, {})
    for upload in staged.values():
        pending[upload["dataId"]] = upload
    save_private(path, dict(list(pending.items())[-MAX_PENDING_UPLOADS:]))


def resolve_pending_uploads(page_id, html):
    """Record the resource of every pending upload this read of the page
    shows. One it does not show yet stays pending (a read can trail the
    save that wrote it) while its local file is there to be named by."""
    path = pending_uploads_path(page_id)
    pending = load_json(path, {})
    if not pending:
        return
    resolved = {upload["dataId"] for upload in remember_staged(pending, html)}
    remaining = {data_id: upload for data_id, upload in pending.items()
                 if data_id not in resolved and os.path.isfile(upload["path"])}
    if remaining:
        save_private(path, remaining)
        return
    try:
        os.remove(path)
    except OSError:
        pass


def remember_uploaded_images(uploads):
    index = load_json(IMAGE_INDEX, {})
    files, pastes = index.get("files", {}), index.get("staged", {})
    for upload, src in uploads:
        path, entry = upload["path"], {"src": src, "width": upload["width"]}
        if os.path.dirname(path) == ONENOTE_IMG_DIR:
            files[os.path.basename(path)] = entry
        else:
            pastes[path] = entry
    index["files"] = files
    index["staged"] = dict(list((p, e) for p, e in pastes.items() if os.path.isfile(p))[-128:])
    save_private(IMAGE_INDEX, index)


def remember_uploaded_recordings(uploads):
    """An uploaded copy is a new resource under the copy's own ID; the
    original it was copied from keeps its resource and ID."""
    remember_recording_index(
        resources=[(src, {"title": upload["title"], "mime": upload["mime"]}) for upload, src in uploads],
        instances=[(upload["dataId"], src) for upload, src in uploads])


def prune_resource_cache(directory, max_bytes, max_files):
    """Keep a resource cache under its ceilings, oldest first."""
    try:
        entries = []
        for name in os.listdir(directory):
            if name == "index.json":             # bookkeeping, not a cached image
                continue
            path = os.path.join(directory, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, path))
    except OSError:
        return
    entries.sort()
    total = sum(e[1] for e in entries)
    while entries and (len(entries) > max_files or total > max_bytes):
        _, size, path = entries.pop(0)
        try:
            os.remove(path)
            total -= size
        except OSError:
            pass


def cached_image(src, width=0):
    """A page image, fetched through Graph into the cache; returns a file://
    URL, or None when the source is not Graph's resource endpoint (then the
    page shows the image's alt text instead).

    The bytes are kept exactly as Graph served them — the editor caps its own
    display width, and a save may upload these bytes back, so nothing here may
    rescale or re-encode. `width` is only recorded (via the caller) so a save
    can write the same display width back into the page.
    """
    return cached_graph_file(src, image_cache_path(src), MAX_IMAGE, _image_budget,
                           lambda: prune_resource_cache(ONENOTE_IMG_DIR, MAX_CACHE_BYTES, MAX_CACHE_FILES))


def cached_audio(src, title):
    """A recording's playable file, fetched through Graph the first time
    someone plays it (cmd_onenote_recording) or a save copies its bytes.
    Opening or checking a page never fetches a recording."""
    return cached_graph_file(src, recording_cache_path(src, title), MAX_AUDIO, _recording_budget,
                           lambda: prune_resource_cache(ONENOTE_AUDIO_DIR, MAX_AUDIO_CACHE_BYTES, MAX_AUDIO_CACHE_FILES))


def cached_graph_file(src, path, max_bytes, budget, prune):
    """A Graph resource as a private file:// URL, fetched into `path` when it
    is not there yet; None when the source is not Graph's resource endpoint
    or the fetch fails."""
    if not image_allowed(src):
        return None
    try:
        if os.path.getsize(path) > 0:
            return "file://" + path
        os.remove(path)                  # a failed fetch left a stub
    except OSError:
        pass
    data = fetch_page_resource(src, max_bytes, budget)
    if data is None:
        return None
    # Committed whole and private (fileio.write_atomic): a reader never
    # meets half a resource.
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fileio.write_atomic(path, data, mode=0o600)
    prune()
    return "file://" + path


def image_cache_path(src):
    import hashlib
    return os.path.join(ONENOTE_IMG_DIR, hashlib.sha1(src.encode()).hexdigest())


def recording_cache_path(src, title):
    import hashlib
    return os.path.join(ONENOTE_AUDIO_DIR, hashlib.sha256(src.encode()).hexdigest() + audio_suffix(title))


def audio_suffix(title):
    suffix = os.path.splitext(title)[1].lower()
    return suffix if suffix in AUDIO_MIME_BY_SUFFIX else ""


def fetch_page_resource(src, max_bytes, budget):
    """A page's resource, downloaded within `budget` (msgraph.download): the
    bytes, or None when the budget is spent or the download fails.

    Nothing from the document is handed to Qt as an authenticated remote URL.
    """
    if not image_allowed(src):
        return None
    # A resource is a Graph request like any other and is paced like one:
    # forty of them is what a picture-heavy page costs, and that is most of
    # a minute's budget on its own. One that fails leaves the page loading
    # all the same — an image shows its alt text, a recording its
    # unavailable player — and opens the page read-only, so no save writes
    # it back without the picture (Converter.inline, cmd_onenote_update).
    data = None if budget.spent() else msgraph.download(src, max_bytes, budget.until())
    if data is None:
        budget.missed += 1
    else:
        budget.used += 1
    return data


def normalize_note(note):
    """Comparable Markdown, including aliases for pictures already uploaded."""
    def image_ref(url, alt):
        known = known_image(url)
        width = (known or {}).get("width", 0)
        if known and known.get("src"):
            cached = image_cache_path(known["src"])
            if os.path.isfile(cached):
                return "file://" + cached, width
        return url, width

    identity = recording_identity()

    def audio_ref(url, title, identifier=""):
        url, identifier = identity.resolve(url, identifier)
        return onenote_md.audio.markup(url, title, identifier)

    html = onenote_md.markdown_to_onenote_html(note["body"], image_ref, audio_ref)
    body = onenote_md.html_to_markdown("<body>" + html + "</body>", lambda src, width: src,
                                     lambda src, title: src)["body"]
    return {"title": note["title"].strip(), "body": body}


def merge_account():
    """Whose merge journals these are: the app registration and the
    account's stable id (msgraph.account_id)."""
    return msgraph.config()[0] + ":" + msgraph.account_id()


def merge_store(page_id):
    return MergeStore(os.path.join(STATE_DIR, "note-note-merges"),
                      "onenote", merge_account(), page_id,
                      normalize=normalize_note, stale_seconds=120)


def recording_resource(src, title):
    """A page names a recording by its Graph resource; nothing is fetched."""
    return src if image_allowed(src) else None


def restore_list_indents(page_id, source):
    """Graph writes skipped list levels but omits them from its HTML export."""
    if not any(node.tag in onenote_patch.LISTS for node in onenote_patch.walk(onenote_patch.parse(source))):
        return source, ""
    section_id = cached_resource("pages", page_id).get("sectionId")
    if not onenote_web.writable_notebook(notebook_record("sections", section_id)) or not onenote_web.write_granted():
        return source, ""
    _, _, state = open_page_revision(page_id)
    return list_indents.restore(source, blank_lines.Page(state).objects), state["LatestRevisionId"]


def read_list_levels(page_id, source, reuse):
    """`source` with its native list levels restored, and the revision they
    were read from. With `reuse`, the levels the last read restored serve
    while Graph's HTML is the same, so a check of the open page costs
    no revision read. A load and a save read them again."""
    digest, key = fingerprint(source), fingerprint(page_id)
    remembered = load_json(ONENOTE_LEVELS, {})
    last = remembered.get(key) or {}
    if reuse and last.get("graph") == digest:
        return last["html"], last["revision"]
    html, revision = restore_list_indents(page_id, source)
    if revision:
        remembered.pop(key, None)
        remembered[key] = {"graph": digest, "html": html, "revision": revision}
        save_private(ONENOTE_LEVELS, dict(list(remembered.items())[-MAX_REMEMBERED_LEVELS:]))
    return html, revision


def read_page(page_id, check=False):
    """The page as a note, its HTML, and the native revision its list levels
    were read from ("" when none were). Its images are fetched into the
    cache. Its recordings are not: each is named by its Graph resource and
    fetched when someone plays it (cmd_onenote_recording).

    The note is the page as Graph returned it: whether its notebook lets
    this account write is said where the page is answered (shown). `partial`
    is set when a picture or the list levels could not be fetched this
    time: the page then reads as read-only until a read gets them."""
    _image_budget.start()
    ticket = search_ticket(page_id)
    url = page_content_url(page_id) + "?includeIDs=true"
    status, html = graph_raw("GET", url, max_bytes=MAX_PAGE_HTML)
    if status != 200:
        try:
            fail(graph_err(json.loads(html), status))
        except ValueError:
            fail("Graph error %s" % status)
    unread = ""
    try:
        html, revision = read_list_levels(page_id, html, reuse=check)
    except onenote_web.WebError as error:
        # Graph's HTML omits skipped list levels: a save planned against it
        # could flatten them, so the page opens without being editable.
        revision, unread = "", str(error)
    resolve_pending_uploads(page_id, html)
    # Graph's resources are the truth here: no upload alias applies.
    identity = RecordingIdentity()
    result = onenote_md.html_to_markdown(html, cached_image, recording_resource,
        lambda src, local, title, identifier: identity.resolve(local, identifier))
    if any(not recording["local"] for recording in result["recordings"]):
        result["reason"] = "A recording on this page has no OneNote resource, so the page is read-only."
    remember_images(result["images"])
    remember_recordings(result["recordings"])
    remember_search(page_id, html, ticket)
    if unread:
        result["editable"] = False
        result["reason"] = "OneNote did not return this page's list levels (%s), so it is read-only for now." % unread
    result["partial"] = bool(unread) or _image_budget.missed > 0
    return result, html, revision


# ---------------------------------------------------------------- pages kept
#
# A page read from OneNote, or saved to it, is kept on this device, so
# opening it again asks OneNote nothing while OneDrive can vouch that its
# section has not changed since (section_changes.Ledger): that is every
# page of a quiet section, across restarts. A kept page is the account's own
# (msgraph.save_for_session) and is bounded like every cache here.

def kept_page_path(page_id):
    return os.path.join(ONENOTE_PAGES_DIR, fingerprint(page_id) + ".json")


def shown_files(body):
    """The local files a note's pictures are shown from."""
    urls = []

    def image_ref(url, alt):
        urls.append(url)
        return url, 0

    onenote_md.markdown_to_onenote_html(body, image_ref, lambda url, title, identifier="": "")
    return [file_path_of(url) for url in urls if url.startswith("file://")]


def kept_page(page_id):
    """The page as last read from OneNote or saved to it: {"title", "body",
    "editable", "reason", "readAt", "modified"} - when OneNote held it, and
    its listed timestamp then - or None when none is kept that can be shown.
    One whose pictures have left the image cache cannot: the note would show
    them broken, and could not be saved. Nor is one read at a time ahead of
    the clock, which was set back since: nothing says how old it is."""
    entry = msgraph.load_for_session(kept_page_path(page_id), None, MAX_KEPT_PAGE)
    if (not entry or entry.get("page") != page_id
            or not all(isinstance(entry.get(field), str) for field in ("title", "body", "reason", "modified"))
            or type(entry.get("editable")) is not bool
            or not section_changes.is_time(entry.get("readAt"), time.time())):
        return None
    if not all(os.path.isfile(path) for path in shown_files(entry["body"])):
        return None
    # Older conversions folded multiple cell paragraphs into one line.
    # Fetch those tables again before making one an editing baseline.
    if not entry.get("cellBlocks") and ("|---" in entry["body"] or "<table>" in entry["body"]):
        return None
    return entry


def keep_page(page_id, note, read_at):
    """Keep `note` as the page OneNote held at `read_at`: when it was read,
    or when the read a save merged with was made. Keeping a page cannot fail
    the read or the save it follows: a page that could not be kept takes the
    one kept before with it, which is no longer the page."""
    entry = {"page": page_id, "title": note["title"], "body": note["body"], "editable": note["editable"],
             "reason": note.get("reason") or "", "readAt": read_at, "cellBlocks": True,
             "modified": cached_resource("pages", page_id).get("modified", "")}
    path = kept_page_path(page_id)
    try:
        msgraph.save_for_session(path, entry)
        if os.path.getsize(path) > MAX_KEPT_PAGE:
            os.remove(path)              # more than kept_page reads back
        prune_resource_cache(ONENOTE_PAGES_DIR, MAX_KEPT_PAGES_BYTES, MAX_KEPT_PAGES)
    except OSError:
        forget_kept_page(page_id)


def forget_kept_page(page_id):
    try:
        os.remove(kept_page_path(page_id))
    except OSError:
        pass


def keep_read(page_id, remote, read_at):
    """Keep the page just read from OneNote. A partial read is not kept, and
    takes the page kept before with it: that one is no longer known to be
    the page, and showing it again would undo what this read just showed."""
    if remote["partial"]:
        forget_kept_page(page_id)
    else:
        keep_page(page_id, remote, read_at)


def kept_page_standing(page_id, entry):
    """How a kept page stands against the page OneNote holds, without a
    request: True when it is known to be that page, False when it is known
    or likely not to be, None when OneDrive has not been asked lately and a
    look at it would say (follow_changes).

    A page just read is that page. Past that, OneDrive's word on its section
    decides, when anything follows the section. When nothing does, the
    page's listed timestamp is all there is, as it was before pages were
    kept: Graph does not always move it, and the minute's check of the open
    page corrects what it misses (Provider.qml, poll). Where OneDrive
    decides, the timestamp is not asked: this app's own save moves it too,
    and the kept page is that save's note."""
    page = cached_resource("pages", page_id)
    now = time.time()
    if now - entry["readAt"] < RECENT_READ:
        return True
    if not page:
        return False                     # not listed: nothing says it is unchanged
    section_id = page.get("sectionId", "")
    own = followed_in_own_drive(section_id)
    if own is None:
        return entry["modified"] == page.get("modified", "")
    ledger = read_ledger()
    if not ledger.current(now, section_id, own):
        return None
    return ledger.unchanged_since(section_id, entry["readAt"])


def vouched_page(page_id):
    """The kept page, when it is known to be the page OneNote holds; None
    when the page has to be read. A ledger that has not looked lately is
    brought up to now first: that is asked of OneDrive, and spares OneNote
    the page. A look that fails, that OneDrive's own budget puts off, or
    that the ledger could not keep, leaves the page to be read: a page
    opens whatever OneDrive answers."""
    entry = kept_page(page_id)
    if entry is None:
        return None
    standing = kept_page_standing(page_id, entry)
    if standing is None:
        try:
            follow_changes(cached_resource("pages", page_id).get("sectionId", ""))
        except (msgraph.GraphError, ratelimit.Throttled, OSError):
            return None
        standing = kept_page_standing(page_id, entry)
    return entry if standing else None


def shown(page_id, note, source):
    """A page's answer: `note`, as the journal or a check gives it, editable
    as the page `source` reads and as its notebook lets this account."""
    read_only = resource_read_only("pages", page_id)
    return dict(note, markdown=True, editable=source["editable"] and not read_only,
                reason=READ_ONLY_REASON if read_only else source.get("reason") or "")


def recovered_page(page_id, journal):
    """The answer for a page with a draft to recover, or None. Recovery does
    not depend on the account's page service being online."""
    recovered = journal.recover()
    return None if recovered is None else shown(page_id, recovered, {"editable": True})


def cmd_onenote_page(page_id):
    """Open the page: a draft to recover, else the page OneNote holds - the
    kept one when OneDrive vouches for it, read from OneNote otherwise."""
    with merge_store(page_id) as journal:
        recovered = recovered_page(page_id, journal)
        if recovered is not None:
            out(recovered)
            return
        kept = vouched_page(page_id)
        if kept is not None:
            out(shown(page_id, journal.open(kept), kept))
            return
        read_at = time.time()
        remote = read_page(page_id)[0]
        opened = journal.open(remote)
        keep_read(page_id, remote, read_at)
        read_from_onenote(page_id, read_at)
        out(shown(page_id, opened, remote))


def cmd_onenote_page_cached(page_id):
    """Open the page from this device alone, no request: a draft to recover,
    else the kept page, with `current` saying whether it is known to be the
    page OneNote holds. The provider shows it at once and, unless it is
    current, opens the page again through its lane to find out
    (Provider.qml, load). {"miss": true} when no page is kept."""
    with merge_store(page_id) as journal:
        recovered = recovered_page(page_id, journal)
        if recovered is not None:
            out(dict(recovered, current=True))
            return
        kept = kept_page(page_id)
        if kept is None:
            out({"miss": True})
            return
        out(dict(shown(page_id, journal.open(kept), kept), current=kept_page_standing(page_id, kept) is True))


def cmd_onenote_page_check(page_id):
    """Read the open page from OneNote again, as optional work, and answer
    it without a view: the provider compares it with the note on screen. A
    page read moments ago is answered as it was."""
    with msgraph.background_requests(), merge_store(page_id) as journal:
        kept = kept_page(page_id)
        if kept is not None and time.time() - kept["readAt"] < RECENT_READ:
            out(shown(page_id, normalize_note(kept), kept))
            return
        read_at = time.time()
        remote = read_page(page_id, check=True)[0]
        journal.check_remote(remote)
        keep_read(page_id, remote, read_at)
        read_from_onenote(page_id, read_at)
        out(shown(page_id, normalize_note(remote), remote))


def cmd_onenote_recording(src, title):
    """One recording's playable file, fetched when the user plays it."""
    if not image_allowed(src):
        fail("This recording is not a OneNote attachment")
    _recording_budget.start()
    url = cached_audio(src, title)
    if not url:
        fail("The recording could not be downloaded. Press Play to try again")
    out({"url": url})


MIME_BY_SUFFIX = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                  ".gif": "image/gif", ".bmp": "image/bmp", ".tif": "image/tiff", ".tiff": "image/tiff"}
AUDIO_MIME_BY_SUFFIX = {".3gp": "video/3gpp", ".3gpp": "video/3gpp", ".m4a": "audio/mp4",
                        ".mp3": "audio/mpeg", ".mp4": "audio/mp4", ".wav": "audio/wav",
                        ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
                        ".aac": "audio/aac", ".amr": "audio/amr", ".wma": "audio/x-ms-wma",
                        ".flac": "audio/flac", ".webm": "audio/webm"}


def uploadable(path):
    """May a save send the file at `path` to OneNote? Only one this app put
    there itself: a picture or recording cached from OneNote, or a paste the
    host staged. A note names its media by file:// URL, and the note's text
    comes from the page, so the page could otherwise name any file of the
    user's (docs/security.md)."""
    folder = os.path.dirname(os.path.abspath(path))
    return folder in {os.path.abspath(directory) for directory in (ONENOTE_IMG_DIR, ONENOTE_AUDIO_DIR, PASTE_DIR)}


class Uploads:
    """The media a save has to carry, and the rules about how much.

    Existing media use their resource identity during planning. Only media
    mentioned by a command are materialized as upload parts. Graph's 4 MB
    limit includes those bytes, so both the count and total size are bounded.
    """

    def __init__(self, recordings=()):
        self.parts = []          # [(part name, mime, bytes)]
        self.staged = {}         # part name -> local file and durable data-id
        self.bytes = 0
        self.error = ""
        self.image_paths = {}
        self.recordings = {item["src"]: item for item in recordings}
        self.recording_instances = {item["id"]: item for item in recordings if item.get("id")}
        self.audio_paths = {item["src"]: item["local"] for item in recordings}

    def ref(self, url, alt):
        """(src for the <img>, width) — the resolver onenote_md renders with."""
        known = known_image(url)
        if known:
            self.image_paths[known.get("src", "")] = url
            return known.get("src", ""), known.get("width", 0)
        if url.startswith(("https://", "http://")):
            return url, 0                       # a public image OneNote fetches itself
        if not url.startswith("file://"):
            return "", 0
        path = file_path_of(url)
        mime = MIME_BY_SUFFIX.get(os.path.splitext(path)[1].lower())
        if not mime:
            self.error = self.error or "only PNG, JPEG, GIF, BMP and TIFF images can be saved to OneNote"
            return "", 0
        return self.part(path, mime, 0)

    def audio_ref(self, url, title, identifier=""):
        """Resolve a recording token, named by its Graph resource, to
        OneNote's attachment object."""
        recording = self.recording_instances.get(identifier)
        if recording is None and not identifier:
            recording = self.recordings.get(url)
        known = known_recording(url)
        mime = (recording or known or {}).get("mime", "") or AUDIO_MIME_BY_SUFFIX.get(
            os.path.splitext(title)[1].lower())
        if not mime or not re.fullmatch(r"audio/[a-z0-9.+-]+|video/3gpp", mime):
            self.error = self.error or "this recording's audio format cannot be saved to OneNote"
            return ""
        if recording:
            source = recording["src"]
            self.audio_paths[source] = url
        else:
            source = self.recording_part(url, mime, title, identifier)
            if not source:
                return ""
        identity = ' data-id="%s"' % _html.escape(identifier, quote=True) if identifier else ""
        return '<object data="%s" data-attachment="%s" type="%s"%s></object>' % (
            _html.escape(source, quote=True), _html.escape(title, quote=True), _html.escape(mime, quote=True), identity)

    def recording_part(self, src, mime, title, data_id):
        """Upload a recording again with the bytes of its Graph resource: from
        the cache when it was played, otherwise fetched now. The resource
        comes from the note, and a paste can name any URL, so nothing but
        Graph's resource endpoint is read; never a local file."""
        if not image_allowed(src):
            self.error = self.error or "a recording that did not come from OneNote cannot be saved"
            return ""
        local = cached_audio(src, title)
        if not local:
            self.error = self.error or "a recording could not be downloaded from OneNote to save its copy"
            return ""
        return self.part(file_path_of(local), mime, 0, kind="audio", title=title, source_url=src, data_id=data_id)[0]

    def part(self, path, mime, width, kind="image", title="", source_url="", data_id=""):
        label = "recording" if kind == "audio" else "image"
        if len(self.parts) >= MAX_UPLOAD_PARTS:
            self.error = self.error or "only %d media files can go up in one save" % MAX_UPLOAD_PARTS
            return "", 0
        if not uploadable(path):
            self.error = self.error or "this %s was not pasted here or loaded from OneNote, so it cannot be saved to OneNote" % label
            return "", 0
        try:
            with readfile.open_regular(path) as handle:
                data = readfile.read_bytes(handle, MAX_UPLOAD + 1, time.monotonic() + readfile.DEADLINE)
        except OSError:
            data = b""
        if not data:
            self.error = self.error or "a %s could not be read from disk — open the page again before saving" % label
            return "", 0
        if len(data) > MAX_UPLOAD:
            self.error = self.error or "a %s is larger than %d MB" % (label, MAX_UPLOAD // (1024 * 1024))
            return "", 0
        if self.bytes + len(data) > MAX_UPLOAD_TOTAL:
            self.error = self.error or "the media in this save is larger than Graph accepts at once"
            return "", 0
        name = "nn-%s-%d" % (kind, len(self.parts) + 1)
        self.parts.append((name, mime, data))
        self.staged[name] = {"path": path, "width": width, "kind": kind, "title": title,
                             "mime": mime, "dataId": data_id or "nn-upload-" + uuid.uuid4().hex}
        self.bytes += len(data)
        paths = self.audio_paths if kind == "audio" else self.image_paths
        paths["name:" + name] = source_url or "file://" + path
        return "name:" + name, width

    def materialize(self, commands):
        """Only media included in a command need bytes rather than URLs.

        Independently targeted media stay in place when neighbouring text
        changes. Replacing an inline carrier needs the embedded bytes again.
        """
        return [dict(command, content=self.render_uploads(command["content"])) for command in commands]

    def render_uploads(self, source):
        """Materialize media and label upload parts in a presentation fragment."""
        content = onenote_patch.parse(source)
        for node in onenote_patch.walk(content):
            if node.tag == "img":
                self.materialize_image(node)
                self.label_upload(node, "src")
            elif node.tag == "object":
                self.materialize_recording(node)
                self.label_upload(node, "data")
        return onenote_patch.serialize(content)

    def materialize_image(self, node):
        source = node.attrs.get("src", "")
        local = self.image_paths.get(source)
        if local and not source.startswith("name:"):
            path = file_path_of(local)
            mime = MIME_BY_SUFFIX.get(os.path.splitext(path)[1].lower(), "image/png")
            width = int(float(node.attrs.get("width", "0") or 0))
            node.attrs["src"] = self.part(path, mime, width)[0]

    def materialize_recording(self, node):
        source = node.attrs.get("data", "")
        local = self.audio_paths.get(source)
        if local and not source.startswith("name:"):
            node.attrs["data"] = self.recording_part(local, node.attrs.get("type", ""),
                                                     node.attrs.get("data-attachment", ""),
                                                     node.attrs.get("data-id", ""))

    def label_upload(self, node, attribute):
        if node.attrs.get(attribute, "").startswith("name:"):
            upload = self.staged.get(node.attrs[attribute][5:])
            if upload:
                node.attrs["data-id"] = upload["dataId"]


def multipart(commands, parts):
    """The Commands part plus one part per media file, as Graph requires."""
    boundary = "NoteNotePart" + uuid.uuid4().hex
    body = [("--%s\r\nContent-Disposition: form-data; name=\"Commands\"\r\n"
             "Content-Type: application/json\r\n\r\n%s\r\n" % (boundary, json.dumps(commands))).encode()]
    for name, mime, data in parts:
        body.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n"
                     "Content-Type: %s\r\n\r\n" % (boundary, name, mime)).encode())
        body.append(data + b"\r\n")
    body.append(("--%s--\r\n" % boundary).encode())
    return "multipart/form-data; boundary=" + boundary, b"".join(body)


def patch_page(url, commands, parts):
    # An uncertain insert or upload must not be repeated: the first request
    # may already have added the item. Replacements can retry through a new
    # fetch and merge; they never append another copy to the same anchor.
    if parts:
        content_type, body = multipart(commands, parts)
    else:
        content_type, body = "application/json", json.dumps(commands).encode()
    repeatable = not parts and all(command["action"] == "replace" and not command["target"].startswith("table:")
                                   for command in commands)
    policy = msgraph.RetryPolicy.RESTART if repeatable else msgraph.RetryPolicy.NEVER
    return graph_raw("PATCH", url, body, content_type, max_bytes=MAX_PAGE_HTML, retry_policy=policy)


def remove_blank_lines(page_id, runs):
    """Graph has no target for a blank line between two blocks. OneNote's
    web revision service removes it, on the same terms as page order
    (docs/onenote-blank-lines.md)."""
    section_id = cached_resource("pages", page_id).get("sectionId")
    require_revision_access("sections", section_id,
                            "OneNote's API cannot remove blank lines between paragraphs in this notebook; "
                            "remove them in OneNote — your draft was kept",
                            "Sign in to OneNote again to let Note Note remove blank lines — your draft was kept")
    try:
        blank_lines.remove(*open_page_revision(page_id), runs)
    except onenote_web.WebError as error:
        fail("Could not remove the blank lines: %s — your draft was kept" % error)


def write_lists(page_id, current, desired, expected_revision=""):
    """One native revision for list changes, followed by a verified read."""
    section_id = cached_resource("pages", page_id).get("sectionId")
    require_revision_access("sections", section_id,
                            "This notebook does not expose native list editing — your draft was kept",
                            "Sign in to OneNote again to allow native list editing — your draft was kept")
    try:
        session, cell, state = open_page_revision(page_id)
        if expected_revision and state["LatestRevisionId"] != expected_revision:
            raise onenote_web.WebError("The page changed while planning its list save; reload the note")
        page = list_edits.ListPage(state)
        status, fresh = graph_raw("GET", page_content_url(page_id) + "?includeIDs=true", max_bytes=MAX_PAGE_HTML)
        if status != 200:
            raise onenote_web.WebError("OneNote did not return the page before its list save")
        fresh = list_indents.restore(fresh, page.objects)
        if onenote_patch.serialize(onenote_patch.parse(fresh), True) != onenote_patch.serialize(onenote_patch.parse(current), True):
            raise onenote_web.WebError("The page changed while planning its list save; reload the note")
        updates = list_edits.plan(current, desired, page)
        session.write(cell, state, updates)
        written = list_edits.ListPage(session.read(cell))
        for obj in updates:
            if not list_edits.confirmed(obj, written.objects.get(obj["ObjectId"], {})):
                raise onenote_web.WebError("OneNote did not confirm the list changes; reload the note")
        status, source = graph_raw("GET", page_content_url(page_id) + "?includeIDs=true", max_bytes=MAX_PAGE_HTML)
        if status != 200:
            raise onenote_web.WebError("OneNote did not return the saved lists; reload the note")
        return list_indents.restore(source, written.objects)
    except onenote_web.WebError as error:
        fail("Could not save the lists: %s — your draft was kept" % error)


def write_body(page_id, note, remote, current, revision, journal, confirmation):
    """Write the body of a merge planned against the exact HTML fetched by
    this save, whose list levels were read from the native `revision`.
    Returns a confirmation request before replacing a table with nested
    targets, or None once OneNote has accepted the write.

    List structure Graph cannot move is written natively first (Plan.native);
    the rest is planned again against the page that leaves.
    """
    if note["body"] == normalize_note(remote)["body"]:
        remember_search(page_id, current, saved=True)
        return
    _recording_budget.start()            # the copies this save fetches
    uploads = Uploads(recordings=remote.get("recordings", []))
    runs = onenote_md.markdown_to_runs(note["body"], uploads.ref, uploads.audio_ref)
    if uploads.error:
        fail(uploads.error)
    desired = "".join(run["html"] for run in runs)
    image_paths = {item["src"]: item.get("local") for item in remote.get("images", [])}
    image_paths.update(uploads.image_paths)

    def audio_identity(src, local, title, identifier):
        recording = uploads.recordings.get(src)
        return local, identifier or (recording or {}).get("id", "")

    def as_note(source):
        return onenote_md.html_to_markdown(source, lambda src, width: image_paths.get(src),
                                           lambda src, title: uploads.audio_paths.get(src), audio_identity)

    def project(element):
        normalized = normalize_note(as_note(onenote_patch.serialize(element, keep_ids=True)))
        return onenote_md.markdown_to_onenote_html(normalized["body"], uploads.ref, uploads.audio_ref)

    def plan_against(page):
        try:
            planned = onenote_patch.plan(page, desired, project=project)
        except (onenote_patch.UnsupportedEdit, onenote_patch.InvalidPlan) as error:
            fail(str(error) + " — your draft was kept")
        simulated = as_note(planned.simulated)
        if not simulated["editable"] or normalize_note(simulated)["body"] != note["body"]:
            fail("the proposed update could not preserve this page's content — your draft was kept")
        return planned

    def confirm_tables(plan, source):
        if not plan.rebuilt_tables:
            return None
        # A confirmation is good only for this exact source and requested
        # result. Another client's edit or another keystroke invalidates it.
        token = fingerprint([page_id, source, note, plan.rebuilt_tables])
        if confirmation != token:
            count = len(plan.rebuilt_tables)
            action = "Replace table" if count == 1 else "Replace %d tables" % count
            message = ("Saving this edit replaces the whole table." if count == 1
                       else "Saving this edit replaces %d whole tables." % count)
            message += (" OneNote may assign new IDs and duplicate edits from other devices. "
                        "Sync them first. Cancel keeps your draft.")
            return {"error": "Confirm the table update to save this draft.",
                    "confirmation": {"token": token, "action": action, "message": message}}
        # Keep the latest pre-replacement HTML, including formatting absent
        # from the Markdown snapshots in the merge journal.
        save_private(journal.directory / "before-table.json", {"html": source, "note": note})
        return None

    planned = plan_against(current)
    pending = confirm_tables(planned, current)
    if pending:
        return pending
    if planned.native is not None:
        expected = normalize_note(as_note(planned.native))["body"]
        current = write_lists(page_id, current, planned.native, revision)
        returned = as_note(current)
        if not returned["editable"] or normalize_note(returned)["body"] != expected:
            fail("OneNote did not return the requested list layout — your draft was kept")
        planned = plan_against(current)
        if planned.native is not None:
            fail("OneNote did not return the requested list layout — your draft was kept")
        pending = confirm_tables(planned, current)
        if pending:
            return pending
    commands = uploads.materialize(planned.commands)
    if uploads.error:
        fail(uploads.error)
    if planned.blank_lines:
        # First: Graph commands never target blank lines, so their
        # targets survive this, and the next save plans without them.
        remove_blank_lines(page_id, planned.blank_lines)
    if commands:
        if uploads.staged:
            remember_pending_uploads(page_id, uploads.staged)
        status, res = patch_page(page_content_url(page_id), commands, uploads.parts)
        if status not in (200, 204):
            try:
                fail(graph_err(json.loads(res), status))
            except ValueError:
                fail("Graph error %s" % status)
    if planned.rebuilt_tables:
        # A Graph read can still serve the previous revision. The journal
        # blocks replay of this replacement while the new revision arrives.
        journal.awaiting_verification(dict(note, title=remote["title"]))
        returned, source, _ = read_page(page_id)
        journal.check_remote(returned)
        expected_tables = onenote_patch.table_shapes(onenote_patch.parse(planned.simulated))
        actual_tables = onenote_patch.table_shapes(onenote_patch.parse(source))
        if (not returned["editable"] or actual_tables != expected_tables
                or normalize_note(returned)["body"] != note["body"]):
            fail("OneNote did not return the requested table contents — your draft and the original page were kept")
        remember_search(page_id, source, saved=True)
    else:
        remember_search(page_id, planned.simulated, saved=True)


def write_title(page_id, title):
    """Replace the page's title: "" once saved, else what went wrong. Some
    older pages reject title writes."""
    ops = [{"target": "title", "action": "replace", "content": _html.escape(title)}]
    status, res = graph_raw("PATCH", page_content_url(page_id), json.dumps(ops).encode(), "application/json",
                            max_bytes=MAX_PAGE_HTML, retry_policy=msgraph.RetryPolicy.NEVER)
    if status in (200, 204):
        return ""
    try:
        return "title not saved: " + graph_err(json.loads(res), status)
    except ValueError:
        return "title not saved (Graph error %s)" % status


def refuse_unkept_formatting(payload):
    """A save that OneNote would flatten is refused before it is staged: the
    merge store normalises a staged draft, so a check after staging could
    never see the loss. The draft stays with the editor, unsaved."""
    lost = onenote_md.unkept_formatting(payload["body"])
    if lost:
        fail("this page cannot keep %s; take it out to save — your draft was kept"
             % " or ".join(lost))


def cmd_onenote_stage(page_id, path):
    """Keep the editor's text on this device, as the draft the next `update`
    writes to the page: no request, so it is kept whatever OneNote's budget,
    waiting only for a save of the same page that is being written, and a
    restart recovers it (cmd_onenote_page). It is the only
    command that stages a draft, so a later `update` can only ever write the
    newest text the editor handed over."""
    require_writable("pages", page_id)
    payload = read_payload(path)
    if not isinstance(payload, dict):
        fail("cannot read payload")
    # An empty string clears the field. An omitted field is never an edit.
    if not isinstance(payload.get("title"), str) or not isinstance(payload.get("body"), str):
        fail("the draft must include both title and body")
    refuse_unkept_formatting(payload)
    with merge_store(page_id) as journal:
        journal.stage(payload.get("view", ""), payload)
    out({"ok": True})


def next_save_after():
    """Seconds the next save should wait after this one, for every budget
    this save spent from to last (ratelimit.spacing): 0 while there is
    plenty. The provider holds its next save that long (Provider.qml). A
    save costs what this one asked of each budget, less the pictures and
    recordings it fetched: the next save finds those cached."""
    fetched = {msgraph.settings.rate_key: _image_budget.used + _recording_budget.used}
    return max(ratelimit.spacing(key, windows, ratelimit.spent(key) - fetched.get(key, 0))
               for key, windows in budgets())


def cmd_onenote_update(page_id, path):
    """Write the staged draft to the page (cmd_onenote_stage)."""
    require_writable("pages", page_id)
    payload = read_payload(path)
    if not isinstance(payload, dict):
        fail("cannot read payload")
    with merge_store(page_id) as journal:
        local = journal.staged()
        if local is None:
            # An earlier save started before this draft was staged and wrote
            # it. The page holds that save's merge, which the editor has not
            # seen: `merged` has the host show it.
            out(dict(journal.committed(payload.get("view", "")), ok=True, merged=True,
                     nextSaveAfter=next_save_after()))
            return
        read_at = time.time()
        remote, current, revision = read_page(page_id)
        if not remote["editable"]:
            fail(remote.get("reason") or "this page now contains content that cannot be saved safely — your draft was kept")
        merged = journal.prepare(remote, payload.get("resolution"))
        if merged["conflict"]:
            out({"error": "This note changed elsewhere. Review the conflicting changes.",
                 "conflict": merged["conflict"]})
            return
        note = merged["note"]
        if normalize_note(note) != note:
            fail("the merged formatting needs review before saving — your draft was kept")
        retitled = note["title"] != remote["title"]
        warning = ""
        # The kept page is the page from before this save, and OneDrive's
        # report of the write will not say so (writing): it goes before the
        # first write, and the saved note is kept once the save is whole.
        forget_kept_page(page_id)
        with writing(cached_resource("pages", page_id).get("sectionId", "")):
            pending = write_body(page_id, note, remote, current, revision, journal, payload.get("confirmation"))
            if pending:
                out(pending)
                return
            if retitled:
                # The body is on the page. Record that before the title
                # request, which can fail or be throttled into a rerun of
                # this job: the title's intent stays staged, and the rerun
                # merges against the body this save wrote instead of
                # inserting it again, behind the journal's guard against a
                # read that predates this write.
                journal.commit(dict(note, title=remote["title"]), accepted_fields=("body",))
                warning = write_title(page_id, note["title"])
        if warning:
            # Some older pages refuse every title write
            # (docs/engine-notes.md): the body is saved, and the page keeps
            # its own title. The draft gives the title up, so the page opens
            # as OneNote has it, and a title typed again is asked for again.
            saved = journal.withdraw()
            keep_page(page_id, dict(saved, editable=True), read_at)
            out(dict(saved, ok=True, merged=True, warning=warning, nextSaveAfter=next_save_after()))
            return
        if retitled:
            remember_title(page_id, note["title"])
        saved = journal.commit(note)
        keep_page(page_id, dict(saved, editable=True), read_at)
        out(dict(saved, ok=True, merged=local != snapshot(saved), nextSaveAfter=next_save_after()))


def remember_title(page_id, title):
    """A page's new title in the cached listing, as create and delete keep
    the pages there, so a listing read from the cache shows the title the
    page has now. No listing is invalidated for it: a title is saved as it
    is typed, and each invalidation would start a notebook discovery under
    way over. A listing step that read the page before the title was
    written may still store the old one, until the section is listed again."""
    with listing_lock():
        cache = load_listing(None)
        if not cache:
            return
        listed = [page for page in cache.get("pages", []) if page.get("id") == page_id]
        for page in listed:
            page["title"] = title
        if listed:
            save_listing(cache)


def cmd_onenote_create(section_id, path):
    require_writable("sections", section_id)
    # Resolve the recovery identity before making a page. A failed profile
    # read must not leave a newly created page behind an apparent failure.
    merge_account()
    payload = read_payload(path) or {}
    # A page is made empty, and what is typed into it is saved by `update`
    # (Provider.qml, finishCreation): a body here would be written nowhere.
    if payload.get("body"):
        fail("a page is created empty; its text is saved once it exists")
    title = _html.escape(payload.get("title", "") or "")
    html = "<!DOCTYPE html><html><head><title>%s</title></head><body><div><p></p></div></body></html>" % title
    # A 502 or a 504 is the gateway losing the answer to a page Graph may
    # already have made; re-running would leave the user with two or three.
    section = cached_resource("sections", section_id)
    endpoint = notebook_inventory.graph_url(section.get("pagesUrl")) or resource_url("sections", section_id) + "/pages"
    with writing(section_id):
        status, res = graph_raw("POST", endpoint, html.encode(), "application/xhtml+xml",
                                max_bytes=MAX_PAGE_HTML, retry_policy=msgraph.RetryPolicy.NEVER)
    if status not in (200, 201):
        try:
            fail(graph_err(json.loads(res), status))
        except ValueError:
            fail("Graph error %s" % status)
    pg = json.loads(res)
    # Graph adds a created page at the end of its section as a top-level
    # page, and its answer carries no pagelevel data to say so. Without the
    # level the section's page ordering would stay off until a relisting.
    page = dict(page_record(pg, dict(section, id=section_id)), level=0)
    # A new page goes to the end of its section, which is where OneNote itself
    # puts one and so where the next listing will show it. (It used to go to
    # the front, which was right while the list was newest-first.)
    with listing_lock():
        c = load_listing({"sections": [], "pages": []})
        kept = [p for p in c.get("pages", []) if p["id"] != page["id"]]
        last = max([i for i, p in enumerate(kept) if p.get("sectionId") == section_id],
                   default=len(kept) - 1)
        kept.insert(last + 1, page)
        c["pages"] = kept
        invalidate_page_lists(c, section_id)
        save_listing(c)
    try:
        index = content_index()
        index.sync([page], replace=False)
        index.record(page["id"], search_index.searchable_text(html), saved=True)
    except (OSError, ValueError):
        pass
    with merge_store(page["id"]) as journal:
        note = journal.open({"title": page["title"], "body": ""})
    keep_page(page["id"], dict(note, editable=True), time.time())
    out({"ok": True, "page": page, "note": note, "pageListSerial": c["pageListSerial"]})


def cmd_onenote_create_section(holder_id, path):
    """A section in a notebook, or in a section group of one: Graph makes a
    group's sections at the group's own endpoint."""
    group = cached_resource("sectionGroups", holder_id)
    if not group and not cached_resource("notebooks", holder_id):
        fail(HOLDER_NOT_LISTED)
    notebook_id = group["notebookId"] if group else holder_id
    require_writable("notebooks", notebook_id)
    payload = read_payload(path) or {}
    name = (payload.get("name") or "").strip()
    if not name:
        fail("a section needs a name")
    holder = resource_url("sectionGroups" if group else "notebooks", holder_id)
    # Not repeatable either, for the same reason a page create is not.
    status, res = graph("POST", holder + "/sections", {"displayName": name[:50]},
                        retry_policy=msgraph.RetryPolicy.NEVER)
    if status not in (200, 201) or "id" not in res:
        fail(graph_err(res, status))
    notebook = cached_resource("notebooks", notebook_id)
    section = notebook_inventory.section_record(res, {"id": notebook_id, "displayName": notebook.get("name", "")},
                                                group.get("id", ""))
    section["name"] = res.get("displayName", name)
    with listing_lock():
        c = load_listing()
        if c:
            for sct in c.get("sections", []):
                if sct.get("notebookId") == notebook_id:
                    section["notebook"] = sct.get("notebook", "")
                    break
            c["sections"] = c.get("sections", []) + [section]
            invalidate_page_lists(c)
            save_listing(c)
    out({"ok": True, "section": section, "pageListSerial": (c or {}).get("pageListSerial", 0)})


def cmd_onenote_create_section_group(notebook_id, path):
    """A section group directly in a notebook: the one level of groups the
    app makes (Provider.qml, notebookMenu)."""
    require_writable("notebooks", notebook_id)
    payload = read_payload(path) or {}
    name = (payload.get("name") or "").strip()
    if not name:
        fail("a section group needs a name")
    # Not repeatable either, for the same reason a page create is not.
    status, res = graph("POST", resource_url("notebooks", notebook_id) + "/sectionGroups",
                        {"displayName": name[:50]}, retry_policy=msgraph.RetryPolicy.NEVER)
    if status not in (200, 201) or "id" not in res:
        fail(graph_err(res, status))
    notebook = cached_resource("notebooks", notebook_id)
    group = notebook_inventory.group_record(res, {"id": notebook_id, "displayName": notebook.get("name", "")}, "")
    group["name"] = res.get("displayName", name)
    with listing_lock():
        c = load_listing()
        if c:
            c["sectionGroups"] = c.get("sectionGroups", []) + [group]
            invalidate_page_lists(c)
            save_listing(c)
    out({"ok": True, "group": group, "pageListSerial": (c or {}).get("pageListSerial", 0)})


# A section of a personal notebook is a .one file in its owner's OneDrive,
# and OneNote names the section after its file. Graph's OneNote API can
# neither rename nor delete a section, so these do it to the file, as
# OneDrive does: the section is renamed in every OneNote app, or goes to the
# recycle bin. Offered on the terms page ordering is (Provider.qml).
SECTION_FILE_UNAVAILABLE = "Sections can be renamed and deleted only in personal notebooks you can edit"
SECTION_FILE_NOT_GRANTED = "Sign in to OneNote again to let Note Note rename and delete sections"
# The saved listing is the only record of a section's notebook and of what
# this account may do there, so a section it does not hold — a listing not
# read, or another account's — is unknown, not gone: only Graph can say it is
# gone (onenote_web.SectionGone), and nothing is changed until it is known.
SECTION_NOT_LISTED = "This section is not in the list Note Note last read from OneNote; refresh the list and try again"
# What OneNote refuses in a section name.
SECTION_NAME_REFUSED = '\\/*?"|<>:%#'
# A section group of a personal notebook is the folder in its owner's
# OneDrive that holds its sections' files and its groups' folders, and
# OneNote names the group after the folder: renaming the folder renames the
# group, and deleting it sends the group, with everything in it, to the
# recycle bin. Offered on the sections' terms.
GROUP_FOLDER_UNAVAILABLE = "Section groups can be renamed and deleted only in personal notebooks you can edit"
GROUP_NOT_LISTED = "This section group is not in the list Note Note last read from OneNote; refresh the list and try again"
# A section is made in a notebook or a group the saved listing holds: an id
# it does not hold could be either, and Graph's answer to a section asked of
# the wrong kind of holder says nothing a user can act on.
HOLDER_NOT_LISTED = "This notebook or section group is not in the list Note Note last read from OneNote; refresh the list and try again"


def take_sections(c, section_ids):
    """Takes the sections off the cached listing `c`, with their pages and
    their listing state; returns the page IDs."""
    pages = [p["id"] for p in c.get("pages", []) if p.get("sectionId") in section_ids]
    c["sections"] = [sct for sct in c.get("sections", []) if sct.get("id") not in section_ids]
    c["pages"] = [p for p in c.get("pages", []) if p.get("sectionId") not in section_ids]
    for section_id in section_ids:
        c.get("sectionPages", {}).pop(section_id, None)
        c.get("sectionProgress", {}).pop(section_id, None)
    invalidate_page_lists(c)
    return pages


def discard_pages(pages):
    """Takes pages that are gone out of the search index and off this
    device, and their merge journals with them."""
    for page_id in pages:
        try:
            content_index().remove(page_id)
        except (OSError, ValueError):
            pass
        forget_kept_page(page_id)
        with merge_store(page_id) as journal:
            journal.discard()


def forget_section(section_id):
    """Takes a section that is gone off the cached listing, with its pages,
    their search entries and their merge journals. Returns the page IDs and
    the listing's new serial."""
    with listing_lock():
        c = load_listing({"sections": [], "pages": []})
        pages = take_sections(c, {section_id})
        save_listing(c)
    discard_pages(pages)
    return pages, c["pageListSerial"]


def groups_within(groups, group_id):
    """The IDs of the group and of every group in it, at any depth."""
    within = {group_id}
    holders = [group_id]
    while holders:
        holder = holders.pop()
        for group in groups:
            if group.get("parentGroupId") == holder and group["id"] not in within:
                within.add(group["id"])
                holders.append(group["id"])
    return within


def forget_group(group_id):
    """Takes a section group that is gone off the cached listing, with the
    groups and sections in it and their pages, as forget_section does.
    Returns the page IDs and the listing's new serial."""
    with listing_lock():
        c = load_listing({"sectionGroups": [], "sections": [], "pages": []})
        within = groups_within(c.get("sectionGroups", []), group_id)
        sections = {sct["id"] for sct in c.get("sections", []) if sct.get("parentGroupId") in within}
        pages = take_sections(c, sections)
        c["sectionGroups"] = [group for group in c.get("sectionGroups", []) if group["id"] not in within]
        save_listing(c)
    discard_pages(pages)
    return pages, c["pageListSerial"]


def answer_group_gone(group_id):
    """A section group whose folder Graph no longer finds: deleted or moved
    since the list on screen was made, and the list learns it now."""
    pages, serial = forget_group(group_id)
    out({"error": "This section group is no longer in OneDrive, so it was taken off the list",
         "gone": True, "pages": pages, "pageListSerial": serial})


def answer_section_gone(section_id):
    """A section whose file Graph no longer finds (onenote_web.SectionGone):
    deleted or moved elsewhere since the list on screen was made, and the
    list learns it now."""
    pages, serial = forget_section(section_id)
    out({"error": "This section is no longer in OneDrive, so it was taken off the list",
         "gone": True, "pages": pages, "pageListSerial": serial})


def requested_name(path, noun):
    """The name a rename asks for (the payload at `path`), as OneDrive takes
    it: trimmed to its 50 characters, and refused where it holds a character
    OneNote refuses in a name. A `noun` - section or section group - names
    what is renamed in the refusal."""
    name = ((read_payload(path) or {}).get("name") or "").strip()[:50].strip()
    if not name:
        fail("a %s needs a name" % noun)
    if any(character in SECTION_NAME_REFUSED for character in name):
        fail("A %s name cannot contain any of %s" % (noun, " ".join(SECTION_NAME_REFUSED)))
    return name


def cmd_onenote_rename_section(section_id, path):
    name = requested_name(path, "section")
    section = cached_resource("sections", section_id)
    if not section:
        fail(SECTION_NOT_LISTED)
    require_revision_access("sections", section_id, SECTION_FILE_UNAVAILABLE, SECTION_FILE_NOT_GRANTED)
    try:
        item = onenote_web.section_item(section, graph)
    except onenote_web.SectionGone:
        answer_section_gone(section_id)
        return
    except onenote_web.WebError as error:
        fail(str(error))
    with writing(section_id):
        status, res = graph("PATCH", item, {"name": name + ".one"}, retry_policy=msgraph.RetryPolicy.NEVER)
    if status == 409:
        fail("This notebook already has a section called “%s”" % name)
    if status != 200:
        fail(graph_err(res, status))
    with listing_lock():
        c = load_listing()
        if c:
            for sct in c.get("sections", []):
                if sct.get("id") == section_id:
                    sct["name"] = name
            invalidate_page_lists(c)
            save_listing(c)
    out({"ok": True, "name": name, "pageListSerial": (c or {}).get("pageListSerial", 0)})


def cmd_onenote_delete_section(section_id):
    section = cached_resource("sections", section_id)
    if not section:
        fail(SECTION_NOT_LISTED)
    require_revision_access("sections", section_id, SECTION_FILE_UNAVAILABLE, SECTION_FILE_NOT_GRANTED)
    # A section whose file is already gone from OneDrive is deleted all the
    # same.
    try:
        item = onenote_web.section_item(section, graph)
    except onenote_web.SectionGone:
        item = None
    except onenote_web.WebError as error:
        fail(str(error))
    if item:
        status, res = graph_raw("DELETE", item, max_bytes=MAX_PAGE_HTML)
        if status not in (204, 200, 404):
            try:
                fail(graph_err(json.loads(res), status))
            except ValueError:
                fail("Graph error %s" % status)
    pages, serial = forget_section(section_id)
    out({"ok": True, "pages": pages, "pageListSerial": serial})


def cmd_onenote_rename_group(group_id, path):
    name = requested_name(path, "section group")
    group = cached_resource("sectionGroups", group_id)
    if not group:
        fail(GROUP_NOT_LISTED)
    require_revision_access("sectionGroups", group_id, GROUP_FOLDER_UNAVAILABLE, SECTION_FILE_NOT_GRANTED)
    try:
        item = onenote_web.group_item(group, graph)
    except onenote_web.SectionGone:
        answer_group_gone(group_id)
        return
    except onenote_web.WebError as error:
        fail(str(error))
    status, res = graph("PATCH", item, {"name": name}, retry_policy=msgraph.RetryPolicy.NEVER)
    if status == 409:
        fail("This notebook already has a section group called “%s”" % name)
    if status != 200:
        fail(graph_err(res, status))
    with listing_lock():
        c = load_listing()
        if c:
            for other in c.get("sectionGroups", []):
                if other.get("id") == group_id:
                    other["name"] = name
            invalidate_page_lists(c)
            save_listing(c)
    out({"ok": True, "name": name, "pageListSerial": (c or {}).get("pageListSerial", 0)})


def cmd_onenote_delete_group(group_id):
    group = cached_resource("sectionGroups", group_id)
    if not group:
        fail(GROUP_NOT_LISTED)
    require_revision_access("sectionGroups", group_id, GROUP_FOLDER_UNAVAILABLE, SECTION_FILE_NOT_GRANTED)
    # A group whose folder is already gone from OneDrive is deleted all the
    # same.
    try:
        item = onenote_web.group_item(group, graph)
    except onenote_web.SectionGone:
        item = None
    except onenote_web.WebError as error:
        fail(str(error))
    if item:
        status, res = graph_raw("DELETE", item, max_bytes=MAX_PAGE_HTML)
        if status not in (204, 200, 404):
            try:
                fail(graph_err(json.loads(res), status))
            except ValueError:
                fail("Graph error %s" % status)
    pages, serial = forget_group(group_id)
    out({"ok": True, "pages": pages, "pageListSerial": serial})


def cmd_onenote_delete(page_id):
    require_writable("pages", page_id)
    with merge_store(page_id) as journal:
        with writing(cached_resource("pages", page_id).get("sectionId", "")):
            status, res = graph_raw("DELETE", resource_url("pages", page_id), max_bytes=MAX_PAGE_HTML)
        if status not in (204, 200, 404):
            try:
                fail(graph_err(json.loads(res), status))
            except ValueError:
                fail("Graph error %s" % status)
        with listing_lock():
            c = load_listing({"sections": [], "pages": []})
            section = next((p.get("sectionId") for p in c.get("pages", []) if p["id"] == page_id), "")
            c["pages"] = [p for p in c.get("pages", []) if p["id"] != page_id]
            invalidate_page_lists(c, section)
            save_listing(c)
        try:
            content_index().remove(page_id)
        except (OSError, ValueError):
            pass
        forget_kept_page(page_id)
        journal.discard()
    out({"ok": True, "pageListSerial": c["pageListSerial"]})




def cmd_reorder_pages(payload_path):
    payload = read_payload(payload_path)
    section_id = payload.get("sectionId")
    section = cached_resource("sections", section_id)
    expected, wanted = payload.get("expected"), payload.get("order")
    if (not section or not isinstance(expected, list) or not isinstance(wanted, list)
            or not 1 < len(wanted) <= MAX_PAGES or len(expected) != len(wanted)
            or not all(isinstance(value, str) for value in expected + wanted)
            or len(set(expected)) != len(expected) or set(expected) != set(wanted)):
        fail("invalid page reorder request")
    # A page order comes after notes: it starts only while every budget it
    # spends from - OneNote's, OneDrive's and the revision service's - has
    # room beyond the share background work leaves for notes, and fails
    # rather than wait for it. Once started it runs to its end, so a write
    # is never cut off between the reads around it.
    if any(ratelimit.background_delay(key, windows) > 0 for key, windows in budgets()):
        fail("The order was not saved — OneNote's requests are kept for notes right now")
    require_revision_access("sections", section_id, "Page ordering is available only in personal notebooks you can edit",
                            "Sign in to OneNote again to allow page ordering")
    fresh = collect_section_pages(section, lambda url: graph("GET", url, max_bytes=MAX_LIST_BODY))
    if fresh.get("error"):
        fail(fresh["error"], kind=fresh.get("kind"))
    session = onenote_web.Session.for_section(section, graph)
    # From this point a revision might commit. Neither a follow-up throttle
    # nor a lost response may tell the host to replay this whole command.
    try:
        with writing(section_id):
            arranged = page_order.reorder(session, fresh["pages"], expected, wanted)
    except Exception as error:
        # Whatever ended the command, the revision may have committed, so
        # the cached order is no longer known and the section is listed
        # again. No failure here carries a `kind` the host could replay.
        with listing_lock():
            cache = load_listing() or {}
            invalidate_page_lists(cache, section_id)
            cache.get("sectionPages", {}).pop(section_id, None)
            cache["inventoryComplete"] = False
            save_listing(cache)
        message = str(error) if isinstance(error, msgraph.GraphError) else "Page ordering could not be confirmed; refresh the section"
        fail(message)
    # OneNote answered that it took the revision, so the order written is the
    # section's order: it is recorded without listing the section again, and
    # no refresh lists the section until Graph can show it too (RELIST_AFTER).
    with listing_lock():
        cache = load_listing() or {}
        listing = Listing(cache, cache.get("sections", []))
        current_section = next((value for value in listing.sections if value["id"] == section_id), None)
        if current_section is None:
            fail("The order was saved but the notebook inventory changed; refresh it")
        listing.record(current_section, arranged, ordered=True)
        listing.revision = uuid.uuid4().hex
        listing.save(listing.complete())
        answer = listing.answer()
    out(dict(answer, ok=True))


def cmd_usage():
    """Where each budget went: the requests every hour of the last two days
    was admitted for, under the command that asked (ratelimit.usage)."""
    def hours(key):
        spent = ratelimit.usage(key)
        return {time.strftime("%Y-%m-%dT%H:00Z", time.gmtime(hour)): spent[hour] for hour in sorted(spent)}

    out({key: hours(key) for key, _ in budgets()})


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    # A run's requests are counted under its command (cmd_usage): the page
    # check apart from a page being opened, which it outnumbers.
    ratelimit.doing("check" if cmd == "page" and "--check" in argv[3:] else cmd)
    if cmd == "list":
        age = 0
        if "--max-age" in argv:
            try:
                age = int(argv[argv.index("--max-age") + 1])
            except (IndexError, ValueError):
                age = 0
        cmd_onenote_list("--cached" in argv[2:], age, "--force" in argv[2:])
    elif cmd == "list-step" and len(argv) >= 3:
        cmd_list_step(argv[2])
    elif cmd == "section-order":
        cmd_section_order()
    elif cmd == "reorder-pages" and len(argv) >= 3:
        cmd_reorder_pages(argv[2])
    elif cmd == "page" and len(argv) >= 3 and "--cached" in argv[3:]:
        cmd_onenote_page_cached(argv[2])
    elif cmd == "page" and len(argv) >= 3 and "--check" in argv[3:]:
        cmd_onenote_page_check(argv[2])
    elif cmd == "page" and len(argv) >= 3:
        cmd_onenote_page(argv[2])
    elif cmd == "changes":
        cmd_changes(*argv[2:4])
    elif cmd == "recording" and len(argv) >= 4:
        cmd_onenote_recording(argv[2], argv[3])
    elif cmd == "stage" and len(argv) >= 4:
        cmd_onenote_stage(argv[2], argv[3])
    elif cmd == "update" and len(argv) >= 4:
        cmd_onenote_update(argv[2], argv[3])
    elif cmd == "create" and len(argv) >= 4:
        cmd_onenote_create(argv[2], argv[3])
    elif cmd == "delete" and len(argv) >= 3:
        cmd_onenote_delete(argv[2])
    elif cmd == "create-section" and len(argv) >= 4:
        cmd_onenote_create_section(argv[2], argv[3])
    elif cmd == "create-section-group" and len(argv) >= 4:
        cmd_onenote_create_section_group(argv[2], argv[3])
    elif cmd == "rename-section" and len(argv) >= 4:
        cmd_onenote_rename_section(argv[2], argv[3])
    elif cmd == "delete-section" and len(argv) >= 3:
        cmd_onenote_delete_section(argv[2])
    elif cmd == "rename-group" and len(argv) >= 4:
        cmd_onenote_rename_group(argv[2], argv[3])
    elif cmd == "delete-group" and len(argv) >= 3:
        cmd_onenote_delete_group(argv[2])
    elif cmd == "search-sync" and len(argv) >= 3:
        cmd_search_sync(argv[2])
    elif cmd == "search-step" and len(argv) >= 3:
        cmd_search_step(argv[2])
    elif cmd == "search" and len(argv) >= 3:
        cmd_search(argv[2])
    elif cmd == "clear-search" and len(argv) >= 3:
        search_index.Index(CACHE_DIR, argv[2]).clear()
        out({"ok": True})
    elif cmd == "clear-cache":
        for path in (ONENOTE_CACHE, ONENOTE_ORDER, ONENOTE_CHANGES):
            try:
                os.remove(path)
            except OSError:
                pass
        shutil.rmtree(ONENOTE_PAGES_DIR, ignore_errors=True)
        out({"ok": True})
    elif cmd == "usage":
        cmd_usage()
    else:
        fail("usage: onenote.py <command> — the commands are listed at the head of onenote.py", 2)


def run(argv):
    """The entry point: the one place a failure becomes the JSON error line."""
    try:
        main(argv)
    except SystemExit:
        raise
    except msgraph.GraphError as error:
        fail(str(error), kind=error.kind)
    except StaleRemote:
        fail("OneNote is still syncing the previous save — try again shortly", kind="transient")
    except MergeRefused as refused:
        fail(str(refused))
    except ratelimit.Throttled as t:
        fail_throttled(t)
    except ratelimit.Deferred as deferred:
        out({"deferred": True, "retryAfter": deferred.retry_after})
    except Exception as e:
        fail("%s: %s" % (type(e).__name__, e))


if __name__ == "__main__":
    run(sys.argv)
