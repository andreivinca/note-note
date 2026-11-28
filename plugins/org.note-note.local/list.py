"""The local provider's listing: notebooks and their sections (folders) and
their notes, oldest-first by birth time, as the tab-separated stream
Provider.qml parses:

    B<TAB>key                                        notebook order (.notebooks)
    D<TAB>key                                        a folder: "" the root, "Work" a
                                                     notebook, "Work/Projects" a section
    O<TAB>key<TAB>name                               saved note order (.order)
    N<TAB>key<TAB>path<TAB>title<TAB>preview<TAB>size<TAB>mtime_ns
    X<TAB>key<TAB>reason                             a folder that could not be read
    E<TAB>complete | E<TAB>partial<TAB>reason        always the last line

Folders come depth first, a notebook before its sections (lib/notewalk.py).

The last line says whether the rest can be trusted. A listing has a byte
budget and a deadline, and one that reaches either stops there and says
so: the rows it got are real, but a note it never reached is not gone, and
an order written from such a list would drop every note it did not name.
A notebook that could not be read is reported the same way, per notebook,
rather than listed as empty. A stream with no last line is a listing that
died, and is not a list at all.

Every path is under the root resolved (os.path.realpath), the one spelling
operations.py checks a path against and answers with.

A field holds no tab or newline of its own: a backslash, a tab and a
newline in a name or a title travel as `\\`, `\t` and `\n`, and Provider.qml
reads them back (loadList), so a name is listed exactly as the file system
has it — the path is the note's identity.

The birth time comes from statx(2), not from os.stat(): a stat_result only
carries st_birthtime where the platform's own struct stat does, which on Linux
it does not, so asking os.stat() for one answers whatever default the caller
supplied — the same value for every note, leaving the order to whatever the
tie-break happened to be. The filesystem has the field (btrfs, ext4, xfs and
f2fs record it); nothing but statx will hand it over.

Where no birth time is recorded — an older filesystem, a kernel without
statx(2) — the modification time stands in. That is the one case where the
order is not creation order: editing a note in a notebook on such a
filesystem moves it. Nothing is compared as text, so a note's length never
decides where it sits.

Every file is read through lib/readfile.py — one descriptor, no symlink
following, regular files only, capped, against one shared deadline — so a
FIFO named *.md cannot hang the listing and a symlink cannot put another
file's bytes into a title or preview. The same policy is applied to what is
listed at all: a symlinked note or notebook is not ours and does not appear,
and the statx call takes AT_SYMLINK_NOFOLLOW so that reading a birth time is
not the one lookup in this module that follows a link.

    python3 list.py <notesDir> <maxOutputBytes>
"""
import ctypes
import errno
import os
import stat
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
from notewalk import folder_keys  # noqa: E402
from readfile import read_capped  # noqa: E402
from fileio import write_atomic  # noqa: E402
import notefile  # noqa: E402

HEAD_BYTES = 4096          # of a note: the front matter and the first content line
ORDER_BYTES = 256 * 1024   # .order / .notebooks hold file names, one per line
DEADLINE = 10.0            # seconds for the whole listing; expired = partial list
END_BYTES = 256            # kept back from the budget so the last line always fits

AT_FDCWD = -100            # statx: resolve a relative path against the cwd
AT_SYMLINK_NOFOLLOW = 0x100
STATX_BTIME = 0x00000800   # the one field of the structure this module wants


class _StatxTimestamp(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_int64),
                ("tv_nsec", ctypes.c_uint32),
                ("_reserved", ctypes.c_int32)]


class _Statx(ctypes.Structure):
    """`struct statx` as far as the birth time, and padding for the rest.

    The kernel writes all 256 bytes whatever the mask asked for, so the tail
    has to be there or the write runs off the end of the buffer; only the
    fields ahead of stx_btime need names, since they are what place it at its
    offset. selftest.py checks the size and that offset, because a layout
    wrong by eight bytes still hands back a plausible-looking timestamp.
    """
    _fields_ = [("stx_mask", ctypes.c_uint32),
                ("stx_blksize", ctypes.c_uint32),
                ("stx_attributes", ctypes.c_uint64),
                ("stx_nlink", ctypes.c_uint32),
                ("stx_uid", ctypes.c_uint32),
                ("stx_gid", ctypes.c_uint32),
                ("stx_mode", ctypes.c_uint16),
                ("_spare0", ctypes.c_uint16),
                ("stx_ino", ctypes.c_uint64),
                ("stx_size", ctypes.c_uint64),
                ("stx_blocks", ctypes.c_uint64),
                ("stx_attributes_mask", ctypes.c_uint64),
                ("stx_atime", _StatxTimestamp),
                ("stx_btime", _StatxTimestamp),
                ("_tail", ctypes.c_uint8 * 160)]


def _load_statx():
    """libc's statx(2), or None where there is none to call: not Linux, or a
    libc that predates it (glibc has exposed it since 2.28). Answered once at
    import, because a listing walks every note in the directory and must not
    pay a symbol lookup, or a failed one, for each."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        entry = ctypes.CDLL(None, use_errno=True).statx
    except (OSError, AttributeError):
        return None
    entry.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint,
                      ctypes.POINTER(_Statx)]
    entry.restype = ctypes.c_int
    return entry


_statx = _load_statx()


def birth_time(path):
    """When the file was created, in whole seconds, or 0 when nothing
    recorded it — no statx(2) at all, or a filesystem that keeps no such
    field. A kernel too old for the call answers ENOSYS once and is then
    taken at its word for the rest of the run."""
    global _statx
    if _statx is None:
        return 0
    info = _Statx()
    if _statx(AT_FDCWD, os.fsencode(path), AT_SYMLINK_NOFOLLOW, STATX_BTIME,
              ctypes.byref(info)) != 0:
        if ctypes.get_errno() == errno.ENOSYS:
            _statx = None
        return 0
    # The mask is the kernel reporting what it actually filled in. It stays a
    # per-file question rather than a per-run one, because a notes directory
    # can span mounts and only some of them record a birth time; an unset bit
    # leaves stx_btime zeroed, which would sort every such note to the front.
    return int(info.stx_btime.tv_sec) if info.stx_mask & STATX_BTIME else 0


def head_of(path, deadline):
    """(title, preview) from a note's first bytes, read the one way the
    format is read (notefile): the front matter sits at the top and the
    preview is the first content line, so the head is enough."""
    text = read_capped(path, HEAD_BYTES, deadline).decode("utf-8", "replace")
    title, body, _ = notefile.split(text)
    return title, notefile.preview(body)


def escaped(field):
    """A field as the stream carries it: the delimiters' own characters and
    the backslash stand as `\\t`, `\\n` and `\\\\`, so a name holding any of
    them arrives whole and exact."""
    return field.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


class Cut(Exception):
    """The listing stopped short — the byte budget or the deadline — and
    says so in its last line."""


def ensure_notebook(root):
    """Give an unused notes directory its first notebook without moving notes."""
    os.makedirs(root, exist_ok=True)
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=False):
                return
            if entry.name.endswith(".md") and entry.is_file(follow_symlinks=False):
                return
    # mkdir refuses an existing file or symlink named Notes; initialization
    # must never replace user data or follow a notebook symlink.
    path = os.path.join(root, "Notes")
    try:
        os.mkdir(path, mode=0o700)
    except FileExistsError:
        if not stat.S_ISDIR(os.stat(path, follow_symlinks=False).st_mode):
            raise
        return
    template = os.path.join(os.path.dirname(os.path.abspath(__file__)), "getting-started.md")
    with open(template, encoding="utf-8") as handle:
        write_atomic(os.path.join(path, "Getting started.md"), handle.read(), exclusive=True)


def main():
    budget = int(sys.argv[2])
    deadline = time.monotonic() + DEADLINE
    ensure_notebook(sys.argv[1])
    # Paths are listed under the root as operations.py resolves it, so a
    # notes folder reached through a symlink, or named with a trailing
    # slash, lists the very paths its notes are read and written at.
    root = os.path.realpath(sys.argv[1])
    out = sys.stdout.buffer

    left = budget - END_BYTES
    def emit(*fields):
        # The output cap cuts between lines, never through one: the parser
        # must not see half an N record.
        nonlocal left
        line = ("\t".join(escaped(field) for field in fields) + "\n").encode()
        if len(line) > left:
            raise Cut("the listing is larger than %d bytes" % budget)
        left -= len(line)
        out.write(line)

    def lines_of(path):
        raw = read_capped(path, ORDER_BYTES, deadline)
        return [l for l in raw.decode("utf-8", "replace").split("\n") if l]

    try:
        for name in lines_of(os.path.join(root, ".notebooks")):
            emit("B", name)

        keys, walk_cut = folder_keys(root)
        for key in keys:
            d = os.path.join(root, key) if key else root
            emit("D", key)
            for name in lines_of(os.path.join(d, ".order")):
                emit("O", key, name)
            notes = []
            try:
                with os.scandir(d) as it:
                    for entry in it:
                        if not entry.name.endswith(".md"):
                            continue
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        path = os.path.join(d, entry.name)
                        # Same-second ties break on the modification time and then
                        # on the name, all three compared as the numbers and the
                        # string they are. Nothing here is formatted first: a key
                        # built as text sorted a 9-byte note after an 80-byte one
                        # and reshuffled the list as a note was typed into.
                        notes.append(((birth_time(path) or int(st.st_mtime),
                                       int(st.st_mtime), entry.name),
                                      st.st_size, st.st_mtime_ns, path))
            except OSError as error:
                # Unknown, not empty: nothing is written for this notebook.
                emit("X", key, error.strerror or "the notebook could not be read")
                continue
            for _, size, mtime, path in sorted(notes):
                if time.monotonic() > deadline:
                    raise Cut("the listing took longer than %d seconds" % int(DEADLINE))
                title, preview = head_of(path, deadline)
                emit("N", key, path, title, preview, str(size), str(mtime))
        # The walk left folders out: what they hold was neither listed nor
        # counted.
        if walk_cut:
            raise Cut(walk_cut)
    except Cut as cut:
        out.write(("E\tpartial\t" + str(cut) + "\n").encode())
        return
    out.write(b"E\tcomplete\n")


if __name__ == "__main__":
    main()
