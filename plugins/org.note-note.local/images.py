"""Pasted images moved into the notebook, before a note is written.

The editor pastes a picture as `![](file:///…/note-note-paste/…)` — a file
staged in the cache, pruned after a while (services/clipboard). A local note
has to outlive that, so on save every image link that points into the staging
directory is copied to `.assets/` beside the note and the link becomes
relative (`.assets/name.png`), which the editor resolves through the
document's base URL. Links pointing anywhere else are the note's own
business and are left exactly as written.

The one entry is `stage(body, notesDir, noteFile, placed)`, called by the
local provider's operations on every save; the body is handed over in
memory, never through argv (docs/security.md rule 2). Staged
files are read through readfile.py (no symlinks, regular files only, capped,
against a deadline) and written with O_EXCL, so a name in `.assets` is never
overwritten: the same bytes reuse it, different bytes take the next name.

The editor keeps showing the staged link until the note is next opened, so
every autosave until then hands it over again. `placed` is what earlier
saves of the note copied, by staged link (Provider.qml, `placedImages`): a
link found there names its copy without reading the staged file again,
which the clipboard prunes after a while.
"""
import os
import re
import stat
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
from provider_io import PASTE_DIR as STAGING  # noqa: E402
from readfile import read_capped  # noqa: E402

ASSETS = ".assets"
MAX_IMAGE = 40 * 1024 * 1024      # what the clipboard stages at most
MAX_SAME_NAME = 100               # distinct contents under one pasted name
DEADLINE = 15.0                   # seconds for the whole save's copies

# An image link whose target is a file:// URL. The alt text sits outside the
# parentheses and is not touched; neither is a `{width=N}` after the link.
FILE_LINK = re.compile(r"\]\((file://[^)\s]+)\)")


def place(data, name, assets):
    """The name `data` is stored under in `assets`: the given name when it is
    free or already holds these very bytes, the next numbered one otherwise.
    Returns "" when nothing fits (all names taken by other bytes)."""
    base, ext = os.path.splitext(name)
    candidates = [name] + ["%s-%d%s" % (base, n, ext) for n in range(2, MAX_SAME_NAME)]
    for candidate in candidates:
        dest = os.path.join(assets, candidate)
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)
        except FileExistsError:
            if read_capped(dest, len(data) + 1) == data:
                return candidate                 # an earlier save already put it here
            continue
        except OSError:
            return ""
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        return candidate
    return ""


def placed_copy(link, note_dir):
    """`link` when it names a picture an earlier save left in this note's
    `.assets` — one name in that folder, a regular file there now — else ""."""
    if not isinstance(link, str) or not link.startswith(ASSETS + "/"):
        return ""
    name = link[len(ASSETS) + 1:]
    if not name or "/" in name or name.startswith("."):
        return ""
    try:
        return link if stat.S_ISREG(os.lstat(os.path.join(note_dir, ASSETS, name)).st_mode) else ""
    except OSError:
        return ""


def stage(body, notes_dir, note_file, placed):
    """(body, copied): the body with every staged link resolved to its copy
    in `.assets`, and those copies by staged link — or a failed save, the
    note on disk untouched, when a staged picture can be copied nowhere."""
    notes_dir = os.path.realpath(notes_dir)
    note_file = os.path.abspath(note_file)
    if os.path.commonpath([notes_dir, note_file]) != notes_dir:
        raise ValueError("the note is not inside the notes directory")
    note_dir = os.path.dirname(note_file)
    deadline = time.monotonic() + DEADLINE
    moved = {}                                   # staged url -> relative link
    failed = []

    def replace(match):
        url = match.group(1)
        path = urllib.parse.unquote(url[len("file://"):])
        if os.path.dirname(path) != STAGING:
            return match.group(0)                # not staged: not ours to move
        if url in moved:
            return "](%s)" % moved[url] if moved[url] else match.group(0)
        name = ""
        copy = placed_copy(placed.get(url), note_dir)
        if copy:
            moved[url] = copy
            return "](%s)" % copy
        data = read_capped(path, MAX_IMAGE + 1, deadline)
        if len(data) > MAX_IMAGE:
            data = b""
        if data:
            assets = os.path.join(note_dir, ASSETS)
            try:
                os.makedirs(assets, exist_ok=True)
            except OSError:
                data = b""
            else:
                name = place(data, os.path.basename(path), assets)
        moved[url] = "%s/%s" % (ASSETS, name) if name else ""
        if not name:
            failed.append(path)
            return match.group(0)                # the staged link still shows
        return "](%s)" % moved[url]

    staged = FILE_LINK.sub(replace, body)
    if failed:
        raise OSError("a pasted image could not be copied into the notebook")
    return staged, moved
