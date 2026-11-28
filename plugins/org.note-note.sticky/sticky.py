#!/usr/bin/env python3
"""Microsoft Sticky Notes provider script for Note Note.

Sticky Notes sync into the Outlook mailbox's "Notes" folder, which Microsoft
Graph exposes as a well-known mail folder.

  sticky.py list [--cached]   -> {"notes":[{id,title,body,modified,truncatedAt?}], "cached":bool}
  sticky.py update <id> <file> -> reads {"title","body"} from file, PATCHes the note
  sticky.py create             -> {"ok":true,"note":{...}}
  sticky.py delete <id>

The listing cache is the signed-in account's (msgraph load_for_session /
save_for_session): one left by another account is never answered from.
"""
import os, sys, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "services", "microsoft"))
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))
import msgraph  # noqa: E402
import ratelimit  # noqa: E402
from msgraph import graph  # noqa: E402
from provider_io import fail, fail_throttled, out, read_payload, CACHE_DIR  # noqa: E402

# Sticky Notes' own budget, separate from OneNote's: a OneNote throttle must
# never stop a sticky note being saved. Mailbox limits are far higher than
# OneNote's, so this window is politeness rather than a real ceiling — it only
# stops a runaway loop from being the thing that gets the mailbox throttled.
msgraph.configure("graph-mail", [(60, 240)])

CACHE = os.path.join(CACHE_DIR, "note-note-sticky.json")
# This provider's limits: what it will read from Graph and keep around.
MAX_NOTES = 500                 # sticky notes listed
MAX_LIST_BODY = 4 * 1024 * 1024  # one page of the listing
MAX_NOTE_BODY = 256 * 1024      # a single note's text; a longer one is cut and opens read-only
MAX_CACHE = 32 * 1024 * 1024    # the listing kept on disk; a larger one is not read back but fetched again


def to_note(m):
    body = ((m.get("body") or {}).get("content", "") or "").replace("\r\n", "\n").rstrip("\n")
    # Sticky Notes keep subject == first line of the body, so the title is
    # not a separate thing to show or edit; the body is the note.
    note = {
        "id": m["id"],
        "title": "",
        "body": body[:MAX_NOTE_BODY],
        "modified": m.get("lastModifiedDateTime", ""),
    }
    # A cut note is still worth reading, but writing it back would replace
    # the whole note with its first part: the provider opens it read-only.
    if len(body) > MAX_NOTE_BODY:
        note["truncatedAt"] = MAX_NOTE_BODY
    return note


def cmd_list(cached):
    if cached:
        c = msgraph.load_for_session(CACHE, None, MAX_CACHE)
        if c is not None:
            out({"notes": c.get("notes", []), "cached": True})
            return
        out({"notes": [], "cached": True})
        return
    notes = []
    url = ("/me/mailFolders/notes/messages?$select=id,subject,body,lastModifiedDateTime"
           "&$orderby=lastModifiedDateTime%20desc&$top=100")
    while url and len(notes) < MAX_NOTES:
        status, res = graph("GET", url, extra_headers={"Prefer": 'outlook.body-content-type="text"'}, max_bytes=MAX_LIST_BODY)
        if status != 200:
            fail((res.get("error") or {}).get("message", "Graph error %s" % status) if isinstance(res.get("error"), dict)
                 else str(res.get("error", status)))
        notes.extend(to_note(m) for m in res.get("value", []))
        # The next page's address comes from the response, and the request
        # for it carries the sign-in: only a Graph URL is followed.
        next_link = res.get("@odata.nextLink")
        url = msgraph.graph_url(next_link)
        if next_link and not url:
            fail("Microsoft returned an invalid link to the next page of notes")
    notes = notes[:MAX_NOTES]
    msgraph.save_for_session(CACHE, {"notes": notes, "fetched": time.time()})
    out({"notes": notes, "cached": False})


def cmd_update(note_id, path):
    payload = read_payload(path)
    if payload is None:
        fail("cannot read payload")
    body = payload.get("body", "")
    first = next((l.strip() for l in body.split("\n") if l.strip()), "")
    data = {"body": {"contentType": "text", "content": body}, "subject": first[:255]}
    status, res = graph("PATCH", "/me/messages/" + urllib.parse.quote(note_id, safe=""), data)
    if status not in (200, 201):
        fail((res.get("error") or {}).get("message", "Graph error %s" % status) if isinstance(res.get("error"), dict)
             else str(res.get("error", status)))
    # The note's new stamp, from the message the PATCH answers with: the
    # provider's row and the editor's version both take it, so the next
    # listing finds the note as this save left it. The cache keeps in step
    # so a reopen shows the edit even before a refresh.
    modified = res.get("lastModifiedDateTime", "")
    c = msgraph.load_for_session(CACHE, {"notes": []}, MAX_CACHE)
    for n in c.get("notes", []):
        if n["id"] == note_id:
            n["body"] = body
            n["modified"] = modified or n.get("modified", "")
    msgraph.save_for_session(CACHE, c)
    out({"ok": True, "modified": modified})


def cmd_create():
    # A message in the Notes folder is only a sticky note if its MAPI message
    # class says so; PR_MESSAGE_CLASS is 0x001A.
    data = {"subject": "", "body": {"contentType": "text", "content": ""},
            "singleValueExtendedProperties": [{"id": "String 0x001A", "value": "IPM.StickyNote"}]}
    status, res = graph("POST", "/me/mailFolders/notes/messages", data,
                        retry_policy=msgraph.RetryPolicy.NEVER)
    if status not in (200, 201) or "id" not in res:
        fail((res.get("error") or {}).get("message", "Graph error %s" % status) if isinstance(res.get("error"), dict)
             else str(res.get("error", status)))
    note = to_note(res)
    c = msgraph.load_for_session(CACHE, {"notes": []}, MAX_CACHE)
    c["notes"] = [note] + [n for n in c.get("notes", []) if n["id"] != note["id"]]
    msgraph.save_for_session(CACHE, c)
    out({"ok": True, "note": note})




def cmd_delete(note_id):
    status, res = graph("DELETE", "/me/messages/" + urllib.parse.quote(note_id, safe=""))
    if status not in (204, 200, 404):
        fail((res.get("error") or {}).get("message", "Graph error %s" % status) if isinstance(res.get("error"), dict)
             else str(res.get("error", status)))
    c = msgraph.load_for_session(CACHE, {"notes": []}, MAX_CACHE)
    c["notes"] = [n for n in c.get("notes", []) if n["id"] != note_id]
    msgraph.save_for_session(CACHE, c)
    out({"ok": True})


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "list":
        cmd_list("--cached" in argv[2:])
    elif cmd == "update" and len(argv) >= 4:
        cmd_update(argv[2], argv[3])
    elif cmd == "create":
        cmd_create()
    elif cmd == "delete" and len(argv) >= 3:
        cmd_delete(argv[2])
    elif cmd == "clear-cache":
        try:
            os.remove(CACHE)
        except OSError:
            pass
        out({"ok": True})
    else:
        fail("usage: sticky.py list [--cached]|update <id> <file>|create|delete <id>|clear-cache", 2)


def run(argv):
    """The entry point: the one place a failure becomes the JSON error line."""
    try:
        main(argv)
    except SystemExit:
        raise
    except msgraph.GraphError as error:
        fail(str(error), kind=error.kind)
    except ratelimit.Throttled as t:
        fail_throttled(t)
    except Exception as e:
        fail("%s: %s" % (type(e).__name__, e))


if __name__ == "__main__":
    run(sys.argv)
