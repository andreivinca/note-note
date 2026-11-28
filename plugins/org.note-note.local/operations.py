"""Confirmed local mutations. A save includes asset staging, a merge with
whatever changed the file since the editor read it, and an atomic commit."""
import json
import os
import shutil
import stat
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "lib"))
from fileio import MAX_PAYLOAD, write_atomic
from images import stage
import notefile
from notemerge import merge_note
from readfile import read_document

MAX_NOTE_BYTES = notefile.MAX_NOTE_BYTES


def inside(root, path):
    root = os.path.realpath(root)
    path = os.path.abspath(path)
    if os.path.commonpath([root, path]) != root or path == root:
        raise ValueError("path is outside the notebook")
    if os.path.realpath(path) != path:
        raise ValueError("symlinked notebooks and notes are not supported")
    return path


def folder(root, key):
    """A notebook's or a section's folder: `key` its path from the root,
    every part of it a folder the listing shows — not hidden
    (lib/notewalk.py)."""
    parts = key.split("/") if key else []
    if not parts or any(not part or part.startswith(".") for part in parts):
        raise ValueError("invalid notebook or section name")
    return inside(root, os.path.join(root, *parts))


def check_removable(path, top):
    """Refuses a folder holding anything the app does not keep there: notes,
    their order, their pictures, and sections holding the same."""
    with os.scandir(path) as listing:
        entries = list(listing)
    for entry in entries:
        if entry.is_dir(follow_symlinks=False) and entry.name == ".assets":
            continue
        if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
            check_removable(entry.path, top)
            continue
        if (entry.name.endswith(".md") or entry.name == ".order") and entry.is_file(follow_symlinks=False):
            continue
        raise ValueError("“%s” is not a note, so nothing was deleted" % os.path.relpath(entry.path, top))


def remove_folder(path):
    """Deletes a notebook's or a section's folder, its sections with it, when
    all of it is the app's. Anything else in it is the user's, so then nothing
    is deleted and the folder is left as it was."""
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise ValueError("the notebook or section is not a folder")
    check_removable(path, path)
    shutil.rmtree(path)


def order_file(root, key):
    """Where a folder keeps its note order: `.order` in it, the root's own
    loose notes in the root's."""
    return inside(root, os.path.join(folder(root, key) if key else root, ".order"))


def saved_note(root, path, payload):
    """Writes the editor's note over the file, merged with what changed in
    the file since the editor's baseline (`base`: the note as this editor
    last read or wrote it, Provider.qml's `baselines`).

    A file still as the baseline has it takes the editor's note as it is.
    One another program changed since is merged three ways
    (lib/notemerge): edits apart from each other's are both kept, and
    edits to the same lines are answered as the conflict the host reviews,
    with nothing written. Without a baseline nothing tells the editor's
    changes from someone else's, so nothing is written either."""
    # Saving an existing note cannot recreate one deleted elsewhere.
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ValueError("note is not a regular file")
    base = payload.get("base")
    if not isinstance(base, dict):
        raise ValueError("the note's original version is unavailable; reopen the note before saving")
    body, placed = stage(payload["body"], root, path, payload.get("placed") or {})
    # A file that cannot be read now is not written over on a guess.
    current = read_document(path, MAX_NOTE_BYTES)
    if not current.get("ok"):
        raise ValueError(current["error"])
    title, stored, extra = notefile.split(current["text"])
    local = {"title": notefile.one_line(payload["title"]), "body": body}
    on_disk = {"title": title, "body": stored}
    if on_disk == {"title": base.get("title"), "body": base.get("body")}:
        note = local
    else:
        merged = merge_note(base, local, on_disk, payload.get("resolution"))
        if merged["conflict"]:
            return {"error": "This note was changed on disk. Review the conflicting changes.",
                    "conflict": merged["conflict"]}
        note = merged["note"]
    # Front-matter lines the app does not own go back where they were.
    text = notefile.serialize(note["title"], note["body"], extra)
    if len(text.encode("utf-8")) > MAX_NOTE_BYTES:
        raise ValueError("note exceeds the 2 MB limit")
    version = write_atomic(path, text)
    # `accepted` is the editor's own note, its next baseline: the next save
    # holds only its changes on top of it, whatever the merge added.
    return {"ok": True, "accepted": local, "merged": note != local, "placed": placed,
            "title": note["title"], "preview": notefile.preview(note["body"]), "version": version,
            "bytes": len(text.encode("utf-8"))}


def execute(payload):
    root = os.path.realpath(payload["root"])
    action = payload["action"]
    if action == "section":
        os.makedirs(folder(root, payload["key"]), mode=0o700, exist_ok=True)
        return {"ok": True}
    if action == "renameSection":
        # `name` is the folder's new name, beside it in the same parent.
        key, name = payload["key"], payload["name"]
        if "/" in name:
            raise ValueError("invalid notebook or section name")
        parent = key.rpartition("/")[0]
        source, target = folder(root, key), folder(root, parent + "/" + name if parent else name)
        if not stat.S_ISDIR(os.lstat(source).st_mode):
            raise ValueError("the notebook or section is not a folder")
        # rename(2) would replace an empty folder of that name without a word.
        if os.path.lexists(target):
            raise ValueError("a notebook or section with that name already exists")
        os.rename(source, target)
        # The folder's place before and after, spelled as the listing
        # spells its notes' paths, for the provider to move them by.
        return {"ok": True, "from": source, "to": target}
    if action == "removeSection":
        remove_folder(folder(root, payload["key"]))
        return {"ok": True}
    if action == "order":
        return {"ok": True, "version": write_atomic(order_file(root, payload["key"]), payload["text"])}
    if action == "notebookOrder":
        return {"ok": True, "version": write_atomic(inside(root, os.path.join(root, ".notebooks")), payload["text"])}
    if action == "create":
        directory = os.path.join(root, payload.get("key", ""))
        path = inside(root, os.path.join(directory, "note-" + uuid.uuid4().hex + ".md"))
        text = notefile.serialize("", "")
        version = write_atomic(path, text, exclusive=True)
        return {"ok": True, "file": path, "version": version, "bytes": len(text.encode("utf-8"))}
    path = inside(root, payload["file"])
    if action == "read":
        # The editor's copy: the note split the one way the format is split,
        # or the reader's own error (missing, too large, not text).
        document = read_document(path, MAX_NOTE_BYTES)
        if not document.get("ok"):
            return document
        title, body, _ = notefile.split(document["text"])
        return {"ok": True, "title": title, "body": body, "version": document["version"],
                "bytes": document["bytes"]}
    if action == "remove":
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise ValueError("note is not a regular file")
        os.unlink(path)
        return {"ok": True}
    if action == "save":
        return saved_note(root, path, payload)
    raise ValueError("unknown local operation")


def main():
    try:
        raw = sys.stdin.buffer.read(MAX_PAYLOAD + 1)
        if len(raw) > MAX_PAYLOAD:
            raise ValueError("note payload is too large")
        result = execute(json.loads(raw))
    except (OSError, ValueError, KeyError, TypeError) as error:
        result = {"error": str(error)}
    json.dump(result, sys.stdout)
    return 1 if result.get("error") else 0


if __name__ == "__main__":
    sys.exit(main())
