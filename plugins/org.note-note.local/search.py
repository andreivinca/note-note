"""Content search over the local notebooks: the path of every note whose
text contains the query, case-insensitively, one per line.

    python3 search.py <notesDir> <query>

The folder walk is the listing's own (lib/notewalk.py) — folders are
notebooks and their sections, only *.md files — and every read goes through
lib/readfile.py (one descriptor, no symlink following, regular files only,
capped at the format's own limit, notefile.py, against one shared deadline),
so a search cannot be made to read a single byte the listing would not have;
the paths it answers are the listing's, under the root resolved. Within a
folder, notes are tried in name order: not the listing's birth-time order,
but deterministic, so the MAX_MATCHES and deadline cuts always land on the
same notes. A refused or oversized file simply does not match. Notes are
read whole (capped) rather than head-only, because the query may sit on the
last line. A spent deadline ends the walk with what matched so far: the host
treats the answer as best-effort either way, on top of its own title
matching.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
from notewalk import folder_keys  # noqa: E402
from readfile import read_capped  # noqa: E402
import notefile  # noqa: E402

DEADLINE = 10.0     # seconds for the whole search; expired = partial answer
MAX_MATCHES = 1000


def main():
    root, query = os.path.realpath(sys.argv[1]), sys.argv[2]
    needle = query.casefold()
    if not needle:
        return
    deadline = time.monotonic() + DEADLINE
    matched = 0

    # Best-effort, like the deadline: a walk cut short searches what it took.
    keys, _ = folder_keys(root)
    for key in keys:
        d = os.path.join(root, key) if key else root
        try:
            with os.scandir(d) as it:
                paths = sorted(os.path.join(d, e.name) for e in it if e.name.endswith(".md"))
        except OSError:
            continue
        for path in paths:
            if matched >= MAX_MATCHES or time.monotonic() > deadline:
                return
            text = read_capped(path, notefile.MAX_NOTE_BYTES, deadline).decode("utf-8", "replace")
            # The body only: the host already matches titles, and the front
            # matter's own words ("title:") are nobody's search.
            if needle in notefile.split(text)[1].casefold():
                sys.stdout.write(path + "\n")
                matched += 1


if __name__ == "__main__":
    main()
